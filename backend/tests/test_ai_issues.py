"""Offline API and scheduler verification over an isolated SQLite database."""
import asyncio
from datetime import timedelta

import httpx
import pytest
import pytest_asyncio
from fastapi import FastAPI
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app import models  # noqa: F401
from app.auth import create_access_token
from app.config import settings
from app.database import Base, get_db
from app.models.ai_issue import AIIssue
from app.models.chat import ChatConversation, ChatMessage
from app.models.memory import ConversationSummary
from app.models.notification import UserNotification
from app.models.user import User
from app.routers.ai_issues import router
from app.services.ai_issue_service import retry_limit
from app.services.coach_idle_digest_worker import run_digest_job, run_idle_digest_iteration
from app.utils.utc import utc_now_db

DIGEST = "app.services.conversation_digest_service.run_conversation_digest"


@pytest_asyncio.fixture
async def state(tmp_path):
    url = f"sqlite+aiosqlite:///{tmp_path / 'issues.db'}"
    engine = create_async_engine(url)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    now = utc_now_db()
    async with factory() as db:
        for name in ("one", "two"):
            db.add(User(username=name, email=f"{name}@example.test", hashed_password="mock"))
        await db.flush()
        for owner in (1, 1, 2):
            conv = ChatConversation(user_id=owner, title="synthetic", updated_at=now - timedelta(hours=1))
            db.add(conv)
            await db.flush()
            db.add(ChatMessage(conversation_id=conv.id, role="user", status="completed", content="offline"))
        await db.commit()
    yield factory, now, url
    await engine.dispose()


@pytest_asyncio.fixture
async def api(state):
    factory, _, _ = state

    async def isolated_db():
        async with factory() as db:
            yield db
            await db.commit()

    app = FastAPI()
    app.include_router(router, prefix="/api/ai/issues")
    app.dependency_overrides[get_db] = isolated_db
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
        yield client


def auth(owner):
    return {"Authorization": f"Bearer {create_access_token({'sub': str(owner)})}"}


async def finish_digest(db, user_id, conversation_id, **_):
    cursor = await db.scalar(select(ChatMessage.id).where(ChatMessage.conversation_id == conversation_id))
    db.add(ConversationSummary(user_id=user_id, conversation_id=conversation_id, digest_until_message_id=cursor,
                               summary="Offline summary"))
    return {"status": "digested"}


