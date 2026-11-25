"""TASK-01B lifecycle, durable receipts and transaction contention on both databases."""
from __future__ import annotations

import asyncio
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from uuid import UUID

import httpx
import pytest
import pytest_asyncio
from sqlalchemy import func, select, update
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
# Reuse TASK-01A's migrated SQLite and private socket-only PostgreSQL fixtures.
from test_external_connector_migration import (  # noqa: F401
    isolated_database_url, migrated_database, migrated_database_url,
)

from app.auth import create_access_token
from app.config import settings
from app.database import get_db
from app.main import app
from app.models.external_connector import ConnectorConnection, ExternalEventInbox
from app.models.learner_model import ProjectionOutbox
from app.models.learning_event import LearningEvent
from app.models.sync import SyncReceipt
from app.models.user import User
from app.services import external_connector_service as connectors
from app.services.external_connector_worker import ExternalConnectorWorker
from app.utils.utc import utc_now_db

BASE = "/api/connectors/connections"
pytestmark = pytest.mark.asyncio


@dataclass
class ConnectorAPI:
    client: httpx.AsyncClient
    sessions: async_sessionmaker
    fail_next_commit: bool = False


def login(user_id=1):
    return {"Authorization": f"Bearer {create_access_token({'sub': str(user_id)})}"}


def event_payload(event_id="focus-1", *, occurred_at=None, duration=1200):
    return {
        "schema_version": 1, "external_event_id": event_id, "event_kind": "behavior.focus_completed",
        "occurred_at": occurred_at or datetime.now(timezone.utc).isoformat(),
        "data": {"source_object_id": "pomodoro:23", "duration_seconds": duration},
    }


async def create_connection(api, *, user_id=1, confirm=True, name="Focus timer"):
    response = await api.client.post(BASE, headers=login(user_id), json={
        "display_name": name, "confirm_focus_ingest": confirm,
    })
    assert response.status_code == 201, response.text
    assert response.headers["Cache-Control"] == "no-store"
    connection = response.json()
    assert str(UUID(connection["id"])) == connection["id"]
    assert "user_id" not in connection and "source_identity_hash" not in connection
    return connection


def code(response):
    return response.json()["detail"]["code"]


async def receipt_rows(api):
    async with api.sessions() as session:
        return (await session.scalars(select(ExternalEventInbox))).all()


@pytest_asyncio.fixture
async def connector_api(migrated_database, monkeypatch):
    monkeypatch.setattr(settings, "EXTERNAL_CONNECTOR_INGEST_ENABLED", True)

    class FaultInjectingSession(AsyncSession):
        async def commit(self):
            if api.fail_next_commit:
                api.fail_next_commit = False
                raise SQLAlchemyError("private synthetic database failure")
            await super().commit()

    sessions = async_sessionmaker(migrated_database, class_=FaultInjectingSession, expire_on_commit=False)

    async def isolated_db():
        # Match the application's yield dependency, which would commit on exit.
        async with sessions() as session:
            try:
                yield session
                await session.commit()
            except Exception:
                await session.rollback()
                raise

    monkeypatch.setitem(app.dependency_overrides, get_db, isolated_db)
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="https://maieutor.test") as client:
        api = ConnectorAPI(client=client, sessions=sessions)
        async with sessions.begin() as session:
            session.add_all([
                User(id=account_id, username=f"task01b-{account_id}",
                     email=f"task01b-{account_id}@example.test", hashed_password="synthetic-hash", is_active=True)
                for account_id in (1, 2)
            ])
        yield api


