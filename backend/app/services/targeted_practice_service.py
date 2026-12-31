"""Unified targeted practice planner with 0-second cold start and formal isolation.

Shared across chat quizzes, chapter practice, task drills, and review entry points:
- Honors ``explain_first=True`` immediately (0 items).
- Enforces strict formal boundary: ``mode="formal"`` ONLY selects active,
  non-disputed ``usability_level="reserved"`` sources, NEVER runs JIT generation,
  never leaks teacher-only rubrics/keys, and surfaces ``practice_fallback_available``
  when reserved inventory is short.
- Provides 0-second cold start in ``mode="practice"`` via Tier 0 deterministic
  sync, ranks candidates by Tier 1 novelty + structural condition-flip uniqueness
  + target-goal relevance, supports smooth ``guided_self_check`` for unkeyed items,
  and runs optional JIT Tier 2 analysis & verified counterfactual generation.
"""
from __future__ import annotations

from dataclasses import dataclass
import hashlib
import json
import logging
import math
import re
import unicodedata
from typing import Any, Literal, Sequence
from uuid import uuid4

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.ai.base import close_provider_safely
from app.ai.factory import AIProviderFactory
from app.models.material import Chapter, Material
from app.models.question_distillation import QuestionAnalysis, QuestionSource
from app.services.context_policy import query_terms, relevance
from app.services.question_variant_service import (
    cache_variant_on_analysis,
    generate_jit_counterfactual_variant,
)

logger = logging.getLogger(__name__)

_RELIABLE_KEY_ORIGINS = frozenset({
    "official_key",
    "cross_file_key",
    "inline_key",
    "user_corrected",
})
_LEADING_ITEM_NO_RE = re.compile(
    r"^\s*(?:第\s*\d{1,4}\s*题\s*[:：]?|[（(]\s*\d{1,4}\s*[）)]\s*|\d{1,4}\s*[.、．)）:：]\s*)"
)
_NUMBER_TOKEN_RE = re.compile(r"\d+(?:\.\d+)?(?:\s*[/÷]\s*\d+(?:\.\d+)?|%)?")
_CN_COUNT_NUM_RE = re.compile(r"[一二两三四五六七八九十百千万]+(?=[个只张件名次台颗本条球人项道组批])")
_SINGLE_VAR_RE = re.compile(r"(?<![A-Za-z0-9_])[A-Za-z](?![A-Za-z0-9_])")


def structural_skeleton(text: str) -> str:
    """Collapse number-swap and variable-swap drills to a canonical skeleton.

    Preserves condition/negation wording verbatim so condition-flipping questions
    (e.g. ``已知第一次为红`` vs ``第一次不看颜色``, ``放回`` vs ``不放回``) stay in
    distinct clusters while repetitive number swaps collapse together.
    """
    normalized = unicodedata.normalize("NFKC", str(text or "")).strip()
    normalized = _LEADING_ITEM_NO_RE.sub("", normalized)
    normalized = _NUMBER_TOKEN_RE.sub("<N>", normalized)
    normalized = _CN_COUNT_NUM_RE.sub("<N>", normalized)
    normalized = _SINGLE_VAR_RE.sub("<V>", normalized)
    normalized = re.sub(r"\s+", " ", normalized).strip().rstrip("?？。.!！")
    return normalized.casefold()


def _skeleton_bigrams(skeleton: str) -> set[str]:
    compact = re.sub(r"\s+", "", skeleton.replace("<n>", "").replace("<v>", ""))
    if len(compact) < 2:
        return {compact} if compact else set()
    return {compact[i:i + 2] for i in range(len(compact) - 1)}


@dataclass(frozen=True)
class DiversityCandidate:
    """Normalized candidate input for structural + Tier-1 diversity ranking."""

    index: int
    payload: Any
    text: str
    capability_tag: str = ""
    structural_signature: str = ""
    novel_vs_sibling: bool | None = None
    usability_level: str = "practice"


