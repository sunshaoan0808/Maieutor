"""Unified admission policy for staged memory decisions and near-synonym resolution."""
from __future__ import annotations

from difflib import SequenceMatcher
import hashlib
import json
import re
import unicodedata
from datetime import datetime, timedelta
from typing import Any, Literal

from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.coach import CoachPreference
from app.models.memory import MemoryDeclaration, UserMemory
from app.services.coach_time_service import local_day_utc_bounds, normalize_coach_time_zone
from app.services.distillation_policy_service import get_distillation_policy
from app.utils.utc import to_db_utc, to_utc_iso, utc_now_db

TENTATIVE_TTL_DAYS = 14
TENTATIVE_STATUS = "tentative"
TENTATIVE_PROMOTE_SIGHTINGS = 2
_DERIVED_KINDS_REQUIRING_ROOT = frozenset({
    "summary",
    "digest_summary",
    "sleep_summary",
    "wrong_question_derived",
    "anki_derived",
    "derived_chain",
})

NON_PERSONAL_ACTIVITY_KEYS = frozenset({
    "agent_recent_learning_activity",
    "agent_dominant_learning_category",
    "agent_time_investment_pattern",
})

HIDDEN_MEMORY_KEYS = frozenset({
    *NON_PERSONAL_ACTIVITY_KEYS,
    "agent_core_profile",
    "agent_learning_profile",
    "agent_memory_learning_checkpoint",
})

EVENT_TYPE_ZH: dict[str, str] = {
    "pomodoro.started": "开始专注",
    "pomodoro.completed": "完成专注",
    "pomodoro.interrupted": "中断专注",
    "pomodoro_complete": "完成专注",
    "coach.nudge.created": "教练提醒",
    "coach.nudge.shown": "展示教练提醒",
    "coach.nudge.expired": "教练提醒过期",
    "coach.nudge.snoozed": "延后教练提醒",
    "ai.question.asked": "向教练提问",
    "review.scheduled": "安排复习",
    "review.completed": "完成复习",
    "agent.action_feedback": "教练建议反馈",
    "agent.feedback": "教练建议反馈",
    "goal.created": "创建目标",
    "goal.updated": "更新目标",
    "note.created": "创建笔记",
    "note.updated": "更新笔记",
    "note_created": "创建笔记",
    "practice.answered": "练习作答",
    "question.wrong": "记录错题",
    "material_uploaded": "上传资料",
}

EVENT_CATEGORY_ZH: dict[str, str] = {
    "interaction": "互动问答",
    "study": "学习笔记",
    "practice": "专注与练习",
    "review": "复习巩固",
    "planning": "目标规划",
    "feedback": "学习反馈",
}

_NOISY_NOTE_TITLES = frozenset({
    "",
    "新笔记",
    "新建笔记",
    "未命名",
    "未命名笔记",
    "无标题",
    "无标题笔记",
    "测试笔记",
    "测试",
    "test",
    "test note",
    "untitled",
    "new note",
    "note",
})

_NOISY_NOTE_PREFIXES = (
    "测试笔记",
    "未命名",
    "无标题",
    "untitled",
    "new note",
)

_NEGATION_RE = re.compile(r"不|没|未|无|非|别|\b(?:not|never|no|without|cannot|can't)\b", re.I)
_NUMBER_RE = re.compile(r"\d+(?:\.\d+)?|[零〇一二三四五六七八九十百千万两]+")
_PUNCT_AND_SPACE_RE = re.compile(r"[\s\W_]+", re.UNICODE)
_ZH_FILLER_RE = re.compile(r"[的了呢啊吧呀着嘛地得]")


def humanize_event_type(event_type: str | None) -> str:
    raw = str(event_type or "").strip()
    return EVENT_TYPE_ZH.get(raw, "学习活动")


def humanize_event_category(category: str | None) -> str:
    raw = str(category or "").strip()
    return EVENT_CATEGORY_ZH.get(raw, "学习活动")


