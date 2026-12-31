"""Folder-level cross-document distillation (Reduce across multiple files in the same folder).

Ideal for learners who split a book or course across multiple Markdown/PDF files inside a folder
(e.g. ``深入理解agent / 00-前言.md``, ``01-第01章.md``, ``02-第02章.md``).
Reuses ``MaterialDistillation(scope="folder")`` and ``AgentJob(agent="chapter_distill", task="distill_folder")``
with zero new DB migrations, zero DB locks across LLM calls, and full budget governance.
"""
from __future__ import annotations

import hashlib
import json
import logging
import re
from datetime import datetime
from typing import Any, Literal
from uuid import uuid4

from pydantic import BaseModel, Field, field_validator
from sqlalchemy import case, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.ai.base import close_provider_safely
from app.ai.structured import parse_structured_json
from app.config import settings
from app.models.agent import AgentJob
from app.models.material import Chapter, Material
from app.models.material_distillation import MaterialDistillation
from app.services.agent_budget_service import get_agent_kernel_daily_budget
from app.services.distillation_worthiness import assess_distillation_worthiness
from app.services.doc_role_service import effective_role
from app.services.material_distillation_service import (
    CHAPTER_DISTILL_AGENT,
    EXTRACTOR_VERSION,
    _synthesis_json_char_budget,
    cancel_material_distillation,
    partition_json_items_lossless,
    prefer_current_extractor_version_order,
    queue_book_background_chapters,
)
from app.services.folder_mindmap_service import parse_material_folder_parts
from app.services.project_folder_service import normalize_folder_path
from app.services.silent_ai_policy import (
    call_silent_chat,
    classify_silent_ai_failure,
    get_active_ai_config_state,
    get_effective_silent_daily_limits,
    is_silent_agent_in_backoff,
    resolve_silent_timeout,
)
from app.utils.mutation_lock import lock_user_mutation
from app.utils.utc import to_utc_iso, utc_now_db

logger = logging.getLogger(__name__)

FOLDER_DISTILL_SCENARIO = "folder_distill_v1"
FOLDER_MIN_DISTILLED_MATERIALS = 2

DifficultyTier = Literal["foundation", "intermediate", "advanced", "mixed"]
CollectionMode = Literal["sequential_chapters", "parallel_multi_source", "mixed"]

_DIFFICULTY_TIER_LABELS: dict[DifficultyTier, str] = {
    "foundation": "基础入门",
    "intermediate": "中阶进阶",
    "advanced": "拔高拓展",
    "mixed": "阶梯综合",
}

_COLLECTION_MODE_LABELS: dict[CollectionMode, str] = {
    "sequential_chapters": "连续分章串联",
    "parallel_multi_source": "平行多书对照与难度分层路由",
    "mixed": "分章主线 + 平行多源混合",
}

_MIXED_TIER_TOKENS: tuple[str, ...] = (
    "mixed", "progressive", "tiered", "comprehensive", "multi-level", "multilevel",
    "all-level", "all_level", "阶梯", "混合", "综合", "梯度", "分层",
    "由浅入深", "从入门到", "从基础到", "基础到", "入门到",
)
_MID_EXPLICIT_TIER_TOKENS: tuple[str, ...] = (
    "intermediate", "medium", "moderate", "standard", "mid-level", "mid_level",
    "中阶", "中等", "中高", "中级", "中偏", "中难", "常规", "标准",
)
_FOUNDATION_TIER_TOKENS: tuple[str, ...] = (
    "foundation", "foundational", "beginner", "basic", "intro", "introductory",
    "elementary", "novice", "primer", "easy",
    "基础", "入门", "初阶", "初级", "零基础", "启蒙", "浅显", "通俗", "偏易",
)
_ADVANCED_TIER_TOKENS: tuple[str, ...] = (
    "advanced", "hard", "expert", "mastery", "olympiad", "competition",
    "graduate", "rigorous", "challenging", "challenge", "deep",
    "拔高", "高阶", "压轴", "难题", "竞赛", "深化", "拓展", "高难", "偏难", "硬核", "专题突破",
)
_MID_SOFT_TIER_TOKENS: tuple[str, ...] = ("进阶", "强化", "提高", "核心", "mid")

_MIXED_MODE_TOKENS: tuple[str, ...] = ("mixed", "hybrid", "both", "混合", "复合")
_PARALLEL_MODE_TOKENS: tuple[str, ...] = (
    "parallel_multi_source", "parallel", "multi_source", "multi-source",
    "multi_book", "multi-book", "multi_books", "competing", "complementary",
    "多书", "平行", "多源", "多本", "同主题", "互补", "对照",
)
_SEQUENTIAL_MODE_TOKENS: tuple[str, ...] = (
    "sequential_chapters", "sequential", "chapters", "chapter_series",
    "single_book", "linear", "分章", "顺序", "连载", "单书", "章节",
)


def _clip_str(val: Any, max_len: int) -> str:
    if isinstance(val, dict):
        parts = [str(v).strip() for v in val.values() if str(v or "").strip()]
        text = "：".join(parts)
    elif isinstance(val, list):
        text = "；".join(str(x).strip() for x in val if str(x or "").strip())
    else:
        text = str(val or "").strip()
    return text[:max_len].strip()


def _clip_str_list(val: Any, *, max_items: int | None = None, item_max_len: int = 300) -> list[str]:
    if isinstance(val, str):
        raw_items = [seg.strip() for seg in re.split(r"[;；、\n]+", val) if seg.strip()]
    elif isinstance(val, list):
        raw_items = val
    else:
        return []
    out: list[str] = []
    seen: set[str] = set()
    for x in raw_items:
        s = _clip_str(x, item_max_len)
        if not s or s in seen:
            continue
        seen.add(s)
        out.append(s)
        if max_items is not None and len(out) >= max_items:
            break
    return out


def _coerce_positive_int(val: Any) -> int | None:
    if isinstance(val, bool) or val is None:
        return None
    if isinstance(val, int):
        return val if val > 0 else None
    s = str(val).strip()
    if not s:
        return None
    if s.isdigit():
        num = int(s)
        return num if num > 0 else None
    return None


def normalize_difficulty_tier(value: Any, *, default: DifficultyTier = "intermediate") -> DifficultyTier:
    """Normalize English/Chinese difficulty tier labels into canonical 4-tier literals."""
    s = str(value or "").strip().lower()
    if not s:
        return default
    if s in ("foundation", "intermediate", "advanced", "mixed"):
        return s  # type: ignore[return-value]
    if any(tok in s for tok in _MIXED_TIER_TOKENS):
        return "mixed"
    # Neutralize "中高" before scanning for "高难" so "中高难度" never misclassifies as advanced.
    s_no_mid_high = s.replace("中高", "")
    has_found = any(tok in s for tok in _FOUNDATION_TIER_TOKENS)
    has_adv = any(tok in s_no_mid_high for tok in _ADVANCED_TIER_TOKENS)
    if has_found and has_adv:
        return "mixed"
    if any(tok in s for tok in _MID_EXPLICIT_TIER_TOKENS):
        return "intermediate"
    if has_adv:
        return "advanced"
    if has_found:
        return "foundation"
    if any(tok in s for tok in _MID_SOFT_TIER_TOKENS):
        return "intermediate"
    return default


def normalize_collection_mode(value: Any, *, default: CollectionMode = "sequential_chapters") -> CollectionMode:
    """Normalize English/Chinese folder collection mode aliases into canonical literals."""
    s = str(value or "").strip().lower()
    if not s:
        return default
    if s in ("sequential_chapters", "parallel_multi_source", "mixed"):
        return s  # type: ignore[return-value]
    if any(tok in s for tok in _MIXED_MODE_TOKENS):
        return "mixed"
    if any(tok in s for tok in _PARALLEL_MODE_TOKENS):
        return "parallel_multi_source"
    if any(tok in s for tok in _SEQUENTIAL_MODE_TOKENS):
        return "sequential_chapters"
    return default


def _normalize_difficulty_profile(raw: Any) -> dict[str, str] | None:
    """Normalize an optional single-material difficulty_profile dict from payload_json."""
    if not isinstance(raw, dict):
        return None
    raw_tier = raw.get("tier") or raw.get("difficulty_tier")
    concept_depth = _clip_str(raw.get("concept_depth"), 200)
    exercise_difficulty = _clip_str(raw.get("exercise_difficulty"), 200)
    audience_hint = _clip_str(raw.get("audience_hint"), 200)
    if not (raw_tier or concept_depth or exercise_difficulty or audience_hint):
        return None
    return {
        "tier": normalize_difficulty_tier(raw_tier),
        "concept_depth": concept_depth,
        "exercise_difficulty": exercise_difficulty,
        "audience_hint": audience_hint,
    }


class MentalModelItem(BaseModel):
    name: str = Field(min_length=1, max_length=200)
    mechanism: str = Field(min_length=2, max_length=600)
    when_to_use: str = Field(default="", max_length=400)
    pitfalls: list[str] = Field(default_factory=list)


class FolderSourceProfile(BaseModel):
    material_id: int
    title: str = Field(default="", max_length=240)
    difficulty_tier: DifficultyTier = "intermediate"
    difficulty_note: str = Field(default="", max_length=320)
    style_tags: list[str] = Field(default_factory=list)
    strengths: list[str] = Field(default_factory=list)
    weak_or_brief_areas: list[str] = Field(default_factory=list)

    @field_validator("difficulty_tier", mode="before")
    @classmethod
    def _coerce_difficulty_tier(cls, v: Any) -> DifficultyTier:
        return normalize_difficulty_tier(v)


