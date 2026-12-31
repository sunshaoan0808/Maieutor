"""讨论课：GET 首屏 / SSE 提问 / 翻书 / 联网 / 引用校验 / UTC+8 今日算力。"""
import json
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import httpx
from fastapi import FastAPI, Header
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

import app.models  # noqa: F401  注册全部模型
from app.ai.failover import FailoverAIProvider
from app.auth import get_current_user
from app.database import Base, get_db
from app.models.lesson_discussion import LessonDiscussionTurn
from app.models.lesson_wrapup import LessonWrapup
from app.models.material import Chapter, Material
from app.models.user import User
from app.routers import lessons
from app.services import lesson_discussion_service
from app.utils.utc import utc_now_db

CST = timezone(timedelta(hours=8))


class StubProvider:
    def __init__(self, responses, tokens=120):
        self.responses = list(responses)
        self.tokens = list(tokens) if isinstance(tokens, (list, tuple)) else [tokens]
        self.calls = []
        self.model = "test-model"
        self.usage = {}

    async def chat(self, messages=None, system_prompt=None, **_kwargs):
        index = len(self.calls)
        self.calls.append({"messages": messages, "system_prompt": system_prompt})
        token = self.tokens[min(index, len(self.tokens) - 1)]
        self.usage = {"total_tokens": token} if token else {}
        return self.responses[min(index, len(self.responses) - 1)]

    def clear_last_usage(self) -> None:
        self.usage = {}

    def get_last_usage(self) -> dict:
        return dict(self.usage)


class StubRetrievalBackend:
    def __init__(self, hits):
        self.hits = list(hits)
        self.calls = []

    async def search(self, query, *, scope, top_k=8):
        self.calls.append({"query": query, "scope": scope, "top_k": top_k})
        return list(self.hits)


def _hit(text, material_id=1, title="SMT 核心工艺解析", page_start=45):
    return SimpleNamespace(
        text=text,
        material_id=material_id,
        material_title=title,
        page_start=page_start,
    )


def _payload(used_books=None, used_web=None):
    return json.dumps(
        {
            "lines": [
                {
                    "speaker": "阿简",
                    "text": "回流焊温度曲线要先看锡膏规格，别一上来就调峰值温度。",
                },
                {
                    "speaker": "老周",
                    "text": "对，再看板厚和元件热容，峰值一般压在数据手册窗口里。",
                },
                {
                    "speaker": "阿简",
                    "text": "书上还说保温区时间太长会伤助焊剂活性，这点要留意。",
                },
            ],
            "used_books": used_books or [],
            "used_web": used_web or [],
        },
        ensure_ascii=False,
    )


def _frames(text: str) -> list[dict]:
    frames: list[dict] = []
    for chunk in text.split("\n\n"):
        chunk = chunk.strip()
        if chunk.startswith("data: "):
            frames.append(json.loads(chunk[len("data: "):]))
    return frames


class LessonDiscussionRouteTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.engine = create_async_engine(
            "sqlite+aiosqlite:///" + str(Path(self.temp.name) / "discussion.db")
        )
        async with self.engine.begin() as connection:
            await connection.run_sync(Base.metadata.create_all)
        self.factory = async_sessionmaker(self.engine, expire_on_commit=False)

        app = FastAPI()
        app.include_router(lessons.router)

        async def db_dep():
            async with self.factory() as db:
                try:
                    yield db
                    await db.commit()
                except Exception:
                    await db.rollback()
                    raise

        async def user_dep(x_user: int = Header()):
            return SimpleNamespace(id=x_user)

        app.dependency_overrides[get_db] = db_dep
        app.dependency_overrides[get_current_user] = user_dep
        self.client = httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://test"
        )

        async def fake_roster(_db, _user_id):
            return ["阿简", "老周", "小满"]

        self.roster_patch = patch(
            "app.services.lesson_wrapup_service._roster", new=fake_roster
        )
        self.roster_patch.start()
        self.addCleanup(self.roster_patch.stop)

        async with self.factory.begin() as db:
            owner = User(username="disc-owner", email="disc-owner@example.test", hashed_password="h")
            other = User(username="disc-other", email="disc-other@example.test", hashed_password="h")
            db.add_all([owner, other])
            await db.flush()
            self.uid, self.other = owner.id, other.id
            material = Material(user_id=owner.id, title="SMT 资料")
            db.add(material)
            await db.flush()
            self.material = material.id
            chapter = Chapter(
                material_id=material.id,
                title="SMT 表面贴装工艺",
                content="回流焊温度曲线由预热、保温、回流、冷却四段组成。",
                order_index=0,
            )
            db.add(chapter)
            await db.flush()
            self.chapter = chapter.id

    async def asyncTearDown(self):
        await self.client.aclose()
        await self.engine.dispose()
        self.temp.cleanup()

    def _headers(self, user_id=None):
        return {"x-user": str(self.uid if user_id is None else user_id)}

    def _patch_provider(self, providers):
        if not isinstance(providers, (list, tuple)):
            providers = [providers]
        state = {"index": 0}

        async def create_provider(*_args, **_kwargs):
            index = min(state["index"], len(providers) - 1)
            state["index"] += 1
            return providers[index]

        return patch(
            "app.services.lesson_discussion_service.AIProviderFactory.create_provider",
            new=create_provider,
        )

    def _patch_books(self, hits):
        backend = StubRetrievalBackend(hits)

        def factory(_db, *, mode="hybrid", rag=None):
            self.assertEqual(mode, "keyword")
            return backend

        return (
            patch(
                "app.services.lesson_discussion_service.create_material_retrieval_backend",
                new=factory,
            ),
            backend,
        )

    @staticmethod
    def _patch_web(handler):
        async def fake(query, *, limit=5, timeout=8.0):
            return await handler(query, limit=limit, timeout=timeout)

        return patch(
            "app.services.lesson_discussion_service.search_web",
            new=fake,
        )

    async def _count_rows(self) -> int:
        async with self.factory() as db:
            return int(await db.scalar(select(func.count(LessonDiscussionTurn.id))) or 0)

    async def _post(self, question, user_id=None):
        return await self.client.post(
            f"/api/lessons/chapters/{self.chapter}/discussion",
            json={"question": question},
            headers=self._headers(user_id),
        )

    # --- GET -----------------------------------------------------------------

    async def test_get_empty_state(self):
        response = await self.client.get(
            f"/api/lessons/chapters/{self.chapter}/discussion", headers=self._headers()
        )
        self.assertEqual(response.status_code, 200, response.text)
        body = response.json()
        self.assertEqual(body["chapter_id"], self.chapter)
        self.assertEqual(body["title"], "SMT 表面贴装工艺")
        self.assertFalse(body["ready"])
        self.assertEqual(body["lines"], [])
        self.assertEqual(body["turns"], [])
        self.assertEqual(body["today_tokens"], 0)
        expected_today = datetime.now(timezone.utc).astimezone(CST).date().isoformat()
        self.assertEqual(body["today"], expected_today)

    async def test_get_with_wrapup_lines_turns_and_today_tokens(self):
        async with self.factory.begin() as db:
            db.add(
                LessonWrapup(
                    user_id=self.uid,
                    material_id=self.material,
                    chapter_id=self.chapter,
                    diary_md="x" * 150,
                    group_lines=[
                        {"speaker": "阿简", "text": "下课了，今天聊得还挺热闹。", "kind": "speech"},
                        {"speaker": "老周", "text": "是啊，下节课接着来。", "kind": "speech"},
                    ],
                    next_hook="下回接着问",
                )
            )
            db.add_all(
                [
                    LessonDiscussionTurn(
                        user_id=self.uid,
                        material_id=self.material,
                        chapter_id=self.chapter,
                        question="第一问",
                        lines=[{"speaker": "阿简", "text": "第一答内容足够长。", "kind": "speech"}],
                        citations=[
                            {
                                "kind": "book",
                                "title": "SMT 核心工艺解析",
                                "quote": "回流焊四段",
                                "material_id": self.material,
                                "page_no": 45,
                                "url": None,
                            }
                        ],
                        tokens_used=100,
                        model="test-model",
                    ),
                    LessonDiscussionTurn(
                        user_id=self.uid,
                        material_id=self.material,
                        chapter_id=self.chapter,
                        question="第二问",
                        lines=[{"speaker": "老周", "text": "第二答内容足够长。", "kind": "speech"}],
                        citations=[],
                        tokens_used=50,
                        model="test-model",
                    ),
                ]
            )
        response = await self.client.get(
            f"/api/lessons/chapters/{self.chapter}/discussion", headers=self._headers()
        )
        self.assertEqual(response.status_code, 200, response.text)
        body = response.json()
        self.assertTrue(body["ready"])
        self.assertEqual([line["speaker"] for line in body["lines"]], ["阿简", "老周"])
        self.assertEqual(body["lines"][0]["kind"], "speech")
        self.assertEqual([turn["question"] for turn in body["turns"]], ["第一问", "第二问"])
        self.assertEqual(body["turns"][0]["tokens_used"], 100)
        self.assertEqual(body["turns"][0]["citations"][0]["page_no"], 45)
        self.assertEqual(body["today_tokens"], 150)
        self.assertTrue(body["turns"][0]["created_at"].endswith("Z"))

    async def test_other_users_chapter_and_missing_chapter_are_404(self):
        get_other = await self.client.get(
            f"/api/lessons/chapters/{self.chapter}/discussion",
            headers=self._headers(self.other),
        )
        self.assertEqual(get_other.status_code, 404)
        post_other = await self._post("回流焊温度曲线怎么定？", user_id=self.other)
        self.assertEqual(post_other.status_code, 404)
        missing = await self.client.get(
            "/api/lessons/chapters/999999/discussion", headers=self._headers()
        )
        self.assertEqual(missing.status_code, 404)

    # --- POST 校验 -----------------------------------------------------------

    async def test_question_validation_rejects_empty_and_over_500(self):
        for bad in ("", "   \n\t ", "问" * 501, "a" * 501):
            response = await self._post(bad)
            self.assertEqual(response.status_code, 422, f"{bad[:10]!r}: {response.text}")
        self.assertEqual(await self._count_rows(), 0)

    # --- SSE 翻书 -------------------------------------------------------------

    async def test_sse_book_retrieval_flow_persists_turn_and_citations(self):
        long_text = "回流焊温度曲线由预热区、保温区、回流区和冷却区四段组成。" * 12
        hits = [_hit(long_text, material_id=self.material, page_start=45)]
        books_patch, backend = self._patch_books(hits)
        provider = StubProvider([_payload(used_books=[0])], tokens=1234)

        async def should_not_search(*_a, **_k):
            raise AssertionError("无时效问题且命中书本时不应联网")

        with books_patch, self._patch_provider(provider), self._patch_web(should_not_search):
            response = await self._post("回流焊温度曲线怎么定？")

        self.assertEqual(response.status_code, 200, response.text)
        self.assertIn("text/event-stream", response.headers["content-type"])
        self.assertEqual(response.headers.get("x-accel-buffering"), "no")
        frames = _frames(response.text)
        self.assertEqual(frames[0], {"event": "stage", "stage": "reading_books"})
        self.assertEqual([f.get("stage") for f in frames if f.get("event") == "stage"], ["reading_books"])
        result = frames[-1]
        self.assertEqual(result["event"], "result")
        self.assertEqual(result["today_tokens"], 1234)
        turn = result["turn"]
        self.assertEqual(turn["question"], "回流焊温度曲线怎么定？")
        self.assertEqual(len(turn["lines"]), 3)
        self.assertEqual(turn["lines"][0]["kind"], "speech")
        self.assertEqual(turn["tokens_used"], 1234)
        self.assertEqual(turn["model"], "test-model")
        self.assertTrue(turn["created_at"].endswith("Z"))
        # 引用只来自真实命中
        self.assertEqual(len(turn["citations"]), 1)
        citation = turn["citations"][0]
        self.assertEqual(citation["kind"], "book")
        self.assertEqual(citation["title"], "SMT 核心工艺解析")
        self.assertEqual(citation["material_id"], self.material)
        self.assertEqual(citation["page_no"], 45)
        self.assertIsNone(citation["url"])
        self.assertEqual(len(citation["quote"]), 160)
        self.assertTrue(long_text.startswith(citation["quote"]))

        # 检索参数契约
        self.assertEqual(len(backend.calls), 1)
        self.assertEqual(backend.calls[0]["top_k"], 6)
        self.assertEqual(backend.calls[0]["scope"].user_id, self.uid)
        self.assertEqual(len(provider.calls), 1)
        self.assertIn("书 0", provider.calls[0]["messages"][0]["content"])

        self.assertEqual(await self._count_rows(), 1)
        async with self.factory() as db:
            row = await db.scalar(select(LessonDiscussionTurn))
            self.assertEqual(row.user_id, self.uid)
            self.assertEqual(row.material_id, self.material)
            self.assertEqual(row.chapter_id, self.chapter)
            self.assertEqual(row.tokens_used, 1234)
            self.assertEqual(row.citations[0]["material_id"], self.material)

        listing = await self.client.get(
            f"/api/lessons/chapters/{self.chapter}/discussion", headers=self._headers()
        )
        body = listing.json()
        self.assertTrue(body["ready"])
        self.assertEqual(len(body["turns"]), 1)
        self.assertEqual(body["today_tokens"], 1234)

    async def test_tokens_accumulate_across_turns(self):
        hits = [_hit("回流焊温度曲线四段说明文本", material_id=self.material, page_start=10)]
        books_patch, _backend = self._patch_books(hits)
        providers = [
            StubProvider([_payload()], tokens=111),
            StubProvider([_payload()], tokens=222),
        ]

        class _SeqFactory:
            def __init__(self, items):
                self.items = list(items)
                self.index = 0

            async def __call__(self, *_a, **_k):
                item = self.items[min(self.index, len(self.items) - 1)]
                self.index += 1
                return item

        with books_patch, patch(
            "app.services.lesson_discussion_service.AIProviderFactory.create_provider",
            new=_SeqFactory(providers),
        ), self._patch_web(lambda *a, **k: None):
            first = await self._post("回流焊第一问怎么定？")
            second = await self._post("回流焊第二问怎么定？")

        first_result = _frames(first.text)[-1]
        second_result = _frames(second.text)[-1]
        self.assertEqual(first_result["event"], "result")
        self.assertEqual(second_result["event"], "result")
        self.assertEqual(first_result["today_tokens"], 111)
        self.assertEqual(second_result["today_tokens"], 333)

        listing = await self.client.get(
            f"/api/lessons/chapters/{self.chapter}/discussion", headers=self._headers()
        )
        body = listing.json()
        self.assertEqual(body["today_tokens"], 333)
        self.assertEqual(len(body["turns"]), 2)
        self.assertEqual([t["tokens_used"] for t in body["turns"]], [111, 222])

    async def test_today_tokens_resets_after_utc8_midnight(self):
        # 东八区 2026-12-15 23:59 = UTC 15:59；东八区 2026-12-16 00:01 = UTC 16:01
        async with self.factory.begin() as db:
            db.add_all(
                [
                    LessonDiscussionTurn(
                        user_id=self.uid,
                        material_id=self.material,
                        chapter_id=self.chapter,
                        question="昨天",
                        lines=[],
                        citations=[],
                        tokens_used=100,
                        created_at=datetime(2026, 12, 15, 15, 59),
                    ),
                    LessonDiscussionTurn(
                        user_id=self.uid,
                        material_id=self.material,
                        chapter_id=self.chapter,
                        question="今天",
                        lines=[],
                        citations=[],
                        tokens_used=40,
                        created_at=datetime(2026, 12, 15, 16, 1),
                    ),
                ]
            )

        with patch(
            "app.services.lesson_discussion_service.utc_now_db",
            new=lambda: datetime(2026, 12, 15, 15, 30),
        ):
            before = await self.client.get(
                f"/api/lessons/chapters/{self.chapter}/discussion", headers=self._headers()
            )
        before_body = before.json()
        self.assertEqual(before_body["today"], "2026-12-15")
        self.assertEqual(before_body["today_tokens"], 100)

        with patch(
            "app.services.lesson_discussion_service.utc_now_db",
            new=lambda: datetime(2026, 12, 15, 16, 30),
        ):
            after = await self.client.get(
                f"/api/lessons/chapters/{self.chapter}/discussion", headers=self._headers()
            )
        after_body = after.json()
        self.assertEqual(after_body["today"], "2026-12-16")
        self.assertEqual(after_body["today_tokens"], 40)

    # --- SSE 联网 -------------------------------------------------------------

    async def test_sse_web_branch_when_no_book_hits(self):
        books_patch, _backend = self._patch_books([])
        provider = StubProvider([_payload(used_web=[0])], tokens=77)
        web_calls = []

        async def web_search(query, *, limit, timeout):
            web_calls.append({"query": query, "limit": limit, "timeout": timeout})
            return [
                SimpleNamespace(
                    title="今日行情：芯片封装材料价格",
                    url="https://example.test/news/1",
                    snippet="封装材料价格本周小幅上涨。",
                )
            ]

        with books_patch, self._patch_provider(provider), self._patch_web(web_search):
            response = await self._post("回流焊温度曲线怎么定？")

        frames = _frames(response.text)
        self.assertEqual(
            [f.get("stage") for f in frames if f.get("event") == "stage"],
            ["reading_books", "searching_web"],
        )
        result = frames[-1]
        self.assertEqual(result["event"], "result")
        citation = result["turn"]["citations"][0]
        self.assertEqual(citation["kind"], "web")
        self.assertEqual(citation["title"], "今日行情：芯片封装材料价格")
        self.assertEqual(citation["url"], "https://example.test/news/1")
        self.assertEqual(citation["quote"], "封装材料价格本周小幅上涨。")
        self.assertIsNone(citation["material_id"])
        self.assertIsNone(citation["page_no"])
        self.assertEqual(web_calls[0]["limit"], 4)
        self.assertEqual(web_calls[0]["timeout"], 6)
        self.assertEqual(await self._count_rows(), 1)

    async def test_time_sensitive_question_triggers_web_and_swallows_failure(self):
        hits = [_hit("书里有一段关于回流焊的旧描述", material_id=self.material, page_start=5)]
        books_patch, _backend = self._patch_books(hits)
        provider = StubProvider([_payload(used_books=[0], used_web=[])], tokens=30)

        async def boom(*_a, **_k):
            raise RuntimeError("web down")

        with books_patch, self._patch_provider(provider), self._patch_web(boom):
            response = await self._post("今天最新的回流焊温度曲线有什么变化？")

        frames = _frames(response.text)
        self.assertEqual(
            [f.get("stage") for f in frames if f.get("event") == "stage"],
            ["reading_books", "searching_web"],
        )
        result = frames[-1]
        self.assertEqual(result["event"], "result")
        self.assertEqual(len(result["turn"]["citations"]), 1)
        self.assertEqual(result["turn"]["citations"][0]["kind"], "book")
        self.assertEqual(await self._count_rows(), 1)

    # --- 非法模型输出 / 引用校验 ------------------------------------------------

    async def test_invalid_model_output_retries_then_errors_without_row(self):
        books_patch, _backend = self._patch_books([_hit("真实书本片段内容")])
        provider = StubProvider(["not json", "still not json"], tokens=99)

        with books_patch, self._patch_provider(provider), self._patch_web(
            lambda *a, **k: None
        ):
            response = await self._post("回流焊温度曲线怎么定？")

        frames = _frames(response.text)
        self.assertEqual(frames[0], {"event": "stage", "stage": "reading_books"})
        self.assertEqual(
            frames[-1],
            {"event": "error", "message": "同伴们没能答上来，请再试一次"},
        )
        self.assertEqual(len(provider.calls), 2)
        self.assertIn("上一次输出没有通过解析或校验", provider.calls[1]["messages"][0]["content"])
        self.assertEqual(await self._count_rows(), 0)

    async def test_invalid_once_then_valid_retries_and_succeeds(self):
        books_patch, _backend = self._patch_books([_hit("真实书本片段内容")])
        provider = StubProvider(["not json", _payload(used_books=[0])], tokens=66)

        with books_patch, self._patch_provider(provider), self._patch_web(
            lambda *a, **k: None
        ):
            response = await self._post("回流焊温度曲线怎么定？")

        frames = _frames(response.text)
        self.assertEqual(frames[-1]["event"], "result")
        self.assertEqual(len(provider.calls), 2)
        self.assertEqual(await self._count_rows(), 1)

    async def test_out_of_range_citation_index_rejected_without_row(self):
        books_patch, _backend = self._patch_books([_hit("真实书本片段内容", page_start=8)])
        provider = StubProvider(
            [_payload(used_books=[5]), _payload(used_books=[1, 9])], tokens=10
        )

        with books_patch, self._patch_provider(provider), self._patch_web(
            lambda *a, **k: None
        ):
            response = await self._post("回流焊温度曲线怎么定？")

        frames = _frames(response.text)
        self.assertEqual(frames[-1]["event"], "error")
        self.assertEqual(frames[-1]["message"], "同伴们没能答上来，请再试一次")
        self.assertEqual(len(provider.calls), 2)
        self.assertEqual(await self._count_rows(), 0)

    # --- FailoverProvider usage 转发 -----------------------------------------

    async def test_failover_provider_forwards_usage_methods(self):
        class _Primary:
            provider_name = "primary"

            def __init__(self):
                self.usage = {"total_tokens": 321}
                self.cleared = 0

            def get_last_usage(self):
                return dict(self.usage)

            def clear_last_usage(self):
                self.cleared += 1
                self.usage = {}

        primary = _Primary()
        failover = FailoverAIProvider(primary, db=None, user_id=self.uid)
        self.assertEqual(failover.get_last_usage(), {"total_tokens": 321})
        failover.clear_last_usage()
        self.assertEqual(primary.cleared, 1)
        self.assertEqual(failover.get_last_usage(), {})

    async def test_web_search_branch_unit(self):
        self.assertTrue(lesson_discussion_service.needs_web_search("随便问", False))
        self.assertFalse(lesson_discussion_service.needs_web_search("回流焊温度曲线怎么定", True))
        self.assertTrue(lesson_discussion_service.needs_web_search("今天最新价格", True))
        self.assertTrue(lesson_discussion_service.needs_web_search("Latest news", True))
