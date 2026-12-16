"""OAuth for the MCP endpoint over real HTTP: discovery, consent, tokens, scopes and per-user isolation.

The app under test is the production wiring (mount_oauth + mount_mcp) on a temp SQLite file. Client
metadata documents come from a mock transport; nothing reaches the network.
"""
import base64
import contextlib
import hashlib
import json
import logging
import secrets
import tempfile
import unittest
from datetime import timedelta
from pathlib import Path
from types import SimpleNamespace
from urllib.parse import parse_qs, urlsplit

import httpx
import httpx2
from fastapi import FastAPI
from mcp import ClientSession
from mcp.client.auth import OAuthClientProvider
from mcp.client.auth.oauth2 import AuthorizationCodeResult
from mcp.client.streamable_http import streamable_http_client
from mcp.shared.auth import OAuthClientMetadata
from sqlalchemy import select, text, update
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

import app.models  # noqa: F401 - register all mapped tables
from app.auth import create_access_token
from app.database import Base, get_db
from app.mcp.oauth import mount_oauth
from app.mcp.oauth_clients import ClientResolver
from app.mcp.server import audit_log, mcp_lifespan, mount_mcp
from app.models.external_chat import ExternalChatSession
from app.models.oauth import OAuthAuthorization, OAuthGrant, OAuthToken
from app.models.user import User
from app.services.background_runner import chat_turn_enrichment_runner
from app.utils.utc import utc_now_db

ORIGIN = "https://mnemox.test"
MCP_URL = ORIGIN + "/api/mcp"
RESOURCE_METADATA = ORIGIN + "/.well-known/oauth-protected-resource/api/mcp"
CLIENT_ID = "https://client.test/oauth/client.json"
REDIRECT = "https://client.test/callback"
CHATGPT_ID = "https://chatgpt.com/oauth/client.json"
CHATGPT_REDIRECT = "https://chatgpt.com/connector_platform_oauth_redirect"
# ChatGPT's published client document as fetched on 2026-10-04.
CHATGPT_DOCUMENT = {
    "client_id": CHATGPT_ID, "client_uri": "https://chatgpt.com/", "redirect_uris": [CHATGPT_REDIRECT],
    "token_endpoint_auth_method": "private_key_jwt", "token_endpoint_auth_methods_supported": ["none", "private_key_jwt"],
    "grant_types": ["authorization_code", "refresh_token"], "response_types": ["code"], "client_name": "ChatGPT",
    "logo_uri": "https://persistent.oaistatic.com/sonic/misc/openai-logo.png", "token_endpoint_auth_signing_alg": "RS256",
    "jwks_uri": "https://chatgpt.com/oauth/jwks.json",
}
DOCUMENTS = {
    CLIENT_ID: {"client_id": CLIENT_ID, "client_name": "Test Client", "redirect_uris": [REDIRECT]},
    CHATGPT_ID: CHATGPT_DOCUMENT,
    "https://client.test/oauth/wrong.json": {"client_id": "https://other.test/x.json", "redirect_uris": [REDIRECT]},
}
MCP_HEADERS = {"Accept": "application/json, text/event-stream", "Content-Type": "application/json"}
BOTH_SCOPES = "mnemox.read mnemox.sync"


class _Config(SimpleNamespace):
    def validate_mcp_settings(self):
        return self


def make_config(**overrides):
    values = dict(
        MCP_ENABLED=True, MCP_DEV_NO_AUTH=False, MCP_DEV_USER_ID=None, MCP_MAX_REQUEST_BYTES=524288,
        MCP_ALLOWED_HOSTS=["localhost", "127.0.0.1"], MCP_ALLOWED_ORIGINS=["http://localhost:*"],
        PUBLIC_BASE_URL=ORIGIN, MCP_OAUTH_ALLOWED_CLIENTS=[CLIENT_ID, "https://client.test/oauth/wrong.json",
                                                          "https://client.test/oauth/missing.json", CHATGPT_ID],
        MCP_OAUTH_ACCESS_TOKEN_MINUTES=60,
    )
    values.update(overrides)
    return _Config(**values)


def document_transport(fetched: list):
    def handle(request: httpx.Request) -> httpx.Response:
        fetched.append(str(request.url))
        document = DOCUMENTS.get(str(request.url))
        if document is None:
            return httpx.Response(404)
        return httpx.Response(200, json=document, headers={"Cache-Control": "max-age=600"})
    return httpx.MockTransport(handle)


def pkce():
    verifier = secrets.token_urlsafe(48)
    return verifier, base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).decode().rstrip("=")


def query_of(url: str) -> dict:
    return {key: values[0] for key, values in parse_qs(urlsplit(url).query).items()}


def turns(*pairs):
    return {"turns": [{"user": user, "assistant": assistant} for user, assistant in pairs]}


class _Capture(logging.Handler):
    def __init__(self):
        super().__init__()
        self.lines = []

    def emit(self, record):
        self.lines.append(record.getMessage())


