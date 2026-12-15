"""Knowledge Wiki Export Service: builds a Markdown-based knowledge wiki ZIP with bi-directional links."""
from __future__ import annotations

import hashlib
import json
import logging
import re
import time
import unicodedata
import zipfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from sqlalchemy import select, func
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.config import settings
from app.database import Base
from app.schemas.lesson import LessonPack
from app.models.highlight import MaterialHighlight
from app.models.material import Material, Chapter
from app.models.note import Note, NoteLink
from app.models.question import WrongQuestion, Question
from app.services.account_data_graph import OwnershipError
from app.utils.utc import utc_now_db

logger = logging.getLogger(__name__)


# Constants
MAX_SLUG_LENGTH = 40


def slugify(text: str) -> str:
    """Generate a slug from text: NFC normalize, keep CJK/alphanum/common separators, collapse dashes, trim."""
    if not text:
        return "untitled"
    # NFC normalization
    normalized = unicodedata.normalize("NFC", text)
    # Keep Unicode letters/digits (incl. CJK), dash, underscore, dot
    result = "".join(ch if (ch.isalnum() or ch in "-_") else "-" for ch in normalized)
    # Collapse consecutive dashes
    result = re.sub(r"-+", "-", result)
    # Trim leading/trailing dashes
    result = result.strip("-")
    # Limit length
    if len(result) > MAX_SLUG_LENGTH:
        result = result[:MAX_SLUG_LENGTH].rstrip("-")
    return result if result else "untitled"


def escape_wikilink_title(title: str) -> str:
    """Escape title for the wikilink display part.

    Pipes/brackets become full-width characters, line breaks and tabs become
    spaces, and other control/format characters are dropped so a title cannot
    break a wikilink or the Markdown line it lives on.
    """
    if not title:
        return ""
    normalized = unicodedata.normalize("NFC", title)
    chars: list[str] = []
    for ch in normalized:
        if ch in "|[]":
            chars.append({"|": "｜", "[": "［", "]": "］"}[ch])
        elif ch in "\n\r\t":
            chars.append(" ")
        elif unicodedata.category(ch) in {"Cc", "Cf", "Zl", "Zp"}:
            chars.append(" ")
        else:
            chars.append(ch)
    return "".join(chars)


def safe_frontmatter_value(value: Any) -> str:
    """Return JSON for a frontmatter value that stays on one physical line.

    ``json.dumps`` escapes C0 controls and quotes, but U+2028/U+2029, C1
    controls and literal ``[[``/``]]`` remain in the output.  Escape those
    inside JSON string literals while keeping the decoded value identical.
    """
    encoded = json.dumps(value, ensure_ascii=False)
    out: list[str] = []
    in_string = False
    escaped = False
    for ch in encoded:
        if in_string:
            if escaped:
                out.append(ch)
                escaped = False
                continue
            if ch == "\\":
                out.append(ch)
                escaped = True
                continue
            if ch == '"':
                out.append(ch)
                in_string = False
                continue
            code = ord(ch)
            if ch in "[]" or code < 0x20 or 0x7F <= code <= 0x9F or code in (0x2028, 0x2029):
                out.append(f"\\u{code:04x}")
            else:
                out.append(ch)
        else:
            if ch == '"':
                in_string = True
            out.append(ch)
    return "".join(out)


def compute_sha256(content: bytes) -> str:
    """Compute SHA-256 hash of content."""
    return hashlib.sha256(content).hexdigest()


