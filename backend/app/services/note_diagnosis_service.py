"""夜间后台个人笔记复盘诊断 → 次日苏格拉底反例引导服务。

核心设计纪律：
1. 严格双源对照（零幻觉）：只将个人笔记与用户资料库里的独立学习资料
   进行对照；找不到相关权威资料原文依据时静默跳过，绝不凭空编造问题。
2. 按内容哈希幂等（零重复扫描）：以 (user_id, note_id, sha256(title+content)) 作为唯一键，
   未修改的笔记绝不重复扫描；如果用户后续修改了笔记，旧哈希的探针会自动失效退出。
3. 温和苏格拉底反例式提问（绝不说教纠错）：严禁出现“你写错了”“理解不对”等生硬指责，
   必须转化为具象反例或情景小实验，引导学习者在次日开场自己悟出边界与偏差。
4. 夜间静默调度：按用户本地时区在夜间静默窗口（22:00 - 06:00）后台扫描近 48h 新增/编辑笔记，
   同时提供按需触发接口便于即时验证。
"""
from __future__ import annotations

import asyncio
import hashlib
import logging
import re
from datetime import datetime, timedelta
from typing import Any, Optional
from uuid import uuid4
from zoneinfo import ZoneInfo

from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
from sqlalchemy.orm import load_only, selectinload

from app.ai.base import close_provider_safely
from app.ai.factory import AIProviderFactory
from app.ai.structured import parse_structured_json, structured_text_call
from app.config import settings
from app.models.account import SystemSetting
from app.models.agent import AgentJob
from app.models.coach import CoachPreference
from app.models.goal import Goal
from app.models.material import Chapter, Material
from app.models.note import Note, NoteLink
from app.models.note_diagnosis import NoteDiagnosisRecord
from app.models.user import User
from app.services.agent_budget_service import get_agent_kernel_daily_budget
from app.services.coach_intervention_service import intervention_blocks, note_intents
from app.services.coach_redline_service import guard_generated_copy
from app.services.coach_time_service import is_quiet_time, local_day_utc_bounds
from app.services.doc_role_service import can_corroborate
from app.services.silent_ai_policy import (
    call_silent_structured_text,
    classify_silent_ai_failure,
    get_active_ai_config_state,
    is_silent_agent_in_backoff,
)
from app.utils.prompt_safety import wrap_untrusted_context
from app.utils.mutation_lock import lock_user_mutation
from app.utils.utc import to_db_utc, to_utc, to_utc_iso, utc_now_db

logger = logging.getLogger(__name__)

MIN_NOTE_CHARS = 45
VALID_ISSUE_TYPES = frozenset({"deviation", "missing_boundary", "confusion", "none"})
NIGHTLY_START_HOUR = 22
NIGHTLY_END_HOUR = 6
NIGHTLY_NOTE_DIAGNOSIS_CAP = 3
SCHEDULER_POLL_SECONDS = 1800  # Check every 30 minutes
DIAGNOSIS_TIMEOUT_SECONDS = 40

_CJK_TOKEN_RE = re.compile(r"[\u4e00-\u9fff]{2,6}")
_ASCII_TOKEN_RE = re.compile(r"[A-Za-z][A-Za-z0-9_\-]{1,24}")
_BLUNT_CRITICISM_RE = re.compile(
    r"(你写错了|你记错了|你理解错了|你弄错了|你的笔记有错|笔记里的错误|明显错误|完全错误|不对的地方|写得不对|有误区)"
)


def compute_note_hash(title: Optional[str], content: Optional[str]) -> str:
    normalized = f"{(title or '').strip()}\n---\n{(content or '').strip()}"
    return hashlib.sha256(normalized.encode("utf-8")).hexdigest()


def _quote_grounded_in_text(source_text: Optional[str], quote: Optional[str]) -> bool:
    """Verify that a cited excerpt actually appears in the source text (exact or NFKC-normalized)."""
    src = str(source_text or "")
    q = str(quote or "").strip()
    if not src or not q:
        return False
    if q in src:
        return True
    trimmed = q.rstrip("。.!！?？；;")
    if trimmed and len(trimmed) >= 4 and trimmed in src:
        return True
    from app.services.material_distillation_service import quote_grounded_in_source
    return quote_grounded_in_source(src, q) or (bool(trimmed) and quote_grounded_in_source(src, trimmed))


def _extract_search_tokens(text: str, *, limit: int = 24) -> list[str]:
    clean = (text or "").strip()
    if not clean:
        return []
    tokens: list[str] = []
    seen: set[str] = set()
    for match in _ASCII_TOKEN_RE.findall(clean):
        key = match.lower()
        if len(key) < 2 or key in seen:
            continue
        seen.add(key)
        tokens.append(match)
    for chunk in _CJK_TOKEN_RE.findall(clean):
        for size in (4, 3, 2):
            if len(chunk) >= size:
                sub = chunk[:size]
                if sub not in seen:
                    seen.add(sub)
                    tokens.append(sub)
                    if len(tokens) >= limit:
                        return tokens
        if len(tokens) >= limit:
            break
    return tokens[:limit]


def _extract_relevant_excerpt(text: str, tokens: list[str], *, max_chars: int = 1800) -> str:
    raw = (text or "").strip()
    if not raw:
        return ""
    if len(raw) <= max_chars:
        return raw
    lowered = raw.lower()
    best_pos = 0
    best_hits = 0
    step = 400
    for start in range(0, max(1, len(raw) - max_chars + 1), step):
        window = lowered[start : start + max_chars]
        hits = sum(1 for tok in tokens if tok.lower() in window)
        if hits > best_hits:
            best_hits = hits
            best_pos = start
    snippet = raw[best_pos : best_pos + max_chars].strip()
    return snippet


def _score_material_overlap(text: str, tokens: list[str]) -> int:
    if not text or not tokens:
        return 0
    lowered = text.lower()
    return sum(1 for tok in tokens if tok.lower() in lowered)