class OAuthCase(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.engine = create_async_engine(f"sqlite+aiosqlite:///{Path(self.tmp.name) / 'oauth.sqlite3'}", future=True)
        self.sessions = async_sessionmaker(self.engine, expire_on_commit=False)
        async with self.engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
        async with self.sessions.begin() as db:
            db.add_all([
                User(id=1, username="alice", email="alice@example.com", hashed_password="x", is_active=True),
                User(id=2, username="bob", email="bob@example.com", hashed_password="x", is_active=True),
            ])
        self.fetched = []
        self.config = make_config()
        self.app = self.build_app(self.config)
        self.captured = _Capture()
        audit_log.addHandler(self.captured)
        self.addCleanup(audit_log.removeHandler, self.captured)

    def build_app(self, config):
        app = FastAPI()
        resolver = ClientResolver(config.MCP_OAUTH_ALLOWED_CLIENTS, transport=document_transport(self.fetched))
        mount_oauth(app, config, resolver=resolver)
        mount_mcp(app, config, self.sessions)
        sessions = self.sessions

        async def override_get_db():
            async with sessions() as session:
                try:
                    yield session
                    await session.commit()
                except Exception:
                    await session.rollback()
                    raise

        app.dependency_overrides[get_db] = override_get_db
        return app

    async def asyncTearDown(self):
        await chat_turn_enrichment_runner.drain(10)
        await self.engine.dispose()
        self.tmp.cleanup()

    @contextlib.asynccontextmanager
    async def http(self, app=None):
        app = app or self.app
        async with mcp_lifespan(app, self.config, self.sessions):
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url=ORIGIN) as client:
                yield client

    @staticmethod
    def login(user_id):
        return {"Authorization": "Bearer " + create_access_token(data={"sub": str(user_id), "token_version": 0})}

    async def authorize(self, http, **overrides):
        verifier, challenge = pkce()
        params = {"response_type": "code", "client_id": CLIENT_ID, "redirect_uri": REDIRECT, "code_challenge": challenge,
                  "code_challenge_method": "S256", "state": "state-" + secrets.token_hex(4), "resource": MCP_URL}
        params.update(overrides)
        params = {key: value for key, value in params.items() if value is not None}
        return await http.get("/api/oauth/authorize", params=params), params, verifier

    async def approve(self, http, *, user_id=1, lifetime_days=30, **overrides):
        response, params, verifier = await self.authorize(http, **overrides)
        self.assertEqual(response.status_code, 302, response.text)
        location = response.headers["location"]
        self.assertTrue(location.startswith("/oauth/consent?request="), location)
        decision = await http.post(f"/api/oauth/requests/{query_of(location)['request']}/decision",
                                   json={"approve": True, "lifetime_days": lifetime_days}, headers=self.login(user_id))
        self.assertEqual(decision.status_code, 200, decision.text)
        back = query_of(decision.json()["redirect_to"])
        self.assertEqual((back["state"], back["iss"]), (params["state"], ORIGIN))
        return back["code"], params, verifier

    async def exchange(self, http, auth_code, params, verifier, **overrides):
        form = {"grant_type": "authorization_code", "code": auth_code, "client_id": params["client_id"],
                "redirect_uri": params["redirect_uri"], "code_verifier": verifier, "resource": MCP_URL}
        form.update(overrides)
        return await http.post("/api/oauth/token", data={k: v for k, v in form.items() if v is not None})

    async def link(self, http, *, user_id=1, lifetime_days=30, **overrides):
        code, params, verifier = await self.approve(http, user_id=user_id, lifetime_days=lifetime_days, **overrides)
        response = await self.exchange(http, code, params, verifier)
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()

    async def refresh(self, http, refresh_token, client_id=CLIENT_ID, **extra):
        return await http.post("/api/oauth/token", data={
            "grant_type": "refresh_token", "refresh_token": refresh_token, "client_id": client_id, **extra,
        })

    async def call(self, http, token, name, arguments, session="chat-1"):
        params = {"name": name, "arguments": arguments, "_meta": {"openai/session": session}}
        return await http.post("/api/mcp", headers={**MCP_HEADERS, "Authorization": f"Bearer {token}"},
                               json={"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": params})

    async def tool(self, http, token, name, arguments, session="chat-1"):
        response = await self.call(http, token, name, arguments, session)
        self.assertEqual(response.status_code, 200, response.text)
        result = response.json()["result"]
        payload = result["content"][0]["text"]
        return result, (payload if result["isError"] else json.loads(payload))

    async def expire(self, model, **where):
        async with self.sessions.begin() as db:
            await db.execute(update(model).filter_by(**where).values(expires_at=utc_now_db() - timedelta(seconds=1)))