async def test_commit_precedes_ack_and_replay_uses_canonical_payload(connector_api):
    api = connector_api
    connection = await create_connection(api)
    url = f"{BASE}/{connection['id']}/events"
    occurred = datetime.now(timezone.utc).replace(microsecond=123_456)
    first = event_payload("focus-e\u0301", occurred_at=occurred.isoformat())
    visible_at_ack = []
    responses = app.openapi()["paths"][f"{BASE}/{{connection_id}}/events"]["post"]["responses"]
    assert {"200", "202", "401", "403", "404", "409", "413", "422", "429", "503"} <= set(responses)
    assert responses["422"]["content"]["application/json"]["schema"]["$ref"].endswith("/ConnectorErrorResponse")

    async def observe_response(app_scope, receive, send):
        async def observe(message):
            if message["type"] == "http.response.start" and message["status"] == 202:
                visible_at_ack.extend(row.id for row in await receipt_rows(api))
            await send(message)
        await app(app_scope, receive, observe)

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=observe_response), base_url="https://maieutor.test",
    ) as observer:
        response = await observer.post(url, headers={**login(), "Idempotency-Key": "request-one"}, json=first)
    assert response.status_code == 202, response.text
    accepted = response.json()
    assert visible_at_ack == [accepted["receipt_id"]]
    assert accepted["code"] == "EVENT_ACCEPTED"
    assert accepted["status"] == "accepted"
    assert accepted["occurred_at"] == occurred.isoformat().replace("+00:00", "Z")
    assert (await ExternalConnectorWorker(api.sessions).run_once())["processed"] == 1

    equivalent = {
        "data": {"duration_seconds": 1200, "source_object_id": "pomodoro:23"},
        "occurred_at": occurred.astimezone(timezone(timedelta(hours=8))).isoformat(),
        "event_kind": first["event_kind"], "external_event_id": "focus-\u00e9", "schema_version": 1,
    }
    replay = await api.client.post(url, headers={**login(), "Idempotency-Key": "request-two"}, json=equivalent)
    assert replay.status_code == 200
    replayed = replay.json()
    assert replayed["status"] == "processed" and replayed["processed_at"].endswith("Z")
    assert replayed == {**accepted, "code": "EVENT_DUPLICATE", "status": "processed",
                        "processed_at": replayed["processed_at"]}
    equivalent["data"]["duration_seconds"] = 1201
    conflict = await api.client.post(url, headers=login(), json=equivalent)
    assert conflict.status_code == 409 and code(conflict) == "EVENT_ID_CONFLICT"

    get = await api.client.get(f"{url}/{accepted['receipt_id']}", headers=login())
    assert get.status_code == 200
    assert get.headers["Cache-Control"] == "no-store"
    assert get.json() == {key: value for key, value in replayed.items() if key != "code"}
    assert set(get.json()) == {"receipt_id", "status", "occurred_at", "received_at", "processed_at", "error_code"}

    (row,) = await receipt_rows(api)
    assert row.external_event_id == "focus-\u00e9"
    assert row.safe_payload == first["data"]
    assert len(row.payload_hash) == 64
    assert row.payload_ref is row.lease_token is None
    async with api.sessions() as session:
        for model in (LearningEvent, ProjectionOutbox):
            assert await session.scalar(select(func.count()).select_from(model)) == 1
        assert await session.scalar(select(func.count()).select_from(SyncReceipt)) == 0


