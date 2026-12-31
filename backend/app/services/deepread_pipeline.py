"""逐章精读编排：single / concat / summary 三档。

single  = 整篇一次（老行为，短资料够用）
concat  = 逐段精读，段间带「已读要点」串起来，产出按段拼接的笔记
summary = 逐段抽要点 JSON → 再汇总成一篇结构化笔记

为什么不能只做 single：SMT 教材 30 万字，一次塞进模型只会得到「泛泛摘要」；
切段以后每段都带着页码区间，输出里能落到 `[第 N 页]`，用户才敢信。
"""

from __future__ import annotations

import json
import logging
from dataclasses import dataclass, field
import inspect
from typing import Any, Awaitable, Callable, Sequence

from app.models.note import Note
from app.services.deepread_sections import Section, section_text

logger = logging.getLogger(__name__)

MODES = ("single", "concat", "summary")
DEFAULT_MODE = "single"

# 单次调用的正文上限：超过就再分组，避免长段把上下文撑爆
MAX_CHARS_PER_CALL = 9000
# 一次精读最多几次模型调用（含汇总），防止 460 页教材刷出几十次请求
DEFAULT_MAX_CALLS = 12

SYSTEM = (
    "你是一位严谨的教材精读助教。只依据给定原文作答，禁止补充原文没有的内容。"
    "凡引用原文事实，必须在句末标出页码，格式为 [第 N 页]；原文没有页码标记时省略标注。"
    "输出 Markdown，层级不超过三级。"
)

SECTION_PROMPT = """请精读下面这一段教材（{where}）。

要求：
1. 先给 3–6 条「本段要点」，每条一句话，带页码标注；
2. 再给 2–4 个「易错点/关键前提」，说明为什么容易错；
3. 最后给 1–2 个「自测问题」，不要给答案。
{memory}
原文：
---
{body}
---"""

SUMMARY_PROMPT = """下面是对一本教材逐段精读后得到的要点（JSON）。请汇总成一篇结构化精读笔记。

要求：
1. 按「核心概念 → 关键结论 → 易错点 → 自测清单」四节组织；
2. 合并重复要点，冲突处并列写出并注明页码；
3. 不要编造原文没有的结论。

逐段要点：
{payload}"""

POINT_PROMPT = """把下面这段教材压缩成 JSON：
{{"points": ["...", "..."], "pitfalls": ["..."], "pages": [起页, 止页]}}
每条 points 不超过 40 字，保留页码标注。原文：

---
{body}
---"""


@dataclass(slots=True)
class DeepreadResult:
    content: str
    mode: str
    sections: int
    calls: int
    failed: list[int] = field(default_factory=list)
    note: Note | None = None

    def meta(self) -> dict[str, Any]:
        return {
            "mode": self.mode,
            "sections": self.sections,
            "calls": self.calls,
            "failed_sections": self.failed,
        }


Progress = Callable[[int, int], Awaitable[None] | None]


def _where(section: Section) -> str:
    if section.page_start and section.page_end and section.page_start != section.page_end:
        return f"第 {section.page_start}–{section.page_end} 页 · {section.title}"
    if section.page_start:
        return f"第 {section.page_start} 页 · {section.title}"
    return section.title


def group_sections(
    sections: Sequence[Section], content: str, max_calls: int = DEFAULT_MAX_CALLS
) -> list[list[Section]]:
    """把段分成「最多 max_calls 组、每组正文不超过 MAX_CHARS_PER_CALL」的连续块。"""
    groups: list[list[Section]] = []
    current: list[Section] = []
    for section in sections:
        size = sum(s.chars for s in current) + section.chars
        if current and size > MAX_CHARS_PER_CALL:
            groups.append(current)
            current = [section]
        else:
            current.append(section)
    if current:
        groups.append(current)
    # 组数仍超预算：把相邻组合并（宁可单次稍长，也不刷几十次请求）
    while len(groups) > max_calls:
        merged: list[list[Section]] = []
        for i in range(0, len(groups), 2):
            merged.append(groups[i] + (groups[i + 1] if i + 1 < len(groups) else []))
        groups = merged
    return groups


def _group_label(group: Sequence[Section]) -> Section:
    first, last = group[0], group[-1]
    return Section(
        index=first.index,
        title=first.title if len(group) == 1 else f"{first.title} 等 {len(group)} 节",
        start=first.start,
        end=last.end,
        page_start=first.page_start,
        page_end=last.page_end,
    )