class DiscoveryTests(OAuthCase):
    async def test_an_unauthenticated_call_points_chatgpt_at_the_resource_metadata(self):
        async with self.http() as http:
            anonymous = await http.post("/api/mcp", headers=MCP_HEADERS, json={"jsonrpc": "2.0", "id": 1, "method": "tools/list"})
            forged = await self.call(http, "mnx_at_" + "x" * 43, "get_learning_state", {})
        self.assertEqual(anonymous.status_code, 401)
        challenge = anonymous.headers["www-authenticate"]
        self.assertTrue(challenge.startswith("Bearer "))
        self.assertIn(f'resource_metadata="{RESOURCE_METADATA}"', challenge)
        self.assertIn(f'scope="{BOTH_SCOPES} mnemox.write"', challenge)
        self.assertNotIn("error=", challenge)
        self.assertEqual(forged.status_code, 401)
        self.assertIn('error="invalid_token"', forged.headers["www-authenticate"])

    async def test_the_metadata_documents_advertise_what_chatgpt_requires(self):
        async with self.http() as http:
            resource = (await http.get("/.well-known/oauth-protected-resource/api/mcp")).json()
            root = (await http.get("/.well-known/oauth-protected-resource")).json()
            server = (await http.get("/.well-known/oauth-authorization-server")).json()
        self.assertEqual(resource, root)
        self.assertEqual(resource["resource"], MCP_URL)
        self.assertEqual(resource["authorization_servers"], [ORIGIN])
        self.assertEqual(resource["scopes_supported"], [*BOTH_SCOPES.split(), "mnemox.write"])
        self.assertEqual(server["issuer"], ORIGIN)
        self.assertEqual(server["code_challenge_methods_supported"], ["S256"])
        self.assertEqual(server["token_endpoint_auth_methods_supported"], ["none"])
        self.assertIs(server["authorization_response_iss_parameter_supported"], True)
        self.assertIs(server["client_id_metadata_document_supported"], True)
        self.assertNotIn("registration_endpoint", server)
        for key, path in (("authorization_endpoint", "/api/oauth/authorize"), ("token_endpoint", "/api/oauth/token"),
                          ("revocation_endpoint", "/api/oauth/revoke")):
            self.assertEqual(server[key], ORIGIN + path)

    async def test_tools_advertise_the_scope_they_need(self):
        async with self.http() as http:
            tokens = await self.link(http)
            listed = await http.post("/api/mcp", headers={**MCP_HEADERS, "Authorization": f"Bearer {tokens['access_token']}"},
                                     json={"jsonrpc": "2.0", "id": 1, "method": "tools/list"})
        schemes = {tool["name"]: tool["_meta"]["securitySchemes"] for tool in listed.json()["result"]["tools"]}
        self.assertEqual(schemes, {
            "search_context": [{"type": "oauth2", "scopes": ["mnemox.read"]}],
            "get_learning_state": [{"type": "oauth2", "scopes": ["mnemox.read"]}],
            "get_learning_session_context": [{"type": "oauth2", "scopes": ["mnemox.read"]}],
            "get_learning_handoff": [{"type": "oauth2", "scopes": ["mnemox.read"]}],
            "save_learning_handoff": [{"type": "oauth2", "scopes": ["mnemox.write"]}],
            "get_today_brief": [{"type": "oauth2", "scopes": ["mnemox.read"]}],
            "get_due_reviews": [{"type": "oauth2", "scopes": ["mnemox.read"]}],
            "sync_conversation": [{"type": "oauth2", "scopes": ["mnemox.sync"]}],
            "get_anki_cards": [{"type": "oauth2", "scopes": ["mnemox.read"]}],
            "get_learning_roadmaps": [{"type": "oauth2", "scopes": ["mnemox.read"]}],
            "create_anki_cards": [{"type": "oauth2", "scopes": ["mnemox.write"]}],
            "create_wrong_questions": [{"type": "oauth2", "scopes": ["mnemox.write"]}],
            "import_learning_roadmap": [{"type": "oauth2", "scopes": ["mnemox.write"]}],
            "list_materials": [{"type": "oauth2", "scopes": ["mnemox.read"]}],
            "search_materials": [{"type": "oauth2", "scopes": ["mnemox.read"]}],
            "get_material_excerpts": [{"type": "oauth2", "scopes": ["mnemox.read"]}],
            "create_excerpt": [{"type": "oauth2", "scopes": ["mnemox.write"]}],
            "get_reading_state": [{"type": "oauth2", "scopes": ["mnemox.read"]}],
        })

    async def test_without_a_public_base_url_oauth_is_simply_absent(self):
        app = self.build_app(make_config(PUBLIC_BASE_URL=""))
        self.assertFalse(hasattr(app.state, "oauth"))
        async with self.http(app) as http:
            self.assertEqual((await http.get("/.well-known/oauth-authorization-server")).status_code, 404)
            self.assertEqual((await http.get("/api/oauth/authorize")).status_code, 404)
            anonymous = await http.post("/api/mcp", headers=MCP_HEADERS, json={"jsonrpc": "2.0", "id": 1, "method": "tools/list"})
        self.assertEqual((anonymous.status_code, anonymous.headers["www-authenticate"]), (401, "Bearer"))