async def test_paginated_management_pause_revoke_and_explicit_reconnect(connector_api):
    api = connector_api
    connection = await create_connection(api, confirm=False)
    another = await create_connection(api, name="Second timer")
    await create_connection(api, user_id=2, name="Another account")
    url = f"{BASE}/{connection['id']}"
    body = event_payload()

    page = await api.client.get(BASE, headers=login(), params={"limit": 1})
    assert page.status_code == 200
    first = page.json()
    assert len(first["connections"]) == 1
    assert first["connections"][0]["id"] == first["next_cursor"]
    page = await api.client.get(BASE, headers=login(), params={"limit": 1, "after": first["next_cursor"]})
    second = page.json()
    assert len(second["connections"]) == 1 and second["next_cursor"] is None
    assert {first["next_cursor"], second["connections"][0]["id"]} == {connection["id"], another["id"]}
    assert (await api.client.get(BASE, headers=login(), params={"limit": 101})).status_code == 422

    response = await api.client.post(f"{url}/events", headers=login(), json=body)
    assert response.status_code == 403 and code(response) == "CAPABILITY_DENIED"
    async with api.sessions.begin() as session:
        await session.execute(update(ConnectorConnection).where(ConnectorConnection.id == connection["id"]).values(
            allowed_capabilities={"behavior:write": False},
        ))
    response = await api.client.post(f"{url}/events", headers=login(), json=body)
    assert response.status_code == 403 and code(response) == "CAPABILITY_DENIED"
    enabled = await api.client.patch(url, headers=login(), json={
        "expected_consent_revision": 1, "display_name": "  My timer  ", "confirm_focus_ingest": True,
    })
    assert enabled.status_code == 200, enabled.text
    assert enabled.json()["display_name"] == "My timer"
    assert enabled.json()["allowed_capabilities"] == ["behavior:write"]
    assert enabled.json()["consent_revision"] == 2
    accepted = await api.client.post(f"{url}/events", headers=login(), json=body)
    assert accepted.status_code == 202

    stale = await api.client.patch(url, headers=login(), json={"expected_consent_revision": 1, "status": "paused"})
    assert stale.status_code == 409 and code(stale) == "CONNECTOR_REVISION_CONFLICT"
    paused = await api.client.patch(url, headers=login(), json={"expected_consent_revision": 2, "status": "paused"})
    assert paused.status_code == 200 and paused.json()["consent_revision"] == 3
    denied = await api.client.post(f"{url}/events", headers=login(), json=body)
    assert denied.status_code == 403 and code(denied) == "CONNECTOR_DISABLED"
    resumed = await api.client.patch(url, headers=login(), json={"expected_consent_revision": 3, "status": "active"})
    assert resumed.status_code == 200 and resumed.json()["consent_revision"] == 4

    for _ in range(2):
        revoked = await api.client.delete(url, headers=login())
        assert revoked.status_code == 204 and not revoked.content
    row = (await api.client.get(url, headers=login())).json()
    assert (row["status"], row["consent_revision"], row["allowed_capabilities"]) == ("revoked", 5, [])
    assert row["revoked_at"].endswith("Z")
    denied = await api.client.post(f"{url}/events", headers=login(), json=event_payload("after-revoke"))
    assert denied.status_code == 403 and code(denied) == "CONNECTOR_DISABLED"
    receipt_url = f"{url}/events/{accepted.json()['receipt_id']}"
    assert (await api.client.get(receipt_url, headers=login())).status_code == 200

    reenabled = {"expected_consent_revision": 5, "status": "active"}
    denied = await api.client.patch(url, headers=login(), json=reenabled)
    assert denied.status_code == 403 and code(denied) == "CAPABILITY_DENIED"
    reenabled["confirm_focus_ingest"] = True
    restored = await api.client.patch(url, headers=login(), json=reenabled)
    assert restored.status_code == 200 and restored.json()["id"] == connection["id"]
    assert restored.json()["consent_revision"] == 6 and restored.json()["revoked_at"] is None
    replay = await api.client.post(f"{url}/events", headers=login(), json=body)
    assert replay.status_code == 200 and replay.json()["receipt_id"] == accepted.json()["receipt_id"]


async def test_concurrent_intake_and_cas(connector_api):
    api = connector_api
    connection = await create_connection(api)
    url = f"{BASE}/{connection['id']}"
    headers = login()
    body = event_payload()

    async def send(payload):
        return await api.client.post(f"{url}/events", headers=headers, json=payload)

    same = await asyncio.gather(send(body), send(body))
    assert sorted(response.status_code for response in same) == [200, 202]
    assert len({response.json()["receipt_id"] for response in same}) == 1

    body = event_payload("focus-2")
    different = await asyncio.gather(send(body), send({**body, "data": {"duration_seconds": 500}}))
    assert sorted(response.status_code for response in different) == [202, 409]
    assert len(await receipt_rows(api)) == 2

    async def rename(name):
        return await api.client.patch(url, headers=headers, json={
            "expected_consent_revision": 1, "display_name": name,
        })

    edits = await asyncio.gather(rename("timer a"), rename("timer b"))
    assert sorted(response.status_code for response in edits) == [200, 409]
    assert (await api.client.get(url, headers=headers)).json()["consent_revision"] == 2


