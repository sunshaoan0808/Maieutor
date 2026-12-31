"""结课三件套：收集本课证据 → 一次生成 → 幂等落库。

产物是给学生的三个真实痕迹：第一人称错因自传、两个同伴课后聊他、下回续接点。
证据只取这名用户、这一章、这一份材料的数据；生成失败时不写半行，重生成原地更新。
"""
from __future__ import annotations

from fastapi import HTTPException
from sqlalchemy import or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.ai.base import close_provider_safely
from app.ai.factory import AIProviderFactory
from app.i18n import language_instruction, user_locale
from app.models.chapter_quiz import ChapterQuizAttempt
from app.models.coach_persona import CoachPersona
from app.models.world import World, WorldCompanion
from app.models.highlight import MaterialHighlight
from app.models.lesson_wrapup import LessonWrapup
from app.models.material import Chapter, Material
from app.models.note import Note
from app.schemas.lesson import LessonPack
from app.services.coach_persona_service import PRESET_ROWS, accessible_personas
from app.services.lesson_wrapup_ai import generate_wrapup_payload
from app.utils.mutation_lock import lock_user_mutation


def _preset_name(row: dict) -> str:
    card = row.get("card") or {}
    locales = card.get("locales") or {}
    localized = locales.get("zh-CN") or (next(iter(locales.values()), {}) if locales else {})
    name = str((localized or {}).get("name") or "").strip()
    return name or str(row.get("id") or "")


FALLBACK_ROSTER = tuple(
    name for name in (_preset_name(row) for row in PRESET_ROWS) if name
)[:2]


async def owned_chapter(db: AsyncSession, user_id: int, chapter_id: int) -> tuple[Chapter, Material]:
    chapter = await db.scalar(
        select(Chapter)
        .join(Material, Material.id == Chapter.material_id)
        .where(Chapter.id == chapter_id, Material.user_id == user_id)
    )
    if chapter is None:
        raise HTTPException(404, "Chapter not found")
    material = await db.get(Material, int(chapter.material_id))
    return chapter, material


async def get_wrapup(db: AsyncSession, user_id: int, chapter_id: int) -> LessonWrapup | None:
    return await db.scalar(
        select(LessonWrapup).where(
            LessonWrapup.user_id == user_id,
            LessonWrapup.chapter_id == chapter_id,
        )
    )


async def _roster(db: AsyncSession, user_id: int) -> list[str]:
    """当前激活世界的三位同伴优先，不足再补真实 persona 名 / 兜底名单。"""
    names: list[str] = []

    def add(value: object) -> None:
        cleaned = str(value or "").strip()
        if cleaned and cleaned not in names:
            names.append(cleaned)

    active_world_id = await db.scalar(
        select(World.id)
        .where(World.user_id == user_id, World.is_active.is_(True))
        .order_by(World.id.desc())
        .limit(1)
    )
    if active_world_id is not None:
        rows = await db.scalars(
            select(WorldCompanion.name)
            .where(WorldCompanion.world_id == active_world_id)
            .order_by(WorldCompanion.slot.asc())
        )
        for name in rows.all():
            add(name)
    if len(names) < 3:
        people = (
            await db.scalars(
                select(CoachPersona.name).where(accessible_personas(user_id)).limit(3)
            )
        ).all()
        for name in people:
            add(name)
    if len(names) < 2:
        for name in FALLBACK_ROSTER:
            add(name)
    return names[:3]


async def _wrong_questions(db: AsyncSession, user_id: int, chapter_id: int) -> list[dict]:
    attempt = await db.scalar(
        select(ChapterQuizAttempt)
        .where(
            ChapterQuizAttempt.user_id == user_id,
            ChapterQuizAttempt.chapter_id == chapter_id,
            ChapterQuizAttempt.status == "completed",
        )
        .order_by(ChapterQuizAttempt.id.desc())
        .limit(1)
    )
    if attempt is None or not isinstance(attempt.grade_json, dict):
        return []
    questions = attempt.questions_json if isinstance(attempt.questions_json, list) else []
    answers = attempt.answers_json if isinstance(attempt.answers_json, dict) else {}
    rows: list[dict] = []
    for item in attempt.grade_json.get("items") or []:
        if not isinstance(item, dict) or item.get("verdict") == "correct":
            continue
        index = item.get("index")
        stem = ""
        if isinstance(index, int) and 0 <= index < len(questions):
            candidate = questions[index]
            if isinstance(candidate, dict):
                stem = str(candidate.get("question") or "")
        if not stem:
            continue
        rows.append(
            {
                "question": stem,
                "answer": str(answers.get(str(index)) or ""),
                "explanation": str(item.get("explanation") or ""),
            }
        )
        if len(rows) >= 5:
            break
    return rows