class SdkClientTests(OAuthCase):
    async def test_the_official_mcp_client_discovers_links_calls_tools_and_refreshes(self):
        browser = httpx.AsyncClient(transport=httpx.ASGITransport(app=self.app), base_url=ORIGIN)
        callback = {}

        async def redirect_handler(url: str):
            # The person's browser: open the authorize URL, log in, press "allow".
            authorize = await browser.get(url)
            self.assertEqual(authorize.status_code, 302, authorize.text)
            request_id = query_of(authorize.headers["location"])["request"]
            consent = await browser.get(f"/api/oauth/requests/{request_id}", headers=self.login(1))
            self.assertEqual(consent.json()["client"]["name"], "Test Client")
            decision = await browser.post(f"/api/oauth/requests/{request_id}/decision", json={"approve": True},
                                          headers=self.login(1))
            back = query_of(decision.json()["redirect_to"])
            callback.update(code=back["code"], state=back["state"], iss=back.get("iss"))

        async def callback_handler():
            return AuthorizationCodeResult(**callback)

        class Storage:
            tokens = client_info = None

            async def get_tokens(self):
                return self.tokens

            async def set_tokens(self, tokens):
                self.tokens = tokens

            async def get_client_info(self):
                return self.client_info

            async def set_client_info(self, info):
                self.client_info = info

        provider = OAuthClientProvider(
            server_url=MCP_URL,
            client_metadata=OAuthClientMetadata(
                redirect_uris=[REDIRECT], grant_types=["authorization_code", "refresh_token"],
                response_types=["code"], token_endpoint_auth_method="none", client_name="SDK test client",
            ),
            storage=Storage(), redirect_handler=redirect_handler, callback_handler=callback_handler,
            client_metadata_url=CLIENT_ID,
        )
        async with mcp_lifespan(self.app, self.config, self.sessions), browser:
            async with httpx2.AsyncClient(transport=httpx2.ASGITransport(app=self.app), auth=provider, timeout=30) as http:
                async with streamable_http_client(MCP_URL, http_client=http, terminate_on_close=False) as (read, write):
                    async with ClientSession(read, write) as session:
                        await session.initialize()
                        listed = await session.list_tools()
                        synced = await session.call_tool(
                            "sync_conversation", turns(("What is a covalent bond?", "Atoms share electrons.")),
                            meta={"openai/session": "sdk-chat"},
                        )
                        provider.context.token_expiry_time = 1  # long past (0 means "no expiry"): refresh first
                        state = await session.call_tool("get_learning_state", {}, meta={"openai/session": "sdk-chat"})

        self.assertEqual({tool.name for tool in listed.tools}, {"search_context", "get_learning_state", "get_learning_session_context", "get_today_brief", "get_due_reviews", "sync_conversation", "get_anki_cards", "create_anki_cards", "create_wrong_questions", "get_learning_roadmaps", "import_learning_roadmap", "get_learning_handoff", "save_learning_handoff", "list_materials", "search_materials", "get_material_excerpts", "create_excerpt", "get_reading_state"})
        self.assertFalse(synced.is_error, synced)
        self.assertFalse(state.is_error, state)
        self.assertEqual(json.loads(state.content[0].text)["conversation_sync"]["stored_turns"], 1)
        self.assertEqual(self.fetched, [CLIENT_ID])  # the client document was fetched once
        async with self.sessions() as db:
            grant = (await db.scalars(select(OAuthGrant))).one()
            tokens = (await db.scalars(select(OAuthToken).order_by(OAuthToken.id))).all()
            chats = (await db.scalars(select(ExternalChatSession))).all()
        self.assertEqual((grant.user_id, grant.client_id, grant.scopes, grant.resource),
                         (1, CLIENT_ID, BOTH_SCOPES + " mnemox.write", MCP_URL))
        self.assertEqual([(t.kind, t.used_at is not None) for t in tokens],
                         [("access", False), ("refresh", True), ("access", False), ("refresh", False)])
        self.assertEqual([(chat.user_id, chat.external_session_id) for chat in chats], [(1, "sdk-chat")])


class AuthorizeTests(OAuthCase):
    async def test_clients_that_cannot_be_trusted_get_an_error_page_not_a_redirect(self):
        async with self.http() as http:
            for client_id, error in (
                ("https://evil.test/oauth/client.json", "unauthorized_client"),
                ("https://client.test/oauth/wrong.json", "unauthorized_client"),
                ("https://client.test/oauth/missing.json", "temporarily_unavailable"),
                (None, "invalid_request"),
            ):
                with self.subTest(client_id=client_id):
                    response, _, _ = await self.authorize(http, client_id=client_id)
                    self.assertEqual(response.status_code, 400)
                    self.assertNotIn("location", response.headers)
                    self.assertEqual(response.json()["error"], error)
            response, _, _ = await self.authorize(http, redirect_uri="https://evil.test/steal")
            self.assertEqual((response.status_code, response.json()["error"]), (400, "invalid_request"))
            self.assertNotIn("location", response.headers)
        self.assertNotIn("https://evil.test/oauth/client.json", self.fetched)

    async def test_protocol_errors_go_back_to_the_client_with_state_and_iss(self):
        async with self.http() as http:
            for overrides, error in (
                ({"code_challenge_method": None}, "invalid_request"),
                ({"code_challenge_method": "plain"}, "invalid_request"),
                ({"code_challenge": "short"}, "invalid_request"),
                ({"response_type": "token"}, "unsupported_response_type"),
                ({"resource": "https://other.test/api/mcp"}, "invalid_target"),
                ({"scope": "openid profile"}, "invalid_scope"),
            ):
                with self.subTest(overrides=overrides):
                    response, params, _ = await self.authorize(http, **overrides)
                    self.assertEqual(response.status_code, 302)
                    location = response.headers["location"]
                    self.assertTrue(location.startswith(REDIRECT + "?"), location)
                    back = query_of(location)
                    self.assertEqual((back["error"], back["state"], back["iss"]), (error, params["state"], ORIGIN))
                    self.assertNotIn("code", back)
            response = await http.get("/api/oauth/authorize", params=[("client_id", CLIENT_ID), ("client_id", CLIENT_ID)])
            self.assertEqual((response.status_code, response.json()["error"]), (400, "invalid_request"))
        async with self.sessions() as db:
            self.assertEqual((await db.scalars(select(OAuthAuthorization))).all(), [])

    async def test_unknown_scope_names_are_ignored_and_no_scope_means_both(self):
        async with self.http() as http:
            narrow = await self.link(http, scope="offline_access mnemox.read")
            full = await self.link(http, scope=None)
        self.assertEqual(narrow["scope"], "mnemox.read")
        self.assertEqual(full["scope"], BOTH_SCOPES)

    async def test_chatgpts_real_client_document_and_redirect_are_accepted(self):
        async with self.http() as http:
            response, params, _ = await self.authorize(http, client_id=CHATGPT_ID, redirect_uri=CHATGPT_REDIRECT)
            self.assertEqual(response.status_code, 302)
            request_id = query_of(response.headers["location"])["request"]
            consent = (await http.get(f"/api/oauth/requests/{request_id}", headers=self.login(1))).json()
        self.assertEqual((consent["client"]["name"], consent["client"]["host"], consent["redirect_host"]),
                         ("ChatGPT", "chatgpt.com", "chatgpt.com"))


