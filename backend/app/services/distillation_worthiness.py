"""Zero-token distillation worthiness gate.

Filters out non-pedagogical auxiliary files (JSON/CSV/YAML data & config dumps,
blank recording templates, directory/link-table indexes, study-pack workflow manuals,
book front/back administrative chapters, and unreadable stubs) BEFORE they consume
distillation queue slots or LLM tokens — while preserving every substantive study
chapter (including conceptual prefaces/afterwords and full-text HTML books).

Explicit manual user triggers (``force_worthy=True``) can always override the gate
for non-empty readable documents.
"""
from __future__ import annotations

import json
import os
import re
from dataclasses import dataclass
from typing import Literal

MIN_DOCUMENT_PROSE_CHARS = 120
MIN_CHAPTER_PROSE_CHARS = 40

_DATA_CONFIG_EXTS = frozenset({
    ".json", ".jsonl", ".ndjson",
    ".yaml", ".yml", ".toml", ".xml",
    ".csv", ".tsv",
    ".ini", ".cfg", ".conf", ".env", ".lock", ".log",
    ".css", ".scss", ".less", ".map", ".svg",
})

_META_ONLY_BASENAMES = frozenset({
    "license", "license.md", "license.txt", "copying", "copying.txt",
    "changelog", "changelog.md", "changelog.txt", "history.md",
    "contributing.md", "code_of_conduct.md", "authors", "authors.md",
    "notice", "notice.txt", "manifest", "manifest.json",
})

_README_INDEX_BASENAME_RE = re.compile(
    r"^(?:readme|index|toc|contents|summary|catalog|catalogue|directory|navigation)(?:\.[a-z0-9]+)?$",
    re.IGNORECASE,
)

_INDEX_TITLE_HINT_RE = re.compile(
    r"(?:^|[\s_\-/])(?:目录|总目录|分类目录|章节目录|索引|总览索引|查题|按书籍章节查题|映射索引|文件清单|资料清单|目录导航|导航页|更新日志|版本说明|许可协议|版权声明)(?:$|[\s_\-/.])"
)

_BOOK_AUX_CHAPTER_RE = re.compile(
    r"^(?:"
    r"封面|封底|扉页|书名页|版权|版权页|版权信息|版权声明|出版说明|编委会|"
    r"目录|总目录|简目|详目|插图目录|表格目录|"
    r"内容简介|内容提要|图书在版编目|作者简介|译者简介|审校者简介|"
    r"致谢|鸣谢|参考文献|参考书目|参考资料|延伸阅读书目|索引|词汇表|术语表|符号表|封底广告|"
    r"cover|title\s*page|copyright|colophon|table\s+of\s+contents|contents|"
    r"acknowledg(?:e)?ments?|references|bibliography|index|glossary|about\s+the\s+author|about\s+the\s+authors"
    r")$",
    re.IGNORECASE,
)

_TEMPLATE_TITLE_RE = re.compile(
    r"(?:模板|template|记录表|打卡表|进度表|自测表|checklist|清单表|填写表|登记表)",
    re.IGNORECASE,
)

_BLANK_TEMPLATE_EXPLICIT_RE = re.compile(
    r"(?:(?:这是|本文件为|此为|以下是)?\s*空白模板|^\s*#{1,3}\s*[^\n]*(?:自测记录模板|学习记录模板|复盘记录模板|打卡模板))",
    re.IGNORECASE | re.MULTILINE,
)

_TEMPLATE_PLACEHOLDER_RE = re.compile(
    r"(?:待填写|待评|待补充|待录入|请填写|此处填写|填写此处|待完成|TBD|YYYY-MM-DD|^\s*[-*]\s*\[\s\]|_+_{3,})",
    re.MULTILINE,
)

_WORKFLOW_GUIDE_TITLE_RE = re.compile(
    r"(?:使用指南|使用说明|自测指南|操作指南|阅读指南|学习与自测指南|资料使用说明|如何与原书|usage\s+guide|how[\s_-]+to[\s_-]+use)",
    re.IGNORECASE,
)