async def find_authoritative_material_evidence(
    db: AsyncSession,
    user_id: int,
    note: Note,
) -> Optional[dict[str, Any]]:
    """角色只决定候选范围；另查正文结构和独立来源。"""
    note_text = f"{note.title or ''}\n{note.content or ''}"
    tokens = _extract_search_tokens(note_text, limit=24)

    candidate_ids: list[int] = []
    if note.material_id is not None:
        candidate_ids.append(int(note.material_id))
    for link in (note.__dict__.get("links") or []):
        if link.link_type == "material" and int(link.link_id) not in candidate_ids:
            candidate_ids.append(int(link.link_id))

    # 1. Direct linked authoritative materials first
    if candidate_ids:
        linked_rows = list(
            (
                await db.scalars(
                    select(Material).where(
                        Material.user_id == user_id,
                        Material.id.in_(candidate_ids),
                    )
                )
            ).all()
        )
        for mat in linked_rows:
            if mat.doc_role == "notes":
                continue
            body = await _load_material_body(db, mat)
            if len(body) >= 40 and can_corroborate(mat, body=body, note_text=note.content):
                return {
                    "material_id": int(mat.id),
                    "material_title": str(mat.title or ""),
                    "excerpt": _extract_relevant_excerpt(body, tokens, max_chars=2200),
                }

    # 2. Search across user's authoritative materials (prioritizing same folder_path)
    all_materials = list(
        (
            await db.scalars(
                select(Material)
                .where(Material.user_id == user_id)
                .order_by(Material.updated_at.desc(), Material.id.desc())
                .limit(40)
            )
        ).all()
    )
    folder_prefix = (getattr(note, "folder_path", None) or "").strip().lower()
    best_mat: Optional[Material] = None
    best_body = ""
    best_score = 0

    for mat in all_materials:
        if mat.doc_role == "notes":
            continue
        body = await _load_material_body(db, mat)
        if len(body) < 40 or not can_corroborate(mat, body=body, note_text=note.content):
            continue
        score = _score_material_overlap(f"{mat.title or ''}\n{body[:8000]}", tokens)
        if folder_prefix and (mat.title or "").lower().startswith(folder_prefix):
            score += 2
        if score > best_score:
            best_score = score
            best_mat = mat
            best_body = body

    if best_mat is None or best_score < 2:
        return None

    return {
        "material_id": int(best_mat.id),
        "material_title": str(best_mat.title or ""),
        "excerpt": _extract_relevant_excerpt(best_body, tokens, max_chars=2200),
    }


async def _load_material_body(db: AsyncSession, mat: Material) -> str:
    content = (mat.content or "").strip()
    if len(content) >= 120:
        return content
    chapters = list(
        (
            await db.scalars(
                select(Chapter)
                .where(Chapter.material_id == mat.id)
                .order_by(Chapter.order_index.asc(), Chapter.id.asc())
                .limit(12)
            )
        ).all()
    )
    parts = [content] if content else []
    for ch in chapters:
        ch_text = (ch.content or "").strip()
        if ch_text:
            parts.append(f"## {ch.title}\n{ch_text[:1500]}")
    return "\n\n".join(parts).strip()


def sanitize_socratic_probe(probe_text: str) -> Optional[str]:
    """确保次日引导提问温和、反例/情景化，不含生硬指责或红线措辞。"""
    clean = re.sub(r"\s+", " ", (probe_text or "")).strip()[:160]
    if len(clean) < 12:
        return None
    if _BLUNT_CRITICISM_RE.search(clean):
        return None
    guarded, blocked = guard_generated_copy(clean, "")
    if blocked or not guarded:
        return None
    return guarded


async def _create_diagnosis_provider(db: AsyncSession, user_id: int):
    try:
        return await AIProviderFactory.create_provider(db=db, user_id=user_id, scenario="coach")
    except Exception as exc:
        logger.info("Note diagnosis provider unavailable user=%s reason=%s", user_id, type(exc).__name__)
        return None


async def _diagnosis_zone(db, user_id):
    pref = await db.get(CoachPreference, user_id)
    if pref and not (pref.enabled and pref.sleep_consolidation_enabled and pref.ai_judgement_enabled):
        return None
    if not await db.scalar(select(User.is_active).where(User.id == user_id)):
        return None
    return (pref.time_zone if pref else None) or "Asia/Shanghai"


def local_night_window_key(now_utc: datetime, time_zone: str) -> str:
    """Anchor an overnight 22:00-06:00 window to one stable evening date key.

    Hours before ``NIGHTLY_END_HOUR`` (00:00-05:59 local time) belong to the
    previous evening's night window so 23:30 and 00:30 share one quota.
    """
    try:
        tz = ZoneInfo(time_zone)
    except Exception:
        tz = ZoneInfo("UTC")
    local_dt = to_utc(now_utc).astimezone(tz)
    anchor_date = local_dt.date() - timedelta(days=1) if local_dt.hour < NIGHTLY_END_HOUR else local_dt.date()
    return anchor_date.isoformat()


