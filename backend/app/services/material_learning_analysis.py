"""LP4/D1 source analysis: deterministic chapters first, AI optional.

The model is never trusted to create tasks or goals. Model waits run outside
the database transaction. All chapter/profile/proposal writes use short,
user-scoped serializable mutations.
"""
from __future__ import annotations

import hashlib
import json
from collections import Counter
from dataclasses import dataclass
from types import SimpleNamespace

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.ai.base import close_provider_safely
from app.ai.factory import AIProviderFactory
from app.ai.structured import ensure_complete_response, parse_structured_json
from app.i18n import language_instruction, user_locale
from app.models.material import Chapter, Material
from app.models.progress import MaterialProfile
from app.services.chapter_source import (
    is_legacy_summary, matching_summary, profile_chapters, source_slice, summary_items,
)
from app.services.material_outline import find_outline, sampled_outline_context, _find_heading_in_source
from app.services.study_plan_proposals import create_material_proposal
from app.utils.mutation_lock import lock_user_mutation
from app.utils.prompt_safety import wrap_untrusted_context

MAX_CHAPTERS = 60
MAX_AI_BATCHES = 4
MAX_AI_BATCH_CHARS = 12000


def _json_chapters(reply: str) -> list[dict]:
    try:
        data = parse_structured_json(reply)
    except (TypeError, ValueError):
        return []
    if isinstance(data, dict):
        data = data.get("chapters", [])
    if not isinstance(data, list):
        return []
    return [item for item in data[:MAX_CHAPTERS] if isinstance(item, dict)]


@dataclass(frozen=True)
class Candidate:
    title: str
    start: int | None
    end: int | None


def _locate_ai_titles(text: str, parsed: list[dict]) -> list[Candidate]:
    # The model can propose *titles*, not source positions or arbitrary text.
    found = []
    cursor = 0
    for item in parsed:
        title = item.get("title")
        if not isinstance(title, str) or not title.strip() or len(title.strip()) > 200:
            continue
        title = title.strip()
        position = _find_heading_in_source(text, title, cursor)
        if position is None:
            continue
        found.append((title, position))
        cursor = position + len(title)
    # Need at least two valid anchors to avoid imagining a chapter map from
    # a one-off mention in otherwise unstructured prose.
    if len(found) < 2:
        return []
    return [Candidate(title, offset,
                      found[i + 1][1] if i + 1 < len(found) else len(text))
            for i, (title, offset) in enumerate(found)]


async def _ai_provider(db: AsyncSession, user_id: int):
    try:
        provider = await AIProviderFactory.create_provider(
            db=db, scenario="material_analyze", user_id=user_id,
        )
    except Exception as exc:
        message = str(exc).casefold()
        return None, ("not_configured" if any(
            value in message for value in
            ("not configured", "no provider", "未配置", "未设置", "no available")
        ) else "failed")
    finally:
        # create_provider may query settings, never keep its transaction open
        # through a slow chat or external network request.
        await db.rollback()
    return provider, "ok"


async def _chat_outline(provider, prompt: str, *, locale: str) -> list[dict]:
    from app.services.silent_ai_policy import call_silent_chat

    reply = await call_silent_chat(
        provider,
        [{"role": "user", "content": prompt}],
        system_prompt="Return strict JSON only; do not invent material headings.\n"
                      + language_instruction(locale),
        temperature=0.1,
        base_max_tokens=2400,
        reasoning_max_tokens=4800,
        timeout=60.0,
    )
    ensure_complete_response(provider)
    return _json_chapters(reply)


