"""学习数据单包导出：manifest、行数、内容截断与用户隔离。"""
from __future__ import annotations

import io
import json
import os
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch

import httpx
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

import app.models  # noqa: F401
from app.auth import create_access_token
from app.database import Base, get_db
from app.main import app
from app.models.daily_plan import DailyPlan
from app.models.highlight import MaterialHighlight
from app.models.material import Material
from app.models.note import Note
from app.models.period_plan import PeriodPlan
from app.models.question import WrongQuestion
from app.models.reading_state import MaterialReadingProgress
from app.models.user import User
from app.services import account_export
from app.services.account_export import run_export_job


class StudyVaultExportTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.path = Path(self.temp.name)
        self.old_dir = os.environ.get("MNEMOX_DATA_DIR")
        os.environ["MNEMOX_DATA_DIR"] = str(self.path / "data")
        self.engine = create_async_engine(
            f"sqlite+aiosqlite:///{self.path}/db.sqlite", connect_args={"timeout": 25}
        )
        async with self.engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
        self.sessions = async_sessionmaker(self.engine, expire_on_commit=False)
        factory = self.sessions

        async def override():
            async with factory() as db:
                try:
                    yield db
                    await db.commit()
                except Exception:
                    await db.rollback()
                    raise

        app.dependency_overrides[get_db] = override
        self.patcher = patch("app.routers.account.account_export_runner.submit")
        self.patcher.start()
        self.client = httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://test"
        )
        self.long_content = "A" * (account_export.MATERIAL_CONTENT_MAX_CHARS + 10)
        async with self.sessions.begin() as db:
            owner = User(
                username="Vault_Owner", email="vault-owner@example.com",
                hashed_password="hash",
            )
            other = User(
                username="Vault_Other", email="vault-other@example.com",
                hashed_password="hash",
            )
            db.add_all([owner, other])
            await db.flush()
            self.owner_id, self.other_id = int(owner.id), int(other.id)
            owner_material = Material(
                user_id=owner.id, title="Owner material", content=self.long_content
            )
            owner_short = Material(
                user_id=owner.id, title="Owner short", content="short content"
            )
            other_material = Material(
                user_id=other.id, title="B secret material", content="B secret content"
            )
            db.add_all([owner_material, owner_short, other_material])
            await db.flush()
            db.add_all([
                MaterialHighlight(
                    user_id=owner.id, material_id=owner_material.id,
                    quote="owner highlight", start_offset=0, end_offset=5,
                ),
                MaterialHighlight(
                    user_id=other.id, material_id=other_material.id,
                    quote="B secret highlight", start_offset=0, end_offset=5,
                ),
                Note(user_id=owner.id, title="Owner note", content="owner note body"),
                Note(user_id=other.id, title="B secret note", content="B secret note body"),
                WrongQuestion(
                    user_id=owner.id, question_id=101, knowledge_point="owner point",
                    wrong_count=2,
                ),
                WrongQuestion(
                    user_id=other.id, question_id=102, knowledge_point="B secret point",
                    wrong_count=1,
                ),
                DailyPlan(user_id=owner.id, date="2026-12-12", content="owner daily"),
                DailyPlan(user_id=other.id, date="2026-12-12", content="B secret daily"),
                PeriodPlan(
                    user_id=owner.id, period_type="month", period_key="2026-12",
                    content="owner period",
                ),
                PeriodPlan(
                    user_id=other.id, period_type="month", period_key="2026-12",
                    content="B secret period",
                ),
                MaterialReadingProgress(
                    user_id=owner.id, material_id=owner_material.id, offset=10, percent=5.0,
                ),
                MaterialReadingProgress(
                    user_id=other.id, material_id=other_material.id, offset=3, percent=50.0,
                ),
            ])

    async def asyncTearDown(self):
        self.patcher.stop()
        await self.client.aclose()
        app.dependency_overrides.pop(get_db, None)
        await self.engine.dispose()
        if self.old_dir is None:
            os.environ.pop("MNEMOX_DATA_DIR", None)
        else:
            os.environ["MNEMOX_DATA_DIR"] = self.old_dir
        self.temp.cleanup()

    def auth(self, user_id: int) -> dict[str, str]:
        token = create_access_token({"sub": str(user_id), "token_version": 0})
        return {"Authorization": "Bearer " + token}

    async def start_and_run(self, user_id: int) -> int:
        response = await self.client.post(
            "/api/account/export", headers=self.auth(user_id), json={"kind": "study_vault"}
        )
        self.assertEqual(response.status_code, 202, response.text)
        job_id = int(response.json()["id"])
        await run_export_job(job_id, user_id, factory=self.sessions, kind="study_vault")
        return job_id

    async def test_study_vault_manifest_counts_truncation_and_isolation(self):
        job_id = await self.start_and_run(self.owner_id)
        response = await self.client.get(
            f"/api/account/export/{job_id}/download", headers=self.auth(self.owner_id)
        )
        self.assertEqual(response.status_code, 200, response.text)
        disposition = response.headers.get("content-disposition", "")
        self.assertIn("study-vault-", disposition)
        self.assertRegex(disposition, r"study-vault-\d{8}-\d{4}\.zip")

        with zipfile.ZipFile(io.BytesIO(response.content)) as archive:
            members = archive.namelist()
            self.assertIn("manifest.json", members)
            manifest = json.loads(archive.read("manifest.json"))
            self.assertEqual(manifest["kind"], "study_vault")
            self.assertEqual(manifest["version"], 1)
            self.assertTrue(manifest["generated_at"])
            self.assertEqual(manifest["truncated"], [])

            expected = {
                "materials": 2,
                "material_highlights": 1,
                "notes": 1,
                "wrong_questions": 1,
                "daily_plans": 1,
                "period_plans": 1,
                "material_reading_progress": 1,
            }
            for name, expected_count in expected.items():
                rows = json.loads(archive.read(f"{name}.json"))
                self.assertEqual(len(rows), expected_count, name)
                self.assertEqual(manifest["counts"][name], len(rows), name)
                self.assertTrue(all(row["user_id"] == self.owner_id for row in rows), name)

            materials = json.loads(archive.read("materials.json"))
            long_row = next(row for row in materials if row["title"] == "Owner material")
            short_row = next(row for row in materials if row["title"] == "Owner short")
            self.assertTrue(long_row["content_truncated"])
            self.assertEqual(
                len(long_row["content"]), account_export.MATERIAL_CONTENT_MAX_CHARS
            )
            self.assertFalse(short_row["content_truncated"])
            self.assertEqual(short_row["content"], "short content")

            combined = b"\n".join(archive.read(name) for name in members)
            self.assertNotIn(b"B secret", combined)

    async def test_study_vault_marks_truncated_tables(self):
        async with self.sessions.begin() as db:
            db.add_all([
                Note(user_id=self.owner_id, title="Extra note 1", content="one"),
                Note(user_id=self.owner_id, title="Extra note 2", content="two"),
            ])
        with patch.object(account_export, "STUDY_VAULT_MAX_ROWS", 1):
            job_id = await self.start_and_run(self.owner_id)
        response = await self.client.get(
            f"/api/account/export/{job_id}/download", headers=self.auth(self.owner_id)
        )
        self.assertEqual(response.status_code, 200, response.text)
        with zipfile.ZipFile(io.BytesIO(response.content)) as archive:
            manifest = json.loads(archive.read("manifest.json"))
            self.assertIn("notes", manifest["truncated"])
            self.assertEqual(manifest["counts"]["notes"], 1)
            self.assertEqual(len(json.loads(archive.read("notes.json"))), 1)


if __name__ == "__main__":
    unittest.main()