async def _call(ai: Any, prompt: str) -> str:
    reply = await ai.chat(
        messages=[{"role": "user", "content": prompt}],
        system_prompt=SYSTEM,
        temperature=0.3,
    )
    return (reply or "").strip()


async def _call_with_retry(ai: Any, prompt: str, label: str) -> str | None:
    for attempt in (1, 2):
        try:
            text = await _call(ai, prompt)
            if text:
                return text
            logger.warning("deepread 空回复 (%s, 第 %s 次)", label, attempt)
        except Exception as exc:  # noqa: BLE001 - 单段失败不该拖垮整篇
            logger.warning("deepread 第 %s 次失败 (%s): %s", attempt, label, str(exc)[:200])
    return None


async def run_deepread(
    *,
    ai: Any,
    material: Any,
    sections: Sequence[Section],
    mode: str = DEFAULT_MODE,
    max_calls: int = DEFAULT_MAX_CALLS,
    progress: Progress | None = None,
) -> DeepreadResult:
    """跑一次精读，返回成品文本；落库由调用方决定（见 save_note）。"""
    mode = mode if mode in MODES else DEFAULT_MODE
    content = material.content or ""
    if not sections:
        raise ValueError("资料没有可精读的正文")

    if mode == "single":
        body = section_text(content, sections[0]) if len(sections) == 1 else content
        body = body[: MAX_CHARS_PER_CALL * 4]
        text = await _call_with_retry(ai, SECTION_PROMPT.format(where="全文", memory="", body=body), "全文")
        if text is None:
            raise RuntimeError("精读失败：模型没有返回内容")
        return DeepreadResult(content=text, mode=mode, sections=len(sections), calls=1)

    groups = group_sections(sections, content, max_calls)
    pieces: list[str] = []
    points: list[dict[str, Any]] = []
    failed: list[int] = []
    calls = 0

    for i, group in enumerate(groups, 1):
        label = _group_label(group)
        body = content[label.start : label.end]
        memory = ""
        if mode == "concat" and pieces:
            tail = pieces[-1][-800:]
            memory = f"\n已读要点（保持连贯，不要重复）：\n{tail}\n"
        prompt = (
            SECTION_PROMPT.format(where=_where(label), memory=memory, body=body)
            if mode == "concat"
            else POINT_PROMPT.format(body=body)
        )
        text = await _call_with_retry(ai, prompt, label.title)
        calls += 1
        if text is None:
            failed.append(i)
        elif mode == "concat":
            pieces.append(f"## {_where(label)}\n\n{text}")
        else:
            data = _parse_json(text)
            if data is None:
                failed.append(i)
            else:
                data.setdefault("pages", [label.page_start, label.page_end])
                data.setdefault("section", label.title)
                points.append(data)
        if progress is not None:
            maybe = progress(i, len(groups))
            if inspect.isawaitable(maybe):
                await maybe

    if mode == "concat":
        if not pieces:
            raise RuntimeError(f"精读失败：{len(groups)} 段全部失败")
        return DeepreadResult("\n\n".join(pieces), mode, len(groups), calls, failed)

    if not points:
        raise RuntimeError(f"精读失败：{len(groups)} 段都没有抽出要点")
    payload = json.dumps(points, ensure_ascii=False)
    summary = await _call_with_retry(ai, SUMMARY_PROMPT.format(payload=payload), "汇总")
    calls += 1
    if summary is None:
        # 汇总失败也要给用户东西：退化成要点清单
        summary = "# 精读要点\n\n" + "\n".join(
            f"- {p}（[第 {d.get('pages', [None, None])[0]} 页]）" for d in points for p in d.get("points", [])
        )
    return DeepreadResult(summary, mode, len(groups), calls, failed)


def _parse_json(text: str) -> dict[str, Any] | None:
    start = text.find("{")
    end = text.rfind("}")
    if start < 0 or end <= start:
        return None
    try:
        data = json.loads(text[start : end + 1])
    except ValueError:
        return None
    return data if isinstance(data, dict) else None


def build_note(*, user_id: int, material: Any, result: DeepreadResult) -> Note:
    """成品落 Note：note_type=summary，tags 里带模式，meta 记调用与失败段。"""
    return Note(
        user_id=user_id,
        material_id=getattr(material, "id", None),
        title=f"《{getattr(material, 'title', '资料')}》精读笔记（{result.mode}）",
        content=result.content,
        note_type="summary",
        tags=json.dumps(
            [
                "deepread",
                result.mode,
                f"sections:{result.sections}",
                f"calls:{result.calls}",
                f"failed:{len(result.failed)}",
            ],
            ensure_ascii=False,
        ),
    )
