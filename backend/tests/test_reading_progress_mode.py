"""B3：EPUB 阅读进度复用 material_reading_progress，mode 必须能存成 epub。

offset 的语义按 mode 分派：text=字符偏移、pdf=页码、epub=spine 序号。
白名单写错会让 EPUB 的进度静默丢失（mode 被置 null，前端就不再认这条记录）。
"""
import tempfile
import unittest
from pathlib import Path

from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

import app.main  # noqa: F401  注册全部模型，create_all 才建得全表
from app.database import Base
from app.models.material import Material
from app.models.user import User
from app.services import reading_state_service as svc


class ReadingProgressModeTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.temp = tempfile.TemporaryDirectory()
        db_path = Path(self.temp.name) / "reading_state.db"
        self.engine = create_async_engine(f"sqlite+aiosqlite:///{db_path}")
        async with self.engine.begin() as connection:
            await connection.run_sync(Base.metadata.create_all)
        self.factory = async_sessionmaker(self.engine, expire_on_commit=False)

        async with self.factory.begin() as db:
            user = User(username="B3", email="b3@example.com", hashed_password="hash")
            db.add(user)
            await db.flush()
            self.uid = user.id
            material = Material(user_id=user.id, title="EPUB 样本")
            db.add(material)
            await db.flush()
            self.mid = material.id

    async def asyncTearDown(self):
        await self.engine.dispose()
        self.temp.cleanup()

    async def test_epub_mode_round_trips(self):
        async with self.factory.begin() as db:
            await svc.upsert_progress(
                db,
                user_id=self.uid,
                material_id=self.mid,
                offset=3,
                percent=21.4,
                chapter_title="第三章",
                quote="正文开头片段",
                mode="EPUB",
            )
        async with self.factory.begin() as db:
            row = await svc.get_progress(db, user_id=self.uid, material_id=self.mid)
            assert row is not None
            self.assertEqual(row.mode, "epub")
            self.assertEqual(row.offset, 3)
            self.assertAlmostEqual(row.percent, 21.4, places=1)
            self.assertEqual(row.chapter_title, "第三章")
            self.assertEqual(row.quote, "正文开头片段")

    async def test_unknown_mode_is_dropped(self):
        """不认识的模式不能落库，否则前端会拿它当合法进度去跳转。"""
        async with self.factory.begin() as db:
            row = await svc.upsert_progress(
                db, user_id=self.uid, material_id=self.mid, mode="webtoon"
            )
            self.assertIsNone(row.mode)

    async def test_mode_switch_overwrites_previous_record(self):
        """同一本书先按 pdf 记、再按 epub 记，只保留一条记录。"""
        async with self.factory.begin() as db:
            await svc.upsert_progress(
                db, user_id=self.uid, material_id=self.mid, offset=12, mode="pdf"
            )
        async with self.factory.begin() as db:
            await svc.upsert_progress(
                db, user_id=self.uid, material_id=self.mid, offset=5, mode="epub"
            )
        async with self.factory.begin() as db:
            row = await svc.get_progress(db, user_id=self.uid, material_id=self.mid)
            assert row is not None
            self.assertEqual((row.mode, row.offset), ("epub", 5))


if __name__ == "__main__":
    unittest.main()