class TopicRoutingCandidate(BaseModel):
    material_id: int
    chapter_id: int | None = None
    title: str = Field(default="", max_length=240)
    chapter_title: str = Field(default="", max_length=240)
    difficulty_tier: DifficultyTier = "intermediate"
    best_for: str = Field(default="", max_length=200)
    reason: str = Field(default="", max_length=360)

    @field_validator("difficulty_tier", mode="before")
    @classmethod
    def _coerce_difficulty_tier(cls, v: Any) -> DifficultyTier:
        return normalize_difficulty_tier(v)


class TopicRoutingEntry(BaseModel):
    topic: str = Field(min_length=1, max_length=200)
    recommended_sources: list[TopicRoutingCandidate] = Field(default_factory=list)


class PerspectiveViewpoint(BaseModel):
    material_id: int
    title: str = Field(default="", max_length=240)
    angle: str = Field(min_length=1, max_length=400)


class PerspectiveTension(BaseModel):
    topic: str = Field(min_length=1, max_length=200)
    viewpoints: list[PerspectiveViewpoint] = Field(default_factory=list)
    synthesis: str = Field(default="", max_length=500)


class FolderDistillationOutput(BaseModel):
    summary_index: str = Field(default="", max_length=600)
    mental_models: list[MentalModelItem] = Field(default_factory=list)
    concept_chain: list[str] = Field(default_factory=list)
    honest_limits: list[str] = Field(default_factory=list)
    collection_mode: CollectionMode = "sequential_chapters"
    source_profiles: list[FolderSourceProfile] = Field(default_factory=list)
    topic_routing_map: list[TopicRoutingEntry] = Field(default_factory=list)
    perspectives_and_tensions: list[PerspectiveTension] = Field(default_factory=list)

    @field_validator("collection_mode", mode="before")
    @classmethod
    def _coerce_collection_mode(cls, v: Any) -> CollectionMode:
        return normalize_collection_mode(v)


FOLDER_SYSTEM_PROMPT = (
    "你是文件夹跨篇知识骨架与多书择优路由汇聚器。输入是同一学习文件夹内多份资料（可能是单本书的连续分章文档，也可能是同一学科下多位作者的平行教材、讲义或习题集/真题，或两者混合）已提炼的知识卡片、章节摘要、难度画像与骨架（或分批归并的中间骨架）。\n"
    "第一步：先判断该文件夹的组织形态 `collection_mode`：\n"
    "1. `sequential_chapters`：同一本书或课程拆成的连续章节（如 Ch01、Ch02、Ch03）→ 重点打通跨篇因果主线与章节难度递进；`source_profiles` 可精炼标注定位，`topic_routing_map` 与 `perspectives_and_tensions` 仅在确有必要时填写。\n"
    "2. `parallel_multi_source`：2 份及以上平行或互补资料（如多本不同作者的《高等数学》、或教材 + 讲义 + 习题集/试卷）→ 严禁抹平作者风格与难度差异！必须：\n"
    "   - 在 `source_profiles` 中逐份刻画每份资料的 `difficulty_tier`（foundation 基础入门 / intermediate 中阶进阶 / advanced 拔高拓展 / mixed 阶梯综合），在 `difficulty_note` 中明确区分概念讲解深度与课后例题/习题难度，并提炼 `style_tags`、`strengths` 与 `weak_or_brief_areas`；\n"
    "   - 在 `topic_routing_map` 中按核心知识点建立难度梯度的跨书择优路由，指明概念入门、中阶题型巩固、拔高证明/压轴训练分别最推荐哪份资料的哪个章节（优先精确填写输入中给出的 `chapter_id` 与 `chapter_title`），并说明 `best_for` 与 `reason`；\n"
    "   - 在 `perspectives_and_tensions` 中对照不同作者在同一知识点上的证明路线、直觉视角、符号口径或边界强调差异，并给出 `synthesis` 融通结论。\n"
    "3. `mixed`：同时包含分章系列与平行补充教材/习题集 → 兼顾主线因果链与多源难度路由对照。\n"
    "铁律：\n"
    "- 严禁编造 `material_id` 或 `chapter_id`，只能使用输入 JSON 中真实给出的数字 ID；若某资料无对应章节或为全书级推荐，`chapter_id` 填 `null`、`chapter_title` 填 \"\"。\n"
    "- `difficulty_tier` 只能取 foundation / intermediate / advanced / mixed；`collection_mode` 只能取 sequential_chapters / parallel_multi_source / mixed。\n"
    "- 提炼原则：不设死板条数上限也不硬凑——有几条真正贯穿多篇资料的底层规律、跨书路由或视角对照就归并几条，主动合并同类项，绝不按文件名逐篇机械复述。\n"
    "仅输出合法 JSON 对象，不加 Markdown 代码块：\n"
    '{"collection_mode":"sequential_chapters","summary_index":"不超过360字的文件夹跨篇思维骨架与多书协同索引",'
    '"mental_models":[{"name":"...","mechanism":"...","when_to_use":"...","pitfalls":["..."]}],'
    '"concept_chain":["..."],"honest_limits":["..."],'
    '"source_profiles":[{"material_id":1,"title":"...","difficulty_tier":"foundation","difficulty_note":"概念直觉入门、习题偏基础","style_tags":["..."],"strengths":["..."],"weak_or_brief_areas":["..."]}],'
    '"topic_routing_map":[{"topic":"...","recommended_sources":[{"material_id":1,"chapter_id":10,"title":"...","chapter_title":"...","difficulty_tier":"foundation","best_for":"...","reason":"..."}]}],'
    '"perspectives_and_tensions":[{"topic":"...","viewpoints":[{"material_id":1,"title":"...","angle":"..."}],"synthesis":"..."}]}'
)


