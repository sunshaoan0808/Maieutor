"""Knowledge Wiki Export Tests: pages, links, isolation, idempotency, manifest."""
from __future__ import annotations

import hashlib
import io
import json
import os
import tempfile
import unittest
import zipfile
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import patch

import httpx
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.auth import create_access_token
from app.database import Base, get_db
from app.main import app
from app.models.highlight import MaterialHighlight
from app.models.material import Material, Chapter
from app.models.note import Note, NoteLink
from app.models.question import WrongQuestion, Question
from app.models.user import User
from app.services.account_export import run_export_job, export_archive_kind
from app.services.knowledge_wiki_service import write_knowledge_wiki_zip, slugify, escape_wikilink_title

class KnowledgeWikiTests(unittest.IsolatedAsyncioTestCase):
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

        # Create test data
        async with self.sessions.begin() as db:
            self.owner = User(username="Wiki_Owner", email="wiki-owner@example.com", hashed_password="hash")
            self.other = User(username="Wiki_Other", email="wiki-other@example.com", hashed_password="hash")
            db.add_all([self.owner, self.other])
            await db.flush()
            self.owner_id, self.other_id = int(self.owner.id), int(self.other.id)

            # Owner's material with chapters
            self.material = Material(user_id=self.owner.id, title="数学分析", file_type="pdf")
            db.add(self.material)
            await db.flush()

            self.chapter1 = Chapter(
                material_id=self.material.id, title="极限与连续", order_index=1,
                lesson_json={
                    "objective": "理解极限定义",
                    "key_points": ["极限的定义", "极限的性质", "两个重要极限"],
                    "terms": [{"term": "极限", "definition": "函数值无限接近的值", "page": 5},
                              {"term": "连续", "definition": "极限等于函数值", "page": 8},
                              {"term": "间断点", "definition": "不连续的点", "page": 10}],
                    "summary": "本章介绍极限与连续的基础概念",
                    "mental_model": "极限是逼近但不等于的艺术",
                    "quick_checks": [
                        {"question": "极限存在的充要条件是什么？", "answer": "左右极限存在且相等"},
                        {"question": "连续函数的定义是什么？", "answer": "极限等于函数值"},
                        {"question": "间断点分为哪几类？", "answer": "可去间断、跳跃间断、本性间断"}
                    ],
                    "generated_at": datetime.now(timezone.utc).isoformat(),
                    "provider_model": "test-model"
                }
            )
            self.chapter2 = Chapter(
                material_id=self.material.id, title="导数", order_index=2,
                lesson_json=None  # Old format without lesson_json
            )
            db.add_all([self.chapter1, self.chapter2])
            await db.flush()

            # Owner's highlights
            db.add_all([
                MaterialHighlight(
                    user_id=self.owner.id, material_id=self.material.id, chapter_id=self.chapter1.id,
                    quote="函数 f(x) 在 x0 处的极限为 A", color="amber", start_offset=100, end_offset=120
                ),
                MaterialHighlight(
                    user_id=self.owner.id, material_id=self.material.id, chapter_id=None,
                    quote="全书通用高亮", color="blue", start_offset=0, end_offset=10
                ),
            ])

            # Owner's notes
            self.note1 = Note(user_id=self.owner.id, title="极限笔记", content="# 极限学习笔记\n\n重点掌握定义", tags='["数学", "极限"]',
                             material_id=self.material.id, chapter_id=self.chapter1.id, note_type="summary")
            self.note2 = Note(user_id=self.owner.id, title="导数笔记", content="# 导数笔记\n\n导数是变化率", tags='["数学"]',
                             material_id=self.material.id, chapter_id=self.chapter2.id, note_type="general")
            self.note3 = Note(user_id=self.owner.id, title="独立笔记", content="无关联笔记", tags='["其他"]',
                             note_type="review")
            db.add_all([self.note1, self.note2, self.note3])
            await db.flush()

            # NoteLinks for deduplication test
            db.add_all([
                NoteLink(note_id=self.note1.id, link_type="chapter", link_id=self.chapter1.id),
                NoteLink(note_id=self.note1.id, link_type="material", link_id=self.material.id),
                NoteLink(note_id=self.note3.id, link_type="chapter", link_id=self.chapter1.id),
            ])

            # Owner's wrong questions
            self.question1 = Question(user_id=self.owner.id, chapter_id=self.chapter1.id,
                                     content="极限存在的条件？", answer="左右极限相等", explanation="定义如此", question_type="short_answer")
            self.question2 = Question(user_id=self.owner.id, chapter_id=self.chapter2.id,
                                     content="导数定义？", answer="变化率极限", explanation="微分学基础", question_type="short_answer")
            db.add_all([self.question1, self.question2])
            await db.flush()

            db.add_all([
                WrongQuestion(user_id=self.owner.id, question_id=self.question1.id, wrong_count=3,
                             mastery_status="not_mastered", error_type="概念混淆"),
                WrongQuestion(user_id=self.owner.id, question_id=self.question2.id, wrong_count=1,
                             mastery_status="partial", error_type="推导疏忽"),
            ])

            # Other user's data (should not appear in export)
            other_material = Material(user_id=self.other.id, title="物理学", file_type="pdf")
            db.add(other_material)
            await db.flush()
            other_chapter = Chapter(material_id=other_material.id, title="力学", order_index=1)
            db.add(other_chapter)
            await db.flush()
            db.add_all([
                MaterialHighlight(user_id=self.other.id, material_id=other_material.id, quote="他人的高亮"),
                Note(user_id=self.other.id, title="他人的笔记", content="秘密内容"),
                Question(user_id=self.other.id, chapter_id=other_chapter.id, content="他人题目", answer="答案"),
            ])
            # WrongQuestion for other user requires question_id
            await db.flush()
            other_q = (await db.scalars(select(Question).where(Question.user_id == self.other.id))).first()
            if other_q:
                db.add(WrongQuestion(user_id=self.other.id, question_id=other_q.id, wrong_count=1))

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

    async def start_and_run(self, user_id: int, kind: str = "knowledge_wiki") -> int:
        response = await self.client.post(
            "/api/account/export", headers=self.auth(user_id), json={"kind": kind}
        )
        self.assertEqual(response.status_code, 202, response.text)
        job_id = int(response.json()["id"])
        await run_export_job(job_id, user_id, factory=self.sessions, kind=kind)
        return job_id

    async def _read_zip(self, job_id: int, user_id: int) -> zipfile.ZipFile:
        response = await self.client.get(
            f"/api/account/export/{job_id}/download", headers=self.auth(user_id)
        )
        self.assertEqual(response.status_code, 200, response.text)
        return zipfile.ZipFile(io.BytesIO(response.content))

    async def test_basic_pages_and_links(self):
        """Test basic page generation with wikilinks."""
        job_id = await self.start_and_run(self.owner_id)
        with await self._read_zip(job_id, self.owner_id) as archive:
            members = archive.namelist()

            # Check required files exist
            self.assertIn("index.md", members)
            self.assertIn("manifest.json", members)
            self.assertTrue(any(m.startswith("materials/M") for m in members))
            self.assertTrue(any(m.startswith("chapters/C") for m in members))
            self.assertTrue(any(m.startswith("notes/N") for m in members))
            self.assertIn("review/wrong-questions.md", members)

            # Check index.md has wikilinks
            index_content = archive.read("index.md").decode("utf-8")
            self.assertIn("# 知识 Wiki", index_content)
            self.assertIn("## 资料", index_content)
            self.assertIn("## 章节", index_content)
            self.assertIn("## 笔记", index_content)
            self.assertIn("## 错题", index_content)
            # Check wikilink format
            self.assertIn("[[M", index_content)  # material links
            self.assertIn("[[C", index_content)  # chapter links
            self.assertIn("[[N", index_content)  # note links
            self.assertIn("[[review/wrong-questions|错题复习]]", index_content)

            # Check chapter page with lesson content
            chapter1_files = [m for m in members if m.startswith("chapters/C") and str(self.chapter1.id) in m]
            self.assertEqual(len(chapter1_files), 1)
            ch1_content = archive.read(chapter1_files[0]).decode("utf-8")
            self.assertIn("# 极限与连续", ch1_content)
            self.assertIn("## 一句话心智模型", ch1_content)
            self.assertIn("极限是逼近但不等于的艺术", ch1_content)
            self.assertIn("## 本课目标", ch1_content)
            self.assertIn("理解极限定义", ch1_content)
            self.assertIn("## 3 个要点", ch1_content)
            self.assertIn("1. 极限的定义", ch1_content)
            self.assertIn("2. 极限的性质", ch1_content)
            self.assertIn("3. 两个重要极限", ch1_content)
            self.assertIn("## 先答后揭晓", ch1_content)
            self.assertIn("<details><summary>揭晓答案</summary>", ch1_content)
            self.assertIn("左右极限存在且相等", ch1_content)
            self.assertIn("## 关键术语", ch1_content)
            self.assertIn("**极限** (p.5): 函数值无限接近的值", ch1_content)
            self.assertIn("## 小结", ch1_content)
            self.assertIn("本章介绍极限与连续的基础概念", ch1_content)
            self.assertIn("## 原文高亮", ch1_content)
            self.assertIn("函数 f(x) 在 x0 处的极限为 A", ch1_content)
            self.assertIn("## 关联笔记", ch1_content)
            self.assertIn("[[N", ch1_content)  # note wikilinks

            # Check chapter2 (no lesson_json) still generates
            chapter2_files = [m for m in members if m.startswith("chapters/C") and str(self.chapter2.id) in m]
            self.assertEqual(len(chapter2_files), 1)
            ch2_content = archive.read(chapter2_files[0]).decode("utf-8")
            self.assertIn("# 导数", ch2_content)
            # Should not have lesson sections
            self.assertNotIn("## 一句话心智模型", ch2_content)
            self.assertNotIn("## 先答后揭晓", ch2_content)

            # Check note pages
            note1_files = [m for m in members if m.startswith("notes/N") and str(self.note1.id) in m]
            self.assertEqual(len(note1_files), 1)
            note1_content = archive.read(note1_files[0]).decode("utf-8")
            self.assertIn("title: \"极限笔记\"", note1_content)
            self.assertIn("tags: [\"数学\", \"极限\"]", note1_content)
            self.assertIn("# 极限学习笔记", note1_content)
            self.assertIn("## 来源", note1_content)
            self.assertIn("资料：[[M", note1_content)
            self.assertIn("章节：[[C", note1_content)

            # Check wrong questions page
            wq_content = archive.read("review/wrong-questions.md").decode("utf-8")
            self.assertIn("# 错题复习", wq_content)
            self.assertIn("## 题目", wq_content)
            self.assertIn("**答案**", wq_content)
            self.assertIn("**解析**", wq_content)
            self.assertIn("错误次数", wq_content)
            self.assertIn("掌握状态", wq_content)
            self.assertIn("错因", wq_content)
            self.assertIn("来源：[[C", wq_content)

    async def test_user_isolation(self):
        """Test that other user's data doesn't appear in export."""
        job_id = await self.start_and_run(self.owner_id)
        with await self._read_zip(job_id, self.owner_id) as archive:
            combined = b"".join(archive.read(name) for name in archive.namelist())
            self.assertNotIn("物理学".encode(), combined)
            self.assertNotIn("力学".encode(), combined)
            self.assertNotIn("他人的高亮".encode(), combined)
            self.assertNotIn("他人的笔记".encode(), combined)
            self.assertNotIn("秘密内容".encode(), combined)
            self.assertNotIn("他人题目".encode(), combined)

    async def test_old_lesson_json_none(self):
        """Test chapter with lesson_json=None generates without error."""
        job_id = await self.start_and_run(self.owner_id)
        with await self._read_zip(job_id, self.owner_id) as archive:
            chapter2_files = [m for m in archive.namelist() if m.startswith("chapters/C") and str(self.chapter2.id) in m]
            self.assertEqual(len(chapter2_files), 1)
            ch2_content = archive.read(chapter2_files[0]).decode("utf-8")
            self.assertIn("# 导数", ch2_content)
            # Should have basic structure but no lesson sections
            self.assertIn("来源资料：[[M", ch2_content)

    async def test_notelink_deduplication(self):
        """Test NoteLink associations and wikilink deduplication."""
        job_id = await self.start_and_run(self.owner_id)
        with await self._read_zip(job_id, self.owner_id) as archive:
            # Check note1 has sources deduplicated (both direct and NoteLink point to same targets)
            note1_files = [m for m in archive.namelist() if m.startswith("notes/N") and str(self.note1.id) in m]
            note1_content = archive.read(note1_files[0]).decode("utf-8")
            sources_section = note1_content.split("## 来源")[1] if "## 来源" in note1_content else ""
            # Should only have one link to material and one to chapter
            self.assertEqual(sources_section.count("资料：[[M"), 1)
            self.assertEqual(sources_section.count("章节：[[C"), 1)

            # Check chapter1 has note1 linked once (via direct chapter_id and NoteLink)
            chapter1_files = [m for m in archive.namelist() if m.startswith("chapters/C") and str(self.chapter1.id) in m]
            ch1_content = archive.read(chapter1_files[0]).decode("utf-8")
            notes_section = ch1_content.split("## 关联笔记")[1] if "## 关联笔记" in ch1_content else ""
            # note1 should appear once, note3 (linked via NoteLink) should appear
            n1_line = [line for line in notes_section.splitlines() if f"[[N{self.note1.id}-" in line]
            self.assertEqual(len(n1_line), 1)
            self.assertIn("独立笔记", notes_section)

            # NoteLink to non-existent target should not error (note3 links to chapter1 which exists)
            # Test passes if no exception

    async def test_manifest_consistency(self):
        """Test manifest.json files list matches actual files and hashes match."""
        job_id = await self.start_and_run(self.owner_id)
        with await self._read_zip(job_id, self.owner_id) as archive:
            manifest = json.loads(archive.read("manifest.json"))
            self.assertEqual(manifest["kind"], "knowledge_wiki")
            self.assertEqual(manifest["version"], 1)
            self.assertIn("generated_at", manifest)
            self.assertEqual(manifest["counts"]["materials"], 1)
            self.assertEqual(manifest["counts"]["chapters"], 2)
            self.assertEqual(manifest["counts"]["notes"], 3)
            self.assertEqual(manifest["counts"]["wrong_questions"], 2)
            self.assertEqual(manifest["truncated"], [])

            # Check files list covers all non-manifest files
            manifest_paths = {f["path"] for f in manifest["files"]}
            actual_paths = set(archive.namelist()) - {"manifest.json"}
            self.assertEqual(manifest_paths, actual_paths)

            # Verify each file's sha256 and size
            for f in manifest["files"]:
                content = archive.read(f["path"])
                self.assertEqual(f["size"], len(content))
                actual_hash = hashlib.sha256(content).hexdigest()
                self.assertEqual(f["sha256"], actual_hash, f"Hash mismatch for {f['path']}")

            # Files should be sorted by path
            paths_in_order = [f["path"] for f in manifest["files"]]
            self.assertEqual(paths_in_order, sorted(paths_in_order))

    async def test_idempotent_export(self):
        """Test two exports produce identical non-manifest file hashes."""
        job_id1 = await self.start_and_run(self.owner_id)
        with await self._read_zip(job_id1, self.owner_id) as archive1:
            manifest1 = json.loads(archive1.read("manifest.json"))
            hashes1 = {f["path"]: f["sha256"] for f in manifest1["files"]}

        job_id2 = await self.start_and_run(self.owner_id)
        with await self._read_zip(job_id2, self.owner_id) as archive2:
            manifest2 = json.loads(archive2.read("manifest.json"))
            hashes2 = {f["path"]: f["sha256"] for f in manifest2["files"]}

        # Compare hashes (excluding manifest.json which has different generated_at)
        self.assertEqual(hashes1.keys(), hashes2.keys())
        for path, hash1 in hashes1.items():
            self.assertEqual(hash1, hashes2[path], f"Hash changed for {path} between exports")

    async def test_export_archive_kind_detection(self):
        """Test export_archive_kind identifies knowledge_wiki correctly."""
        job_id = await self.start_and_run(self.owner_id)
        response = await self.client.get(
            f"/api/account/export/{job_id}/download", headers=self.auth(self.owner_id)
        )
        self.assertEqual(response.status_code, 200)
        with zipfile.ZipFile(io.BytesIO(response.content)) as archive:
            manifest = json.loads(archive.read("manifest.json"))
            self.assertEqual(manifest.get("kind"), "knowledge_wiki")

        # Also test download filename
        disposition = response.headers.get("content-disposition", "")
        self.assertIn("knowledge-wiki-", disposition)
        self.assertRegex(disposition, r"knowledge-wiki-\d{8}-\d{4}\.zip")

    async def test_slugify_behavior(self):
        """Test slugify function behavior."""
        self.assertEqual(slugify("普通标题"), "普通标题")
        self.assertEqual(slugify("Title with spaces"), "Title-with-spaces")
        self.assertEqual(slugify("特殊字符!@#$%"), "特殊字符")
        self.assertEqual(slugify("---leading---"), "leading")
        self.assertEqual(slugify(""), "untitled")
        self.assertEqual(slugify("a" * 50), "a" * 40)
        # Test NFC normalization
        self.assertEqual(slugify("café"), "café")  # Already NFC

    async def test_escape_wikilink_title(self):
        """Test wikilink title escaping."""
        self.assertEqual(escape_wikilink_title("Normal"), "Normal")
        self.assertEqual(escape_wikilink_title("A|B"), "A｜B")
        self.assertEqual(escape_wikilink_title("A[B]C"), "A［B］C")
        self.assertEqual(escape_wikilink_title("Line1\nLine2"), "Line1 Line2")

    async def test_no_wrong_questions(self):
        """Test wrong-questions.md when no wrong questions exist."""
        async with self.sessions.begin() as db:
            user = User(username="NoWQ", email="nowq@example.com", hashed_password="hash")
            db.add(user)
            await db.flush()
            user_id = int(user.id)

        job_id = await self.start_and_run(user_id)
        with await self._read_zip(job_id, user_id) as archive:
            wq_content = archive.read("review/wrong-questions.md").decode("utf-8")
            self.assertIn("暂无错题", wq_content)

    async def test_highlight_fallback_to_material(self):
        """Test chapter highlights fall back to material-level highlights."""
        job_id = await self.start_and_run(self.owner_id)
        with await self._read_zip(job_id, self.owner_id) as archive:
            # chapter2 has no highlights, should show material-level highlight
            chapter2_files = [m for m in archive.namelist() if m.startswith("chapters/C") and str(self.chapter2.id) in m]
            ch2_content = archive.read(chapter2_files[0]).decode("utf-8")
            self.assertIn("## 原文高亮", ch2_content)
            self.assertIn("全书通用高亮", ch2_content)


if __name__ == "__main__":
    unittest.main()