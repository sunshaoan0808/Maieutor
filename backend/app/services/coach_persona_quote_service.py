"""Persona templates and per-persona cold quote bank with silent on-demand retrieval."""
from __future__ import annotations

import json
import logging
import re
from copy import deepcopy
from datetime import timedelta
from pathlib import Path
from typing import Any
from uuid import uuid4

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.coach_persona import CoachPersona
from app.models.coach_persona_quote import CoachPersonaQuote
from app.services.coach_persona_service import accessible_personas, resolve_coach_persona
from app.services.coach_redline_service import sanitize_persona_text
from app.utils.utc import to_utc_iso, utc_now_db

logger = logging.getLogger(__name__)

SUPPORTED_SCENES = (
    "low_motivation",
    "frustration",
    "comeback",
    "breakthrough",
    "calm_focus",
    "general",
)
MAX_QUOTES_PER_PERSONA = 120
QUOTE_COOLDOWN_DAYS = 7

_TEMPLATE_ROWS: list[dict[str, Any]] = json.loads(
    (Path(__file__).parents[1] / "data/coach_persona_templates.json").read_text(encoding="utf-8")
)
PERSONA_TEMPLATES: dict[str, dict[str, Any]] = {row["id"]: row for row in _TEMPLATE_ROWS}

_SCENE_PATTERNS: list[tuple[str, re.Pattern[str]]] = [
    (
        "low_motivation",
        re.compile(
            r"不想学|学不进去|学不动|摆烂|好累|没动力|想放弃|坚持不住|撑不住|躺平|"
            r"拖延|提不起劲|毫无动力|不想看书|放弃算了|算了吧|"
            r"\b(?:no motivation|burn(?:ed|t) out|give up|can'?t focus|don'?t want to study)\b",
            re.IGNORECASE,
        ),
    ),
    (
        "frustration",
        re.compile(
            r"又错了|怎么又错|太难了|崩溃|好蠢|好笨|受挫|考砸|做不出来|看不懂|"
            r"学不会|心态崩|怀疑自己|资质太差|好难受|挫败|"
            r"\b(?:frustrated|stuck again|keep failing|too hard|feel stupid)\b",
            re.IGNORECASE,
        ),
    ),
    (
        "comeback",
        re.compile(
            r"好几天没学|断更|重新开始|回来继续|很久没学|鸽了|耽误了好几天|今天重新捡起|"
            r"\b(?:back after|missed a few days|starting again|haven'?t studied)\b",
            re.IGNORECASE,
        ),
    ),
    (
        "breakthrough",
        re.compile(
            r"终于懂了|终于搞定|做出来了|跑通了|全对|考过了|通过了|拿下了|坚持下来了|完成了今天|"
            r"\b(?:finally got it|nailed it|passed the|solved it|finished today)\b",
            re.IGNORECASE,
        ),
    ),
]


def normalize_scene(scene: str | None) -> str:
    cleaned = str(scene or "").strip().lower()
    return cleaned if cleaned in SUPPORTED_SCENES else "general"


_TECH_FALSE_EMOTION_RE = re.compile(
    r'(?:梯度|训练|模型|系统|程序|服务|进程|内存|内核|数据库|页面|网络|应用|集群|节点)\s*(?:会|总是|经常|容易|已经)?\s*(?:崩溃|躺平|摆烂)'
    r'|(?:什么是|什么叫|解释|讲讲|分析)?拖延症.{0,16}(?:机制|原因|原理|定义|心理学|怎么形成)'
    r'|(?:什么是|什么叫)拖延',
    re.I,
)
_HARD_BUT_ASKING_HELP_RE = re.compile(
    r'(?:帮我|请你?|给我|一步步|拆解|讲解|解释|推导|梳理|怎么|如何)',
    re.I,
)
_STRONG_FRUSTRATION_RE = re.compile(
    r'又错了|怎么又错|心态崩|好蠢|好笨|受挫|考砸|怀疑自己|资质太差|好难受|挫败|做不出来|学不会'
    r'|\b(?:frustrated|stuck again|keep failing|feel stupid)\b',
    re.I,
)