def _sanitize_folder_raw(raw: Any) -> dict[str, Any]:
    """Sanitize raw LLM/stored folder distillation JSON into schema-safe primitives."""
    if not isinstance(raw, dict):
        return FolderDistillationOutput().model_dump()

    models_out: list[dict[str, Any]] = []
    seen_models: set[str] = set()
    for mm in (raw.get("mental_models") if isinstance(raw.get("mental_models"), list) else []):
        if not isinstance(mm, dict):
            continue
        name = _clip_str(mm.get("name"), 200)
        mech = _clip_str(mm.get("mechanism"), 600)
        if not name or len(mech) < 2:
            continue
        key = name.lower()
        if key in seen_models:
            continue
        seen_models.add(key)
        models_out.append({
            "name": name,
            "mechanism": mech,
            "when_to_use": _clip_str(mm.get("when_to_use"), 400),
            "pitfalls": _clip_str_list(mm.get("pitfalls"), item_max_len=240),
        })

    profiles_by_mid: dict[int, dict[str, Any]] = {}
    profile_order: list[int] = []
    for sp in (raw.get("source_profiles") if isinstance(raw.get("source_profiles"), list) else []):
        if not isinstance(sp, dict):
            continue
        mid = _coerce_positive_int(sp.get("material_id"))
        if mid is None:
            continue
        tier = normalize_difficulty_tier(sp.get("difficulty_tier") or sp.get("tier"))
        title = _clip_str(sp.get("title"), 240)
        note = _clip_str(sp.get("difficulty_note"), 320)
        tags = _clip_str_list(sp.get("style_tags"), item_max_len=80)
        strengths = _clip_str_list(sp.get("strengths"), item_max_len=200)
        weak = _clip_str_list(sp.get("weak_or_brief_areas"), item_max_len=200)
        if mid not in profiles_by_mid:
            profile_order.append(mid)
            profiles_by_mid[mid] = {
                "material_id": mid,
                "title": title,
                "difficulty_tier": tier,
                "difficulty_note": note,
                "style_tags": tags,
                "strengths": strengths,
                "weak_or_brief_areas": weak,
            }
        else:
            existing = profiles_by_mid[mid]
            if not existing["title"] and title:
                existing["title"] = title
            if not existing["difficulty_note"] and note:
                existing["difficulty_note"] = note
            if existing["difficulty_tier"] != tier:
                existing["difficulty_tier"] = "mixed"
            existing["style_tags"] = list(dict.fromkeys([*existing["style_tags"], *tags]))
            existing["strengths"] = list(dict.fromkeys([*existing["strengths"], *strengths]))
            existing["weak_or_brief_areas"] = list(dict.fromkeys([*existing["weak_or_brief_areas"], *weak]))

    routing_by_topic: dict[str, dict[str, Any]] = {}
    routing_order: list[str] = []
    for entry in (raw.get("topic_routing_map") if isinstance(raw.get("topic_routing_map"), list) else []):
        if not isinstance(entry, dict):
            continue
        topic = _clip_str(entry.get("topic"), 200)
        if not topic:
            continue
        tkey = topic.casefold()
        cands_raw = entry.get("recommended_sources")
        if not isinstance(cands_raw, list):
            continue
        cands_clean: list[dict[str, Any]] = []
        for c in cands_raw:
            if not isinstance(c, dict):
                continue
            mid = _coerce_positive_int(c.get("material_id"))
            if mid is None:
                continue
            cid = _coerce_positive_int(c.get("chapter_id"))
            cands_clean.append({
                "material_id": mid,
                "chapter_id": cid,
                "title": _clip_str(c.get("title"), 240),
                "chapter_title": _clip_str(c.get("chapter_title"), 240),
                "difficulty_tier": normalize_difficulty_tier(c.get("difficulty_tier") or c.get("tier")),
                "best_for": _clip_str(c.get("best_for"), 200),
                "reason": _clip_str(c.get("reason"), 360),
            })
        if not cands_clean:
            continue
        if tkey not in routing_by_topic:
            routing_order.append(tkey)
            routing_by_topic[tkey] = {"topic": topic, "recommended_sources": []}
        seen_rc = {
            (r["material_id"], r["chapter_id"])
            for r in routing_by_topic[tkey]["recommended_sources"]
        }
        for c in cands_clean:
            rkey = (c["material_id"], c["chapter_id"])
            if rkey not in seen_rc:
                seen_rc.add(rkey)
                routing_by_topic[tkey]["recommended_sources"].append(c)

    tensions_by_topic: dict[str, dict[str, Any]] = {}
    tensions_order: list[str] = []
    for pt in (raw.get("perspectives_and_tensions") if isinstance(raw.get("perspectives_and_tensions"), list) else []):
        if not isinstance(pt, dict):
            continue
        topic = _clip_str(pt.get("topic"), 200)
        if not topic:
            continue
        tkey = topic.casefold()
        vps_raw = pt.get("viewpoints")
        if not isinstance(vps_raw, list):
            continue
        vps_clean: list[dict[str, Any]] = []
        for vp in vps_raw:
            if not isinstance(vp, dict):
                continue
            mid = _coerce_positive_int(vp.get("material_id"))
            angle = _clip_str(vp.get("angle"), 400)
            if mid is None or not angle:
                continue
            vps_clean.append({
                "material_id": mid,
                "title": _clip_str(vp.get("title"), 240),
                "angle": angle,
            })
        if not vps_clean:
            continue
        synthesis = _clip_str(pt.get("synthesis"), 500)
        if tkey not in tensions_by_topic:
            tensions_order.append(tkey)
            tensions_by_topic[tkey] = {"topic": topic, "viewpoints": [], "synthesis": synthesis}
        elif synthesis and synthesis not in tensions_by_topic[tkey]["synthesis"]:
            prev = tensions_by_topic[tkey]["synthesis"]
            tensions_by_topic[tkey]["synthesis"] = _clip_str(f"{prev}；{synthesis}" if prev else synthesis, 500)
        seen_vp = {
            (v["material_id"], v["angle"].casefold())
            for v in tensions_by_topic[tkey]["viewpoints"]
        }
        for v in vps_clean:
            vkey = (v["material_id"], v["angle"].casefold())
            if vkey not in seen_vp:
                seen_vp.add(vkey)
                tensions_by_topic[tkey]["viewpoints"].append(v)

    return {
        "summary_index": _clip_str(raw.get("summary_index"), 600),
        "mental_models": models_out,
        "concept_chain": _clip_str_list(raw.get("concept_chain"), item_max_len=240),
        "honest_limits": _clip_str_list(raw.get("honest_limits"), item_max_len=240),
        "collection_mode": normalize_collection_mode(raw.get("collection_mode")),
        "source_profiles": [profiles_by_mid[mid] for mid in profile_order],
        "topic_routing_map": [
            routing_by_topic[k] for k in routing_order if routing_by_topic[k]["recommended_sources"]
        ],
        "perspectives_and_tensions": [
            tensions_by_topic[k] for k in tensions_order if tensions_by_topic[k]["viewpoints"]
        ],
    }


def _merge_folder_skeletons_deterministically(partials: list[dict[str, Any]]) -> dict[str, Any]:
    """Lossless deterministic union fallback if recursive folder reduction hits max_depth."""
    summaries: list[str] = []
    seen_summaries: set[str] = set()
    mental_models: list[dict[str, Any]] = []
    concept_chain: list[str] = []
    honest_limits: list[str] = []
    source_profiles: list[dict[str, Any]] = []
    topic_routing_map: list[dict[str, Any]] = []
    perspectives_and_tensions: list[dict[str, Any]] = []
    modes: set[CollectionMode] = set()

    for p in partials:
        if not isinstance(p, dict):
            continue
        s = _clip_str(p.get("summary_index"), 600)
        if s and s not in seen_summaries:
            seen_summaries.add(s)
            summaries.append(s)
        modes.add(normalize_collection_mode(p.get("collection_mode")))
        mental_models.extend(p.get("mental_models") or [])
        concept_chain.extend(p.get("concept_chain") or [])
        honest_limits.extend(p.get("honest_limits") or [])
        source_profiles.extend(p.get("source_profiles") or [])
        topic_routing_map.extend(p.get("topic_routing_map") or [])
        perspectives_and_tensions.extend(p.get("perspectives_and_tensions") or [])

    if "mixed" in modes or ("parallel_multi_source" in modes and "sequential_chapters" in modes):
        merged_mode: CollectionMode = "mixed"
    elif "parallel_multi_source" in modes:
        merged_mode = "parallel_multi_source"
    else:
        merged_mode = "sequential_chapters"

    sanitized = _sanitize_folder_raw({
        "summary_index": "；".join(summaries)[:580],
        "mental_models": mental_models,
        "concept_chain": concept_chain,
        "honest_limits": honest_limits,
        "collection_mode": merged_mode,
        "source_profiles": source_profiles,
        "topic_routing_map": topic_routing_map,
        "perspectives_and_tensions": perspectives_and_tensions,
    })
    return FolderDistillationOutput.model_validate(sanitized).model_dump()


async def _synthesize_folder_lossless(
    provider: Any,
    *,
    envelope: dict[str, Any],
    list_key: str,
    items: list[dict[str, Any]],
    system_prompt: str,
    timeout: float,
    reasoning_budget: int,
    max_chars_override: int | None = None,
    _depth: int = 0,
    _max_depth: int = 3,
) -> tuple[dict[str, Any], int]:
    """Synthesize folder skeletons with ZERO dropped materials using FolderDistillationOutput."""
    budget_chars = (
        max(1000, int(max_chars_override))
        if max_chars_override is not None
        else _synthesis_json_char_budget(provider, system_prompt=system_prompt)
    )
    batches = partition_json_items_lossless(envelope, list_key, items, max_chars=budget_chars)
    if not batches:
        return FolderDistillationOutput().model_dump(), 0

    if len(batches) == 1:
        prompt_body = json.dumps({**envelope, list_key: batches[0]}, ensure_ascii=False)
        raw_reply = await call_silent_chat(
            provider,
            [{"role": "user", "content": prompt_body}],
            system_prompt=system_prompt,
            temperature=0.2,
            base_max_tokens=4096,
            reasoning_max_tokens=reasoning_budget,
            timeout=timeout,
            use_full_provider_output=True,
        )
        parsed = FolderDistillationOutput.model_validate(_sanitize_folder_raw(parse_structured_json(raw_reply)))
        return parsed.model_dump(), 1

    partials: list[dict[str, Any]] = []
    total_calls = 0
    for idx, batch in enumerate(batches, 1):
        batch_payload = {
            **envelope,
            "batch_index": idx,
            "batch_total": len(batches),
            list_key: batch,
        }
        raw_reply = await call_silent_chat(
            provider,
            [{"role": "user", "content": json.dumps(batch_payload, ensure_ascii=False)}],
            system_prompt=system_prompt,
            temperature=0.2,
            base_max_tokens=4096,
            reasoning_max_tokens=reasoning_budget,
            timeout=timeout,
            use_full_provider_output=True,
        )
        total_calls += 1
        parsed = FolderDistillationOutput.model_validate(_sanitize_folder_raw(parse_structured_json(raw_reply)))
        partials.append(parsed.model_dump())

    if _depth >= _max_depth:
        return _merge_folder_skeletons_deterministically(partials), total_calls

    reduce_items = [{"batch_index": i, **p} for i, p in enumerate(partials, 1)]
    merged, reduce_calls = await _synthesize_folder_lossless(
        provider,
        envelope={**envelope, "merge_stage": True},
        list_key="partial_skeletons",
        items=reduce_items,
        system_prompt=system_prompt,
        timeout=timeout,
        reasoning_budget=reasoning_budget,
        max_chars_override=max_chars_override,
        _depth=_depth + 1,
        _max_depth=_max_depth,
    )
    return merged, total_calls + reduce_calls