def select_diverse_candidates(
    candidates: Sequence[DiversityCandidate],
    *,
    target_goal: str = "",
    limit: int = 3,
) -> list[tuple[DiversityCandidate, str]]:
    """Select high-discrimination, non-repetitive items across the full pool.

    Works identically with Tier 1 metadata OR in deterministic cold-start mode:
    - Collapses number/variable-swap siblings into one structural skeleton cluster.
    - Detects condition-flip outliers (unique skeleton sharing context with a
      repeated cluster) and prioritizes them ahead of repetitive siblings.
    - Honors Tier 1 ``novel_vs_sibling=True`` and diverse ``capability_tag`` /
      ``structural_signature`` groups.
    - Spreads selection across early/middle/tail buckets when many unique items exist.
    """
    if not candidates or limit <= 0:
        return []

    n = len(candidates)
    target_count = min(int(limit), n)
    goal_clean = str(target_goal or "").strip()
    goal_terms = query_terms(goal_clean) if goal_clean else ()

    skeletons: list[str] = []
    tier1_groups: list[tuple[str, str] | None] = []
    capability_keys: list[str] = []
    skeleton_freq: dict[str, int] = {}
    tier1_freq: dict[tuple[str, str], int] = {}

    for cand in candidates:
        skel = structural_skeleton(cand.text)
        skeletons.append(skel)
        skeleton_freq[skel] = skeleton_freq.get(skel, 0) + 1

        cap = cand.capability_tag.strip().casefold()
        sig = cand.structural_signature.strip().casefold()
        capability_keys.append(cap)
        if sig:
            group = (cap, sig)
            tier1_groups.append(group)
            tier1_freq[group] = tier1_freq.get(group, 0) + 1
        else:
            tier1_groups.append(None)

    # Identify repeated clusters to spot natural minimal counterfactuals in source
    repeated_skeleton_bigrams: list[set[str]] = [
        _skeleton_bigrams(skel)
        for skel, freq in skeleton_freq.items()
        if freq >= 2
    ]

    num_buckets = max(1, min(target_count, n))
    base_scores: list[float] = []
    reasons: list[str] = []

    for i, cand in enumerate(candidates):
        skel = skeletons[i]
        freq = skeleton_freq[skel]
        t1_group = tier1_groups[i]

        score = 0.0
        reason_tags: list[str] = []

        # 1. Target goal relevance
        if goal_clean:
            rel = relevance(
                goal_clean,
                cand.capability_tag,
                cand.structural_signature,
                cand.text,
            )
            score += 2.2 * rel
            cap_sig_text = f"{cand.capability_tag} {cand.structural_signature}".casefold()
            if goal_terms and any(term in cap_sig_text for term in goal_terms):
                score += 0.65
                reason_tags.append("goal_tag_match")
            elif rel > 0:
                reason_tags.append("goal_match")

        # 2. Tier 1 novelty & signature uniqueness
        if cand.novel_vs_sibling is True:
            score += 1.05
            reason_tags.append("tier1_novel")
        elif cand.novel_vs_sibling is False:
            score -= 0.70

        if t1_group is not None and tier1_freq.get(t1_group, 0) == 1:
            score += 0.45
            reason_tags.append("unique_signature")

        # 3. Deterministic structural rarity + condition-flip outlier detection
        rarity = 1.0 / math.sqrt(max(1, freq))
        score += 0.90 * rarity
        if freq == 1 and repeated_skeleton_bigrams:
            my_bg = _skeleton_bigrams(skel)
            if my_bg:
                max_overlap = max(
                    len(my_bg & rep_bg) / max(1, len(my_bg | rep_bg))
                    for rep_bg in repeated_skeleton_bigrams
                )
                if max_overlap >= 0.35:
                    score += 0.65
                    reason_tags.append("condition_flip_outlier")
        if freq == 1 and "condition_flip_outlier" not in reason_tags:
            reason_tags.append("structurally_unique")

        # 4. Usability tie-breaker
        if cand.usability_level == "verifiable":
            score += 0.08
        elif cand.usability_level == "needs_check":
            score -= 1.00

        # 5. Tiny head/tail anchor preference so long tails (e.g., Q120) aren't buried
        if i == 0 or i == n - 1:
            score += 0.03

        base_scores.append(score)
        reasons.append(",".join(reason_tags) if reason_tags else "representative")

    selected_indices: list[int] = []
    chosen_set: set[int] = set()
    used_skeletons: dict[str, int] = {}
    used_t1_groups: dict[tuple[str, str], int] = {}
    used_caps: dict[str, int] = {}
    used_buckets: dict[int, int] = {}

    for _ in range(target_count):
        best_idx = -1
        best_score = -1e18
        for i, cand in enumerate(candidates):
            if i in chosen_set:
                continue
            skel = skeletons[i]
            t1_group = tier1_groups[i]
            cap = capability_keys[i]
            bucket = min(num_buckets - 1, int(i * num_buckets / max(1, n)))

            eff = base_scores[i]
            eff -= 1.60 * used_skeletons.get(skel, 0)
            if t1_group is not None:
                eff -= 1.30 * used_t1_groups.get(t1_group, 0)
            if cap:
                eff -= 0.40 * used_caps.get(cap, 0)
            eff -= 0.18 * used_buckets.get(bucket, 0)

            if eff > best_score + 1e-12:
                best_score = eff
                best_idx = i

        if best_idx < 0:
            break
        chosen_set.add(best_idx)
        selected_indices.append(best_idx)
        skel = skeletons[best_idx]
        t1_group = tier1_groups[best_idx]
        cap = capability_keys[best_idx]
        bucket = min(num_buckets - 1, int(best_idx * num_buckets / max(1, n)))
        used_skeletons[skel] = used_skeletons.get(skel, 0) + 1
        if t1_group is not None:
            used_t1_groups[t1_group] = used_t1_groups.get(t1_group, 0) + 1
        if cap:
            used_caps[cap] = used_caps.get(cap, 0) + 1
        used_buckets[bucket] = used_buckets.get(bucket, 0) + 1

    return [(candidates[idx], reasons[idx]) for idx in selected_indices]


