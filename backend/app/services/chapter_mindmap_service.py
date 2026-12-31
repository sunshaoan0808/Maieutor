"""Deterministic book-outline mindmap builder and programmatic cross-chapter merger.

Zero LLM calls: chapter subtrees are merged purely from each chapter's saved
fine-grained ``mindmap_source`` so the full-book mindmap never hallucinates or
overwrites user-edited notes.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any, Iterable, Sequence

_FENCE_OPEN_RE = re.compile(r"^\s*```(?:mermaid|mindmap)?\s*\n?", re.I)
_FENCE_CLOSE_RE = re.compile(r"\n?\s*```\s*$")
_ROOT_WRAP_RE = re.compile(
    r"^(?:[a-zA-Z_][\w-]*)?\s*(?:\(\((.+?)\)\)|\(\[(.+?)\]\)|\{\{(.+?)\}\}|\[(.+?)\]|\((.+?)\))$"
)
_STANDALONE_CLASS_RE = re.compile(r"^:::[\w-]+$")
_FORBIDDEN_LABEL_CHARS = re.compile(r'[\r\n\t`]+')
_BRACKET_MAP = str.maketrans({
    "(": "（",
    ")": "）",
    "[": "【",
    "]": "】",
    "{": "｛",
    "}": "｝",
    '"': "'",
})


_NON_KNOWLEDGE_EXACT_LABELS = frozenset({
    "研究延伸", "延伸阅读", "拓展阅读", "扩展阅读", "延伸思考", "拓展思考",
    "课后习题", "课后练习", "思考题", "练习题", "习题", "自测题", "动手实验",
    "实践练习", "实操演练", "代码示例", "案例演示", "参考资料", "参考文献",
    "延伸资料", "致谢", "附录", "本章练习", "本章小结", "本章总结", "小结与思考",
    "further reading", "references", "exercises", "appendix", "acknowledgments",
})
_NON_KNOWLEDGE_HEADING_RE = re.compile(
    r"^(?:"
    r"(?:动手|课后|实践|课堂|演示|代码)?实验\s*[\d一二三四五六七八九十]+(?:[\s.\-–—、,，与和及~至/]*[\d一二三四五六七八九十]+)*(?:[:：].*)?"
    r"|(?:案例|示例|例题|演练|练习|习题|思考题|任务)\s*[\d一二三四五六七八九十]+(?:[\s.\-–—、,，与和及~至/]*[\d一二三四五六七八九十]+)*(?:[:：].*)?"
    r"|(?:lab|experiment|example|exercise|demo)\s*[\d]+(?:[\s.\-–—,&and/]*[\d]+)*(?:[:：].*)?"
    r"|(?:研究延伸|延伸阅读|拓展阅读|扩展阅读|课后习题|思考题|参考文献|参考资料)(?:[:：].*)?"
    r")$",
    re.IGNORECASE,
)


def is_non_knowledge_mindmap_label(text: str | None) -> bool:
    """Return True for textbook experiments/exercises/reading-extension fluff that are not knowledge points."""
    cleaned = " ".join(str(text or "").split()).strip()
    if not cleaned:
        return True
    # Strip optional leading section numbering like "2.3 ", "第2章 ", "(1) ", or "（一）"
    core = re.sub(
        r"^(?:第?\s*[\d一二三四五六七八九十]+(?:[.\-]\d+)*\s*(?:[章节讲课回篇部卷]\s*)?[、.．:：\s]+|[(（][0-9一二三四五六七八九十]+[)）]\s*)",
        "",
        cleaned,
    ).strip()
    candidate = core or cleaned
    lowered = candidate.casefold()
    if lowered in _NON_KNOWLEDGE_EXACT_LABELS:
        return True
    if _NON_KNOWLEDGE_HEADING_RE.match(candidate):
        return True
    return False


def sanitize_mindmap_label(text: str | None, *, max_len: int = 44) -> str:
    """Clean a node label so Mermaid mindmap parsing never breaks on brackets/newlines."""
    raw = _FORBIDDEN_LABEL_CHARS.sub(" ", str(text or "")).strip()
    if not raw:
        return "未命名主题"
    cleaned = " ".join(raw.translate(_BRACKET_MAP).split())
    if len(cleaned) > max_len:
        cleaned = cleaned[: max_len - 1].rstrip() + "…"
    return cleaned


def _strip_node_shape(raw_line: str) -> str:
    text = raw_line.strip()
    text = re.sub(r":::[\w-]+", "", text).strip()
    if not text or text.lower().startswith("::icon(") or text.startswith("%%"):
        return ""
    m = _ROOT_WRAP_RE.match(text)
    if m:
        for group in m.groups():
            if group is not None:
                text = group.strip()
                break
    if len(text) >= 2 and text[0] == text[-1] and text[0] in ('"', "'"):
        text = text[1:-1].strip()
    if len(text) >= 2 and text[0] == "`" and text[-1] == "`":
        text = text[1:-1].strip()
    if not text:
        return ""
    return sanitize_mindmap_label(text, max_len=64)


def normalize_mindmap_source(raw: str, *, fallback_root: str = "知识导图") -> str:
    """Strip markdown fences and normalize into a clean Mermaid ``mindmap`` block."""
    text = (raw or "").strip()
    text = _FENCE_OPEN_RE.sub("", text)
    text = _FENCE_CLOSE_RE.sub("", text).strip()
    if not text:
        return f"mindmap\n  root(({sanitize_mindmap_label(fallback_root)}))"

    raw_lines = [line.replace("\t", "  ").rstrip() for line in text.splitlines() if line.strip()]
    if not raw_lines:
        return f"mindmap\n  root(({sanitize_mindmap_label(fallback_root)}))"

    if raw_lines[0].strip().lower() == "mindmap":
        body = raw_lines[1:]
    else:
        body = raw_lines

    if not body:
        return f"mindmap\n  root(({sanitize_mindmap_label(fallback_root)}))"

    # Normalize indentation relative to the minimum leading spaces in body.
    min_indent = min(len(line) - len(line.lstrip(" ")) for line in body)
    normalized: list[str] = ["mindmap"]
    for idx, line in enumerate(body):
        rel = max(0, (len(line) - len(line.lstrip(" "))) - min_indent)
        content = line.strip()
        if idx == 0:
            if not re.match(r"^root\s*\(\(", content):
                content = f"root(({_strip_node_shape(content) or sanitize_mindmap_label(fallback_root)}))"
            normalized.append("  " + content)
        else:
            indent_spaces = max(4, 2 + rel)
            normalized.append((" " * indent_spaces) + content)
    return "\n".join(normalized)


@dataclass
class _MindmapComment:
    raw_line: str


@dataclass
class _MindmapNode:
    raw_line: str
    indent: int
    label: str
    is_root: bool = False
    decorators: list[str] = field(default_factory=list)
    entries: list[_MindmapNode | _MindmapComment] = field(default_factory=list)


def prune_non_knowledge_mindmap_source(
    mindmap_source: str,
    *,
    fallback_root: str = "知识导图",
) -> str:
    """Prune non-knowledge leaves and emptied non-knowledge branches from a Mermaid ``mindmap``.

    - Never removes the root node.
    - Preserves valid knowledge nodes, hierarchy, indentation, shapes, CSS classes,
      ``::icon(...)`` decorators, and ``%%`` comments.
    - Deterministic and idempotent.
    """
    normalized = normalize_mindmap_source(mindmap_source, fallback_root=fallback_root)
    lines = [line for line in normalized.splitlines() if line.strip()]
    if len(lines) <= 2:
        return normalized

    root_line = lines[1]
    root_indent = len(root_line) - len(root_line.lstrip(" "))
    root_node = _MindmapNode(
        raw_line=root_line,
        indent=root_indent,
        label=_strip_node_shape(root_line),
        is_root=True,
    )
    stack: list[_MindmapNode] = [root_node]
    last_node: _MindmapNode = root_node

    for line in lines[2:]:
        stripped = line.strip()
        indent = len(line) - len(line.lstrip(" "))
        if stripped.lower().startswith("::icon(") or _STANDALONE_CLASS_RE.match(stripped):
            last_node.decorators.append(line)
            continue
        if stripped.startswith("%%"):
            target = root_node
            for ancestor in reversed(stack):
                if ancestor.indent < indent:
                    target = ancestor
                    break
            target.entries.append(_MindmapComment(raw_line=line))
            continue

        while len(stack) > 1 and stack[-1].indent >= indent:
            stack.pop()
        parent = stack[-1]
        node = _MindmapNode(
            raw_line=line,
            indent=indent,
            label=_strip_node_shape(stripped),
        )
        parent.entries.append(node)
        stack.append(node)
        last_node = node

    def _prune(node: _MindmapNode) -> bool:
        kept_entries: list[_MindmapNode | _MindmapComment] = []
        has_child_node = False
        for entry in node.entries:
            if isinstance(entry, _MindmapComment):
                kept_entries.append(entry)
            elif _prune(entry):
                kept_entries.append(entry)
                has_child_node = True
        node.entries = kept_entries
        if node.is_root:
            return True
        if not has_child_node and is_non_knowledge_mindmap_label(node.label):
            return False
        return True

    _prune(root_node)

    out: list[str] = [lines[0]]

    def _emit(node: _MindmapNode) -> None:
        out.append(node.raw_line)
        out.extend(node.decorators)
        for entry in node.entries:
            if isinstance(entry, _MindmapComment):
                out.append(entry.raw_line)
            else:
                _emit(entry)

    _emit(root_node)
    return "\n".join(out)


def _extract_mindmap_children(mindmap_source: str, *, base_indent: int) -> list[str]:
    """Extract child lines under the root node of a saved chapter mindmap."""
    pruned = prune_non_knowledge_mindmap_source(mindmap_source)
    lines = [line for line in pruned.splitlines() if line.strip()]
    if len(lines) <= 2:
        return []
    # lines[0] == "mindmap", lines[1] == "  root((...))", lines[2:] == children
    child_lines = [
        line
        for line in lines[2:]
        if not line.strip().lower().startswith("::icon(")
        and not line.strip().startswith("%%")
        and not _STANDALONE_CLASS_RE.match(line.strip())
    ]
    if not child_lines:
        return []
    min_child_indent = min(len(line) - len(line.lstrip(" ")) for line in child_lines)
    out: list[str] = []
    for line in child_lines:
        stripped = line.strip()
        rel = max(0, (len(line) - len(line.lstrip(" "))) - min_child_indent)
        # Preserve nested hierarchy cleanly (2 spaces per depth step)
        level_step = max(0, round(rel / 2))
        clean = _strip_node_shape(stripped)
        if not clean:
            continue
        out.append((" " * (base_indent + level_step * 2)) + clean)
    return out


def _group_chapter_tree(chapters: Sequence) -> tuple[list, dict[int, list]]:
    """Split flat chapters into ordered top-level chapters + child mapping."""
    ordered = sorted(
        chapters,
        key=lambda ch: (
            getattr(ch, "order_index", 0) if getattr(ch, "order_index", None) is not None else 0,
            getattr(ch, "id", 0) or 0,
        ),
    )
    by_id = {getattr(ch, "id", None): ch for ch in ordered if getattr(ch, "id", None) is not None}
    roots: list = []
    children_map: dict[int, list] = {}
    for ch in ordered:
        pid = getattr(ch, "parent_id", None)
        if pid is not None and pid in by_id:
            children_map.setdefault(int(pid), []).append(ch)
        else:
            roots.append(ch)
    return roots, children_map


def build_book_outline_mindmap(material_title: str, chapters: Sequence) -> str:
    """Build a static whole-book skeleton Mermaid mindmap from the chapter tree."""
    root_label = sanitize_mindmap_label(material_title, max_len=40)
    lines = ["mindmap", f"  root(({root_label}))"]
    roots, children_map = _group_chapter_tree(chapters)
    if not roots:
        lines.append("    待拆解章节")
        return "\n".join(lines)

    emitted_roots = 0
    for ch in roots:
        ch_id = getattr(ch, "id", None)
        raw_subs = children_map.get(int(ch_id), []) if ch_id is not None else []
        filtered_subs = [
            sub
            for sub in raw_subs
            if not is_non_knowledge_mindmap_label(getattr(sub, "title", ""))
        ]
        ch_title = getattr(ch, "title", "")
        if is_non_knowledge_mindmap_label(ch_title) and not filtered_subs:
            continue

        ch_label = sanitize_mindmap_label(ch_title, max_len=36)
        p_start = getattr(ch, "page_start", None)
        p_end = getattr(ch, "page_end", None)
        if p_start and p_end and p_end >= p_start:
            ch_label = f"{ch_label} P.{p_start}-{p_end}"
        elif p_start:
            ch_label = f"{ch_label} P.{p_start}"
        lines.append(f"    {sanitize_mindmap_label(ch_label, max_len=44)}")
        for sub in filtered_subs[:16]:
            lines.append(f"      {sanitize_mindmap_label(getattr(sub, 'title', ''), max_len=36)}")
        emitted_roots += 1
        if emitted_roots >= 60:
            break

    if emitted_roots == 0:
        lines.append("    待拆解章节")
    return "\n".join(lines)


def merge_material_mindmaps(material_title: str, chapters: Sequence) -> dict:
    """Programmatically splice every studied chapter's fine-grained mindmap into the full book map.

    - Count a chapter only if its saved map has usable children after pruning.
    - Unstudied chapters keep their chapter title (and any knowledge sub-chapter titles)
      as clean placeholders while skipping non-knowledge fluff entries.
    - Purely deterministic: zero LLM calls and zero risk of hallucination.
    """
    root_label = sanitize_mindmap_label(material_title, max_len=40)
    lines = ["mindmap", f"  root(({root_label}))"]
    chapters_list = list(chapters)
    roots, children_map = _group_chapter_tree(chapters_list)

    chapters_with_mindmap = 0
    total_chapters = len(chapters_list)
    emitted_roots = 0

    for ch in roots:
        ch_title = getattr(ch, "title", "")
        ch_src = (getattr(ch, "mindmap_source", None) or "").strip()
        sub_lines = _extract_mindmap_children(ch_src, base_indent=6) if ch_src else []
        ch_id = getattr(ch, "id", None)
        raw_subs = children_map.get(int(ch_id), []) if ch_id is not None else []

        kept_subs: list[tuple[object, list[str]]] = []
        for sub in raw_subs:
            sub_title = getattr(sub, "title", "")
            sub_src = (getattr(sub, "mindmap_source", None) or "").strip()
            nested = _extract_mindmap_children(sub_src, base_indent=8) if sub_src else []
            if not nested and is_non_knowledge_mindmap_label(sub_title):
                continue
            kept_subs.append((sub, nested))
            if len(kept_subs) >= 20:
                break

        if not sub_lines and is_non_knowledge_mindmap_label(ch_title) and not kept_subs:
            continue

        ch_label = sanitize_mindmap_label(ch_title, max_len=40)
        lines.append(f"    {ch_label}")

        if sub_lines:
            chapters_with_mindmap += 1
            lines.extend(sub_lines)

        for sub, nested in kept_subs:
            sub_label = sanitize_mindmap_label(getattr(sub, "title", ""), max_len=36)
            lines.append(f"      {sub_label}")
            if nested:
                chapters_with_mindmap += 1
                lines.extend(nested)

        emitted_roots += 1
        if emitted_roots >= 60:
            break

    if emitted_roots == 0:
        lines.append("    待拆解章节")

    return {
        "merged_mindmap_source": "\n".join(lines),
        "chapters_with_mindmap": chapters_with_mindmap,
        "total_chapters": total_chapters,
    }


def _clean_mindmap_text(raw: Any, *, max_len: int) -> str:
    """Return a sanitized Mermaid node label, or '' if the raw value has no usable text."""
    stripped = _FORBIDDEN_LABEL_CHARS.sub(" ", str(raw or "")).strip()
    if not stripped:
        return ""
    return sanitize_mindmap_label(stripped, max_len=max_len)


def _first_non_empty_str(values: Any) -> str:
    """Return the first non-empty string from a list/tuple (or a single string)."""
    if isinstance(values, str):
        return values.strip()
    if isinstance(values, (list, tuple)):
        for item in values:
            text = str(item or "").strip()
            if text:
                return text
    return ""


def build_distillation_concept_lines(
    payload: dict[str, Any] | None,
    *,
    base_indent: int = 4,
    include_details: bool = True,
    include_intuition_only: bool = False,
    max_concepts: int = 24,
) -> list[str]:
    """Deterministically format distilled concept cards into Mermaid mindmap lines.

    Zero LLM calls: extracts clean concept titles (skipping non-knowledge fluff and
    deduplicating case-insensitively) plus optional compact intuition/premise/boundary leaves.
    """
    if not isinstance(payload, dict) or max_concepts <= 0:
        return []
    concepts = payload.get("concepts")
    if not isinstance(concepts, list) or not concepts:
        return []

    indent = " " * max(0, int(base_indent))
    child_indent = " " * (max(0, int(base_indent)) + 2)
    lines: list[str] = []
    seen_titles: set[str] = set()
    emitted = 0

    for item in concepts:
        if not isinstance(item, dict):
            continue
        raw_title = str(item.get("title") or "").strip()
        if not raw_title or is_non_knowledge_mindmap_label(raw_title):
            continue
        clean_title = _clean_mindmap_text(raw_title, max_len=34)
        if not clean_title or is_non_knowledge_mindmap_label(clean_title):
            continue
        dedupe_key = clean_title.casefold()
        if dedupe_key in seen_titles:
            continue
        seen_titles.add(dedupe_key)

        lines.append(f"{indent}{clean_title}")
        if include_details:
            intuition = _clean_mindmap_text(item.get("core_intuition"), max_len=38)
            if intuition:
                lines.append(f"{child_indent}直觉：{intuition}")
            if not include_intuition_only:
                req = _clean_mindmap_text(_first_non_empty_str(item.get("requires")), max_len=36)
                if req:
                    lines.append(f"{child_indent}前提：{req}")
                lim = _clean_mindmap_text(_first_non_empty_str(item.get("does_not_establish")), max_len=36)
                if lim:
                    lines.append(f"{child_indent}边界：{lim}")

        emitted += 1
        if emitted >= max_concepts:
            break

    return lines


def build_chapter_distillation_mindmap(
    chapter_title: str,
    payload: dict[str, Any] | None,
) -> str:
    """Build a full Mermaid ``mindmap`` for one chapter directly from its Distillation payload.

    Returns ``""`` when the payload yields zero usable knowledge concepts.
    """
    concept_lines = build_distillation_concept_lines(
        payload,
        base_indent=4,
        include_details=True,
    )
    if not concept_lines:
        return ""

    root_label = sanitize_mindmap_label(chapter_title, max_len=40)
    raw = "\n".join(["mindmap", f"  root(({root_label}))", *concept_lines])
    normalized = normalize_mindmap_source(raw, fallback_root=root_label)
    pruned = prune_non_knowledge_mindmap_source(normalized, fallback_root=root_label)
    if not _extract_mindmap_children(pruned, base_indent=0):
        return ""
    return pruned


def _build_book_mental_model_lines(
    book_distillation: dict[str, Any] | None,
    *,
    max_models: int = 6,
) -> list[str]:
    """Format up to ``max_models`` book-level mental models for the leading mindmap branch."""
    if not isinstance(book_distillation, dict) or max_models <= 0:
        return []
    models = book_distillation.get("mental_models")
    if not isinstance(models, list) or not models:
        return []

    lines: list[str] = []
    seen_names: set[str] = set()
    emitted = 0
    for mm in models:
        if not isinstance(mm, dict):
            continue
        raw_name = str(mm.get("name") or "").strip()
        if not raw_name or is_non_knowledge_mindmap_label(raw_name):
            continue
        clean_name = _clean_mindmap_text(raw_name, max_len=34)
        if not clean_name or is_non_knowledge_mindmap_label(clean_name):
            continue
        key = clean_name.casefold()
        if key in seen_names:
            continue
        seen_names.add(key)

        lines.append(f"      {clean_name}")
        detail = (
            _clean_mindmap_text(mm.get("mechanism"), max_len=38)
            or _clean_mindmap_text(mm.get("when_to_use"), max_len=38)
        )
        if detail:
            lines.append(f"        {detail}")

        emitted += 1
        if emitted >= max_models:
            break

    return lines


def build_book_distillation_mindmap(
    material_title: str,
    chapters: Sequence,
    *,
    chapter_distillations_by_id: dict[int, dict[str, Any]] | None = None,
    book_distillation: dict[str, Any] | None = None,
    document_distillation: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Progressively merge saved chapter mindmaps, Distillation v2 payloads, and outlines.

    Priority per chapter (zero LLM calls):
      1. Saved user/coach ``chapter.mindmap_source`` (strictly never overwritten)
      2. Active chapter ``MaterialDistillation`` concepts
      3. Clean subchapter outline fallback
    For single-document materials (0 chapters, or 1 chapter without custom/chapter distillation),
    renders active ``document`` distillation concepts directly under the material root.
    """
    root_label = sanitize_mindmap_label(material_title, max_len=40)
    chapters_list = list(chapters or [])
    total_chapters = len(chapters_list)
    ch_distills: dict[int, dict[str, Any]] = {}
    if isinstance(chapter_distillations_by_id, dict):
        for raw_cid, payload in chapter_distillations_by_id.items():
            if isinstance(payload, dict):
                try:
                    ch_distills[int(raw_cid)] = payload
                except (TypeError, ValueError):
                    continue

    # Case A: Single-doc (no chapters, or single chapter without custom mindmap / chapter distillation)
    doc_lines = (
        build_distillation_concept_lines(document_distillation, base_indent=4, include_details=True)
        if document_distillation
        else []
    )
    if doc_lines and total_chapters <= 1:
        use_doc_directly = total_chapters == 0
        if total_chapters == 1:
            only_ch = chapters_list[0]
            only_src = (getattr(only_ch, "mindmap_source", None) or "").strip()
            only_custom = _extract_mindmap_children(only_src, base_indent=6) if only_src else []
            only_id = getattr(only_ch, "id", None)
            only_payload = ch_distills.get(int(only_id)) if only_id is not None else None
            only_ch_distill = (
                build_distillation_concept_lines(
                    only_payload,
                    base_indent=6,
                    include_details=True,
                    include_intuition_only=True,
                )
                if only_payload
                else []
            )
            use_doc_directly = not only_custom and not only_ch_distill

        if use_doc_directly:
            raw_doc_map = "\n".join(["mindmap", f"  root(({root_label}))", *doc_lines])
            merged_source = prune_non_knowledge_mindmap_source(
                normalize_mindmap_source(raw_doc_map, fallback_root=root_label),
                fallback_root=root_label,
            )
            return {
                "merged_mindmap_source": merged_source,
                "chapters_with_mindmap": 0,
                "chapters_from_distillation": 1 if total_chapters == 1 else 0,
                "total_chapters": total_chapters,
                "mindmap_origin": "distillation",
            }

    # Case B: Multi-chapter or chaptered material
    lines = ["mindmap", f"  root(({root_label}))"]
    model_lines = _build_book_mental_model_lines(book_distillation, max_models=6)
    book_models_used = bool(model_lines)
    if book_models_used:
        lines.append("    核心心智模型")
        lines.extend(model_lines)

    roots, children_map = _group_chapter_tree(chapters_list)
    include_intuition = len(roots) <= 12
    chapter_max_concepts = 24 if include_intuition else 16

    chapters_with_mindmap = 0
    chapters_from_distillation = 0
    emitted_roots = 0
    distilled_roots = 0

    for ch in roots:
        ch_title = getattr(ch, "title", "")
        ch_src = (getattr(ch, "mindmap_source", None) or "").strip()
        custom_lines = _extract_mindmap_children(ch_src, base_indent=6) if ch_src else []

        ch_id = getattr(ch, "id", None)
        ch_payload = ch_distills.get(int(ch_id)) if (not custom_lines and ch_id is not None) else None
        distill_lines = (
            build_distillation_concept_lines(
                ch_payload,
                base_indent=6,
                include_details=include_intuition,
                include_intuition_only=True,
                max_concepts=chapter_max_concepts,
            )
            if ch_payload
            else []
        )

        raw_subs = children_map.get(int(ch_id), []) if ch_id is not None else []
        kept_subs: list[tuple[object, list[str], list[str]]] = []
        for sub in raw_subs:
            sub_title = getattr(sub, "title", "")
            sub_src = (getattr(sub, "mindmap_source", None) or "").strip()
            sub_custom = _extract_mindmap_children(sub_src, base_indent=8) if sub_src else []
            sub_id = getattr(sub, "id", None)
            sub_payload = ch_distills.get(int(sub_id)) if (not sub_custom and sub_id is not None) else None
            sub_distill = (
                build_distillation_concept_lines(
                    sub_payload,
                    base_indent=8,
                    include_details=False,
                    max_concepts=12,
                )
                if sub_payload
                else []
            )
            if not sub_custom and not sub_distill and is_non_knowledge_mindmap_label(sub_title):
                continue
            kept_subs.append((sub, sub_custom, sub_distill))
            if len(kept_subs) >= 20:
                break

        if not custom_lines and not distill_lines and not kept_subs and is_non_knowledge_mindmap_label(ch_title):
            continue

        ch_label = sanitize_mindmap_label(ch_title, max_len=40)
        lines.append(f"    {ch_label}")

        if custom_lines:
            chapters_with_mindmap += 1
            lines.extend(custom_lines)
        elif distill_lines:
            chapters_from_distillation += 1
            lines.extend(distill_lines)

        all_subs_distilled = bool(kept_subs) and all(bool(sd) and not bool(sc) for _s, sc, sd in kept_subs)
        for sub, sub_custom, sub_distill in kept_subs:
            sub_label = sanitize_mindmap_label(getattr(sub, "title", ""), max_len=36)
            lines.append(f"      {sub_label}")
            if sub_custom:
                chapters_with_mindmap += 1
                lines.extend(sub_custom)
            elif sub_distill:
                chapters_from_distillation += 1
                lines.extend(sub_distill)

        if distill_lines or (not custom_lines and all_subs_distilled):
            distilled_roots += 1

        emitted_roots += 1
        if emitted_roots >= 60:
            break

    if emitted_roots == 0 and not book_models_used:
        lines.append("    待拆解章节")

    if chapters_with_mindmap > 0 and chapters_from_distillation == 0 and not book_models_used:
        mindmap_origin = "custom"
    elif chapters_with_mindmap > 0 and (chapters_from_distillation > 0 or book_models_used):
        mindmap_origin = "hybrid"
    elif chapters_from_distillation > 0 or book_models_used:
        all_roots_distilled = emitted_roots > 0 and distilled_roots == emitted_roots
        mindmap_origin = "distillation" if (all_roots_distilled or book_models_used) else "hybrid"
    else:
        mindmap_origin = "outline"

    return {
        "merged_mindmap_source": "\n".join(lines),
        "chapters_with_mindmap": chapters_with_mindmap,
        "chapters_from_distillation": chapters_from_distillation,
        "total_chapters": total_chapters,
        "mindmap_origin": mindmap_origin,
    }
