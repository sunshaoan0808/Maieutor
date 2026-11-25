"""Time-zone preference persistence and manual/automatic ownership."""
import unittest

from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.database import Base
from app.services.coach_preference_service import (
    get_or_create_coach_preferences,
    update_coach_preferences,
)


class CoachZonePreferenceTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.engine = create_async_engine("sqlite+aiosqlite:///:memory:")
        async with self.engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
        self.sessions = async_sessionmaker(self.engine, expire_on_commit=False)

    async def asyncTearDown(self):
        await self.engine.dispose()

    async def test_manual_selection_blocks_browser_updates_until_auto_is_restored(self):
        async with self.sessions() as db:
            initial = await get_or_create_coach_preferences(db, 74)
            self.assertTrue(initial["time_zone_auto"])
            self.assertEqual(initial["time_zone"], "UTC")
            manual = await update_coach_preferences(db, 74, {"time_zone": "Europe/London"})
            self.assertFalse(manual["time_zone_auto"])
            self.assertEqual(manual["time_zone"], "Europe/London")
            automatic = await update_coach_preferences(
                db, 74, {"time_zone": "America/Los_Angeles", "time_zone_auto": True},
            )
            self.assertTrue(automatic["time_zone_auto"])
            self.assertEqual(automatic["time_zone"], "America/Los_Angeles")
            await db.commit()
        async with self.sessions() as db:
            restored = await get_or_create_coach_preferences(db, 74)
            self.assertTrue(restored["time_zone_auto"])
            self.assertEqual(restored["time_zone"], "America/Los_Angeles")
