"""AI-assisted Knowledge Graph concept triage (two-stage: strict rule sweep + LLM semantic judge).

Design principles:
- Two-stage purification:
  1. Stage A (0 tokens): sweep pending candidates through ``is_valid_concept_candidate`` so
     obvious worksheet shells, workflow boilerplate, filenames, and broken fragments are
     immediately rejected without spending LLM tokens.
  2. Stage B (batched LLM semantic judge): evaluate remaining pending concepts (with source
     material titles and short excerpts) in compact JSON batches (up to 35 per call) to
     auto-confirm high-confidence genuine domain concepts (backfilling a concise plain-Chinese
     definition when missing), auto-reject non-concepts, and leave genuinely ambiguous cases
     pending for human review.
- Strictly respects human authority: never touches concepts already ``confirmed`` or ``rejected``.
- Full auditability & reversibility: every AI action logs a ``ConceptAuditEvent``.
- Zero DB locks across LLM calls in the background worker; full SQLite & Ollama support via
  ``silent_ai_policy``.
"""
from __future__ import annotations

import asyncio
import json
import logging
from datetime import datetime, timedelta
from typing import Any, Literal
from uuid import uuid4

from pydantic import BaseModel, Field
from sqlalchemy import and_, exists, func, or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.ai.base import close_provider_safely
from app.ai.factory import AIProviderFactory
from app.ai.structured import parse_structured_json
from app.config import settings
from app.models.agent import AgentJob
from app.models.concept import Concept, ConceptAuditEvent, ConceptLink, ConceptSourceEvidence
from app.models.material import Material
from app.services.agent_budget_service import get_agent_kernel_daily_budget
from app.services.agent_job_recovery_service import (
    distillation_lease_seconds,
    recover_stale_distillation_jobs,
)
from app.services.concept_graph_service import (
    _audit,
    _enqueue_concept_projection,
    _enqueue_concept_projection_delete,
    is_valid_concept_candidate,
)
from app.services.silent_ai_policy import (
    call_silent_chat,
    classify_silent_ai_failure,
    get_active_ai_config_state,
    get_effective_silent_daily_limits,
    is_silent_agent_in_backoff,
    resolve_silent_timeout,
)
from app.utils.utc import to_db_utc, to_utc_iso, utc_now_db

logger = logging.getLogger(__name__)

CONCEPT_TRIAGE_AGENT = "concept_triage"
CONCEPT_TRIAGE_TASK = "triage_pending_concepts"
CONCEPT_TRIAGE_SCENARIO = "coach"
TRIAGE_BATCH_SIZE = 35
TRIAGE_MAX_BATCHES_BACKGROUND = 3
TRIAGE_MAX_BATCHES_MANUAL = 4
TRIAGE_MAX_BATCHES_MANUAL_BG = 30
TRIAGE_STATUS_RECENT_MINUTES = 10
TRIAGE_EST_SECONDS_PER_BATCH = 7
CONFIRM_CONFIDENCE_THRESHOLD = 0.78
REJECT_CONFIDENCE_THRESHOLD = 0.70
TRANSIENT_SKIP_REASONS = frozenset({"backoff", "budget_exhausted", "no_provider"})

CONCEPT_TRIAGE_SYSTEM_PROMPT = """你是严格的知识星图学科编辑，负责审核候选项是不是「值得独立学习、复述和出题检验的学科/专业核心知识点」。

请按「宁缺毋滥」的标准对每条候选逐一判定：
1. keep（是真正的知识点）：
   - 明确、独立、可复述的学科概念、定理、公式名称、方法、架构、机制、算法、核心原则或专业术语。
   - 正例：「基本不等式」「作差法」「不等式的性质」「实数大小的比较」「KV Cache」「倒数排名融合 RRF」「反向传播」「上下文工程」「条件概率」「贝叶斯定理」「CAP 定理」。
   - 如果某条判为 keep 且原简述为空，请在 description 里补一句 15~45 字的大白话通俗释义（说清楚它是什么、解决什么问题）。
2. reject（不是知识点，果断淘汰）：
   - 题型壳子、题干碎片、选项或解题套话（如「单选题」「多选题」「填空题」「解答题」「故选」「下列不等式正确的是」「对于C」「则最大值为」「典例1」「题型01」）。
   - 学校名、考试年份、期中/期末/联考/校考标签。
   - 文档目录、学习流程说明、面试/自测指南、章节分篇或编号标签（如「本次状态」「环境与版本」「练习方式」「复习原则」「缺口清单」「自测记录模板」「分类目录」「模板 A」「五维评分」「多轮追问」「记录缺口」「按书籍章节查题」「给本地 AI 或检索程序」「面试补充与自测」「AI 学习与自测指南」「简化1」「观察2」）。
   - 动宾结构的操作任务、工程实操或教程步骤标题（如「维护已上线的 Agent」「构建多层感知机」「调用现代深度学习框架」「部署生产环境」「搭建开发环境」「排查线上故障」）。
   - 完整疑问句或陈述句片段（如「为什么必须做混合检索」「如何处理中英文语义等价」「答案是否正确使用它」「是否足以回答」「检查顺序可以是」「一种常见的写法为」「检测模式不需要整张图像」「下采样不影响模式检测」）。
   - 文件名、文件格式名、孤立编程语言关键字或 URL 协议前缀（如「questions.json」「README.md」「PDF」「DOCX」「if」「else」「return」「import」「http」「https」「localhost」）。
   - 过于宽泛无独立学科内涵的元词（如「入门」「评测」「范围」「总结」「前言」「例子」「工具」「配置」）。
   - 数学公式残片、单个代数变量表达式或应用题人名故事句（如「ac」「cdot」「b-a」「刘老师沿着某公园的环形道」）。
   - 把多个不相关主题用顿号拼接的章节目录句（如「2. KV Cache、量化与上下文预算」）。
3. uncertain（边界模糊）：
   - 仅当实在无法根据名称和上下文判断是否属于专业知识点时才标 uncertain，保持待用户决定。

严格只输出合法 JSON 对象，不要输出任何额外解释或 Markdown 代码块以外的文字：
{
  "items": [
    {
      "id": 123,
      "verdict": "keep" | "reject" | "uncertain",
      "confidence": 0.92,
      "reason": "不超过25字的简短中文理由",
      "description": "仅 verdict 为 keep 时可选填的一句话大白话释义，否则为 null"
    }
  ]
}"""


class ConceptTriageVerdict(BaseModel):
    id: int
    verdict: Literal["keep", "reject", "uncertain"]
    confidence: float = Field(default=0.8, ge=0.0, le=1.0)
    reason: str = Field(default="", max_length=120)
    description: str | None = Field(default=None, max_length=240)


class ConceptTriageBatchOutput(BaseModel):
    items: list[ConceptTriageVerdict] = Field(default_factory=list)


def _sanitize_batch_output(raw: Any) -> dict[str, Any]:
    if not isinstance(raw, dict):
        return {"items": []}
    raw_items = raw.get("items")
    if not isinstance(raw_items, list):
        return {"items": []}
    cleaned: list[dict[str, Any]] = []
    seen: set[int] = set()
    for item in raw_items:
        if not isinstance(item, dict):
            continue
        try:
            cid = int(item.get("id"))
        except (TypeError, ValueError):
            continue
        if cid <= 0 or cid in seen:
            continue
        verdict = str(item.get("verdict") or "").strip().lower()
        if verdict in ("confirm", "confirmed", "valid", "yes", "true"):
            verdict = "keep"
        elif verdict in ("rejected", "invalid", "no", "false", "noise", "drop"):
            verdict = "reject"
        elif verdict not in ("keep", "reject", "uncertain"):
            verdict = "uncertain"
        try:
            conf = float(item.get("confidence", 0.8))
        except (TypeError, ValueError):
            conf = 0.8
        conf = max(0.0, min(1.0, conf))
        reason = str(item.get("reason") or "").strip()[:120]
        raw_desc = item.get("description")
        desc = str(raw_desc).strip()[:240] if isinstance(raw_desc, str) and raw_desc.strip() else None
        if desc and desc.lower() in ("null", "none", "n/a", "-"):
            desc = None
        seen.add(cid)
        cleaned.append({
            "id": cid,
            "verdict": verdict,
            "confidence": conf,
            "reason": reason,
            "description": desc,
        })
    return {"items": cleaned}


