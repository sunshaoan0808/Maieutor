import tempfile
import unittest
from pathlib import Path
from unittest.mock import AsyncMock

from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.database import Base
from app.models.user import User
from app.services.search_cache_service import search_web_with_cache
from app.services.web_search import SearchProviderSettings, WebSearchResult


class SearchCacheServiceTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.tmpdir = tempfile.TemporaryDirectory()
        self.db_path = Path(self.tmpdir.name) / "search_cache.sqlite3"
        self.engine = create_async_engine(f"sqlite+aiosqlite:///{self.db_path}", future=True)
        async with self.engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
        self.sessionmaker = async_sessionmaker(self.engine, expire_on_commit=False)

    async def asyncTearDown(self):
        await self.engine.dispose()
        self.tmpdir.cleanup()

    async def _create_user(self, suffix: str = "a") -> int:
        async with self.sessionmaker() as session:
            user = User(
                username=f"search-user-{suffix}",
                email=f"search-{suffix}@example.com",
                hashed_password="hash",
                is_active=True,
            )
            session.add(user)
            await session.flush()
            user_id = int(user.id)
            await session.commit()
            return user_id

    async def test_search_web_with_cache_reuses_cached_results(self):
        user_id = await self._create_user()
        search_func = AsyncMock(
            return_value=[
                WebSearchResult(
                    title="Official Python documentation",
                    url="https://docs.python.org/3/?utm_source=test",
                    snippet="Official docs.",
                    source_provider="duckduckgo",
                )
            ]
        )
        settings = SearchProviderSettings(enabled=True, provider="local_fallback", fallback_enabled=True)

        async with self.sessionmaker() as session:
            first = await search_web_with_cache(
                "Python docs",
                db=session,
                user_id=user_id,
                limit=5,
                settings=settings,
                mode="local_fallback",
                search_func=search_func,
            )
            await session.commit()

        async with self.sessionmaker() as session:
            second = await search_web_with_cache(
                "python   docs",
                db=session,
                user_id=user_id,
                limit=5,
                settings=settings,
                mode="local_fallback",
                search_func=search_func,
            )

        self.assertEqual(search_func.await_count, 1)
        self.assertEqual(first[0].canonical_url, "https://docs.python.org/3")
        self.assertEqual(second[0].canonical_url, "https://docs.python.org/3")
        self.assertEqual(second[0].source_domain, "docs.python.org")

    async def test_search_web_with_cache_is_user_scoped(self):
        user_a = await self._create_user("a")
        user_b = await self._create_user("b")
        search_func = AsyncMock(
            return_value=[
                WebSearchResult(
                    title="Result",
                    url="https://example.com/a",
                    snippet="summary",
                    source_provider="bing",
                )
            ]
        )

        async with self.sessionmaker() as session:
            await search_web_with_cache("same query", db=session, user_id=user_a, search_func=search_func)
            await session.commit()

        async with self.sessionmaker() as session:
            await search_web_with_cache("same query", db=session, user_id=user_b, search_func=search_func)

        self.assertEqual(search_func.await_count, 2)

    async def test_keyless_auto_cache_ignores_tavily_only_knobs(self):
        user_id = await self._create_user("keyless")
        search_func = AsyncMock(
            return_value=[
                WebSearchResult(
                    title="FastAPI Docs",
                    url="https://fastapi.tiangolo.com/",
                    snippet="FastAPI framework.",
                    source_provider="exa",
                )
            ]
        )
        first_settings = SearchProviderSettings(
            enabled=False,
            provider="auto",
            tavily_api_key="",
            tavily_search_depth="basic",
            tavily_max_results=5,
            tavily_chunks_per_source=1,
            tavily_include_answer=False,
            tavily_include_raw_content=False,
            fallback_enabled=True,
        )
        changed_tavily_settings = SearchProviderSettings(
            enabled=False,
            provider="auto",
            tavily_api_key="",
            tavily_search_depth="advanced",
            tavily_max_results=10,
            tavily_chunks_per_source=5,
            tavily_include_answer=True,
            tavily_include_raw_content=True,
            fallback_enabled=True,
        )

        async with self.sessionmaker() as session:
            first = await search_web_with_cache(
                "FastAPI docs",
                db=session,
                user_id=user_id,
                limit=5,
                settings=first_settings,
                mode="auto",
                search_func=search_func,
            )
            await session.commit()

        async with self.sessionmaker() as session:
            second = await search_web_with_cache(
                "fastapi docs",
                db=session,
                user_id=user_id,
                limit=5,
                settings=changed_tavily_settings,
                mode="deep",
                search_func=search_func,
            )

        self.assertEqual(search_func.await_count, 1)
        self.assertEqual(first[0].url, second[0].url)

    async def test_paid_tavily_cache_respects_tavily_search_depth(self):
        user_id = await self._create_user("paid")
        search_func = AsyncMock(
            return_value=[
                WebSearchResult(
                    title="Paid Tavily Result",
                    url="https://example.com/tavily",
                    snippet="Deep search snippet.",
                    source_provider="tavily",
                )
            ]
        )
        basic_settings = SearchProviderSettings(
            enabled=True,
            provider="auto",
            tavily_api_key="tvly-secret",
            tavily_search_depth="basic",
            tavily_chunks_per_source=2,
        )
        advanced_settings = SearchProviderSettings(
            enabled=True,
            provider="auto",
            tavily_api_key="tvly-secret",
            tavily_search_depth="advanced",
            tavily_chunks_per_source=5,
        )

        async with self.sessionmaker() as session:
            await search_web_with_cache(
                "Paid query",
                db=session,
                user_id=user_id,
                limit=5,
                settings=basic_settings,
                mode="auto",
                search_func=search_func,
            )
            await session.commit()

        async with self.sessionmaker() as session:
            await search_web_with_cache(
                "Paid query",
                db=session,
                user_id=user_id,
                limit=5,
                settings=advanced_settings,
                mode="auto",
                search_func=search_func,
            )

        self.assertEqual(search_func.await_count, 2)


if __name__ == "__main__":
    unittest.main()