def _has_reliable_official_key(source: QuestionSource) -> bool:
    return bool((source.official_answer or "").strip()) and (
        str(source.answer_origin or "").strip() in _RELIABLE_KEY_ORIGINS
    )


def _grading_mode_for_source(source: QuestionSource, *, mode: str) -> str:
    if mode == "formal":
        return "formal_reserved"
    if source.usability_level == "needs_check":
        return "needs_check"
    if _has_reliable_official_key(source):
        return "verifiable_key"
    return "guided_self_check"


def _serialize_planned_source(
    source: QuestionSource,
    *,
    mode: str,
    tier1: QuestionAnalysis | None,
    tier2: QuestionAnalysis | None,
    selection_reason: str,
) -> dict[str, Any]:
    options = list(source.options_json) if isinstance(source.options_json, list) else []
    fmt = "choice" if len(options) >= 2 else "short_answer"
    has_key = _has_reliable_official_key(source)
    grading_mode = _grading_mode_for_source(source, mode=mode)

    item: dict[str, Any] = {
        "item_id": f"src:{int(source.id)}:{str(source.item_revision or '')[:12]}",
        "question_source_id": int(source.id),
        "item_revision": str(source.item_revision or ""),
        "source_kind": str(source.source_kind or ""),
        "source_id": int(source.source_id or 0),
        "chapter_id": source.chapter_id,
        "locator": str(source.locator or ""),
        "part_path": str(source.part_path or ""),
        "item_no": str(source.item_no or ""),
        "shared_context": str(source.shared_context or ""),
        "stem": str(source.stem or ""),
        "options": options,
        "format": fmt,
        "usability_level": str(source.usability_level or "practice"),
        "grading_mode": grading_mode,
        "has_official_key": has_key,
        "is_variant": False,
        "grants_formal_mastery": bool(mode == "formal" and source.usability_level == "reserved"),
        "needs_visual": bool(source.needs_visual),
        "page_image_refs": list(source.page_image_refs) if isinstance(source.page_image_refs, list) else [],
        "capability_tag": str(tier1.capability_tag or "") if tier1 else "",
        "structural_signature": str(tier1.structural_signature or "") if tier1 else "",
        "novel_vs_sibling": bool(tier1.novel_vs_sibling) if tier1 else True,
        "selection_reason": selection_reason,
    }

    # Formal assessments NEVER expose teacher-side Tier 2 analysis, cues, rubrics, or keys.
    if mode != "formal":
        item["tier2_ready"] = tier2 is not None and tier2.status == "ready"
        if tier2 is not None and isinstance(tier2.payload_json, dict):
            payload = tier2.payload_json
            item["tier2_summary"] = {
                "direct_target": payload.get("direct_target"),
                "inferred_targets": payload.get("inferred_targets") or [],
                "counterfactual_directions": payload.get("counterfactual_directions") or [],
            }
    return item


def _serialize_planned_variant(
    variant: dict[str, Any],
    *,
    anchor_source: QuestionSource,
    tier1: QuestionAnalysis | None,
) -> dict[str, Any]:
    return {
        "item_id": f"var:{variant['variant_id']}",
        "variant_id": variant["variant_id"],
        "question_source_id": int(anchor_source.id),
        "parent_source_id": int(anchor_source.id),
        "parent_item_revision": str(anchor_source.item_revision or ""),
        "item_revision": str(anchor_source.item_revision or ""),
        "source_kind": "ai_variant",
        "source_id": int(anchor_source.source_id or 0),
        "chapter_id": anchor_source.chapter_id,
        "locator": str(anchor_source.locator or ""),
        "part_path": str(anchor_source.part_path or ""),
        "item_no": f"{anchor_source.item_no}-var" if anchor_source.item_no else "variant",
        "shared_context": str(variant.get("shared_context") or ""),
        "stem": str(variant.get("stem") or ""),
        "options": list(variant.get("options") or []),
        "format": str(variant.get("format") or "short_answer"),
        "usability_level": "practice",
        "grading_mode": "guided_self_check",
        "has_official_key": False,
        "is_variant": True,
        "grants_formal_mastery": False,
        "needs_visual": False,
        "page_image_refs": [],
        "capability_tag": str(tier1.capability_tag or "") if tier1 else "",
        "structural_signature": str(tier1.structural_signature or "") if tier1 else "",
        "novel_vs_sibling": True,
        "selection_reason": f"jit_{variant.get('goal') or 'minimal_counterfactual'}",
        "goal": variant.get("goal") or "minimal_counterfactual",
        "kept_conditions": list(variant.get("kept_conditions") or []),
        "changed_conditions": list(variant.get("changed_conditions") or []),
        "expected_shift": str(variant.get("expected_shift") or ""),
        "rubric": str(variant.get("rubric") or ""),
        "verified": True,
        "verification_note": str(variant.get("verification_note") or "verified"),
    }


