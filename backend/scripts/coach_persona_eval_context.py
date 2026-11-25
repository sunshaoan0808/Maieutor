"""Disposable evaluation accounts using the real chat prompt assembly."""
from contextlib import asynccontextmanager
from unittest.mock import patch

from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.config import settings
from app.database import Base
from app.i18n import language_instruction
from app.models.coach import CoachPreference
from app.models.memory import UserMemory
from app.models.user import User
from app.services.coach_persona_service import (
    append_context_then_persona, build_coach_persona_prompt, ensure_preset_personas,
)


@asynccontextmanager
async def evaluation_account(locale, persona_id, fixture):
    # No business database, embeddings, graph or decision-model calls.
    with patch.object(settings, "MEMORY_SEMANTIC_ENABLED", False), \
         patch.object(settings, "MEMORY_DECISION_MODE", "off"), \
         patch.object(settings, "UNDERSTANDING_ENABLED", False):
        engine = create_async_engine("sqlite+aiosqlite:///:memory:")
        try:
            async with engine.begin() as conn:
                await conn.run_sync(Base.metadata.create_all)
            async with async_sessionmaker(engine, expire_on_commit=False)() as db:
                user = User(username="persona-eval", email="persona-eval@eval.invalid",
                            hashed_password="not-a-login", locale=locale)
                db.add(user)
                await db.flush()
                await ensure_preset_personas(db)
                db.add(CoachPreference(user_id=user.id, persona_id=persona_id))
                db.add(UserMemory(user_id=user.id, memory_key="固定验收记录", memory_value=fixture,
                    category="goal", is_locked=True, status="active", review_status="confirmed"))
                await db.commit()
                yield db, user.id
        finally:
            await engine.dispose()


async def production_persona_prompt(db, user_id, question, locale):
    from app.routers.chat import _resolve_materials_and_build_prompt
    prompt, _, _ = await _resolve_materials_and_build_prompt(
        question, [], None, db, user_id, chat_mode="coach")
    voice = await build_coach_persona_prompt(db, user_id, locale=locale, chat_mode="coach")
    # Same language policy as the HTTP entry; keep its persona suffix last.
    return append_context_then_persona(prompt, language_instruction(locale), voice)
