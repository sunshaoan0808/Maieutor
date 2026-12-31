import unittest
from unittest.mock import AsyncMock

from fastapi import HTTPException
from sqlalchemy import text
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.database import Base
from app.models.chat import ChatProject, ChatProjectMaterial
from app.models.material import Material
from app.services.context_store import L0, L1, ContextItem, KeywordContextStore
from app.services.material_retrieval_backend import MaterialChunkHit
from app.services.retrieval_router import RetrievalHit, RetrievalRouter


class _FakeMaterialBackend:
    def __init__(self, hits=None, error=None):
        self.hits = list(hits or [])
        self.error = error
        self.calls = []

    async def search(self, query, *, scope, top_k=8):
        self.calls.append((query, scope, top_k))
        if self.error:
            raise self.error
        return self.hits[:top_k]


class _FakeContextStore:
    def __init__(self, items=None):
        self.items = list(items or [])
        self.calls = []

    async def retrieve(self, *args, **kwargs):
        self.calls.append((args, kwargs))
        return self.items

    async def load_tiered(self, *args, **kwargs):
        return ""


class _FakeDb:
    async def execute(self, _stmt):
        raise AssertionError("Unexpected database access")


class RetrievalRouterTests(unittest.IsolatedAsyncioTestCase):
    async def test_note_scope_filters_owner_hits_after_bounded_ranking(self):
        store = _FakeContextStore([
            ContextItem("note", 1, "out of scope", "private", 1.0),
            ContextItem("note", 2, "in scope", "expected", 0.8),
        ])
        router = RetrievalRouter(_FakeDb(), context_store=store)
        hits = await router._search_context_store("topic", 7, "note", 2, allowed_ids=[2])
        self.assertEqual([hit.source_id for hit in hits], [2])
        self.assertEqual(await router._search_context_store("topic", 7, "note", 2, allowed_ids=[]), [])

    async def test_material_scope_and_chunk_provenance_are_preserved(self):
        backend = _FakeMaterialBackend([
            MaterialChunkHit(
                text="relevant chunk",
                score=0.8,
                material_id=7,
                material_title="RAG",
                chunk_index=3,
                source="material:7#chunk:3",
                backend="hybrid",
                backend_scores={"chroma": 0.9, "keyword": 2.0},
                backend_ranks={"chroma": 1, "keyword": 2},
            )
        ])
        router = RetrievalRouter(
            _FakeDb(), material_backend=backend, context_store=_FakeContextStore()
        )

        hits = await router.search(
            "RRF",
            user_id=42,
            source_types=("material",),
            material_ids=[7, 8],
            material_id_min=5,
            material_id_max=9,
            project_id=11,
            top_k=4,
        )

        self.assertEqual(len(hits), 1)
        self.assertEqual(hits[0].key, "material:7:chunk:3")
        self.assertEqual(hits[0].metadata["source"], "material:7#chunk:3")
        self.assertEqual(hits[0].score, 1.0)
        self.assertEqual(hits[0].metadata["raw_backend_score"], 0.8)
        self.assertEqual(hits[0].metadata["score_normalization"], "per_query_max")
        self.assertEqual(hits[0].to_material_chunk()["backend"], "hybrid")
        _, scope, requested_k = backend.calls[0]
        self.assertEqual(scope.user_id, 42)
        self.assertEqual(list(scope.material_ids), [7, 8])
        self.assertEqual(scope.material_id_min, 5)
        self.assertEqual(scope.material_id_max, 9)
        self.assertEqual(scope.project_id, 11)
        self.assertEqual(requested_k, 4)

    async def test_cross_source_rrf_treats_material_as_one_source(self):
        router = RetrievalRouter(
            _FakeDb(), material_backend=_FakeMaterialBackend(), context_store=_FakeContextStore()
        )
        material = RetrievalHit(
            source_type="material",
            source_id=1,
            title="doc",
            excerpt="chunk",
            score=0.03,
            metadata={
                "material_id": 1,
                "chunk_index": 0,
                "backend_scores": {"chroma": 0.9, "keyword": 2.1},
            },
        )
        note = RetrievalHit("note", 2, "note", "text", 4.0)
        memory = RetrievalHit("memory", 3, "memory", "text", 3.0)
        router._search_materials = AsyncMock(return_value=[material])
        router._search_context_store = AsyncMock(return_value=[note])
        router._search_memories = AsyncMock(return_value=[memory])

        response = await router.search_with_diagnostics(
            "query",
            user_id=1,
            source_types=("material", "note", "memory"),
            top_k=5,
        )

        self.assertEqual(response.diagnostics.fusion, "rrf")
        self.assertEqual(len(response.hits), 3)
        material_hit = next(hit for hit in response.hits if hit.source_type == "material")
        self.assertEqual(material_hit.metadata["source_ranks"], {"material": 1})
        self.assertEqual(material_hit.metadata["backend_scores"], {"chroma": 0.9, "keyword": 2.1})

    async def test_one_source_failure_degrades_locally(self):
        router = RetrievalRouter(
            _FakeDb(), material_backend=_FakeMaterialBackend(), context_store=_FakeContextStore()
        )
        router._search_materials = AsyncMock(side_effect=RuntimeError("chroma unavailable"))
        router._search_context_store = AsyncMock(
            return_value=[RetrievalHit("note", 1, "title", "body", 1.0)]
        )

        response = await router.search_with_diagnostics(
            "query", user_id=1, source_types=("material", "note"), top_k=3
        )

        self.assertEqual([hit.source_type for hit in response.hits], ["note"])
        self.assertEqual(response.diagnostics.degraded_sources, {"material": "RuntimeError"})
        self.assertEqual(response.diagnostics.fusion, "direct")

    async def test_material_miss_is_success_and_does_not_retry_or_return_recent_items(self):
        store = _FakeContextStore([ContextItem("material", 7, "Recent", "unrelated", 0.3)])
        router = RetrievalRouter(_FakeDb(), material_backend=_FakeMaterialBackend(), context_store=store)
        response = await router.search_with_diagnostics("missing", user_id=42, source_types=("material",))
        self.assertEqual(response.hits, [])
        self.assertEqual(response.diagnostics.successful_sources, ("material",))
        self.assertEqual(response.diagnostics.degraded_sources, {})
        self.assertEqual(response.diagnostics.fallback_sources, {})
        self.assertEqual(await router.search("missing", user_id=42, source_types=("material",)), [])
        self.assertEqual(store.calls, [])

    async def test_material_failure_without_evidence_is_not_a_normal_miss(self):
        backend = _FakeMaterialBackend(error=TimeoutError("private query text"))
        store = _FakeContextStore()
        router = RetrievalRouter(_FakeDb(), material_backend=backend, context_store=store)
        with self.assertLogs("app.services.retrieval_router", level="WARNING") as log:
            response = await router.search_with_diagnostics("query", user_id=42, source_types=("material",))
            store.retrieve = AsyncMock(side_effect=RuntimeError("private fallback text"))
            with self.assertRaises(HTTPException) as error:
                await router.search("query", user_id=42, source_types=("material",))
        self.assertEqual(response.hits, [])
        self.assertEqual(response.diagnostics.successful_sources, ())
        self.assertEqual(response.diagnostics.degraded_sources, {"material": "TimeoutError"})
        self.assertEqual(response.diagnostics.fallback_sources, {"material": "keyword_sql"})
        self.assertEqual(error.exception.status_code, 503)
        self.assertEqual(error.exception.detail["source"], "material")
        self.assertTrue(error.exception.detail["degraded"])
        self.assertNotIn("private", str(log.output) + str(error.exception.detail))

    async def test_failed_chunk_lookup_falls_back_to_scoped_keyword_previews_with_sources(self):
        engine = create_async_engine("sqlite+aiosqlite:///:memory:")
        self.addAsyncCleanup(engine.dispose)
        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all, tables=[
                Material.__table__, ChatProject.__table__, ChatProjectMaterial.__table__,
            ])
        async with async_sessionmaker(engine, expire_on_commit=False)() as db:
            db.add_all([
                ChatProject(id=1, user_id=42, name="project"),
                *[Material(id=i, user_id=99 if i == 5 else 42, title=str(i), content="RRF ranking")
                  for i in range(1, 6)],
                *[ChatProjectMaterial(project_id=1, material_id=i) for i in (1, 2, 3, 5)],
            ])
            await db.flush()
            # No chunk manifest tables: exercise real SQL error recovery, then keyword SQL.
            router = RetrievalRouter(db, context_store=KeywordContextStore())
            response = await router.search_with_diagnostics(
                "RRF", user_id=42, source_types=("material",), material_ids=[1, 2, 4, 5],
                material_id_min=2, project_id=1,
            )
            self.assertEqual(response.diagnostics.degraded_sources, {"material": "OperationalError"})
            self.assertEqual(response.diagnostics.fallback_sources, {"material": "keyword_sql"})
            self.assertEqual([hit.source_id for hit in response.hits], [2])
            hit = response.hits[0]
            self.assertEqual(hit.to_dict()["source"], "material:2")
            self.assertTrue(hit.metadata["degraded"])
            chunk = hit.to_material_chunk()
            self.assertTrue(chunk["degraded"])
            self.assertEqual(chunk["retrieval_mode"], "keyword_sql")
            self.assertEqual(chunk["chunk_id"], "material:2")
            self.assertEqual(chunk["text"], "RRF ranking")
            self.assertEqual(await db.scalar(text("select 1")), 1)

    async def test_empty_material_query_returns_recent_context_store_materials(self):
        store = _FakeContextStore(
            [
                ContextItem(
                    source_type="material",
                    source_id=12,
                    title="Recent material",
                    excerpt="recent preview",
                    score=0.1,
                )
            ]
        )
        backend = _FakeMaterialBackend(error=AssertionError("semantic backend should not run"))
        router = RetrievalRouter(_FakeDb(), material_backend=backend, context_store=store)

        hits = await router.search(
            "", user_id=9, source_types=("material",), top_k=3
        )

        self.assertEqual(len(hits), 1)
        self.assertEqual(hits[0].source_id, 12)
        self.assertEqual(hits[0].metadata["backend"], "context_store")
        self.assertEqual(hits[0].metadata["source"], "material:12")
        self.assertEqual(backend.calls, [])
        self.assertEqual(store.calls[0][1]["source_types"], ("material",))

    async def test_sql_failure_in_one_source_rolls_back_only_its_savepoint(self):
        engine = create_async_engine("sqlite+aiosqlite:///:memory:")
        sessions = async_sessionmaker(engine, expire_on_commit=False)
        try:
            async with sessions() as db:
                router = RetrievalRouter(
                    db,
                    material_backend=_FakeMaterialBackend(),
                    context_store=_FakeContextStore(),
                )

                async def failing_note(*_args, **_kwargs):
                    await db.execute(text("select * from definitely_missing_router_table"))
                    return []

                async def healthy_state(*_args, **_kwargs):
                    value = await db.scalar(text("select 1"))
                    self.assertEqual(value, 1)
                    return [RetrievalHit("learner_state", 1, "state", "ok", 1.0)]

                router._search_context_store = failing_note
                router._search_learner_state = healthy_state

                response = await router.search_with_diagnostics(
                    "query",
                    user_id=1,
                    source_types=("note", "learner_state"),
                    top_k=3,
                )

                self.assertEqual(response.diagnostics.degraded_sources, {"note": "OperationalError"})
                self.assertEqual([hit.source_type for hit in response.hits], ["learner_state"])
                self.assertEqual(await db.scalar(text("select 1")), 1)
        finally:
            await engine.dispose()

    async def test_l0_loading_uses_title_without_database_access(self):
        router = RetrievalRouter(
            _FakeDb(), material_backend=_FakeMaterialBackend(), context_store=_FakeContextStore()
        )
        router._search_context_store = AsyncMock(
            return_value=[RetrievalHit("note", 1, "Title", "Excerpt", 1.0, level=L1)]
        )

        hits = await router.search(
            "query", user_id=1, source_types=("note",), top_k=1, load_level=L0
        )

        self.assertEqual(hits[0].excerpt, "Title")
        self.assertEqual(hits[0].level, L0)


if __name__ == "__main__":
    unittest.main()
