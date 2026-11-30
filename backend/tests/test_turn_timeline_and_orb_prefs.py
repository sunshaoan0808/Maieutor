"""Tests for interleaved turn timeline streaming/hydration and customizable coach orb preferences."""
import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.ai.codecs.base import NormalizedEvent
from app.ai.codecs.chat_completions import ChatCompletionsCodec
from app.ai.model_profile import resolve_profile
from app.ai.turn_runtime import run_turn
from app.database import Base
from app.models.user import User
from app.routers.conversations import _hydrate_turn_timeline
from app.services.coach_preference_service import (
    get_or_create_coach_preferences,
    update_coach_preferences,
)
from app.services.tool_registry import COACH_READ_TOOLS
import app.main  # noqa: F401 - register metadata


class InterleavedTimelineTests(unittest.IsolatedAsyncioTestCase):
    async def test_run_turn_emits_interleaved_thinking_text_tools_and_final_answer(self):
        rounds = [
            [
                NormalizedEvent("Opaque", {"raw": {"reasoning_content": "先思考要不要联网搜索书单"}}),
                NormalizedEvent("TextDelta", {"text": "我先帮你联网查一下相关书籍。"}),
                NormalizedEvent("ToolCallDone", {"id": "call-1", "name": "web_search", "arguments": {"query": "理财入门书"}}),
            ],
            [
                NormalizedEvent("Opaque", {"raw": {"reasoning_content": "根据检索结果筛选两本最合适的"}}),
                NormalizedEvent("TextDelta", {"text": "推荐《金钱心理学》和《好好赚钱》。"}),
            ],
        ]
        call_index = {"n": 0}

        async def fake_transport(_provider, _codec, _body):
            idx = call_index["n"]
            call_index["n"] += 1
            for ev in rounds[idx]:
                yield ev

        provider = SimpleNamespace(
            codec=ChatCompletionsCodec(),
            model="test-reasoning-model",
            base_url="",
            model_profile=resolve_profile("", "test-reasoning-model"),
        )

        async def fake_execute(name, args, **_kwargs):
            return {"summary": f"searched:{args.get('query', '')}", "sources": []}

        emitted = []
        async for chunk in run_turn(
            provider=provider,
            messages=[{"role": "user", "content": "推荐理财书"}],
            system_prompt="You are a coach.",
            user_id=1,
            enabled_tools={"web_search": COACH_READ_TOOLS["web_search"]},
            execute=fake_execute,
            stream_transport=fake_transport,
        ):
            emitted.append(chunk)

        kinds = [
            ("text", item) if isinstance(item, str) else (item.get("type"), item.get("text") or item.get("call_id"))
            for item in emitted
        ]
        self.assertEqual(
            kinds,
            [
                ("thinking_delta", "先思考要不要联网搜索书单"),
                ("text", "我先帮你联网查一下相关书籍。"),
                ("tool_call_started", "call-1"),
                ("tool_call_finished", "call-1"),
                ("thinking_delta", "根据检索结果筛选两本最合适的"),
                ("text", "推荐《金钱心理学》和《好好赚钱》。"),
            ],
        )

    def test_hydrate_turn_timeline_preserves_order_and_resolves_tool_steps(self):
        raw = json.dumps(
            [
                {"type": "thinking", "text": "评估需求"},
                {"type": "text", "text": "先查一下资料。"},
                {"type": "tools", "call_ids": ["c1", "c2"]},
                {"type": "text", "text": "这是最终建议。"},
            ],
            ensure_ascii=False,
        )
        process = [
            {"call_id": "c1", "tool": "web_search", "label": "查网页", "status": "ok", "summary": "结果1"},
            {"call_id": "c2", "tool": "web_search", "label": "查网页", "status": "ok", "summary": "结果2"},
        ]
        hydrated = _hydrate_turn_timeline(raw, process)
        self.assertIsNotNone(hydrated)
        self.assertEqual([item["type"] for item in hydrated], ["thinking", "text", "tools", "text"])
        self.assertEqual([step["call_id"] for step in hydrated[2]["steps"]], ["c1", "c2"])


class CoachOrbPreferenceTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.engine = create_async_engine(f"sqlite+aiosqlite:///{Path(self.tmp.name) / 'orb.db'}")
        async with self.engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
        self.sessionmaker = async_sessionmaker(self.engine, expire_on_commit=False)
        async with self.sessionmaker.begin() as db:
            user = User(username="orbuser", email="orb@example.com", hashed_password="x")
            db.add(user)
            await db.flush()
            self.user_id = int(user.id)

    async def asyncTearDown(self):
        await self.engine.dispose()
        self.tmp.cleanup()

    async def test_persists_and_validates_orb_name_avatar_and_style(self):
        async with self.sessionmaker() as db:
            initial = await get_or_create_coach_preferences(db, self.user_id)
            self.assertIsNone(initial["orb_name"])
            self.assertIsNone(initial["orb_avatar_url"])
            self.assertEqual(initial["orb_style"], "lantern")

            updated = await update_coach_preferences(
                db,
                self.user_id,
                {
                    "orb_name": "  大胡子前辈  ",
                    "orb_avatar_url": f"/api/uploads/images/{self.user_id}/avatar_01.png",
                    "orb_style": "bearded_elder",
                },
            )
            await db.commit()
            self.assertEqual(updated["orb_name"], "大胡子前辈")
            self.assertEqual(updated["orb_avatar_url"], f"/api/uploads/images/{self.user_id}/avatar_01.png")
            self.assertEqual(updated["orb_style"], "bearded_elder")

            # Reject cross-user or external URLs
            with self.assertRaises(ValueError):
                await update_coach_preferences(
                    db,
                    self.user_id,
                    {"orb_avatar_url": "https://evil.example/avatar.png"},
                )
            with self.assertRaises(ValueError):
                await update_coach_preferences(
                    db,
                    self.user_id,
                    {"orb_avatar_url": f"/api/uploads/images/{self.user_id + 99}/other.png"},
                )

            # Empty string resets back to defaults cleanly
            cleared = await update_coach_preferences(
                db,
                self.user_id,
                {"orb_name": "   ", "orb_avatar_url": "", "orb_style": "seal"},
            )
            await db.commit()
            self.assertIsNone(cleared["orb_name"])
            self.assertIsNone(cleared["orb_avatar_url"])
            self.assertEqual(cleared["orb_style"], "seal")


class PersonaTemplateAndQuoteBankTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.engine = create_async_engine(f"sqlite+aiosqlite:///{Path(self.tmp.name) / 'quotes.db'}")
        async with self.engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
        self.sessionmaker = async_sessionmaker(self.engine, expire_on_commit=False)
        async with self.sessionmaker.begin() as db:
            user = User(username="guuser", email="gu@example.com", hashed_password="x")
            db.add(user)
            await db.flush()
            self.user_id = int(user.id)

    async def asyncTearDown(self):
        await self.engine.dispose()
        self.tmp.cleanup()

    async def test_install_gu_template_cold_quote_retrieval_and_ownership_audit(self):
        from app.services.account_data_graph import audit_ownership, audit_schema
        from app.services.coach_persona_quote_service import (
            add_persona_quotes,
            detect_quote_scene,
            install_persona_template,
            list_persona_quotes,
            list_persona_templates,
            retrieve_persona_quote_for_turn,
        )
        from app.services.coach_persona_service import build_coach_persona_prompt

        schema = audit_schema()
        self.assertEqual(schema["coach_persona_quotes"].kind, "owned")

        async with self.sessionmaker() as db:
            templates = await list_persona_templates(db, self.user_id)
            self.assertEqual([t["id"] for t in templates], ["bearded-gu-master"])

            installed = await install_persona_template(
                db,
                self.user_id,
                "bearded-gu-master",
                user_address="方源",
                activate=True,
                sync_orb=True,
            )
            await db.commit()

            self.assertEqual(installed["seeded_quotes"], 8)
            self.assertEqual(installed["orb_style"], "bearded_elder")
            self.assertEqual(installed["orb_name"], "大胡子前辈")
            persona_id = installed["id"]

            # Ordinary technical question: zero quote injection
            self.assertIsNone(detect_quote_scene("请解释一下快速排序的时间复杂度"))
            normal_prompt = await build_coach_persona_prompt(
                db, self.user_id, user_message="请解释一下快速排序的时间复杂度"
            )
            self.assertIn("方源", normal_prompt)
            self.assertNotIn("本轮情绪锚点参考", normal_prompt)

            # Low motivation triggers silent single-quote retrieval and rotates on cooldown
            q1 = await retrieve_persona_quote_for_turn(
                db, self.user_id, persona_id, message="好累啊不想学了，想摆烂"
            )
            q2 = await retrieve_persona_quote_for_turn(
                db, self.user_id, persona_id, message="真的学不动了，想放弃"
            )
            self.assertIsNotNone(q1)
            self.assertIsNotNone(q2)
            self.assertNotEqual(q1["id"], q2["id"])
            self.assertEqual(q1["scene"], "low_motivation")
            self.assertEqual(q2["scene"], "low_motivation")

            # Redline filtering blocks guilt/human impersonation quotes while accepting valid ones
            res = await add_persona_quotes(
                db,
                self.user_id,
                persona_id,
                [
                    {"content": "路就在脚下，一步一步走出去。", "source": "自摘", "scene": "calm_focus"},
                    {"content": "你不学习我就会消失很难过。", "source": "bad", "scene": "low_motivation"},
                ],
            )
            await db.commit()
            self.assertEqual(len(res["added"]), 1)
            self.assertEqual(len(res["skipped"]), 1)
            self.assertEqual(res["skipped"][0]["reason"], "redline")

            all_quotes = await list_persona_quotes(db, self.user_id, persona_id)
            self.assertEqual(len(all_quotes), 9)

            report = await audit_ownership(db, self.user_id)
            self.assertEqual(report["coach_persona_quotes"]["rows_for_user"], 9)
            self.assertEqual(report["coach_persona_quotes"]["conflicts"], [])