def _ground_folder_output(
    data: dict[str, Any],
    *,
    valid_materials: dict[int, str],
    valid_chapters: dict[tuple[int, int], str],
) -> dict[str, Any]:
    """Post-validate all material_id and chapter_id references against real owned DB rows.

    - Drops any source profile, routing candidate, or viewpoint referencing an unknown material_id.
    - Clears invalid or cross-book chapter_id to None (and clears its chapter_title).
    - Fills canonical DB title / chapter_title whenever omitted by the model.
    """
    sanitized = _sanitize_folder_raw(data)

    grounded_profiles: list[dict[str, Any]] = []
    for sp in sanitized["source_profiles"]:
        mid = sp["material_id"]
        if mid not in valid_materials:
            continue
        grounded_profiles.append({
            **sp,
            "title": sp["title"] or valid_materials[mid],
        })

    grounded_routing: list[dict[str, Any]] = []
    for entry in sanitized["topic_routing_map"]:
        kept_sources: list[dict[str, Any]] = []
        seen_keys: set[tuple[int, int | None]] = set()
        for cand in entry["recommended_sources"]:
            mid = cand["material_id"]
            if mid not in valid_materials:
                continue
            cid = cand["chapter_id"]
            ch_title = cand["chapter_title"]
            if cid is not None:
                if (mid, cid) in valid_chapters:
                    ch_title = ch_title or valid_chapters[(mid, cid)]
                else:
                    cid = None
                    ch_title = ""
            rkey = (mid, cid)
            if rkey in seen_keys:
                continue
            seen_keys.add(rkey)
            kept_sources.append({
                **cand,
                "title": cand["title"] or valid_materials[mid],
                "chapter_id": cid,
                "chapter_title": ch_title,
            })
        if kept_sources:
            grounded_routing.append({
                "topic": entry["topic"],
                "recommended_sources": kept_sources,
            })

    grounded_tensions: list[dict[str, Any]] = []
    for pt in sanitized["perspectives_and_tensions"]:
        kept_vps: list[dict[str, Any]] = []
        for vp in pt["viewpoints"]:
            mid = vp["material_id"]
            if mid not in valid_materials:
                continue
            kept_vps.append({
                **vp,
                "title": vp["title"] or valid_materials[mid],
            })
        if kept_vps:
            grounded_tensions.append({
                "topic": pt["topic"],
                "viewpoints": kept_vps,
                "synthesis": pt["synthesis"],
            })

    grounded = {
        **sanitized,
        "source_profiles": grounded_profiles,
        "topic_routing_map": grounded_routing,
        "perspectives_and_tensions": grounded_tensions,
    }
    return FolderDistillationOutput.model_validate(grounded).model_dump()


def _normalize_folder_payload_for_read(raw_payload: Any) -> dict[str, Any]:
    """Ensure legacy and v2 folder payloads expose canonical multi-book fields with safe defaults."""
    base = dict(raw_payload) if isinstance(raw_payload, dict) else {}
    sanitized = _sanitize_folder_raw(base)
    return {
        **base,
        "collection_mode": sanitized["collection_mode"],
        "source_profiles": sanitized["source_profiles"],
        "topic_routing_map": sanitized["topic_routing_map"],
        "perspectives_and_tensions": sanitized["perspectives_and_tensions"],
    }


def _format_concept_card_point(card: dict[str, Any]) -> str:
    """Build a compact but boundary-rich snippet from a distilled concept card."""
    title = _clip_str(card.get("title"), 120)
    if not title:
        return ""
    supports = _clip_str(card.get("supports"), 160)
    parts = [f"{title}：{supports}" if supports else title]
    intuition = _clip_str(card.get("core_intuition"), 120)
    if intuition:
        parts.append(f"直觉：{intuition}")
    dne = _clip_str_list(card.get("does_not_establish"), max_items=2, item_max_len=90)
    if dne:
        parts.append(f"易误推：{'；'.join(dne)}")
    ce = card.get("counterexample")
    ce_text = ""
    if isinstance(ce, dict):
        ce_text = _clip_str(ce.get("text"), 120)
    elif isinstance(ce, str):
        ce_text = _clip_str(ce, 120)
    if ce_text:
        parts.append(f"反例：{ce_text}")
    return " | ".join(parts)


def folder_scope_key(folder_path: str) -> str:
    norm = normalize_folder_path(folder_path)
    return f"folder:{hashlib.sha256(norm.encode('utf-8')).hexdigest()[:16]}"


async def list_folder_materials(
    db: AsyncSession,
    user_id: int,
    folder_path: str,
    *,
    include_exam: bool = False,
) -> tuple[str, list[Material]]:
    """Return normalized folder path and owned materials inside it (excluding exams by default)."""
    norm = normalize_folder_path(folder_path)
    if not norm:
        return "", []
    all_mats = list((await db.scalars(
        select(Material)
        .where(Material.user_id == int(user_id))
        .order_by(Material.title.asc(), Material.id.asc())
    )).all())
    matched: list[Material] = []
    prefix = norm + " / "
    for m in all_mats:
        fp, _leaf, _disp = parse_material_folder_parts(m.title or "")
        fp_norm = normalize_folder_path(fp)
        if fp_norm == norm or fp_norm.startswith(prefix):
            if include_exam or effective_role(m) != "exam":
                matched.append(m)
    return norm, matched


