"""Knowledge Wiki Export hardening tests: isolation, corruption, determinism, path safety, escaping, dedup.

These tests complement ``test_knowledge_wiki.py`` (which covers the happy-path HTTP export)
by driving ``KnowledgeWikiBuilder`` / ``write_knowledge_wiki_zip`` directly and asserting
adversarial inputs cannot break paths, frontmatter, wikilinks or user isolation.
"""
from __future__ import annotations

import hashlib
import io
import json
import re
import tempfile
import unicodedata
import unittest
import zipfile
from datetime import datetime
from pathlib import Path

from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.database import Base
from app.models.highlight import MaterialHighlight
from app.models.material import Chapter, Material
from app.models.note import Note, NoteLink
from app.models.question import Question, WrongQuestion
from app.models.user import User
from app.services.knowledge_wiki_service import (
    KnowledgeWikiBuilder,
    escape_wikilink_title,
    safe_frontmatter_value,
    slugify,
    write_knowledge_wiki_zip,
)

WIKILINK_RE = re.compile(r"\[\[([^\[\]|\r\n]+)\|([^\[\]|\r\n]*)\]\]")
_CONTROL_CATEGORIES = {"Cc", "Cf", "Zl", "Zp"}


def split_frontmatter(text: str) -> tuple[str, str]:
    """Return (frontmatter block, body) for a page that starts with ``---``."""
    assert text.startswith("---\n"), text[:80]
    end = text.find("\n---\n", 4)
    assert end != -1, "frontmatter is not terminated"
    return text[4:end], text[end + 5 :]


def parse_frontmatter(text: str) -> dict:
    head, _ = split_frontmatter(text)
    meta: dict = {}
    for line in head.splitlines():
        key, sep, raw = line.partition(": ")
        assert sep, f"malformed frontmatter line: {line!r}"
        meta[key] = json.loads(raw)
    return meta


def valid_targets(files: dict[str, bytes]) -> set[str]:
    targets = {"review/wrong-questions"}
    for path in files:
        if path.endswith(".md"):
            targets.add(Path(path).stem)
    return targets