async def analyze_material(
    db: AsyncSession, user_id: int, material_id: int,
    *, create_proposal: bool = True,
) -> dict:
    material = await db.scalar(select(Material).where(
        Material.id == int(material_id), Material.user_id == int(user_id)
    ))
    if material is None:
        raise HTTPException(404, "资料不存在")
    text = material.content or ""
    if text.startswith("[P.") and (material.file_type or "").lower().lstrip(".") == "pdf":
        from app.services.pdf_ocr_service import filter_legacy_ocr, ocr_projection_status
        text = await filter_legacy_ocr(db, material, text)
        if ocr_projection_status(text, page_end=material.page_count) != "extracted":
            raise HTTPException(422, "资料含未识别页，请先重新识别异常页后再分析")
    # Never carry ORM entities across rollback; all model calls use snapshots.
    snapshot = SimpleNamespace(
        id=int(material.id), title=material.title, content=text,
        content_hash=material.content_hash, file_type=material.file_type,
        file_path=material.file_path,
    )
    existing_chapters = [
        (ch.title, ch.source_start, ch.source_end)
        for ch in (await db.scalars(select(Chapter).where(
            Chapter.material_id == int(material_id)
        ).order_by(Chapter.order_index, Chapter.id))).all()
    ]
    await db.rollback()
    if not text.strip():
        return {
            "material_id": material_id,
            "is_textbook": False, "confidence": 0.0,
            "status": "no_text", "chapter_source": "none", "ai": "skipped",
            "created_chapters": 0, "chapter_count": 0,
            "coverage": {"chapters": 0, "chapters_with_points": 0,
                         "truncated": False},
            "ingested_concepts": 0, "proposal": None,
        }

    outline = find_outline(snapshot)
    candidates = [Candidate(ch.title, ch.start, ch.end) for ch in outline.chapters]
    method = outline.source if candidates else "none"
    if not candidates and existing_chapters:
        # Existing manually curated chapters are an authoritative learning map
        # even if the underlying text has no machine-recognizable headings.
        cursor = 0
        for title, start, end in existing_chapters:
            if start is None or start < 0 or start >= len(text):
                start = _find_heading_in_source(text, title, cursor)
            if start is not None:
                cursor = start + 1
            if end is None or start is None or end <= start or end > len(text):
                end = None
            candidates.append(Candidate(title, start, end))
        method = "existing"
    truncated = outline.truncated
    locale = await user_locale(db, user_id)
    await db.rollback()
    provider, availability = await _ai_provider(db, user_id)
    ai = availability if provider is None else "skipped"
    if not candidates and provider is not None:
        prompt = ("Extract the exact section or chapter headings that occur in "
                  "the provided source in their original order. Respond with "
                  "JSON: {\"chapters\":[{\"title\":\"...\"}]}. "
                  "Do not invent headings or include key points.\n" +
                  wrap_untrusted_context(
                      "Material samples (directory and across the entire text)",
                      sampled_outline_context(text),
                      source=f"material:{material_id}",
                  ))
        try:
            parsed = await _chat_outline(provider, prompt, locale=locale)
            candidates = _locate_ai_titles(text, parsed)
            ai = "ok" if candidates else "failed"
            if candidates:
                method = "ai"
        except Exception:
            ai = "failed"
    if not candidates:
        await close_provider_safely(provider)
        return {
            "material_id": material_id, "is_textbook": False, "confidence": 0.0,
            "status": "no_chapters", "chapter_source": "none", "ai": ai,
            "created_chapters": 0, "chapter_count": 0,
            "coverage": {"chapters": 0, "chapters_with_points": 0,
                         "truncated": truncated},
            "ingested_concepts": 0, "proposal": None,
        }

    raw_points: dict[str, dict] = {}
    title_counts = Counter(ch.title for ch in candidates)
    if provider is not None:
        # Group at most four requests, including chapters beyond the
        # original 6000-char prefix. Provider failures never remove headings.
        groups: list[list[Candidate]] = []
        current: list[Candidate] = []
        size = 0
        for item in candidates:
            if item.start is None or item.end is None or title_counts[item.title] != 1:
                continue
            entry_len = min(1500, max(0, item.end - item.start)) + len(item.title) + 64
            if current and size + entry_len > MAX_AI_BATCH_CHARS:
                groups.append(current)
                current, size = [], 0
            current.append(item)
            size += entry_len
        if current:
            groups.append(current)
        for group in groups[:MAX_AI_BATCHES]:
            snippets = "\n\n".join(
                f"## {ch.title}\n" + text[ch.start:min(ch.end, ch.start + 1500)]
                for ch in group
            )
            prompt = ("Return JSON with matching chapter titles and no invented "
                      "chapters: {\"chapters\":[{\"title\":\"...\","
                      "\"key_points\":[\"...\"],\"question_types\":[\"...\"]}]}\n"
                      + wrap_untrusted_context(
                          "Chapter excerpts", snippets, source=f"material:{material_id}",
                      ))
            try:
                parsed = await _chat_outline(provider, prompt, locale=locale)
                known = {ch.title for ch in group}
                gained = 0
                for item in parsed:
                    title = item.get("title")
                    if not isinstance(title, str) or title.strip() not in known:
                        continue
                    points = summary_items(item.get("key_points"), 200)
                    forms = summary_items(item.get("question_types"), 100)
                    if points or forms:
                        raw_points[title.strip()] = {"key_points": points, "question_types": forms}
                        gained += 1
                if gained:
                    ai = "ok"
                elif ai != "ok":
                    ai = "failed"
            except Exception:
                if ai != "ok":
                    ai = "failed"

    await close_provider_safely(provider)
    # Short serialization boundary AFTER model calls and their settings read.
    await lock_user_mutation(db, user_id)
    latest = await db.scalar(select(Material).where(
        Material.id == int(material_id), Material.user_id == int(user_id)
    ).with_for_update().execution_options(populate_existing=True))
    if latest is None:
        raise HTTPException(404, "资料不存在")
    if (latest.content_hash != snapshot.content_hash or
            latest.content != snapshot.content):
        raise HTTPException(409, "资料内容已经变化，请重新分析")

    existing = list((await db.scalars(select(Chapter).where(
        Chapter.material_id == int(material_id)
    ).order_by(Chapter.order_index, Chapter.id))).all())
    profile = await db.scalar(select(MaterialProfile).where(
        MaterialProfile.material_id == int(material_id)
    ))
    previous = profile_chapters(profile.structure_json if profile else None, latest)
    by_title = {(ch.title or "").strip(): ch for ch in existing}
    by_position = {(ch.title, ch.source_start): ch for ch in existing}
    existing_counts = Counter((ch.title or "").strip() for ch in existing)
    located = set()
    written = 0
    for idx, entry in enumerate(candidates):
        ambiguous = title_counts[entry.title] > 1 or existing_counts[entry.title] > 1
        chapter = by_position.get((entry.title, entry.start)) if ambiguous else by_title.get(entry.title)
        if ambiguous and existing_counts[entry.title] and chapter is None:
            continue  # a title alone cannot identify a curated chapter
        if chapter is None:
            chapter = Chapter(
                material_id=int(material_id), title=entry.title,
                mastery_level=0.0, order_index=idx,
            )
            db.add(chapter)
            by_title[entry.title] = chapter
            existing.append(chapter)
            written += 1
        if entry.start is not None:
            chapter.source_start = entry.start
        if entry.end is not None:
            chapter.source_end = entry.end
            located.add(chapter)
    await db.flush()  # bind summaries to server-assigned IDs
    summaries = []
    for ch in existing:
        old = previous.get(ch.title, {})
        legacy = is_legacy_summary(ch, latest, old)
        # Refresh only a server-created slice that has not been edited since.
        managed = (old.get("chapter_id") == ch.id and old.get("slice_hash")
                   and old["slice_hash"] == hashlib.sha256((ch.content or "").encode()).hexdigest())
        fill_body = ch in located and (managed or not (ch.content or "").strip()) and not ch.page_start
        body = source_slice(latest, ch) if legacy or fill_body else ""
        if (body or legacy) and (ch.content or "") != body:
            ch.content = body or None
            ch.content_status = "ready" if body else "pending"
            ch.prepared_content_hash = None
        if not legacy and not matching_summary(old, latest, ch):
            old = {}
        fresh = raw_points.get(ch.title, {}) if existing_counts[ch.title] <= 1 else {}
        summaries.append({
            "chapter_id": ch.id, "title": ch.title, "summary_source": "ai_unverified",
            "source_content_hash": latest.content_hash,
            "source_start": ch.source_start, "source_end": ch.source_end,
            "slice_hash": hashlib.sha256(body.encode()).hexdigest() if body else None,
            "key_points": fresh.get("key_points") or summary_items(old.get("key_points"), 200),
            "question_types": fresh.get("question_types") or summary_items(old.get("question_types"), 100),
        })
    enriched = sum(bool(item["key_points"]) for item in summaries)
    count = len(summaries)
    source = "ai" if method == "ai" else (
        "structure+ai" if enriched or ai == "ok" else "structure"
    )
    payload = {
        "material_id": int(material_id),
        "is_textbook": profile.is_textbook if profile and profile.source == "manual" else True,
        "chapter_source": method,
        "chapters": summaries,
    }
    if profile is None:
        profile = MaterialProfile(
            material_id=int(material_id), is_textbook=True,
            confidence=1.0, source=source,
            structure_json=json.dumps(payload, ensure_ascii=False),
        )
        db.add(profile)
    else:
        if profile.source != "manual":
            profile.is_textbook = True
            profile.confidence = 1.0
            profile.source = source
        profile.structure_json = json.dumps(payload, ensure_ascii=False)
    await db.flush()
    ingested_concepts = 0
    if raw_points:
        try:
            from app.services.concept_service import ingest_structure_concepts
            async with db.begin_nested():
                ingested_concepts = await ingest_structure_concepts(
                    db, int(user_id), int(material_id), [
                        item for item in summaries if raw_points.get(item["title"], {}).get("key_points")
                    ],
                )
        except Exception:
            # Optional graph projection is not a prerequisite for studying.
            ingested_concepts = 0
    proposal = None
    state = "pending"
    result = None
    if create_proposal:
        state, proposal, result = await create_material_proposal(
            db, int(user_id), int(material_id),
        )
    return {
        "material_id": int(material_id),
        "is_textbook": profile.is_textbook, "confidence": profile.confidence,
        "status": ("already_planned" if state == "already_planned"
                   else "ok" if enriched == count else "partial"),
        "chapter_source": method,
        "ai": ai,
        "created_chapters": written,
        "chapter_count": count,
        "structure": payload,
        "coverage": {"chapters": count, "chapters_with_points": enriched,
                     "truncated": truncated},
        "ingested_concepts": ingested_concepts,
        "proposal": ({"id": proposal.id, "status": proposal.status}
                     if proposal else None),
        **({"goal_id": result.get("goal_id"),
            "next_task": result.get("next_task")} if result else {}),
    }
