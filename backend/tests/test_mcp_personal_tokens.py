"""Stage 6 D2/D3: personal static-header MCP auth across actual ASGI + SQLite."""
import asyncio
import unittest
from datetime import timedelta

from sqlalchemy import select, update

from app.routers.personal_access_tokens import router as token_router
from app.models.personal_access_token import PersonalAccessToken
from app.models.user import User
from app.services.account_data_graph import EXPORT_DENY_COLUMNS
from app.services.personal_access_token_service import create_personal_token, revoke_personal_token
from app.utils.utc import utc_now_db
from test_mcp_oauth import OAuthCase, MCP_HEADERS


class PersonalTokenTests(OAuthCase):
    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.app.include_router(token_router, prefix="/api/oauth")

    async def make_token(self, scopes=("mnemox.read", "mnemox.sync"), days=90, user=1):
        async with self.sessions.begin() as db:
            row, secret = await create_personal_token(db, user_id=user,
                name="My DSH", scopes=scopes, lifetime_days=days)
            return row.id, secret

    async def test_http_create_once_and_list_without_revealing_raw_token(self):
        async with self.http() as http:
            created = await http.post("/api/oauth/personal-tokens", headers=self.login(1),
                json={"name": "Desktop DSH", "scopes": ["mnemox.read"], "lifetime_days": 30})
            self.assertEqual(created.status_code, 201, created.text)
            secret = created.json()["token"]
            self.assertTrue(secret.startswith("mxp_"))
            self.assertEqual(created.headers["cache-control"], "no-store")
            listed = await http.get("/api/oauth/personal-tokens", headers=self.login(1))
            self.assertEqual(listed.status_code, 200, listed.text)
            self.assertNotIn(secret, listed.text)
            self.assertEqual(listed.json()["tokens"][0]["scopes"], ["mnemox.read"])
            self.assertEqual((await http.get("/api/oauth/personal-tokens", headers=self.login(2))).json()["tokens"], [])
        async with self.sessions() as db:
            row = await db.scalar(select(PersonalAccessToken).where(PersonalAccessToken.id == created.json()["id"]))
            self.assertNotEqual(row.token_hash, secret)
            self.assertEqual(len(row.token_hash), 64)
        self.assertIn("personal_access_tokens.token_hash", EXPORT_DENY_COLUMNS)
        self.assertIn("personal_access_tokens.token_hint", EXPORT_DENY_COLUMNS)

    async def test_minimum_scope_denies_sync_and_allows_read_only(self):
        _, secret = await self.make_token(scopes=("mnemox.read",))
        async with self.http() as http:
            result, due = await self.tool(http, secret, "get_due_reviews", {})
            self.assertFalse(result["isError"])
            self.assertEqual(due["count"], 0)
            result, brief = await self.tool(http, secret, "get_today_brief", {})
            self.assertFalse(result["isError"])
            self.assertFalse(brief["has_evidence"])
            self.assertEqual(brief["card"], "")
            denied, payload = await self.tool(http, secret, "sync_conversation", {"turns": [{"user": "private", "assistant": "reply"}]})
            self.assertTrue(denied["isError"])
            self.assertNotIn("private", "\n".join(self.captured.lines))

    async def test_revoke_immediately_and_isolate_accounts(self):
        token_id, secret = await self.make_token()
        async with self.http() as http:
            self.assertEqual((await http.delete(f"/api/oauth/personal-tokens/{token_id}", headers=self.login(2))).status_code, 404)
            result, _ = await self.tool(http, secret, "get_due_reviews", {})
            self.assertFalse(result["isError"])
            revoke = await http.delete(f"/api/oauth/personal-tokens/{token_id}", headers=self.login(1))
            self.assertEqual(revoke.status_code, 200)
            self.assertEqual((await self.call(http, secret, "get_due_reviews", {})).status_code, 401)
            self.assertEqual((await http.delete(f"/api/oauth/personal-tokens/{token_id}", headers=self.login(1))).status_code, 404)

    async def test_expiration_and_inactive_account_block_mcp(self):
        token_id, secret = await self.make_token()
        async with self.sessions.begin() as db:
            await db.execute(update(PersonalAccessToken).where(PersonalAccessToken.id == token_id)
                             .values(expires_at=utc_now_db() - timedelta(seconds=1)))
        async with self.http() as http:
            self.assertEqual((await self.call(http, secret, "get_due_reviews", {})).status_code, 401)
            _, another_secret = await self.make_token(user=1)
            async with self.sessions.begin() as db:
                await db.execute(update(User).where(User.id == 1).values(is_active=False))
            self.assertEqual((await self.call(http, another_secret, "get_due_reviews", {})).status_code, 401)

    async def test_concurrent_create_and_revoke_is_atomic(self):
        async def create_one(index):
            async with self.sessions.begin() as db:
                row, secret = await create_personal_token(db, user_id=1,
                    name=f'concurrent-{index}', scopes=('mnemox.read',), lifetime_days=30)
                return row.id, secret

        first, second = await asyncio.gather(create_one(1), create_one(2))
        self.assertNotEqual(first[0], second[0])
        self.assertNotEqual(first[1], second[1])

        async def revoke_one():
            async with self.sessions.begin() as db:
                return await revoke_personal_token(db, user_id=1, token_id=first[0])

        outcomes = await asyncio.gather(revoke_one(), revoke_one())
        self.assertEqual(sorted(outcomes), [False, True])
        async with self.http() as http:
            self.assertEqual((await self.call(http, first[1], 'get_due_reviews', {})).status_code, 401)
            valid, _ = await self.tool(http, second[1], 'get_due_reviews', {})
            self.assertFalse(valid['isError'])

    async def test_dsh_model_facing_requests_are_read_only_even_with_both_scopes(self):
        _, secret = await self.make_token()
        async with self.http() as http:
            call = await http.post('/api/mcp', headers={**MCP_HEADERS,
                'Authorization': f'Bearer {secret}', 'X-Mnemox-Read-Only': '1'},
                json={'jsonrpc':'2.0', 'id':1, 'method':'tools/call',
                      'params':{'name':'sync_conversation','arguments':{'turns':[{'user':'secret','assistant':'answer'}]},
                                '_meta':{'openai/session':'dsh:readonly'}}})
            self.assertEqual(call.status_code, 200, call.text)
            self.assertTrue(call.json()['result']['isError'])
            read = await http.post('/api/mcp', headers={**MCP_HEADERS,
                'Authorization': f'Bearer {secret}', 'X-Mnemox-Read-Only': '1'},
                json={'jsonrpc':'2.0', 'id':2, 'method':'tools/call',
                      'params':{'name':'get_due_reviews','arguments':{}}})
            self.assertEqual(read.status_code, 200, read.text)
            self.assertFalse(read.json()['result']['isError'])

    async def test_sync_scoped_token_can_sync_without_exposing_bearer(self):
        _, secret = await self.make_token(scopes=("mnemox.sync",))
        async with self.http() as http:
            forbidden, _ = await self.tool(http, secret, "get_due_reviews", {})
            self.assertTrue(forbidden["isError"])
            allowed, payload = await self.tool(http, secret, "sync_conversation",
                {"turns": [{"user": "What is a unit test?", "assistant": "It verifies a unit."}]})
            self.assertFalse(allowed["isError"], payload)
        self.assertNotIn(secret, "\n".join(self.captured.lines))


if __name__ == "__main__":
    unittest.main()