async def _claim_diagnosis(
    db,
    user_id,
    note_id,
    digest,
    estimate,
    *,
    now: datetime | None = None,
    config_fingerprint: str | None = None,
    config_updated_at: datetime | None = None,
):
    """Independent per-night diagnosis quota bounded by the shared daily user budget."""
    await lock_user_mutation(db, user_id)
    now = to_db_utc(now) if now is not None else utc_now_db()
    zone = await _diagnosis_zone(db, user_id)
    if not zone:
        return None
    if await is_silent_agent_in_backoff(
        db,
        user_id,
        agent="note_diagnosis",
        now=now,
        window_hours=12,
        max_consecutive_failures=2,
        config_fingerprint=config_fingerprint,
        config_updated_at=config_updated_at,
    ):
        logger.info("Note diagnosis skipped: backoff user=%s", user_id)
        return None
    day, _, _ = local_day_utc_bounds(now, time_zone=zone)
    night = local_night_window_key(now, zone)
    key = f"note-probe:{note_id}:{digest}:{night}"
    prior = await db.scalar(select(AgentJob).where(AgentJob.user_id == user_id, AgentJob.run_key == key))
    if prior:
        if prior.status == "running" and prior.lease_expires_at and prior.lease_expires_at <= now:
            prior.status, prior.finished_at, prior.lease_expires_at = "failed", now, None
            prior.result = {**(prior.result or {}), "error": "lease_expired", "failure_code": "lease_expired"}
        return None
    recent_diag_jobs = list((await db.scalars(select(AgentJob).where(
        AgentJob.user_id == user_id,
        AgentJob.agent == "note_diagnosis",
        AgentJob.started_at >= now - timedelta(hours=36),
        AgentJob.status.in_(("running", "completed", "failed")),
    ))).all())
    used = sum(
        1
        for item in recent_diag_jobs
        if isinstance(item.payload, dict)
        and item.payload.get("night") == night
        and int(((item.result or {}).get("usage") or {}).get("run_model_calls", 1)) > 0
    )
    if used >= NIGHTLY_NOTE_DIAGNOSIS_CAP:
        logger.info("Note diagnosis skipped: night_cap user=%s night=%s", user_id, night)
        return None
    budget = await get_agent_kernel_daily_budget(db, user_id, now=now,
        model_call_limit=settings.AGENT_KERNEL_DAILY_MODEL_CALLS_PER_USER,
        estimated_token_limit=settings.AGENT_KERNEL_DAILY_ESTIMATED_TOKENS_PER_USER)
    if budget["remaining_model_calls"] < 1 or budget["remaining_estimated_tokens"] < estimate:
        logger.info("Note diagnosis skipped: daily_budget user=%s", user_id)
        return None
    job = AgentJob(id=uuid4().hex, user_id=user_id, agent="note_diagnosis", task="note_probe",
        scenario="note_diagnosis_v1", run_key=key, status="running", started_at=now,
        lease_expires_at=now + timedelta(seconds=90), payload={"day": str(day), "night": night},
        result={"usage": {"run_model_calls": 1, "run_estimated_total_tokens": estimate}})
    db.add(job)
    return job.id