_WORKFLOW_META_PHRASES = (
    "每次提供哪些资料",
    "提供给 ai",
    "发给 ai",
    "复制到自己的学习笔记",
    "配合原书",
    "原书章节 + 分类题单",
    "评分方法见",
    "自测记录模板",
    "模块索引",
    "按书籍章节查题",
    "闭卷回答、追问",
    "最少提供",
    "按需补充",
    "固定题号",
    "使用本资料包",
)

_MD_LINK_RE = re.compile(r"\[([^\]]+)\]\(([^)]+)\)")
_REL_FILE_LINK_RE = re.compile(
    r"\[[^\]]+\]\([^)\s]+?\.(?:md|markdown|txt|json|pdf|docx?|pptx?|xlsx?|html?)(?:#[^)]*)?\)",
    re.IGNORECASE,
)
_URL_RE = re.compile(r"https?://\S+", re.IGNORECASE)
_HTML_TAG_RE = re.compile(r"<[^>]+>")
_TABLE_SEP_RE = re.compile(r"^\s*\|?[\s:|\-]{3,}\|?\s*$")
_CHAPTER_LIST_LINE_RE = re.compile(
    r"^\s*(?:[-*•]|\d+[.、)])\s*(?:第\s*[一二三四五六七八九十\d]+\s*[章讲节篇课]|\[.+\]\(.+\))"
)
_SENTENCE_PUNCT_RE = re.compile(r"[。！？；]|(?:\.\s)|(?:;\s)")
_JSON_KV_LINE_RE = re.compile(r'^\s*"[^"\n]{1,80}"\s*:\s*')
_CODE_FENCE_RE = re.compile(r"```[\s\S]*?```")
_MATH_TOKEN_RE = re.compile(r"\$[^$\n]{1,120}\$|\\\(|\\\[|\\\\(?:frac|sqrt|ge|le|sum|int)")


@dataclass(frozen=True)
class DistillationWorthiness:
    worthy: bool
    code: str
    label: str
    detail: str
    allow_manual_override: bool = True


def _extract_basenames(title: str | None, filename: str | None) -> list[str]:
    names: list[str] = []
    for raw in (title, filename):
        s = str(raw or "").strip()
        if not s:
            continue
        parts = re.split(r"[/\\]+", s)
        base = parts[-1].strip() if parts else s
        if base and base not in names:
            names.append(base)
    return names


def _extract_extension(title: str | None, filename: str | None, file_type: str | None) -> str:
    for base in _extract_basenames(title, filename):
        if "." in base:
            _, ext = os.path.splitext(base)
            if ext and len(ext) <= 10:
                return ext.lower()
    ft = str(file_type or "").strip().lower().lstrip(".")
    if ft and len(ft) <= 10:
        return f".{ft}"
    return ""


def _strip_for_prose_length(text: str) -> str:
    cleaned = _MD_LINK_RE.sub(r"\1", text)
    cleaned = _URL_RE.sub(" ", cleaned)
    cleaned = _HTML_TAG_RE.sub(" ", cleaned)
    lines = [ln for ln in cleaned.splitlines() if not _TABLE_SEP_RE.match(ln)]
    cleaned = "\n".join(lines)
    return re.sub(r"\s+", "", cleaned)


def _looks_like_machine_json(text: str) -> bool:
    stripped = text.strip()
    if not stripped:
        return False
    if (stripped.startswith("{") and stripped.endswith("}")) or (
        stripped.startswith("[") and stripped.endswith("]")
    ):
        sample = stripped[:40_000]
        try:
            parsed = json.loads(sample)
            if isinstance(parsed, (dict, list)):
                return True
        except Exception:
            pass
    non_empty = [ln for ln in stripped.splitlines() if ln.strip()][:80]
    if len(non_empty) >= 6:
        kv_hits = sum(1 for ln in non_empty if _JSON_KV_LINE_RE.match(ln))
        brace_hits = sum(1 for ln in non_empty if ln.strip() in ("{", "}", "},", "[", "]", "],"))
        if (kv_hits + brace_hits) / len(non_empty) >= 0.65 and kv_hits >= 4:
            return True
    return False


