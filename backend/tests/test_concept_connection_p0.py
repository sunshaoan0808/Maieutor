"""P0 concept connection: isolated DB, source gate, owner boundaries and no false mastery."""
import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch
from uuid import uuid4

from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.database import Base
from app.models.concept import ConceptAlias, ConceptEdge, ConceptSourceEvidence
from app.models.learning_event import LearningEvent
from app.models.learner_model import UserConceptState
from app.models.note import Note
from app.models.user import User
from app.services.concept_service import upsert_concept, add_edge, link_concept
from app.routers.concepts import (
    ConnectionStartRequest, ConnectionSubmitRequest,
    start_connection_practice, submit_connection_practice, undo_connection_practice,
)
from app.services.concept_connection_practice import (
    ATTEMPT_EVENT,
    create_connection_card,
    revoke_connection_attempt,
    submit_connection_answer,
)


class ConceptConnectionP0Tests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.engine = create_async_engine(
            f"sqlite+aiosqlite:///{Path(self.tmp.name) / 'concept-p0.sqlite3'}",
        )
        async with self.engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
        self.sessions = async_sessionmaker(self.engine, expire_on_commit=False)
        self.owner = await self._user("owner")
        self.other = await self._user("other")

    async def asyncTearDown(self):
        await self.engine.dispose()
        self.tmp.cleanup()

    async def _user(self, name):
        async with self.sessions() as db:
            row = User(username=name, email=f"{name}@example.com",
                       hashed_password="hash", is_active=True)
            db.add(row)
            await db.flush()
            result = int(row.id)
            await db.commit()
            return result

    async def _graph(self, user_id, *, with_evidence=True):
        async with self.sessions() as db:
            prerequisite = await upsert_concept(db, user_id, "条件概率")
            target = await upsert_concept(db, user_id, "贝叶斯定理")
            added = await add_edge(db, user_id, prerequisite.id, target.id, "prerequisite_of")
            self.assertTrue(added)
            edge_id = await db.scalar(select(ConceptEdge.id).where(
                ConceptEdge.user_id == user_id,
                ConceptEdge.from_concept_id == prerequisite.id,
                ConceptEdge.to_concept_id == target.id,
            ))
            if with_evidence:
                note = Note(user_id=user_id, title="先修公式笔记", content="条件概率公式练习")
                db.add(note)
                await db.flush()
                await link_concept(db, user_id, prerequisite.id, "note", note.id, link_type="explains")
            await db.commit()
            return int(edge_id), int(prerequisite.id), int(target.id)

    async def test_no_graph_or_missing_source_returns_no_exercise(self):
        async with self.sessions() as db:
            empty = await create_connection_card(db, self.owner, "今天学贝叶斯定理", "cloze")
            self.assertFalse(empty["available"])
        await self._graph(self.owner, with_evidence=False)
        async with self.sessions() as db:
            missing = await create_connection_card(db, self.owner, "贝叶斯定理", "self_connect")
            self.assertFalse(missing["available"])
            self.assertIn("来源", missing["reason"])

    async def test_confirmed_edge_source_suffices_and_pending_edge_is_rejected(self):
        edge_id, prerequisite_id, _ = await self._graph(self.owner, with_evidence=False)
        async with self.sessions() as db:
            db.add(ConceptSourceEvidence(
                user_id=self.owner, concept_id=prerequisite_id, edge_id=edge_id,
                source_type='material', source_id=501, source_version=1,
                excerpt='先修知识的来源证据', confidence=0.93, review_status='confirmed',
            ))
            await db.commit()
        async with self.sessions() as db:
            valid = await create_connection_card(db, self.owner, '贝叶斯定理', 'explain')
            self.assertTrue(valid['available'])
            self.assertEqual(valid['evidence'][0]['kind'], 'confirmed_edge_source')
            edge = await db.scalar(select(ConceptEdge).where(ConceptEdge.id == edge_id))
            edge.review_status = 'pending'
            await db.commit()
        async with self.sessions() as db:
            invalid = await create_connection_card(db, self.owner, '贝叶斯定理', 'cloze')
            self.assertFalse(invalid['available'])

    async def test_verified_pair_supports_three_modes_only_one_at_a_time(self):
        edge_id, _, _ = await self._graph(self.owner)
        async with self.sessions() as db:
            for mode in ("explain", "self_connect", "cloze"):
                result = await create_connection_card(db, self.owner, "学习贝叶斯定理", mode)
                self.assertTrue(result["available"], mode)
                self.assertEqual(result["edge_id"], edge_id)
                self.assertEqual(result["mode"], mode)
                self.assertEqual(result["prerequisite"]["name"], "条件概率")
                self.assertEqual(result["target"]["name"], "贝叶斯定理")
                self.assertEqual(result["is_mastery_evidence"], False)
                self.assertTrue(result["evidence"])
                self.assertLessEqual(result["prompt"].count("。"), 2)
            no_match = await create_connection_card(db, self.owner, "从未学过的概念", "cloze")
            self.assertFalse(no_match["available"])
            wrong_owner = await create_connection_card(db, self.other, "贝叶斯定理", "cloze")
            self.assertFalse(wrong_owner["available"])

    async def test_cloze_exact_and_alias_correct_but_does_not_inflate_mastery(self):
        edge_id, prerequisite_id, _ = await self._graph(self.owner)
        async with self.sessions() as db:
            db.add(ConceptAlias(user_id=self.owner, concept_id=prerequisite_id,
                                alias="条件概率公式", alias_normalized="条件概率公式"))
            await db.commit()
        async with self.sessions() as db:
            baseline_rows = (await db.scalars(select(UserConceptState).where(
                UserConceptState.user_id == self.owner
            ))).all()
            baseline = {
                int(row.concept_id): (row.mastery_estimate, row.attempt_count, row.correct_count)
                for row in baseline_rows
            }
        for answer in ("“条件概率”", "条件概率公式"):
            async with self.sessions() as db:
                result = await submit_connection_answer(
                    db, self.owner, edge_id=edge_id, mode="cloze",
                    answer=answer, attempt_id=str(uuid4()),
                )
                self.assertEqual(result["verdict"], "correct")
                self.assertFalse(result["ai_used"])
                self.assertFalse(result["count_for_mastery"])
                await db.commit()
        async with self.sessions() as db:
            states = (await db.scalars(select(UserConceptState).where(
                UserConceptState.user_id == self.owner
            ))).all()
            actual = {
                int(row.concept_id): (row.mastery_estimate, row.attempt_count, row.correct_count)
                for row in states
            }
            self.assertEqual(actual, baseline)

    async def test_other_user_cannot_answer_or_revoke(self):
        edge_id, _, _ = await self._graph(self.owner)
        attempt_id = str(uuid4())
        async with self.sessions() as db:
            with self.assertRaises(ValueError):
                await submit_connection_answer(
                    db, self.other, edge_id=edge_id, mode="self_connect",
                    answer="条件概率是先修", attempt_id=attempt_id,
                )
            self.assertFalse(await revoke_connection_attempt(db, self.other, attempt_id))

    async def test_self_connect_does_not_guess_without_model_and_dedupes_retries(self):
        edge_id, _, _ = await self._graph(self.owner)
        attempt_id = str(uuid4())
        async with self.sessions() as db:
            first = await submit_connection_answer(
                db, self.owner, edge_id=edge_id, mode="self_connect",
                answer="条件概率是贝叶斯定理的先修", attempt_id=attempt_id,
                use_ai=False,
            )
            self.assertEqual(first["verdict"], "unverified")
            await db.commit()
        async with self.sessions() as db:
            repeated = await submit_connection_answer(
                db, self.owner, edge_id=edge_id, mode="self_connect",
                answer="错误的重复答案", attempt_id=attempt_id, use_ai=True,
            )
            self.assertEqual(repeated["event_id"], first["event_id"])
            self.assertEqual(repeated["answer"], first["answer"])
            rows = (await db.scalars(select(LearningEvent).where(
                LearningEvent.user_id == self.owner, LearningEvent.event_type == ATTEMPT_EVENT,
            ))).all()
            self.assertEqual(len(rows), 1)
            self.assertTrue(await revoke_connection_attempt(db, self.owner, attempt_id))
            await db.commit()
        async with self.sessions() as db:
            repeated_after_revoke = await submit_connection_answer(
                db, self.owner, edge_id=edge_id, mode="self_connect",
                answer="不能再写", attempt_id=attempt_id,
            )
            self.assertTrue(repeated_after_revoke["revoked"])
            self.assertEqual(repeated_after_revoke["event_id"], first["event_id"])

    async def test_model_graded_partially_with_validated_json(self):
        edge_id, _, _ = await self._graph(self.owner)
        provider = type("Provider", (), {})()
        provider.max_output_tokens = 800
        provider.chat = AsyncMock(return_value=json.dumps({
            "verdict": "partial", "feedback": "提到了基础，但还需解释先修方向。",
        }, ensure_ascii=False))
        with patch(
            "app.ai.factory.AIProviderFactory.create_provider",
            new_callable=AsyncMock, return_value=provider,
        ) as factory:
            async with self.sessions() as db:
                result = await submit_connection_answer(
                    db, self.owner, edge_id=edge_id, mode="self_connect",
                    answer="两者相关", attempt_id=str(uuid4()), use_ai=True,
                )
                self.assertEqual(result["verdict"], "partial")
                self.assertTrue(result["ai_used"])
                self.assertFalse(result["count_for_mastery"])
                await db.commit()
            factory.assert_awaited_once()
            self.assertEqual(provider.chat.await_count, 1)

    async def test_router_contract_creates_and_undoes_owned_attempt(self):
        edge_id, _, _ = await self._graph(self.owner)
        user = SimpleNamespace(id=self.owner)
        request_id = uuid4()
        async with self.sessions() as db:
            card = await start_connection_practice(
                ConnectionStartRequest(text='我在学贝叶斯定理', mode='cloze'), db, user,
            )
            self.assertTrue(card['available'])
            self.assertEqual(card['edge_id'], edge_id)
            result = await submit_connection_practice(
                ConnectionSubmitRequest(
                    edge_id=edge_id, mode='cloze', answer='条件概率',
                    attempt_id=request_id, use_ai=False,
                ), db, user,
            )
            self.assertEqual(result['verdict'], 'correct')
        async with self.sessions() as db:
            revoked = await undo_connection_practice(request_id, db, user)
            self.assertTrue(revoked['revoked'])
            duplicate = await submit_connection_practice(
                ConnectionSubmitRequest(
                    edge_id=edge_id, mode='cloze', answer='改变答案也不重复',
                    attempt_id=request_id, use_ai=False,
                ), db, user,
            )
            self.assertTrue(duplicate['revoked'])
            self.assertEqual(duplicate['event_id'], result['event_id'])

    async def test_unparseable_model_falls_back_to_unverified(self):
        edge_id, _, _ = await self._graph(self.owner)
        provider = type("Provider", (), {})()
        provider.max_output_tokens = 400
        provider.chat = AsyncMock(return_value="I cannot determine")
        with patch("app.ai.factory.AIProviderFactory.create_provider",
                   new_callable=AsyncMock, return_value=provider):
            async with self.sessions() as db:
                result = await submit_connection_answer(
                    db, self.owner, edge_id=edge_id, mode="self_connect",
                    answer="不确定", attempt_id=str(uuid4()), use_ai=True,
                )
                self.assertEqual(result["verdict"], "unverified")
                self.assertFalse(result["ai_used"])
                self.assertFalse(result["count_for_mastery"])