async def diagnose_note(
    db: AsyncSession,
    user_id: int,
    note: Note,
    *,
    force: bool = False,
    allow_llm: bool = True,
) -> Optional[NoteDiagnosisRecord]:
    """对照权威资料静默诊断单条笔记；无实质偏差时静默记录 no_issue。"""
    content = (note.content or "").strip()
    if note.user_id != user_id or len(content) < MIN_NOTE_CHARS or note.source_sync_state in {"missing", "conflict"}:
        return None

    content_hash = compute_note_hash(note.title, content)
    sessions = async_sessionmaker(db.bind, expire_on_commit=False)
    identity = select(NoteDiagnosisRecord).where(NoteDiagnosisRecord.user_id == user_id,
        NoteDiagnosisRecord.note_id == int(note.id), NoteDiagnosisRecord.note_content_hash == content_hash)
    async with sessions() as reader:
        existing = await reader.scalar(identity)
        if existing is not None and (not force or existing.status != "no_issue"):
            return existing
        if not allow_llm or not await _diagnosis_zone(reader, user_id):
            return existing
        live = await reader.scalar(select(Note).options(selectinload(Note.links)).where(
            Note.user_id == user_id, Note.id == note.id))
        if not live or compute_note_hash(live.title, live.content) != content_hash:
            return existing
        evidence = await find_authoritative_material_evidence(reader, user_id, live)
        if evidence is None:
            return existing
        distill_hints = ""
        try:
            from app.services.material_distillation_service import get_note_diagnosis_distillation_hints
            distill_hints = await get_note_diagnosis_distillation_hints(
                reader, user_id, int(evidence["material_id"]), f"{live.title or ''}\n{content[:1800]}",
            )
        except Exception:
            distill_hints = ""
        config_fp, config_updated_at = await get_active_ai_config_state(reader, user_id)
        provider = await _create_diagnosis_provider(reader, user_id)
    if provider is None:
        logger.info("Note diagnosis skipped: no_provider user=%s", user_id)
        return existing

    job_id = error = failure_code = None
    actual_tokens, cost, actual_usage_calls, model_calls = 0, 0.0, 0, 0
    try:
        note_block = wrap_untrusted_context(
            "用户个人笔记（学习者输出）",
            f"标题：{note.title or '未命名笔记'}\n\n{content[:2200]}",
            source=f"note:{note.id}",
        )
        material_block = wrap_untrusted_context(
            "权威学习资料原文（真值基准）",
            f"资料：《{evidence['material_title']}》\n\n{evidence['excerpt']}",
            source=f"material:{evidence['material_id']}",
        )
        distill_block = (
            "\n\n" + wrap_untrusted_context(
                "已核验知识边界辅助（用于精准发现漏前提与过度外推，最终仍以原文为准）",
                distill_hints,
                source=f"distillation:{evidence['material_id']}",
            )
            if distill_hints else ""
        )
        system_prompt = (
            "你是温和严谨的苏格拉底式学习教练，正在夜间静默复盘学习者刚写的个人笔记。\n"
            "你的任务是：严格以【权威学习资料原文】为真值基准，对照【用户个人笔记】检查是否存在明确且有原文依据的：\n"
            "  - deviation（机制/事实偏差）\n"
            "  - missing_boundary（遗漏关键前提条件或适用边界）\n"
            "  - confusion（把两个易混概念混为一谈）\n\n"
            "严格规则：\n"
            "1. 宁缺毋滥（零幻觉）：如果笔记整体准确，或差异只是表述简略/风格不同，必须输出 has_issue=false。\n"
            "2. 禁止直接说“你写错了”“不对”“有误区”等指责语！\n"
            "3. 如果确实存在有资料原文支撑的偏差或边界遗漏，请把 socratic_probe 写成一个具象的反例、边界假设或小场景问题（40~110字），"
            "让学习者明天一看到就能自己思考并悟出问题所在。\n"
            "4. 必须严格输出 JSON 对象，不要附加任何解释或 Markdown。\n"
            '输出格式：{"has_issue": true/false, "issue_type": "deviation|missing_boundary|confusion|none", '
            '"note_excerpt": "笔记中的关键原句（<=140字）", "material_evidence": "权威资料中对应的关键原文（<=180字）", '
            '"socratic_probe": "反例/情景式引导提问", "internal_gap_summary": "一句话内部缺口说明"}'
        )
        from app.services.context_builder import estimate_tokens
        estimate = estimate_tokens(system_prompt + note_block + material_block + distill_block) + 900
        async with sessions.begin() as claim:
            job_id = await _claim_diagnosis(
                claim,
                user_id,
                note.id,
                content_hash,
                estimate,
                config_fingerprint=config_fp,
                config_updated_at=config_updated_at,
            )
        if not job_id:
            return existing
        raw = await call_silent_structured_text(
            provider,
            messages=[{"role": "user", "content": f"{note_block}\n\n{material_block}{distill_block}"}],
            system_prompt=system_prompt,
            temperature=0.15,
            base_max_tokens=1000,
            reasoning_max_tokens=2400,
            timeout=DIAGNOSIS_TIMEOUT_SECONDS,
        )
        model_calls = 1
        tok, usd, used = _read_provider_usage(provider)
        actual_tokens += tok
        cost += usd
        actual_usage_calls += int(used)
        parsed = parse_structured_json(raw)
        if not isinstance(parsed, dict) or not isinstance(parsed.get("has_issue"), bool):
            raise ValueError("invalid_diagnosis")
        if _diagnosis_retry_needed(parsed, evidence):
            retry_instruction = (
                "上次输出的 material_evidence / socratic_probe 未通过系统校验。"
                "请仍在【权威学习资料原文】真值基准下复核："
                "material_evidence 只能逐字复制原文中的 1~3 个完整原句（可跨页），"
                "不得改写、补词或概括；socratic_probe 必须是 40~110 字的非指责式反例或边界情景问题。"
                "若确有原文依据的偏差或遗漏，请重新输出完整 JSON；否则输出 has_issue=false。"
            )
            retry_messages = [
                {"role": "user", "content": f"{note_block}\n\n{material_block}"},
                {"role": "assistant", "content": str(raw)[:2000]},
                {"role": "user", "content": retry_instruction},
            ]
            model_calls = 2
            try:
                retry_raw = await call_silent_structured_text(
                    provider,
                    messages=retry_messages,
                    system_prompt=system_prompt,
                    temperature=0.1,
                    base_max_tokens=1000,
                    reasoning_max_tokens=2400,
                    timeout=DIAGNOSIS_TIMEOUT_SECONDS,
                )
                tok, usd, used = _read_provider_usage(provider)
                actual_tokens += tok
                cost += usd
                actual_usage_calls += int(used)
                retry_parsed = parse_structured_json(retry_raw)
                if isinstance(retry_parsed, dict) and isinstance(retry_parsed.get("has_issue"), bool):
                    parsed = retry_parsed
                else:
                    logger.warning("Note diagnosis retry returned invalid JSON note=%s", note.id)
            except Exception as exc:
                logger.warning(
                    "Note diagnosis retry failed note=%s reason=%s",
                    note.id,
                    classify_silent_ai_failure(exc)[1],
                )
    except Exception as exc:
        error, failure_code = classify_silent_ai_failure(exc)
        logger.warning("Note diagnosis failed note=%s reason=%s", note.id, failure_code)
        if not job_id:
            return existing
    finally:
        if job_id and model_calls == 0:
            tok, usd, used = _read_provider_usage(provider)
            actual_tokens += tok
            cost += usd
            actual_usage_calls += int(used)
        await close_provider_safely(provider)

    async with sessions.begin() as writer:
        await lock_user_mutation(writer, user_id)
        job = await writer.get(AgentJob, job_id)
        if job is None or job.status != "running":
            return existing
        now = utc_now_db()
        zone = await _diagnosis_zone(writer, user_id)
        expected_night = (job.payload or {}).get("night")
        if (
            not zone
            or now >= job.lease_expires_at
            or (expected_night and local_night_window_key(now, zone) != expected_night)
        ):
            error = error or "stale_or_revoked"
        job.finished_at, job.lease_expires_at = now, None
        latest = await writer.scalar(select(Note).options(selectinload(Note.links)).where(
            Note.user_id == user_id, Note.id == note.id))
        if not error and (not latest or latest.source_sync_state in {"missing", "conflict"}
                or compute_note_hash(latest.title, latest.content) != content_hash
                or await find_authoritative_material_evidence(writer, user_id, latest) != evidence):
            error = "source_changed"
        job.status = "failed" if error else "completed"
        job.result = {"usage": {"run_model_calls": max(1, model_calls),
            "run_estimated_total_tokens": max(estimate, actual_tokens),
            "run_actual_usage_calls": actual_usage_calls, "run_actual_total_tokens": actual_tokens,
            "run_configured_cost_usd": cost}, "error": error, "failure_code": failure_code or error,
            "provider_fingerprint": config_fp}
        if error:
            return existing
        current = await writer.scalar(identity)
        if current and (not force or current.status != "no_issue"):
            return current
        record = current or NoteDiagnosisRecord(user_id=user_id, note_id=note.id,
                                                 note_content_hash=content_hash, created_at=now)
        _apply_diagnosis(record, latest, evidence, parsed)
        writer.add(record)
        await writer.flush()
        return record


_EVIDENCE_NOISE_RE = re.compile(r"[\s，。！？；、,.!?;:：\"'“”‘’()（）\[\]【】\-—…]+")


def _read_provider_usage(provider) -> tuple[int, float, bool]:
    try:
        usage = provider.get_last_usage()
    except Exception:
        return 0, 0.0, False
    if not isinstance(usage, dict):
        return 0, 0.0, False
    tokens = max(0, int(usage.get("total_tokens") or 0))
    cost = max(0.0, float(usage.get("configured_cost_usd") or 0.0))
    return tokens, cost, tokens > 0


def _material_evidence_grounded(material_evidence: str, excerpt: str) -> bool:
    """Allow a model quote to combine multiple source sentences (possibly across pages)."""
    evidence = (material_evidence or "").strip()
    source = (excerpt or "").strip()
    if not evidence or not source:
        return False
    evidence_key = _EVIDENCE_NOISE_RE.sub("", evidence).lower()
    source_key = _EVIDENCE_NOISE_RE.sub("", source).lower()
    if len(evidence_key) < 6:
        return False
    if evidence_key in source_key:
        return True
    pieces = [
        _EVIDENCE_NOISE_RE.sub("", piece).lower()
        for piece in re.split(r"(?<=[。！？!?；;\n])", evidence)
    ]
    pieces = [piece for piece in pieces if len(piece) >= 6]
    return bool(pieces) and all(piece in source_key for piece in pieces)