def _pending_concept_stmt(
    user_id: int,
    *,
    material_id: int | None = None,
    skip_previously_uncertain: bool = False,
):
    uid = int(user_id)
    stmt = select(Concept).where(
        Concept.user_id == uid,
        Concept.review_status == "pending",
    )
    if material_id is not None and int(material_id) > 0:
        mid = int(material_id)
        in_evidence = exists(
            select(ConceptSourceEvidence.id).where(
                ConceptSourceEvidence.user_id == uid,
                ConceptSourceEvidence.concept_id == Concept.id,
                ConceptSourceEvidence.source_type == "material",
                ConceptSourceEvidence.source_id == mid,
            )
        )
        in_links = exists(
            select(ConceptLink.id).where(
                ConceptLink.user_id == uid,
                ConceptLink.concept_id == Concept.id,
                ConceptLink.target_type == "material",
                ConceptLink.target_id == mid,
            )
        )
        stmt = stmt.where(or_(in_evidence, in_links))
    if skip_previously_uncertain:
        already_uncertain = exists(
            select(ConceptAuditEvent.id).where(
                ConceptAuditEvent.user_id == uid,
                ConceptAuditEvent.concept_id == Concept.id,
                ConceptAuditEvent.operation == "ai_triaged_uncertain",
            )
        )
        stmt = stmt.where(~already_uncertain)
    return stmt.order_by(Concept.id.asc())


async def _load_concept_contexts(
    db: AsyncSession,
    user_id: int,
    concept_ids: list[int],
) -> dict[int, dict[str, Any]]:
    """Attach source material title and short excerpt for each concept."""
    if not concept_ids:
        return {}
    uid = int(user_id)
    ev_rows = (
        await db.execute(
            select(ConceptSourceEvidence)
            .where(
                ConceptSourceEvidence.user_id == uid,
                ConceptSourceEvidence.concept_id.in_(concept_ids),
            )
            .order_by(ConceptSourceEvidence.id.desc())
        )
    ).scalars().all()
    excerpts: dict[int, str] = {}
    material_ids_by_concept: dict[int, int] = {}
    for ev in ev_rows:
        cid = int(ev.concept_id)
        if cid not in excerpts and ev.excerpt:
            excerpts[cid] = str(ev.excerpt).strip()[:140]
        if cid not in material_ids_by_concept and ev.source_type == "material" and ev.source_id:
            material_ids_by_concept[cid] = int(ev.source_id)

    missing_mids = [cid for cid in concept_ids if cid not in material_ids_by_concept]
    if missing_mids:
        link_rows = (
            await db.execute(
                select(ConceptLink.concept_id, ConceptLink.target_id)
                .where(
                    ConceptLink.user_id == uid,
                    ConceptLink.concept_id.in_(missing_mids),
                    ConceptLink.target_type == "material",
                )
            )
        ).all()
        for cid, mid in link_rows:
            material_ids_by_concept.setdefault(int(cid), int(mid))

    titles_by_mid: dict[int, str] = {}
    mids = sorted(set(material_ids_by_concept.values()))
    if mids:
        m_rows = (
            await db.execute(
                select(Material.id, Material.title).where(
                    Material.user_id == uid,
                    Material.id.in_(mids),
                )
            )
        ).all()
        for mid, title in m_rows:
            titles_by_mid[int(mid)] = str(title or "").strip()[:80]

    out: dict[int, dict[str, Any]] = {}
    for cid in concept_ids:
        mid = material_ids_by_concept.get(cid)
        out[cid] = {
            "material_title": titles_by_mid.get(mid, "") if mid else "",
            "excerpt": excerpts.get(cid, ""),
        }
    return out


async def _set_pending_evidence_status(
    db: AsyncSession,
    user_id: int,
    concept_id: int,
    next_status: str,
) -> None:
    rows = (
        await db.execute(
            select(ConceptSourceEvidence).where(
                ConceptSourceEvidence.user_id == int(user_id),
                ConceptSourceEvidence.concept_id == int(concept_id),
                ConceptSourceEvidence.review_status == "pending",
            )
        )
    ).scalars().all()
    for row in rows:
        row.review_status = next_status


async def _apply_rule_sweep(
    db: AsyncSession,
    user_id: int,
    pending_rows: list[Concept],
) -> tuple[list[Concept], list[int]]:
    """Stage A: 0-token deterministic sweep using strict ``is_valid_concept_candidate``."""
    uid = int(user_id)
    survivors: list[Concept] = []
    rejected_ids: list[int] = []
    for row in pending_rows:
        if row.review_status != "pending":
            continue
        if not is_valid_concept_candidate(row.name):
            row.review_status = "rejected"
            rejected_ids.append(int(row.id))
        else:
            survivors.append(row)
    if rejected_ids:
        for offset in range(0, len(rejected_ids), 500):
            chunk = rejected_ids[offset : offset + 500]
            await db.execute(
                update(ConceptSourceEvidence)
                .where(
                    ConceptSourceEvidence.user_id == uid,
                    ConceptSourceEvidence.concept_id.in_(chunk),
                    ConceptSourceEvidence.review_status == "pending",
                )
                .values(review_status="rejected")
            )
        db.add_all(
            [
                ConceptAuditEvent(
                    user_id=uid,
                    concept_id=cid,
                    operation="ai_triaged_reject",
                    actor="ai_triage_rule",
                    payload={"reason": "规则快筛：非知识点结构或噪声片段", "confidence": 1.0},
                )
                for cid in rejected_ids
            ]
        )
        for cid in rejected_ids:
            await _enqueue_concept_projection_delete(db, user_id=uid, concept_id=cid)
        await db.flush()
    return survivors, rejected_ids


async def sweep_invalid_pending_concepts(
    db: AsyncSession,
    user_id: int,
    *,
    material_id: int | None = None,
) -> list[int]:
    """Zero-token Stage A sweep over ALL pending concepts for ``user_id`` (no row cap).

    Rejects pending rows failing ``is_valid_concept_candidate``, updates their pending
    source evidence, logs ``ConceptAuditEvent`` rows, and enqueues projection deletes.
    Strictly leaves ``confirmed`` and already ``rejected`` concepts untouched.
    """
    uid = int(user_id)
    pending_rows = list(
        (await db.scalars(_pending_concept_stmt(uid, material_id=material_id))).all()
    )
    if not pending_rows:
        return []
    _, rejected_ids = await _apply_rule_sweep(db, uid, pending_rows)
    return rejected_ids


def _build_triage_user_prompt(items: list[dict[str, Any]]) -> str:
    lines = [f"请判断以下 {len(items)} 条候选项中哪些是真正的知识点，哪些不是知识点：\n"]
    for item in items:
        parts = [f"- id={item['id']} | 名称={item['name']}"]
        if item.get("description"):
            parts.append(f"现有简述={item['description']}")
        if item.get("material_title"):
            parts.append(f"来源资料={item['material_title']}")
        if item.get("excerpt"):
            parts.append(f"摘录={item['excerpt']}")
        lines.append(" | ".join(parts))
    return "\n".join(lines)


async def _judge_batch_with_llm(
    provider: Any,
    batch_items: list[dict[str, Any]],
) -> list[ConceptTriageVerdict]:
    prompt_body = _build_triage_user_prompt(batch_items)
    timeout = resolve_silent_timeout(
        provider,
        default_timeout=max(45.0, float(getattr(settings, "SILENT_DISTILLATION_TIMEOUT_SECONDS", 120.0))),
        local_timeout=float(getattr(settings, "SILENT_LOCAL_DISTILLATION_TIMEOUT_SECONDS", 420.0)),
    )
    reasoning_budget = max(4800, int(getattr(settings, "SILENT_DISTILLATION_REASONING_MAX_TOKENS", 16384)))
    raw_reply = await call_silent_chat(
        provider,
        [{"role": "user", "content": prompt_body}],
        system_prompt=CONCEPT_TRIAGE_SYSTEM_PROMPT,
        temperature=0.1,
        base_max_tokens=2000,
        reasoning_max_tokens=reasoning_budget,
        timeout=timeout,
    )
    parsed = parse_structured_json(raw_reply)
    validated = ConceptTriageBatchOutput.model_validate(_sanitize_batch_output(parsed))
    return validated.items