async def get_folder_distillation_overview(
    db: AsyncSession,
    user_id: int,
    folder_path: str,
) -> dict[str, Any]:
    """Return live cross-document progress and synthesized folder cognitive skeleton."""
    norm, mats = await list_folder_materials(db, user_id, folder_path)
    if not norm or not mats:
        return {
            "folder_path": norm or str(folder_path or "").strip(),
            "ready": False,
            "folder": None,
            "folder_synthesis": None,
            "progress": {
                "status": "idle",
                "percent": 0,
                "total_materials": 0,
                "distilled_materials": 0,
                "running_count": 0,
                "queued_count": 0,
                "folder_synthesis_status": "idle",
                "label": "该文件夹下暂无可蒸馏资料",
                "detail": "",
                "can_trigger": False,
                "is_active": False,
            },
            "materials": [],
        }

    mat_ids = [int(m.id) for m in mats]
    f_scope = folder_scope_key(norm)

    distill_rows = list((await db.scalars(
        select(MaterialDistillation)
        .where(
            MaterialDistillation.user_id == int(user_id),
            MaterialDistillation.material_id.in_(mat_ids),
            MaterialDistillation.status != "reverted",
        )
        .order_by(
            prefer_current_extractor_version_order(),
            MaterialDistillation.updated_at.desc(),
            MaterialDistillation.id.desc(),
        )
    )).all())

    folder_row: MaterialDistillation | None = None
    mat_best: dict[int, dict[str, Any]] = {}
    for r in distill_rows:
        if r.scope == "folder" and r.scope_key == f_scope and folder_row is None:
            folder_row = r
            continue
        if r.status not in ("auto_verified", "human_confirmed"):
            continue
        mid = int(r.material_id)
        slot = mat_best.setdefault(
            mid,
            {
                "book": None,
                "document": None,
                "chapters": 0,
                "_chapter_ids": set(),
                "summary": "",
                "difficulty_profile": None,
                "_dp_priority": 0,
            },
        )
        dp = _normalize_difficulty_profile((r.payload_json or {}).get("difficulty_profile")) if isinstance(r.payload_json, dict) else None
        if r.scope == "book" and slot["book"] is None:
            slot["book"] = r
            slot["summary"] = str(r.summary_index or "")[:200]
            if dp and slot["_dp_priority"] < 3:
                slot["difficulty_profile"] = dp
                slot["_dp_priority"] = 3
        elif r.scope == "document" and slot["document"] is None:
            slot["document"] = r
            if not slot["summary"]:
                slot["summary"] = str(r.summary_index or "")[:200]
            if dp and slot["_dp_priority"] < 2:
                slot["difficulty_profile"] = dp
                slot["_dp_priority"] = 2
        elif r.scope == "chapter":
            cid = int(r.chapter_id or r.id)
            if cid not in slot["_chapter_ids"]:
                slot["_chapter_ids"].add(cid)
                slot["chapters"] += 1
            if not slot["summary"]:
                slot["summary"] = str(r.summary_index or "")[:200]
            if dp and slot["_dp_priority"] < 1:
                slot["difficulty_profile"] = dp
                slot["_dp_priority"] = 1

    jobs = list((await db.scalars(
        select(AgentJob)
        .where(
            AgentJob.user_id == int(user_id),
            AgentJob.agent == CHAPTER_DISTILL_AGENT,
            AgentJob.status.in_(("pending", "running")),
        )
        .order_by(AgentJob.created_at.desc())
        .limit(200)
    )).all())

    folder_job: AgentJob | None = None
    active_mat_status: dict[int, str] = {}
    for j in jobs:
        jp = j.payload or {}
        if j.task == "distill_folder" and normalize_folder_path(str(jp.get("folder_path") or "")) == norm:
            if folder_job is None:
                folder_job = j
            continue
        try:
            jmid = int(jp.get("material_id") or 0)
        except (TypeError, ValueError):
            continue
        if jmid in mat_ids:
            if j.status == "running" or jmid not in active_mat_status:
                active_mat_status[jmid] = str(j.status)

    chaptered_mat_ids = set(
        (
            await db.scalars(
                select(Chapter.material_id)
                .where(Chapter.material_id.in_(mat_ids))
                .distinct()
            )
        ).all()
    )

    member_summaries: list[dict[str, Any]] = []
    distillable_total = 0
    distilled_count = 0
    running_count = 0
    queued_count = 0

    for m in mats:
        mid = int(m.id)
        _, _leaf, disp = parse_material_folder_parts(m.title or "")
        info = mat_best.get(mid)
        has_distilled = bool(info and (info["book"] is not None or info["document"] is not None or info["chapters"] > 0))
        is_scanned = str(m.content_status or "") == "scanned" and len(str(m.content or "").strip()) < 120
        is_low_value = (
            (mid not in chaptered_mat_ids)
            and (not is_scanned)
            and (not has_distilled)
            and (active_mat_status.get(mid) not in ("running", "pending"))
            and (
                not assess_distillation_worthiness(
                    m.title,
                    m.content,
                    scope="document",
                    file_type=getattr(m, "file_type", None),
                    filename=getattr(m, "file_path", None),
                ).worthy
            )
        )
        if is_scanned:
            m_status = "scanned"
        elif is_low_value:
            m_status = "skipped_low_value"
        else:
            distillable_total += 1
            if has_distilled:
                m_status = "completed"
                distilled_count += 1
            elif active_mat_status.get(mid) == "running":
                m_status = "running"
                running_count += 1
            elif active_mat_status.get(mid) == "pending":
                m_status = "queued"
                queued_count += 1
            else:
                m_status = "idle"
        member_summaries.append({
            "material_id": mid,
            "title": disp or m.title,
            "status": m_status,
            "summary_index": info["summary"] if info else "",
            "chapters_distilled": info["chapters"] if info else 0,
            "has_book_skeleton": bool(info and info["book"] is not None),
            "difficulty_profile": info["difficulty_profile"] if info else None,
        })

    if folder_row is not None and folder_row.status in ("auto_verified", "human_confirmed"):
        synth_status = "ready"
    elif folder_job is not None and folder_job.status == "running":
        synth_status = "running"
    elif folder_job is not None and folder_job.status == "pending":
        synth_status = "queued"
    elif distillable_total < FOLDER_MIN_DISTILLED_MATERIALS:
        synth_status = "not_needed"
    elif distilled_count < FOLDER_MIN_DISTILLED_MATERIALS:
        synth_status = "pending_materials"
    else:
        synth_status = "idle"

    if distillable_total == 0:
        pct, status = 0, "idle"
        label = "文件夹内暂无可蒸馏文本资料"
        detail = ""
        can_trigger = False
    else:
        need_synth = distillable_total >= FOLDER_MIN_DISTILLED_MATERIALS
        if need_synth:
            base = round(min(1.0, distilled_count / distillable_total) * 88)
            bonus = 12 if synth_status == "ready" else (7 if synth_status == "running" else (3 if synth_status == "queued" else 0))
            pct = 100 if (distilled_count >= distillable_total and synth_status == "ready") else min(99, base + bonus)
        else:
            pct = 100 if distilled_count >= distillable_total else (55 if running_count else (20 if queued_count else 0))

        if pct >= 100:
            status = "completed"
            label = f"文件夹跨篇蒸馏完成（{distilled_count}/{distillable_total} 份资料）"
        elif running_count > 0 or synth_status == "running":
            status = "running"
            label = (
                f"正在跨篇汇聚文件夹认知骨架…（{distilled_count}/{distillable_total} 份）"
                if synth_status == "running"
                else f"正在后台蒸馏文件夹资料…（已完成 {distilled_count}/{distillable_total} 份）"
            )
        elif queued_count > 0 or synth_status == "queued":
            status = "queued"
            label = f"文件夹蒸馏排队中（已完成 {distilled_count}/{distillable_total} 份）"
        elif distilled_count > 0:
            status = "partial"
            label = f"已蒸馏 {distilled_count}/{distillable_total} 份资料"
        else:
            status = "idle"
            label = f"尚未开始文件夹跨篇蒸馏（共 {distillable_total} 份资料）"

        if synth_status == "ready":
            normalized_for_detail = _normalize_folder_payload_for_read(
                folder_row.payload_json if folder_row is not None else None
            )
            mm_cnt = len(normalized_for_detail.get("mental_models") or [])
            route_cnt = len(normalized_for_detail.get("topic_routing_map") or [])
            if mm_cnt and route_cnt:
                detail = f"跨篇合集骨架已合成（{mm_cnt} 个全局心智模型 · {route_cnt} 条跨书择优路由）"
            elif mm_cnt:
                detail = f"跨篇合集骨架已合成（{mm_cnt} 个全局心智模型）"
            elif route_cnt:
                detail = f"跨篇合集骨架已合成（{route_cnt} 条跨书择优路由）"
            else:
                detail = "跨篇合集骨架已合成"
        elif synth_status == "running":
            detail = "正在提炼跨文档心智模型与因果主链"
        elif synth_status == "queued":
            detail = "合集骨架合成已排队"
        elif synth_status == "pending_materials":
            need = max(1, FOLDER_MIN_DISTILLED_MATERIALS - distilled_count)
            detail = f"再完成 {need} 份资料即可自动合成跨篇总纲"
        else:
            detail = "点击即可一键蒸馏本文件夹全部资料并汇总跨篇心智模型"

        can_trigger = (
            (distillable_total - distilled_count - running_count - queued_count) > 0
            or (need_synth and distilled_count >= FOLDER_MIN_DISTILLED_MATERIALS and synth_status == "idle")
        )

    is_active = bool(running_count > 0 or queued_count > 0 or synth_status in ("running", "queued"))
    folder_dict = None
    folder_synthesis_dict = None
    if folder_row is not None:
        normalized_payload = _normalize_folder_payload_for_read(folder_row.payload_json)
        folder_dict = {
            "id": int(folder_row.id),
            "folder_path": norm,
            "extractor_version": folder_row.extractor_version,
            "status": folder_row.status,
            "summary_index": folder_row.summary_index or "",
            "collection_mode": normalized_payload["collection_mode"],
            "source_profiles": normalized_payload["source_profiles"],
            "topic_routing_map": normalized_payload["topic_routing_map"],
            "perspectives_and_tensions": normalized_payload["perspectives_and_tensions"],
            "payload": normalized_payload,
            "updated_at": to_utc_iso(folder_row.updated_at),
        }
        folder_synthesis_dict = {
            "id": int(folder_row.id),
            "folder_path": norm,
            "extractor_version": folder_row.extractor_version,
            "status": folder_row.status,
            "summary_index": folder_row.summary_index or "",
            "mental_models": normalized_payload.get("mental_models") or [],
            "concept_chain": normalized_payload.get("concept_chain") or [],
            "honest_limits": normalized_payload.get("honest_limits") or [],
            "collection_mode": normalized_payload["collection_mode"],
            "source_profiles": normalized_payload["source_profiles"],
            "topic_routing_map": normalized_payload["topic_routing_map"],
            "perspectives_and_tensions": normalized_payload["perspectives_and_tensions"],
            "updated_at": to_utc_iso(folder_row.updated_at),
        }

    return {
        "folder_path": norm,
        "ready": bool(folder_dict is not None or distilled_count > 0),
        "folder": folder_dict,
        "folder_synthesis": folder_synthesis_dict,
        "progress": {
            "status": status,
            "percent": int(pct),
            "total_materials": distillable_total,
            "distilled_materials": distilled_count,
            "running_count": running_count,
            "queued_count": queued_count,
            "folder_synthesis_status": synth_status,
            "label": label,
            "detail": detail,
            "can_trigger": can_trigger,
            "is_active": is_active,
        },
        "materials": member_summaries,
    }