def _diagnosis_retry_needed(parsed: dict, evidence: dict) -> bool:
    if parsed.get("has_issue") is not True:
        return False
    issue_type = str(parsed.get("issue_type") or "none").strip().lower()
    if issue_type == "none" or issue_type not in VALID_ISSUE_TYPES:
        return False
    probe = sanitize_socratic_probe(str(parsed.get("socratic_probe") or ""))
    mat_evidence = str(parsed.get("material_evidence") or "").strip()[:360] or None
    if mat_evidence and mat_evidence not in evidence["excerpt"]:
        mat_evidence = mat_evidence.rstrip("。.!！")
    return not (probe and mat_evidence
                and _material_evidence_grounded(mat_evidence, evidence["excerpt"]))


def _apply_diagnosis(record, note, evidence, parsed):
    has_issue = parsed["has_issue"]
    issue_type = str(parsed.get("issue_type") or "none").strip().lower()
    if issue_type not in VALID_ISSUE_TYPES:
        issue_type = "none"

    probe = sanitize_socratic_probe(str(parsed.get("socratic_probe") or "")) if has_issue else None
    note_excerpt = str(parsed.get("note_excerpt") or "").strip()[:280] or None
    mat_evidence = str(parsed.get("material_evidence") or "").strip()[:360] or None
    if mat_evidence and mat_evidence not in evidence["excerpt"]:
        trimmed = mat_evidence.rstrip("。.!！")
        if trimmed and trimmed in evidence["excerpt"]:
            mat_evidence = trimmed
    gap_summary = str(parsed.get("internal_gap_summary") or "").strip()[:300] or None

    note_source = f"{note.title or ''}\n{note.content or ''}"
    mat_grounded = bool(mat_evidence and _quote_grounded_in_text(evidence["excerpt"], mat_evidence))
    # Reject fabricated note excerpts instead of silently discarding them and surfacing the probe.
    note_grounded = (note_excerpt is None) or _quote_grounded_in_text(note_source, note_excerpt)

    # Require grounded material evidence, non-fabricated note excerpt, and a clean Socratic probe.
    if not (has_issue and issue_type != "none" and probe and mat_grounded and note_grounded):
        status = "no_issue"
        issue_type = "none"
        probe = None
        mat_evidence = None
        note_excerpt = None
    else:
        status = "probe_ready"

    record.note_title = (note.title or "未命名笔记")[:200]
    record.status = status
    record.issue_type = issue_type
    record.note_excerpt = note_excerpt
    record.material_id = evidence["material_id"]
    record.material_title = evidence["material_title"][:255]
    record.material_evidence = mat_evidence
    record.socratic_probe = probe
    record.internal_gap_summary = gap_summary


async def diagnose_recent_notes_for_user(
    db: AsyncSession,
    user_id: int,
    *,
    lookback_hours: int = 48,
    limit: int = 5,
    allow_llm: bool = True,
) -> dict[str, Any]:
    """扫描用户近期新建/修改的个人笔记并生成次日苏格拉底探针（幂等去重）。"""
    since = utc_now_db() - timedelta(hours=max(1, lookback_hours))
    sessions = async_sessionmaker(db.bind, expire_on_commit=False)
    async with sessions() as reader:
        if not await _diagnosis_zone(reader, user_id):
            return {"scanned": 0, "probes_created": 0, "probes": []}
        notes = list(await reader.scalars(select(Note).where(Note.user_id == user_id,
            or_(Note.updated_at >= since, Note.created_at >= since),
            or_(Note.source_sync_state.is_(None), Note.source_sync_state == "active"))
            .order_by(Note.updated_at.desc(), Note.id.desc()).limit(max(1, limit))))
        prior = {(row.note_id, row.note_content_hash): row for row in await reader.scalars(
            select(NoteDiagnosisRecord).where(NoteDiagnosisRecord.user_id == user_id,
                NoteDiagnosisRecord.note_id.in_([n.id for n in notes])))}
    scanned = 0
    probes_created = 0
    ready_records: list[NoteDiagnosisRecord] = []

    for note in notes:
        content = (note.content or "").strip()
        if len(content) < MIN_NOTE_CHARS:
            continue
        content_hash = compute_note_hash(note.title, content)
        already = prior.get((note.id, content_hash))
        if already is not None:
            if already.status == "probe_ready" and already.socratic_probe:
                ready_records.append(already)
            continue

        scanned += 1
        rec = await diagnose_note(db, user_id, note, force=False, allow_llm=allow_llm)
        if rec is not None and rec.status == "probe_ready" and rec.socratic_probe:
            probes_created += 1
            ready_records.append(rec)

    return {
        "scanned": scanned,
        "probes_created": probes_created,
        "probes": [serialize_diagnosis_probe(r) for r in ready_records],
    }


