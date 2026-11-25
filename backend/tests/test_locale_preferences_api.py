"""Persist browser locale per user and expose it to background jobs."""
import tempfile
import unittest
from pathlib import Path

import httpx
from starlette.requests import Request
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.database import Base, get_db
from app.i18n import language_instruction, request_locale, t, user_locale
from app.main import app


class LocalePreferenceApiTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.engine = create_async_engine(f"sqlite+aiosqlite:///{Path(self.temp.name) / 'locale.sqlite'}")
        async with self.engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
        self.sessions = async_sessionmaker(self.engine, expire_on_commit=False)

        sessions = self.sessions
        async def isolated_db():
            async with sessions() as db:
                try:
                    yield db
                    await db.commit()
                except Exception:
                    await db.rollback()
                    raise

        app.dependency_overrides[get_db] = isolated_db
        self.client = httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://testserver")

    async def asyncTearDown(self):
        await self.client.aclose()
        app.dependency_overrides.pop(get_db, None)
        await self.engine.dispose()
        self.temp.cleanup()

    async def test_locale_endpoint_and_background_job_read(self):
        register = await self.client.post("/api/auth/register", json={
            "username": "locale_account",
            "email": "locale_account@example.com",
            "password": "safe-password-123",
        })
        self.assertEqual(register.status_code, 200, register.text)
        self.assertEqual(register.json()["locale"], "zh-CN")
        login = await self.client.post("/api/auth/login", data={
            "username": "locale_account",
            "password": "safe-password-123",
        })
        self.assertEqual(login.status_code, 200, login.text)
        headers = {"Authorization": f"Bearer {login.json()['access_token']}"}
        me = await self.client.get("/api/auth/me", headers=headers)
        self.assertEqual(me.json()["locale"], "zh-CN")
        changed = await self.client.put("/api/auth/locale", json={"locale":"en-US"}, headers=headers)
        self.assertEqual(changed.status_code, 200, changed.text)
        self.assertEqual(changed.json()["locale"], "en-US")
        invalid = await self.client.put("/api/auth/locale", json={"locale":"fr-FR"}, headers=headers)
        self.assertEqual(invalid.status_code, 422, invalid.text)
        after = await self.client.get("/api/auth/me", headers=headers)
        self.assertEqual(after.json()["locale"], "en-US")
        async with self.sessions() as db:
            self.assertEqual(await user_locale(db, me.json()["id"]), "en-US")

    async def test_english_placeholder_conversation_title_updates_on_first_message(self):
        registration = await self.client.post('/api/auth/register', json={
            'username': 'english_chat', 'email': 'english_chat@example.com',
            'password': 'safe-password-123',
        })
        self.assertEqual(registration.status_code, 200, registration.text)
        login = await self.client.post('/api/auth/login', data={
            'username': 'english_chat', 'password': 'safe-password-123',
        })
        self.assertEqual(login.status_code, 200, login.text)
        headers = {'Authorization': f"Bearer {login.json()['access_token']}"}
        for payload in ({}, {'title': 'New chat'}):
            created = await self.client.post('/api/conversations', json=payload, headers=headers)
            self.assertEqual(created.status_code, 200, created.text)
            cid = created.json()['id']
            self.assertIn(created.json()['title'], ('', 'New chat'))
            first = await self.client.post(f'/api/conversations/{cid}/messages',
                json=[{'role': 'user', 'content': 'Explain retrieval practice in English'}],
                headers=headers)
            self.assertEqual(first.status_code, 200, first.text)
            listed = await self.client.get('/api/conversations', headers=headers)
            self.assertEqual(listed.status_code, 200, listed.text)
            row = next(item for item in listed.json() if item['id'] == cid)
            self.assertEqual(row['title'], 'Explain retrieval practice in English')

    async def test_translation_fallback_and_request_header(self):
        request = Request({"type": "http", "headers": [(b"x-mnemox-locale", b"en-US")]})
        self.assertEqual(request_locale(request), "en-US")
        self.assertEqual(request_locale(None), "zh-CN")
        self.assertEqual(t("今天有 {n} 项任务", "en-US", n=3), "You have 3 tasks today")
        self.assertEqual(t("不存在的文字", "en-US"), "不存在的文字")
        self.assertTrue(language_instruction("en-US").startswith("Respond in English"))
        self.assertTrue(language_instruction("zh-CN").startswith("请使用简体中文"))

    async def test_english_coach_nudge_and_notification_keep_confirmation_contract(self):
        from app.models.user import User
        from app.models.notification import UserNotification
        from sqlalchemy import select
        from app.services.coach_action_service import create_coach_nudge
        from app.services.coach_skills.base import CoachSkillResult
        async with self.sessions() as db:
            learner = User(username='en_coach', email='en_coach@example.com', hashed_password='dummy', locale='en-US')
            db.add(learner)
            await db.flush()
            nudge = await create_coach_nudge(
                db, learner.id, event_id=None, skill_id='planning_rescue',
                policy={'channel': 'agent_panel', 'priority': 'medium', 'reason': 'policy_allowed'},
                result=CoachSkillResult(
                    title='生成最小计划', body='中文计划草案',
                    suggested_action={'type': 'create_daily_plan_draft', 'label': '查看草案', 'route': '/plans'},
                    route='/plans', requires_confirmation=True, draft={'items': ['User-owned task']},
                    explainability={'sources': [{'title': 'User evidence', 'id': 42}]},
                ),
            )
            self.assertEqual(nudge['title'], 'Make a minimal plan')
            self.assertNotIn('中文', nudge['body'])
            self.assertEqual(nudge['suggested_action']['label'], 'View draft')
            self.assertTrue(nudge['requires_confirmation'])
            self.assertEqual(nudge['draft'], {'items': ['User-owned task']})
            self.assertEqual(nudge['explainability']['sources'][0]['title'], 'User evidence')
            stored = (await db.scalars(select(UserNotification).where(UserNotification.user_id == learner.id))).all()
            self.assertEqual(len(stored), 1)
            self.assertEqual(stored[0].title, nudge['title'])
            self.assertEqual(stored[0].action_label, 'View draft')

    async def test_same_notification_is_localized_per_recipient(self):
        from sqlalchemy import select
        from app.models.user import User
        from app.models.chat import ChatConversation
        from app.models.notification import UserNotification
        from app.mcp.notify import notify_chat_synced, notify_memories_staged

        async with self.sessions() as db:
            users = [
                User(username="locale_cn", email="locale_cn@example.com", hashed_password="dummy", locale="zh-CN"),
                User(username="locale_en", email="locale_en@example.com", hashed_password="dummy", locale="en-US"),
            ]
            db.add_all(users)
            await db.flush()
            for user in users:
                conv = ChatConversation(user_id=user.id, title="Retrieval practice")
                db.add(conv)
                await db.flush()
                await notify_chat_synced(db, user.id, {
                    "status": "ok", "conversation_id": conv.id,
                    "appended_turns": 2, "conversation_sync": {"stored_turns": 5},
                })
                await notify_memories_staged(db, user.id, count=2, dedupe_key=f"memory:{user.id}")
            notifications = (await db.scalars(select(UserNotification))).all()
        self.assertEqual(len(notifications), 4)
        chinese = [row for row in notifications if row.user_id == users[0].id]
        english = [row for row in notifications if row.user_id == users[1].id]
        self.assertTrue(all(any("\u4e00" <= c <= "\u9fff" for c in row.title) for row in chinese))
        self.assertTrue(all(not any("\u4e00" <= c <= "\u9fff" for c in row.title + row.body + (row.action_label or "")) for row in english))
