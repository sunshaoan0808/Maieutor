"""TASK-01B authorization, request limits and payload minimization."""
from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from uuid import uuid4

import pytest
from sqlalchemy import update
from test_external_connector_api import (  # noqa: F401
    BASE, code, connector_api, create_connection, event_payload, login, receipt_rows,
)
from test_external_connector_migration import (  # noqa: F401
    isolated_database_url, migrated_database, migrated_database_url,
)

from app.config import settings
from app.models.external_connector import ExternalEventInbox
from app.models.oauth import OAuthGrant
from app.routers.external_connectors import MAX_CONNECTOR_BODY_BYTES
from app.services.oauth_service import SCOPE_WRITE, _issue_tokens, authenticate_access_token
from app.services.personal_access_token_service import authenticate_personal_token, create_personal_token
from app.utils.utc import utc_now_db

pytestmark = pytest.mark.asyncio


async def test_account_scoped_connection_and_receipt_routes(connector_api):
    api = connector_api
    alice, bob = login(1), login(2)
    first = await create_connection(api, user_id=1)
    second = await create_connection(api, user_id=2)
    other = await create_connection(api, user_id=2)
    first_url, second_url = f"{BASE}/{first['id']}", f"{BASE}/{second['id']}"
    body = event_payload("same-source-event")
    first_event = await api.client.post(f"{first_url}/events", headers=alice, json=body)
    second_event = await api.client.post(f"{second_url}/events", headers=bob, json=body)
    assert first_event.status_code == second_event.status_code == 202
    first_receipt, second_receipt = first_event.json()["receipt_id"], second_event.json()["receipt_id"]
    assert first_receipt != second_receipt

    assert [item["id"] for item in (await api.client.get(BASE, headers=alice)).json()["connections"]] == [first["id"]]
    for method, path, kwargs in (
        ("GET", first_url, {}),
        ("PATCH", first_url, {"json": {"expected_consent_revision": 1, "display_name": "Foreign rename"}}),
        ("DELETE", first_url, {}),
        ("POST", f"{first_url}/events", {"json": body}),
    ):
        response = await api.client.request(method, path, headers=bob, **kwargs)
        assert response.status_code == 404 and code(response) == "CONNECTOR_NOT_FOUND"
        assert response.headers["Cache-Control"] == "no-store"
    for path in (
        f"{first_url}/events/{first_receipt}",
        f"{second_url}/events/{first_receipt}",
        f"{BASE}/{other['id']}/events/{second_receipt}",
        f"{second_url}/events/{uuid4()}",
    ):
        response = await api.client.get(path, headers=bob)
        assert response.status_code == 404 and code(response) == "RECEIPT_NOT_FOUND"
    hint = await api.client.post(f"{first_url}/events", headers={**bob, "X-Mnemox-User-Id": "1"}, json=body)
    assert hint.status_code == 409 and code(hint) == "SESSION_USER_MISMATCH"
    assert (await api.client.get(first_url, headers=alice)).json()["status"] == "active"
    assert len(await receipt_rows(api)) == 2


async def test_accepts_session_cookie_and_rejects_mcp_credentials_and_foreign_origins(connector_api):
    api = connector_api
    connection = await create_connection(api)
    url = f"{BASE}/{connection['id']}/events"
    now = utc_now_db()
    resource = "https://maieutor.test/mcp"
    async with api.sessions.begin() as session:
        grant = OAuthGrant(
            user_id=1, client_id="https://client.test/application", client_name="Synthetic MCP client",
            scopes=SCOPE_WRITE, resource=resource, lifetime_days=30, created_at=now, last_used_at=now,
        )
        session.add(grant)
        await session.flush()
        tokens = await _issue_tokens(session, grant, SCOPE_WRITE, now, timedelta(hours=1))
        _, pat = await create_personal_token(
            session, user_id=1, name="Synthetic PAT", scopes=(SCOPE_WRITE,), lifetime_days=30,
        )
        oauth = await authenticate_access_token(session, tokens["access_token"], resource=resource)
        personal = await authenticate_personal_token(session, pat)
        assert SCOPE_WRITE in oauth.scopes and SCOPE_WRITE in personal.scopes

    cookie = {"Cookie": f"{settings.AUTH_COOKIE_NAME}={login()['Authorization'].split()[1]}"}
    no_session = await api.client.post(url, json=event_payload())
    assert no_session.status_code == 401 and code(no_session) == "UNAUTHENTICATED"
    assert no_session.headers["WWW-Authenticate"] == "Bearer"
    for token in (tokens["access_token"], pat):
        headers = {"Authorization": f"Bearer {token}"}
        for credentials in (headers, {**cookie, **headers}, {**headers, "x-mnemox-read-only": "1"}):
            response = await api.client.post(url, headers=credentials, json=event_payload())
            assert response.status_code == 401 and code(response) == "UNAUTHENTICATED"
        assert (await api.client.get(BASE, headers=headers)).status_code == 401

    for origin in ("https://untrusted.test", "null"):
        response = await api.client.post(url, headers={**cookie, "Origin": origin}, json=event_payload())
        assert response.status_code == 403 and code(response) == "ORIGIN_NOT_ALLOWED"
    assert await receipt_rows(api) == []
    valid = await api.client.post(url, headers={**cookie, "Origin": "https://maieutor.test"}, json=event_payload())
    assert valid.status_code == 202