async def list_active_note_probes(
    db: AsyncSession,
    user_id: int,
    *,
    limit: int = 3,
    max_age_days: int = 7,
    now: datetime | None = None,
    primary: dict | None = None,
    include_surfaced: bool = False,
) -> list[NoteDiagnosisRecord]:
    """Read-only prep candidates, never a second intervention or evidence of failure.

    When ``include_surfaced=False`` (proactive push), returns only fresh ``probe_ready``
    records subject to full intervention cooldowns so interrupted probes never duplicate
    notifications. When ``include_surfaced=True`` (explicit learner recovery), also allows
    resuming unanswered ``surfaced`` probes while strictly excluding ``dismissed``/``resolved``.
    """
    moment = to_db_utc(now) if now else utc_now_db()
    primary = primary or {}
    if not include_surfaced and (
        limit <= 0 or primary.get("priority_tier") == "P1" or primary.get("kind") == "review_due"
    ):
        return []
    if limit <= 0:
        return []
    pref = await db.get(CoachPreference, user_id)
    zone = (pref.time_zone if pref else None) or "UTC"
    if pref and (
        not pref.enabled
        or not pref.sleep_consolidation_enabled
        or not pref.ai_judgement_enabled
        or (
            not include_surfaced
            and is_quiet_time(moment, time_zone=zone, start=pref.quiet_hours_start, end=pref.quiet_hours_end)
        )
    ):
        return []
    allowed_statuses = ("probe_ready", "surfaced") if include_surfaced else ("probe_ready",)
    stmt = _valid_probe_query(user_id, moment, max_age_days).where(
        NoteDiagnosisRecord.status.in_(allowed_statuses)
    )
    if primary.get("material_id"):
        stmt = stmt.where(NoteDiagnosisRecord.material_id == primary["material_id"])
    if primary.get("chapter_id"):
        stmt = stmt.where(or_(Note.chapter_id == primary["chapter_id"], Note.id.in_(select(NoteLink.note_id).where(
            NoteLink.link_type == "chapter", NoteLink.link_id == primary["chapter_id"]))))
    if primary.get("goal_id"):
        goal = await db.scalar(select(Goal).where(Goal.user_id == user_id, Goal.id == primary["goal_id"],
                                                  Goal.status == "active"))
        if goal is None:
            return []
        linked = select(NoteLink.note_id).where(NoteLink.link_type == "goal", NoteLink.link_id == goal.id)
        unbound = ~select(NoteLink.id).where(NoteLink.note_id == Note.id, NoteLink.link_type == "goal").exists()
        stmt = stmt.where(or_(Note.id.in_(linked), unbound & (Note.material_id == goal.material_id)
                             & (NoteDiagnosisRecord.material_id == goal.material_id)))
    if primary.get("conversation_id") and not primary.get("material_id") and not primary.get("goal_id"):
        stmt = stmt.where(Note.id.in_(select(NoteLink.note_id).where(
            NoteLink.link_type == "conversation", NoteLink.link_id == primary["conversation_id"])))
    rows = (await db.execute(stmt.order_by(NoteDiagnosisRecord.created_at.desc(), NoteDiagnosisRecord.id.desc()))).all()
    if not rows:
        return []
    blocked = await intervention_blocks(db, user_id, moment, time_zone=zone, primary=primary)
    if not include_surfaced and "note_diag" in blocked:
        return []
    identities = await note_intents(db, user_id, {row.note_id for row, *_ in rows})
    active: list[NoteDiagnosisRecord] = []
    seen = set(blocked)
    for row, title, content, material, preview in rows:
        keys = identities[row.note_id]
        if include_surfaced and row.status == "surfaced":
            # Recovery of an already-opened unanswered probe bypasses only its own surfaced cooldown,
            # while still honoring dismissed / resolved / primary_action blocks.
            hard_blocked = {
                k for k in keys
                if blocked.get(k) in {"intent_dismissed", "primary_action_selected"}
            }
            if hard_blocked:
                continue
        elif not keys.isdisjoint(seen):
            continue
        if not await _valid_probe_live(db, row, title, content, material, preview):
            continue
        seen.update(keys)
        active.append(row)
        if len(active) >= limit:
            break
    return active


def _valid_probe_query(user_id: int, moment: datetime, max_age_days: int = 7):
    return (select(NoteDiagnosisRecord, Note.title, Note.content, Material, func.substr(Material.content, 1, 16000))
            .options(load_only(Material.id, Material.title, Material.doc_role, Material.doc_role_source,
                               Material.file_hash, Material.content_status))
            .join(Note, Note.id == NoteDiagnosisRecord.note_id)
            .join(Material, Material.id == NoteDiagnosisRecord.material_id)
            .where(NoteDiagnosisRecord.user_id == user_id, Note.user_id == user_id, Material.user_id == user_id,
                   or_(Note.source_sync_state.is_(None), Note.source_sync_state == "active"),
                   or_(Material.updated_at.is_(None), Material.updated_at <= NoteDiagnosisRecord.created_at),
                   NoteDiagnosisRecord.socratic_probe.is_not(None), NoteDiagnosisRecord.material_evidence.is_not(None),
                   NoteDiagnosisRecord.created_at.between(moment - timedelta(days=max_age_days), moment)))


def _valid_probe(row, title, content, material, preview) -> bool:
    note_source = f"{title or ''}\n{content or ''}"
    mat_text = preview or ""
    if not (
        can_corroborate(material, body=mat_text, note_text=content)
        and row.material_evidence
        and row.material_evidence.strip()
        and compute_note_hash(title, content) == row.note_content_hash
        and sanitize_socratic_probe(row.socratic_probe)
    ):
        return False
    if row.note_excerpt and not _quote_grounded_in_text(note_source, row.note_excerpt):
        return False
    if not _quote_grounded_in_text(mat_text, row.material_evidence):
        return False
    return True


async def _valid_probe_live(db: AsyncSession, row, title, content, material, preview) -> bool:
    """Re-verify note quote, material quote, and source version against live DB content.

    Catches same-second material edits (where ``updated_at == created_at``), fabricated
    quotes, and multi-chapter books whose body resides in ``Chapter.content``.
    """
    live_body = preview or ""
    if not live_body or not _quote_grounded_in_text(live_body, row.material_evidence):
        mat_row = await db.get(Material, int(row.material_id)) if row.material_id else None
        if mat_row is None or int(mat_row.user_id) != int(row.user_id):
            return False
        live_body = await _load_material_body(db, mat_row)
    return _valid_probe(row, title, content, material, live_body)


async def get_recoverable_note_probe(
    db: AsyncSession,
    user_id: int,
    probe_id: int,
    *,
    now: datetime | None = None,
    max_age_days: int = 7,
) -> Optional[NoteDiagnosisRecord]:
    """Fetch a single live-verified ``probe_ready`` or unanswered ``surfaced`` probe for explicit resume."""
    moment = to_db_utc(now) if now else utc_now_db()
    pref = await db.get(CoachPreference, user_id)
    if pref and (not pref.enabled or not pref.sleep_consolidation_enabled or not pref.ai_judgement_enabled):
        return None
    result = (
        await db.execute(
            _valid_probe_query(user_id, moment, max_age_days)
            .where(
                NoteDiagnosisRecord.id == int(probe_id),
                NoteDiagnosisRecord.status.in_(("probe_ready", "surfaced")),
            )
            .execution_options(populate_existing=True)
        )
    ).one_or_none()
    if not result:
        return None
    return result[0] if await _valid_probe_live(db, *result) else None