def _looks_like_plain_csv(text: str) -> bool:
    lines = [ln.strip() for ln in text.splitlines() if ln.strip()][:40]
    if len(lines) < 6:
        return False
    for sep in (",", "\t"):
        counts = [ln.count(sep) for ln in lines]
        if counts[0] >= 2:
            matching = sum(1 for c in counts if c == counts[0])
            avg_len = sum(len(ln) for ln in lines) / len(lines)
            if matching / len(lines) >= 0.80 and avg_len < 160 and not _SENTENCE_PUNCT_RE.search("\n".join(lines[:10])):
                return True
    return False


def _normalize_chapter_title(title: str) -> str:
    t = re.sub(r"^\s*(?:第\s*[一二三四五六七八九十\d]+\s*[部分篇章节]\s*[:：.\- ]*|\d+(?:\.\d+)*\s*[.、)\-]\s*)", "", title.strip())
    return re.sub(r"\s+", " ", t).strip(" -–—:：#[]【】()")


def assess_distillation_worthiness(
    title: str | None,
    content: str | None,
    *,
    scope: Literal["document", "chapter"] = "document",
    file_type: str | None = None,
    filename: str | None = None,
) -> DistillationWorthiness:
    """Assess whether a document or chapter has enough substantive knowledge to distill."""
    raw_text = str(content or "").strip()
    basenames = _extract_basenames(title, filename)
    basenames_lower = {b.lower() for b in basenames}
    ext = _extract_extension(title, filename, file_type)
    title_clean = str(title or "").strip()

    # 0) Empty or ultra-short raw text
    min_chars = MIN_CHAPTER_PROSE_CHARS if scope == "chapter" else MIN_DOCUMENT_PROSE_CHARS
    if not raw_text:
        return DistillationWorthiness(
            worthy=False,
            code="too_short",
            label="无需蒸馏（暂无正文）",
            detail="当前资料没有可读取的正文内容，暂不执行蒸馏",
            allow_manual_override=False,
        )

    # 1) Machine data / config / log files (by extension OR JSON/CSV content structure)
    if scope == "document" and ext in _DATA_CONFIG_EXTS:
        return DistillationWorthiness(
            worthy=False,
            code="data_or_config_file",
            label="无需蒸馏（数据/配置文件）",
            detail=f"检测到 {ext} 结构化数据或配置文件，不含学科讲解正文，已自动跳过以节省额度",
            allow_manual_override=True,
        )
    if _looks_like_machine_json(raw_text) or _looks_like_plain_csv(raw_text):
        return DistillationWorthiness(
            worthy=False,
            code="data_or_config_file",
            label="无需蒸馏（结构化数据文件）",
            detail="正文为 JSON/CSV 类原始数据或校验输出，不含可拆解的知识脉络，已自动跳过",
            allow_manual_override=True,
        )

    # 2) Corrupted / replacement-character heavy text
    replacement_ratio = raw_text.count("\ufffd") / max(1, len(raw_text))
    if replacement_ratio >= 0.20:
        return DistillationWorthiness(
            worthy=False,
            code="corrupted_or_unreadable",
            label="无需蒸馏（正文提取乱码）",
            detail="正文含大量乱码字符，暂不自动蒸馏；请检查原文件或重新解析",
            allow_manual_override=True,
        )

    # 3) Line-level structural prep & Blank recording templates (checked before too_short so
    # short blank templates get the more informative "空白记录模板" label!)
    non_empty_lines = [
        ln.strip()
        for ln in raw_text.splitlines()
        if ln.strip() and not _TABLE_SEP_RE.match(ln)
    ]
    total_lines = max(1, len(non_empty_lines))

    placeholder_hits = len(_TEMPLATE_PLACEHOLDER_RE.findall(raw_text))
    placeholder_lines = sum(1 for ln in non_empty_lines if _TEMPLATE_PLACEHOLDER_RE.search(ln))
    if (
        _BLANK_TEMPLATE_EXPLICIT_RE.search(raw_text[:500])
        or (_TEMPLATE_TITLE_RE.search(title_clean) and placeholder_hits >= 3)
        or (placeholder_lines >= 6 and placeholder_lines / total_lines >= 0.35)
    ):
        return DistillationWorthiness(
            worthy=False,
            code="blank_template",
            label="无需蒸馏（空白记录模板）",
            detail="这是待填写的记录/打卡模板，本身不包含学科知识点，已自动跳过",
            allow_manual_override=True,
        )

    # 4) Book administrative front/back matter chapters (preserves substantive 前言/后记!)
    if scope == "chapter":
        norm_ch = _normalize_chapter_title(title_clean)
        if norm_ch and _BOOK_AUX_CHAPTER_RE.match(norm_ch):
            return DistillationWorthiness(
                worthy=False,
                code="book_auxiliary_chapter",
                label="辅助页（已自动跳过）",
                detail=f"「{norm_ch}」属于目录/版权/参考文献等辅助章节，已自动跳过",
                allow_manual_override=True,
            )

    # 5) Pure administrative meta files (LICENSE, CHANGELOG, etc.)
    if scope == "document" and (basenames_lower & _META_ONLY_BASENAMES):
        return DistillationWorthiness(
            worthy=False,
            code="navigation_index",
            label="无需蒸馏（说明/协议文件）",
            detail="这是版本记录或开源许可等元信息文件，非学习正文，已自动跳过",
            allow_manual_override=True,
        )

    # 6) Navigation / TOC / cross-reference link-table indexes
    rel_link_count = len(_REL_FILE_LINK_RE.findall(raw_text))
    nav_lines = sum(
        1
        for ln in non_empty_lines
        if _REL_FILE_LINK_RE.search(ln)
        or _CHAPTER_LIST_LINE_RE.match(ln)
        or (ln.startswith("|") and ("[" in ln or "第" in ln or ".md" in ln.lower()))
    )
    nav_ratio = nav_lines / total_lines
    substantive_prose_lines = sum(
        1
        for ln in non_empty_lines
        if len(ln) >= 45
        and not ln.startswith(("#", "|", ">", "```", "!["))
        and not _REL_FILE_LINK_RE.search(ln)
        and _SENTENCE_PUNCT_RE.search(ln)
    )
    is_named_index = bool(
        any(_README_INDEX_BASENAME_RE.match(b) for b in basenames)
        or _INDEX_TITLE_HINT_RE.search(title_clean)
    )
    if scope == "document":
        if is_named_index and (
            nav_ratio >= 0.25 or rel_link_count >= 4 or substantive_prose_lines < 4
        ):
            return DistillationWorthiness(
                worthy=False,
                code="navigation_index",
                label="无需蒸馏（目录/导航索引）",
                detail="这是资料目录或章节跳转索引，核心知识在对应正文章节里，已自动跳过",
                allow_manual_override=True,
            )
        if total_lines >= 6 and nav_ratio >= 0.55 and substantive_prose_lines <= 3:
            return DistillationWorthiness(
                worthy=False,
                code="navigation_index",
                label="无需蒸馏（目录/链接清单）",
                detail="文档主体为章节链接或索引表，不含可独立拆解的知识正文，已自动跳过",
                allow_manual_override=True,
            )

    # 7) Study-pack workflow / prompt-usage manuals (never blocks real subject tutorials!)
    if scope == "document" and _WORKFLOW_GUIDE_TITLE_RE.search(title_clean):
        lowered = raw_text.lower()
        meta_hits = sum(1 for phrase in _WORKFLOW_META_PHRASES if phrase in lowered)
        has_domain_formula_or_code = bool(
            _CODE_FENCE_RE.search(raw_text) or _MATH_TOKEN_RE.search(raw_text)
        )
        if meta_hits >= 5 or (meta_hits >= 3 and not has_domain_formula_or_code):
            return DistillationWorthiness(
                worthy=False,
                code="workflow_guide",
                label="无需蒸馏（资料包使用说明）",
                detail="这是资料包的操作/自测流程指南，非学科知识正文，已自动跳过",
                allow_manual_override=True,
            )

    # 8) Effective prose length after removing URLs, markdown link targets, HTML tags, table lines
    prose_compact = _strip_for_prose_length(raw_text)
    if len(prose_compact) < min_chars:
        return DistillationWorthiness(
            worthy=False,
            code="too_short",
            label="无需蒸馏（正文过短）",
            detail=f"有效正文不足 {min_chars} 字，内容过少无需提炼；如需强行处理可点「仍要蒸馏」",
            allow_manual_override=len(prose_compact) >= 40,
        )

    return DistillationWorthiness(
        worthy=True,
        code="worthy",
        label="",
        detail="",
        allow_manual_override=True,
    )
