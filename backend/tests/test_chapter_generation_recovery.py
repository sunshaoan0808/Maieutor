"""Startup recovery and pre-gen catch-up for chapter generation attempts."""
import tempfile
import unittest
from datetime import datetime
from pathlib import Path
from unittest.mock import AsyncMock, patch

from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

import app.models  # noqa: F401 - register all tables
from app.database import Base
from app.models.chapter_quiz import ChapterQuizAttempt
from app.models.material import Chapter, Material
from app.models.user import User
from app.services import chapter_challenge_service as challenge_service
from app.services import chapter_draw_service as draw_service
from app.services import chapter_quiz_service as quiz_service
from app.services.ai_budget_service import CST
from app.utils.utc import utc_now_db


class RecoveryTestBase(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.engine = create_async_engine(
            "sqlite+aiosqlite:///" + str(Path(self.temp.name) / "recovery.db")
        )
        async with self.engine.begin() as connection:
            await connection.run_sync(Base.metadata.create_all)
        self.factory = async_sessionmaker(self.engine, expire_on_commit=False)
        async with self.factory.begin() as db:
            owner = User(
                username="recovery-owner",
                email="recovery@example.test",
                hashed_password="h",
            )
            db.add(owner)
            await db.flush()
            self.uid = owner.id
            material = Material(user_id=owner.id, title="Physics")
            db.add(material)
            await db.flush()
            chapter = Chapter(
                material_id=material.id, title="Principles", content="content"
            )
            db.add(chapter)
            await db.flush()
            self.chapter = chapter.id

    async def asyncTearDown(self):
        await self.engine.dispose()
        self.temp.cleanup()

    async def _row(
        self, *, status="generating", source=None, token: str | None = "lease-1"
    ):
        async with self.factory.begin() as db:
            row = ChapterQuizAttempt(
                user_id=self.uid,
                chapter_id=self.chapter,
                attempt_id=f"att-{id(source)}-{status}-{token}",
                questions_json=[],
                answers_json={},
                wrong_question_ids_json={},
                source_json=source or {},
                status=status,
                lease_token=token,
                updated_at=utc_now_db(),
            )
            db.add(row)
            await db.flush()
            return row.id


class RecoveryTests(RecoveryTestBase):
    async def test_recovers_legacy_quiz_without_mode(self):
        source = {"chapter_id": self.chapter, "content": "x"}
        row_id = await self._row(source=source)
        with patch.object(
            quiz_service, "_submit_quiz_generation"
        ) as submit_quiz, patch.object(
            challenge_service, "_submit_challenge_generation"
        ) as submit_challenge, patch.object(
            draw_service, "_spawn_remaining_cards"
        ) as spawn_draw:
            from app.services.chapter_generation_recovery import (
                recover_abandoned_generations,
            )

            recovered = await recover_abandoned_generations(
                session_factory=self.factory
            )
        self.assertEqual(recovered, 1)
        submit_quiz.assert_called_once_with(row_id, self.uid, "lease-1", source)
        submit_challenge.assert_not_called()
        spawn_draw.assert_not_called()

    async def test_recovers_explicit_quiz_and_challenge(self):
        quiz_source = {"mode": "quiz", "content": "q"}
        ch_source = {"mode": "challenge", "content": "c"}
        quiz_id = await self._row(source=quiz_source, token="q-token")
        ch_id = await self._row(source=ch_source, token="c-token")
        with patch.object(
            quiz_service, "_submit_quiz_generation"
        ) as submit_quiz, patch.object(
            challenge_service, "_submit_challenge_generation"
        ) as submit_challenge:
            from app.services.chapter_generation_recovery import (
                recover_abandoned_generations,
            )

            recovered = await recover_abandoned_generations(
                session_factory=self.factory
            )
        self.assertEqual(recovered, 2)
        submit_quiz.assert_called_once_with(quiz_id, self.uid, "q-token", quiz_source)
        submit_challenge.assert_called_once_with(
            ch_id, self.uid, "c-token", ch_source
        )

    async def test_recovers_pending_draw_and_skips_other_states(self):
        pending_source = {
            "mode": "draw",
            "background_token": "bg-1",
            "generation_pending": True,
        }
        pending_id = await self._row(source=pending_source, token=None)
        await self._row(
            source={
                "mode": "draw",
                "background_token": "bg-2",
                "generation_pending": False,
            },
            token=None,
        )
        await self._row(
            source={"mode": "draw", "generation_pending": True}, token=None
        )
        await self._row(
            source={"mode": "draw_pregen", "target_count": 15}, token=None
        )
        await self._row(source={"mode": "quiz"}, status="ready", token=None)
        with patch.object(draw_service, "_spawn_remaining_cards") as spawn_draw, patch.object(
            quiz_service, "_submit_quiz_generation"
        ) as submit_quiz:
            from app.services.chapter_generation_recovery import (
                recover_abandoned_generations,
            )

            recovered = await recover_abandoned_generations(
                session_factory=self.factory
            )
        self.assertEqual(recovered, 1)
        spawn_draw.assert_called_once_with(pending_id, self.uid, "bg-1")
        submit_quiz.assert_not_called()

    async def test_skips_rows_without_lease_token(self):
        await self._row(source={"content": "no mode"}, token=None)
        await self._row(source={"mode": "challenge"}, token=None)
        with patch.object(
            quiz_service, "_submit_quiz_generation"
        ) as submit_quiz, patch.object(
            challenge_service, "_submit_challenge_generation"
        ) as submit_challenge:
            from app.services.chapter_generation_recovery import (
                recover_abandoned_generations,
            )

            recovered = await recover_abandoned_generations(
                session_factory=self.factory
            )
        self.assertEqual(recovered, 0)
        submit_quiz.assert_not_called()
        submit_challenge.assert_not_called()


class CatchupTests(RecoveryTestBase):
    async def test_before_pregen_hour_skips(self):
        from app.services import chapter_generation_recovery as recovery

        with patch.object(recovery.settings, "DRAW_PREGEN_HOUR", 2), patch.object(
            recovery.settings, "DRAW_PREGEN_ENABLED", True
        ), patch(
            "app.services.draw_pregen_worker.run_draw_pregen_once",
            new=AsyncMock(),
        ) as run_once:
            result = await recovery.draw_pregen_catchup(
                now=datetime(2026, 12, 17, 1, 0, tzinfo=CST),
                session_factory=self.factory,
            )
        self.assertTrue(result.get("skipped"))
        run_once.assert_not_called()

    async def test_after_pregen_hour_runs_today(self):
        from app.services import chapter_generation_recovery as recovery

        run_once = AsyncMock(return_value={"day": "20261217", "users": 1, "results": []})
        with patch.object(recovery.settings, "DRAW_PREGEN_HOUR", 2), patch.object(
            recovery.settings, "DRAW_PREGEN_ENABLED", True
        ), patch(
            "app.services.draw_pregen_worker.run_draw_pregen_once", new=run_once
        ):
            result = await recovery.draw_pregen_catchup(
                now=datetime(2026, 12, 17, 10, 0, tzinfo=CST),
                session_factory=self.factory,
            )
        self.assertEqual(result["day"], "20261217")
        args, kwargs = run_once.await_args.args, run_once.await_args.kwargs
        self.assertIs(args[0], self.factory)
        self.assertEqual(kwargs["day"], "20261217")
        self.assertEqual(kwargs["now"].hour, 10)


if __name__ == "__main__":
    unittest.main()