async def queue_folder_distillation(
    db: AsyncSession,
    user_id: int,
    folder_path: str,
    *,
    force_retry: bool = False,
    force: bool = False,
    preserve_human_confirmed: bool = False,
    only_folder_synthesis: bool = False,
    delay_seconds: int | None = None,
    now: datetime | None = None,
) -> int:
    """Queue un-distilled member materials inside a folder and enqueue cross-doc synthesis when ready."""
    current = now or utc_now_db()
    norm, mats = await list_folder_materials(db, user_id, folder_path)
    if not norm or not mats:
        return 0
    queued = 0
    if not only_folder_synthesis:
        for idx, m in enumerate(mats):
            if str(m.content_status or "") == "scanned" and len(str(m.content or "").strip()) < 120:
                continue
            added = await queue_book_background_chapters(
                db,
                int(user_id),
                int(m.id),
                initial_delay_seconds=0,
                stagger_seconds=0,
                force_retry=force_retry,
                now=current,
            )
            queued += added

    # Also enqueue folder synthesis job if >= FOLDER_MIN_DISTILLED_MATERIALS are already ready (or will be)
    overview = await get_folder_distillation_overview(db, user_id, norm)
    distilled_cnt = int(overview["progress"]["distilled_materials"])
    should_queue_folder = (
        only_folder_synthesis
        or distilled_cnt >= FOLDER_MIN_DISTILLED_MATERIALS
        or (len(mats) >= FOLDER_MIN_DISTILLED_MATERIALS and queued > 0)
    )
    if should_queue_folder:
        f_key = folder_scope_key(norm)
        if not force or preserve_human_confirmed:
            human_locked = await db.scalar(
                select(MaterialDistillation.id).where(
                    MaterialDistillation.user_id == int(user_id),
                    MaterialDistillation.scope == "folder",
                    MaterialDistillation.scope_key == f_key,
                    MaterialDistillation.status == "human_confirmed",
                )
            )
            if human_locked is not None:
                return queued
        if not force_retry and not force:
            existing_any_folder = await db.scalar(
                select(MaterialDistillation.id).where(
                    MaterialDistillation.user_id == int(user_id),
                    MaterialDistillation.scope == "folder",
                    MaterialDistillation.scope_key == f_key,
                    MaterialDistillation.status.in_(("auto_verified", "human_confirmed", "disabled")),
                )
            )
            if existing_any_folder is not None:
                return queued
        elif not force or preserve_human_confirmed:
            existing_v2_folder = await db.scalar(
                select(MaterialDistillation.id).where(
                    MaterialDistillation.user_id == int(user_id),
                    MaterialDistillation.scope == "folder",
                    MaterialDistillation.scope_key == f_key,
                    MaterialDistillation.extractor_version == EXTRACTOR_VERSION,
                    MaterialDistillation.status.in_(("auto_verified", "human_confirmed")),
                )
            )
            if existing_v2_folder is not None:
                return queued

        run_key = (
            f"folderdistill:{user_id}:{f_key}:upgrade:{EXTRACTOR_VERSION}"
            if only_folder_synthesis else
            f"folderdistill:{user_id}:{f_key}:{distilled_cnt}:{EXTRACTOR_VERSION}"
        )
        job_payload = {
            "folder_path": norm,
            "anchor_material_id": int(mats[0].id),
            **({"force": True} if force else {}),
            **({"preserve_human_confirmed": True} if preserve_human_confirmed else {}),
        }
        existing_active = await db.scalar(
            select(AgentJob).where(
                AgentJob.user_id == int(user_id),
                AgentJob.agent == CHAPTER_DISTILL_AGENT,
                AgentJob.task == "distill_folder",
                AgentJob.status.in_(("pending", "running")),
                AgentJob.run_key.like(f"folderdistill:{user_id}:{f_key}:%"),
            ).limit(1)
        )
        if existing_active is not None:
            if existing_active.status == "pending" and force and not bool((existing_active.payload or {}).get("force")):
                existing_active.payload = {
                    **(existing_active.payload or {}),
                    "force": True,
                    **({"preserve_human_confirmed": True} if preserve_human_confirmed else {}),
                }
                await db.flush()
                queued += 1
            return queued

        same_key = await db.scalar(
            select(AgentJob).where(AgentJob.user_id == int(user_id), AgentJob.run_key == run_key).limit(1)
        )
        delay_s = (
            max(0, int(delay_seconds))
            if delay_seconds is not None
            else (0 if distilled_cnt >= FOLDER_MIN_DISTILLED_MATERIALS else 90)
        )
        sched = current if delay_s == 0 else current + __import__("datetime").timedelta(seconds=delay_s)
        if same_key is not None:
            if force_retry or force or same_key.status == "failed":
                same_key.status = "pending"
                same_key.created_at = current
                same_key.scheduled_for = sched
                same_key.started_at = None
                same_key.finished_at = None
                same_key.lease_owner = None
                same_key.lease_expires_at = None
                same_key.result = None
                same_key.payload = job_payload
                await db.flush()
                queued += 1
        else:
            db.add(AgentJob(
                id=uuid4().hex,
                user_id=int(user_id),
                agent=CHAPTER_DISTILL_AGENT,
                task="distill_folder",
                scenario=FOLDER_DISTILL_SCENARIO,
                status="pending",
                run_key=run_key,
                payload=job_payload,
                scheduled_for=sched,
                created_at=current,
            ))
            await db.flush()
            queued += 1
    return queued


async def cancel_folder_distillation(
    db: AsyncSession,
    user_id: int,
    folder_path: str,
    *,
    now: datetime | None = None,
) -> dict[str, Any]:
    """Cancel folder synthesis job and all pending/running distillation jobs for its members."""
    uid = int(user_id)
    current = now or utc_now_db()
    norm, mats = await list_folder_materials(db, uid, folder_path)
    if not norm:
        return {"cancelled_count": 0}

    cancelled_total = 0
    folder_jobs = list((await db.scalars(
        select(AgentJob).where(
            AgentJob.user_id == uid,
            AgentJob.agent == CHAPTER_DISTILL_AGENT,
            AgentJob.task == "distill_folder",
            AgentJob.status.in_(("pending", "running")),
        )
    )).all())
    for job in folder_jobs:
        jp = job.payload or {}
        if normalize_folder_path(str(jp.get("folder_path") or "")) == norm:
            job.status = "cancelled"
            job.finished_at = current
            job.lease_owner = None
            job.lease_expires_at = None
            job.result = {"status": "cancelled", "reason": "user_cancelled"}
            cancelled_total += 1

    for m in mats:
        res = await cancel_material_distillation(db, uid, int(m.id), now=current)
        cancelled_total += int(res.get("cancelled_count") or 0)

    if cancelled_total > 0:
        await db.flush()
    return {"cancelled_count": cancelled_total}


