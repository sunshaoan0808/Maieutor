"""TASK-01C acceptance for neutral projection on SQLite and PostgreSQL."""
from __future__ import annotations

import asyncio
import hashlib
from dataclasses import replace
from datetime import timedelta

import pytest
from sqlalchemy import func, select, update
from test_external_connector_api import (  # noqa: F401
    BASE, connector_api, create_connection, event_payload, login, receipt_rows,
)
from test_external_connector_migration import (  # noqa: F401
    isolated_database_url, migrated_database, migrated_database_url,
)

from app.config import settings
from app.models.agent import AgentJob
from app.models.concept import Concept
from app.models.external_connector import ExternalEventInbox
from app.models.learner_model import LearnerEvidence, ProjectionOutbox, UserConceptState
from app.models.learning_event import LearningEvent
from app.models.understanding import UnderstandingPreference
from app.models.user import User
from app.schemas.external_connector import EventCreate
from app.services import external_connector_service as connectors
from app.services import external_focus_projection as projection
from app.services import learning_event_service as events
from app.services.external_connector_worker import ExternalConnectorWorker
from app.services.external_inbox_queue import claim_next_external_receipt
from app.services.projection_outbox_service import process_outbox, replay_projections
from app.utils.utc import utc_now_db

pytestmark = pytest.mark.asyncio
_INTERNAL_FOCUS = events.CanonicalEventType.EXTERNAL_FOCUS_COMPLETED


async def _reserve(api, connection_id, event_id="pending-focus", *, user_id=1):
    """Commit an accepted receipt without running a worker."""
    async with api.sessions.begin() as db:
        return await connectors.submit_event(
            db, user_id, connection_id, EventCreate.model_validate(event_payload(event_id)),
        )


async def _claim(api, receipt_id):
    async with api.sessions.begin() as db:
        claim = await claim_next_external_receipt(db, lease_seconds=30, max_attempts=5)
        assert claim is not None and claim.receipt_id == receipt_id
        return claim


async def _project(api, claim):
    async with api.sessions.begin() as db:
        return await projection.project_external_focus_receipt(db, claim)


async def _ledger_counts(api):
    async with api.sessions() as db:
        return (
            await db.scalar(select(func.count()).select_from(LearningEvent)),
            await db.scalar(select(func.count()).select_from(ProjectionOutbox)),
        )


async def test_focus_burst_creates_neutral_records_without_evidence_or_understanding(connector_api, monkeypatch):
    api = connector_api
    monkeypatch.setattr(settings, "UNDERSTANDING_ENABLED", True)
    async with api.sessions.begin() as db:
        concept = Concept(user_id=1, name="Synthetic concept", name_normalized="synthetic concept")
        db.add_all([concept, UnderstandingPreference(user_id=1, analysis_enabled=True)])
        await db.flush()
        concept_id = concept.id
        db.add(UserConceptState(
            user_id=1, concept_id=concept_id, mastery_estimate=45.0,
            confidence=0.6, attempt_count=4, correct_count=2, model_version="test",
        ))

    connection = await create_connection(api)
    connection_id = connection["id"]
    url = f"{BASE}/{connection_id}/events"
    headers = login()
    payloads = [event_payload("练" * 255 + chr(65 + index), duration=2700) for index in range(12)]
    expected_keys = {}
    receipt_ids = []

    for payload in payloads:
        created = await api.client.post(url, headers=headers, json=payload)
        assert created.status_code == 202 and created.json()["status"] == "accepted"
        receipt_id = created.json()["receipt_id"]
        receipt_ids.append(receipt_id)
        identity = f"1|{connection_id}|{payload['external_event_id']}"
        expected_keys[receipt_id] = "ext:" + hashlib.sha256(identity.encode("utf-8")).hexdigest()

    assert (await ExternalConnectorWorker(api.sessions).run_once())["processed"] == 12
    for payload, receipt_id in zip(payloads, receipt_ids, strict=True):
        replay = await api.client.post(url, headers=headers, json=payload)
        assert replay.status_code == 200
        assert (replay.json()["receipt_id"], replay.json()["status"]) == (receipt_id, "processed")

    assert await _ledger_counts(api) == (12, 12)
    async with api.sessions.begin() as db:
        rows = (await db.scalars(select(LearningEvent))).all()
        outbox = (await db.scalars(select(ProjectionOutbox))).all()
        assert {row.source_event_id for row in outbox} == {row.id for row in rows}
        assert {row.concept_id for row in outbox} == {None}
        assert {row.user_id for row in outbox} == {1}
        assert all(item.status == "pending" for item in outbox)
        for event in rows:
            assert (event.user_id, event.event_type, event.event_category, event.source) == (
                1, _INTERNAL_FOCUS, "study", "external_connector",
            )
            assert event.event_data == {"duration_seconds": 2700} and event.duration == 2700
            assert event.dedupe_key == expected_keys[event.extra_metadata[projection.INBOX_METADATA_KEY]]
            assert event.material_id is event.chapter_id is event.goal_id is event.task_id is None
        processed = await process_outbox(db, user_id=1)
        assert processed == {"claimed": 12, "processed": 12, "failed": 0}
        replayed = await replay_projections(db, user_id=1)
        assert (replayed["queued"], replayed["claimed"], replayed["processed"], replayed["failed"]) == (12, 12, 12, 0)
        assert await db.scalar(select(func.count()).select_from(LearnerEvidence)) == 0
        assert await db.scalar(select(func.count()).select_from(AgentJob)) == 0
        state = await db.get(UserConceptState, (1, concept_id))
        assert (state.mastery_estimate, state.confidence, state.attempt_count, state.correct_count) == (
            45.0, 0.6, 4, 2,
        )
        assert {item.status for item in (await db.scalars(select(ProjectionOutbox))).all()} == {"processed"}

        # A legacy event still schedules the analysis task under the same preference.
        await events.record_learning_event(db, 1, "goal.created", source="synthetic")
        (job,) = (await db.scalars(select(AgentJob))).all()
        assert (job.user_id, job.agent, job.task) == (1, "understanding", "refresh")