async def _locked_probe(db, user_id, probe_id, now):
    await lock_user_mutation(db, user_id)
    pref = await db.get(CoachPreference, user_id)
    if pref and (not pref.enabled or not pref.sleep_consolidation_enabled or not pref.ai_judgement_enabled):
        return None
    result = (await db.execute(_valid_probe_query(user_id, now).where(NoteDiagnosisRecord.id == probe_id)
                               .execution_options(populate_existing=True))).one_or_none()
    return result[0] if result and await _valid_probe_live(db, *result) else None


async def update_note_probe_status(
    db: AsyncSession,
    user_id: int,
    probe_id: int,
    new_status: str,
) -> Optional[NoteDiagnosisRecord]:
    """Navigation is never an answer, including the legacy /resolve request."""
    if new_status not in {"surfaced", "dismissed"}:
        raise ValueError("invalid_note_probe_transition")
    now = utc_now_db()
    row = await _locked_probe(db, user_id, probe_id, now)
    if row is None or row.status not in {"probe_ready", "surfaced", new_status}:
        return None
    if new_status == "surfaced" and not await _diagnosis_zone(db, user_id):
        return None
    row.status = new_status
    row.surfaced_at = row.surfaced_at or now
    await db.flush()
    return row


async def answer_note_probe(db: AsyncSession, user_id: int, *, hook_id: str, conversation_id: int,
                            turn_id: str, user_answer: str, prompt_question: str | None) -> dict:
    """Verify the persisted, quoted opening turn before consuming a note candidate."""
    from app.models.chat import ChatConversation, ChatMessage
    from app.models.learning_event import LearningEvent
    from app.services.coach_action_attempt_service import record_opening_probe_answer
    from app.services.learning_event_service import CanonicalEventType

    match = re.fullmatch(r"chk:note_diag:([1-9][0-9]{0,17})", hook_id)
    if not match or not user_answer.strip() or not prompt_question:
        raise ValueError("invalid_note_probe_answer")
    now = utc_now_db()
    row = await _locked_probe(db, user_id, int(match[1]), now)
    if (row is None or row.status not in {"probe_ready", "surfaced", "resolved"}
            or prompt_question not in {row.socratic_probe, row.socratic_probe[:140]}):
        raise ValueError("stale_note_probe")
    message = await db.scalar(select(ChatMessage.content).join(ChatConversation).where(
        ChatConversation.user_id == user_id, ChatConversation.is_archived.is_(False),
        ChatConversation.id == conversation_id, ChatMessage.turn_id == turn_id,
        ChatMessage.role == "user", ChatMessage.status == "completed", ChatMessage.created_at >= row.created_at))
    heading, _, response = (message or "").partition("\n\n")
    answer = user_answer.strip()
    prefix = response.strip().removesuffix(answer)
    # The composer can insert quoted excerpts and an optional context label
    # before the user's text. A suffix of an unrelated message isn't a reply.
    bound_answer = not prefix or prefix.endswith("\n\n") or re.search(r"(?:^|\n\n)关于「[^\n]+」：$", prefix)
    if (heading not in {f"> 教练开场问题：{prompt_question}", f"> Coach opening prompt：{prompt_question}"}
            or not response.strip().endswith(answer) or not bound_answer or answer == prompt_question
            or answer.casefold().strip("。.!！") in {"skip", "pass", "later", "跳过", "略过", "先略过", "稍后", "暂不探讨"}
            or not any(line.strip() and not line.lstrip().startswith(">") for line in answer.splitlines())):
        raise ValueError("unverified_note_probe_answer")
    previous = await db.scalar(select(LearningEvent).where(
        LearningEvent.user_id == user_id, LearningEvent.event_type == CanonicalEventType.COACH_PROBE_ANSWERED,
        LearningEvent.event_data["turn_id"].as_string() == turn_id))
    if previous is not None and (previous.event_data.get("hook_id") != hook_id
                                 or previous.event_data.get("conversation_id") != conversation_id):
        raise ValueError("probe_turn_already_used")
    if row.status == "resolved" and previous is None:
        raise ValueError("note_probe_already_answered")
    result = await record_opening_probe_answer(db, user_id, hook_id=hook_id, conversation_id=conversation_id,
                                               turn_id=turn_id, user_answer=user_answer, now=now)
    # The note comparison can be expanded before submission. It is a response,
    # not evidence that the learner answered independently or passed a test.
    if not result["idempotent"]:
        event = await db.get(LearningEvent, result["event_id"])
        event.event_data = {**event.event_data, "hint_exposure": "unknown"}
    result["hint_exposure"] = "unknown"
    row.surfaced_at = row.surfaced_at or now
    row.resolved_at = row.resolved_at or now
    row.status = "resolved"
    await db.flush()
    return result


def serialize_diagnosis_probe(row: NoteDiagnosisRecord) -> dict[str, Any]:
    return {
        "id": int(row.id),
        "note_id": int(row.note_id),
        "note_title": row.note_title,
        "issue_type": row.issue_type,
        "status": row.status,
        "note_excerpt": row.note_excerpt,
        "material_id": row.material_id,
        "material_title": row.material_title,
        "material_evidence": row.material_evidence,
        "socratic_probe": row.socratic_probe,
        "created_at": to_utc_iso(row.created_at) if row.created_at else None,
        "surfaced_at": to_utc_iso(row.surfaced_at) if row.surfaced_at else None,
        "resolved_at": to_utc_iso(row.resolved_at) if row.resolved_at else None,
    }


def _in_nightly_window(now_utc: datetime, tz_name: Optional[str]) -> bool:
    try:
        zone = ZoneInfo((tz_name or "Asia/Shanghai").strip() or "Asia/Shanghai")
    except Exception:
        zone = ZoneInfo("Asia/Shanghai")
    local_hour = to_utc(now_utc).astimezone(zone).hour
    return local_hour >= NIGHTLY_START_HOUR or local_hour < NIGHTLY_END_HOUR


NIGHTLY_ROTATION_CURSOR_KEY = "nightly_note_diagnosis_cursor_uid"