@pytest.mark.asyncio
async def test_owner_pause_dismissal_fairness_api_and_manual_success(state, api, monkeypatch, caplog):
    factory, now, _ = state
    calls = []
    secret = "raw-prompt-and-credential"

    async def fail_owner_one(db, owner, conversation_id, *, on_provider, **kwargs):
        calls.append((owner, conversation_id))
        on_provider("gateway")
        if owner == 1:
            raise ValueError(f"<html>{secret} API Key 未配置 https://upstream.test/path?secret=x</html>")
        return await finish_digest(db, owner, conversation_id, **kwargs)

    monkeypatch.setattr("app.services.ai_issue_service.settings.COACH_IDLE_DIGEST_MAX_ATTEMPTS", 3)
    monkeypatch.setattr(DIGEST, fail_owner_one)
    base = "/api/ai/issues"
    assert (await api.get(base)).status_code == 401
    assert await run_idle_digest_iteration(factory, now=now, limit=1) == {"attempted": 1, "digested": 0, "failed": 1}
    page = (await api.get(base, headers=auth(1))).json()
    issue, = page["items"]
    assert page["retry_limit"] == 3
    assert set(issue) == {
        "id", "operation", "title", "code", "message", "action", "status", "attempts", "max_attempts",
        "retryable", "next_retry_at", "upstream_status", "provider_name", "model_name", "created_at", "updated_at",
    }
    assert issue["status"] == "paused" and issue["attempts"] == 1 and not issue["retryable"]
    assert issue["operation"] == "conversation_digest" and issue["code"] == "api_key_missing"
    assert issue["next_retry_at"] is None and issue["provider_name"] == "gateway"
    assert issue["created_at"].endswith("Z") and issue["updated_at"].endswith("Z")
    assert secret not in str(page) and secret not in caplog.text and "upstream.test" not in str(page)
    item = f"{base}/{issue['id']}"
    assert (await api.get(base, headers=auth(2))).json()["items"] == []
    assert (await api.post(f"{item}/retry", headers=auth(2))).status_code == 404
    assert (await api.delete(item, headers=auth(2))).status_code == 404
    assert (await api.delete(item, headers=auth(1))).json() == {"ok": True}
    assert (await api.get(base, headers=auth(1))).json()["items"] == []

    assert (await run_idle_digest_iteration(factory, now=now + timedelta(hours=1), limit=1))["digested"] == 1
    assert await run_digest_job(factory, 1, 1, force=True, now=now + timedelta(hours=1)) == "skipped"
    assert await run_digest_job(factory, 1, 2, force=True, now=now + timedelta(hours=1)) == "skipped"
    assert calls == [(1, 1), (2, 3)]
    async with factory() as db:
        notice, = (await db.scalars(select(UserNotification))).all()
        assert notice.user_id == 1 and notice.source_type == "ai_issue" and notice.read_at is not None
        assert secret not in notice.body

    assert (await api.post(f"{item}/retry", headers=auth(1))).json() == {"ok": True}
    assert (await api.post(f"{item}/retry", headers=auth(1))).json() == {"ok": True}
    scheduled, = (await api.get(base, headers=auth(1))).json()["items"]
    assert scheduled["status"] == "retrying" and scheduled["attempts"] == 0
    await run_idle_digest_iteration(factory, now=now + timedelta(hours=1), limit=1, retry_only=True)
    async with factory() as db:
        notice, = (await db.scalars(select(UserNotification))).all()
        assert notice.read_at is None

    assert (await api.post(f"{item}/retry", headers=auth(1))).json() == {"ok": True}
    monkeypatch.setattr(DIGEST, finish_digest)
    assert (await run_idle_digest_iteration(factory, now=now + timedelta(hours=1), retry_only=True))["digested"] == 1
    assert (await api.get(base, headers=auth(1))).json()["items"] == []
    async with factory() as db:
        notice, = (await db.scalars(select(UserNotification))).all()
        assert notice.read_at is not None
    assert (await run_idle_digest_iteration(factory, now=now + timedelta(hours=1)))["digested"] == 1


@pytest.mark.asyncio
async def test_transient_budget_delay_and_notice_threshold(state, api, monkeypatch):
    factory, now, _ = state
    monkeypatch.setattr(settings, "COACH_IDLE_DIGEST_MAX_ATTEMPTS", 999)
    assert retry_limit() == 10 and retry_limit(0) == 1
    calls = 0

    async def timeout(*args, **kwargs):
        nonlocal calls
        calls += 1
        raise httpx.ReadTimeout("private request body")

    monkeypatch.setattr(DIGEST, timeout)
    for count in range(1, 11):
        assert await run_digest_job(factory, 1, 1, force=True, now=now) == "failed"
        page = (await api.get("/api/ai/issues", headers=auth(1))).json()
        issue, = page["items"]
        assert page["retry_limit"] == issue["max_attempts"] == 10
        assert issue["attempts"] == count and issue["retryable"]
        assert issue["code"] == "provider_timeout"
        if count < 10:
            assert issue["status"] == "retrying"
            assert await run_digest_job(factory, 1, 1, force=True, now=now) == "skipped"
            now += timedelta(minutes=2 ** (count - 1))
        else:
            assert issue["status"] == "paused" and issue["next_retry_at"] is None
    assert await run_digest_job(factory, 1, 1, force=True, now=now + timedelta(days=1)) == "skipped"
    assert calls == 10
    async with factory() as db:
        notice, = (await db.scalars(select(UserNotification))).all()
        assert "自动重试次数已用完" in notice.body and "private request body" not in notice.body