async def test_failed_projection_rolls_back_event_outbox_and_replays_same_receipt(connector_api, monkeypatch, caplog):
    api = connector_api
    connection = await create_connection(api)
    url = f"{BASE}/{connection['id']}/events"
    body = event_payload()
    enqueue = events._ensure_projection_outbox
    faults = 0

    async def fail_once(db, event):
        nonlocal faults
        await enqueue(db, event)
        if faults == 0:
            faults += 1
            raise RuntimeError("private synthetic error after the Outbox insert")

    monkeypatch.setattr(events, "_ensure_projection_outbox", fail_once)
    first = await api.client.post(url, headers=login(), json=body)
    assert first.status_code == 202 and faults == 0
    receipt_id = first.json()["receipt_id"]
    worker = ExternalConnectorWorker(api.sessions)
    assert (await worker.run_once())["retry_scheduled"] == 1 and faults == 1
    assert await _ledger_counts(api) == (0, 0)
    (receipt,) = await receipt_rows(api)
    assert receipt.id == receipt_id and receipt.status == "failed" and receipt.processed_at is None
    assert receipt.next_retry_at is not None
    assert "private synthetic error" not in caplog.text

    replay = await api.client.post(url, headers=login(), json=body)
    assert replay.status_code == 200 and replay.json()["receipt_id"] == receipt_id
    assert replay.json()["status"] == "failed"
    async with api.sessions.begin() as db:
        await db.execute(update(ExternalEventInbox).where(ExternalEventInbox.id == receipt_id)
                         .values(next_retry_at=utc_now_db() - timedelta(seconds=1)))
    assert (await worker.run_once())["processed"] == 1
    read_back = (await api.client.get(f"{url}/{receipt_id}", headers=login())).json()
    assert read_back["status"] == "processed" and read_back["processed_at"].endswith("Z")
    assert await _ledger_counts(api) == (1, 1)