class _WikiHardeningBase(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.path = Path(self.temp.name)
        self.engine = create_async_engine(
            f"sqlite+aiosqlite:///{self.path / 'wiki.sqlite'}", connect_args={"timeout": 25}
        )
        async with self.engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
        self.sessions = async_sessionmaker(self.engine, expire_on_commit=False)

    async def asyncTearDown(self):
        await self.engine.dispose()
        self.temp.cleanup()

    async def build(self, user_id: int, builder: KnowledgeWikiBuilder | None = None):
        async with self.sessions() as db:
            builder = builder or KnowledgeWikiBuilder(db, user_id)
            size, manifest = await builder.build()
        return builder, manifest, size

    @staticmethod
    def decode_md(files: dict[str, bytes]) -> dict[str, str]:
        return {p: b.decode("utf-8") for p, b in files.items() if p.endswith(".md")}

    _DIRS = {"M": "materials", "C": "chapters", "N": "notes"}

    @classmethod
    def files_with(cls, files: dict[str, bytes], prefix: str, entity_id: int) -> list[str]:
        marker = f"{prefix}{entity_id}-"
        directory = cls._DIRS[prefix] + "/"
        return sorted(
            p for p in files if p.startswith(directory) and Path(p).name.startswith(marker)
        )

    def assert_clean_zip_paths(self, files: dict[str, bytes]):
        for path in files:
            assert not path.startswith("/"), path
            assert "\\" not in path, path
            assert ".." not in path, path
            assert not any(seg in ("", ".", "..") for seg in path.split("/")), path
            assert not any(
                ord(ch) < 32 or ord(ch) == 127 or unicodedata.category(ch) in ("Cc", "Cf", "Zl", "Zp")
                for ch in path
            ), repr(path)
            assert path.endswith((".md", ".json")), path

    def assert_wikilinks_sound(self, files: dict[str, bytes]):
        targets = valid_targets(files)
        for path, text in self.decode_md(files).items():
            for match in WIKILINK_RE.finditer(text):
                target, display = match.group(1), match.group(2)
                assert target in targets, f"{path}: unresolved wikilink target {target!r}"
                assert not any(ch in display for ch in "|[]"), f"{path}: unsafe display {display!r}"
                assert "\n" not in display and "\r" not in display, f"{path}: multi-line display"
            remainder = WIKILINK_RE.sub("", text)
            assert "[[" not in remainder, f"{path}: unparsable '[[' remains"
            assert "]]" not in remainder, f"{path}: unparsable ']]' remains"


class CrossUserIsolationTests(_WikiHardeningBase):
    async def test_other_user_entities_and_cross_links_never_leak(self):
        async with self.sessions.begin() as db:
            a = User(username="hard_a", email="hard-a@example.com", hashed_password="hash")
            b = User(username="hard_b", email="hard-b@example.com", hashed_password="hash")
            db.add_all([a, b])
            await db.flush()
            a_id, b_id = int(a.id), int(b.id)

            b_mat = Material(user_id=b.id, title="B机密资料", file_type="pdf")
            db.add(b_mat)
            await db.flush()
            b_chap = Chapter(material_id=b_mat.id, title="B机密章节", order_index=1)
            db.add(b_chap)
            await db.flush()
            b_note = Note(
                user_id=b.id, title="B机密笔记", content="B机密正文",
                material_id=b_mat.id, chapter_id=b_chap.id,
            )
            db.add(b_note)
            await db.flush()
            db.add(NoteLink(note_id=b_note.id, link_type="material", link_id=b_mat.id))
            db.add(NoteLink(note_id=b_note.id, link_type="chapter", link_id=b_chap.id))
            db.add(MaterialHighlight(
                user_id=b.id, material_id=b_mat.id, chapter_id=b_chap.id,
                quote="B机密高亮", start_offset=0, end_offset=10,
            ))
            b_q = Question(
                user_id=b.id, chapter_id=b_chap.id, content="B机密题目",
                answer="B机密答案", explanation="B机密解析",
            )
            db.add(b_q)
            await db.flush()
            db.add(WrongQuestion(user_id=b.id, question_id=b_q.id, wrong_count=2))
            # A second B question referenced by A's WrongQuestion row.
            b_q2 = Question(
                user_id=b.id, chapter_id=b_chap.id, content="B第二道机密题目",
                answer="B第二答案",
            )
            db.add(b_q2)
            await db.flush()
            db.add(WrongQuestion(user_id=a.id, question_id=b_q2.id, wrong_count=4))

            a_mat = Material(user_id=a.id, title="A公开资料", file_type="pdf")
            db.add(a_mat)
            await db.flush()
            a_chap = Chapter(material_id=a_mat.id, title="A公开章节", order_index=1)
            db.add(a_chap)
            await db.flush()
            a_note = Note(
                user_id=a.id, title="A公开笔记", content="A公开正文",
                material_id=a_mat.id, chapter_id=a_chap.id,
            )
            # Notes whose links point at B's objects (application-level corruption).
            a_note_link_leak = Note(
                user_id=a.id, title="A链接外泄", content="A正文一", material_id=None, chapter_id=None,
            )
            a_note_fk_leak = Note(
                user_id=a.id, title="A直连外泄", content="A正文二",
                material_id=b_mat.id, chapter_id=b_chap.id,
            )
            db.add_all([a_note, a_note_link_leak, a_note_fk_leak])
            await db.flush()
            db.add(NoteLink(note_id=a_note_link_leak.id, link_type="material", link_id=b_mat.id))
            db.add(NoteLink(note_id=a_note_link_leak.id, link_type="chapter", link_id=b_chap.id))
            db.add(MaterialHighlight(
                user_id=a.id, material_id=a_mat.id, chapter_id=a_chap.id,
                quote="A公开高亮", start_offset=0, end_offset=5,
            ))
            # Cross-owned highlight attached to A's material/chapter.
            db.add(MaterialHighlight(
                user_id=b.id, material_id=a_mat.id, chapter_id=a_chap.id,
                quote="B越权高亮", start_offset=50, end_offset=60,
            ))
            a_q = Question(
                user_id=a.id, chapter_id=a_chap.id, content="A公开题目", answer="A公开答案",
            )
            db.add(a_q)
            await db.flush()
            db.add(WrongQuestion(user_id=a.id, question_id=a_q.id, wrong_count=1))

            ids = {
                "a_mat": int(a_mat.id), "a_chap": int(a_chap.id),
                "a_note_fk_leak": int(a_note_fk_leak.id),
                "b_mat": int(b_mat.id), "b_chap": int(b_chap.id),
            }

        builder, manifest, _ = await self.build(a_id)
        files = builder.files
        combined = b"".join(files.values())

        for secret in (
            "B机密资料", "B机密章节", "B机密笔记", "B机密正文", "B机密高亮",
            "B机密题目", "B机密答案", "B机密解析", "B第二道机密题目",
            "B第二答案", "B越权高亮",
        ):
            assert secret.encode() not in combined, f"leaked {secret}"
        assert f"[[M{ids['b_mat']}" not in combined.decode("utf-8")
        assert f"[[C{ids['b_chap']}" not in combined.decode("utf-8")

        assert manifest["counts"] == {"materials": 1, "chapters": 1, "notes": 3, "wrong_questions": 1}
        wq_text = files["review/wrong-questions.md"].decode("utf-8")
        assert "A公开题目" in wq_text
        assert wq_text.count("## 题目") == 1

        # Notes that only (wrongly) point at another user's objects must not emit a 来源 section.
        leak_pages = self.files_with(files, "N", ids["a_note_fk_leak"])
        assert len(leak_pages) == 1, files.keys()
        leak_page = files[leak_pages[0]].decode("utf-8")
        assert "## 来源" not in leak_page
        assert "B机密" not in leak_page
        for path, text in self.decode_md(files).items():
            if path == leak_pages[0]:
                continue
            assert "B机密" not in text

        self.assert_wikilinks_sound(files)

        # And building for B must not include A's material/chapter/note/question/highlight.
        b_builder, b_manifest, _ = await self.build(b_id)
        b_combined = b"".join(b_builder.files.values())
        for secret in (
            "A公开资料", "A公开章节", "A公开正文", "A公开高亮", "A公开题目",
            "A公开答案", "A链接外泄", "A直连外泄", "A正文一", "A正文二",
        ):
            assert secret.encode() not in b_combined, f"leaked into B: {secret}"
        assert f"[[M{ids['a_mat']}" not in b_combined.decode("utf-8")
        assert f"[[C{ids['a_chap']}" not in b_combined.decode("utf-8")
        assert b_manifest["counts"] == {"materials": 1, "chapters": 1, "notes": 1, "wrong_questions": 1}


class LessonCorruptionTests(_WikiHardeningBase):
    async def test_missing_or_invalid_lesson_json_degrades_without_failing_build(self):
        async with self.sessions.begin() as db:
            user = User(username="lesson_u", email="lesson@example.com", hashed_password="hash")
            db.add(user)
            await db.flush()
            mat = Material(user_id=user.id, title="残章资料", file_type="pdf")
            db.add(mat)
            await db.flush()
            chapters = [
                Chapter(material_id=mat.id, title="缺课时包", order_index=1, lesson_json=None),
                Chapter(material_id=mat.id, title="空对象课时包", order_index=2, lesson_json={}),
                Chapter(material_id=mat.id, title="缺字段课时包", order_index=3,
                        lesson_json={"objective": "只有目标"}),
                Chapter(material_id=mat.id, title="要点数不足", order_index=4,
                        lesson_json={"objective": "目标", "key_points": ["只有一条"]}),
                Chapter(material_id=mat.id, title="异形课时包", order_index=5,
                        lesson_json=["not", "an", "object"]),
            ]
            db.add_all(chapters)
            await db.flush()
            chapter_ids = [(c.id, c.title) for c in chapters]
            uid = int(user.id)

        builder, manifest, _ = await self.build(uid)
        files = builder.files
        assert manifest["counts"]["chapters"] == len(chapters)
        for cid, title in chapter_ids:
            paths = self.files_with(files, "C", cid)
            assert len(paths) == 1, files.keys()
            text = files[paths[0]].decode("utf-8")
            assert f"# {title}" in text
            assert "来源资料：[[M" in text
            for lesson_heading in ("## 一句话心智模型", "## 本课目标", "## 3 个要点", "## 先答后揭晓", "## 关键术语", "## 小结"):
                assert lesson_heading not in text, f"{title} unexpectedly rendered {lesson_heading}"
            meta = parse_frontmatter(text)
            assert meta["title"] == title
            assert meta["id"] == cid
        self.assert_clean_zip_paths(files)


class DeterminismAndManifestTests(_WikiHardeningBase):
    async def test_repeated_builds_are_byte_identical_and_manifest_is_consistent(self):
        same_ts = datetime(2026, 1, 2, 3, 4, 5)
        async with self.sessions.begin() as db:
            user = User(username="det_u", email="det@example.com", hashed_password="hash")
            db.add(user)
            await db.flush()
            mat = Material(user_id=user.id, title="确定性资料", file_type="pdf")
            db.add(mat)
            await db.flush()
            ch1 = Chapter(material_id=mat.id, title="第一章", order_index=1)
            ch2 = Chapter(material_id=mat.id, title="第二章", order_index=2)
            db.add_all([ch1, ch2])
            await db.flush()
            db.add_all([
                MaterialHighlight(user_id=user.id, material_id=mat.id, chapter_id=ch1.id,
                                  quote="同秒高亮一", created_at=same_ts, start_offset=1, end_offset=2),
                MaterialHighlight(user_id=user.id, material_id=mat.id, chapter_id=ch1.id,
                                  quote="同秒高亮二", created_at=same_ts, start_offset=3, end_offset=4),
                MaterialHighlight(user_id=user.id, material_id=mat.id, chapter_id=None,
                                  quote="同秒高亮三", created_at=same_ts, start_offset=5, end_offset=6),
            ])
            n1 = Note(user_id=user.id, title="确定性笔记一", content="正文一", material_id=mat.id,
                      chapter_id=ch1.id, tags='["a"]')
            n2 = Note(user_id=user.id, title="确定性笔记二", content="正文二")
            db.add_all([n1, n2])
            await db.flush()
            db.add_all([
                NoteLink(note_id=n1.id, link_type="chapter", link_id=ch1.id),
                NoteLink(note_id=n2.id, link_type="material", link_id=mat.id),
                NoteLink(note_id=n2.id, link_type="chapter", link_id=ch2.id),
            ])
            q1 = Question(user_id=user.id, chapter_id=ch1.id, content="题目一", answer="答案一")
            q2 = Question(user_id=user.id, chapter_id=ch2.id, content="题目二", answer="答案二")
            db.add_all([q1, q2])
            await db.flush()
            db.add_all([
                WrongQuestion(user_id=user.id, question_id=q1.id, wrong_count=1, last_wrong_at=same_ts),
                WrongQuestion(user_id=user.id, question_id=q2.id, wrong_count=2, last_wrong_at=same_ts),
            ])
            uid = int(user.id)

        builder1, manifest1, size1 = await self.build(uid)
        builder2, manifest2, size2 = await self.build(uid)

        assert isinstance(size1, int) and size1 > 0
        assert set(builder1.files) == set(builder2.files)
        for path in builder1.files:
            assert isinstance(builder1.files[path], bytes)
            if path != "manifest.json":
                assert builder1.files[path] == builder2.files[path], f"non-deterministic bytes: {path}"
        assert manifest1["files"] == manifest2["files"]
        assert manifest1["counts"] == manifest2["counts"]

        # Manifest covers every non-manifest file exactly once, sorted, with matching hash/size.
        manifest_paths = [entry["path"] for entry in manifest1["files"]]
        assert manifest_paths == sorted(manifest_paths)
        assert "manifest.json" not in manifest_paths
        assert set(manifest_paths) == set(builder1.files) - {"manifest.json"}
        assert len(manifest_paths) == len(set(manifest_paths))
        for entry in manifest1["files"]:
            content = builder1.files[entry["path"]]
            assert entry["size"] == len(content)
            assert entry["sha256"] == hashlib.sha256(content).hexdigest()

        # A single builder instance can be rebuilt without duplicating state/counts.
        async with self.sessions() as db:
            reusable = KnowledgeWikiBuilder(db, uid)
            _, first_manifest = await reusable.build()
            _, second_manifest = await reusable.build()
            assert first_manifest["counts"] == second_manifest["counts"]
            assert first_manifest["files"] == second_manifest["files"]
            assert set(reusable.files) == set(builder1.files)

        self.assert_clean_zip_paths(builder1.files)
        self.assert_wikilinks_sound(builder1.files)


class FilenameSafetyTests(_WikiHardeningBase):
    async def test_hostile_titles_produce_safe_unique_paths(self):
        hostile_titles = [
            "../../etc/passwd",
            "/absolute/path",
            "..\\windows\\path",
            "...",
            "",
            "???",
            "a\x01b\x1fc\td\ne\x7f",
            "x" * 300,
            "a.b.c",
            "cafe\u0301",
            "同名标题",
            "同名标题",
        ]
        async with self.sessions.begin() as db:
            user = User(username="name_u", email="name@example.com", hashed_password="hash")
            db.add(user)
            await db.flush()
            mat_ids = []
            for i, title in enumerate(hostile_titles):
                mat = Material(user_id=user.id, title=title, file_type="pdf")
                db.add(mat)
                await db.flush()
                mat_ids.append(int(mat.id))
                ch = Chapter(material_id=mat.id, title=title, order_index=i)
                db.add(ch)
                await db.flush()
                note_title = None if i == 0 else title
                db.add(Note(
                    user_id=user.id, title=note_title, content=f"正文 {i}",
                    material_id=mat.id, chapter_id=ch.id,
                ))
            await db.flush()
            uid = int(user.id)

        builder, manifest, _ = await self.build(uid)
        files = builder.files
        self.assert_clean_zip_paths(files)
        assert manifest["counts"]["materials"] == len(hostile_titles)
        assert manifest["counts"]["chapters"] == len(hostile_titles)
        assert manifest["counts"]["notes"] == len(hostile_titles)

        # Every entity id has exactly one page and pages never collide.
        all_paths = [p for p in files if p.endswith(".md")]
        assert len(all_paths) == len(set(all_paths))
        for mid in mat_ids:
            matched = [
                p for p in files
                if p.startswith("materials/M") and p.split("/", 1)[1].startswith(f"M{mid}-")
            ]
            assert len(matched) == 1, f"material {mid}: {matched}"
            slug = matched[0].split("/", 1)[1][len(f"M{mid}-") : -3]
            assert slug and len(slug) <= 40
            assert "." not in slug and "/" not in slug and "\\" not in slug

        decode = self.decode_md(files)
        untitled_slugs = set()
        for path, text in decode.items():
            if not (path.startswith("materials/M") or path.startswith("chapters/C") or path.startswith("notes/N")):
                continue
            stem = Path(path).stem
            slug = stem.split("-", 1)[1]
            if "untitled" in slug:
                untitled_slugs.add(slug)
            assert ".." not in path
        # Empty / punctuation-only / None titles all fall back to "untitled".
        assert any(
            p.startswith("materials/") and p.endswith("-untitled.md") for p in files
        ), sorted(files)
        assert any(p.startswith("chapters/") and p.endswith("-untitled.md") for p in files)
        assert any(p.startswith("notes/") and p.endswith("-untitled.md") for p in files)

        # Direct slugify contract for path-hostile inputs.
        for hostile in ("..", "../..", "a..b", "....", "/", "\\", "a/b", "a.b", ".hidden", "..\\x"):
            slug = slugify(hostile)
            assert slug
            assert ".." not in slug, (hostile, slug)
            assert "/" not in slug and "\\" not in slug, (hostile, slug)
            assert "." not in slug, (hostile, slug)
            assert "\x00" not in slug and "\n" not in slug
        assert slugify("") == "untitled"
        assert slugify("...") == "untitled"
        assert slugify("???") == "untitled"
        assert slugify("cafe\u0301") == "café"
        assert len(slugify("y" * 500)) == 40


class WikilinkEscapingTests(_WikiHardeningBase):
    async def test_hostile_titles_do_not_break_wikilinks_or_index(self):
        mat_title = "M|Pipe [Bracket]\nNewline"
        chap_title = "C]] [[inject|pipe\tTab"
        note_title = "N\nline|pipe[bracket]"
        async with self.sessions.begin() as db:
            user = User(username="link_u", email="link@example.com", hashed_password="hash")
            db.add(user)
            await db.flush()
            mat = Material(user_id=user.id, title=mat_title, file_type="pdf")
            db.add(mat)
            await db.flush()
            chap = Chapter(material_id=mat.id, title=chap_title, order_index=1)
            db.add(chap)
            await db.flush()
            note = Note(user_id=user.id, title=note_title, content="正文", material_id=mat.id,
                        chapter_id=chap.id)
            db.add(note)
            await db.flush()
            db.add(NoteLink(note_id=note.id, link_type="chapter", link_id=chap.id))
            q = Question(user_id=user.id, chapter_id=chap.id, content="题干", answer="答案")
            db.add(q)
            await db.flush()
            db.add(WrongQuestion(user_id=user.id, question_id=q.id, wrong_count=1))
            ids = {"mat": int(mat.id), "chap": int(chap.id), "note": int(note.id)}
            uid = int(user.id)

        builder, _, _ = await self.build(uid)
        files = builder.files
        self.assert_wikilinks_sound(files)

        index = files["index.md"].decode("utf-8")
        for target_prefix, entity_id in (
            ("M", ids["mat"]), ("C", ids["chap"]), ("N", ids["note"]),
        ):
            assert index.count(f"[[{target_prefix}{entity_id}-") == 1, (target_prefix, index)
        assert "## 资料" in index and "## 章节" in index and "## 笔记" in index and "## 错题" in index

        # Titles with newlines are escaped to a single line in H1 / link display.
        escaped_mat = escape_wikilink_title(mat_title)
        escaped_chap = escape_wikilink_title(chap_title)
        assert "\n" not in escaped_mat and "\r" not in escaped_mat
        assert "|" not in escaped_mat and "[" not in escaped_mat and "]" not in escaped_mat

        mat_page = files[self.files_with(files, "M", ids["mat"])[0]].decode("utf-8")
        chap_page = files[self.files_with(files, "C", ids["chap"])[0]].decode("utf-8")
        note_page = files[self.files_with(files, "N", ids["note"])[0]].decode("utf-8")
        assert f"# {escaped_mat}" in mat_page.splitlines()
        assert f"# {escaped_chap}" in chap_page.splitlines()
        assert any(line.startswith("来源资料：[[") for line in chap_page.splitlines())
        assert any(line.startswith("- 资料：[[") for line in note_page.splitlines())
        assert any(line.startswith("- 章节：[[") for line in note_page.splitlines())
        for text in (mat_page, chap_page, note_page):
            head, _ = split_frontmatter(text)
            assert len([line for line in head.splitlines() if line.startswith("title:")]) == 1

        # Raw titles are preserved verbatim inside JSON-quoted frontmatter.
        assert parse_frontmatter(mat_page)["title"] == mat_title
        assert parse_frontmatter(chap_page)["title"] == chap_title
        assert parse_frontmatter(note_page)["title"] == note_title

    async def test_escape_wikilink_title_strips_control_characters(self):
        raw = "A|B[C]\nD\rE\tF\x01G\u2028H"
        escaped = escape_wikilink_title(raw)
        assert "|" not in escaped and "[" not in escaped and "]" not in escaped
        assert "\n" not in escaped and "\r" not in escaped and "\t" not in escaped
        assert "\x01" not in escaped and "\u2028" not in escaped
        assert escaped.startswith("A｜B［C］ D E F G H")


class DedupTests(_WikiHardeningBase):
    async def test_notes_and_highlights_are_deduplicated(self):
        async with self.sessions.begin() as db:
            user = User(username="dedup_u", email="dedup@example.com", hashed_password="hash")
            db.add(user)
            await db.flush()
            mat = Material(user_id=user.id, title="去重资料", file_type="pdf")
            db.add(mat)
            await db.flush()
            chap = Chapter(material_id=mat.id, title="去重章节", order_index=1)
            db.add(chap)
            await db.flush()
            note = Note(user_id=user.id, title="去重笔记", content="正文", material_id=mat.id,
                        chapter_id=chap.id)
            db.add(note)
            await db.flush()
            # Direct associations plus duplicated NoteLink rows for the same targets.
            for _ in range(2):
                db.add(NoteLink(note_id=note.id, link_type="chapter", link_id=chap.id))
                db.add(NoteLink(note_id=note.id, link_type="material", link_id=mat.id))
            db.add(MaterialHighlight(user_id=user.id, material_id=mat.id, chapter_id=chap.id,
                                     quote="唯一高亮", note="唯一备注", start_offset=0, end_offset=4))
            ids = {"mat": int(mat.id), "chap": int(chap.id), "note": int(note.id)}
            uid = int(user.id)

        builder, _, _ = await self.build(uid)
        files = builder.files
        mat_page = files[self.files_with(files, "M", ids["mat"])[0]].decode("utf-8")
        chap_page = files[self.files_with(files, "C", ids["chap"])[0]].decode("utf-8")
        note_page = files[self.files_with(files, "N", ids["note"])[0]].decode("utf-8")

        for page in (mat_page, chap_page):
            assert page.count("## 关联笔记") == 1
            related = page.split("## 关联笔记", 1)[1]
            link_lines = [line for line in related.splitlines() if f"[[N{ids['note']}-" in line]
            assert len(link_lines) == 1, (link_lines, page)
            assert page.count(f"[[N{ids['note']}-") == 1

        assert note_page.count("## 来源") == 1
        assert len([line for line in note_page.splitlines() if line.startswith("- 资料：[[M")]) == 1
        assert len([line for line in note_page.splitlines() if line.startswith("- 章节：[[C")]) == 1

        for page in (mat_page, chap_page):
            assert page.count("唯一高亮") == 1
            assert page.count("唯一备注") == 1
            assert page.count("## 原文高亮") == 1


class EmptyUserTests(_WikiHardeningBase):
    async def test_empty_user_still_gets_index_manifest_and_empty_wrong_questions(self):
        async with self.sessions.begin() as db:
            user = User(username="empty_u", email="empty@example.com", hashed_password="hash")
            db.add(user)
            await db.flush()
            uid = int(user.id)

        builder, manifest, _ = await self.build(uid)
        files = builder.files
        assert set(files) == {"index.md", "review/wrong-questions.md", "manifest.json"}
        assert manifest["counts"] == {
            "materials": 0, "chapters": 0, "notes": 0, "wrong_questions": 0,
        }
        assert manifest["truncated"] == []
        assert manifest["kind"] == "knowledge_wiki" and manifest["version"] == 1
        index = files["index.md"].decode("utf-8")
        assert index.startswith("# 知识 Wiki")
        for heading in ("## 资料", "## 章节", "## 笔记", "## 错题"):
            assert heading not in index
        wq = files["review/wrong-questions.md"].decode("utf-8")
        assert "# 错题复习" in wq and "暂无错题" in wq

        entries = manifest["files"]
        assert [e["path"] for e in entries] == ["index.md", "review/wrong-questions.md"]
        for entry in entries:
            content = files[entry["path"]]
            assert entry["size"] == len(content)
            assert entry["sha256"] == hashlib.sha256(content).hexdigest()


class FrontmatterInjectionTests(_WikiHardeningBase):
    async def test_titles_and_tags_cannot_break_or_inject_frontmatter(self):
        hostile_mat = '恶意"\n---\ntype: hacked\nid: 999'
        hostile_chap = 'chap"\r\n---\nid: 999\n title: x'
        hostile_note = 'note"\n---\ntype: hacked\u2028line\u2029para'
        hostile_tags = ["正常", 'quote" tag', "newline\ninjected: yes", "brackets]here"]
        async with self.sessions.begin() as db:
            user = User(username="fm_u", email="fm@example.com", hashed_password="hash")
            db.add(user)
            await db.flush()
            mat = Material(user_id=user.id, title=hostile_mat, file_type="pdf")
            db.add(mat)
            await db.flush()
            chap = Chapter(material_id=mat.id, title=hostile_chap, order_index=1)
            db.add(chap)
            await db.flush()
            note = Note(user_id=user.id, title=hostile_note, content="正文",
                        material_id=mat.id, chapter_id=chap.id,
                        tags=json.dumps(hostile_tags, ensure_ascii=False))
            db.add(note)
            await db.flush()
            ids = {"mat": int(mat.id), "chap": int(chap.id), "note": int(note.id)}
            uid = int(user.id)

        builder, _, _ = await self.build(uid)
        files = builder.files
        mat_page = files[self.files_with(files, "M", ids["mat"])[0]].decode("utf-8")
        chap_page = files[self.files_with(files, "C", ids["chap"])[0]].decode("utf-8")
        note_page = files[self.files_with(files, "N", ids["note"])[0]].decode("utf-8")

        for page, title, entity_id, page_type in (
            (mat_page, hostile_mat, ids["mat"], "material"),
            (chap_page, hostile_chap, ids["chap"], "chapter"),
            (note_page, hostile_note, ids["note"], "note"),
        ):
            head, _ = split_frontmatter(page)
            assert not any(line.startswith("---") for line in head.splitlines()), head
            assert "\u2028" not in head and "\u2029" not in head
            meta = parse_frontmatter(page)
            assert meta["title"] == title
            assert meta["type"] == page_type
            assert meta["id"] == entity_id
            assert meta["id"] != 999
            type_lines = [line for line in head.splitlines() if line.startswith("type:")]
            assert len(type_lines) == 1

        note_meta = parse_frontmatter(note_page)
        assert note_meta["tags"] == hostile_tags

    def test_safe_frontmatter_value_escapes_line_separators_and_c1_controls(self):
        raw = "a\u2028b\u2029c\x85d\x7fe"
        encoded = safe_frontmatter_value(raw)
        for bad in ("\u2028", "\u2029", "\x85", "\x7f"):
            assert bad not in encoded, repr(bad)
        assert json.loads(encoded) == raw
        assert safe_frontmatter_value('x"y\nz') == '"x\\"y\\nz"'
        assert safe_frontmatter_value(["a", 'b"c']) == '["a", "b\\"c"]'


class WrongQuestionHardeningTests(_WikiHardeningBase):
    async def test_retracted_cross_user_and_ordering(self):
        same_ts = datetime(2026, 2, 3, 4, 5, 6)
        async with self.sessions.begin() as db:
            a = User(username="wq_a", email="wq-a@example.com", hashed_password="hash")
            b = User(username="wq_b", email="wq-b@example.com", hashed_password="hash")
            db.add_all([a, b])
            await db.flush()
            mat = Material(user_id=a.id, title="错题资料", file_type="pdf")
            db.add(mat)
            await db.flush()
            chap = Chapter(material_id=mat.id, title="错题章节", order_index=1)
            db.add(chap)
            await db.flush()
            b_mat = Material(user_id=b.id, title="B资料", file_type="pdf")
            db.add(b_mat)
            await db.flush()
            b_chap = Chapter(material_id=b_mat.id, title="B章节", order_index=1)
            db.add(b_chap)
            await db.flush()

            q1 = Question(user_id=a.id, chapter_id=chap.id, content="保留题目一", answer="答一")
            q2 = Question(user_id=a.id, chapter_id=chap.id, content="保留题目二", answer="答二")
            q3 = Question(user_id=a.id, chapter_id=chap.id, content="已撤回题目", answer="答三")
            b_q = Question(user_id=b.id, chapter_id=b_chap.id, content="他人题目", answer="他人答案")
            db.add_all([q1, q2, q3, b_q])
            await db.flush()
            wq1 = WrongQuestion(user_id=a.id, question_id=q1.id, wrong_count=1, last_wrong_at=same_ts)
            wq2 = WrongQuestion(user_id=a.id, question_id=q2.id, wrong_count=2, last_wrong_at=same_ts)
            wq3 = WrongQuestion(user_id=a.id, question_id=q3.id, wrong_count=3,
                                last_wrong_at=same_ts, retracted_at=same_ts)
            wq_cross = WrongQuestion(user_id=a.id, question_id=b_q.id, wrong_count=9)
            db.add_all([wq1, wq2, wq3, wq_cross])
            await db.flush()
            ids = {"wq1": int(wq1.id), "wq2": int(wq2.id)}
            uid = int(a.id)

        builder, manifest, _ = await self.build(uid)
        text = builder.files["review/wrong-questions.md"].decode("utf-8")
        assert manifest["counts"]["wrong_questions"] == 2
        assert text.count("## 题目") == 2
        assert "保留题目一" in text and "保留题目二" in text
        assert "已撤回题目" not in text and "他人题目" not in text and "他人答案" not in text
        # Equal last_wrong_at timestamps must still produce a deterministic order (id desc).
        assert text.index(f"## 题目 {ids['wq2']}") < text.index(f"## 题目 {ids['wq1']}")


class HighlightHardeningTests(_WikiHardeningBase):
    async def test_highlight_attribution_multiline_note_and_crlf(self):
        async with self.sessions.begin() as db:
            a = User(username="hl_a", email="hl-a@example.com", hashed_password="hash")
            b = User(username="hl_b", email="hl-b@example.com", hashed_password="hash")
            db.add_all([a, b])
            await db.flush()
            mat = Material(user_id=a.id, title="高亮资料", file_type="pdf")
            db.add(mat)
            await db.flush()
            c1 = Chapter(material_id=mat.id, title="第一章", order_index=1)
            c2 = Chapter(material_id=mat.id, title="第二章", order_index=2)
            c3 = Chapter(material_id=mat.id, title="第三章", order_index=3)
            db.add_all([c1, c2, c3])
            await db.flush()
            h1 = MaterialHighlight(
                user_id=a.id, material_id=mat.id, chapter_id=c1.id, color="amber",
                quote="第一行\n第二行", note="备注一\r\n备注二\r备注三",
                start_offset=0, end_offset=10,
            )
            h2 = MaterialHighlight(
                user_id=a.id, material_id=mat.id, chapter_id=c2.id, color="blue",
                quote="第二章高亮", start_offset=20, end_offset=30,
            )
            h3 = MaterialHighlight(
                user_id=a.id, material_id=mat.id, chapter_id=None, color="amber",
                quote="整本高亮", start_offset=40, end_offset=50,
            )
            h4 = MaterialHighlight(
                user_id=b.id, material_id=mat.id, chapter_id=c1.id, color="amber",
                quote="越权高亮", start_offset=60, end_offset=70,
            )
            db.add_all([h1, h2, h3, h4])
            ids = {"mat": int(mat.id), "c1": int(c1.id), "c2": int(c2.id), "c3": int(c3.id)}
            uid = int(a.id)

        builder, _, _ = await self.build(uid)
        files = builder.files
        mat_page = files[self.files_with(files, "M", ids["mat"])[0]].decode("utf-8")
        c1_page = files[self.files_with(files, "C", ids["c1"])[0]].decode("utf-8")
        c2_page = files[self.files_with(files, "C", ids["c2"])[0]].decode("utf-8")
        c3_page = files[self.files_with(files, "C", ids["c3"])[0]].decode("utf-8")

        assert "\r" not in c1_page and "\r" not in mat_page
        assert "> [!quote|amber] 第一行 第二行" in c1_page
        assert "> 备注一\n> 备注二\n> 备注三" in c1_page
        assert c1_page.count("第一行") == 1
        assert "整本高亮" not in c1_page  # chapter has its own highlights -> no fallback
        assert "第二章高亮" not in c1_page
        assert "越权高亮" not in c1_page

        assert "第二章高亮" in c2_page and "第一行" not in c2_page and "整本高亮" not in c2_page
        # Chapter without highlights falls back to material-level (chapter_id is None) ones only.
        assert "整本高亮" in c3_page and "第一行" not in c3_page and "第二章高亮" not in c3_page
        assert "越权高亮" not in c3_page

        for quote in ("第一行 第二行", "第二章高亮", "整本高亮"):
            assert mat_page.count(quote) == 1, quote
        assert "越权高亮" not in mat_page


class WriteZipContractTests(_WikiHardeningBase):
    async def test_write_knowledge_wiki_zip_contract_and_zip_paths(self):
        async with self.sessions.begin() as db:
            a = User(username="zip_a", email="zip-a@example.com", hashed_password="hash")
            b = User(username="zip_b", email="zip-b@example.com", hashed_password="hash")
            db.add_all([a, b])
            await db.flush()
            mat = Material(user_id=a.id, title="ZIP资料", file_type="pdf")
            b_mat = Material(user_id=b.id, title="ZIP他人资料", file_type="pdf")
            db.add_all([mat, b_mat])
            await db.flush()
            chap = Chapter(material_id=mat.id, title="ZIP章节", order_index=1)
            db.add(chap)
            b_chap = Chapter(material_id=b_mat.id, title="ZIP他人章节", order_index=1)
            db.add(b_chap)
            await db.flush()
            db.add_all([
                Note(user_id=a.id, title="ZIP笔记", content="ZIP正文", material_id=mat.id, chapter_id=chap.id),
                Note(user_id=b.id, title="ZIP他人笔记", content="ZIP他人正文"),
                MaterialHighlight(user_id=a.id, material_id=mat.id, chapter_id=chap.id,
                                  quote="ZIP高亮", start_offset=0, end_offset=3),
                MaterialHighlight(user_id=b.id, material_id=mat.id, quote="ZIP越权高亮",
                                  start_offset=10, end_offset=13),
            ])
            q = Question(user_id=a.id, chapter_id=chap.id, content="ZIP题目", answer="ZIP答案")
            bq = Question(user_id=b.id, chapter_id=b_chap.id, content="ZIP他人题目", answer="他人答案")
            db.add_all([q, bq])
            await db.flush()
            db.add_all([
                WrongQuestion(user_id=a.id, question_id=q.id, wrong_count=1),
                WrongQuestion(user_id=b.id, question_id=bq.id, wrong_count=1),
            ])
            uid = int(a.id)

        destination = self.path / "nested" / "deep" / "wiki.zip"
        async with self.sessions() as db:
            size, manifest = await write_knowledge_wiki_zip(db, uid, destination)

        assert isinstance(size, int) and isinstance(manifest, dict)
        assert destination.exists()
        assert size == destination.stat().st_size
        assert manifest["kind"] == "knowledge_wiki"
        assert manifest["counts"] == {"materials": 1, "chapters": 1, "notes": 1, "wrong_questions": 1}

        with zipfile.ZipFile(io.BytesIO(destination.read_bytes())) as archive:
            names = archive.namelist()
            assert names == sorted(names)
            assert len(names) == len(set(names))
            self.assert_clean_zip_paths({n: archive.read(n) for n in names})
            entry_paths = [e["path"] for e in manifest["files"]]
            assert set(names) == set(entry_paths) | {"manifest.json"}
            assert "manifest.json" not in entry_paths
            for entry in manifest["files"]:
                content = archive.read(entry["path"])
                assert entry["size"] == len(content)
                assert entry["sha256"] == hashlib.sha256(content).hexdigest()
            combined = b"".join(archive.read(n) for n in names)
            for secret in ("ZIP他人资料", "ZIP他人章节", "ZIP他人笔记", "ZIP他人正文", "ZIP他人题目", "ZIP越权高亮"):
                assert secret.encode() not in combined, secret

        # build() public contract: (int, dict) and builder.files: dict[str, bytes].
        builder, built_manifest, built_size = await self.build(uid)
        assert isinstance(built_size, int) and built_size > 0
        assert isinstance(built_manifest, dict)
        assert all(isinstance(k, str) and isinstance(v, bytes) for k, v in builder.files.items())


if __name__ == "__main__":
    unittest.main()