@pytest.mark.asyncio
async def test_default_budget_and_crashed_reservation_survive_new_engine(state, monkeypatch):
    factory, now, url = state
    monkeypatch.setattr(settings, "COACH_IDLE_DIGEST_MAX_ATTEMPTS", 3)
    started = asyncio.Event()

    async def interrupted(*args, **kwargs):
        started.set()
        await asyncio.Future()

    monkeypatch.setattr(DIGEST, interrupted)
    task = asyncio.create_task(run_digest_job(factory, 1, 1, force=True, now=now))
    await asyncio.wait_for(started.wait(), timeout=5)
    assert await run_digest_job(factory, 1, 1, force=True, now=now) == "skipped"
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task

    engine = create_async_engine(url)
    try:
        restarted = async_sessionmaker(engine, expire_on_commit=False)
        assert (await run_idle_digest_iteration(restarted, now=now, retry_only=True))["attempted"] == 0
        now += timedelta(minutes=3)
        assert (await run_idle_digest_iteration(restarted, now=now, retry_only=True))["attempted"] == 0
        async with restarted() as db:
            issue, = (await db.scalars(select(AIIssue))).all()
            assert issue.attempts == 1 and issue.status == "retrying" and issue.code == "digest_interrupted"

        async def transient(*args, **kwargs):
            raise ConnectionError("offline")

        monkeypatch.setattr(DIGEST, transient)
        assert await run_digest_job(restarted, 1, 1, force=True, now=now + timedelta(minutes=1)) == "failed"
        assert await run_digest_job(restarted, 1, 1, force=True, now=now + timedelta(minutes=3)) == "failed"
        assert await run_digest_job(restarted, 1, 1, force=True, now=now + timedelta(days=1)) == "skipped"
        async with restarted() as db:
            issue, = (await db.scalars(select(AIIssue))).all()
            assert issue.attempts == 3 and issue.status == "paused"
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_real_missing_provider_bound_to_owner_and_new_chat_does_not_bypass(state):
    factory, now, _ = state
    assert await run_digest_job(factory, 1, 1, force=True, now=now) == "failed"
    async with factory() as db:
        issue, = (await db.scalars(select(AIIssue))).all()
        assert issue.code == "api_key_missing" and issue.status == "paused" and issue.blocks_owner
        for _ in range(4):
            db.add(ChatMessage(conversation_id=2, role="user", status="completed", content="new question"))
        await db.commit()
    assert await run_digest_job(factory, 1, 2, now=now) == "skipped"
    assert await run_digest_job(factory, 2, 2, force=True, now=now) == "skipped"


@pytest.mark.asyncio
async def test_list_ai_issues_resolves_failing_model_from_route_or_provider_default(state, monkeypatch):
    from app.models.ai_routing import AIRoutingSetting
    from app.models.ai_settings import AIProviderSetting
    from app.services.ai_issue_service import list_ai_issues

    factory, now, _ = state

    async def fail_timeout(*args, **kwargs):
        kwargs["on_provider"]("relay")
        raise TimeoutError("timed out")

    monkeypatch.setattr(DIGEST, fail_timeout)
    async with factory() as db:
        db.add(AIProviderSetting(
            user_id=1, provider_name="relay", display_name="Relay",
            api_protocol="chat_completions", api_key="enc", base_url="https://relay.example/v1",
            model="gpt-5", enabled=True, is_active=True,
        ))
        await db.commit()

    assert await run_digest_job(factory, 1, 1, force=True, now=now) == "failed"
    async with factory() as db:
        listed = await list_ai_issues(db, 1)
        assert listed["items"][0]["provider_name"] == "relay"
        assert listed["items"][0]["model_name"] == "gpt-5"

        db.add(AIRoutingSetting(
            user_id=1, scenario="conversation_digest", provider_name="relay", model="gemini-2.5-pro",
        ))
        await db.commit()
        listed_routed = await list_ai_issues(db, 1)
        assert listed_routed["items"][0]["model_name"] == "gemini-2.5-pro"


@pytest.mark.asyncio
async def test_recover_issue_clears_alert_and_requeues_silently(state, monkeypatch):
    from app.services.ai_issue_service import list_ai_issues, recover_issue_after_check

    factory, now, _ = state

    async def fail_timeout(*args, **kwargs):
        kwargs["on_provider"]("openai")
        raise TimeoutError("timed out")

    monkeypatch.setattr(DIGEST, fail_timeout)
    assert await run_digest_job(factory, 1, 1, force=True, now=now) == "failed"
    async with factory() as db:
        issue = (await list_ai_issues(db, 1))["items"][0]
        assert await recover_issue_after_check(db, 1, issue["id"]) is True
        await db.commit()
        assert (await list_ai_issues(db, 1))["items"] == []
        row = await db.get(AIIssue, issue["id"])
        assert row is not None and row.status == "retrying" and row.attempts == 0 and row.code is None

    async def succeed(*args, **kwargs):
        return {"status": "digested"}

    monkeypatch.setattr(DIGEST, succeed)
    assert await run_digest_job(factory, 1, 1, force=True, now=now + timedelta(minutes=1)) == "digested"
    async with factory() as db:
        row = await db.get(AIIssue, issue["id"])
        assert row is not None and row.status == "resolved"