def detect_quote_scene(message: str | None) -> str | None:
    """Zero-cost rule detector: returns a scene only on clear emotional/milestone signals."""
    from app.services.learning_intent import parse_turn_constraints, strip_quoted_spans

    raw = str(message or "").strip()
    if not raw or len(raw) > 1200:
        return None
    turn = parse_turn_constraints(raw)
    if turn.is_translation_or_quote:
        return None
    text = _TECH_FALSE_EMOTION_RE.sub(" ", strip_quoted_spans(raw)).strip()
    if not text:
        return None
    for scene, pattern in _SCENE_PATTERNS:
        if pattern.search(text):
            if scene == "frustration" and not _STRONG_FRUSTRATION_RE.search(text) and _HARD_BUT_ASKING_HELP_RE.search(text):
                # "这个动态规划的状态转移太难了，帮我一步步拆解" is a concrete study help request.
                continue
            return scene
    return None


def _quote_to_dict(row: CoachPersonaQuote) -> dict[str, Any]:
    return {
        "id": row.id,
        "persona_id": row.persona_id,
        "content": row.content,
        "source": row.source or "",
        "scene": row.scene,
        "origin": row.origin,
        "use_count": int(row.use_count or 0),
        "last_used_at": to_utc_iso(row.last_used_at) if row.last_used_at else None,
        "created_at": to_utc_iso(row.created_at) if row.created_at else "",
    }


def _build_template_card(template: dict[str, Any], *, user_address: str) -> dict[str, Any]:
    greeting = template["greeting"]
    if user_address and user_address != "你" and user_address not in greeting:
        greeting = f"{user_address}，{greeting}"
    voice_zh = {
        "name": template["name"],
        "intro": template["intro"],
        "sample": template["sample"],
        "greeting": greeting,
        "identity": template["identity"],
        "self_address": template.get("self_address", "我"),
        "user_address": user_address or template.get("default_user_address", "你"),
        "tones": list(template.get("tones") or []),
        "examples": deepcopy(template.get("examples") or []),
    }
    return {
        "locales": {
            "zh-CN": voice_zh,
            "en-US": deepcopy(voice_zh),
        },
        "template_id": template["id"],
        "work": template.get("work", ""),
        "recommended_orb_name": template.get("recommended_orb_name", template["name"]),
        "recommended_orb_style": template.get("recommended_orb_style", "lantern"),
        "import_fields": {
            "name": template["name"],
            "description": template["identity"],
            "personality": "\n".join(template.get("tones") or []),
            "scenario": template.get("work", ""),
            "first_mes": greeting,
            "mes_example": "",
        },
    }


async def list_persona_templates(db: AsyncSession, user_id: int) -> list[dict[str, Any]]:
    rows = (
        await db.scalars(
            select(CoachPersona).where(
                CoachPersona.user_id == user_id,
                CoachPersona.status == "active",
                CoachPersona.source.in_(("custom", "imported")),
            )
        )
    ).all()
    installed_by_tpl: dict[str, str] = {}
    for row in rows:
        tpl_id = (row.card or {}).get("template_id") if isinstance(row.card, dict) else None
        if tpl_id:
            installed_by_tpl[str(tpl_id)] = row.id

    out = []
    for tpl in _TEMPLATE_ROWS:
        out.append({
            "id": tpl["id"],
            "work": tpl.get("work", ""),
            "name": tpl["name"],
            "intro": tpl["intro"],
            "sample": tpl["sample"],
            "greeting": tpl["greeting"],
            "default_user_address": tpl.get("default_user_address", "你"),
            "recommended_orb_name": tpl.get("recommended_orb_name", tpl["name"]),
            "recommended_orb_style": tpl.get("recommended_orb_style", "lantern"),
            "quote_count": len(tpl.get("quotes") or []),
            "sample_quotes": [
                {"scene": q["scene"], "source": q.get("source", ""), "content": q["content"]}
                for q in (tpl.get("quotes") or [])[:4]
            ],
            "installed_persona_id": installed_by_tpl.get(tpl["id"]),
        })
    return out


