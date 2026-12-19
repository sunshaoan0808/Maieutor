"""Deterministic document role classifier for uploaded/created study materials.

Classifies materials into ``textbook``, ``notes``, ``exam``, or ``reference``
with zero LLM calls so folder-level mindmaps automatically focus on study content
while exam papers stay available for quiz difficulty calibration.
"""
from __future__ import annotations

import re
from collections.abc import Iterable
from typing import Any

VALID_DOC_ROLES: tuple[str, ...] = ("textbook", "notes", "exam", "reference")
VALID_DOC_ROLE_SET: frozenset[str] = frozenset(VALID_DOC_ROLES)
DEFAULT_DOC_ROLE: str = "textbook"

_URL_RE = re.compile(r"^https?://", re.IGNORECASE)
_KNOWN_EXT_RE = re.compile(
    r"\.(?:pdf|md|markdown|txt|docx?|pptx?|epub|html?|csv|png|jpe?g|gif|webp|svg)$",
    re.IGNORECASE,
)

# Technical/CS phrases where "单元测试" (unit testing), "软件测试" (QA), or "作业" (OS job) is a subject, not an exam.
_NON_EXAM_TECHNICAL_TERMS_RE = re.compile(
    r"(?:单元|软件|自动化|集成|性能|压力|接口|端到端)测试(?:入门|教程|实战|指南|框架|原理|设计|实践|详解|基础|与质量)?|"
    r"(?:(?:python|java|go|golang|rust|js|ts|react|vue|django|pytest|junit|jest)\s*单元测试)|"
    r"(?:作业|任务)调度|批处理作业|后台作业|定时作业|系统作业",
    re.IGNORECASE,
)

# Teaching guide / lecture titles that remain textbooks even if they cite past-exam examples (e.g. "阅读精讲（含真题例析）").
_TEACHING_GUIDE_TITLE_RE = re.compile(
    r"精讲|讲义|教材|教程|详解|指南|导论|入门|课程|实战|(?:含|附).*真题",
    re.IGNORECASE,
)

# Unambiguous exam / problem-set titles that win even alongside general course nouns
_STRONG_EXAM_TITLE_RE = re.compile(
    r"试卷|真题|模拟卷|模拟题|模考|期中|期末|月考|测试卷|习题集|习题册|押题|密卷|考卷|题库|参考答案|答案解析|试题|"
    r"(?<![a-zA-Z])(?:exams?|midterms?|finals?|quiz(?:zes)?|test[\s_-]*papers?|worksheets?|problem[\s_-]*sets?|past[\s_-]*papers?)(?![a-zA-Z])",
    re.IGNORECASE,
)

# Exam / problem-set title patterns (Chinese substring + English token boundaries)
_EXAM_TITLE_ZH_RE = re.compile(
    r"试卷|真题|模拟卷|模拟题|模考|期中|期末|月考|单元测试|测试卷|练习题|"
    r"习题集|习题册|习题|作业|押题|密卷|考卷|题库|参考答案|答案解析|试题"
)
_EXAM_TITLE_EN_RE = re.compile(
    r"(?<![a-zA-Z])(?:"
    r"exams?|midterms?|finals?|quiz(?:zes)?|test[\s_-]*papers?|worksheets?|"
    r"homeworks?|problem[\s_-]*sets?|past[\s_-]*papers?|solutions?"
    r")(?![a-zA-Z])",
    re.IGNORECASE,
)

# Strong exam structure near the start of extracted content
_EXAM_CONTENT_MARKERS_RE = re.compile(
    r"一、\s*选择|二、\s*填空|三、\s*计算|四、\s*解答|满分|考试时间|单项选择题|多项选择题"
)
_EXAM_MCQ_RE = re.compile(
    r"(?<![a-zA-Z])A\s*[\.．、][\s\S]{1,80}(?<![a-zA-Z])B\s*[\.．、][\s\S]{1,80}(?<![a-zA-Z])C\s*[\.．、]"
)