def _compute_plan_revision(
    user_id: int,
    mode: str,
    material_id: int | None,
    chapter_id: int | None,
    items: Sequence[dict[str, Any]],
) -> str:
    if not items:
        return "rev_empty"
    parts = [
        f"u:{int(user_id)}",
        f"m:{mode}",
        f"mat:{material_id or 0}",
        f"ch:{chapter_id or 0}",
        *(f"{it.get('item_id')}:{it.get('item_revision')}" for it in items),
    ]
    digest = hashlib.sha256("|".join(parts).encode("utf-8")).hexdigest()[:16]
    return f"rev_{digest}"


async def _query_scoped_sources(
    db: AsyncSession,
    user_id: int,
    *,
    material_id: int | None,
    chapter_id: int | None,
    reserved_only: bool,
) -> list[QuestionSource]:
    stmt = select(QuestionSource).where(
        QuestionSource.user_id == int(user_id),
        QuestionSource.is_active.is_(True),
        QuestionSource.dispute_state != "disputed",
    )
    if reserved_only:
        stmt = stmt.where(QuestionSource.usability_level == "reserved")
    else:
        stmt = stmt.where(QuestionSource.usability_level != "reserved")

    if chapter_id is not None:
        stmt = stmt.where(QuestionSource.chapter_id == int(chapter_id))
    elif material_id is not None:
        stmt = stmt.where(QuestionSource.source_id == int(material_id))

    stmt = stmt.order_by(QuestionSource.line_no.asc(), QuestionSource.id.asc())
    return list((await db.scalars(stmt)).all())


async def _load_analyses_for_sources(
    db: AsyncSession,
    user_id: int,
    sources: Sequence[QuestionSource],
) -> tuple[dict[int, QuestionAnalysis], dict[int, QuestionAnalysis]]:
    if not sources:
        return {}, {}
    rev_by_id = {int(s.id): str(s.item_revision or "") for s in sources}
    rows = list(
        (
            await db.scalars(
                select(QuestionAnalysis)
                .where(
                    QuestionAnalysis.user_id == int(user_id),
                    QuestionAnalysis.question_source_id.in_(list(rev_by_id.keys())),
                    QuestionAnalysis.status.notin_(("superseded", "disputed", "disabled")),
                )
                .order_by(QuestionAnalysis.updated_at.desc(), QuestionAnalysis.id.desc())
            )
        ).all()
    )
    tier1_map: dict[int, QuestionAnalysis] = {}
    tier2_map: dict[int, QuestionAnalysis] = {}
    for row in rows:
        sid = int(row.question_source_id)
        if str(row.item_revision or "") != rev_by_id.get(sid):
            continue
        if row.tier == "tier1_scan" and sid not in tier1_map:
            tier1_map[sid] = row
        elif row.tier == "tier2_deep" and sid not in tier2_map:
            tier2_map[sid] = row
    return tier1_map, tier2_map


async def _load_chapter_distillation_text(
    db: AsyncSession,
    user_id: int,
    chapter_id: int | None,
) -> str:
    if not chapter_id:
        return ""
    try:
        from app.services.material_distillation_service import (
            format_chapter_distillation_for_prompt,
            get_verified_chapter_distillation,
        )
        distilled = await get_verified_chapter_distillation(db, int(user_id), int(chapter_id))
        if distilled:
            return str(format_chapter_distillation_for_prompt(distilled) or "").strip()
    except Exception:
        return ""
    return ""


def _build_compact_tier1_catalog(
    sources: Sequence[QuestionSource],
    tier1_map: dict[int, QuestionAnalysis],
) -> list[dict[str, Any]]:
    """Compact ~60-token-per-item catalog for cheap flagship LLM semantic routing."""
    catalog: list[dict[str, Any]] = []
    for src in sources:
        sid = int(src.id)
        t1 = tier1_map.get(sid)
        t1_payload = t1.payload_json if (t1 is not None and isinstance(t1.payload_json, dict)) else {}
        catalog.append({
            "source_id": sid,
            "item_no": str(src.item_no or src.locator or sid),
            "capability_tag": str(t1.capability_tag or "") if t1 is not None else "",
            "structural_signature": str(t1.structural_signature or "") if t1 is not None else "",
            "key_condition": str(t1_payload.get("key_condition") or "")[:120],
            "novel_vs_sibling": bool(t1.novel_vs_sibling) if t1 is not None else True,
            "has_options": bool(src.options_json),
            "stem_preview": str(src.stem or "")[:140],
        })
    return catalog


