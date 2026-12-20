"""Run against real Alembic schemas, including the socket-only PostgreSQL fixture."""
import pytest
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import async_sessionmaker

from test_external_connector_migration import (  # noqa: F401 -- pytest fixture dependencies
    _add_user, isolated_database_url, migrated_database, migrated_database_url,
)
from app.ai.model_capability_store import persist_rejection, restore_rejections
from app.ai.protocols import CHAT_COMPLETIONS, RESPONSES
from app.ai.tool_compat import CapabilityScope, clear_cached_rejections
from app.models.ai_model_capability import AIModelCapabilityRejection
from app.models.ai_settings import AIProviderSetting


@pytest.mark.asyncio
async def test_scoped_rejections_on_migrated_database(migrated_database):
    endpoint = 'https://offline.invalid/v1'
    scope = CapabilityScope.saved(1, 1, endpoint)
    sessions = async_sessionmaker(migrated_database)
    async with migrated_database.begin() as conn:
        await _add_user(conn, 1)
        await conn.execute(AIProviderSetting.__table__.insert().values(
            id=1, user_id=1, provider_name='relay', display_name='relay',
            base_url=endpoint, model='sample', api_protocol=CHAT_COMPLETIONS))
    try:
        async with sessions.begin() as db:
            for cap in ('tools', 'tool_choice', 'tools'):
                await persist_rejection(db, scope, CHAT_COMPLETIONS, 'sample', cap)
        async with sessions.begin() as db:
            assert await restore_rejections(db, scope, CHAT_COMPLETIONS, 'sample') == {'tools', 'tool_choice'}
            assert not await restore_rejections(db, scope, RESPONSES, 'sample')
            await db.execute(delete(AIProviderSetting).where(AIProviderSetting.id == 1))
        async with sessions() as db:
            assert await db.scalar(select(AIModelCapabilityRejection)) is None
    finally:
        clear_cached_rejections(scope)