async def run_folder_distillation(
    sessions,
    user_id: int,
    folder_path: str,
    *,
    now: datetime | None = None,
    provider_override=None,
    force: bool = False,
    preserve_human_confirmed: bool = False,
) -> dict[str, Any]:
    """Zero-lock cross-document Reduce synthesis across distilled materials in ``folder_path``."""
    current = now or utc_now_db()
    provider = provider_override
    owns_provider = False

    async with sessions() as db:
        cfg_fp, cfg_updated = await get_active_ai_config_state(db, user_id)
        if not force and await is_silent_agent_in_backoff(
            db, user_id, agent=CHAPTER_DISTILL_AGENT, now=current,
            config_fingerprint=cfg_fp, config_updated_at=cfg_updated,
        ):
            return {"status": "skipped", "reason": "backoff"}
        call_limit, token_limit = await get_effective_silent_daily_limits(db, user_id)
        budget = await get_agent_kernel_daily_budget(
            db, user_id, now=current,
            model_call_limit=call_limit,
            estimated_token_limit=token_limit,
        )
        if not force and (budget["remaining_model_calls"] <= 0 or budget["remaining_estimated_tokens"] < 3000):
            return {"status": "skipped", "reason": "budget_exhausted"}

        norm, mats = await list_folder_materials(db, user_id, folder_path)
        if not norm or not mats:
            return {"status": "skipped", "reason": "empty_folder"}
        _, all_folder_mats = await list_folder_materials(db, user_id, folder_path, include_exam=True)

        non_exam_mat_ids = {int(m.id) for m in mats}
        all_mat_ids = [int(m.id) for m in all_folder_mats]
        mat_title_map: dict[int, str] = {}
        mat_display_title_map: dict[int, str] = {}
        mat_role_map: dict[int, str] = {}
        for m in all_folder_mats:
            mid = int(m.id)
            raw_title = str(m.title or f"资料#{mid}")
            _, _leaf, disp = parse_material_folder_parts(raw_title)
            mat_title_map[mid] = raw_title
            mat_display_title_map[mid] = disp or raw_title
            mat_role_map[mid] = effective_role(m)

        chapter_rows_meta = list((await db.scalars(
            select(Chapter)
            .where(Chapter.material_id.in_(all_mat_ids))
            .order_by(Chapter.material_id.asc(), Chapter.order_index.asc(), Chapter.id.asc())
        )).all())
        valid_chapters: dict[tuple[int, int], str] = {
            (int(ch.material_id), int(ch.id)): str(ch.title or f"第{ch.order_index or 0}章")
            for ch in chapter_rows_meta
        }
        chapter_order_map: dict[int, int] = {
            int(ch.id): int(ch.order_index or 0)
            for ch in chapter_rows_meta
        }

        rows = list((await db.scalars(
            select(MaterialDistillation)
            .where(
                MaterialDistillation.user_id == int(user_id),
                MaterialDistillation.material_id.in_(all_mat_ids),
                MaterialDistillation.scope.in_(("book", "document", "chapter", "exam")),
                MaterialDistillation.status.in_(("auto_verified", "human_confirmed")),
            )
            .order_by(
                MaterialDistillation.material_id.asc(),
                prefer_current_extractor_version_order(),
                MaterialDistillation.updated_at.desc(),
                MaterialDistillation.id.desc(),
            )
        )).all())

        per_mat: dict[int, dict[str, Any]] = {}
        seen_scope_keys: set[tuple[int, str]] = set()
        for r in rows:
            mid = int(r.material_id)
            sk = (mid, str(r.scope_key or ""))
            if sk in seen_scope_keys:
                continue
            seen_scope_keys.add(sk)
            slot = per_mat.setdefault(
                mid,
                {
                    "title": mat_title_map.get(mid, f"资料#{mid}"),
                    "display_title": mat_display_title_map.get(mid, f"资料#{mid}"),
                    "doc_role": mat_role_map.get(mid, "textbook"),
                    "summary": "",
                    "_summary_priority": 0,
                    "difficulty_profile": None,
                    "_dp_priority": 0,
                    "points": [],
                    "chapters": [],
                    "_seen_chapter_ids": set(),
                    "exam_summary": None,
                    "hashes": [],
                },
            )
            slot["hashes"].append(r.source_hash)
            payload = r.payload_json if isinstance(r.payload_json, dict) else {}
            dp = _normalize_difficulty_profile(payload.get("difficulty_profile"))

            if r.scope == "book":
                if slot["_summary_priority"] < 3 and r.summary_index:
                    slot["summary"] = str(r.summary_index or "")[:400]
                    slot["_summary_priority"] = 3
                if dp and slot["_dp_priority"] < 4:
                    slot["difficulty_profile"] = dp
                    slot["_dp_priority"] = 4
                for mm in (payload.get("mental_models") or []):
                    if isinstance(mm, dict) and mm.get("name"):
                        mm_line = f"心智模型「{mm['name']}」：{str(mm.get('mechanism') or '')[:180]}"
                        when_use = _clip_str(mm.get("when_to_use"), 100)
                        if when_use:
                            mm_line += f"（适用：{when_use}）"
                        slot["points"].append(mm_line)
            elif r.scope == "document":
                if slot["_summary_priority"] < 3 and r.summary_index:
                    slot["summary"] = str(r.summary_index or "")[:400]
                    slot["_summary_priority"] = 3
                if dp and slot["_dp_priority"] < 3:
                    slot["difficulty_profile"] = dp
                    slot["_dp_priority"] = 3
                for c in (payload.get("concepts") or []):
                    if isinstance(c, dict) and c.get("title"):
                        pt = _format_concept_card_point(c)
                        if pt:
                            slot["points"].append(pt)
            elif r.scope == "chapter":
                if slot["_summary_priority"] < 1 and r.summary_index:
                    slot["summary"] = str(r.summary_index or "")[:280]
                    slot["_summary_priority"] = 1
                if dp and slot["_dp_priority"] < 1:
                    slot["difficulty_profile"] = dp
                    slot["_dp_priority"] = 1
                ch_points: list[str] = []
                for c in (payload.get("concepts") or []):
                    if isinstance(c, dict) and c.get("title"):
                        pt = _format_concept_card_point(c)
                        if pt:
                            ch_points.append(pt)
                            slot["points"].append(pt)
                if r.chapter_id is not None:
                    cid = int(r.chapter_id)
                    if (mid, cid) in valid_chapters and cid not in slot["_seen_chapter_ids"]:
                        slot["_seen_chapter_ids"].add(cid)
                        ch_entry: dict[str, Any] = {
                            "chapter_id": cid,
                            "chapter_title": valid_chapters[(mid, cid)],
                            "summary_index": str(r.summary_index or "")[:260],
                        }
                        if dp:
                            ch_entry["difficulty_profile"] = dp
                        if ch_points:
                            ch_entry["key_concepts"] = list(dict.fromkeys(ch_points))[:8]
                        slot["chapters"].append(ch_entry)
            elif r.scope == "exam":
                if slot["_summary_priority"] < 2 and r.summary_index:
                    slot["summary"] = str(r.summary_index or "")[:400]
                    slot["_summary_priority"] = 2
                if dp and slot["_dp_priority"] < 2:
                    slot["difficulty_profile"] = dp
                    slot["_dp_priority"] = 2
                traps = _clip_str_list(payload.get("examiner_traps"), max_items=8, item_max_len=160)
                heuristics: list[str] = []
                for h in (payload.get("if_then_heuristics") or []):
                    if isinstance(h, dict):
                        trig = _clip_str(h.get("trigger"), 100)
                        strat = _clip_str(h.get("strategy"), 140)
                        if trig or strat:
                            heuristics.append(f"若{trig} -> {strat}" if (trig and strat) else (trig or strat))
                item_patterns: list[str] = []
                for it in (payload.get("item_analyses") or [])[:6]:
                    if isinstance(it, dict):
                        topic_lbl = _clip_str(it.get("topic") or it.get("pattern") or it.get("title"), 100)
                        trap_lbl = _clip_str(it.get("trap") or it.get("key_method") or it.get("strategy"), 120)
                        if topic_lbl:
                            item_patterns.append(f"{topic_lbl}：{trap_lbl}" if trap_lbl else topic_lbl)
                exam_summary: dict[str, Any] = {}
                if traps:
                    exam_summary["examiner_traps"] = traps
                    for t in traps[:5]:
                        slot["points"].append(f"命题陷阱：{t}")
                if heuristics:
                    exam_summary["if_then_heuristics"] = heuristics[:8]
                    for h_line in heuristics[:5]:
                        slot["points"].append(f"解题触发器：{h_line}")
                if item_patterns:
                    exam_summary["item_patterns"] = item_patterns
                if exam_summary:
                    slot["exam_summary"] = exam_summary

        for info in per_mat.values():
            if info["chapters"]:
                info["chapters"].sort(key=lambda ch: (chapter_order_map.get(int(ch["chapter_id"]), 0), int(ch["chapter_id"])))

        if len(per_mat) < FOLDER_MIN_DISTILLED_MATERIALS and not force:
            return {"status": "skipped", "reason": "insufficient_materials", "distilled_materials": len(per_mat)}
        if not per_mat:
            return {"status": "skipped", "reason": "no_distilled_inputs"}

        combined_hash = hashlib.sha256(
            "|".join(
                f"{mid}:{','.join(sorted(set(h for h in info['hashes'] if h)))}"
                for mid, info in sorted(per_mat.items())
            ).encode("utf-8")
        ).hexdigest()

        f_key = folder_scope_key(norm)
        non_exam_distilled_ids = [mid for mid in sorted(per_mat.keys()) if mid in non_exam_mat_ids]
        anchor_mid = non_exam_distilled_ids[0] if non_exam_distilled_ids else sorted(per_mat.keys())[0]
        if not force or preserve_human_confirmed:
            human_locked_folder = await db.scalar(
                select(MaterialDistillation.id).where(
                    MaterialDistillation.user_id == int(user_id),
                    MaterialDistillation.scope == "folder",
                    MaterialDistillation.scope_key == f_key,
                    MaterialDistillation.status == "human_confirmed",
                )
            )
            if human_locked_folder is not None:
                return {
                    "status": "skipped",
                    "reason": "human_confirmed_protected",
                    "distillation_id": int(human_locked_folder),
                }
        existing_same = await db.scalar(
            select(MaterialDistillation.id).where(
                MaterialDistillation.user_id == int(user_id),
                MaterialDistillation.scope == "folder",
                MaterialDistillation.scope_key == f_key,
                MaterialDistillation.source_hash == combined_hash,
                MaterialDistillation.extractor_version == EXTRACTOR_VERSION,
            )
        )
        if existing_same is not None and not force:
            return {"status": "skipped", "reason": "already_distilled"}

        if provider is None:
            try:
                from app.ai.factory import AIProviderFactory
                provider = await AIProviderFactory.create_provider(db=db, user_id=user_id, scenario="coach")
                owns_provider = True
            except Exception:
                return {"status": "skipped", "reason": "no_provider"}

        source_ids = sorted(per_mat.keys())
        source_titles = [mat_title_map.get(mid, f"资料#{mid}") for mid in source_ids]
        valid_materials = {mid: mat_display_title_map.get(mid, mat_title_map.get(mid, f"资料#{mid}")) for mid in source_ids}
        prompt_items: list[dict[str, Any]] = []
        for mid in source_ids:
            info = per_mat[mid]
            item_dict: dict[str, Any] = {
                "material_id": mid,
                "title": info["title"],
                "display_title": info["display_title"],
                "doc_role": info["doc_role"],
                "summary": info["summary"],
                "key_points": list(dict.fromkeys(info["points"])),
            }
            if info["difficulty_profile"] is not None:
                item_dict["difficulty_profile"] = info["difficulty_profile"]
            if info["chapters"]:
                item_dict["chapters"] = info["chapters"]
            if info["exam_summary"]:
                item_dict["exam_summary"] = info["exam_summary"]
            prompt_items.append(item_dict)

    model_name = str(getattr(provider, "model", type(provider).__name__))[:120]
    timeout = resolve_silent_timeout(
        provider,
        default_timeout=settings.SILENT_DISTILLATION_TIMEOUT_SECONDS,
        local_timeout=settings.SILENT_LOCAL_DISTILLATION_TIMEOUT_SECONDS,
    )
    reasoning_budget = max(4800, int(settings.SILENT_DISTILLATION_REASONING_MAX_TOKENS))
    try:
        synthesized_raw, _ = await _synthesize_folder_lossless(
            provider,
            envelope={"folder_path": norm},
            list_key="materials",
            items=prompt_items,
            system_prompt=FOLDER_SYSTEM_PROMPT,
            timeout=timeout,
            reasoning_budget=reasoning_budget,
        )
        synthesized = _ground_folder_output(
            synthesized_raw,
            valid_materials=valid_materials,
            valid_chapters=valid_chapters,
        )
        payload = {
            **synthesized,
            "folder_path": norm,
            "source_material_ids": source_ids,
            "source_material_titles": source_titles,
        }
    except Exception as exc:
        err_code, _ = classify_silent_ai_failure(exc)
        logger.warning(
            "Silent distillation failed agent=%s task=%s scope_key=%s material_id=%s err=%s model=%s",
            CHAPTER_DISTILL_AGENT,
            "distill_folder",
            f_key,
            int(anchor_mid),
            err_code,
            model_name,
        )
        return {"status": "failed", "error": err_code, "provider_fingerprint": cfg_fp}
    finally:
        if owns_provider and provider is not None:
            await close_provider_safely(provider)

    async with sessions.begin() as db:
        await lock_user_mutation(db, user_id)
        if not force or preserve_human_confirmed:
            human_locked_write = await db.scalar(
                select(MaterialDistillation.id).where(
                    MaterialDistillation.user_id == int(user_id),
                    MaterialDistillation.scope == "folder",
                    MaterialDistillation.scope_key == f_key,
                    MaterialDistillation.status == "human_confirmed",
                )
            )
            if human_locked_write is not None:
                return {
                    "status": "skipped",
                    "reason": "human_confirmed_protected",
                    "distillation_id": int(human_locked_write),
                }
        existing_row = await db.scalar(
            select(MaterialDistillation).where(
                MaterialDistillation.user_id == int(user_id),
                MaterialDistillation.scope == "folder",
                MaterialDistillation.scope_key == f_key,
                MaterialDistillation.source_hash == combined_hash,
                MaterialDistillation.extractor_version == EXTRACTOR_VERSION,
            )
        )
        upgraded_from_version: str | None = None
        if existing_row is None:
            legacy_row = await db.scalar(
                select(MaterialDistillation)
                .where(
                    MaterialDistillation.user_id == int(user_id),
                    MaterialDistillation.scope == "folder",
                    MaterialDistillation.scope_key == f_key,
                    MaterialDistillation.extractor_version != EXTRACTOR_VERSION,
                    MaterialDistillation.status != "reverted",
                )
                .order_by(
                    case((MaterialDistillation.source_hash == combined_hash, 0), else_=1).asc(),
                    MaterialDistillation.updated_at.desc(),
                    MaterialDistillation.id.desc(),
                )
                .limit(1)
            )
            if legacy_row is not None:
                upgraded_from_version = str(legacy_row.extractor_version or "v1")
                existing_row = legacy_row
        if existing_row is not None and existing_row.status == "human_confirmed" and (not force or preserve_human_confirmed):
            return {
                "status": "skipped",
                "reason": "human_confirmed_protected",
                "distillation_id": int(existing_row.id),
            }
        if existing_row is not None:
            existing_row.previous_payload_json = existing_row.payload_json
            existing_row.material_id = int(anchor_mid)
            existing_row.source_hash = combined_hash
            existing_row.extractor_version = EXTRACTOR_VERSION
            existing_row.status = "auto_verified"
            existing_row.summary_index = payload.get("summary_index") or ""
            existing_row.payload_json = payload
            existing_row.model_name = model_name
            existing_row.updated_at = current
            row = existing_row
        else:
            row = MaterialDistillation(
                user_id=int(user_id),
                material_id=int(anchor_mid),
                chapter_id=None,
                scope="folder",
                scope_key=f_key,
                source_hash=combined_hash,
                extractor_version=EXTRACTOR_VERSION,
                status="auto_verified",
                summary_index=payload.get("summary_index") or "",
                payload_json=payload,
                model_name=model_name,
                created_at=current,
                updated_at=current,
            )
            db.add(row)
        await db.flush()
        return {
            "status": "completed",
            "distillation_id": int(row.id),
            "folder_path": norm,
            **({"upgraded_from_version": upgraded_from_version} if upgraded_from_version else {}),
        }