class ConsentTests(OAuthCase):
    async def test_the_consent_api_needs_a_login_and_says_who_asks_for_what(self):
        async with self.http() as http:
            response, _, _ = await self.authorize(http)
            request_id = query_of(response.headers["location"])["request"]
            anonymous = await http.get(f"/api/oauth/requests/{request_id}")
            details = await http.get(f"/api/oauth/requests/{request_id}", headers=self.login(2))
        self.assertEqual(anonymous.status_code, 401)
        body = details.json()
        self.assertEqual(body["client"], {"id": CLIENT_ID, "name": "Test Client", "host": "client.test"})
        self.assertEqual(body["redirect_host"], "client.test")
        self.assertEqual(body["account"], {"id": 2, "username": "bob"})
        self.assertEqual([scope["scope"] for scope in body["scopes"]], BOTH_SCOPES.split())
        self.assertTrue(all(scope["description"] for scope in body["scopes"]))
        self.assertEqual((body["lifetime_days_options"], body["default_lifetime_days"]), ([7, 30, 90], 30))
        self.assertEqual(details.headers["cache-control"], "no-store")

    async def test_a_request_is_decided_once_and_a_refusal_carries_no_code(self):
        async with self.http() as http:
            response, params, _ = await self.authorize(http)
            request_id = query_of(response.headers["location"])["request"]
            refused = await http.post(f"/api/oauth/requests/{request_id}/decision", json={"approve": False},
                                      headers=self.login(1))
            again = await http.post(f"/api/oauth/requests/{request_id}/decision", json={"approve": True},
                                    headers=self.login(1))
            gone = await http.get(f"/api/oauth/requests/{request_id}", headers=self.login(1))
        back = query_of(refused.json()["redirect_to"])
        self.assertEqual((back["error"], back["state"], back["iss"]), ("access_denied", params["state"], ORIGIN))
        self.assertNotIn("code", back)
        self.assertEqual((again.status_code, gone.status_code), (404, 404))

    async def test_only_the_browser_that_opened_the_link_can_see_or_approve_it(self):
        async with self.http() as http:
            response, _, _ = await self.authorize(http)
            cookie = response.headers["set-cookie"]
            for attribute in ("mnemox_oauth_binding=", "HttpOnly", "Secure", "SameSite=lax", "Path=/api/oauth",
                              "Max-Age=600"):
                self.assertIn(attribute.lower(), cookie.lower())
            request_id = query_of(response.headers["location"])["request"]
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app=self.app), base_url=ORIGIN) as other:
                await self.authorize(other)  # the other browser holds a valid binding of its own
                self.assertTrue(other.cookies.get("mnemox_oauth_binding"))
                peek = await other.get(f"/api/oauth/requests/{request_id}", headers=self.login(2))
                steal = await other.post(f"/api/oauth/requests/{request_id}/decision", json={"approve": True},
                                         headers=self.login(2))
            mine = await http.post(f"/api/oauth/requests/{request_id}/decision", json={"approve": True},
                                   headers=self.login(1))
        self.assertEqual((peek.status_code, steal.status_code, mine.status_code), (404, 404, 200))
        async with self.sessions() as db:
            approved = (await db.scalars(select(OAuthAuthorization).where(OAuthAuthorization.status == "approved"))).one()
        self.assertEqual(approved.user_id, 1)

    async def test_an_expired_request_cannot_be_approved(self):
        async with self.http() as http:
            response, _, _ = await self.authorize(http)
            request_id = query_of(response.headers["location"])["request"]
            await self.expire(OAuthAuthorization, status="pending")
            decision = await http.post(f"/api/oauth/requests/{request_id}/decision", json={"approve": True},
                                       headers=self.login(1))
        self.assertEqual(decision.status_code, 404)

    async def test_only_the_offered_connection_lifetimes_are_accepted(self):
        async with self.http() as http:
            response, _, _ = await self.authorize(http)
            request_id = query_of(response.headers["location"])["request"]
            for body in ({"approve": True, "lifetime_days": 45}, {"approve": True, "user_id": 2}, {}):
                with self.subTest(body=body):
                    rejected = await http.post(f"/api/oauth/requests/{request_id}/decision", json=body,
                                               headers=self.login(1))
                    self.assertEqual(rejected.status_code, 422)
            tokens = await self.link(http, lifetime_days=90)
        async with self.sessions() as db:
            grant = (await db.scalars(select(OAuthGrant))).one()
            refresh = await db.scalar(select(OAuthToken).where(OAuthToken.kind == "refresh"))
        self.assertEqual(grant.lifetime_days, 90)
        self.assertEqual((refresh.expires_at - refresh.created_at).days, 90)
        self.assertEqual(tokens["expires_in"], 3600)


