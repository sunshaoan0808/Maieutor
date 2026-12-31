"""Knowledge Wiki 增量回写 Obsidian Vault 测试。"""
from __future__ import annotations

import hashlib
import json
import tempfile
import unittest
from pathlib import Path

import httpx
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.auth import create_access_token
from app.database import Base, get_db
from app.main import app
from app.models.material import Material, Chapter
from app.models.note import Note
from app.models.user import User
from app.services.knowledge_wiki_vault import (
    KnowledgeWikiVaultError,
    sync_wiki_vault,
)


class KnowledgeWikiVaultTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.temp = tempfile.TemporaryDirectory()
        base = Path(self.temp.name)
        self.db_path = base / "wiki_vault.sqlite3"
        self.vault = base / "vault"
        self.vault.mkdir()

        self.engine = create_async_engine(
            f"sqlite+aiosqlite:///{self.db_path}", connect_args={"timeout": 25}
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
        self.client = httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://test"
        )

        async with self.sessions.begin() as db:
            self.user = User(
                username="wiki_vault_user",
                email="wiki-vault@example.com",
                hashed_password="hash",
                is_active=True,
            )
            db.add(self.user)
            await db.flush()
            self.user_id = int(self.user.id)

            self.material = Material(
                user_id=self.user.id, title="概率论", file_type="pdf"
            )
            db.add(self.material)
            await db.flush()
            self.chapter = Chapter(
                material_id=self.material.id,
                title="条件概率",
                order_index=1,
                lesson_json=None,
            )
            db.add(self.chapter)
            await db.flush()
            self.note1 = Note(
                user_id=self.user.id,
                title="笔记一",
                content="# 笔记一\n\n初始内容",
                tags="[]",
                note_type="general",
                material_id=self.material.id,
                chapter_id=self.chapter.id,
            )
            self.note2 = Note(
                user_id=self.user.id,
                title="笔记二",
                content="# 笔记二\n\n等待修改",
                tags="[]",
                note_type="general",
            )
            db.add_all([self.note1, self.note2])
            await db.flush()
            self.note1_id = int(self.note1.id)
            self.note2_id = int(self.note2.id)

    async def asyncTearDown(self):
        await self.client.aclose()
        app.dependency_overrides.pop(get_db, None)
        await self.engine.dispose()
        self.temp.cleanup()

    def auth(self) -> dict[str, str]:
        token = create_access_token({"sub": str(self.user_id), "token_version": 0})
        return {"Authorization": "Bearer " + token}

    async def sync(self, **overrides):
        payload = {"vault_path": str(self.vault)}
        payload.update(overrides)
        return await self.client.post(
            "/api/knowledge-wiki/vault-sync",
            headers=self.auth(),
            json=payload,
        )

    async def test_first_sync_writes_files_and_manifest_hashes(self):
        response = await self.sync()
        self.assertEqual(response.status_code, 200, response.text)
        data = response.json()

        target = self.vault / "Maieutor-Wiki"
        self.assertEqual(data["vault_dir"], str(target))
        self.assertFalse(data["dry_run"])
        self.assertEqual(data["created"], 7)
        self.assertEqual(data["updated"], 0)
        self.assertEqual(data["skipped"], 0)
        self.assertEqual(data["stale"], 0)

        self.assertTrue((target / "index.md").is_file())
        self.assertTrue(any((target / "materials").glob("M*.md")))
        self.assertTrue(any((target / "chapters").glob("C*.md")))
        self.assertEqual(len(list((target / "notes").glob("N*.md"))), 2)
        self.assertTrue((target / "review" / "wrong-questions.md").is_file())
        manifest_path = target / "manifest.json"
        self.assertTrue(manifest_path.is_file())

        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        self.assertEqual(manifest["kind"], "knowledge_wiki")
        self.assertEqual(manifest["counts"]["materials"], 1)
        self.assertEqual(manifest["counts"]["chapters"], 1)
        self.assertEqual(manifest["counts"]["notes"], 2)
        for entry in manifest["files"]:
            content = (target / entry["path"]).read_bytes()
            self.assertEqual(entry["size"], len(content))
            self.assertEqual(
                entry["sha256"], hashlib.sha256(content).hexdigest(), entry["path"]
            )

    async def test_second_sync_skips_everything_without_touching_files(self):
        first = await self.sync()
        self.assertEqual(first.status_code, 200, first.text)
        target = self.vault / "Maieutor-Wiki"
        before = {
            p.relative_to(target).as_posix(): (p.read_bytes(), p.stat().st_mtime_ns)
            for p in target.rglob("*")
            if p.is_file()
        }

        second = await self.sync()
        self.assertEqual(second.status_code, 200, second.text)
        data = second.json()
        self.assertEqual(data["created"], 0)
        self.assertEqual(data["updated"], 0)
        self.assertEqual(data["skipped"], 7)
        self.assertEqual(data["stale"], 0)

        after = {
            p.relative_to(target).as_posix(): (p.read_bytes(), p.stat().st_mtime_ns)
            for p in target.rglob("*")
            if p.is_file()
        }
        self.assertEqual(after, before)

    async def test_third_sync_updates_only_changed_note_and_manifest(self):
        self.assertEqual((await self.sync()).status_code, 200)
        second = await self.sync()
        self.assertEqual(second.status_code, 200)
        self.assertEqual(second.json()["skipped"], 7)
        target = self.vault / "Maieutor-Wiki"
        note_files = list((target / "notes").glob(f"N{self.note2_id}-*.md"))
        self.assertEqual(len(note_files), 1)
        note_file = note_files[0]

        async with self.sessions.begin() as db:
            note = await db.get(Note, self.note2_id)
            note.content = "# 笔记二\n\n已经修改的新内容"

        response = await self.sync()
        self.assertEqual(response.status_code, 200, response.text)
        data = response.json()
        self.assertEqual(data["created"], 0)
        self.assertEqual(data["updated"], 2)  # note2 + manifest
        self.assertEqual(data["skipped"], 5)
        self.assertEqual(data["stale"], 0)

        self.assertIn("已经修改的新内容", note_file.read_text(encoding="utf-8"))
        manifest = json.loads((target / "manifest.json").read_text(encoding="utf-8"))
        entry = next(e for e in manifest["files"] if e["path"].endswith(note_file.name))
        self.assertEqual(
            entry["sha256"], hashlib.sha256(note_file.read_bytes()).hexdigest()
        )

    async def test_dry_run_does_not_create_directory_or_files(self):
        response = await self.sync(subdir="DryWiki", dry_run=True)
        self.assertEqual(response.status_code, 200, response.text)
        data = response.json()
        self.assertTrue(data["dry_run"])
        self.assertEqual(data["created"], 7)
        self.assertEqual(data["updated"], 0)
        self.assertEqual(data["skipped"], 0)
        self.assertEqual(data["vault_dir"], str(self.vault / "DryWiki"))
        self.assertFalse((self.vault / "DryWiki").exists())
        self.assertEqual(list(self.vault.iterdir()), [])

    async def test_invalid_subdir_is_rejected(self):
        for bad in ("../evil", "a/b", "/tmp/evil", ".hidden", "..", "", "x" * 81):
            response = await self.sync(subdir=bad)
            self.assertEqual(
                response.status_code, 400, f"subdir={bad!r}: {response.text}"
            )
        self.assertFalse((self.vault.parent / "evil").exists())
        with self.assertRaises(KnowledgeWikiVaultError):
            async with self.sessions() as session:
                await sync_wiki_vault(
                    session, self.user_id, str(self.vault),
                    local_request=True, subdir="../evil",
                )
        with self.assertRaises(KnowledgeWikiVaultError):
            async with self.sessions() as session:
                await sync_wiki_vault(
                    session, self.user_id, str(self.vault / "missing-dir"),
                    local_request=True,
                )

    async def test_stale_files_are_counted_but_never_deleted(self):
        first = await self.sync()
        self.assertEqual(first.status_code, 200)
        target = self.vault / "Maieutor-Wiki"
        stale_file = target / "old-note.md"
        stale_file.write_text("用户自己的旧文件", encoding="utf-8")

        response = await self.sync()
        self.assertEqual(response.status_code, 200, response.text)
        data = response.json()
        self.assertEqual(data["created"], 0)
        self.assertEqual(data["updated"], 0)
        self.assertEqual(data["skipped"], 7)
        self.assertGreaterEqual(data["stale"], 1)
        self.assertTrue(stale_file.is_file())
        self.assertEqual(stale_file.read_text(encoding="utf-8"), "用户自己的旧文件")

    async def test_requires_authentication(self):
        response = await self.client.post(
            "/api/knowledge-wiki/vault-sync",
            json={"vault_path": str(self.vault)},
        )
        self.assertEqual(response.status_code, 401, response.text)
        self.assertFalse((self.vault / "Maieutor-Wiki").exists())

    async def test_symlink_target_is_rejected(self):
        target = self.vault / "Maieutor-Wiki"
        target.mkdir()
        outside = Path(self.temp.name) / "outside"
        outside.mkdir()
        link = target / "notes"
        try:
            link.symlink_to(outside, target_is_directory=True)
        except (NotImplementedError, OSError) as exc:
            self.skipTest(f"当前文件系统不支持符号链接：{exc}")

        response = await self.sync()
        self.assertEqual(response.status_code, 400, response.text)
        self.assertEqual(list(outside.iterdir()), [])


if __name__ == "__main__":
    unittest.main()