@pytest.mark.asyncio
async def test_transient_digest_failure_blocks_duplicate_owner_alerts_and_dedupes_existing(state, api, monkeypatch):
    from app.services.ai_issue_service import list_ai_issues

    factory, now, _ = state

    async def fail_timeout(*args, **kwargs):
        kwargs["on_provider"]("relay")
        raise TimeoutError("timed out")

    monkeypatch.setattr(DIGEST, fail_timeout)
    # Fixture has conv 1 & 2 for user 1 and conv 3 for user 2:
    # once conv 1 fails transiently, user 1's conv 2 must not cascade-fail (only conv 1 and user 2's conv 3 run).
    summary = await run_idle_digest_iteration(factory, now=now, limit=4)
    assert summary == {"attempted": 2, "digested": 0, "failed": 2}

    async with factory() as db:
        owner1_rows = (await db.scalars(select(AIIssue).where(AIIssue.user_id == 1))).all()
        assert len(owner1_rows) == 1
        # Also simulate an extra legacy sibling conversation_digest row in DB
        db.add(AIIssue(
            user_id=1,
            conversation_id=2,
            operation="conversation_digest",
            code="provider_timeout",
            message="模型请求未完成",
            action="请打开 AI 设置，检查当前供应商的配置，然后手动重试。",
            status="paused",
            attempts=1,
            max_attempts=3,
            retryable=True,
            provider_name="relay",
            created_at=now - timedelta(minutes=5),
            updated_at=now - timedelta(minutes=5),
        ))
        await db.commit()
        listed = await list_ai_issues(db, 1)
        assert len(listed["items"]) == 1
        assert listed["items"][0]["status"] == "paused"
        rep_id = listed["items"][0]["id"]

    # Retrying the representative item clears the sibling alert so only 1 retrying alert remains
    assert (await api.post(f"/api/ai/issues/{rep_id}/retry", headers=auth(1))).json() == {"ok": True}
    after_retry = (await api.get("/api/ai/issues", headers=auth(1))).json()["items"]
    assert len(after_retry) == 1
    assert after_retry[0]["id"] == rep_id and after_retry[0]["status"] == "retrying"

    # Dismissing the alert dismisses any remaining digest alerts cleanly without resurfacing
    assert (await api.delete(f"/api/ai/issues/{rep_id}", headers=auth(1))).json() == {"ok": True}
    assert (await api.get("/api/ai/issues", headers=auth(1))).json()["items"] == []


@pytest.mark.asyncio
async def test_storage_error_does_not_blame_provider_or_model(state, monkeypatch):
    from sqlalchemy.exc import IntegrityError
    from app.models.ai_settings import AIProviderSetting
    from app.services.ai_issue_service import list_ai_issues

    factory, now, _ = state

    async def fail_storage(*args, **kwargs):
        kwargs["on_provider"]("relay")
        raise IntegrityError("INSERT INTO chat_memory_events", {}, Exception("fk violation"))

    monkeypatch.setattr(DIGEST, fail_storage)
    async with factory() as db:
        db.add(AIProviderSetting(
            user_id=1, provider_name="relay", display_name="Relay",
            api_protocol="chat_completions", api_key="enc", base_url="https://relay.example/v1",
            model="gpt-5", enabled=True, is_active=True,
        ))
        await db.commit()

    assert await run_digest_job(factory, 1, 1, force=True, now=now) == "failed"
    async with factory() as db:
        issue = await db.scalar(select(AIIssue).where(AIIssue.user_id == 1, AIIssue.conversation_id == 1))
        assert issue is not None
        assert issue.code == "internal_storage_error"
        assert issue.provider_name is None
        listed = await list_ai_issues(db, 1)
        assert listed["items"][0]["code"] == "internal_storage_error"
        assert listed["items"][0]["provider_name"] is None
        assert listed["items"][0]["model_name"] is None