class TokenTests(OAuthCase):
    async def test_the_code_exchange_checks_client_redirect_pkce_and_resource(self):
        async with self.http() as http:
            code, params, verifier = await self.approve(http)
            for overrides, status, error in (
                ({"code_verifier": pkce()[0]}, 400, "invalid_grant"),
                ({"redirect_uri": "https://client.test/other"}, 400, "invalid_grant"),
                ({"client_id": CHATGPT_ID}, 400, "invalid_grant"),
                ({"client_id": "https://evil.test/oauth/client.json"}, 401, "invalid_client"),
                ({"resource": "https://other.test/api/mcp"}, 400, "invalid_target"),
                ({"code": "mnx_ac_unknown"}, 400, "invalid_grant"),
                ({"grant_type": "password"}, 400, "unsupported_grant_type"),
            ):
                with self.subTest(overrides=overrides):
                    response = await self.exchange(http, code, params, verifier, **overrides)
                    self.assertEqual((response.status_code, response.json()["error"]), (status, error))
                    self.assertEqual(response.headers["cache-control"], "no-store")
            accepted = await self.exchange(http, code, params, verifier)  # failed attempts did not burn the code
        self.assertEqual(accepted.status_code, 200, accepted.text)
        self.assertEqual(set(accepted.json()), {"access_token", "token_type", "expires_in", "refresh_token", "scope"})

    async def test_a_replayed_code_revokes_the_connection_it_created(self):
        async with self.http() as http:
            code, params, verifier = await self.approve(http)
            first = (await self.exchange(http, code, params, verifier)).json()
            replay = await self.exchange(http, code, params, verifier)
            after = await self.call(http, first["access_token"], "get_learning_state", {})
        self.assertEqual(replay.json()["error"], "invalid_grant")
        self.assertEqual(after.status_code, 401)

    async def test_an_expired_code_is_refused(self):
        async with self.http() as http:
            code, params, verifier = await self.approve(http)
            await self.expire(OAuthAuthorization, status="approved")
            response = await self.exchange(http, code, params, verifier)
        self.assertEqual(response.json()["error"], "invalid_grant")

    async def test_refresh_rotates_and_a_reused_refresh_token_ends_the_connection(self):
        async with self.http() as http:
            first = await self.link(http)
            rotated = await self.refresh(http, first["refresh_token"])
            self.assertEqual(rotated.status_code, 200, rotated.text)
            second = rotated.json()
            self.assertNotEqual(second["refresh_token"], first["refresh_token"])
            self.assertEqual((await self.call(http, second["access_token"], "get_learning_state", {})).status_code, 200)
            reused = await self.refresh(http, first["refresh_token"])
            self.assertEqual(reused.json()["error"], "invalid_grant")
            self.assertEqual((await self.call(http, second["access_token"], "get_learning_state", {})).status_code, 401)
            self.assertEqual((await self.refresh(http, second["refresh_token"])).json()["error"], "invalid_grant")
        async with self.sessions() as db:
            grant = (await db.scalars(select(OAuthGrant))).one()
        self.assertEqual(grant.revoked_reason, "refresh_reuse")

    async def test_a_connection_left_unused_past_its_lifetime_must_be_linked_again(self):
        async with self.http() as http:
            tokens = await self.link(http, lifetime_days=7)
            await self.expire(OAuthToken, kind="refresh")
            lapsed = await self.refresh(http, tokens["refresh_token"])
            listed = (await http.get("/api/oauth/grants", headers=self.login(1))).json()["grants"]
        self.assertEqual(lapsed.json()["error"], "invalid_grant")
        self.assertIn("link Maieutor again", lapsed.json()["error_description"])
        self.assertEqual(listed, [])

    async def test_a_refresh_can_narrow_scopes_but_never_widen_them(self):
        async with self.http() as http:
            narrow = await self.link(http, scope="mnemox.read")
            widened = await self.refresh(http, narrow["refresh_token"], scope=BOTH_SCOPES)
            full = await self.link(http)
            narrowed = await self.refresh(http, full["refresh_token"], scope="mnemox.read")
            result, payload = await self.tool(http, narrowed.json()["access_token"], "sync_conversation",
                                              turns(("q", "a")))
        self.assertEqual(widened.json()["error"], "invalid_scope")
        self.assertEqual(narrowed.json()["scope"], "mnemox.read")
        self.assertTrue(result["isError"])

    async def test_other_clients_cannot_use_or_revoke_a_connection(self):
        async with self.http() as http:
            tokens = await self.link(http)
            stolen = await self.refresh(http, tokens["refresh_token"], client_id=CHATGPT_ID)
            foreign = await http.post("/api/oauth/revoke", data={"token": tokens["refresh_token"], "client_id": CHATGPT_ID})
            still = await self.call(http, tokens["access_token"], "get_learning_state", {})
        self.assertEqual(stolen.json()["error"], "invalid_grant")
        self.assertEqual((foreign.status_code, still.status_code), (200, 200))

    async def test_revocation_ends_the_whole_connection_and_unknown_tokens_are_fine(self):
        async with self.http() as http:
            tokens = await self.link(http)
            unknown = await http.post("/api/oauth/revoke", data={"token": "nonsense", "client_id": CLIENT_ID})
            revoked = await http.post("/api/oauth/revoke", data={"token": tokens["refresh_token"], "client_id": CLIENT_ID})
            call = await self.call(http, tokens["access_token"], "get_learning_state", {})
        self.assertEqual((unknown.status_code, revoked.status_code, call.status_code), (200, 200, 401))

    async def test_only_hashes_of_tokens_and_codes_are_stored(self):
        async with self.http() as http:
            code, params, verifier = await self.approve(http)
            tokens = (await self.exchange(http, code, params, verifier)).json()
            rotated = (await self.refresh(http, tokens["refresh_token"])).json()
            binding = http.cookies.get("mnemox_oauth_binding")
        self.assertTrue(binding)
        secrets_issued = [code, tokens["access_token"], tokens["refresh_token"], rotated["access_token"],
                          rotated["refresh_token"], binding]
        async with self.engine.connect() as conn:
            stored = []
            for table in ("oauth_authorizations", "oauth_grants", "oauth_tokens"):
                stored += [str(value) for row in (await conn.execute(text(f"SELECT * FROM {table}"))).all() for value in row]
        dump = "\n".join(stored)
        for secret in secrets_issued:
            self.assertNotIn(secret, dump)
            # Random OAuth codes/bindings can contain underscores near the end.
            # A one-character tail will inevitably occur in ordinary DB text;
            # only test a sufficiently long secret fragment to avoid false alarms.
            tail = secret.split("_", 2)[-1]
            if len(tail) >= 12:
                self.assertNotIn(tail, dump)
        self.assertIn(hashlib.sha256(tokens["access_token"].encode()).hexdigest(), dump)


