"""Memory V2 invariants: provenance, lifecycle, privacy, recall and fail-open gates."""
import asyncio
import json
import tempfile
import unittest
from dataclasses import replace
from datetime import datetime, timedelta
from pathlib import Path
from unittest.mock import AsyncMock, patch

import httpx
from sqlalchemy import delete, func, select, update
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

import app.models
from app.config import settings
from app.database import Base
from app.models.chat import ChatConversation, ChatMessage
from app.models.coach import CoachPreference
from app.models.memory import ConversationSummary, MemoryDeclaration, UserMemory
from app.models.understanding import UnderstandingPreference
from app.models.user import User
from app.services.context_builder import ContextBuilder, ContextItem, add_personal_context
from app.services.context_policy import ContextRequest
from app.services.memory_context_service import select_memory_context
from app.services.memory_decision_service import MemoryDecisions, decide_memory_candidates
from app.services.memory_index_worker import sync_user_memory_index
from app.services.memory_retrieval_service import recall_history, semantic_candidates, excerpt_content
from app.services.memory_source_service import source_documents

NOW = datetime(2026, 10, 25, 8)


class FakeIndex:
    def __init__(self, hits=()):
        self.hits = list(hits)
        self.entries = {}
        self.upserts = []

    async def query(self, **kwargs):
        return self.hits

    async def metadata(self, user_id):
        return dict(self.entries)

    async def upsert(self, user_id, doc):
        self.upserts.append(doc.source)
        self.entries[f"{user_id}:{doc.source}"] = doc.metadata(user_id)

    async def purge_user(self, user_id):
        self.entries = {key: value for key, value in self.entries.items()
                        if not key.startswith(f"{user_id}:")}

    async def delete_version(self, user_id, doc, collection=None):
        key = f"{user_id}:{doc.source}"
        if self.entries.get(key, {}).get("source_version") == doc.version:
            self.entries.pop(key, None)

    async def delete_ids(self, ids):
        for key in ids:
            self.entries.pop(key, None)