async def run_nightly_note_diagnosis_cycle(
    session_maker,
    *,
    now_utc: Optional[datetime] = None,
    ignore_window: bool = False,
    batch_limit: int = 50,
    after_user_id: Optional[int] = None,
) -> dict[str, Any]:
    """按资格与轮转游标扫描近期有未处理版本笔记的用户，已处理版本不占待选名额。"""
    moment = now_utc or utc_now_db()
    since = moment - timedelta(hours=48)
    cap = max(1, int(batch_limit))
    users_checked = 0
    total_scanned = 0
    total_probes = 0
    considered_user_ids: list[int] = []

    async with session_maker() as db:
        cursor_uid = 0
        if after_user_id is not None:
            cursor_uid = max(0, int(after_user_id))
        else:
            cursor_row = await db.get(SystemSetting, NIGHTLY_ROTATION_CURSOR_KEY)
            if cursor_row is not None and str(cursor_row.value or "").strip().isdigit():
                cursor_uid = int(str(cursor_row.value).strip())

        # Load recent active notes belonging to active users + coach preferences.
        note_rows = (
            await db.execute(
                select(
                    Note.id,
                    Note.user_id,
                    Note.title,
                    Note.content,
                    CoachPreference.enabled,
                    CoachPreference.sleep_consolidation_enabled,
                    CoachPreference.ai_judgement_enabled,
                    CoachPreference.time_zone,
                )
                .join(User, User.id == Note.user_id)
                .outerjoin(CoachPreference, CoachPreference.user_id == Note.user_id)
                .where(
                    User.is_active.is_(True),
                    or_(Note.updated_at >= since, Note.created_at >= since),
                    or_(Note.source_sync_state.is_(None), Note.source_sync_state == "active"),
                    func.length(Note.content) >= MIN_NOTE_CHARS,
                )
                .order_by(Note.user_id.asc(), Note.updated_at.desc(), Note.id.desc())
            )
        ).all()

        # Filter by eligibility and local nightly window BEFORE taking the batch slice.
        candidate_notes_by_uid: dict[int, list[tuple[int, str]]] = {}
        candidate_note_ids: list[int] = []
        for nid, uid, n_title, n_content, pref_en, pref_sleep, pref_ai, pref_tz in note_rows:
            text_clean = str(n_content or "").strip()
            if len(text_clean) < MIN_NOTE_CHARS:
                continue
            if pref_en is False or pref_sleep is False or pref_ai is False:
                continue
            tz_name = str(pref_tz or "Asia/Shanghai").strip() or "Asia/Shanghai"
            if not ignore_window and not _in_nightly_window(moment, tz_name):
                continue
            uid_int = int(uid)
            bucket = candidate_notes_by_uid.setdefault(uid_int, [])
            if len(bucket) < 5:
                bucket.append((int(nid), compute_note_hash(n_title, text_clean)))
                candidate_note_ids.append(int(nid))

        # Exclude already-diagnosed (user_id, note_id, note_content_hash) versions so
        # already-processed accounts never consume candidate slots.
        processed_keys: set[tuple[int, int, str]] = set()
        if candidate_note_ids:
            # Query in bounded chunks to stay well below SQLite's bind parameter limit.
            for offset in range(0, len(candidate_note_ids), 400):
                chunk = candidate_note_ids[offset : offset + 400]
                diag_rows = (
                    await db.execute(
                        select(
                            NoteDiagnosisRecord.user_id,
                            NoteDiagnosisRecord.note_id,
                            NoteDiagnosisRecord.note_content_hash,
                        ).where(NoteDiagnosisRecord.note_id.in_(chunk))
                    )
                ).all()
                for d_uid, d_nid, d_hash in diag_rows:
                    processed_keys.add((int(d_uid), int(d_nid), str(d_hash)))

        eligible_uids = sorted(
            uid
            for uid, pairs in candidate_notes_by_uid.items()
            if any((uid, nid, chash) not in processed_keys for nid, chash in pairs)
        )

        # Round-robin rotation strictly after cursor_uid, wrapping to start if needed.
        if eligible_uids:
            after = [uid for uid in eligible_uids if uid > cursor_uid]
            before = [uid for uid in eligible_uids if uid <= cursor_uid]
            rotated = after + before
            considered_user_ids = rotated[:cap]
            next_cursor = considered_user_ids[-1] if considered_user_ids else 0
        else:
            next_cursor = 0

        if after_user_id is None:
            cursor_row = await db.get(SystemSetting, NIGHTLY_ROTATION_CURSOR_KEY)
            if cursor_row is None:
                db.add(SystemSetting(key=NIGHTLY_ROTATION_CURSOR_KEY, value=str(next_cursor)))
            else:
                cursor_row.value = str(next_cursor)
            await db.commit()

    for uid in considered_user_ids:
        try:
            async with session_maker() as db:
                tz_name = await _diagnosis_zone(db, int(uid))
                if not tz_name:
                    continue
                if not ignore_window and not _in_nightly_window(moment, tz_name):
                    continue
                users_checked += 1
                await db.commit()
                res = await diagnose_recent_notes_for_user(db, int(uid), lookback_hours=48, limit=5)
                total_scanned += res["scanned"]
                total_probes += res["probes_created"]
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            logger.warning("Nightly note diagnosis failed for user #%s: %s", uid, exc)

    return {
        "users_checked": users_checked,
        "users_considered": len(considered_user_ids),
        "considered_user_ids": considered_user_ids,
        "notes_scanned": total_scanned,
        "probes_created": total_probes,
    }


async def run_note_diagnosis_scheduler(session_maker) -> None:
    """应用生命周期内的夜间笔记诊断后台循环。"""
    await asyncio.sleep(30)
    while True:
        try:
            result = await run_nightly_note_diagnosis_cycle(session_maker)
            if result["notes_scanned"] > 0:
                logger.info(
                    "Nightly note diagnosis cycle finished: users=%d scanned=%d probes=%d",
                    result["users_checked"],
                    result["notes_scanned"],
                    result["probes_created"],
                )
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            logger.warning("Nightly note diagnosis scheduler loop error: %s", exc)
        await asyncio.sleep(SCHEDULER_POLL_SECONDS)