async def _apply_llm_verdicts(
    db: AsyncSession,
    user_id: int,
    verdicts: list[ConceptTriageVerdict],
) -> dict[str, list[int]]:
    """Persist LLM verdicts on still-pending concepts (never overrides manual edits)."""
    uid = int(user_id)
    confirmed_ids: list[int] = []
    rejected_ids: list[int] = []
    uncertain_ids: list[int] = []
    if not verdicts:
        return {"confirmed_ids": confirmed_ids, "rejected_ids": rejected_ids, "uncertain_ids": uncertain_ids}

    id_list = [int(v.id) for v in verdicts]
    rows_by_id = {
        int(c.id): c
        for c in (
            await db.scalars(
                select(Concept).where(
                    Concept.user_id == uid,
                    Concept.id.in_(id_list),
                    Concept.review_status == "pending",
                )
            )
        ).all()
    }

    for v in verdicts:
        concept = rows_by_id.get(int(v.id))
        if concept is None:
            continue
        cid = int(concept.id)
        if v.verdict == "reject" and v.confidence >= REJECT_CONFIDENCE_THRESHOLD:
            concept.review_status = "rejected"
            await _set_pending_evidence_status(db, uid, cid, "rejected")
            await _audit(
                db,
                uid,
                cid,
                "ai_triaged_reject",
                actor="ai_triage",
                payload={"reason": v.reason or "AI 判定为非知识点", "confidence": round(v.confidence, 3)},
            )
            await _enqueue_concept_projection_delete(db, user_id=uid, concept_id=cid)
            rejected_ids.append(cid)
        elif v.verdict == "keep" and v.confidence >= CONFIRM_CONFIDENCE_THRESHOLD:
            concept.review_status = "confirmed"
            if (not concept.description or not concept.description.strip()) and v.description:
                concept.description = v.description[:500]
            await _set_pending_evidence_status(db, uid, cid, "confirmed")
            await _audit(
                db,
                uid,
                cid,
                "ai_triaged_confirm",
                actor="ai_triage",
                payload={"reason": v.reason or "AI 判定为核心知识点", "confidence": round(v.confidence, 3)},
            )
            await _enqueue_concept_projection(db, user_id=uid, concept_id=cid)
            confirmed_ids.append(cid)
        else:
            await _audit(
                db,
                uid,
                cid,
                "ai_triaged_uncertain",
                actor="ai_triage",
                payload={"reason": v.reason or "边界模糊，留待确认", "confidence": round(v.confidence, 3)},
            )
            uncertain_ids.append(cid)

    await db.flush()
    return {
        "confirmed_ids": confirmed_ids,
        "rejected_ids": rejected_ids,
        "uncertain_ids": uncertain_ids,
    }


async def triage_pending_concepts_manual(
    db: AsyncSession,
    user_id: int,
    *,
    material_id: int | None = None,
    limit: int | None = None,
    provider: Any | None = None,
) -> dict[str, Any]:
    """On-demand two-stage AI triage triggered from the Knowledge Star Map UI.

    Always runs Stage A (0-token rule sweep) first and commits it before calling the LLM so
    no write transaction is held open across network I/O. Gracefully returns Stage A results
    if no AI provider is configured.
    """
    uid = int(user_id)
    max_ai_items = max(
        1,
        min(
            int(limit or (TRIAGE_BATCH_SIZE * TRIAGE_MAX_BATCHES_MANUAL)),
            TRIAGE_BATCH_SIZE * TRIAGE_MAX_BATCHES_MANUAL,
        ),
    )
    # 1) Stage A (0-token): sweep ALL pending concepts for this user without any row cap
    rule_rejected_ids = await sweep_invalid_pending_concepts(db, uid, material_id=material_id)
    # Commit Stage A before any network call so we never hold a DB write lock across LLM I/O
    if rule_rejected_ids:
        await db.commit()

    # 2) Slice surviving pending concepts for Stage B LLM semantic judge
    targets = list(
        (await db.scalars(_pending_concept_stmt(uid, material_id=material_id).limit(max_ai_items))).all()
    )
    total_scanned = len(rule_rejected_ids) + len(targets)
    if not rule_rejected_ids and not targets:
        return {
            "status": "completed",
            "ai_used": False,
            "scanned": 0,
            "rule_rejected": 0,
            "ai_confirmed": 0,
            "ai_rejected": 0,
            "uncertain": 0,
            "remaining_pending": 0,
            "confirmed_ids": [],
            "rejected_ids": [],
        }

    if not targets:
        remaining = int(
            (await db.scalar(select(func.count(Concept.id)).where(Concept.user_id == uid, Concept.review_status == "pending")))
            or 0
        )
        return {
            "status": "completed",
            "ai_used": False,
            "scanned": total_scanned,
            "rule_rejected": len(rule_rejected_ids),
            "ai_confirmed": 0,
            "ai_rejected": 0,
            "uncertain": 0,
            "remaining_pending": remaining,
            "confirmed_ids": [],
            "rejected_ids": rule_rejected_ids,
        }

    contexts = await _load_concept_contexts(db, uid, [int(c.id) for c in targets])
    serialized = [
        {
            "id": int(c.id),
            "name": str(c.name),
            "description": str(c.description or "").strip()[:120],
            "material_title": contexts.get(int(c.id), {}).get("material_title", ""),
            "excerpt": contexts.get(int(c.id), {}).get("excerpt", ""),
        }
        for c in targets
    ]

    owned_provider = False
    active_provider = provider
    if active_provider is None:
        try:
            active_provider = await AIProviderFactory.create_provider(
                db=db, user_id=uid, scenario=CONCEPT_TRIAGE_SCENARIO,
            )
            owned_provider = active_provider is not None
        except Exception as exc:
            logger.info("Manual concept triage falling back to rule-only user=%s err=%s", uid, type(exc).__name__)
            active_provider = None

    if active_provider is None:
        remaining = int(
            (await db.scalar(select(func.count(Concept.id)).where(Concept.user_id == uid, Concept.review_status == "pending")))
            or 0
        )
        return {
            "status": "rule_only",
            "ai_used": False,
            "scanned": total_scanned,
            "rule_rejected": len(rule_rejected_ids),
            "ai_confirmed": 0,
            "ai_rejected": 0,
            "uncertain": 0,
            "remaining_pending": remaining,
            "confirmed_ids": [],
            "rejected_ids": rule_rejected_ids,
            "message": "暂未配置可用 AI 模型，已先通过严格规则清理明显非知识点。",
        }

    all_confirmed: list[int] = []
    all_ai_rejected: list[int] = []
    all_uncertain: list[int] = []
    had_error = False
    try:
        for offset in range(0, len(serialized), TRIAGE_BATCH_SIZE):
            batch = serialized[offset : offset + TRIAGE_BATCH_SIZE]
            try:
                verdicts = await _judge_batch_with_llm(active_provider, batch)
            except Exception as exc:
                had_error = True
                err_code, _ = classify_silent_ai_failure(exc)
                logger.warning("Manual concept triage LLM batch failed user=%s err=%s", uid, err_code)
                break
            applied = await _apply_llm_verdicts(db, uid, verdicts)
            await db.commit()
            all_confirmed.extend(applied["confirmed_ids"])
            all_ai_rejected.extend(applied["rejected_ids"])
            all_uncertain.extend(applied["uncertain_ids"])
    finally:
        if owned_provider:
            await close_provider_safely(active_provider)

    remaining = int(
        (await db.scalar(select(func.count(Concept.id)).where(Concept.user_id == uid, Concept.review_status == "pending")))
        or 0
    )
    status = "partial" if had_error and (all_confirmed or all_ai_rejected or rule_rejected_ids) else (
        "failed" if had_error else "completed"
    )
    return {
        "status": status,
        "ai_used": True,
        "scanned": total_scanned,
        "rule_rejected": len(rule_rejected_ids),
        "ai_confirmed": len(all_confirmed),
        "ai_rejected": len(all_ai_rejected),
        "uncertain": len(all_uncertain),
        "remaining_pending": remaining,
        "confirmed_ids": all_confirmed,
        "rejected_ids": rule_rejected_ids + all_ai_rejected,
    }