async def install_persona_template(
    db: AsyncSession,
    user_id: int,
    template_id: str,
    *,
    user_address: str | None = None,
    activate: bool = True,
    sync_orb: bool = True,
) -> dict[str, Any]:
    template = PERSONA_TEMPLATES.get(template_id)
    if template is None:
        raise HTTPException(404, "模板不存在")

    clean_addr = (user_address or "").strip()[:20] or template.get("default_user_address", "你")
    if clean_addr != "你":
        checked_addr = sanitize_persona_text(clean_addr)
        if checked_addr["removed"] or not checked_addr["text"].strip():
            raise HTTPException(422, "称呼包含不合适的内容，请修改")
        clean_addr = checked_addr["text"].strip()[:20]

    existing_rows = (
        await db.scalars(
            select(CoachPersona).where(
                CoachPersona.user_id == user_id,
                CoachPersona.status == "active",
                CoachPersona.source.in_(("custom", "imported")),
            )
        )
    ).all()
    row = next(
        (
            item
            for item in existing_rows
            if isinstance(item.card, dict) and item.card.get("template_id") == template_id
        ),
        None,
    )
    card = _build_template_card(template, user_address=clean_addr)
    if row is None:
        row = CoachPersona(
            id=f"c_{uuid4().hex[:16]}",
            user_id=user_id,
            name=template["name"],
            source="custom",
            card=card,
            status="active",
        )
        db.add(row)
        await db.flush()
    else:
        row.card = card
        await db.flush()

    # Seed any missing template quotes into the cold quote bank for this persona.
    existing_contents = set(
        (
            await db.scalars(
                select(CoachPersonaQuote.content).where(
                    CoachPersonaQuote.user_id == user_id,
                    CoachPersonaQuote.persona_id == row.id,
                )
            )
        ).all()
    )
    seeded = 0
    for item in template.get("quotes") or []:
        text = str(item.get("content") or "").strip()
        if not text or text in existing_contents:
            continue
        db.add(
            CoachPersonaQuote(
                user_id=user_id,
                persona_id=row.id,
                content=text,
                source=str(item.get("source") or template.get("work") or "")[:120],
                scene=normalize_scene(item.get("scene")),
                origin="template",
            )
        )
        existing_contents.add(text)
        seeded += 1
    await db.flush()

    from app.services.coach_preference_service import update_coach_preferences

    pref_patch: dict[str, Any] = {}
    if activate:
        pref_patch["persona_id"] = row.id
    if sync_orb:
        pref_patch["orb_style"] = template.get("recommended_orb_style", "bearded_elder")
        pref_patch["orb_name"] = template.get("recommended_orb_name", template["name"])
    updated_prefs = None
    if pref_patch:
        updated_prefs = await update_coach_preferences(db, user_id, pref_patch)

    return {
        "id": row.id,
        "name": row.name,
        "template_id": template_id,
        "user_address": clean_addr,
        "seeded_quotes": seeded,
        "active": activate,
        "orb_style": updated_prefs.get("orb_style") if updated_prefs else None,
        "orb_name": updated_prefs.get("orb_name") if updated_prefs else None,
    }


async def _assert_persona_accessible(db: AsyncSession, user_id: int, persona_id: str) -> CoachPersona:
    from app.services.coach_persona_service import ensure_preset_personas

    await ensure_preset_personas(db)
    row = await db.scalar(
        select(CoachPersona).where(CoachPersona.id == persona_id, accessible_personas(user_id))
    )
    if row is None:
        raise HTTPException(404, "教练人格不存在或不可用")
    return row


async def list_persona_quotes(
    db: AsyncSession,
    user_id: int,
    persona_id: str,
    *,
    scene: str | None = None,
    query: str | None = None,
    limit: int = 100,
) -> list[dict[str, Any]]:
    await _assert_persona_accessible(db, user_id, persona_id)
    stmt = select(CoachPersonaQuote).where(
        CoachPersonaQuote.user_id == user_id,
        CoachPersonaQuote.persona_id == persona_id,
    )
    if scene and scene in SUPPORTED_SCENES:
        stmt = stmt.where(CoachPersonaQuote.scene == scene)
    rows = (
        await db.scalars(stmt.order_by(CoachPersonaQuote.created_at.desc(), CoachPersonaQuote.id.desc()).limit(max(1, min(limit, MAX_QUOTES_PER_PERSONA))))
    ).all()
    keyword = (query or "").strip().lower()
    if keyword:
        rows = [
            r for r in rows
            if keyword in (r.content or "").lower() or keyword in (r.source or "").lower()
        ]
    return [_quote_to_dict(r) for r in rows]