def is_hidden_memory_key(
    memory_key: str | None,
    *,
    category: str | None = None,
    memory_type: str | None = None,
) -> bool:
    key = str(memory_key or "").strip()
    if category in {"system", "coach_feedback"} or memory_type == "profile":
        return True
    if key in HIDDEN_MEMORY_KEYS or key.startswith("agent_learning_profile"):
        return True
    return False


def is_noisy_note_signal(title: str | None, content: str | None = None) -> bool:
    cleaned_title = " ".join(str(title or "").split()).strip()
    lowered = cleaned_title.casefold()
    if lowered in _NOISY_NOTE_TITLES:
        return True
    if any(lowered.startswith(prefix) for prefix in _NOISY_NOTE_PREFIXES):
        return True
    if content is not None:
        compact_body = "".join(str(content).split())
        if len(compact_body) < 12:
            return True
    return False


def _canonical_wording(text: str | None) -> str:
    norm = unicodedata.normalize("NFKC", str(text or "")).casefold()
    stripped = _PUNCT_AND_SPACE_RE.sub("", norm)
    return _ZH_FILLER_RE.sub("", stripped)


def is_trivial_wording_diff(left: str | None, right: str | None) -> bool:
    """Return True when two statements differ only by spacing, punctuation, or Chinese filler particles.

    Negation polarity and numeric/chapter tokens must match strictly so substantive
    changes (e.g., chapter 2 -> chapter 3, like -> dislike) are never collapsed.
    """
    a = str(left or "").strip()
    b = str(right or "").strip()
    if not a or not b:
        return False
    if " ".join(a.split()).casefold() == " ".join(b.split()).casefold():
        return True
    if _NEGATION_RE.findall(a) != _NEGATION_RE.findall(b):
        return False
    if _NUMBER_RE.findall(a) != _NUMBER_RE.findall(b):
        return False
    ca = _canonical_wording(a)
    cb = _canonical_wording(b)
    return bool(ca) and ca == cb


async def get_daily_decision_budget(
    db: AsyncSession,
    user_id: int,
    *,
    now: datetime | None = None,
) -> tuple[int, int, int]:
    """Return (daily_cap, used_today, remaining) in the user's local day."""
    observed = to_db_utc(now) if now is not None else utc_now_db()
    pref = await db.get(CoachPreference, int(user_id))
    tz = normalize_coach_time_zone(pref.time_zone if pref else "UTC")
    policy = await get_distillation_policy(db, int(user_id))
    cap = int(policy["daily_decision_cap"])
    _, day_start, day_end = local_day_utc_bounds(observed, time_zone=tz)

    staged_ids = set(
        (
            await db.scalars(
                select(UserMemory.id).where(
                    UserMemory.user_id == int(user_id),
                    UserMemory.created_at >= day_start,
                    UserMemory.created_at < day_end,
                    UserMemory.review_status == "staged",
                    UserMemory.status.in_(("active", "staged")),
                    or_(UserMemory.category.is_(None), UserMemory.category.notin_(("system", "coach_feedback"))),
                    or_(UserMemory.memory_type.is_(None), UserMemory.memory_type != "profile"),
                    or_(UserMemory.memory_key.is_(None), UserMemory.memory_key.notin_(HIDDEN_MEMORY_KEYS)),
                )
            )
        ).all()
    )
    reviewed_staged_ids = set(
        (
            await db.scalars(
                select(MemoryDeclaration.memory_id).where(
                    MemoryDeclaration.user_id == int(user_id),
                    MemoryDeclaration.created_at >= day_start,
                    MemoryDeclaration.created_at < day_end,
                    MemoryDeclaration.created_by != "user",
                    MemoryDeclaration.fact_key.notin_(HIDDEN_MEMORY_KEYS),
                    or_(
                        MemoryDeclaration.review_status == "staged",
                        MemoryDeclaration.resolution_reason.in_(
                            ("user_confirmed", "user_confirmed_replacement", "user_marked_ignored", "user_marked_inaccurate")
                        ),
                    ),
                )
            )
        ).all()
    )
    used = len(staged_ids | reviewed_staged_ids)
    remaining = max(0, cap - used)
    return cap, used, remaining


