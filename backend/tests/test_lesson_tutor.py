"""课时内苏格拉底教练：GET 空态 / start / answer / hint / completed / 越权 / 校验 / AI 失败重试 / 今日算力。"""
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
from app.auth import get_current_user
from app.database import Base, get_db
from app.models.anki import AnkiCard
from app.models.lesson_tutor import LessonTutorTurn
from app.models.material import Chapter, Material
from app.models.user import User
from app.routers import lessons
from app.services import lesson_tutor_service
from app.utils.utc import utc_now_db

CST = timezone(timedelta(hours=8))
TOTAL_STEPS = 3


class StubProvider:
    def __init__(self, responses, tokens=120):
        self.responses = list(responses)
        self.tokens = list(tokens) if isinstance(tokens, (list, tuple)) else [tokens]
        self.calls = []
        self.model = "test-tutor-model"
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


def _question_payload(explain: str, question: str) -> str:
    return json.dumps({"explain": explain, "question": question}, ensure_ascii=False)


def _eval_payload(verdict: str, feedback: str, next_explain: str = "", next_question: str | None = None) -> str:
    return json.dumps(
        {"verdict": verdict, "feedback": feedback, "next_explain": next_explain, "next_question": next_question},
        ensure_ascii=False,
    )


def _frames(text: str) -> list[dict]:
    frames: list[dict] = []
    for chunk in text.split("\n\n"):
        chunk = chunk.strip()
        if chunk.startswith("data: "):
            frames.append(json.loads(chunk[len("data: "):]))
    return frames


class LessonTutorRouteTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.engine = create_async_engine(
            "sqlite+aiosqlite:///" + str(Path(self.temp.name) / "tutor.db")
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

        async with self.factory.begin() as db:
            owner = User(username="tutor-owner", email="tutor-owner@example.test", hashed_password="h")
            other = User(username="tutor-other", email="tutor-other@example.test", hashed_password="h")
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
                content="回流焊温度曲线由预热、保温、回流、冷却四段组成。预热区升温速率 1-3°C/s。保温区 150-200°C。回流区峰值 235-245°C。",
                order_index=0,
                lesson_json={
                    "objective": "掌握回流焊温度曲线四段特性",
                    "key_points": [
                        "预热区：升温速率 1-3°C/s，活化助焊剂",
                        "保温区：150-200°C，使 PCB 和元件热平衡",
                        "回流区：峰值 235-245°C，熔融锡膏形成焊点",
                    ],
                    "terms": [
                        {"term": "预热区", "definition": "温度缓升区，升温速率 1-3°C/s", "page": 1},
                        {"term": "保温区", "definition": "热平衡区，150-200°C", "page": 2},
                        {"term": "回流区", "definition": "峰值 235-245°C，锡膏熔融", "page": 3},
                    ],
                    "summary": "回流焊四段曲线各有作用，参数需按锡膏规格设定。",
                    "generated_at": "2026-12-20T00:00:00Z",
                    "provider_model": "test-model",
                },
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
            "app.services.lesson_tutor_service.AIProviderFactory.create_provider",
            new=create_provider,
        )

    async def _count_rows(self) -> int:
        async with self.factory() as db:
            return int(await db.scalar(select(func.count(LessonTutorTurn.id))) or 0)

    async def _list_cards(self, user_id=None) -> list[AnkiCard]:
        async with self.factory() as db:
            query = select(AnkiCard).order_by(AnkiCard.id.asc())
            if user_id is not None:
                query = query.where(AnkiCard.user_id == user_id)
            return list((await db.scalars(query)).all())

    async def _post_tutor(self, action: dict, user_id=None):
        return await self.client.post(
            f"/api/lessons/chapters/{self.chapter}/tutor",
            json=action,
            headers=self._headers(user_id),
        )

    async def _get_tutor(self, user_id=None):
        return await self.client.get(
            f"/api/lessons/chapters/{self.chapter}/tutor",
            headers=self._headers(user_id),
        )

    # --- GET 空态 -------------------------------------------------------------

    async def test_get_empty_state(self):
        response = await self._get_tutor()
        self.assertEqual(response.status_code, 200, response.text)
        body = response.json()
        self.assertEqual(body["chapter_id"], self.chapter)
        self.assertEqual(body["status"], "idle")
        self.assertEqual(body["step"], 1)
        self.assertEqual(body["total_steps"], TOTAL_STEPS)
        self.assertIsNone(body["question"])
        self.assertEqual(body["turns"], [])
        self.assertEqual(body["today_tokens"], 0)

    # --- start ----------------------------------------------------------------

    async def test_start_creates_explain_and_question(self):
        provider = StubProvider(
            [_question_payload("预热区升温速率 1-3°C/s，激活助焊剂去氧化。", "预热区升温过快会有什么后果？")],
            tokens=123,
        )

        with self._patch_provider(provider):
            response = await self._post_tutor({"action": "start"})

        self.assertEqual(response.status_code, 200, response.text)
        frames = _frames(response.text)
        self.assertEqual(frames[0], {"event": "stage", "stage": "thinking"})
        result = frames[-1]
        self.assertEqual(result["event"], "result")
        state = result["state"]
        self.assertEqual(state["status"], "awaiting_answer")
        self.assertEqual(state["step"], 1)
        self.assertIsNotNone(state["question"])
        self.assertEqual(len(state["turns"]), 2)
        self.assertEqual(state["turns"][0]["kind"], "explain")
        self.assertEqual(state["turns"][1]["kind"], "question")
        self.assertEqual(state["turns"][1]["step"], 1)
        self.assertEqual(state["today_tokens"], 123)

        # 验证落库
        self.assertEqual(await self._count_rows(), 2)
        async with self.factory() as db:
            rows = list((await db.scalars(
                select(LessonTutorTurn).order_by(LessonTutorTurn.id)
            )).all())
            self.assertEqual(rows[0].role, "assistant")
            self.assertEqual(rows[0].kind, "explain")
            self.assertEqual(rows[1].role, "assistant")
            self.assertEqual(rows[1].kind, "question")
            self.assertEqual(rows[1].tokens_used, 123)

    async def test_start_idempotent_when_not_idle(self):
        # 先 start 一次
        provider1 = StubProvider(
            [_question_payload("预热区升温速率 1-3°C/s。", "预热区升温过快会怎样？")],
            tokens=100,
        )
        with self._patch_provider(provider1):
            await self._post_tutor({"action": "start"})

        # 再 start 一次，不应再调 AI
        provider2 = StubProvider(
            [_question_payload("不同的 explain", "不同的问题？")],
            tokens=200,
        )
        with self._patch_provider(provider2):
            response = await self._post_tutor({"action": "start"})

        self.assertEqual(response.status_code, 200)
        frames = _frames(response.text)
        result = frames[-1]
        state = result["state"]
        self.assertEqual(state["step"], 1)
        self.assertEqual(state["today_tokens"], 100)  # 只计第一次的 tokens
        self.assertEqual(len(provider2.calls), 0)  # 没调第二个 provider

    # --- answer pass step < 3 -------------------------------------------------

    async def test_answer_pass_advances_step(self):
        # start
        provider_start = StubProvider(
            [_question_payload("预热区升温速率 1-3°C/s，激活助焊剂。", "预热区升温过快会有什么后果？")],
            tokens=100,
        )
        with self._patch_provider(provider_start):
            await self._post_tutor({"action": "start"})

        # answer pass step 1 -> step 2
        provider_eval = StubProvider(
            [_eval_payload("pass", "正确，预热过快会导致助焊剂过早挥发。", "保温区让 PCB 和元件达到热平衡，避免热冲击。", "保温区温度偏低会怎样？")],
            tokens=200,
        )
        with self._patch_provider(provider_eval):
            response = await self._post_tutor({"action": "answer", "answer": "预热过快会让助焊剂过早失活，导致润湿不良。"})

        self.assertEqual(response.status_code, 200, response.text)
        frames = _frames(response.text)
        result = frames[-1]
        self.assertEqual(result["event"], "result")
        state = result["state"]
        self.assertEqual(state["status"], "awaiting_answer")
        self.assertEqual(state["step"], 2)
        self.assertIsNotNone(state["question"])
        self.assertEqual(state["today_tokens"], 300)  # 100 + 200

        # 验证落库：user answer + feedback + next explain + next question = 4 rows added (total 6)
        self.assertEqual(await self._count_rows(), 6)
        async with self.factory() as db:
            rows = list((await db.scalars(
                select(LessonTutorTurn).order_by(LessonTutorTurn.id)
            )).all())
            self.assertEqual(rows[2].role, "user")
            self.assertEqual(rows[2].kind, "answer")
            self.assertEqual(rows[3].role, "assistant")
            self.assertEqual(rows[3].kind, "feedback")
            self.assertEqual(rows[3].verdict, "pass")
            self.assertEqual(rows[4].kind, "explain")
            self.assertEqual(rows[4].step, 2)
            self.assertEqual(rows[5].kind, "question")
            self.assertEqual(rows[5].step, 2)

    # --- answer partial/fail --------------------------------------------------

    async def test_answer_partial_stays_same_step(self):
        provider_start = StubProvider(
            [_question_payload("预热区升温速率 1-3°C/s。", "预热区升温过快会怎样？")],
            tokens=100,
        )
        with self._patch_provider(provider_start):
            await self._post_tutor({"action": "start"})

        provider_eval = StubProvider(
            [_eval_payload("partial", "方向对，但缺关键条件：助焊剂挥发。", "预热区升温过快会让助焊剂过早挥发。", "预热区升温过快对助焊剂有什么具体影响？")],
            tokens=150,
        )
        with self._patch_provider(provider_eval):
            response = await self._post_tutor({"action": "answer", "answer": "温度太高不好。"})

        self.assertEqual(response.status_code, 200)
        frames = _frames(response.text)
        result = frames[-1]
        state = result["state"]
        self.assertEqual(state["step"], 1)  # 留在 step 1
        self.assertEqual(state["today_tokens"], 250)
        self.assertNotIn("试点换讲法", provider_eval.calls[0]["system_prompt"])

        # 验证落库：user answer + feedback + follow-up explain + follow-up question
        self.assertEqual(await self._count_rows(), 6)
        async with self.factory() as db:
            rows = list((await db.scalars(
                select(LessonTutorTurn).order_by(LessonTutorTurn.id)
            )).all())
            self.assertEqual(rows[3].verdict, "partial")
            self.assertEqual(rows[4].step, 1)
            self.assertEqual(rows[5].step, 1)

    async def test_solder_pilot_partial_uses_different_explanation(self):
        async with self.factory.begin() as db:
            material = Material(
                user_id=self.uid,
                title="电子元件焊点可靠性寿命预测模型研究进展（集成技术 2026）",
            )
            db.add(material)
            await db.flush()
            chapter = Chapter(
                material_id=material.id,
                title="第 1 讲 焊点可靠性的物理基础",
                content="温度循环下焊点因热膨胀系数失配产生剪切应变。",
                order_index=0,
                lesson_json=None,
            )
            db.add(chapter)
            await db.flush()
            pilot_chapter = chapter.id

        provider_start = StubProvider(
            [_question_payload("热膨胀系数失配会产生剪切应变。", "温度循环下焊点为什么会产生应变？")],
            tokens=100,
        )
        with self._patch_provider(provider_start):
            await self.client.post(
                f"/api/lessons/chapters/{pilot_chapter}/tutor",
                json={"action": "start"},
                headers=self._headers(),
            )

        # First attempt omits next_explain: pilot validation must retry.
        provider_eval = StubProvider(
            [
                _eval_payload("fail", "还没抓住失配这个原因。", "", "焊点为什么会被剪切？"),
                _eval_payload(
                    "fail",
                    "把焊点想成两块受热膨胀不同的金属夹住的一层薄胶。",
                    "可以想成两层金属受热膨胀不同，夹在中间的焊料被迫被拉扯，于是产生剪切应变。",
                    "那如果两种材料的热膨胀系数更接近，应变会怎样？",
                ),
            ],
            tokens=150,
        )
        with self._patch_provider(provider_eval):
            response = await self.client.post(
                f"/api/lessons/chapters/{pilot_chapter}/tutor",
                json={"action": "answer", "answer": "因为温度变了。"},
                headers=self._headers(),
            )

        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(len(provider_eval.calls), 2)
        self.assertIn("试点换讲法", provider_eval.calls[0]["system_prompt"])
        state = _frames(response.text)[-1]["state"]
        self.assertEqual(state["step"], 1)
        explains = [t for t in state["turns"] if t["kind"] == "explain" and t["step"] == 1]
        self.assertTrue(any("两层金属" in t["content"] for t in explains))

    async def test_answer_fail_stays_same_step(self):
        provider_start = StubProvider(
            [_question_payload("预热区升温速率 1-3°C/s。", "预热区升温过快会怎样？")],
            tokens=100,
        )
        with self._patch_provider(provider_start):
            await self._post_tutor({"action": "start"})

        provider_eval = StubProvider(
            [_eval_payload("fail", "答非所问，请关注升温速率对助焊剂的影响。", "预热区升温太快会让助焊剂来不及去氧化就挥发。", "预热区升温过快对助焊剂活性有什么影响？")],
            tokens=150,
        )
        with self._patch_provider(provider_eval):
            response = await self._post_tutor({"action": "answer", "answer": "不知道。"})

        self.assertEqual(response.status_code, 200)
        frames = _frames(response.text)
        result = frames[-1]
        state = result["state"]
        self.assertEqual(state["step"], 1)
        async with self.factory() as db:
            rows = list((await db.scalars(
                select(LessonTutorTurn).order_by(LessonTutorTurn.id)
            )).all())
            self.assertEqual(rows[3].verdict, "fail")

    # --- hint -----------------------------------------------------------------

    async def test_hint_creates_hint_turn(self):
        provider_start = StubProvider(
            [_question_payload("预热区升温速率 1-3°C/s。", "预热区升温过快会怎样？")],
            tokens=100,
        )
        with self._patch_provider(provider_start):
            await self._post_tutor({"action": "start"})

        provider_hint = StubProvider(
            ["从锡膏规格书的升温速率范围入手想一想。"],
            tokens=50,
        )
        with self._patch_provider(provider_hint):
            response = await self._post_tutor({"action": "hint"})

        self.assertEqual(response.status_code, 200)
        frames = _frames(response.text)
        result = frames[-1]
        self.assertEqual(result["event"], "result")
        state = result["state"]
        self.assertEqual(state["step"], 1)  # step 不变
        self.assertEqual(state["today_tokens"], 150)

        # 验证落库：hint turn
        self.assertEqual(await self._count_rows(), 3)
        async with self.factory() as db:
            rows = list((await db.scalars(
                select(LessonTutorTurn).order_by(LessonTutorTurn.id)
            )).all())
            self.assertEqual(rows[2].kind, "hint")
            self.assertEqual(rows[2].content, "从锡膏规格书的升温速率范围入手想一想。")

    async def test_hint_without_pending_question_errors(self):
        # 没有 start，直接 hint
        response = await self._post_tutor({"action": "hint"})
        self.assertEqual(response.status_code, 200)
        frames = _frames(response.text)
        self.assertEqual(frames[-1], {"event": "error", "message": "当前没有待回答的问题"})
        self.assertEqual(await self._count_rows(), 0)

    # --- explain（展开讲解）---------------------------------------------------

    async def test_explain_creates_deep_explain_turn_via_chat_main_route(self):
        provider_start = StubProvider(
            [_question_payload("预热区升温速率 1-3°C/s。", "预热区升温过快会怎样？")],
            tokens=100,
        )
        with self._patch_provider(provider_start):
            await self._post_tutor({"action": "start"})

        captured = {}
        deep_text = "深度讲解：先看热传导与热应力，再看升温速率对助焊剂活性的影响。" * 10

        async def create_provider(*_args, **kwargs):
            captured.update(kwargs)
            return StubProvider([deep_text], tokens=200)

        with patch(
            "app.services.lesson_tutor_service.AIProviderFactory.create_provider",
            new=create_provider,
        ):
            response = await self._post_tutor({"action": "explain"})

        self.assertEqual(response.status_code, 200)
        frames = _frames(response.text)
        result = frames[-1]
        self.assertEqual(result["event"], "result")
        state = result["state"]
        self.assertEqual(state["step"], 1)
        self.assertEqual(state["status"], "awaiting_answer")
        self.assertEqual(state["today_tokens"], 300)
        self.assertEqual(captured.get("scenario"), "chat_main")

        self.assertEqual(await self._count_rows(), 3)
        async with self.factory() as db:
            rows = list((await db.scalars(
                select(LessonTutorTurn).order_by(LessonTutorTurn.id)
            )).all())
            self.assertEqual(rows[2].kind, "deep_explain")
            self.assertEqual(rows[2].role, "assistant")
            self.assertEqual(rows[2].content, deep_text[:4000])
            self.assertEqual(rows[2].tokens_used, 200)

    async def test_explain_without_pending_question_errors(self):
        response = await self._post_tutor({"action": "explain"})
        self.assertEqual(response.status_code, 200)
        frames = _frames(response.text)
        self.assertEqual(frames[-1], {"event": "error", "message": "当前没有待回答的问题"})
        self.assertEqual(await self._count_rows(), 0)

    # --- completed ------------------------------------------------------------

    async def test_step_3_pass_completes(self):
        # start step 1
        provider_start = StubProvider(
            [_question_payload("预热区。", "预热区问题？")],
            tokens=100,
        )
        with self._patch_provider(provider_start):
            await self._post_tutor({"action": "start"})

        # answer pass step 1 -> step 2
        provider_eval1 = StubProvider(
            [_eval_payload("pass", "对。", "保温区。", "保温区问题？")],
            tokens=100,
        )
        with self._patch_provider(provider_eval1):
            await self._post_tutor({"action": "answer", "answer": "预热区答对。"})

        # answer pass step 2 -> step 3
        provider_eval2 = StubProvider(
            [_eval_payload("pass", "对。", "回流区。", "回流区问题？")],
            tokens=100,
        )
        with self._patch_provider(provider_eval2):
            await self._post_tutor({"action": "answer", "answer": "保温区答对。"})

        # answer pass step 3 -> completed
        provider_eval3 = StubProvider(
            [_eval_payload("pass", "全部通过，掌握良好。", "", None)],
            tokens=100,
        )
        with self._patch_provider(provider_eval3):
            response = await self._post_tutor({"action": "answer", "answer": "回流区答对。"})

        self.assertEqual(response.status_code, 200)
        frames = _frames(response.text)
        result = frames[-1]
        state = result["state"]
        self.assertEqual(state["status"], "completed")
        self.assertEqual(state["step"], 3)
        self.assertIsNone(state["question"])
        self.assertEqual(state["today_tokens"], 400)

        # 验证最后一步只落 feedback，不落 question
        async with self.factory() as db:
            rows = list((await db.scalars(
                select(LessonTutorTurn).order_by(LessonTutorTurn.id)
            )).all())
            last_feedback = None
            for row in reversed(rows):
                if row.kind == "feedback":
                    last_feedback = row
                    break
            self.assertIsNotNone(last_feedback)
            self.assertEqual(last_feedback.verdict, "pass")
            self.assertEqual(last_feedback.step, 3)
            # 最后没有 question
            last_q = None
            for row in reversed(rows):
                if row.kind == "question":
                    last_q = row
                    break
            # 总共 3 道问题（step 3 的问题在作答前就已下发），
            # 最终答对后最后一条必须是 feedback，不能再追加 question
            self.assertEqual(sum(1 for r in rows if r.kind == "question"), 3)
            self.assertEqual(sum(1 for r in rows if r.kind == "answer"), 3)
            self.assertEqual(rows[-1].id, last_feedback.id)

    # --- 越权 -----------------------------------------------------------------

    async def test_other_user_get_404(self):
        response = await self._get_tutor(user_id=self.other)
        self.assertEqual(response.status_code, 404)

    async def test_other_user_post_404(self):
        response = await self._post_tutor({"action": "start"}, user_id=self.other)
        self.assertEqual(response.status_code, 404)

    async def test_missing_chapter_404(self):
        response = await self.client.get(
            "/api/lessons/chapters/999999/tutor", headers=self._headers()
        )
        self.assertEqual(response.status_code, 404)

    # --- 校验 -----------------------------------------------------------------

    async def test_answer_empty_422(self):
        provider_start = StubProvider(
            [_question_payload("预热区。", "预热区问题？")],
            tokens=100,
        )
        with self._patch_provider(provider_start):
            await self._post_tutor({"action": "start"})

        response = await self._post_tutor({"action": "answer", "answer": "   "})
        self.assertEqual(response.status_code, 422, response.text)
        # 不落库新行
        self.assertEqual(await self._count_rows(), 2)

    async def test_answer_over_500_422(self):
        provider_start = StubProvider(
            [_question_payload("预热区。", "预热区问题？")],
            tokens=100,
        )
        with self._patch_provider(provider_start):
            await self._post_tutor({"action": "start"})

        long_answer = "a" * 501
        response = await self._post_tutor({"action": "answer", "answer": long_answer})
        self.assertEqual(response.status_code, 422, response.text)
        self.assertEqual(await self._count_rows(), 2)

    async def test_answer_without_pending_question_errors(self):
        # 没有 start 直接 answer
        response = await self._post_tutor({"action": "answer", "answer": "随便答"})
        self.assertEqual(response.status_code, 200)
        frames = _frames(response.text)
        self.assertEqual(frames[-1], {"event": "error", "message": "当前没有待回答的问题"})
        self.assertEqual(await self._count_rows(), 0)

    # --- AI 非法 JSON 重试失败不落库 ------------------------------------------

    async def test_invalid_json_retries_then_errors_no_rows(self):
        # start 失败
        provider = StubProvider(["not json", "still not json"], tokens=99)
        with self._patch_provider(provider):
            response = await self._post_tutor({"action": "start"})

        self.assertEqual(response.status_code, 200)
        frames = _frames(response.text)
        self.assertEqual(frames[0], {"event": "stage", "stage": "thinking"})
        self.assertEqual(frames[-1], {"event": "error", "message": "教练暂时没接上，请稍后再试"})
        self.assertEqual(len(provider.calls), 2)
        self.assertEqual(await self._count_rows(), 0)

    async def test_eval_invalid_json_retries_then_errors_no_partial_rows(self):
        provider_start = StubProvider(
            [_question_payload("预热区。", "预热区问题？")],
            tokens=100,
        )
        with self._patch_provider(provider_start):
            await self._post_tutor({"action": "start"})

        provider_eval = StubProvider(["not json", "still not json"], tokens=99)
        with self._patch_provider(provider_eval):
            response = await self._post_tutor({"action": "answer", "answer": "答点什么"})

        frames = _frames(response.text)
        self.assertEqual(frames[-1], {"event": "error", "message": "教练暂时没接上，请稍后再试"})
        self.assertEqual(len(provider_eval.calls), 2)
        # 只剩 start 的 2 行，没有 answer/feedback 等
        self.assertEqual(await self._count_rows(), 2)

    # --- partial/fail 自动生成复习卡 --------------------------------------------

    async def test_answer_partial_creates_review_card(self):
        question = "预热区升温过快会怎样？"
        provider_start = StubProvider(
            [_question_payload("预热区升温速率 1-3°C/s。", question)],
            tokens=100,
        )
        with self._patch_provider(provider_start):
            await self._post_tutor({"action": "start"})

        feedback = "方向对，但缺关键条件：助焊剂挥发。"
        provider_eval = StubProvider(
            [_eval_payload("partial", f"  {feedback}  ", "预热区升温过快会让助焊剂过早挥发。", question)],
            tokens=150,
        )
        with self._patch_provider(provider_eval):
            response = await self._post_tutor({"action": "answer", "answer": "温度太高不好。"})

        self.assertEqual(response.status_code, 200, response.text)
        cards = await self._list_cards(self.uid)
        self.assertEqual(len(cards), 1)
        card = cards[0]
        self.assertEqual(card.front, question)
        self.assertEqual(
            card.back,
            f"{feedback}\n\n核心点：预热区：升温速率 1-3°C/s，活化助焊剂",
        )
        self.assertEqual(card.source, "lesson")
        self.assertEqual(card.chapter_id, self.chapter)
        self.assertEqual(card.tags, f"chapter:{self.chapter},lesson_tutor")
        self.assertEqual(card.tags_source, "auto")
        self.assertEqual(card.interval_days, 1)
        self.assertEqual(card.ease_factor, 250)
        self.assertEqual(card.repetitions, 0)
        self.assertIsNotNone(card.due_at)
        self.assertIsNone(card.retracted_at)

    async def test_answer_fail_creates_card_and_dedupes_repeat(self):
        question = "预热区升温过快会怎样？"
        provider_start = StubProvider(
            [_question_payload("预热区升温速率 1-3°C/s。", question)],
            tokens=100,
        )
        with self._patch_provider(provider_start):
            await self._post_tutor({"action": "start"})

        provider_fail = StubProvider(
            [_eval_payload("fail", "答非所问，请关注升温速率对助焊剂的影响。", "预热区升温太快会让助焊剂来不及去氧化就挥发。", question)],
            tokens=150,
        )
        with self._patch_provider(provider_fail):
            response = await self._post_tutor({"action": "answer", "answer": "不知道。"})
        self.assertEqual(response.status_code, 200, response.text)
        cards = await self._list_cards(self.uid)
        self.assertEqual(len(cards), 1)
        self.assertEqual(cards[0].front, question)
        self.assertIn("答非所问，请关注升温速率对助焊剂的影响。", cards[0].back)
        self.assertIn("核心点：预热区：升温速率 1-3°C/s，活化助焊剂", cards[0].back)

        # 再次 partial 回答同一个问题，不重复创建
        provider_partial = StubProvider(
            [_eval_payload("partial", "还是漏了助焊剂挥发。", "再想一下。", question)],
            tokens=150,
        )
        with self._patch_provider(provider_partial):
            response2 = await self._post_tutor({"action": "answer", "answer": "会挥发。"})
        self.assertEqual(response2.status_code, 200, response2.text)
        cards_after = await self._list_cards(self.uid)
        self.assertEqual(len(cards_after), 1)
        self.assertEqual(cards_after[0].id, cards[0].id)
        # 不覆盖原卡内容
        self.assertIn("答非所问，请关注升温速率对助焊剂的影响。", cards_after[0].back)

    async def test_answer_pass_does_not_create_card(self):
        provider_start = StubProvider(
            [_question_payload("预热区升温速率 1-3°C/s。", "预热区升温过快会怎样？")],
            tokens=100,
        )
        with self._patch_provider(provider_start):
            await self._post_tutor({"action": "start"})

        provider_eval = StubProvider(
            [_eval_payload("pass", "正确。", "保温区。", "保温区问题？")],
            tokens=150,
        )
        with self._patch_provider(provider_eval):
            response = await self._post_tutor({"action": "answer", "answer": "助焊剂过早失活。"})

        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(await self._list_cards(), [])

    async def test_review_card_user_isolation(self):
        question = "预热区升温过快会怎样？"
        # 另一用户已有一张同 front 的卡
        async with self.factory.begin() as db:
            db.add(
                AnkiCard(
                    user_id=self.other,
                    front=question,
                    back="他人卡片",
                    source="manual",
                    tags="manual",
                    tags_source="manual",
                )
            )

        provider_start = StubProvider(
            [_question_payload("预热区升温速率 1-3°C/s。", question)],
            tokens=100,
        )
        with self._patch_provider(provider_start):
            await self._post_tutor({"action": "start"})

        provider_eval = StubProvider(
            [_eval_payload("partial", "不完整。", "预热区升温过快会让助焊剂过早挥发。", question)],
            tokens=150,
        )
        with self._patch_provider(provider_eval):
            response = await self._post_tutor({"action": "answer", "answer": "温度太高不好。"})

        self.assertEqual(response.status_code, 200, response.text)
        owner_cards = await self._list_cards(self.uid)
        other_cards = await self._list_cards(self.other)
        self.assertEqual(len(owner_cards), 1)
        self.assertEqual(owner_cards[0].user_id, self.uid)
        self.assertIn("不完整。", owner_cards[0].back)
        # 他人卡片保持不变，未被复用/覆盖
        self.assertEqual(len(other_cards), 1)
        self.assertEqual(other_cards[0].back, "他人卡片")
        self.assertEqual(other_cards[0].source, "manual")

    # --- today_tokens 只统计今日（UTC+8） --------------------------------------

    async def test_today_tokens_resets_after_utc8_midnight(self):
        # 东八区 2026-12-15 23:59 = UTC 15:59；东八区 2026-12-16 00:01 = UTC 16:01
        async with self.factory.begin() as db:
            db.add_all(
                [
                    LessonTutorTurn(
                        user_id=self.uid,
                        material_id=self.material,
                        chapter_id=self.chapter,
                        role="assistant",
                        kind="question",
                        content="昨天",
                        step=1,
                        tokens_used=100,
                        created_at=datetime(2026, 12, 15, 15, 59),
                    ),
                    LessonTutorTurn(
                        user_id=self.uid,
                        material_id=self.material,
                        chapter_id=self.chapter,
                        role="assistant",
                        kind="question",
                        content="今天",
                        step=1,
                        tokens_used=40,
                        created_at=datetime(2026, 12, 15, 16, 1),
                    ),
                ]
            )

        with patch(
            "app.services.lesson_tutor_service.utc_now_db",
            new=lambda: datetime(2026, 12, 15, 15, 30),
        ):
            before = await self._get_tutor()
        before_body = before.json()
        self.assertEqual(before_body["today"], "2026-12-15")
        self.assertEqual(before_body["today_tokens"], 100)

        with patch(
            "app.services.lesson_tutor_service.utc_now_db",
            new=lambda: datetime(2026, 12, 15, 16, 30),
        ):
            after = await self._get_tutor()
        after_body = after.json()
        self.assertEqual(after_body["today"], "2026-12-16")
        self.assertEqual(after_body["today_tokens"], 40)


if __name__ == "__main__":
    unittest.main()