async def add_persona_quotes(
    db: AsyncSession,
    user_id: int,
    persona_id: str,
    items: list[dict[str, Any]],
) -> dict[str, Any]:
    await _assert_persona_accessible(db, user_id, persona_id)
    existing_rows = (
        await db.scalars(
            select(CoachPersonaQuote).where(
                CoachPersonaQuote.user_id == user_id,
                CoachPersonaQuote.persona_id == persona_id,
            )
        )
    ).all()
    existing_texts = {row.content.strip() for row in existing_rows}
    remaining = max(0, MAX_QUOTES_PER_PERSONA - len(existing_rows))

    created: list[CoachPersonaQuote] = []
    skipped: list[dict[str, str]] = []
    for raw in items[:40]:
        content = " ".join(str(raw.get("content") or "").split()).strip()
        if len(content) < 4:
            continue
        if len(content) > 400:
            content = content[:400]
        checked = sanitize_persona_text(content)
        if checked["removed"] or not checked["text"].strip():
            skipped.append({"content": content[:80], "reason": "redline"})
            continue
        cleaned = checked["text"].replace("\n", " ").strip()
        if cleaned in existing_texts:
            skipped.append({"content": cleaned[:80], "reason": "duplicate"})
            continue
        if remaining <= 0:
            skipped.append({"content": cleaned[:80], "reason": "limit_reached"})
            break
        source_raw = str(raw.get("source") or "").strip()[:120]
        origin = str(raw.get("origin") or "custom").strip()
        if origin not in ("custom", "web", "template"):
            origin = "custom"
        quote = CoachPersonaQuote(
            user_id=user_id,
            persona_id=persona_id,
            content=cleaned,
            source=source_raw or None,
            scene=normalize_scene(raw.get("scene")),
            origin=origin,
        )
        db.add(quote)
        created.append(quote)
        existing_texts.add(cleaned)
        remaining -= 1

    await db.flush()
    for q in created:
        await db.refresh(q)
    return {
        "added": [_quote_to_dict(q) for q in created],
        "skipped": skipped,
    }


async def delete_persona_quote(
    db: AsyncSession,
    user_id: int,
    persona_id: str,
    quote_id: int,
) -> bool:
    row = await db.scalar(
        select(CoachPersonaQuote).where(
            CoachPersonaQuote.id == quote_id,
            CoachPersonaQuote.user_id == user_id,
            CoachPersonaQuote.persona_id == persona_id,
        )
    )
    if row is None:
        raise HTTPException(404, "语录不存在")
    await db.delete(row)
    await db.flush()
    return True


def _infer_scene_from_quote(text: str) -> str:
    if re.search(r"坚持|深渊|放弃|平庸|平凡|小人物|懦弱", text):
        return "low_motivation"
    if re.search(r"失败|挫折|痛苦|荆棘|绝境|难|打击|舒适", text):
        return "frustration"
    if re.search(r"归来|重来|过去|重新|未来", text):
        return "comeback"
    if re.search(r"伟大|巅峰|荣耀|成功|磨砺|突破|炼成", text):
        return "breakthrough"
    return "calm_focus"


def _extract_candidates_heuristic(snippets: list[dict[str, str]], default_source: str, limit: int) -> list[dict[str, Any]]:
    candidates: list[dict[str, Any]] = []
    seen: set[str] = set()
    for item in snippets:
        blob = f"{item.get('snippet', '')}"
        # Prefer explicit quoted lines first, then sentence chunks.
        quoted = re.findall(r"[“\"「]([^”\"」]{10,160})[”\"」]", blob)
        parts = quoted or [p.strip() for p in re.split(r"[。！？!?；;\n]+", blob) if 12 <= len(p.strip()) <= 140]
        for part in parts:
            cleaned = " ".join(part.split()).strip(" ·-—:：")
            if len(cleaned) < 10 or cleaned in seen:
                continue
            checked = sanitize_persona_text(cleaned)
            if checked["removed"] or not checked["text"].strip():
                continue
            final = checked["text"].replace("\n", " ").strip()
            if final in seen:
                continue
            seen.add(final)
            candidates.append({
                "content": final,
                "source": default_source or item.get("title", "")[:60],
                "scene": _infer_scene_from_quote(final),
                "url": item.get("url", ""),
            })
            if len(candidates) >= limit:
                return candidates
    return candidates