# Personal notes / summary / review sheet title patterns
_NOTES_TITLE_ZH_RE = re.compile(
    r"笔记|总结|复盘|提纲|纲要|错题整理|思维导图"
)
_NOTES_TITLE_EN_RE = re.compile(
    r"(?<![a-zA-Z])(?:"
    r"notes?|summary|summaries|recap|cheatsheets?|cheat[\s_-]*sheets?|review[\s_-]*notes?"
    r")(?![a-zA-Z])",
    re.IGNORECASE,
)

# Reference / appendix / glossary / lookup sheet title patterns
_REFERENCE_TITLE_ZH_RE = re.compile(
    r"附录|公式表|速查|词汇表|术语表|(?:目录|术语|人名|主题|关键词)索引|参考文献"
)
_REFERENCE_TITLE_EN_RE = re.compile(
    r"(?<![a-zA-Z])(?:"
    r"appendix|appendices|glossary|references?|handbooks?|"
    r"(?:(?:book|subject|author|term|topic|keyword|master|general)[\s_-]+)index(?![a-zA-Z])|"
    r"^index(?:\s+of\b|$)"
    r")(?![a-zA-Z])",
    re.IGNORECASE,
)

# Explicit textbook / chapter markers that keep reference-sounding chapter titles as textbook
_TEXTBOOK_CHAPTER_RE = re.compile(
    r"第\s*[0-9一二三四五六七八九十百零两]+\s*[章讲课节回篇]|"
    r"教材|教程|讲义|"
    r"(?<![a-zA-Z])(?:chapter|ch\.?\s*\d+|lecture|textbook|tutorial)(?![a-zA-Z])",
    re.IGNORECASE,
)
_TEXTBOOK_TOPIC_TITLE_RE = re.compile(
    r"教材|教程|讲义|原理|指南|入门|导论|实战|设计|体系结构|详解|"
    r"(?<![a-zA-Z])(?:tutorial|textbook|guide|principles?|fundamentals?|introduction|design|architecture)(?![a-zA-Z])",
    re.IGNORECASE,
)


def normalize_doc_role(value: str | None) -> str:
    """Return a valid doc_role string, defaulting to ``textbook``."""
    raw = str(value or "").strip().lower()
    return raw if raw in VALID_DOC_ROLE_SET else DEFAULT_DOC_ROLE


def extract_leaf_stem(title: str | None) -> str:
    """Strip virtual folder prefixes (`` / `` or ``/``) and trailing document extension."""
    clean = str(title or "").strip()
    if not clean:
        return ""
    if _URL_RE.match(clean):
        return clean
    parts = [seg.strip() for seg in clean.replace("\\", "/").split("/") if seg.strip()]
    leaf = parts[-1] if parts else clean
    stem = _KNOWN_EXT_RE.sub("", leaf).strip()
    return stem or leaf


_SECTION = re.compile(
    r"^\s*(?:#{1,6}\s*|第\s*[\d一二三四五六七八九十百零两]+\s*[章讲课节篇]|"
    r"(?:chapter|lesson|section|lecture)\s+\d+|\d+\.\d+(?:\.\d+)*\s+|"
    r"[一二三四五六七八九十]+、|\d+[、.]\s+)([^\n]{1,120})$", re.I
)
_PERSONAL = re.compile(r"个人笔记|我的(?:笔记|总结|错题|复盘)|错题整理|学习日记|个人草稿|my notes|personal notes", re.I)
_INDEX_ENTRY = re.compile(r"^.{1,60}(?:[.．·…]{2,}|\s{2,})\s*\d+(?:\s*[,，–-]\s*\d+)*$")


def _has_sections(preview: str, headings: Iterable[str]) -> bool:
    # A book may have a parsed PDF outline before the pages are extracted.
    titles = {str(t).strip() for t in headings if t}
    if len(titles) >= 2:
        return True
    for line in preview.splitlines():
        if match := _SECTION.match(line):
            titles.add(match[1].strip())
            if len(titles) >= 2:
                return True
    return False