def classify_memory_autonomy_tier(
    *,
    has_conflict: bool,
    touches_locked: bool,
    high_confidence: bool = False,
    repeated_sighting: bool = False,
    explicit_user_statement: bool = False,
    objective_fact: bool = False,
    sensitive: bool = False,
) -> Literal["green", "yellow", "red"]:
    """Three-tier silent memory autonomy routing (replaces rigid daily decision caps).

    - ``red``: Genuine conflict with active fact, attempt to overwrite locked memory,
      or sensitive inference -> surfaces to user decision (never silently dropped by a cap).
    - ``green``: Clear, corroborated, explicit, or objective non-conflicting memory ->
      silently confirmed active with lossless undo.
    - ``yellow``: First-time soft inference -> silent 14-day observation pool
      (auto-promotes to green on corroboration, silently expires if unconfirmed).
    """
    if has_conflict or touches_locked or sensitive:
        return "red"
    if explicit_user_statement or objective_fact or repeated_sighting or high_confidence:
        return "green"
    return "yellow"


def values_are_consistent_sighting(left: str | None, right: str | None) -> bool:
    """Return True when two memory statements express a consistent (non-contradictory) signal."""
    a = str(left or "").strip()
    b = str(right or "").strip()
    if not a or not b:
        return False
    if is_trivial_wording_diff(a, b):
        return True
    if _NEGATION_RE.findall(a) != _NEGATION_RE.findall(b):
        return False
    if _NUMBER_RE.findall(a) != _NUMBER_RE.findall(b):
        return False
    ca = _canonical_wording(a)
    cb = _canonical_wording(b)
    if not ca or not cb:
        return False
    if ca == cb:
        return True
    if min(len(ca), len(cb)) >= 4 and (ca in cb or cb in ca):
        return True
    return SequenceMatcher(None, ca, cb).ratio() >= 0.78


def _parse_evidence_entries(raw: str | None) -> list[dict[str, Any]]:
    if not raw:
        return []
    try:
        parsed = json.loads(raw)
    except Exception:
        return []
    if isinstance(parsed, list):
        return [item for item in parsed if isinstance(item, dict)]
    if isinstance(parsed, dict):
        return [parsed]
    return []


def extract_evidence_root_id(
    entry: dict[str, Any] | None,
    *,
    source_type: str = "",
    source_id: str | None = None,
    source_conversation_id: int | None = None,
) -> str | None:
    """Derive a stable root-evidence identifier so derived copies of one event count once.

    Returns ``None`` when a derived evidence chain explicitly lacks an upstream root
    (such observations may be recorded tentatively but must never auto-promote).
    """
    item = entry if isinstance(entry, dict) else {}
    if item.get("derived_without_root") is True:
        return None
    for explicit_key in ("root_id", "root_evidence_id"):
        if explicit_key in item:
            raw_root = str(item.get(explicit_key) or "").strip()
            return raw_root[:160] if raw_root else None

    vg = str(item.get("variant_group_id") or "").strip()
    if vg:
        return f"chat_vg:{vg}"[:160]

    turn_id = str(item.get("turn_id") or "").strip()
    if turn_id:
        return f"chat_turn:{turn_id}"[:160]

    raw_mids = item.get("evidence_message_ids") or item.get("message_ids")
    if isinstance(raw_mids, (list, tuple, set)):
        clean_mids = sorted({str(int(m)) for m in raw_mids if str(m).strip().isdigit()})
        if clean_mids:
            return f"chat_msg:{','.join(clean_mids)}"[:160]
    if item.get("message_id") is not None and str(item.get("message_id")).strip().isdigit():
        return f"chat_msg:{int(item['message_id'])}"

    for id_key, prefix in (
        ("attempt_id", "attempt"),
        ("wrong_question_id", "wrong_question"),
        ("evaluation_id", "assessment"),
        ("note_id", "note"),
    ):
        raw_val = item.get(id_key)
        if raw_val is not None and str(raw_val).strip():
            return f"{prefix}:{str(raw_val).strip()}"[:160]

    src = str(item.get("source") or "").strip()
    if src:
        return f"ref:{src}"[:160]

    conv_id = item.get("conversation_id") if item.get("conversation_id") is not None else source_conversation_id
    excerpt = str(item.get("user_excerpt") or item.get("quote") or "").strip()
    if conv_id is not None and excerpt:
        digest = hashlib.sha256(excerpt.encode("utf-8")).hexdigest()[:16]
        return f"chat_excerpt:{int(conv_id)}:{digest}"

    kind = str(item.get("kind") or source_type or "").strip().lower()
    if kind in _DERIVED_KINDS_REQUIRING_ROOT:
        return None

    if conv_id is not None:
        return f"chat_conv:{int(conv_id)}"
    clean_sid = str(source_id or "").strip()
    if clean_sid:
        return f"src:{clean_sid}"[:160]
    observed_at = str(item.get("observed_at") or "").strip()
    if source_type and observed_at:
        return f"obs:{source_type}:{observed_at}"[:160]
    return None