async def _count_pending_concepts(
    db: AsyncSession,
    user_id: int,
    *,
    material_id: int | None = None,
    skip_previously_uncertain: bool = False,
) -> int:
    subq = _pending_concept_stmt(
        user_id,
        material_id=material_id,
        skip_previously_uncertain=skip_previously_uncertain,
    ).order_by(None).subquery()
    return int((await db.scalar(select(func.count()).select_from(subq))) or 0)


def _int_or_zero(val: Any) -> int:
    try:
        return max(0, int(val or 0))
    except (TypeError, ValueError):
        return 0


def _iso_or_none(val: Any) -> str | None:
    if val is None:
        return None
    if isinstance(val, datetime):
        return to_utc_iso(val)
    if isinstance(val, str) and val.strip():
        return val.strip()
    return None


def _build_triage_status_payload(
    *,
    status: str,
    job_id: str | None = None,
    phase: str = "idle",
    total_pending_initial: int = 0,
    total_ai_targets: int = 0,
    processed_ai: int = 0,
    percent: int = 0,
    completed_batches: int = 0,
    total_batches: int = 0,
    rule_rejected: int = 0,
    ai_confirmed: int = 0,
    ai_rejected: int = 0,
    uncertain: int = 0,
    remaining_pending: int = 0,
    estimated_seconds_remaining: int | None = None,
    message: str | None = None,
    started_at: str | None = None,
    updated_at: str | None = None,
    finished_at: str | None = None,
) -> dict[str, Any]:
    return {
        "status": status,
        "job_id": job_id,
        "phase": phase,
        "total_pending_initial": _int_or_zero(total_pending_initial),
        "total_ai_targets": _int_or_zero(total_ai_targets),
        "processed_ai": _int_or_zero(processed_ai),
        "percent": max(0, min(100, int(percent))),
        "completed_batches": _int_or_zero(completed_batches),
        "total_batches": _int_or_zero(total_batches),
        "rule_rejected": _int_or_zero(rule_rejected),
        "ai_confirmed": _int_or_zero(ai_confirmed),
        "ai_rejected": _int_or_zero(ai_rejected),
        "uncertain": _int_or_zero(uncertain),
        "remaining_pending": _int_or_zero(remaining_pending),
        "estimated_seconds_remaining": (
            None if estimated_seconds_remaining is None else max(0, int(estimated_seconds_remaining))
        ),
        "message": message,
        "started_at": started_at,
        "updated_at": updated_at,
        "finished_at": finished_at,
    }


def _compute_active_percent(
    *,
    status: str,
    rule_rejected: int,
    processed_ai: int,
    total_pending_initial: int,
    total_ai_targets: int,
) -> int:
    if status in ("completed", "rule_only"):
        return 100
    if status == "idle":
        return 0
    if total_pending_initial > 0:
        raw = int(round(((rule_rejected + processed_ai) * 100.0) / total_pending_initial))
    elif total_ai_targets > 0:
        raw = int(round((processed_ai * 100.0) / total_ai_targets))
    else:
        raw = 0
    if status in ("queued", "running"):
        if status == "running" or rule_rejected > 0 or processed_ai > 0:
            return max(1, min(99, raw))
        return max(0, min(99, raw))
    return max(0, min(100, raw))


def _compute_eta_seconds(
    *,
    is_active: bool,
    status: str,
    completed_batches: int,
    total_batches: int,
    started_at: datetime | None,
    now: datetime,
) -> int | None:
    if status == "idle":
        return None
    if not is_active:
        return 0
    remaining_batches = max(0, total_batches - completed_batches)
    if remaining_batches == 0:
        return 2 if total_batches > 0 else 0
    if completed_batches > 0 and started_at is not None:
        elapsed = max(1.0, (to_db_utc(now) - to_db_utc(started_at)).total_seconds())
        sec_per_batch = elapsed / completed_batches
        return max(2, int(round(sec_per_batch * remaining_batches)))
    return max(5, remaining_batches * TRIAGE_EST_SECONDS_PER_BATCH)


def _format_job_triage_status(
    job: AgentJob,
    *,
    remaining_pending: int,
    now: datetime,
) -> dict[str, Any]:
    res = job.result if isinstance(job.result, dict) else {}
    raw_job_status = str(job.status or "").strip().lower()
    raw_res_status = str(res.get("status") or "").strip().lower()

    if raw_job_status == "pending":
        status = "queued"
    elif raw_job_status == "running":
        status = "running"
    elif raw_job_status == "cancelled":
        status = "cancelled"
    elif raw_res_status in ("partial", "rule_only", "failed", "cancelled", "completed"):
        status = raw_res_status
    elif raw_job_status == "failed":
        status = "failed"
    else:
        status = "completed"

    is_active = status in ("queued", "running")
    phase = str(res.get("phase") or "").strip()
    if not phase:
        if status == "queued":
            phase = "queued"
        elif status == "running":
            phase = "ai_review"
        elif status in ("completed", "partial"):
            phase = "completed"
        elif status in ("rule_only", "failed", "cancelled"):
            phase = status
        else:
            phase = "idle"

    rule_rejected = _int_or_zero(res.get("rule_rejected"))
    ai_confirmed = _int_or_zero(res.get("ai_confirmed"))
    ai_rejected = _int_or_zero(res.get("ai_rejected"))
    uncertain = _int_or_zero(res.get("uncertain"))
    processed_ai = _int_or_zero(res.get("processed_ai"))
    if processed_ai == 0 and (ai_confirmed + ai_rejected + uncertain) > 0:
        processed_ai = ai_confirmed + ai_rejected + uncertain

    total_ai_targets = _int_or_zero(res.get("total_ai_targets"))
    if total_ai_targets == 0 and processed_ai > 0:
        total_ai_targets = processed_ai
    total_pending_initial = _int_or_zero(res.get("total_pending_initial"))
    if total_pending_initial == 0:
        total_pending_initial = rule_rejected + max(total_ai_targets, processed_ai)
    total_batches = _int_or_zero(res.get("total_batches"))
    if total_batches == 0 and total_ai_targets > 0:
        total_batches = (total_ai_targets + TRIAGE_BATCH_SIZE - 1) // TRIAGE_BATCH_SIZE
    completed_batches = _int_or_zero(res.get("completed_batches"))
    if status == "completed" and total_batches > 0 and completed_batches < total_batches:
        completed_batches = total_batches

    percent = _compute_active_percent(
        status=status,
        rule_rejected=rule_rejected,
        processed_ai=processed_ai,
        total_pending_initial=total_pending_initial,
        total_ai_targets=total_ai_targets,
    )
    eta = _compute_eta_seconds(
        is_active=is_active,
        status=status,
        completed_batches=completed_batches,
        total_batches=total_batches,
        started_at=job.started_at,
        now=now,
    )
    msg = res.get("message")
    message = str(msg).strip() if isinstance(msg, str) and msg.strip() else None

    started_iso = _iso_or_none(job.started_at) or _iso_or_none(res.get("started_at"))
    updated_iso = (
        _iso_or_none(res.get("updated_at"))
        or _iso_or_none(job.updated_at)
        or _iso_or_none(job.finished_at)
        or _iso_or_none(job.started_at)
        or _iso_or_none(job.created_at)
    )
    finished_iso = _iso_or_none(job.finished_at)

    return _build_triage_status_payload(
        status=status,
        job_id=str(job.id),
        phase=phase,
        total_pending_initial=total_pending_initial,
        total_ai_targets=total_ai_targets,
        processed_ai=processed_ai,
        percent=percent,
        completed_batches=completed_batches,
        total_batches=total_batches,
        rule_rejected=rule_rejected,
        ai_confirmed=ai_confirmed,
        ai_rejected=ai_rejected,
        uncertain=uncertain,
        remaining_pending=remaining_pending,
        estimated_seconds_remaining=eta,
        message=message,
        started_at=started_iso,
        updated_at=updated_iso,
        finished_at=finished_iso,
    )