class MemoryV2Tests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.engine = create_async_engine(f"sqlite+aiosqlite:///{Path(self.tmp.name) / 'memory.db'}")
        async with self.engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
        self.factory = async_sessionmaker(self.engine, expire_on_commit=False)
        async with self.factory() as db:
            db.add_all([User(id=i, username=f"v2-{i}", email=f"v2-{i}@example.invalid",
                             hashed_password="x") for i in (1, 2)])
            await db.commit()
        self.flags = patch.multiple(settings, MEMORY_SEMANTIC_ENABLED=False, MEMORY_DECISION_MODE="off")
        self.flags.start()

    async def asyncTearDown(self):
        self.flags.stop()
        await self.engine.dispose()
        self.tmp.cleanup()

    async def memory(self, db, key="preference", value="brief explanations", **kw):
        row = UserMemory(user_id=kw.pop("user_id", 1), memory_key=key, memory_value=value,
                         review_status=kw.pop("review_status", "confirmed"),
                         status=kw.pop("status", "active"), **kw)
        db.add(row)
        await db.flush()
        return row

    async def conversation(self, db, owner=1, text="dependency lifecycle", role="user"):
        conv = ChatConversation(user_id=owner, title="FastAPI")
        db.add(conv)
        await db.flush()
        message = ChatMessage(conversation_id=conv.id, role=role, content=text, status="completed")
        db.add(message)
        await db.flush()
        return conv, message

    async def indexed(self, db, sources, request=None):
        docs = await source_documents(db, 1, request or ContextRequest("", now=NOW), sources=sources)
        return [{"source": doc.source, "source_version": doc.version, "score": 0.95} for doc in docs]

    async def test_semantic_paraphrase_is_not_removed_by_keyword_gate(self):
        async with self.factory() as db:
            memory = await self.memory(db)
            hits = await self.indexed(db, [f"memory:{memory.id}"])
            with patch.object(settings, "MEMORY_SEMANTIC_ENABLED", True), patch(
                "app.services.memory_embedding_service.get_memory_index", return_value=FakeIndex(hits)):
                rows = await select_memory_context(db, 1, ContextRequest("conciseness", now=NOW))
            self.assertEqual([r["id"] for r in rows], [memory.id])
            self.assertIn("semantic", rows[0]["retrieved_by"])

    async def test_stale_semantic_vector_cannot_revive_an_old_value(self):
        async with self.factory() as db:
            memory = await self.memory(db)
            hits = await self.indexed(db, [f"memory:{memory.id}"])
            await db.execute(update(UserMemory).where(UserMemory.id == memory.id)
                             .values(memory_value="new preference").execution_options(synchronize_session=False))
            with patch.object(settings, "MEMORY_SEMANTIC_ENABLED", True), patch(
                "app.services.memory_embedding_service.get_memory_index", return_value=FakeIndex(hits)):
                rows = await select_memory_context(db, 1, ContextRequest("conciseness", now=NOW))
            self.assertEqual(rows, [])

    async def test_semantic_hits_obey_owner_review_expiry_and_future_declarations(self):
        async with self.factory() as db:
            rows = [await self.memory(db, key="other", user_id=2),
                    await self.memory(db, key="pending", status="staged", review_status="staged"),
                    await self.memory(db, key="expired", expires_at=NOW-timedelta(days=1)),
                    await self.memory(db, key="future")]
            db.add(MemoryDeclaration(user_id=1, memory_id=rows[-1].id, subject="user",
                predicate="preference", value="future", observed_at=NOW,
                valid_from=NOW+timedelta(days=1), review_status="confirmed", source_type="manual"))
            await db.flush()
            hits = [{"source": f"memory:{row.id}", "source_version": "stale", "score": 1} for row in rows]
            with patch.object(settings, "MEMORY_SEMANTIC_ENABLED", True), patch(
                "app.services.memory_embedding_service.get_memory_index", return_value=FakeIndex(hits)):
                candidates, _ = await semantic_candidates(db, 1, ContextRequest("conciseness", now=NOW), kinds=("memory",))
            self.assertEqual(candidates, [])

    async def test_deleted_source_is_not_returned_from_index(self):
        async with self.factory() as db:
            row = await self.memory(db)
            hits = await self.indexed(db, [f"memory:{row.id}"])
            await db.execute(delete(UserMemory).where(UserMemory.id == row.id))
            with patch.object(settings, "MEMORY_SEMANTIC_ENABLED", True), patch(
                "app.services.memory_embedding_service.get_memory_index", return_value=FakeIndex(hits)):
                candidates, _ = await semantic_candidates(db, 1, ContextRequest("brief", now=NOW), kinds=("memory",))
            self.assertFalse(candidates)

    async def test_old_raw_match_survives_recent_unrelated_volume(self):
        async with self.factory() as db:
            conv, old = await self.conversation(db, text="needle dependency confusion")
            db.add_all([ChatMessage(conversation_id=conv.id, role="user",
                content="unrelated chatter", status="completed") for _ in range(520)])
            await db.flush()
            hits, _ = await recall_history(db, 1, ContextRequest("needle", now=NOW), current_id=conv.id)
            self.assertIn(f"message:{old.id}", [h.document.source for h in hits])

    async def test_cross_conversation_toggle_and_owner_are_checked_for_raw_hits(self):
        async with self.factory() as db:
            current, _ = await self.conversation(db, text="current")
            other, target = await self.conversation(db, text="needle")
            foreign, secret = await self.conversation(db, owner=2, text="needle secret")
            db.add(CoachPreference(user_id=1, cross_conversation_enabled=False))
            await db.flush()
            docs = await source_documents(db, 1, ContextRequest("needle", now=NOW),
                sources=[f"message:{target.id}", f"message:{secret.id}"], current_id=current.id)
            self.assertFalse(docs)

    async def test_pending_digest_does_not_hide_latest_raw_message(self):
        async with self.factory() as db:
            conv, message = await self.conversation(db, text="needle latest correction")
            hits, _ = await recall_history(db, 1, ContextRequest("needle", now=NOW), current_id=conv.id)
            self.assertIn(f"message:{message.id}", [h.document.source for h in hits])

    async def test_summary_and_raw_preserve_separate_epistemic_types(self):
        async with self.factory() as db:
            conv, message = await self.conversation(db, text="needle", role="assistant")
            summary = ConversationSummary(user_id=1, conversation_id=conv.id, summary="needle summary")
            db.add(summary)
            await db.flush()
            docs = await source_documents(db, 1, ContextRequest("", now=NOW),
                sources=[f"message:{message.id}", f"summary:{summary.id}"])
            self.assertEqual({d.content["epistemic_type"] for d in docs},
                             {"assistant_output", "generated_summary"})

    async def test_query_centered_excerpt_finds_detail_after_long_prefix(self):
        async with self.factory() as db:
            conv, message = await self.conversation(db, text="x" * 8000 + " needle dependency " + "y" * 2000)
            docs = await source_documents(db, 1, ContextRequest("", now=NOW), sources=[f"message:{message.id}"])
            snippet = excerpt_content(docs[0], "needle", max_chars=320)
            self.assertIn("needle", snippet["text"])
            self.assertGreater(snippet["excerpt_start"], 7000)

    async def test_correction_during_gate_refreshes_value_and_ignores_old_exclusion(self):
        async with self.factory() as db:
            row = await self.memory(db, key="needle", value="needle old preference")
            row_id = row.id
            await db.commit()
            async def mutate(*args, **kwargs):
                async with self.factory() as update_db:
                    await update_db.execute(update(UserMemory).where(UserMemory.id == row_id)
                                            .values(memory_value="needle corrected preference"))
                    await update_db.commit()
                return MemoryDecisions(actions={f"memory:{row_id}": "exclude"})
            with patch("app.services.memory_decision_service.decide_memory_candidates", side_effect=mutate):
                builder = ContextBuilder()
                await add_personal_context(builder, db, 1, ContextRequest("needle", now=NOW))
            values = [item.content["value"] for item in builder.items if item.kind == "memory"]
            self.assertEqual(values, ["needle corrected preference"])

    async def test_deletion_during_gate_drops_candidate(self):
        async with self.factory() as db:
            row = await self.memory(db, key="needle", value="needle old")
            row_id = row.id
            await db.commit()
            async def mutate(*args, **kwargs):
                async with self.factory() as update_db:
                    await update_db.execute(delete(UserMemory).where(UserMemory.id == row_id))
                    await update_db.commit()
                return MemoryDecisions()
            with patch("app.services.memory_decision_service.decide_memory_candidates", side_effect=mutate):
                builder = ContextBuilder()
                await add_personal_context(builder, db, 1, ContextRequest("needle", now=NOW))
            self.assertFalse([item for item in builder.items if item.kind == "memory"])

    async def test_background_sync_skips_unchanged_and_purges_deleted(self):
        async with self.factory() as db:
            row = await self.memory(db)
            row_id = row.id
            await db.commit()
        index = FakeIndex()
        first = await sync_user_memory_index(self.factory, 1, index=index, max_upserts=20)
        second = await sync_user_memory_index(self.factory, 1, index=index, max_upserts=20)
        self.assertEqual(first["upserts"], 1)
        self.assertEqual(second["upserts"], 0)
        async with self.factory() as db:
            await db.execute(delete(UserMemory).where(UserMemory.id == row_id))
            await db.commit()
        third = await sync_user_memory_index(self.factory, 1, index=index)
        self.assertEqual(third["deleted"], 1)
        self.assertFalse(index.entries)

    async def test_index_sync_pages_beyond_first_200_and_respects_budget(self):
        async with self.factory() as db:
            db.add_all([UserMemory(user_id=1, memory_key=f"k{i}", memory_value=f"value {i}",
                review_status="confirmed", status="active") for i in range(205)])
            await db.commit()
        index = FakeIndex()
        result = await sync_user_memory_index(self.factory, 1, index=index, max_upserts=5)
        self.assertEqual(result["scanned"], 205)
        self.assertEqual(result["upserts"], 5)
        again = await sync_user_memory_index(self.factory, 1, index=index, max_upserts=5)
        self.assertEqual(again["upserts"], 5)
        self.assertEqual(len(index.entries), 10)

    async def test_covered_history_is_not_loaded_but_remains_available(self):
        from app.services.coach_chat_store import load_coach_history
        async with self.factory() as db:
            conv, first = await self.conversation(db, text="needle original")
            newer = ChatMessage(conversation_id=conv.id, role="user", content="latest", status="completed")
            db.add(newer)
            db.add(ConversationSummary(user_id=1, conversation_id=conv.id, summary="old digest",
                                       covers_until_message_id=first.id))
            await db.flush()
            history = await load_coach_history(db, 1, conv.id)
            self.assertEqual([m.id for m in history], [newer.id])
            source = await source_documents(db, 1, ContextRequest("", now=NOW), sources=[f"message:{first.id}"])
            self.assertEqual(source[0].content["text"], "needle original")

    async def test_shadow_keeps_baseline_memory_limit(self):
        async with self.factory() as db:
            for i in range(4):
                await self.memory(db, key=f"needle-{i}", value="needle")
            with patch.object(settings, "MEMORY_DECISION_MODE", "off"):
                baseline = ContextBuilder()
                await add_personal_context(baseline, db, 1, ContextRequest("needle", now=NOW), memory_limit=1)
            with patch.object(settings, "MEMORY_DECISION_MODE", "shadow"), patch(
                "app.services.memory_decision_service.decide_memory_candidates", new_callable=AsyncMock,
                return_value=MemoryDecisions()):
                shadow = ContextBuilder()
                await add_personal_context(shadow, db, 1, ContextRequest("needle", now=NOW), memory_limit=1)
            self.assertEqual([item.source for item in baseline.items], [item.source for item in shadow.items])
            self.assertEqual(len([item for item in shadow.items if item.kind == "memory"]), 1)

    async def test_worker_skips_unconfigured_embedding_without_touching_users(self):
        from app.services.memory_index_worker import MemoryIndexWorker
        with patch.object(settings, "MEMORY_SEMANTIC_ENABLED", True), patch(
            "app.services.memory_embedding_service.get_memory_index") as index, patch(
            "app.services.memory_index_worker.sync_user_memory_index", new_callable=AsyncMock) as sync:
            index.return_value.configuration.return_value.enabled = False
            result = await MemoryIndexWorker(self.factory).run_once()
        self.assertEqual(result, {"status": "unconfigured", "upserts": 0})
        sync.assert_not_awaited()

    async def test_worker_stops_cycle_on_provider_failure(self):
        from app.services.memory_index_worker import MemoryIndexWorker
        with patch.object(settings, "MEMORY_SEMANTIC_ENABLED", True), patch(
            "app.services.memory_embedding_service.get_memory_index") as index, patch(
            "app.services.memory_index_worker.sync_user_memory_index", new_callable=AsyncMock,
            side_effect=RuntimeError("provider unavailable")) as sync:
            index.return_value.configuration.return_value.enabled = True
            result = await MemoryIndexWorker(self.factory).run_once()
        self.assertEqual(sync.await_count, 1)
        self.assertEqual(result["status"], "degraded")

    async def test_optional_sources_share_one_budget_and_keep_sql_results(self):

        async with self.factory() as db:
            await self.memory(db, key="needle", value="needle current preference")
            calls = []
            class SlowIndex(FakeIndex):
                async def query(self, **kwargs):
                    calls.append(kwargs["kinds"])
                    await asyncio.sleep(0.2)
                    return []
            with patch.multiple(settings, MEMORY_SEMANTIC_ENABLED=True,
                                MEMORY_CONTEXT_IO_BUDGET_SECONDS=0.05), patch(
                "app.services.memory_embedding_service.get_memory_index", return_value=SlowIndex()):
                builder = ContextBuilder()
                await add_personal_context(builder, db, 1, ContextRequest("上次 needle", now=NOW))
            self.assertEqual(len(calls), 1)
            self.assertTrue([item for item in builder.items if item.kind == "memory"])
            self.assertEqual(builder.source_diagnostics["memory"]["semantic"]["status"], "degraded")

    async def test_empty_summary_does_not_hide_unsummarized_originals(self):
        from app.services.coach_chat_store import load_coach_history
        async with self.factory() as db:
            conv, message = await self.conversation(db)
            db.add(ConversationSummary(user_id=1, conversation_id=conv.id, summary="",
                                       covers_until_message_id=message.id))
            await db.flush()
            self.assertEqual([row.id for row in await load_coach_history(db, 1, conv.id)], [message.id])

    async def test_account_disabled_during_embedding_cannot_recreate_projection(self):
        async with self.factory() as db:
            await self.memory(db)
            await db.commit()
        factory = self.factory
        class DisableDuringEmbedding(FakeIndex):
            async def upsert(self, user_id, doc):
                await super().upsert(user_id, doc)
                async with factory() as db:
                    await db.execute(update(User).where(User.id == user_id).values(is_active=False))
                    await db.commit()
        index = DisableDuringEmbedding()
        await sync_user_memory_index(self.factory, 1, index=index)
        self.assertFalse(index.entries)

    async def test_simple_query_skips_graph_but_associative_query_uses_it(self):

        from app.services.understanding_context_service import understanding_context
        async with self.factory() as db:
            db.add(UnderstandingPreference(user_id=1, consume_enabled=True, analysis_enabled=False))
            await db.flush()
            with patch.object(settings, "MEMORY_GRAPH_ON_DEMAND", True), patch(
                "app.services.understanding_context_service.search_episode_memory",
                new_callable=AsyncMock, return_value={}) as search:
                await understanding_context(db, 1, "解释矩阵")
                self.assertFalse(search.call_args.kwargs["use_graph"])
                await understanding_context(db, 1, "最近几次学习有哪些变化")
                self.assertTrue(search.call_args.kwargs["use_graph"])