class KnowledgeWikiBuilder:
    """Builds the knowledge wiki ZIP archive."""

    def __init__(self, db: AsyncSession, user_id: int):
        self.db = db
        self.user_id = user_id
        self.files: dict[str, bytes] = {}  # path -> content
        self.file_hashes: dict[str, str] = {}  # path -> sha256
        self.counts = {
            "materials": 0,
            "chapters": 0,
            "notes": 0,
            "wrong_questions": 0,
        }
        # Maps for building wikilinks
        self.material_stems: dict[int, str] = {}  # material_id -> stem
        self.chapter_stems: dict[int, str] = {}  # chapter_id -> stem
        self.note_stems: dict[int, str] = {}  # note_id -> stem

    async def build(self) -> tuple[int, dict]:
        """Build the complete wiki and return (size, manifest)."""
        # First pass: fetch all data and compute stems
        await self._fetch_and_compute_stems()

        # Generate all markdown files
        await self._generate_index()
        await self._generate_materials()
        await self._generate_chapters()
        await self._generate_notes()
        await self._generate_wrong_questions()

        # Build manifest
        manifest = self._build_manifest()

        # Write manifest.json
        manifest_json = json.dumps(manifest, ensure_ascii=False, indent=2).encode("utf-8")
        self.files["manifest.json"] = manifest_json
        self.file_hashes["manifest.json"] = compute_sha256(manifest_json)

        # Create ZIP in memory
        import io
        zip_buffer = io.BytesIO()
        with zipfile.ZipFile(zip_buffer, "w", compression=zipfile.ZIP_DEFLATED, allowZip64=True) as archive:
            # Write files in sorted order for determinism
            for path in sorted(self.files.keys()):
                archive.writestr(path, self.files[path])

        zip_bytes = zip_buffer.getvalue()
        return len(zip_bytes), manifest

    async def _fetch_and_compute_stems(self):
        """Fetch all data and compute file stems for wikilinks."""
        # Materials
        materials = (await self.db.scalars(
            select(Material).where(Material.user_id == self.user_id).order_by(Material.id)
        )).all()
        for m in materials:
            stem = f"M{m.id}-{slugify(m.title)}"
            self.material_stems[m.id] = stem
            self.counts["materials"] += 1

        # Chapters
        chapters = (await self.db.scalars(
            select(Chapter).join(Material).where(Material.user_id == self.user_id).order_by(Chapter.id)
        )).all()
        for c in chapters:
            stem = f"C{c.id}-{slugify(c.title)}"
            self.chapter_stems[c.id] = stem
            self.counts["chapters"] += 1

        # Notes
        notes = (await self.db.scalars(
            select(Note).where(Note.user_id == self.user_id).order_by(Note.id)
        )).all()
        for n in notes:
            stem = f"N{n.id}-{slugify(n.title)}"
            self.note_stems[n.id] = stem
            self.counts["notes"] += 1

        # Wrong questions count
        wq_count = await self.db.scalar(
            select(func.count()).select_from(WrongQuestion)
            .join(Question).where(
                WrongQuestion.user_id == self.user_id,
                Question.user_id == self.user_id,
                WrongQuestion.retracted_at.is_(None),
            )
        )
        self.counts["wrong_questions"] = wq_count or 0

    def _material_wikilink(self, material_id: int) -> str:
        stem = self.material_stems.get(material_id)
        if not stem:
            return ""
        # We need to find the material title for display
        # For now, use stem as display (will be replaced with actual title in generation)
        return f"[[{stem}]]"

    def _chapter_wikilink(self, chapter_id: int, title: str = "") -> str:
        stem = self.chapter_stems.get(chapter_id)
        if not stem:
            return ""
        display = escape_wikilink_title(title) if title else stem
        return f"[[{stem}|{display}]]"

    def _note_wikilink(self, note_id: int, title: str = "") -> str:
        stem = self.note_stems.get(note_id)
        if not stem:
            return ""
        display = escape_wikilink_title(title) if title else stem
        return f"[[{stem}|{display}]]"

    async def _generate_index(self):
        """Generate index.md with table of contents."""
        lines = ["# 知识 Wiki", ""]

        # Materials section
        materials = (await self.db.scalars(
            select(Material).where(Material.user_id == self.user_id).order_by(Material.id)
        )).all()
        if materials:
            lines.append("## 资料")
            for m in materials:
                stem = self.material_stems.get(m.id)
                if stem:
                    lines.append(f"- [[{stem}|{escape_wikilink_title(m.title)}]]")
            lines.append("")

        # Chapters section - grouped by material
        chapters = (await self.db.scalars(
            select(Chapter).join(Material).where(Material.user_id == self.user_id)
            .order_by(Material.id, Chapter.order_index, Chapter.id)
        )).all()
        if chapters:
            lines.append("## 章节")
            current_material_id = None
            for c in chapters:
                if c.material_id != current_material_id:
                    current_material_id = c.material_id
                    material = await self.db.get(Material, current_material_id)
                    if material:
                        mat_stem = self.material_stems.get(current_material_id)
                        if mat_stem:
                            lines.append(f"\n### {escape_wikilink_title(material.title)}")
                stem = self.chapter_stems.get(c.id)
                if stem:
                    lines.append(f"- [[{stem}|{escape_wikilink_title(c.title)}]]")
            lines.append("")

        # Notes section
        notes = (await self.db.scalars(
            select(Note).where(Note.user_id == self.user_id).order_by(Note.id)
        )).all()
        if notes:
            lines.append("## 笔记")
            for n in notes:
                stem = self.note_stems.get(n.id)
                if stem:
                    lines.append(f"- [[{stem}|{escape_wikilink_title(n.title or '无标题')}]]")
            lines.append("")

        # Wrong questions section
        if self.counts["wrong_questions"] > 0:
            lines.append("## 错题")
            lines.append(f"- [[review/wrong-questions|错题复习]]")
            lines.append("")

        content = "\n".join(lines).encode("utf-8")
        self.files["index.md"] = content
        self.file_hashes["index.md"] = compute_sha256(content)

    async def _generate_materials(self):
        """Generate material markdown files."""
        materials = (await self.db.scalars(
            select(Material).where(Material.user_id == self.user_id).order_by(Material.id)
        )).all()

        for m in materials:
            stem = self.material_stems.get(m.id)
            if not stem:
                continue

            lines = []
            # Frontmatter
            fm = {
                "title": m.title,
                "type": "material",
                "id": m.id,
                "file_type": m.file_type,
                "created_at": m.created_at.isoformat() if m.created_at else None,
            }
            lines.append("---")
            for k, v in fm.items():
                if v is not None:
                    lines.append(f"{k}: {safe_frontmatter_value(v)}")
            lines.append("---")
            lines.append("")

            # Title
            lines.append(f"# {escape_wikilink_title(m.title)}")
            lines.append("")

            # Chapters
            chapters = (await self.db.scalars(
                select(Chapter).where(Chapter.material_id == m.id).order_by(Chapter.order_index, Chapter.id)
            )).all()
            if chapters:
                lines.append("## 章节")
                for c in chapters:
                    c_stem = self.chapter_stems.get(c.id)
                    if c_stem:
                        lines.append(f"- [[{c_stem}|{escape_wikilink_title(c.title)}]]")
                lines.append("")

            # Highlights
            highlights = (await self.db.scalars(
                select(MaterialHighlight).where(
                    MaterialHighlight.user_id == self.user_id,
                    MaterialHighlight.material_id == m.id
                ).order_by(MaterialHighlight.created_at)
            )).all()
            if highlights:
                lines.append("## 原文高亮")
                for h in highlights:
                    color = h.color or "amber"
                    quote = h.quote.replace("\r\n", "\n").replace("\r", "\n").replace("\n", " ").strip()
                    lines.append(f"> [!quote|{color}] {quote}")
                    if h.note:
                        note = h.note.replace("\r\n", "\n").replace("\r", "\n")
                        lines.append(f"> {note.replace(chr(10), chr(10) + '> ')}")
                    lines.append("")
                lines.append("")

            # Related notes
            notes = (await self.db.scalars(
                select(Note).where(
                    Note.user_id == self.user_id,
                    Note.material_id == m.id
                ).order_by(Note.id)
            )).all()

            # Also get notes linked via NoteLink
            note_links = (await self.db.scalars(
                select(NoteLink).join(Note).where(
                    Note.user_id == self.user_id,
                    NoteLink.link_type == "material",
                    NoteLink.link_id == m.id
                )
            )).all()
            linked_note_ids = {nl.note_id for nl in note_links}
            for n in notes:
                if n.id not in linked_note_ids:
                    linked_note_ids.add(n.id)

            if linked_note_ids:
                lines.append("## 关联笔记")
                for note_id in sorted(linked_note_ids):
                    note = await self.db.get(Note, note_id)
                    if note and note.user_id == self.user_id:
                        n_stem = self.note_stems.get(note.id)
                        if n_stem:
                            lines.append(f"- [[{n_stem}|{escape_wikilink_title(note.title or '无标题')}]]")
                lines.append("")

            content = "\n".join(lines).encode("utf-8")
            self.files[f"materials/{stem}.md"] = content
            self.file_hashes[f"materials/{stem}.md"] = compute_sha256(content)

    async def _generate_chapters(self):
        """Generate chapter markdown files."""
        chapters = (await self.db.scalars(
            select(Chapter).join(Material).where(Material.user_id == self.user_id).order_by(Chapter.id)
        )).all()

        for c in chapters:
            stem = self.chapter_stems.get(c.id)
            if not stem:
                continue

            material = await self.db.get(Material, c.material_id)
            mat_stem = self.material_stems.get(c.material_id) if material else None

            lines = []
            # Frontmatter
            fm = {
                "title": c.title,
                "type": "chapter",
                "id": c.id,
                "material_id": c.material_id,
                "order_index": c.order_index,
                "created_at": c.created_at.isoformat() if c.created_at else None,
            }
            lines.append("---")
            for k, v in fm.items():
                if v is not None:
                    lines.append(f"{k}: {safe_frontmatter_value(v)}")
            lines.append("---")
            lines.append("")

            # Title
            lines.append(f"# {escape_wikilink_title(c.title)}")
            lines.append("")

            # Source material link
            if mat_stem and material:
                lines.append(f"来源资料：[[{mat_stem}|{escape_wikilink_title(material.title)}]]")
                lines.append("")

            # Try to parse lesson_json
            lesson = None
            if c.lesson_json:
                try:
                    lesson = LessonPack.model_validate(c.lesson_json)
                except Exception:
                    # Validation failed, degrade gracefully
                    lesson = None

            if lesson:
                # Mental model
                if lesson.mental_model:
                    lines.append("## 一句话心智模型")
                    lines.append(lesson.mental_model)
                    lines.append("")

                # Objective
                if lesson.objective:
                    lines.append("## 本课目标")
                    lines.append(lesson.objective)
                    lines.append("")

                # Key points (exactly 3)
                if lesson.key_points:
                    lines.append("## 3 个要点")
                    for i, kp in enumerate(lesson.key_points, 1):
                        lines.append(f"{i}. {kp}")
                    lines.append("")

                # Quick checks
                if lesson.quick_checks:
                    lines.append("## 先答后揭晓")
                    for i, qc in enumerate(lesson.quick_checks, 1):
                        lines.append(f"### 问题 {i}")
                        lines.append(qc.question)
                        lines.append("")
                        lines.append("<details><summary>揭晓答案</summary>")
                        lines.append("")
                        lines.append(qc.answer)
                        lines.append("")
                        lines.append("</details>")
                        lines.append("")

                # Terms
                if lesson.terms:
                    lines.append("## 关键术语")
                    for term in lesson.terms:
                        page_info = f" (p.{term.page})" if term.page else ""
                        lines.append(f"- **{term.term}**{page_info}: {term.definition}")
                    lines.append("")

                # Summary
                if lesson.summary:
                    lines.append("## 小结")
                    lines.append(lesson.summary)
                    lines.append("")

            # Highlights for this chapter (or material if chapter has none)
            highlights = (await self.db.scalars(
                select(MaterialHighlight).where(
                    MaterialHighlight.user_id == self.user_id,
                    MaterialHighlight.chapter_id == c.id
                ).order_by(MaterialHighlight.created_at)
            )).all()

            if not highlights and material:
                highlights = (await self.db.scalars(
                    select(MaterialHighlight).where(
                        MaterialHighlight.user_id == self.user_id,
                        MaterialHighlight.material_id == material.id,
                        MaterialHighlight.chapter_id.is_(None)
                    ).order_by(MaterialHighlight.created_at)
                )).all()

            if highlights:
                lines.append("## 原文高亮")
                for h in highlights:
                    color = h.color or "amber"
                    quote = h.quote.replace("\r\n", "\n").replace("\r", "\n").replace("\n", " ").strip()
                    lines.append(f"> [!quote|{color}] {quote}")
                    if h.note:
                        note = h.note.replace("\r\n", "\n").replace("\r", "\n")
                        lines.append(f"> {note.replace(chr(10), chr(10) + '> ')}")
                    lines.append("")
                lines.append("")

            # Related notes: Note.chapter_id or NoteLink link_type=chapter
            note_ids = set()

            # Direct chapter_id
            notes_direct = (await self.db.scalars(
                select(Note).where(
                    Note.user_id == self.user_id,
                    Note.chapter_id == c.id
                ).order_by(Note.id)
            )).all()
            for n in notes_direct:
                note_ids.add(n.id)

            # NoteLinks
            note_links = (await self.db.scalars(
                select(NoteLink).join(Note).where(
                    Note.user_id == self.user_id,
                    NoteLink.link_type == "chapter",
                    NoteLink.link_id == c.id
                )
            )).all()
            for nl in note_links:
                note_ids.add(nl.note_id)

            if note_ids:
                lines.append("## 关联笔记")
                for note_id in sorted(note_ids):
                    note = await self.db.get(Note, note_id)
                    if note and note.user_id == self.user_id:
                        n_stem = self.note_stems.get(note.id)
                        if n_stem:
                            lines.append(f"- [[{n_stem}|{escape_wikilink_title(note.title or '无标题')}]]")
                lines.append("")

            content = "\n".join(lines).encode("utf-8")
            self.files[f"chapters/{stem}.md"] = content
            self.file_hashes[f"chapters/{stem}.md"] = compute_sha256(content)

    async def _generate_notes(self):
        """Generate note markdown files."""
        notes = (await self.db.scalars(
            select(Note).where(Note.user_id == self.user_id).order_by(Note.id)
        )).all()

        for n in notes:
            stem = self.note_stems.get(n.id)
            if not stem:
                continue

            lines = []
            # Frontmatter
            tags = []
            try:
                if n.tags:
                    parsed = json.loads(n.tags)
                    if isinstance(parsed, list):
                        tags = [str(t) for t in parsed if t]
            except (json.JSONDecodeError, TypeError):
                pass

            fm = {
                "title": n.title or "无标题",
                "type": "note",
                "note_type": n.note_type or "general",
                "id": n.id,
                "tags": tags,
                "created_at": n.created_at.isoformat() if n.created_at else None,
                "updated_at": n.updated_at.isoformat() if n.updated_at else None,
            }
            lines.append("---")
            for k, v in fm.items():
                if v is not None:
                    lines.append(f"{k}: {safe_frontmatter_value(v)}")
            lines.append("---")
            lines.append("")

            # Content
            lines.append(n.content or "")
            lines.append("")

            # Sources section
            source_items = []

            # Direct material_id
            if n.material_id:
                mat_stem = self.material_stems.get(n.material_id)
                if mat_stem:
                    material = await self.db.get(Material, n.material_id)
                    if material and material.user_id == self.user_id:
                        source_items.append(f"- 资料：[[{mat_stem}|{escape_wikilink_title(material.title)}]]")

            # Direct chapter_id
            if n.chapter_id:
                ch_stem = self.chapter_stems.get(n.chapter_id)
                if ch_stem:
                    chapter = await self.db.get(Chapter, n.chapter_id)
                    if chapter:
                        source_items.append(f"- 章节：[[{ch_stem}|{escape_wikilink_title(chapter.title)}]]")

            # NoteLinks to material
            note_links_material = (await self.db.scalars(
                select(NoteLink).join(Note).where(
                    Note.user_id == self.user_id,
                    NoteLink.note_id == n.id,
                    NoteLink.link_type == "material"
                )
            )).all()
            for nl in note_links_material:
                mat_stem = self.material_stems.get(nl.link_id)
                if mat_stem:
                    material = await self.db.get(Material, nl.link_id)
                    if material and material.user_id == self.user_id:
                        source_items.append(f"- 资料：[[{mat_stem}|{escape_wikilink_title(material.title)}]]")

            # NoteLinks to chapter
            note_links_chapter = (await self.db.scalars(
                select(NoteLink).join(Note).where(
                    Note.user_id == self.user_id,
                    NoteLink.note_id == n.id,
                    NoteLink.link_type == "chapter"
                )
            )).all()
            for nl in note_links_chapter:
                ch_stem = self.chapter_stems.get(nl.link_id)
                if ch_stem:
                    chapter = await self.db.get(Chapter, nl.link_id)
                    if chapter:
                        source_items.append(f"- 章节：[[{ch_stem}|{escape_wikilink_title(chapter.title)}]]")

            # Deduplicate source items
            seen_sources = set()
            unique_sources = []
            for item in source_items:
                if item not in seen_sources:
                    seen_sources.add(item)
                    unique_sources.append(item)

            if unique_sources:
                lines.append("## 来源")
                lines.extend(unique_sources)
                lines.append("")

            content = "\n".join(lines).encode("utf-8")
            self.files[f"notes/{stem}.md"] = content
            self.file_hashes[f"notes/{stem}.md"] = compute_sha256(content)

    async def _generate_wrong_questions(self):
        """Generate wrong questions review markdown."""
        if self.counts["wrong_questions"] == 0:
            content = "# 错题复习\n\n暂无错题\n".encode("utf-8")
            self.files["review/wrong-questions.md"] = content
            self.file_hashes["review/wrong-questions.md"] = compute_sha256(content)
            return

        wrong_questions = (await self.db.scalars(
            select(WrongQuestion)
            .join(Question)
            .options(selectinload(WrongQuestion.question))
            .where(
                WrongQuestion.user_id == self.user_id,
                Question.user_id == self.user_id,
                WrongQuestion.retracted_at.is_(None)
            ).order_by(WrongQuestion.last_wrong_at.desc(), WrongQuestion.id.desc())
        )).all()

        lines = ["# 错题复习", ""]

        for wq in wrong_questions:
            q = wq.question
            if not q:
                continue

            chapter = await self.db.get(Chapter, q.chapter_id) if q.chapter_id else None
            ch_stem = self.chapter_stems.get(q.chapter_id) if chapter else None

            lines.append(f"## 题目 {wq.id}")
            lines.append("")
            lines.append(q.content or "")
            lines.append("")
            lines.append("**答案**")
            lines.append("")
            lines.append(q.answer or "")
            lines.append("")

            if q.explanation:
                lines.append("**解析**")
                lines.append("")
                lines.append(q.explanation)
                lines.append("")

            lines.append(f"- **错误次数**: {wq.wrong_count}")
            lines.append(f"- **掌握状态**: {wq.mastery_status}")
            if wq.error_type:
                lines.append(f"- **错因**: {wq.error_type}")
            lines.append("")

            if ch_stem and chapter:
                lines.append(f"来源：[[{ch_stem}|{escape_wikilink_title(chapter.title)}]]")
            lines.append("")
            lines.append("---")
            lines.append("")

        content = "\n".join(lines).encode("utf-8")
        self.files["review/wrong-questions.md"] = content
        self.file_hashes["review/wrong-questions.md"] = compute_sha256(content)

    def _build_manifest(self) -> dict:
        """Build the manifest.json structure."""
        files_list = []
        for path in sorted(self.files.keys()):
            if path == "manifest.json":
                continue
            content = self.files[path]
            files_list.append({
                "path": path,
                "sha256": self.file_hashes[path],
                "size": len(content),
            })

        return {
            "kind": "knowledge_wiki",
            "version": 1,
            "generated_at": datetime.now(timezone.utc).isoformat(),
            "counts": self.counts,
            "truncated": [],
            "files": files_list,
        }