class McpAccessTests(OAuthCase):
    async def test_an_access_token_works_until_it_expires_and_the_401_says_why(self):
        async with self.http() as http:
            tokens = await self.link(http)
            result, payload = await self.tool(http, tokens["access_token"], "get_learning_state", {})
            await self.expire(OAuthToken, kind="access")
            expired = await self.call(http, tokens["access_token"], "get_learning_state", {})
        self.assertFalse(result["isError"])
        self.assertIn("conversation_sync", payload)
        self.assertEqual(expired.status_code, 401)
        self.assertIn('error="invalid_token"', expired.headers["www-authenticate"])

    async def test_a_connection_marked_revoked_refuses_tokens_that_were_not_revoked_one_by_one(self):
        async with self.http() as http:
            tokens = await self.link(http)
            async with self.sessions.begin() as db:
                await db.execute(update(OAuthGrant).values(revoked_at=utc_now_db(), revoked_reason="user"))
            refused = await self.call(http, tokens["access_token"], "get_learning_state", {})
            refresh = await self.refresh(http, tokens["refresh_token"])
        self.assertEqual((refused.status_code, refresh.json()["error"]), (401, "invalid_grant"))

    async def test_a_deactivated_account_or_a_disconnected_app_is_refused(self):
        async with self.http() as http:
            alice = await self.link(http, user_id=1)
            bob = await self.link(http, user_id=2)
            async with self.sessions.begin() as db:
                await db.execute(update(User).where(User.id == 2).values(is_active=False))
            refused = await self.call(http, bob["access_token"], "get_learning_state", {})
            refresh = await self.refresh(http, bob["refresh_token"])
            grant_id = (await http.get("/api/oauth/grants", headers=self.login(1))).json()["grants"][0]["id"]
            await http.delete(f"/api/oauth/grants/{grant_id}", headers=self.login(1))
            disconnected = await self.call(http, alice["access_token"], "get_learning_state", {})
        self.assertEqual((refused.status_code, refresh.json()["error"]), (401, "invalid_grant"))
        self.assertEqual(disconnected.status_code, 401)

    async def test_a_token_stops_working_once_mnemox_moves_to_another_address(self):
        async with self.http() as http:
            tokens = await self.link(http)
        moved = self.build_app(make_config(PUBLIC_BASE_URL="https://moved.test"))
        async with mcp_lifespan(moved, self.config, self.sessions):
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app=moved), base_url="https://moved.test") as http:
                response = await http.post("/api/mcp", headers={**MCP_HEADERS, "Authorization": f"Bearer {tokens['access_token']}"},
                                           json={"jsonrpc": "2.0", "id": 1, "method": "tools/list"})
        self.assertEqual(response.status_code, 401)
        self.assertIn('resource_metadata="https://moved.test/.well-known/oauth-protected-resource/api/mcp"',
                      response.headers["www-authenticate"])

    async def test_a_missing_scope_returns_a_reconnect_hint_instead_of_running_the_tool(self):
        async with self.http() as http:
            tokens = await self.link(http, scope="mnemox.read")
            denied, text_ = await self.tool(http, tokens["access_token"], "sync_conversation", turns(("q", "a")))
            allowed, _ = await self.tool(http, tokens["access_token"], "get_learning_state", {})
        self.assertTrue(denied["isError"])
        hint = denied["_meta"]["mcp/www_authenticate"][0]
        self.assertTrue(hint.startswith("Bearer "))
        for part in ('error="insufficient_scope"', f'resource_metadata="{RESOURCE_METADATA}"', "error_description="):
            self.assertIn(part, hint)
        self.assertFalse(allowed["isError"])
        async with self.sessions() as db:
            self.assertEqual((await db.scalars(select(ExternalChatSession))).all(), [])
        denied_lines = [line for line in self.captured.lines if "tool=sync_conversation" in line]
        self.assertIn("status=denied", denied_lines[-1])

    async def test_shared_context_requires_read_scope_and_respects_read_only_header(self):
        async with self.http() as http:
            sync_only = await self.link(http, scope="mnemox.sync")
            denied, _ = await self.tool(http, sync_only["access_token"], "get_learning_session_context", {})
            self.assertTrue(denied["isError"])
            self.assertIn('error="insufficient_scope"', denied["_meta"]["mcp/www_authenticate"][0])

            both = await self.link(http, user_id=2)
            http.headers["x-mnemox-read-only"] = "1"
            ok, context = await self.tool(http, both["access_token"], "get_learning_session_context", {})
            self.assertFalse(ok["isError"])
            self.assertEqual(context["allowed_actions"], ["read"])
            blocked_sync, _ = await self.tool(http, both["access_token"], "sync_conversation", turns(("q", "a")))
            self.assertTrue(blocked_sync["isError"])
        async with self.sessions() as db:
            self.assertEqual((await db.scalars(select(ExternalChatSession))).all(), [])

    async def test_mnemox_login_token_is_not_accepted_as_an_mcp_credential(self):
        async with self.http() as http:
            response = await self.call(http, create_access_token(data={"sub": "1", "token_version": 0}),
                                       "get_learning_state", {})
        self.assertEqual(response.status_code, 401)

    async def test_an_oauth_token_does_not_open_the_web_api(self):
        async with self.http() as http:
            tokens = await self.link(http)
            web = await http.get("/api/oauth/grants", headers={"Authorization": f"Bearer {tokens['access_token']}"})
        self.assertEqual(web.status_code, 401)

    async def test_audit_lines_name_the_connection_but_never_a_secret(self):
        async with self.http() as http:
            tokens = await self.link(http)
            await self.tool(http, tokens["access_token"], "sync_conversation", turns(("Private question", "Private answer")))
        line = self.captured.lines[-1]
        self.assertRegex(line, r"auth=oauth grant=\d+")
        for secret in (tokens["access_token"], tokens["refresh_token"], "Private question", "mnx_"):
            self.assertNotIn(secret, "\n".join(self.captured.lines))