async def semantic_select_from_tier1(
    provider: Any,
    sources: Sequence[QuestionSource],
    tier1_map: dict[int, QuestionAnalysis],
    *,
    target_goal: str,
    count: int,
    chapter_knowledge: str = "",
) -> tuple[list[tuple[QuestionSource, str]], str]:
    """Use the LLM over ONLY the compact Tier 1 catalog (~1.5k tokens) for flagship-grade selection.

    Unlocks full semantic discrimination & dedup rationale at ~1/15th the token cost of raw full text.
    """
    from app.ai.structured import parse_structured_json
    from app.services.silent_ai_policy import call_silent_chat, resolve_silent_timeout

    if provider is None or not sources or count <= 0:
        return [], ""
    catalog = _build_compact_tier1_catalog(sources, tier1_map)
    src_by_id = {int(s.id): s for s in sources}
    prompt_payload: dict[str, Any] = {
        "target_goal": str(target_goal or "").strip() or "覆盖本范围不同核心考点与关键条件边界，避免重复计算题",
        "select_count": int(count),
        "tier1_catalog": catalog,
    }
    if str(chapter_knowledge or "").strip():
        prompt_payload["chapter_knowledge_summary"] = str(chapter_knowledge).strip()

    system_prompt = (
        "你是高区分度学习选题规划器。下面提供已完成 Tier 1 轻扫的紧凑题库目录（含每题考点、结构签名与关键条件）。\n"
        "任务：严格按 `select_count` 从目录中选出最能覆盖不同核心条件边界、最具诊断区分度、且互不重复的代表题。\n"
        "铁律：\n"
        "1. 只能从 `tier1_catalog` 中已有的 `source_id` 里挑选，严禁编造不存在的 ID，且不可重复。\n"
        "2. 优先挑选 `novel_vs_sibling=true` 且能覆盖不同考点维度与条件边界（如定理适用边界、多定理区分、参数/实根分类）的题，避开同构换数字题。\n"
        "3. 简明写出每题的入选理由 `reason` 和三题之间的整体去重说明 `dedup_rationale`。\n"
        "仅输出合法 JSON 对象，不加 Markdown 代码块：\n"
        '{"selected":[{"source_id":1,"reason":"考查的关键边界与入选理由"}],"dedup_rationale":"整体去重与互补覆盖说明"}'
    )
    timeout = resolve_silent_timeout(provider, default_timeout=35.0, local_timeout=120.0)
    raw = await call_silent_chat(
        provider,
        [{"role": "user", "content": json.dumps(prompt_payload, ensure_ascii=False)}],
        system_prompt=system_prompt,
        temperature=0.1,
        base_max_tokens=900,
        reasoning_max_tokens=3072,
        timeout=timeout,
    )
    parsed = parse_structured_json(raw)
    if not isinstance(parsed, dict):
        return [], ""
    chosen: list[tuple[QuestionSource, str]] = []
    seen_ids: set[int] = set()
    for entry in parsed.get("selected") if isinstance(parsed.get("selected"), list) else []:
        if not isinstance(entry, dict):
            continue
        try:
            sid = int(entry.get("source_id"))
        except (TypeError, ValueError):
            continue
        if sid in seen_ids or sid not in src_by_id:
            continue
        seen_ids.add(sid)
        reason = str(entry.get("reason") or "tier1_semantic_select").strip()[:260]
        chosen.append((src_by_id[sid], reason))
        if len(chosen) >= count:
            break
    dedup_rationale = str(parsed.get("dedup_rationale") or "").strip()[:500]
    return chosen, dedup_rationale


async def match_anchor_for_misconception(
    provider: Any,
    sources: Sequence[QuestionSource],
    tier1_map: dict[int, QuestionAnalysis],
    *,
    learner_wrong_answer: str,
    chapter_knowledge: str = "",
) -> dict[str, Any]:
    """Match a learner misconception to the best Tier 1 anchor source, or route to knowledge-card mode.

    Prevents forcing an unrelated problem (e.g. an inequality) to diagnose a different
    misconception (e.g. Rolle endpoint continuity or root count).
    """
    from app.ai.structured import parse_structured_json
    from app.services.silent_ai_policy import call_silent_chat, resolve_silent_timeout

    if provider is None or not str(learner_wrong_answer or "").strip():
        return {"anchor_source": None, "anchor_mode": "knowledge_card", "reason": "no_provider_or_misconception"}

    catalog = _build_compact_tier1_catalog(sources, tier1_map)
    src_by_id = {int(s.id): s for s in sources}
    payload = {
        "learner_misconception": str(learner_wrong_answer).strip()[:1200],
        "chapter_knowledge_summary": str(chapter_knowledge or "").strip(),
        "tier1_catalog": catalog,
    }
    system_prompt = (
        "你是错因锚点路由器。给出一句学生具体误解，以及本章节的紧凑 Tier 1 题库目录和知识卡片。\n"
        "判断：题库中是否存在某一道原题**直接考查该误解对应的核心机制**，适合作为“改 1 个条件构造最小反例”的母题？\n"
        "- 若存在高度匹配的母题，返回 `anchor_mode=\"source\"` 和该题的 `source_id`。\n"
        "- 若题库里没有直接对口的母题（强行改无关原题会跑题），返回 `anchor_mode=\"knowledge_card\"` 和 `source_id=null`，让后续基于教材核心定理直接构造最精准的最小反例。\n"
        "仅输出合法 JSON：\n"
        '{"anchor_mode":"source|knowledge_card","source_id":null,"reason":"简短匹配或转知识卡理由"}'
    )
    timeout = resolve_silent_timeout(provider, default_timeout=25.0, local_timeout=90.0)
    raw = await call_silent_chat(
        provider,
        [{"role": "user", "content": json.dumps(payload, ensure_ascii=False)}],
        system_prompt=system_prompt,
        temperature=0.05,
        base_max_tokens=400,
        reasoning_max_tokens=1536,
        timeout=timeout,
    )
    parsed = parse_structured_json(raw)
    if not isinstance(parsed, dict):
        return {"anchor_source": None, "anchor_mode": "knowledge_card", "reason": "parse_fallback"}
    mode = str(parsed.get("anchor_mode") or "knowledge_card").strip().lower()
    raw_sid = parsed.get("source_id")
    matched_src: QuestionSource | None = None
    if mode == "source" and raw_sid is not None:
        try:
            sid = int(raw_sid)
            matched_src = src_by_id.get(sid)
        except (TypeError, ValueError):
            matched_src = None
    if matched_src is None:
        return {
            "anchor_source": None,
            "anchor_mode": "knowledge_card",
            "reason": str(parsed.get("reason") or "direct_knowledge_card_counterfactual")[:240],
        }
    return {
        "anchor_source": matched_src,
        "anchor_mode": "source",
        "reason": str(parsed.get("reason") or "matched_tier1_anchor")[:240],
    }