async def write_knowledge_wiki_zip(db: AsyncSession, user_id: int, destination: Path) -> tuple[int, dict]:
    """Write knowledge wiki ZIP to destination, with budget enforcement."""
    started = time.monotonic()
    bytes_written = 0

    def budget(size: int):
        nonlocal bytes_written
        bytes_written += size
        if bytes_written > settings.ACCOUNT_EXPORT_MAX_BYTES:
            raise OwnershipError("export_size_limit_exceeded")
        if time.monotonic() - started > settings.ACCOUNT_EXPORT_MAX_SECONDS:
            raise OwnershipError("export_time_limit_exceeded")

    builder = KnowledgeWikiBuilder(db, user_id)
    size, manifest = await builder.build()

    # Write to destination
    destination.parent.mkdir(mode=0o700, parents=True, exist_ok=True)

    # We need to write the actual ZIP to destination
    import io
    zip_buffer = io.BytesIO()
    with zipfile.ZipFile(zip_buffer, "w", compression=zipfile.ZIP_DEFLATED, allowZip64=True) as archive:
        for path in sorted(builder.files.keys()):
            archive.writestr(path, builder.files[path])

    zip_bytes = zip_buffer.getvalue()
    budget(len(zip_bytes))

    with open(destination, "wb") as f:
        f.write(zip_bytes)

    return len(zip_bytes), manifest