async def get_concept_triage_status(
    db: AsyncSession,
    user_id: int,
    *,
    material_id: int | None = None,
    now: datetime | None = None,
) -> dict[str, Any]:
    """Return live or recent persistent AI concept triage job status for ``user_id``."""
    uid = int(user_id)
    current = to_db_utc(now) if now is not None else utc_now_db()
    remaining_pending = await _count_pending_concepts(db, uid, material_id=material_id)

    active_job = await db.scalar(
        select(AgentJob)
        .where(
            AgentJob.user_id == uid,
            AgentJob.agent == CONCEPT_TRIAGE_AGENT,
            AgentJob.task == CONCEPT_TRIAGE_TASK,
            AgentJob.status.in_(("pending", "running")),
        )
        .order_by(AgentJob.created_at.desc(), AgentJob.id.desc())
        .limit(1)
    )
    if active_job is not None:
        return _format_job_triage_status(active_job, remaining_pending=remaining_pending, now=current)

    latest_job = await db.scalar(
        select(AgentJob)
        .where(
            AgentJob.user_id == uid,
            AgentJob.agent == CONCEPT_TRIAGE_AGENT,
            AgentJob.task == CONCEPT_TRIAGE_TASK,
        )
        .order_by(AgentJob.created_at.desc(), AgentJob.id.desc())
        .limit(1)
    )
    if latest_job is None:
        return _build_triage_status_payload(
            status="idle",
            phase="idle",
            remaining_pending=remaining_pending,
            estimated_seconds_remaining=None,
        )

    finished_ref = latest_job.finished_at or latest_job.updated_at or latest_job.created_at
    if finished_ref is not None:
        age_seconds = (current - to_db_utc(finished_ref)).total_seconds()
        if age_seconds > TRIAGE_STATUS_RECENT_MINUTES * 60:
            return _build_triage_status_payload(
                status="idle",
                phase="idle",
                remaining_pending=remaining_pending,
                estimated_seconds_remaining=None,
            )

    return _format_job_triage_status(latest_job, remaining_pending=remaining_pending, now=current)


async def start_background_concept_triage(
    db: AsyncSession,
    user_id: int,
    *,
    material_id: int | None = None,
    now: datetime | None = None,
) -> dict[str, Any]:
    """Start (or attach idempotently to) a persistent background AI concept triage job.

    Immediately runs Stage A (0-token strict rule sweep) so obvious noise disappears right away,
    then enqueues an ``AgentJob`` with ``scheduled_for=now`` for Stage B LLM semantic judging.
    """
    uid = int(user_id)
    current = to_db_utc(now) if now is not None else utc_now_db()

    existing_active = await db.scalar(
        select(AgentJob)
        .where(
            AgentJob.user_id == uid,
            AgentJob.agent == CONCEPT_TRIAGE_AGENT,
            AgentJob.task == CONCEPT_TRIAGE_TASK,
            AgentJob.status.in_(("pending", "running")),
        )
        .order_by(AgentJob.created_at.desc(), AgentJob.id.desc())
        .limit(1)
    )
    if existing_active is not None:
        return await get_concept_triage_status(db, uid, material_id=material_id, now=current)

    rule_rejected_ids = await sweep_invalid_pending_concepts(db, uid, material_id=material_id)
    ai_target_count = await _count_pending_concepts(
        db, uid, material_id=material_id, skip_previously_uncertain=True,
    )
    remaining_total = await _count_pending_concepts(db, uid, material_id=material_id)
    total_pending_initial = len(rule_rejected_ids) + remaining_total
    now_iso = to_utc_iso(current)
    mid_val = int(material_id) if (material_id is not None and int(material_id) > 0) else None

    if ai_target_count == 0:
        job_id = uuid4().hex
        completed_result = {
            "status": "completed",
            "phase": "completed",
            "total_pending_initial": total_pending_initial,
            "total_ai_targets": 0,
            "processed_ai": 0,
            "completed_batches": 0,
            "total_batches": 0,
            "rule_rejected": len(rule_rejected_ids),
            "ai_confirmed": 0,
            "ai_rejected": 0,
            "uncertain": 0,
            "remaining_pending": remaining_total,
            "updated_at": now_iso,
        }
        job = AgentJob(
            id=job_id,
            user_id=uid,
            agent=CONCEPT_TRIAGE_AGENT,
            task=CONCEPT_TRIAGE_TASK,
            scenario=CONCEPT_TRIAGE_SCENARIO,
            status="completed",
            run_key=f"concept_triage:{uid}:{uuid4().hex[:10]}",
            payload={"material_id": mid_val, "manual_triggered": True},
            result=completed_result,
            scheduled_for=current,
            started_at=current,
            finished_at=current,
            created_at=current,
        )
        db.add(job)
        await db.flush()
        return _format_job_triage_status(job, remaining_pending=remaining_total, now=current)

    cfg_fp, _ = await get_active_ai_config_state(db, uid)
    if not cfg_fp:
        job_id = uuid4().hex
        rule_only_msg = "暂未配置可用 AI 模型，已先通过严格规则清理明显非知识点。"
        rule_only_result = {
            "status": "rule_only",
            "phase": "rule_only",
            "total_pending_initial": total_pending_initial,
            "total_ai_targets": ai_target_count,
            "processed_ai": 0,
            "completed_batches": 0,
            "total_batches": 0,
            "rule_rejected": len(rule_rejected_ids),
            "ai_confirmed": 0,
            "ai_rejected": 0,
            "uncertain": 0,
            "remaining_pending": remaining_total,
            "message": rule_only_msg,
            "updated_at": now_iso,
        }
        job = AgentJob(
            id=job_id,
            user_id=uid,
            agent=CONCEPT_TRIAGE_AGENT,
            task=CONCEPT_TRIAGE_TASK,
            scenario=CONCEPT_TRIAGE_SCENARIO,
            status="completed",
            run_key=f"concept_triage:{uid}:{uuid4().hex[:10]}",
            payload={"material_id": mid_val, "manual_triggered": True},
            result=rule_only_result,
            scheduled_for=current,
            started_at=current,
            finished_at=current,
            created_at=current,
        )
        db.add(job)
        await db.flush()
        return _format_job_triage_status(job, remaining_pending=remaining_total, now=current)

    total_batches = (ai_target_count + TRIAGE_BATCH_SIZE - 1) // TRIAGE_BATCH_SIZE
    job_id = uuid4().hex
    initial_result = {
        "phase": "queued",
        "total_pending_initial": total_pending_initial,
        "total_ai_targets": ai_target_count,
        "processed_ai": 0,
        "completed_batches": 0,
        "total_batches": total_batches,
        "rule_rejected": len(rule_rejected_ids),
        "ai_confirmed": 0,
        "ai_rejected": 0,
        "uncertain": 0,
        "remaining_pending": remaining_total,
        "updated_at": now_iso,
    }
    job = AgentJob(
        id=job_id,
        user_id=uid,
        agent=CONCEPT_TRIAGE_AGENT,
        task=CONCEPT_TRIAGE_TASK,
        scenario=CONCEPT_TRIAGE_SCENARIO,
        status="pending",
        run_key=f"concept_triage:{uid}:{uuid4().hex[:10]}",
        payload={"material_id": mid_val, "manual_triggered": True},
        result=initial_result,
        scheduled_for=current,
        created_at=current,
    )
    db.add(job)
    await db.flush()
    return _format_job_triage_status(job, remaining_pending=remaining_total, now=current)