async def _evidence(db: AsyncSession, user_id: int, chapter: Chapter, material: Material) -> dict:
    pack = LessonPack.model_validate(chapter.lesson_json) if chapter.lesson_json else None
    chapter_id = int(chapter.id)
    material_id = int(material.id)

    highlights = [
        str(quote)
        for quote in (
            await db.scalars(
                select(MaterialHighlight.quote)
                .where(
                    MaterialHighlight.user_id == user_id,
                    MaterialHighlight.material_id == material_id,
                    or_(
                        MaterialHighlight.chapter_id == chapter_id,
                        MaterialHighlight.chapter_id.is_(None),
                    ),
                )
                .order_by(MaterialHighlight.id.desc())
                .limit(5)
            )
        ).all()
        if str(quote or "").strip()
    ]
    notes = [
        str(content)
        for content in (
            await db.scalars(
                select(Note.content)
                .where(Note.user_id == user_id, Note.chapter_id == chapter_id)
                .order_by(Note.id.desc())
                .limit(5)
            )
        ).all()
        if str(content or "").strip()
    ]

    prev = await db.scalar(
        select(LessonWrapup.next_hook)
        .join(Chapter, Chapter.id == LessonWrapup.chapter_id)
        .where(
            LessonWrapup.user_id == user_id,
            LessonWrapup.material_id == material_id,
            LessonWrapup.chapter_id != chapter_id,
            Chapter.order_index < chapter.order_index,
        )
        .order_by(Chapter.order_index.desc())
        .limit(1)
    )

    return {
        "chapter_id": chapter_id,
        "chapter_title": str(chapter.title or ""),
        "key_points": list(pack.key_points) if pack else [],
        "terms": [term.model_dump() for term in pack.terms] if pack else [],
        "wrong_questions": await _wrong_questions(db, user_id, chapter_id),
        "highlights": highlights,
        "notes": notes,
        "prev_hook": str(prev or ""),
        "roster": await _roster(db, user_id),
    }


def _model_name(provider) -> str:
    for attr in ("model", "model_name", "name"):
        value = getattr(provider, attr, None)
        if isinstance(value, str) and value.strip():
            return value.strip()[:120]
    return "unknown"


async def generate_wrapup(
    db: AsyncSession, user_id: int, chapter_id: int, *, force: bool = False
) -> tuple[LessonWrapup, bool]:
    """返回 (结课行, 是否本次新建)。"""
    chapter, material = await owned_chapter(db, user_id, chapter_id)
    existing = await get_wrapup(db, user_id, chapter_id)
    if existing is not None and not force:
        return existing, False

    evidence = await _evidence(db, user_id, chapter, material)
    provider = await AIProviderFactory.create_provider(db=db, scenario="review", user_id=user_id)
    language = language_instruction(await user_locale(db, user_id))
    # Expensive external work happens outside the write transaction.
    await db.commit()
    try:
        payload = await generate_wrapup_payload(provider, evidence, language)
    except Exception as exc:  # parse/validation/provider failure: never persist a half row
        await db.rollback()
        raise HTTPException(502, "结课产物生成失败，请重试") from exc
    finally:
        await close_provider_safely(provider)

    model_name = _model_name(provider)
    await lock_user_mutation(db, user_id)
    row = await get_wrapup(db, user_id, chapter_id)
    created = row is None
    if row is None:
        row = LessonWrapup(
            user_id=user_id,
            material_id=int(material.id),
            chapter_id=chapter_id,
        )
        db.add(row)
    row.diary_md = payload.diary_md
    row.group_lines = [line.model_dump() for line in payload.group]
    row.next_hook = payload.next_hook
    row.degraded = bool(payload.degraded)
    row.model = model_name
    try:
        await db.commit()
    except IntegrityError:
        # A concurrent request won the unique (user, chapter) race: return its row.
        await db.rollback()
        row = await get_wrapup(db, user_id, chapter_id)
        if row is None:
            raise HTTPException(502, "结课产物生成失败，请重试")
        return row, False
    await db.refresh(row)
    return row, created