class MemoryDecisionTests(unittest.IsolatedAsyncioTestCase):
    def item(self, source="memory:1", **kwargs):
        return ContextItem(source, "memory", {"value": "short explanations"}, priority=70, **kwargs)

    async def call(self, handler, *, mode="active", items=None):
        with patch.multiple(settings, MEMORY_DECISION_MODE=mode, TYPESAFE_API_KEY="test-secret"):
            async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
                return await decide_memory_candidates("explain briefly", items or [self.item()], client=client)

    def response(self, request, relevance=0.95, conflict=0.05, more=0.05):
        payload = json.loads(request.content)
        self.assertEqual(str(request.url), "https://api.typesafe.ai/v1/systemone")
        answers = {}
        for key in payload["questions"]:
            value = more if key == "needs_more" else conflict if key.endswith("_conflict") else relevance
            answers[key] = {"type": "noul", "noul": value}
        return httpx.Response(200, json={"model": "jev-test", "answers": answers})

    async def test_typed_batch_contract_and_include(self):
        result = await self.call(self.response)
        self.assertEqual(result.actions, {"memory:1": "include"})
        self.assertFalse(result.needs_deep_recall)

    async def test_shadow_records_without_filtering(self):
        result = await self.call(lambda request: self.response(request, relevance=0.01), mode="shadow")
        self.assertEqual(result.actions, {})
        self.assertFalse(result.needs_deep_recall)
        self.assertIn("actions", result.diagnostics)

    async def test_all_excluded_preserves_evidence_for_review(self):
        result = await self.call(lambda request: self.response(request, relevance=0.01))
        self.assertEqual(result.actions, {"memory:1": "review"})
        self.assertTrue(result.needs_deep_recall)

    async def test_conflict_is_preserved_for_deep_reasoning(self):
        result = await self.call(lambda request: self.response(request, conflict=0.95))
        self.assertEqual(result.actions["memory:1"], "review")
        self.assertTrue(result.needs_deep_recall)

    async def test_invalid_response_preserves_baseline_without_sensitive_error(self):
        result = await self.call(lambda request: httpx.Response(200, json={"secret": "private text"}))
        self.assertEqual(result.actions, {})
        self.assertEqual(result.diagnostics["status"], "degraded")
        self.assertNotIn("private text", json.dumps(result.diagnostics))
        self.assertNotIn("test-secret", json.dumps(result.diagnostics))

    async def test_nan_probability_is_rejected(self):
        result = await self.call(lambda request: self.response(request, relevance=float("nan")))
        self.assertEqual(result.actions, {})
        self.assertEqual(result.diagnostics["status"], "degraded")

    async def test_timeout_preserves_baseline(self):
        async def slow(request):
            await asyncio.sleep(0.2)
            return self.response(request)
        with patch.object(settings, "MEMORY_DECISION_TIMEOUT_SECONDS", 0.05):
            result = await self.call(slow)
        self.assertEqual(result.actions, {})
        self.assertEqual(result.diagnostics["error_type"], "TimeoutError")

    async def test_corrections_and_hypothesis_counterevidence_never_go_to_gate(self):
        protected = [ContextItem("h:1", "hypothesis", {"counter": ["important"]}),
                     ContextItem("c:1", "correction", {"text": "wrong"}, priority=100)]
        result = await self.call(lambda request: self.fail("must not call provider"), items=protected)
        self.assertEqual(result.actions, {})
