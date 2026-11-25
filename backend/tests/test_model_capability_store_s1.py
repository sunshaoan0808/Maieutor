import pytest
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from app.database import Base
from app.models.ai_model_capability import AIModelCapability
from app.ai.model_capability_store import get_learned, persist_observations, read_profile, remember_unsupported_parameter


@pytest.mark.asyncio
async def test_persist_and_read_without_raw_url(tmp_path):
    engine = create_async_engine('sqlite+aiosqlite:///'+str(tmp_path/'capabilities.sqlite'))
    async with engine.begin() as conn:
        await conn.run_sync(lambda connection: AIModelCapability.__table__.create(connection))
    factory = async_sessionmaker(engine, expire_on_commit=False)
    async with factory() as db:
        await persist_observations(db, 'https://relay.example/v1/', 'gpt-5', {'context_window': 70000, 'supports_tools': False})
        await remember_unsupported_parameter(db, 'https://relay.example/v1/', 'gpt-5', 'store')
        await db.commit()
    async with factory() as db:
        learned = await get_learned(db, 'https://relay.example/v1', 'gpt-5')
        assert learned == {'context_window': 70000, 'supports_tools': False}
        profile = await read_profile(db, 'https://relay.example/v1', 'gpt-5')
        assert profile.context_window == 70000
        assert profile.supports_tools is False
        row = await db.get(AIModelCapability, (profile.base_url_hash, 'gpt-5'))
        assert row.unsupported_parameters == '["store"]'
        assert 'relay' not in row.base_url_hash
    await engine.dispose()


def test_capability_400_classification_is_strict():
    import httpx
    from app.ai.model_capability_store import classify_capability_error
    def failure(text):
        response = httpx.Response(400, json={'error': {'message': text}}, request=httpx.Request('POST', 'https://relay.test/'))
        return httpx.HTTPStatusError(text, request=response.request, response=response)
    assert classify_capability_error(failure('max_output_tokens limit 8192')) == {'max_output': 8192}
    assert classify_capability_error(failure('context length maximum 131,072')) == {'context_window': 131072}
    assert classify_capability_error(failure('request 60000 tokens exceeds context length')) == {}
    assert classify_capability_error(ValueError('max_tokens limit 8192')) == {}