def classify_doc_role(title: str, content_preview: str | None = None, *, headings: Iterable[str] = ()) -> str:
    """Estimate the navigation role. A fallback textbook is not yet an evidence source."""
    leaf = extract_leaf_stem(title)
    preview = (content_preview or "")[:16000]
    if _PERSONAL.search(leaf) or _PERSONAL.search(preview[:200]):
        return "notes"
    front = preview[:1600]
    exam_leaf = _NON_EXAM_TECHNICAL_TERMS_RE.sub(" ", leaf)
    strong_exam_title = bool(_STRONG_EXAM_TITLE_RE.search(exam_leaf))
    raw_exam_title = bool(_EXAM_TITLE_ZH_RE.search(exam_leaf) or _EXAM_TITLE_EN_RE.search(exam_leaf))
    teaching_guide_title = bool(_TEACHING_GUIDE_TITLE_RE.search(leaf))
    exam_title = (strong_exam_title and not teaching_guide_title) or (
        raw_exam_title and not _TEXTBOOK_TOPIC_TITLE_RE.search(leaf) and not teaching_guide_title
    )
    if len(set(_EXAM_CONTENT_MARKERS_RE.findall(front))) >= 2 or (
        exam_title and re.search(r"试卷|考卷|真题|习题集|模拟卷|test[ _-]*paper|midterm", exam_leaf, re.I)
    ) or (_EXAM_MCQ_RE.search(front) and (exam_title or _EXAM_CONTENT_MARKERS_RE.search(front))):
        return "exam"
    if sum(bool(_INDEX_ENTRY.match(line.strip())) for line in front.splitlines()) >= 3:
        return "reference"
    structured = _has_sections(preview, headings)
    if structured and not re.search(r"笔记|错题|复盘|提纲|\bnotes?\b", leaf, re.I):
        if not re.search(r"(?:索引|术语表|附录|参考文献|glossary|appendix|\bindex)$", leaf, re.I):
            return "textbook"
    if exam_title or _EXAM_MCQ_RE.search(front):
        return "exam"
    if _NOTES_TITLE_ZH_RE.search(leaf) or _NOTES_TITLE_EN_RE.search(leaf):
        return "notes"
    if leaf and (_REFERENCE_TITLE_ZH_RE.search(leaf) or _REFERENCE_TITLE_EN_RE.search(leaf)):
        if not _TEXTBOOK_CHAPTER_RE.search(leaf):
            return "reference"
    return DEFAULT_DOC_ROLE


def effective_role(material: Any, *, headings: Iterable[str] = (), preview: str | None = None) -> str:
    """Read old automatic classifications without mutating or overriding a manual role."""
    stored = normalize_doc_role(material.doc_role)
    if material.doc_role_source == "manual":
        return stored
    preview = (material.content or "")[:16000] if preview is None else preview
    headings = tuple(headings)
    inferred = classify_doc_role(material.title, preview, headings=headings)
    if stored == "notes" and not re.search(r"总结|summary", extract_leaf_stem(material.title), re.I):
        return stored
    if inferred != DEFAULT_DOC_ROLE or _has_sections(preview, headings):
        return inferred
    return stored


def is_authoritative_study_material(doc_role: str | None) -> bool:
    """Role eligibility only. Use can_corroborate for an actual source."""
    return doc_role in ("textbook", "reference")


def can_corroborate(material: Any, *, body: str | None = None, note_text: str | None = None) -> bool:
    """Require independent source signals; never elevate an unclassified long paste."""
    text = (body if body is not None else material.content) or ""
    preview = text[:16000].strip()
    if not preview or material.content_status == "failed":
        return False
    if not is_authoritative_study_material(effective_role(material, preview=preview)):
        return False
    if note_text and (note_text.strip() == text.strip() or preview == note_text[:16000].strip()):
        return False
    leaf = extract_leaf_stem(material.title)
    if _PERSONAL.search(leaf) or _PERSONAL.search(preview[:200]):
        return False
    if material.doc_role_source == "manual":
        return True
    titled = _TEXTBOOK_CHAPTER_RE.search(leaf)
    if titled and (_SECTION.match(preview.splitlines()[0]) or _TEXTBOOK_CHAPTER_RE.search(preview[:200])
                   or material.file_hash):
        return True
    return bool(_has_sections(preview, ()) and (material.file_hash or titled or
                re.search(r"定义|推导|定理|例题|示例|定义域|definition|theorem|example", preview, re.I)))


def is_ground_truth_curriculum_material(doc_role: str | None) -> bool:
    """Return True for canonical textbook/lecture sources used for roadmaps & mindmaps."""
    return doc_role == "textbook"