def _collect_distinct_roots(
    entries: list[dict[str, Any]],
    *,
    source_type: str = "",
    source_id: str | None = None,
    source_conversation_id: int | None = None,
) -> set[str]:
    roots: set[str] = set()
    for item in entries:
        if not isinstance(item, dict):
            continue
        stored_roots = item.get("distinct_root_ids")
        if isinstance(stored_roots, list):
            for r in stored_roots:
                rs = str(r or "").strip()
                if rs:
                    roots.add(rs)
        root = extract_evidence_root_id(
            item,
            source_type=str(item.get("kind") or source_type or ""),
            source_id=source_id,
            source_conversation_id=source_conversation_id,
        )
        if root:
            roots.add(root)
    return roots


def _extract_sighting_count(entries: list[dict[str, Any]]) -> int:
    roots = _collect_distinct_roots(entries)
    if roots:
        return len(roots)
    best = 1
    for item in entries:
        try:
            cnt = int(item.get("sighting_count") or 0)
            if cnt > best:
                best = cnt
        except (TypeError, ValueError):
            pass
    return max(best, len(entries) if entries else 1)


async def record_or_promote_tentative_memory(
    db: AsyncSession,
    *,
    user_id: int,
    memory_key: str,
    memory_value: str,
    category: str = "general",
    confidence: float = 0.65,
    memory_kind: str = "inferred",
    importance: str = "normal",
    memory_type: str = "semantic",
    source_type: str = "silent_observer",
    source_id: str | None = None,
    source_conversation_id: int | None = None,
    material_id: int | None = None,
    evidence_entry: dict[str, Any] | None = None,
    evidence_list: list[dict[str, Any]] | None = None,
    now: datetime | None = None,
) -> tuple[UserMemory, Literal["observed_yellow", "promoted_green"]]:
    """Store a yellow-tier observation silently, or promote it to green on distinct-root corroboration."""
    from app.services.memory_declaration_service import (
        _lock_memory_fact,
        record_automatic_memory_declaration,
    )

    current = to_db_utc(now) if now is not None else utc_now_db()
    uid = int(user_id)
    key = str(memory_key or "").strip()[:100]
    val = str(memory_value or "").strip()[:2000]
    cat = str(category or "general").strip()[:50]

    await _lock_memory_fact(db, user_id=uid, fact_key=key)

    raw_entries: list[dict[str, Any]] = []
    if evidence_list:
        raw_entries.extend(dict(item) for item in evidence_list if isinstance(item, dict))
    elif evidence_entry:
        raw_entries.append(dict(evidence_entry))
    else:
        raw_entries.append({"kind": source_type, "observed_at": to_utc_iso(current)})

    new_entries: list[dict[str, Any]] = []
    incoming_roots: set[str] = set()
    for item in raw_entries:
        root_id = extract_evidence_root_id(
            item,
            source_type=source_type,
            source_id=source_id,
            source_conversation_id=source_conversation_id,
        )
        enriched = dict(item)
        if root_id:
            enriched["root_id"] = root_id
            incoming_roots.add(root_id)
        else:
            enriched["ungrounded_root"] = True
        new_entries.append(enriched)

    # Guard against promoting over user-rejected, locked, or conflicting confirmed memories.
    same_key_rows = list(
        (
            await db.scalars(
                select(UserMemory)
                .where(
                    UserMemory.user_id == uid,
                    UserMemory.memory_key == key,
                )
                .order_by(UserMemory.id.desc())
            )
        ).all()
    )
    blocked_by_user_state = any(
        (item.status in ("ignored", "inaccurate") or item.review_status == "rejected")
        or (item.status == "active" and bool(item.is_locked))
        or (
            item.status == "active"
            and item.review_status == "confirmed"
            and not values_are_consistent_sighting(item.memory_value, val)
        )
        for item in same_key_rows
    )

    tentative_rows = list(
        (
            await db.scalars(
                select(UserMemory)
                .where(
                    UserMemory.user_id == uid,
                    UserMemory.status == TENTATIVE_STATUS,
                    or_(UserMemory.expires_at.is_(None), UserMemory.expires_at > current),
                )
                .order_by(UserMemory.last_seen_at.desc(), UserMemory.id.desc())
            )
        ).all()
    )

    matched: UserMemory | None = None
    for row in tentative_rows:
        if row.memory_key == key:
            # Same key with consistent signal promotes; polarity flip resets observation cleanly.
            if values_are_consistent_sighting(row.memory_value, val):
                matched = row
                break
            if _NEGATION_RE.findall(row.memory_value or "") != _NEGATION_RE.findall(val):
                row.memory_value = val
                row.category = cat
                row.confidence = float(confidence)
                row.source_type = source_type
                if source_id:
                    row.source_id = source_id[:100]
                if source_conversation_id is not None:
                    row.source_conversation_id = source_conversation_id
                if material_id is not None:
                    row.material_id = material_id
                reset_entries = [{
                    **new_entries[0],
                    "sighting_count": 1 if incoming_roots else 0,
                    "distinct_root_ids": sorted(incoming_roots),
                    "autonomy_tier": "yellow",
                }]
                row.evidence = json.dumps(reset_entries, ensure_ascii=False)
                row.expires_at = current + timedelta(days=TENTATIVE_TTL_DAYS)
                row.last_seen_at = current
                row.updated_at = current
                await db.flush()
                return row, "observed_yellow"
            matched = row
            break
        if (row.category or "").lower() == cat.lower() and values_are_consistent_sighting(row.memory_value, val):
            matched = row
            break

    if matched is not None:
        old_entries = _parse_evidence_entries(matched.evidence)
        existing_roots = _collect_distinct_roots(
            old_entries,
            source_type=str(matched.source_type or ""),
            source_id=matched.source_id,
            source_conversation_id=matched.source_conversation_id,
        )
        net_new_roots = incoming_roots - existing_roots

        # Same-root replay, ungrounded derived chain, or user-blocked memory must NOT promote.
        if not incoming_roots or not net_new_roots or blocked_by_user_state:
            matched.last_seen_at = current
            matched.updated_at = current
            if matched.status == TENTATIVE_STATUS:
                matched.expires_at = current + timedelta(days=TENTATIVE_TTL_DAYS)
            await db.flush()
            return matched, "observed_yellow"

        distinct_roots = existing_roots | incoming_roots
        next_count = len(distinct_roots)
        net_new_entries = [
            e for e in new_entries
            if not e.get("root_id") or e.get("root_id") in net_new_roots
        ] or new_entries[:1]
        merged_entries = (old_entries + net_new_entries)[-8:]
        if next_count < TENTATIVE_PROMOTE_SIGHTINGS:
            if merged_entries:
                merged_entries[-1] = {
                    **merged_entries[-1],
                    "sighting_count": next_count,
                    "distinct_root_ids": sorted(distinct_roots),
                    "autonomy_tier": "yellow",
                }
            matched.evidence = json.dumps(merged_entries, ensure_ascii=False)
            matched.expires_at = current + timedelta(days=TENTATIVE_TTL_DAYS)
            matched.last_seen_at = current
            matched.updated_at = current
            await db.flush()
            return matched, "observed_yellow"

        if merged_entries:
            merged_entries[-1] = {
                **merged_entries[-1],
                "sighting_count": next_count,
                "distinct_root_ids": sorted(distinct_roots),
                "autonomy_tier": "green",
                "promoted_at": to_utc_iso(current),
            }
        # Keep the richer statement on promotion
        if len(val) > len(matched.memory_value or ""):
            matched.memory_value = val
        matched.category = cat or matched.category
        matched.confidence = min(0.88, max(float(matched.confidence or 0.6), float(confidence)) + 0.12)
        matched.status = "active"
        matched.review_status = "confirmed"
        matched.confirmed_by = "auto"
        matched.source_type = "auto_policy"
        if source_id:
            matched.source_id = source_id[:100]
        if source_conversation_id is not None:
            matched.source_conversation_id = source_conversation_id
        if material_id is not None and matched.material_id is None:
            matched.material_id = material_id
        matched.evidence = json.dumps(merged_entries, ensure_ascii=False)
        if matched.memory_type != "episodic":
            matched.expires_at = None
        matched.last_seen_at = current
        matched.updated_at = current
        await db.flush()
        await record_automatic_memory_declaration(
            db,
            memory=matched,
            user_id=uid,
            created_by="auto_policy",
            model_version="silent-autonomy-v1",
            observed_at=current,
            supersede_current=False,
        )
        try:
            from app.services.learner_dna_distillation_service import maybe_queue_learner_dna_distillation

            await maybe_queue_learner_dna_distillation(db, uid, trigger="memory_promoted")
        except Exception:
            pass
        return matched, "promoted_green"

    first_entries = list(new_entries[:6])
    if first_entries:
        first_entries[-1] = {
            **first_entries[-1],
            "sighting_count": len(incoming_roots) if incoming_roots else 0,
            "distinct_root_ids": sorted(incoming_roots),
            "autonomy_tier": "yellow",
        }
    row = UserMemory(
        user_id=uid,
        memory_key=key,
        memory_value=val,
        category=cat,
        confidence=float(confidence),
        status=TENTATIVE_STATUS,
        review_status=TENTATIVE_STATUS,
        confirmed_by=None,
        memory_kind=memory_kind,
        importance=importance,
        memory_type=memory_type,
        source_conversation_id=source_conversation_id,
        source_type=source_type,
        source_id=(source_id or f"tentative:{key}")[:100],
        material_id=material_id,
        evidence=json.dumps(first_entries, ensure_ascii=False),
        expires_at=current + timedelta(days=TENTATIVE_TTL_DAYS),
        is_locked=0,
        last_seen_at=current,
    )
    db.add(row)
    await db.flush()
    return row, "observed_yellow"


async def expire_stale_tentative_memories(
    db: AsyncSession,
    user_id: int | None = None,
    *,
    now: datetime | None = None,
) -> int:
    """Silently expire yellow-tier tentative memories past their 14-day observation window."""
    current = to_db_utc(now) if now is not None else utc_now_db()
    stmt = select(UserMemory).where(
        UserMemory.status == TENTATIVE_STATUS,
        UserMemory.expires_at.is_not(None),
        UserMemory.expires_at <= current,
    )
    if user_id is not None:
        stmt = stmt.where(UserMemory.user_id == int(user_id))
    rows = list((await db.scalars(stmt)).all())
    for row in rows:
        row.status = "expired"
        row.review_status = "ignored"
        row.updated_at = current
    if rows:
        await db.flush()
    return len(rows)