async def plan_targeted_practice(
    db: AsyncSession,
    user_id: int,
    *,
    material_id: int | None = None,
    chapter_id: int | None = None,
    target_goal: str = "",
    count: int = 3,
    mode: Literal["practice", "formal"] = "practice",
    explain_first: bool = False,
    originals_only: bool = False,
    generate_counterfactual: bool = False,
    learner_wrong_answer: str = "",
    format_hint: str = "short_answer",
    spiral_stage: str | None = None,
    use_semantic_selection: bool | None = None,
    provider_override: Any = None,
    sessions: Any = None,
) -> dict[str, Any]:
    """Plan a frozen, versioned targeted practice or formal assessment set."""
    uid = int(user_id)
    normalized_mode: Literal["practice", "formal"] = "formal" if mode == "formal" else "practice"
    requested_count = max(0, min(50, int(count)))
    plan_id = f"plan_{uuid4().hex[:16]}"
    goal_text = str(target_goal or "").strip()

    # 1. Explicit "explain first / no quiz" directive always wins immediately.
    if explain_first:
        return {
            "plan_id": plan_id,
            "revision": "rev_explain_first",
            "mode": normalized_mode,
            "material_id": material_id,
            "chapter_id": chapter_id,
            "target_goal": goal_text,
            "requested_count": requested_count,
            "count": 0,
            "items": [],
            "shortage_reason": "explain_first",
            "practice_fallback_available": False,
            "cold_start_used": False,
            "generated_variant_count": 0,
        }

    # Resolve material_id from chapter when only chapter_id is supplied (ownership-checked).
    effective_material_id = material_id
    scoped_chapter: Chapter | None = None
    if chapter_id is not None:
        scoped_chapter = await db.scalar(
            select(Chapter)
            .join(Material, Material.id == Chapter.material_id)
            .where(Chapter.id == int(chapter_id), Material.user_id == uid)
        )
        if scoped_chapter is not None and effective_material_id is None:
            effective_material_id = int(scoped_chapter.material_id)

    # 2. Formal mode: ONLY active, non-disputed `reserved` sources; NEVER JIT generation!
    if normalized_mode == "formal":
        reserved_sources = await _query_scoped_sources(
            db,
            uid,
            material_id=effective_material_id,
            chapter_id=chapter_id,
            reserved_only=True,
        )
        tier1_map, _ = await _load_analyses_for_sources(db, uid, reserved_sources)
        div_candidates = [
            DiversityCandidate(
                index=idx,
                payload=src,
                text=f"{src.shared_context or ''}\n{src.stem or ''}".strip(),
                capability_tag=tier1_map[int(src.id)].capability_tag if int(src.id) in tier1_map else "",
                structural_signature=(
                    tier1_map[int(src.id)].structural_signature if int(src.id) in tier1_map else ""
                ),
                novel_vs_sibling=(
                    bool(tier1_map[int(src.id)].novel_vs_sibling) if int(src.id) in tier1_map else None
                ),
                usability_level="reserved",
            )
            for idx, src in enumerate(reserved_sources)
        ]
        chosen = select_diverse_candidates(div_candidates, target_goal=goal_text, limit=requested_count)
        items = [
            _serialize_planned_source(
                cand.payload,
                mode="formal",
                tier1=tier1_map.get(int(cand.payload.id)),
                tier2=None,
                selection_reason=reason,
            )
            for cand, reason in chosen
        ]
        shortage_reason: str | None = None
        practice_fallback_available = False
        if len(items) < requested_count:
            shortage_reason = "needs_question"
            fallback_stmt = select(func.count(QuestionSource.id)).where(
                QuestionSource.user_id == uid,
                QuestionSource.is_active.is_(True),
                QuestionSource.dispute_state != "disputed",
                QuestionSource.usability_level != "reserved",
            )
            if chapter_id is not None:
                fallback_stmt = fallback_stmt.where(QuestionSource.chapter_id == int(chapter_id))
            elif effective_material_id is not None:
                fallback_stmt = fallback_stmt.where(QuestionSource.source_id == int(effective_material_id))
            fallback_count = int((await db.scalar(fallback_stmt)) or 0)
            practice_fallback_available = fallback_count > 0

        return {
            "plan_id": plan_id,
            "revision": _compute_plan_revision(uid, "formal", effective_material_id, chapter_id, items),
            "mode": "formal",
            "material_id": effective_material_id,
            "chapter_id": chapter_id,
            "target_goal": goal_text,
            "requested_count": requested_count,
            "count": len(items),
            "items": items,
            "shortage_reason": shortage_reason,
            "practice_fallback_available": practice_fallback_available,
            "cold_start_used": False,
            "generated_variant_count": 0,
        }

    # 3. Practice mode: 0-second cold start + high-discrimination selection
    cold_start_used = False
    practice_sources = await _query_scoped_sources(
        db,
        uid,
        material_id=effective_material_id,
        chapter_id=chapter_id,
        reserved_only=False,
    )
    if not practice_sources and effective_material_id is not None:
        material = await db.scalar(
            select(Material).where(
                Material.id == int(effective_material_id),
                Material.user_id == uid,
            )
        )
        if material is not None:
            try:
                from app.services.question_source_service import sync_material_question_sources

                await sync_material_question_sources(
                    db,
                    uid,
                    material,
                    chapter=scoped_chapter,
                )
                await db.flush()
                try:
                    from app.services.question_distillation_service import enqueue_tier1_question_scan
                    if await enqueue_tier1_question_scan(
                        db, uid, int(effective_material_id), chapter_id=chapter_id, delay_seconds=5,
                    ):
                        from app.services.coach_idle_digest_worker import trigger_idle_digest_wakeup
                        trigger_idle_digest_wakeup(reason="question_tier1_scan")
                except Exception:
                    logger.debug("Silent Tier-1 enqueue skipped on targeted practice cold start", exc_info=True)
                cold_start_used = True
                practice_sources = await _query_scoped_sources(
                    db,
                    uid,
                    material_id=effective_material_id,
                    chapter_id=chapter_id,
                    reserved_only=False,
                )
            except Exception as exc:
                logger.warning("Cold-start Tier 0 sync skipped for material %s: %s", effective_material_id, exc)

    tier1_map, tier2_map = await _load_analyses_for_sources(db, uid, practice_sources)
    chapter_distill_text = ""
    if practice_sources:
        first_ch = chapter_id or practice_sources[0].chapter_id
        chapter_distill_text = await _load_chapter_distillation_text(db, uid, first_ch)

    dedup_rationale = ""
    semantic_chosen: list[tuple[QuestionSource, str]] = []
    should_semantic_select = (
        bool(use_semantic_selection)
        if use_semantic_selection is not None
        else (not originals_only and bool(goal_text))
    )
    if (
        should_semantic_select
        and provider_override is not None
        and len(practice_sources) > requested_count
        and tier1_map
    ):
        try:
            semantic_chosen, dedup_rationale = await semantic_select_from_tier1(
                provider_override,
                practice_sources,
                tier1_map,
                target_goal=goal_text,
                count=requested_count,
                chapter_knowledge=chapter_distill_text,
            )
        except Exception as exc:
            logger.warning("Tier 1 semantic selection failed, falling back to deterministic diversity: %s", exc)
            semantic_chosen = []

    if len(semantic_chosen) >= min(requested_count, len(practice_sources)):
        chosen_pairs: list[tuple[QuestionSource, str]] = semantic_chosen[:requested_count]
    else:
        div_candidates = [
            DiversityCandidate(
                index=idx,
                payload=src,
                text=f"{src.shared_context or ''}\n{src.stem or ''}".strip(),
                capability_tag=tier1_map[int(src.id)].capability_tag if int(src.id) in tier1_map else "",
                structural_signature=(
                    tier1_map[int(src.id)].structural_signature if int(src.id) in tier1_map else ""
                ),
                novel_vs_sibling=(
                    bool(tier1_map[int(src.id)].novel_vs_sibling) if int(src.id) in tier1_map else None
                ),
                usability_level=str(src.usability_level or "practice"),
            )
            for idx, src in enumerate(practice_sources)
        ]
        chosen = select_diverse_candidates(div_candidates, target_goal=goal_text, limit=requested_count)
        chosen_pairs = [(cand.payload, reason) for cand, reason in chosen]
    selected_sources: list[QuestionSource] = [src for src, _ in chosen_pairs]

    # 4. Optional JIT Tier 2 deep analysis & counterfactual variant (only in practice mode)
    if selected_sources and not originals_only and not chapter_distill_text and (sessions is not None or generate_counterfactual):
        first_ch = chapter_id or selected_sources[0].chapter_id
        chapter_distill_text = await _load_chapter_distillation_text(db, uid, first_ch)

    if selected_sources and not originals_only and sessions is not None:
        missing_tier2 = [
            src
            for src in selected_sources[:2]
            if int(src.id) not in tier2_map or tier2_map[int(src.id)].status != "ready"
        ]
        should_run_tier2 = bool(missing_tier2 and (provider_override is not None or generate_counterfactual))
        if missing_tier2 and not should_run_tier2:
            from app.models.ai_settings import AIProviderSetting

            has_active_provider = await db.scalar(
                select(AIProviderSetting.id)
                .where(
                    AIProviderSetting.user_id == uid,
                    AIProviderSetting.enabled.is_(True),
                    AIProviderSetting.is_active.is_(True),
                )
                .limit(1)
            )
            should_run_tier2 = has_active_provider is not None
        if should_run_tier2:
            try:
                from app.services.question_distillation_service import ensure_tier2_deep_analysis

                for src in missing_tier2:
                    try:
                        await ensure_tier2_deep_analysis(
                            sessions,
                            uid,
                            int(src.id),
                            chapter_distillation_text=chapter_distill_text,
                            provider_override=provider_override,
                        )
                    except Exception as exc:
                        logger.warning("JIT Tier 2 analysis skipped for source %s: %s", src.id, exc)
                _, tier2_map = await _load_analyses_for_sources(db, uid, selected_sources)
            except Exception as exc:
                logger.warning("Unable to import/run JIT Tier 2 analysis: %s", exc)

    items = [
        _serialize_planned_source(
            src,
            mode="practice",
            tier1=tier1_map.get(int(src.id)),
            tier2=tier2_map.get(int(src.id)),
            selection_reason=reason,
        )
        for src, reason in chosen_pairs
    ]

    generated_variant_count = 0
    rejected_variants: list[dict[str, Any]] = []
    if generate_counterfactual and not originals_only and selected_sources and requested_count > 0:
        anchor_source = selected_sources[0]
        anchor_t1 = tier1_map.get(int(anchor_source.id))
        anchor_t2 = tier2_map.get(int(anchor_source.id))
        anchor_t2_payload = (
            dict(anchor_t2.payload_json)
            if anchor_t2 is not None and isinstance(anchor_t2.payload_json, dict)
            else None
        )
        owned_provider = None
        active_provider = provider_override
        try:
            if active_provider is None:
                owned_provider = await AIProviderFactory.create_provider(
                    db=db,
                    scenario="review",
                    user_id=uid,
                )
                active_provider = owned_provider
            variant = await generate_jit_counterfactual_variant(
                active_provider,
                source=anchor_source,
                tier2_analysis=anchor_t2_payload,
                chapter_knowledge=chapter_distill_text,
                learner_wrong_answer=learner_wrong_answer,
                goal="minimal_counterfactual",
                format_hint=format_hint,
                spiral_stage=spiral_stage,
            )
            if variant.get("verified") is True and variant.get("usability_level") == "practice":
                try:
                    await cache_variant_on_analysis(db, uid, int(anchor_source.id), variant)
                except Exception:
                    pass
                variant_item = _serialize_planned_variant(
                    variant,
                    anchor_source=anchor_source,
                    tier1=anchor_t1,
                )
                if len(items) < requested_count:
                    items.append(variant_item)
                elif requested_count == 1:
                    items = [variant_item]
                else:
                    items[-1] = variant_item
                generated_variant_count = 1
            else:
                rejected_variants.append({
                    "variant_id": variant.get("variant_id"),
                    "verification_note": variant.get("verification_note"),
                    "verification_issues": variant.get("verification_issues") or [],
                    "usability_level": variant.get("usability_level") or "needs_check",
                })
        except Exception as exc:
            logger.warning("JIT counterfactual generation skipped for source %s: %s", anchor_source.id, exc)
        finally:
            if owned_provider is not None:
                await close_provider_safely(owned_provider)

    practice_shortage: str | None = None
    if requested_count > 0:
        if len(items) == 0:
            practice_shortage = "needs_question"
        elif len(items) < requested_count:
            practice_shortage = "insufficient_questions"

    result: dict[str, Any] = {
        "plan_id": plan_id,
        "revision": _compute_plan_revision(uid, "practice", effective_material_id, chapter_id, items),
        "mode": "practice",
        "material_id": effective_material_id,
        "chapter_id": chapter_id,
        "target_goal": goal_text,
        "requested_count": requested_count,
        "count": len(items),
        "items": items,
        "shortage_reason": practice_shortage,
        "practice_fallback_available": False,
        "cold_start_used": cold_start_used,
        "generated_variant_count": generated_variant_count,
        "dedup_rationale": dedup_rationale,
    }
    if rejected_variants:
        result["rejected_variants"] = rejected_variants
    return result