async def cancel_concept_triage(
    db: AsyncSession,
    user_id: int,
    *,
    now: datetime | None = None,
) -> dict[str, Any]:
    """Cancel any queued or running AI concept triage jobs for ``user_id``."""
    uid = int(user_id)
    current = to_db_utc(now) if now is not None else utc_now_db()
    now_iso = to_utc_iso(current)

    active_jobs = list(
        (
            await db.scalars(
                select(AgentJob)
                .where(
                    AgentJob.user_id == uid,
                    AgentJob.agent == CONCEPT_TRIAGE_AGENT,
                    AgentJob.task == CONCEPT_TRIAGE_TASK,
                    AgentJob.status.in_(("pending", "running")),
                )
                .order_by(AgentJob.created_at.desc(), AgentJob.id.desc())
            )
        ).all()
    )
    for job in active_jobs:
        res = dict(job.result) if isinstance(job.result, dict) else {}
        res["status"] = "cancelled"
        res["phase"] = "cancelled"
        res["updated_at"] = now_iso
        res.setdefault("message", "已取消本次 AI 智能筛查，已完成批次的结果已保留。")
        job.status = "cancelled"
        job.cancel_requested_at = current
        job.finished_at = current
        job.lease_owner = None
        job.lease_expires_at = None
        job.result = res
    if active_jobs:
        await db.flush()
    return await get_concept_triage_status(db, uid, now=current)


async def enqueue_concept_triage(
    db: AsyncSession,
    user_id: int,
    *,
    material_id: int | None = None,
    delay_seconds: int = 5,
    now: datetime | None = None,
    payload_extra: dict[str, Any] | None = None,
    initial_result: dict[str, Any] | None = None,
) -> bool:
    """Queue a deduplicated background AI concept triage job for this user."""
    uid = int(user_id)
    current = to_db_utc(now) if now is not None else utc_now_db()
    existing = await db.scalar(
        select(AgentJob.id).where(
            AgentJob.user_id == uid,
            AgentJob.agent == CONCEPT_TRIAGE_AGENT,
            AgentJob.task == CONCEPT_TRIAGE_TASK,
            AgentJob.status.in_(("pending", "running")),
        )
    )
    if existing is not None:
        return False

    scheduled_at = current + timedelta(seconds=max(0, int(delay_seconds)))
    payload: dict[str, Any] = {}
    if material_id is not None and int(material_id) > 0:
        payload["material_id"] = int(material_id)
    if payload_extra:
        payload.update(payload_extra)
    db.add(
        AgentJob(
            id=uuid4().hex,
            user_id=uid,
            agent=CONCEPT_TRIAGE_AGENT,
            task=CONCEPT_TRIAGE_TASK,
            scenario=CONCEPT_TRIAGE_SCENARIO,
            status="pending",
            run_key=f"concept_triage:{uid}:{uuid4().hex[:10]}",
            payload=payload,
            result=initial_result,
            scheduled_for=scheduled_at,
            created_at=current,
        )
    )
    await db.flush()
    return True