def export_folder_distillation_skill_md(overview: dict[str, Any]) -> str:
    """Export folder-level cross-document cognitive skeleton + member summaries as portable SKILL.md."""
    folder_path = str(overview.get("folder_path") or "folder").strip()
    slug = re.sub(r"[^a-z0-9\u4e00-\u9fff-]+", "-", folder_path.lower()).strip("-")[:48] or "folder-skill"
    lines = [
        "---",
        f"name: {slug}",
        f"description: 「{folder_path}」文件夹跨篇综合知识骨架、全局心智模型与因果主链（由启问 Maieutor 静默蒸馏生成）。",
        "---",
        "",
        f"# 「{folder_path}」文件夹跨篇知识蒸馏 Skill",
        "",
    ]
    folder_obj = overview.get("folder") or overview.get("folder_synthesis") or {}
    synth_obj = overview.get("folder_synthesis") or {}
    raw_source = folder_obj.get("payload") if isinstance(folder_obj.get("payload"), dict) else folder_obj
    if synth_obj and isinstance(raw_source, dict):
        merged_source = {**synth_obj, **raw_source}
        for key in ("source_profiles", "topic_routing_map", "perspectives_and_tensions"):
            if not merged_source.get(key) and synth_obj.get(key):
                merged_source[key] = synth_obj[key]
        if not merged_source.get("collection_mode") and synth_obj.get("collection_mode"):
            merged_source["collection_mode"] = synth_obj["collection_mode"]
    else:
        merged_source = raw_source
    payload = _normalize_folder_payload_for_read(merged_source) if folder_obj else {}
    if folder_obj:
        lines.append("## 一、跨篇全局认知骨架")
        col_mode = normalize_collection_mode(
            payload.get("collection_mode") or folder_obj.get("collection_mode")
        )
        if col_mode != "sequential_chapters":
            lines.append(f"> 资料组织形态：{_COLLECTION_MODE_LABELS[col_mode]}（`{col_mode}`）")
            lines.append("")
        if folder_obj.get("summary_index"):
            lines.append(folder_obj["summary_index"])
            lines.append("")
        if payload.get("mental_models"):
            lines.append("### 核心心智模型")
            for mm in payload["mental_models"]:
                lines.append(f"- **{mm.get('name', '')}**：{mm.get('mechanism', '')}")
                if mm.get("when_to_use"):
                    lines.append(f"  - 适用场景：{mm['when_to_use']}")
                if mm.get("pitfalls"):
                    lines.append(f"  - 常见误区：{'；'.join(mm['pitfalls'])}")
            lines.append("")
        if payload.get("concept_chain"):
            lines.append("### 跨篇概念因果主链")
            for idx, chain in enumerate(payload["concept_chain"], 1):
                lines.append(f"{idx}. {chain}")
            lines.append("")
        if payload.get("honest_limits"):
            lines.append("### 适用边界（Honest Limits）")
            for lim in payload["honest_limits"]:
                lines.append(f"- {lim}")
            lines.append("")

        source_profiles = payload.get("source_profiles") or folder_obj.get("source_profiles") or []
        if source_profiles:
            lines.append("### 各资料难度与擅长画像")
            for sp in source_profiles:
                if not isinstance(sp, dict):
                    continue
                tier = normalize_difficulty_tier(sp.get("difficulty_tier"))
                tier_label = _DIFFICULTY_TIER_LABELS[tier]
                sp_title = str(sp.get("title") or f"资料#{sp.get('material_id', '')}").strip()
                lines.append(f"- **{sp_title}**（难度分层：{tier_label} / `{tier}`）")
                if sp.get("difficulty_note"):
                    lines.append(f"  - 难度说明：{sp['difficulty_note']}")
                if sp.get("style_tags"):
                    lines.append(f"  - 风格标签：{'、'.join(str(x) for x in sp['style_tags'])}")
                if sp.get("strengths"):
                    lines.append(f"  - 擅长领域：{'；'.join(str(x) for x in sp['strengths'])}")
                if sp.get("weak_or_brief_areas"):
                    lines.append(f"  - 简略/薄弱面：{'；'.join(str(x) for x in sp['weak_or_brief_areas'])}")
            lines.append("")

        topic_routing = payload.get("topic_routing_map") or folder_obj.get("topic_routing_map") or []
        if topic_routing:
            lines.append("### 按知识点跨书择优路由（难度梯度）")
            for entry in topic_routing:
                if not isinstance(entry, dict) or not entry.get("topic"):
                    continue
                lines.append(f"- **{entry['topic']}**")
                for cand in (entry.get("recommended_sources") or []):
                    if not isinstance(cand, dict):
                        continue
                    tier = normalize_difficulty_tier(cand.get("difficulty_tier"))
                    tier_label = _DIFFICULTY_TIER_LABELS[tier]
                    c_title = str(cand.get("title") or f"资料#{cand.get('material_id', '')}").strip()
                    ch_part = f" · {cand['chapter_title']}" if cand.get("chapter_title") else ""
                    best_part = f"（适合：{cand['best_for']}）" if cand.get("best_for") else ""
                    reason_part = f" — {cand['reason']}" if cand.get("reason") else ""
                    lines.append(f"  - [{tier_label}] **{c_title}**{ch_part}{best_part}{reason_part}")
            lines.append("")

        tensions = payload.get("perspectives_and_tensions") or folder_obj.get("perspectives_and_tensions") or []
        if tensions:
            lines.append("### 多书视角与口径对照")
            for pt in tensions:
                if not isinstance(pt, dict) or not pt.get("topic"):
                    continue
                lines.append(f"- **{pt['topic']}**")
                for vp in (pt.get("viewpoints") or []):
                    if not isinstance(vp, dict) or not vp.get("angle"):
                        continue
                    v_title = str(vp.get("title") or f"资料#{vp.get('material_id', '')}").strip()
                    lines.append(f"  - **{v_title}**：{vp['angle']}")
                if pt.get("synthesis"):
                    lines.append(f"  - 融通结论：{pt['synthesis']}")
            lines.append("")

    members = [m for m in (overview.get("materials") or []) if m.get("status") == "completed"]
    if members:
        lines.append("## 二、文件夹内各篇已蒸馏资料索引")
        for m in members:
            lines.append(f"- **{m.get('title', '')}**：{m.get('summary_index', '') or '已完成结构化知识卡片提炼'}")
        lines.append("")

    return "\n".join(lines).strip() + "\n"


async def get_folder_exam_pattern_map(
    db: AsyncSession,
    user_id: int,
    folder_path: str,
    *,
    subject: str | None = None,
    years: list[int] | tuple[int, ...] | None = None,
    capability_tag: str | None = None,
    max_representatives: int = 5,
) -> dict[str, Any]:
    """Build cross-exam pattern map scoped to a virtual folder (including exam & textbook files)."""
    from app.services.exam_pattern_map_service import build_exam_pattern_map

    norm = normalize_folder_path(folder_path)
    return await build_exam_pattern_map(
        db,
        int(user_id),
        folder_path=norm or str(folder_path or "").strip(),
        subject=subject,
        years=years,
        capability_tag=capability_tag,
        max_representatives=max_representatives,
    )