class IsolationTests(OAuthCase):
    async def test_each_connection_only_reaches_its_own_users_data(self):
        async with self.http() as http:
            alice = await self.link(http, user_id=1)
            bob = await self.link(http, user_id=2)
            await self.tool(http, alice["access_token"], "sync_conversation",
                            turns(("Alice q1", "a1"), ("Alice q2", "a2")), session="shared-chat-id")
            await self.tool(http, bob["access_token"], "sync_conversation", turns(("Bob q1", "b1")), session="shared-chat-id")
            _, alice_view = await self.tool(http, alice["access_token"], "get_learning_state", {}, session="shared-chat-id")
            _, bob_view = await self.tool(http, bob["access_token"], "get_learning_state", {}, session="shared-chat-id")
            bob_grants = (await http.get("/api/oauth/grants", headers=self.login(2))).json()["grants"]
            alice_grants = (await http.get("/api/oauth/grants", headers=self.login(1))).json()["grants"]
            cross_delete = await http.delete(f"/api/oauth/grants/{alice_grants[0]['id']}", headers=self.login(2))
            cross_patch = await http.patch(f"/api/oauth/grants/{alice_grants[0]['id']}", json={"lifetime_days": 7},
                                           headers=self.login(2))
            await http.delete(f"/api/oauth/grants/{bob_grants[0]['id']}", headers=self.login(2))
            alice_after, _ = await self.tool(http, alice["access_token"], "get_learning_state", {})
        self.assertEqual(alice_view["conversation_sync"]["stored_turns"], 2)
        self.assertEqual(bob_view["conversation_sync"]["stored_turns"], 1)
        self.assertEqual((len(alice_grants), len(bob_grants)), (1, 1))
        self.assertNotEqual(alice_grants[0]["id"], bob_grants[0]["id"])
        self.assertEqual((cross_delete.status_code, cross_patch.status_code), (404, 404))
        self.assertFalse(alice_after["isError"])
        async with self.sessions() as db:
            chats = {(c.user_id, c.external_session_id) for c in (await db.scalars(select(ExternalChatSession))).all()}
        self.assertEqual(chats, {(1, "shared-chat-id"), (2, "shared-chat-id")})


class ConnectedAppsTests(OAuthCase):
    async def test_list_change_the_lifetime_and_disconnect(self):
        async with self.http() as http:
            tokens = await self.link(http)
            listed = (await http.get("/api/oauth/grants", headers=self.login(1))).json()
            grant = listed["grants"][0]
            changed = await http.patch(f"/api/oauth/grants/{grant['id']}", json={"lifetime_days": 90}, headers=self.login(1))
            invalid = await http.patch(f"/api/oauth/grants/{grant['id']}", json={"lifetime_days": 45}, headers=self.login(1))
            gone = await http.delete(f"/api/oauth/grants/{grant['id']}", headers=self.login(1))
            after = (await http.get("/api/oauth/grants", headers=self.login(1))).json()
            call = await self.call(http, tokens["access_token"], "get_learning_state", {})
            refresh = await self.refresh(http, tokens["refresh_token"])
        self.assertEqual(listed["lifetime_days_options"], [7, 30, 90])
        self.assertEqual((grant["client"]["name"], grant["lifetime_days"]), ("Test Client", 30))
        self.assertEqual([scope["scope"] for scope in grant["scopes"]], BOTH_SCOPES.split())
        self.assertIsNotNone(grant["expires_at"])
        self.assertEqual(changed.json()["lifetime_days"], 90)
        self.assertGreater(changed.json()["expires_at"], grant["expires_at"])
        self.assertEqual((invalid.status_code, gone.status_code), (422, 200))
        self.assertEqual(after["grants"], [])
        self.assertEqual((call.status_code, refresh.json()["error"]), (401, "invalid_grant"))

    async def test_connected_apps_need_a_login(self):
        async with self.http() as http:
            self.assertEqual((await http.get("/api/oauth/grants")).status_code, 401)
            self.assertEqual((await http.delete("/api/oauth/grants/1")).status_code, 401)


if __name__ == "__main__":
    unittest.main()