async def discover_persona_quotes(
    db: AsyncSession,
    user_id: int,
    persona_id: str,
    *,
    query: str | None = None,
    limit: int = 6,
) -> dict[str, Any]:
    """Search public web snippets for authentic character quotes for user review (never auto-saves)."""
    persona = await _assert_persona_accessible(db, user_id, persona_id)
    work = (persona.card or {}).get("work", "") if isinstance(persona.card, dict) else ""
    base_name = persona.name
    search_query = (query or "").strip() or f"{work} {base_name} 经典语录 坚持 激励 原文".strip()

    from app.services.search_settings_service import get_search_settings_dict
    from app.services.web_search import search_web

    try:
        cfg = await get_search_settings_dict(db, user_id)
    except Exception:
        cfg = {}
    effective_cfg = {
        **cfg,
        "enabled": bool(cfg.get("tavily_api_key")),
        "fallback_enabled": cfg.get("fallback_enabled", True),
    }

    try:
        raw_results = await search_web(search_query, limit=6, settings=effective_cfg)
    except Exception as exc:
        logger.warning("discover_persona_quotes web_search failed: %s", type(exc).__name__)
        raw_results = []

    snippets = [
        {"title": item.title, "url": item.url, "snippet": item.snippet}
        for item in raw_results
        if (item.snippet or "").strip()
    ]
    if not snippets:
        return {"query": search_query, "candidates": [], "used_ai": False}

    default_source = f"{work}{base_name}".strip() or base_name
    candidates: list[dict[str, Any]] = []
    used_ai = False

    # If user has an AI model configured, extract clean authentic lines strictly grounded in the web snippets.
    provider = None
    try:
        from app.ai.factory import AIProviderFactory

        provider = await AIProviderFactory.create_provider(db=db, user_id=user_id, scenario="chat")
        prompt = (
            "你是一个严格的原文语录摘录员。只允许从下面提供的网页搜索摘要中提取真实出现过的角色台词或励志原句，"
            "绝不能自己编造或改写不存在的台词。\n"
            f"请提取最多 {limit} 条适合学习陪伴/低谷鼓励的短句，输出严格 JSON 数组，每项包含："
            '{"content": "原句", "source": "出处或角色名", "scene": "low_motivation|frustration|comeback|breakthrough|calm_focus|general"}。\n'
            "不要包含自伤、死亡威胁或情感绑架内容。只输出 JSON 数组，不要其他解释。\n\n"
            + json.dumps(snippets, ensure_ascii=False)[:5000]
        )
        from app.services.silent_ai_policy import call_silent_chat

        raw = await call_silent_chat(
            provider,
            [{"role": "user", "content": prompt}],
            system_prompt="Return a valid JSON array only.",
            temperature=0.2,
            base_max_tokens=1200,
            reasoning_max_tokens=2400,
            timeout=35.0,
        )
        match = re.search(r"\[[\s\S]*\]", str(raw or ""))
        if match:
            parsed = json.loads(match.group(0))
            if isinstance(parsed, list):
                seen: set[str] = set()
                for entry in parsed:
                    if not isinstance(entry, dict):
                        continue
                    text = " ".join(str(entry.get("content") or "").split()).strip()
                    if len(text) < 8 or text in seen:
                        continue
                    checked = sanitize_persona_text(text)
                    if checked["removed"] or not checked["text"].strip():
                        continue
                    final = checked["text"].replace("\n", " ").strip()[:300]
                    if final in seen:
                        continue
                    seen.add(final)
                    candidates.append({
                        "content": final,
                        "source": str(entry.get("source") or default_source)[:120],
                        "scene": normalize_scene(entry.get("scene")),
                        "url": snippets[0].get("url", ""),
                    })
                    if len(candidates) >= limit:
                        break
                used_ai = bool(candidates)
    except Exception:
        used_ai = False
    finally:
        from app.ai.base import close_provider_safely

        await close_provider_safely(provider)

    if not candidates:
        candidates = _extract_candidates_heuristic(snippets, default_source, limit)

    return {"query": search_query, "candidates": candidates, "used_ai": used_ai}