async def run_silent_concept_triage(
    sessions,
    user_id: int,
    *,
    material_id: int | None = None,
    now: datetime | None = None,
    job_id: str | None = None,
    manual_triggered: bool = False,
) -> dict[str, Any]:
    """Zero-lock background AI triage executed by ``CoachIdleDigestWorker``.

    When ``job_id`` is supplied, persists live per-batch progress inside ``AgentJob.result``,
    renews the job lease after each batch, and checks for cancellation before each LLM batch.
    """
    uid = int(user_id)
    current = to_db_utc(now) if now is not None else utc_now_db()

    seed_rule_rejected = 0
    seed_ai_confirmed = 0
    seed_ai_rejected = 0
    seed_uncertain = 0
    seed_processed_ai = 0
    seed_completed_batches = 0
    seed_total_pending_initial = 0
    seed_total_ai_targets = 0
    seed_total_batches = 0

    max_batches = TRIAGE_MAX_BATCHES_MANUAL_BG if manual_triggered else TRIAGE_MAX_BATCHES_BACKGROUND
    max_stage_b = TRIAGE_BATCH_SIZE * max_batches

    # Phase 1: short read + full Stage A zero-token rule sweep (no 300-row cap)
    async with sessions.begin() as db:
        if job_id:
            job_row = await db.get(AgentJob, job_id)
            if job_row is not None:
                if job_row.status == "cancelled":
                    prev_res = dict(job_row.result) if isinstance(job_row.result, dict) else {}
                    prev_res["status"] = "cancelled"
                    prev_res["phase"] = "cancelled"
                    return prev_res
                prev_res = job_row.result if isinstance(job_row.result, dict) else {}
                seed_rule_rejected = _int_or_zero(prev_res.get("rule_rejected"))
                seed_ai_confirmed = _int_or_zero(prev_res.get("ai_confirmed"))
                seed_ai_rejected = _int_or_zero(prev_res.get("ai_rejected"))
                seed_uncertain = _int_or_zero(prev_res.get("uncertain"))
                seed_processed_ai = _int_or_zero(prev_res.get("processed_ai"))
                seed_completed_batches = _int_or_zero(prev_res.get("completed_batches"))
                seed_total_pending_initial = _int_or_zero(prev_res.get("total_pending_initial"))
                seed_total_ai_targets = _int_or_zero(prev_res.get("total_ai_targets"))
                seed_total_batches = _int_or_zero(prev_res.get("total_batches"))

        rule_rejected_ids = await sweep_invalid_pending_concepts(db, uid, material_id=material_id)
        total_rule_rejected = seed_rule_rejected + len(rule_rejected_ids)

        active_scope_mid = material_id
        targets = list(
            (
                await db.scalars(
                    _pending_concept_stmt(
                        uid,
                        material_id=material_id,
                        skip_previously_uncertain=True,
                    ).limit(max_stage_b + 1)
                )
            ).all()
        )
        # If scoped to a material and none left (silent background only), fall back to any un-triaged pending concepts
        if not targets and material_id is not None and not manual_triggered:
            extra_rejected = await sweep_invalid_pending_concepts(db, uid, material_id=None)
            if extra_rejected:
                rule_rejected_ids.extend(extra_rejected)
                total_rule_rejected = seed_rule_rejected + len(rule_rejected_ids)
            active_scope_mid = None
            targets = list(
                (
                    await db.scalars(
                        _pending_concept_stmt(
                            uid,
                            material_id=None,
                            skip_previously_uncertain=True,
                        ).limit(max_stage_b + 1)
                    )
                ).all()
            )

        remaining_now = await _count_pending_concepts(db, uid, material_id=active_scope_mid)
        if not rule_rejected_ids and not targets and seed_rule_rejected == 0 and seed_processed_ai == 0:
            return {
                "status": "skipped",
                "reason": "no_pending",
                "phase": "completed",
                "remaining_pending": remaining_now,
                "updated_at": to_utc_iso(utc_now_db()),
            }

        has_more_after_run = len(targets) > max_stage_b
        targets = targets[:max_stage_b]
        if not targets:
            return {
                "status": "completed",
                "phase": "completed",
                "total_pending_initial": max(seed_total_pending_initial, total_rule_rejected + remaining_now),
                "total_ai_targets": max(seed_total_ai_targets, seed_processed_ai),
                "processed_ai": seed_processed_ai,
                "completed_batches": seed_completed_batches,
                "total_batches": max(seed_total_batches, seed_completed_batches),
                "rule_rejected": total_rule_rejected,
                "ai_confirmed": seed_ai_confirmed,
                "ai_rejected": seed_ai_rejected,
                "uncertain": seed_uncertain,
                "remaining_pending": remaining_now,
                "updated_at": to_utc_iso(utc_now_db()),
            }

        total_ai_remaining_scope = await _count_pending_concepts(
            db, uid, material_id=active_scope_mid, skip_previously_uncertain=True,
        )
        total_ai_targets = max(seed_total_ai_targets, seed_processed_ai + total_ai_remaining_scope)
        total_pending_initial = max(
            seed_total_pending_initial,
            total_rule_rejected + seed_ai_confirmed + seed_ai_rejected + remaining_now,
        )
        remaining_batches_needed = (total_ai_remaining_scope + TRIAGE_BATCH_SIZE - 1) // TRIAGE_BATCH_SIZE
        total_batches = max(seed_total_batches, seed_completed_batches + remaining_batches_needed)

        cfg_fp, cfg_updated = await get_active_ai_config_state(db, uid)
        if not cfg_fp:
            if manual_triggered:
                return {
                    "status": "rule_only",
                    "phase": "rule_only",
                    "total_pending_initial": total_pending_initial,
                    "total_ai_targets": total_ai_targets,
                    "processed_ai": seed_processed_ai,
                    "completed_batches": seed_completed_batches,
                    "total_batches": total_batches,
                    "rule_rejected": total_rule_rejected,
                    "ai_confirmed": seed_ai_confirmed,
                    "ai_rejected": seed_ai_rejected,
                    "uncertain": seed_uncertain,
                    "remaining_pending": remaining_now,
                    "message": "暂未配置可用 AI 模型，已先通过严格规则清理明显非知识点。",
                    "updated_at": to_utc_iso(utc_now_db()),
                }
            return {
                "status": "skipped",
                "reason": "no_provider",
                "rule_rejected": total_rule_rejected,
            }

        if not manual_triggered:
            if await is_silent_agent_in_backoff(
                db,
                uid,
                agent=CONCEPT_TRIAGE_AGENT,
                now=current,
                config_fingerprint=cfg_fp,
                config_updated_at=cfg_updated,
            ):
                return {
                    "status": "skipped",
                    "reason": "backoff",
                    "rule_rejected": total_rule_rejected,
                }

            call_limit, token_limit = await get_effective_silent_daily_limits(db, uid)
            budget = await get_agent_kernel_daily_budget(
                db,
                uid,
                now=current,
                model_call_limit=call_limit,
                estimated_token_limit=token_limit,
            )
            if budget["remaining_model_calls"] <= 0 or budget["remaining_estimated_tokens"] < 3000:
                return {
                    "status": "skipped",
                    "reason": "budget_exhausted",
                    "rule_rejected": total_rule_rejected,
                }

        contexts = await _load_concept_contexts(db, uid, [int(c.id) for c in targets])
        serialized = [
            {
                "id": int(c.id),
                "name": str(c.name),
                "description": str(c.description or "").strip()[:120],
                "material_title": contexts.get(int(c.id), {}).get("material_title", ""),
                "excerpt": contexts.get(int(c.id), {}).get("excerpt", ""),
            }
            for c in targets
        ]
        try:
            provider = await AIProviderFactory.create_provider(
                db=db, user_id=uid, scenario=CONCEPT_TRIAGE_SCENARIO,
            )
        except Exception:
            provider = None
        if provider is None:
            if manual_triggered:
                return {
                    "status": "rule_only",
                    "phase": "rule_only",
                    "total_pending_initial": total_pending_initial,
                    "total_ai_targets": total_ai_targets,
                    "processed_ai": seed_processed_ai,
                    "completed_batches": seed_completed_batches,
                    "total_batches": total_batches,
                    "rule_rejected": total_rule_rejected,
                    "ai_confirmed": seed_ai_confirmed,
                    "ai_rejected": seed_ai_rejected,
                    "uncertain": seed_uncertain,
                    "remaining_pending": remaining_now,
                    "message": "暂未配置可用 AI 模型，已先通过严格规则清理明显非知识点。",
                    "updated_at": to_utc_iso(utc_now_db()),
                }
            return {
                "status": "skipped",
                "reason": "no_provider",
                "rule_rejected": total_rule_rejected,
            }

        if job_id:
            job_row = await db.get(AgentJob, job_id)
            if job_row is not None and job_row.status != "cancelled":
                now_ts = utc_now_db()
                job_row.result = {
                    "phase": "ai_review",
                    "total_pending_initial": total_pending_initial,
                    "total_ai_targets": total_ai_targets,
                    "processed_ai": seed_processed_ai,
                    "completed_batches": seed_completed_batches,
                    "total_batches": total_batches,
                    "rule_rejected": total_rule_rejected,
                    "ai_confirmed": seed_ai_confirmed,
                    "ai_rejected": seed_ai_rejected,
                    "uncertain": seed_uncertain,
                    "remaining_pending": remaining_now,
                    "updated_at": to_utc_iso(now_ts),
                }
                job_row.lease_expires_at = now_ts + timedelta(seconds=distillation_lease_seconds())

    # Phase 2: LLM calls with NO DB transaction held open
    all_confirmed: list[int] = []
    all_ai_rejected: list[int] = []
    all_uncertain: list[int] = []
    batch_processed_ai = 0
    batch_completed = 0
    cancelled = False
    last_remaining = remaining_now
    try:
        for offset in range(0, len(serialized), TRIAGE_BATCH_SIZE):
            if job_id:
                async with sessions() as chk_db:
                    cur_status = await chk_db.scalar(
                        select(AgentJob.status).where(AgentJob.id == job_id)
                    )
                if cur_status == "cancelled":
                    cancelled = True
                    break

            batch = serialized[offset : offset + TRIAGE_BATCH_SIZE]
            verdicts = await _judge_batch_with_llm(provider, batch)
            async with sessions.begin() as db:
                applied = await _apply_llm_verdicts(db, uid, verdicts)
                all_confirmed.extend(applied["confirmed_ids"])
                all_ai_rejected.extend(applied["rejected_ids"])
                all_uncertain.extend(applied["uncertain_ids"])
                batch_processed_ai += len(batch)
                batch_completed += 1
                last_remaining = await _count_pending_concepts(db, uid, material_id=active_scope_mid)

                if job_id:
                    job_row = await db.get(AgentJob, job_id)
                    if job_row is not None:
                        now_ts = utc_now_db()
                        was_cancelled = job_row.status == "cancelled"
                        progress_payload = {
                            "phase": "cancelled" if was_cancelled else "ai_review",
                            "total_pending_initial": total_pending_initial,
                            "total_ai_targets": total_ai_targets,
                            "processed_ai": min(total_ai_targets, seed_processed_ai + batch_processed_ai),
                            "completed_batches": seed_completed_batches + batch_completed,
                            "total_batches": total_batches,
                            "rule_rejected": total_rule_rejected,
                            "ai_confirmed": seed_ai_confirmed + len(all_confirmed),
                            "ai_rejected": seed_ai_rejected + len(all_ai_rejected),
                            "uncertain": seed_uncertain + len(all_uncertain),
                            "remaining_pending": last_remaining,
                            "updated_at": to_utc_iso(now_ts),
                        }
                        if was_cancelled:
                            progress_payload["status"] = "cancelled"
                            cancelled = True
                        else:
                            job_row.lease_expires_at = now_ts + timedelta(seconds=distillation_lease_seconds())
                        job_row.result = progress_payload
            if cancelled:
                break
    except Exception as exc:
        err_code, _ = classify_silent_ai_failure(exc)
        logger.warning(
            "Silent concept triage failed user=%s err=%s",
            uid,
            err_code,
        )
        cum_confirmed = seed_ai_confirmed + len(all_confirmed)
        cum_ai_rejected = seed_ai_rejected + len(all_ai_rejected)
        cum_uncertain = seed_uncertain + len(all_uncertain)
        cum_processed = min(total_ai_targets, seed_processed_ai + batch_processed_ai)
        had_partial_progress = (cum_confirmed + cum_ai_rejected + total_rule_rejected) > 0
        fail_status = "partial" if (manual_triggered and had_partial_progress) else "failed"
        return {
            "status": fail_status,
            "phase": "completed" if fail_status == "partial" else "failed",
            "error": err_code,
            "provider_fingerprint": cfg_fp,
            "total_pending_initial": total_pending_initial,
            "total_ai_targets": total_ai_targets,
            "processed_ai": cum_processed,
            "completed_batches": seed_completed_batches + batch_completed,
            "total_batches": total_batches,
            "rule_rejected": total_rule_rejected,
            "ai_confirmed": cum_confirmed,
            "ai_rejected": cum_ai_rejected,
            "uncertain": cum_uncertain,
            "remaining_pending": last_remaining,
            "message": "部分批次已完成，后续 AI 调用出现异常，可稍后重试。",
            "updated_at": to_utc_iso(utc_now_db()),
        }
    finally:
        await close_provider_safely(provider)

    cum_confirmed = seed_ai_confirmed + len(all_confirmed)
    cum_ai_rejected = seed_ai_rejected + len(all_ai_rejected)
    cum_uncertain = seed_uncertain + len(all_uncertain)
    cum_processed = min(total_ai_targets, seed_processed_ai + batch_processed_ai)
    cum_batches = seed_completed_batches + batch_completed

    if cancelled:
        return {
            "status": "cancelled",
            "phase": "cancelled",
            "total_pending_initial": total_pending_initial,
            "total_ai_targets": total_ai_targets,
            "processed_ai": cum_processed,
            "completed_batches": cum_batches,
            "total_batches": total_batches,
            "rule_rejected": total_rule_rejected,
            "ai_confirmed": cum_confirmed,
            "ai_rejected": cum_ai_rejected,
            "uncertain": cum_uncertain,
            "remaining_pending": last_remaining,
            "message": "已取消本次 AI 智能筛查，已完成批次的结果已保留。",
            "updated_at": to_utc_iso(utc_now_db()),
        }

    final_result = {
        "status": "completed",
        "phase": "completed",
        "total_pending_initial": total_pending_initial,
        "total_ai_targets": total_ai_targets,
        "processed_ai": cum_processed,
        "completed_batches": cum_batches,
        "total_batches": total_batches,
        "rule_rejected": total_rule_rejected,
        "ai_confirmed": cum_confirmed,
        "ai_rejected": cum_ai_rejected,
        "uncertain": cum_uncertain,
        "remaining_pending": last_remaining,
        "updated_at": to_utc_iso(utc_now_db()),
    }
    if has_more_after_run:
        final_result["_has_more_after_run"] = True
        final_result["_continuation_material_id"] = active_scope_mid
    return final_result