async def test_strict_schema_time_size_and_redacted_errors(connector_api):
    api = connector_api
    headers = login()
    for changes in (
        {"user_id": 2}, {"allowed_capabilities": ["behavior:write"]},
        {"source_identity_hash": "external-identity"}, {"provider_type": "chatgpt"},
        {"confirm_focus_ingest": 1}, {"display_name": " "},
    ):
        response = await api.client.post(BASE, headers=headers, json={"display_name": "test", **changes})
        assert response.status_code == 422 and code(response) == "CONNECTOR_INVALID"

    connection = await create_connection(api)
    url = f"{BASE}/{connection['id']}/events"
    body = event_payload()
    now = datetime.now(timezone.utc)
    invalid_changes = (
        {"user_id": 2}, {"connection_id": str(uuid4())}, {"payload_hash": "client-supplied"},
        {"consent_version": 1}, {"scopes": ["mnemox.write"]},
        {"sensitive-input-sentinel": "misplaced-private-value"},
        {"event_kind": "attempt.submitted"}, {"event_kind": "practice.answer"},
        {"schema_version": True}, {"schema_version": 2}, {"schema_version": "1"},
        {"external_event_id": "学" * 257}, {"external_event_id": " "}, {"external_event_id": "a\0b"},
        {"occurred_at": "2026-11-18T09:00:00"}, {"occurred_at": "1700000000"},
        {"occurred_at": "0001-01-01T00:00:00+01:00"},
        {"occurred_at": (now + timedelta(minutes=10)).isoformat()},
        {"occurred_at": (now - timedelta(days=31)).isoformat()},
        {"data": {"duration_seconds": True}}, {"data": {"duration_seconds": 0}},
        {"data": {"duration_seconds": 86_401}}, {"data": {"duration_seconds": "1200"}},
        {"data": {"duration_seconds": 5, "score": 1, "concept_id": 1, "mastery": 1}},
        {"data": {"duration_seconds": 5, "source_object_id": "/private/notes"}},
    )
    for changes in invalid_changes:
        response = await api.client.post(url, headers=headers, json={**body, **changes})
        assert response.status_code == 422 and code(response) == "EVENT_INVALID", (changes, response.text)
        assert "sensitive-input-sentinel" not in response.text and "misplaced-private-value" not in response.text
    response = await api.client.post(url, headers=headers, json=[body])
    assert response.status_code == 422
    response = await api.client.post(url, headers={**headers, "Content-Type": "text/plain"}, content=json.dumps(body))
    assert response.status_code == 422 and code(response) == "EVENT_INVALID"

    json_headers = {**headers, "Content-Type": "application/json"}
    response = await api.client.post(url, headers=json_headers, content=b" " * (MAX_CONNECTOR_BODY_BYTES + 1))
    assert response.status_code == 413 and code(response) == "PAYLOAD_TOO_LARGE"

    async def chunks():
        yield b" " * (MAX_CONNECTOR_BODY_BYTES // 2)
        yield b" " * (MAX_CONNECTOR_BODY_BYTES // 2 + 1)

    response = await api.client.post(url, headers=json_headers, content=chunks())
    assert response.status_code == 413 and code(response) == "PAYLOAD_TOO_LARGE"
    assert await receipt_rows(api) == []
    response = await api.client.post(url, headers=headers, json=event_payload("学" * 256))
    assert response.status_code == 202
    (row,) = await receipt_rows(api)
    assert len(row.external_event_id) == 256


async def test_minimal_receipt_does_not_expose_storage_or_internal_error(connector_api):
    api = connector_api
    connection = await create_connection(api)
    url = f"{BASE}/{connection['id']}/events"
    created = await api.client.post(url, headers=login(), json=event_payload())
    receipt_id = created.json()["receipt_id"]
    async with api.sessions.begin() as session:
        await session.execute(update(ExternalEventInbox).where(ExternalEventInbox.id == receipt_id).values(
            status="failed", last_error_code="private database exception",
            lease_token="private-lease", payload_ref="private-storage-reference",
        ))
    response = await api.client.get(f"{url}/{receipt_id}", headers=login())
    assert response.status_code == 200
    assert response.json()["status"] == "failed"
    assert response.json()["error_code"] == "EVENT_PROCESSING_FAILED"
    for private in ("private database exception", "private-lease", "private-storage-reference", "pomodoro:23"):
        assert private not in response.text