async def retrieve_persona_quote_for_turn(
    db: AsyncSession,
    user_id: int,
    persona_id: str | None,
    *,
    message: str | None = None,
    scene_hint: str | None = None,
    mark_used: bool = True,
    cooldown_days: int = QUOTE_COOLDOWN_DAYS,
    strict_cooldown: bool = False,
) -> dict[str, Any] | None:
    """Silently retrieve at most 1 matching quote on emotional/milestone turns; 0 work on normal Q&A."""
    scene = normalize_scene(scene_hint) if scene_hint else detect_quote_scene(message)
    if not scene or not persona_id:
        return None

    rows = (
        await db.scalars(
            select(CoachPersonaQuote).where(
                CoachPersonaQuote.user_id == user_id,
                CoachPersonaQuote.persona_id == persona_id,
                CoachPersonaQuote.scene.in_((scene, "general")),
            )
        )
    ).all()
    if not rows:
        return None

    now = utc_now_db()
    cutoff = now - timedelta(days=max(0, cooldown_days))

    def _rank(row: CoachPersonaQuote):
        scene_miss = 0 if row.scene == scene else 1
        in_cooldown = 1 if (row.last_used_at is not None and row.last_used_at > cutoff) else 0
        never_used = 0 if row.last_used_at is None else 1
        last_ts = row.last_used_at.timestamp() if row.last_used_at else 0.0
        return (in_cooldown, scene_miss, never_used, last_ts, int(row.use_count or 0), row.id)

    rows.sort(key=_rank)
    picked = rows[0]
    if strict_cooldown and picked.last_used_at is not None and picked.last_used_at > cutoff:
        return None

    if mark_used:
        picked.use_count = int(picked.use_count or 0) + 1
        picked.last_used_at = now
        try:
            await db.flush()
        except Exception:
            pass

    return {
        "id": picked.id,
        "content": picked.content,
        "source": picked.source or "",
        "scene": picked.scene,
    }


def render_situational_quote_hint(quote: dict[str, Any] | None, *, locale: str = "zh-CN") -> str:
    if not quote or not quote.get("content"):
        return ""
    src = f"（{quote['source']}）" if quote.get("source") else ""
    if str(locale).lower().startswith("en"):
        return (
            "\n[Optional situational anchor — use sparingly]\n"
            f"Quote{src}: \"{quote['content']}\"\n"
            "If it genuinely fits this moment, weave its spirit naturally into 1–2 short sentences, "
            "never lecture or recite mechanically, then point immediately to one small concrete study step."
        )
    return (
        "\n【本轮情绪锚点参考（克制选用）】\n"
        f"语录{src}：「{quote['content']}」\n"
        "说明：仅在贴合学习者当下状态时，用 1–2 句短话自然化用其精神内核，不长篇说教、不生硬朗诵，随后立刻落回一个当下可做的极小学习动作。"
    )


async def execute_persona_quote_tool(
    user_id: int,
    name: str,
    args: dict[str, Any],
) -> dict[str, Any]:
    """Owner-scoped runtime tool for explicit quote-bank lookup or saving."""
    from app.database import async_session_maker

    async with async_session_maker() as db:
        persona = await resolve_coach_persona(db, user_id)
        persona_id = persona.id if isinstance(persona, CoachPersona) else persona["id"]
        if name == "search_persona_quotes":
            scene = args.get("scene")
            query = args.get("query") or ""
            limit = int(args.get("limit") or 5)
            items = await list_persona_quotes(
                db, user_id, persona_id, scene=scene, query=query, limit=limit
            )
            return {
                "persona_id": persona_id,
                "results": [
                    {
                        "id": it["id"],
                        "content": it["content"],
                        "source": it["source"],
                        "scene": it["scene"],
                    }
                    for it in items
                ],
            }
        if name == "save_persona_quote":
            res = await add_persona_quotes(
                db,
                user_id,
                persona_id,
                [{
                    "content": args.get("content", ""),
                    "source": args.get("source", ""),
                    "scene": args.get("scene", "general"),
                    "origin": args.get("origin", "web"),
                }],
            )
            await db.commit()
            if res["added"]:
                saved = res["added"][0]
                return {
                    "status": "saved",
                    "id": saved["id"],
                    "persona_id": persona_id,
                    "content": saved["content"],
                    "scene": saved["scene"],
                }
            reason = res["skipped"][0]["reason"] if res["skipped"] else "invalid"
            return {"status": "skipped", "reason": reason, "persona_id": persona_id}
        raise ValueError("unsupported_quote_tool")