async def run_due_concept_triages(sessions, *, limit: int = 2) -> int:
    """Process due background AI concept triage jobs in ``CoachIdleDigestWorker``."""
    target_limit = max(1, int(limit))
    now = utc_now_db()
    async with sessions.begin() as db:
        await recover_stale_distillation_jobs(db, now=now)
    async with sessions() as db:
        due_jobs = list(
            (
                await db.scalars(
                    select(AgentJob)
                    .where(
                        AgentJob.agent == CONCEPT_TRIAGE_AGENT,
                        AgentJob.task == CONCEPT_TRIAGE_TASK,
                        AgentJob.status == "pending",
                        AgentJob.scheduled_for <= now,
                    )
                    .order_by(AgentJob.scheduled_for.asc(), AgentJob.created_at.asc())
                    .limit(max(target_limit * 5, 10))
                )
            ).all()
        )

    processed = 0
    deferred_users: set[int] = set()
    for job in due_jobs:
        if processed >= target_limit:
            break
        uid = int(job.user_id)
        if uid in deferred_users:
            continue
        payload = job.payload or {}
        raw_mid = payload.get("material_id")
        mid = int(raw_mid) if raw_mid else None
        manual_triggered = bool(payload.get("manual_triggered"))

        async with sessions.begin() as db:
            locked = await db.get(AgentJob, job.id, with_for_update=True)
            if locked is None or locked.status != "pending":
                continue
            claim_now = utc_now_db()
            locked.status = "running"
            locked.started_at = claim_now
            locked.lease_expires_at = claim_now + timedelta(seconds=distillation_lease_seconds())
            locked.attempt_count = int(locked.attempt_count or 0) + 1
            if isinstance(locked.result, dict):
                claimed_res = dict(locked.result)
                claimed_res.setdefault("phase", "rule_sweep")
                claimed_res["updated_at"] = to_utc_iso(claim_now)
                locked.result = claimed_res

        try:
            outcome = await run_silent_concept_triage(
                sessions,
                uid,
                material_id=mid,
                now=now,
                job_id=str(job.id),
                manual_triggered=manual_triggered,
            )
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            err_code, _ = classify_silent_ai_failure(exc)
            logger.warning(
                "Silent concept triage runner caught unexpected error job_id=%s err=%s",
                job.id,
                err_code,
                exc_info=True,
            )
            outcome = {
                "status": "failed",
                "phase": "failed",
                "error": err_code,
                "message": "后台知识点审核遇到异常，可稍后重试。",
                "updated_at": to_utc_iso(utc_now_db()),
            }
        # Guarantee JSON-serializable result payload so persistence can never roll back and strand running jobs.
        try:
            outcome = json.loads(json.dumps(outcome, default=str, ensure_ascii=False))
        except Exception:
            outcome = {
                "status": "failed",
                "phase": "failed",
                "error": "ResultSerializationError",
                "updated_at": to_utc_iso(utc_now_db()),
            }
        has_more_after_run = bool(outcome.pop("_has_more_after_run", False))
        continuation_mid = outcome.pop("_continuation_material_id", None)
        status = str(outcome.get("status") or "")
        reason = str(outcome.get("reason") or "")
        is_transient_skip = status == "skipped" and reason in TRANSIENT_SKIP_REASONS
        should_wakeup_continue = False

        async with sessions.begin() as db:
            locked = await db.get(AgentJob, job.id, with_for_update=True)
            if locked is not None:
                locked.lease_owner = None
                locked.lease_expires_at = None
                if locked.status == "cancelled" or status == "cancelled":
                    locked.status = "cancelled"
                    locked.finished_at = locked.finished_at or utc_now_db()
                    cancelled_res = dict(outcome)
                    cancelled_res["status"] = "cancelled"
                    cancelled_res["phase"] = "cancelled"
                    locked.result = cancelled_res
                    has_more_after_run = False
                elif is_transient_skip:
                    defer_minutes = 60 if reason == "budget_exhausted" else 15
                    locked.status = "pending"
                    locked.started_at = None
                    locked.finished_at = None
                    locked.scheduled_for = utc_now_db() + timedelta(minutes=defer_minutes)
                    locked.result = outcome
                    has_more_after_run = False
                else:
                    locked.status = (
                        "completed"
                        if status in ("completed", "skipped", "partial", "rule_only")
                        else "failed"
                    )
                    locked.finished_at = utc_now_db()
                    locked.result = outcome

            if has_more_after_run:
                if manual_triggered:
                    carry = {
                        "phase": "queued",
                        "total_pending_initial": _int_or_zero(outcome.get("total_pending_initial")),
                        "total_ai_targets": _int_or_zero(outcome.get("total_ai_targets")),
                        "processed_ai": _int_or_zero(outcome.get("processed_ai")),
                        "completed_batches": _int_or_zero(outcome.get("completed_batches")),
                        "total_batches": _int_or_zero(outcome.get("total_batches")),
                        "rule_rejected": _int_or_zero(outcome.get("rule_rejected")),
                        "ai_confirmed": _int_or_zero(outcome.get("ai_confirmed")),
                        "ai_rejected": _int_or_zero(outcome.get("ai_rejected")),
                        "uncertain": _int_or_zero(outcome.get("uncertain")),
                        "remaining_pending": _int_or_zero(outcome.get("remaining_pending")),
                        "updated_at": to_utc_iso(utc_now_db()),
                    }
                    queued_cont = await enqueue_concept_triage(
                        db,
                        uid,
                        material_id=continuation_mid,
                        delay_seconds=1,
                        payload_extra={"manual_triggered": True},
                        initial_result=carry,
                    )
                    should_wakeup_continue = bool(queued_cont)
                else:
                    await enqueue_concept_triage(db, uid, material_id=None, delay_seconds=30)

        if should_wakeup_continue:
            from app.services.coach_idle_digest_worker import trigger_idle_digest_wakeup

            trigger_idle_digest_wakeup("concept_triage_continue")

        if is_transient_skip:
            deferred_users.add(uid)
            continue
        processed += 1
    return processed