async def test_concurrent_projection_serializes_and_checks_receipt_scope(connector_api):
    api = connector_api
    alice = (await create_connection(api))["id"]
    bob = (await create_connection(api, user_id=2))["id"]
    receipt = await _reserve(api, alice)
    claim = await _claim(api, receipt.receipt_id)
    for owner, connection in ((2, alice), (2, bob), (1, bob)):
        assert await _project(api, replace(claim, user_id=owner, connection_id=connection)) == "fenced"
    assert await _ledger_counts(api) == (0, 0)

    outcomes = await asyncio.gather(_project(api, claim), _project(api, claim))
    assert sorted(outcomes) == ["fenced", "processed"]
    assert await _ledger_counts(api) == (1, 1)
    async with api.sessions() as db:
        event = await db.scalar(select(LearningEvent))
        assert event.user_id == 1 and event.extra_metadata[projection.INBOX_METADATA_KEY] == receipt.receipt_id

    bob_receipt = await _reserve(api, bob, user_id=2)
    assert await _project(api, await _claim(api, bob_receipt.receipt_id)) == "processed"
    async with api.sessions() as db:
        rows = (await db.scalars(select(LearningEvent).order_by(LearningEvent.user_id))).all()
        assert [(row.user_id, row.extra_metadata[projection.INBOX_METADATA_KEY]) for row in rows] == [
            (1, receipt.receipt_id), (2, bob_receipt.receipt_id),
        ]


async def test_projection_waiting_on_connection_sees_revocation(connector_api, monkeypatch):
    api = connector_api
    connection_id = (await create_connection(api))["id"]
    receipt = await _reserve(api, connection_id)
    claim = await _claim(api, receipt.receipt_id)
    original = projection.get_connection
    waiting = asyncio.Event()

    async with api.sessions() as revoker:
        await connectors.revoke_connection(revoker, 1, connection_id)

        async def watch(*args, **kwargs):
            waiting.set()
            return await original(*args, **kwargs)

        monkeypatch.setattr(projection, "get_connection", watch)
        task = asyncio.create_task(_project(api, claim))
        try:
            await asyncio.wait_for(waiting.wait(), timeout=5)
            completed, _ = await asyncio.wait({task}, timeout=0.05)
            assert not completed
            await revoker.commit()
            assert await asyncio.wait_for(task, timeout=5) == "fenced"
        finally:
            if not task.done():
                task.cancel()
                await asyncio.gather(task, return_exceptions=True)
    assert await _ledger_counts(api) == (0, 0)
    (row,) = await receipt_rows(api)
    assert row.status == "revoked" and row.processed_at is None
    assert row.lease_token is None and row.next_retry_at is None


async def test_projection_rechecks_enabled_account_and_capability(connector_api):
    api = connector_api
    connection_id = (await create_connection(api, user_id=1))["id"]
    receipt = await _reserve(api, connection_id)
    async with api.sessions.begin() as db:
        await db.execute(update(User).where(User.id == 1).values(is_active=False))
    assert await _project(api, await _claim(api, receipt.receipt_id)) == "revoked"
    assert await _ledger_counts(api) == (0, 0)

    async with api.sessions.begin() as db:
        await db.execute(update(User).where(User.id == 1).values(is_active=True))
    second = await _reserve(api, connection_id, "capability-removed")
    async with api.sessions.begin() as db:
        connection = await connectors.get_connection(db, 1, connection_id, for_update=True)
        connection.allowed_capabilities = []
    assert await _project(api, await _claim(api, second.receipt_id)) == "revoked"
    assert await _ledger_counts(api) == (0, 0)
    assert {row.status for row in await receipt_rows(api)} == {"revoked"}


async def test_unsupported_or_altered_inbox_rows_are_quarantined(connector_api):
    api = connector_api
    connection_id = (await create_connection(api))["id"]
    for index, tampering in enumerate((
        {"event_kind": "practice.answer"},
        {"event_kind": "review.completed"},
        {"schema_version": 2},
        {"safe_payload": {"duration_seconds": 1200, "score": 100, "concept_id": 1, "mastery": 100}},
        {"safe_payload": {"duration_seconds": 1210, "source_object_id": "pomodoro:23"}},
    )):
        receipt = await _reserve(api, connection_id, f"unsafe-{index}")
        async with api.sessions.begin() as db:
            await db.execute(
                update(ExternalEventInbox).where(ExternalEventInbox.id == receipt.receipt_id).values(**tampering)
            )
        assert await _project(api, await _claim(api, receipt.receipt_id)) == "quarantined"
        response = await api.client.get(f"{BASE}/{connection_id}/events/{receipt.receipt_id}", headers=login())
        assert response.status_code == 200
        assert (response.json()["status"], response.json()["error_code"]) == ("quarantined", "EVENT_QUARANTINED")
    assert await _ledger_counts(api) == (0, 0)