async def test_waiting_intake_observes_committed_revocation(connector_api, monkeypatch):
    api = connector_api
    connection = await create_connection(api)
    connection_id = connection["id"]
    original = connectors.get_connection
    waiting = asyncio.Event()

    async with api.sessions() as revoker:
        await connectors.revoke_connection(revoker, 1, connection_id)

        async def watch(*args, **kwargs):
            waiting.set()
            return await original(*args, **kwargs)

        monkeypatch.setattr(connectors, "get_connection", watch)
        pending = asyncio.create_task(api.client.post(
            f"{BASE}/{connection_id}/events", headers=login(), json=event_payload(),
        ))
        try:
            await asyncio.wait_for(waiting.wait(), timeout=5)
            completed, _ = await asyncio.wait({pending}, timeout=0.05)
            assert not completed
            await revoker.commit()
            result = await asyncio.wait_for(pending, timeout=5)
            assert result.status_code == 403 and code(result) == "CONNECTOR_DISABLED"
        finally:
            if not pending.done():
                pending.cancel()
                await asyncio.gather(pending, return_exceptions=True)
    assert await receipt_rows(api) == []


async def test_commit_failure_discards_reservation_and_retry_succeeds(connector_api):
    api = connector_api
    connection = await create_connection(api)
    url = f"{BASE}/{connection['id']}/events"
    headers, body = login(), event_payload()
    api.fail_next_commit = True

    failure = await api.client.post(url, headers=headers, json=body)
    assert failure.status_code == 503 and code(failure) == "EVENT_PROCESSING_UNAVAILABLE"
    assert "private synthetic database failure" not in failure.text
    assert await receipt_rows(api) == []
    retry = await api.client.post(url, headers=headers, json=body)
    assert retry.status_code == 202 and len(await receipt_rows(api)) == 1


async def test_receipt_rate_limit_is_atomic_and_allows_replays(connector_api, monkeypatch):
    api = connector_api
    monkeypatch.setattr(connectors, "RECEIPTS_PER_MINUTE", 2)
    first = await create_connection(api)
    url = f"{BASE}/{first['id']}/events"
    headers = login()
    events = [event_payload(f"focus-{index}") for index in range(3)]
    results = await asyncio.gather(*(api.client.post(url, headers=headers, json=body) for body in events))
    assert sorted(response.status_code for response in results) == [202, 202, 429]
    index = next(index for index, response in enumerate(results) if response.status_code == 429)
    limited = results[index]
    assert code(limited) == "RATE_LIMITED" and limited.headers["Retry-After"] == "60"
    assert len(await receipt_rows(api)) == 2
    accepted_body = next(body for body, response in zip(events, results) if response.status_code == 202)
    assert (await api.client.post(url, headers=headers, json=accepted_body)).status_code == 200
    later = utc_now_db() + timedelta(seconds=61)
    monkeypatch.setattr(connectors, "utc_now_db", lambda: later)
    assert (await api.client.post(url, headers=headers, json=events[index])).status_code == 202
    assert len(await receipt_rows(api)) == 3

    monkeypatch.setattr(connectors, "utc_now_db", lambda: later + timedelta(days=31))
    assert (await api.client.post(url, headers=headers, json=accepted_body)).status_code == 200
    stale = await api.client.post(url, headers=headers, json={**accepted_body, "external_event_id": "old-new-id"})
    assert stale.status_code == 422 and code(stale) == "EVENT_INVALID"
    assert len(await receipt_rows(api)) == 3
