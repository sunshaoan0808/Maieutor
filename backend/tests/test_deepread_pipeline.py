import json
from types import SimpleNamespace

import pytest

from app.services.deepread_pipeline import (
    DEFAULT_MAX_CALLS,
    build_note,
    group_sections,
    run_deepread,
)
from app.services.deepread_sections import ChapterLike, Section, split_sections


class FakeAI:
    """固定回复的假模型：记录每次调用，支持按序号制造失败。"""

    def __init__(self, reply="要点一 [第 1 页]", fail_on=(), json_reply: str | None = None):
        self.reply = reply
        self.json_reply = json_reply
        self.fail_on = set(fail_on)
        self.prompts: list[str] = []

    async def chat(self, messages, system_prompt=None, temperature=0.0):
        self.prompts.append(messages[-1]["content"])
        index = len(self.prompts)
        if index in self.fail_on:
            raise RuntimeError("模型超时")
        if self.json_reply is not None:
            return self.json_reply
        return self.reply


def make_material(pages: int = 6, per_page: int = 900):
    body = "".join(f"[第 {n} 页]\n第一章 工艺 {n}\n" + "甲" * per_page for n in range(1, pages + 1))
    return SimpleNamespace(id=9, title="SMT 教材", content=body)


def sections_of(material):
    return split_sections(
        material.content,
        [ChapterLike(title=f"第一章 工艺 {n}", order_index=n) for n in range(1, 7)],
    )


@pytest.mark.asyncio
async def test_single_mode_calls_model_once():
    material = make_material()
    ai = FakeAI()
    result = await run_deepread(ai=ai, material=material, sections=sections_of(material), mode="single")
    assert result.mode == "single"
    assert len(ai.prompts) == 1
    assert "要点一" in result.content


@pytest.mark.asyncio
async def test_concat_mode_calls_once_per_group_and_carries_memory():
    material = make_material(pages=4, per_page=3000)
    sections = sections_of(material)
    groups = group_sections(sections, material.content)
    ai = FakeAI(reply="本段要点 [第 1 页]")
    result = await run_deepread(ai=ai, material=material, sections=sections, mode="concat")

    assert result.calls == len(groups) == len(ai.prompts)
    assert result.sections == len(groups)
    assert "##" in result.content
    assert "已读要点" in ai.prompts[1]  # 第 2 段带上了已读要点
    assert "已读要点" not in ai.prompts[0]


@pytest.mark.asyncio
async def test_summary_mode_adds_one_final_call_and_parses_points():
    material = make_material(pages=4, per_page=3000)
    sections = sections_of(material)
    groups = group_sections(sections, material.content)
    ai = FakeAI(json_reply='{"points": ["要点A"], "pitfalls": ["坑A"]}')
    collected: list[tuple[int, int]] = []
    result = await run_deepread(
        ai=ai,
        material=material,
        sections=sections,
        mode="summary",
        progress=lambda done, total: collected.append((done, total)),
    )

    assert result.mode == "summary"
    assert result.calls == len(groups) + 1
    assert len(ai.prompts) == len(groups) + 1
    assert collected == [(i, len(groups)) for i in range(1, len(groups) + 1)]
    # 汇总那次调用拿到了 JSON 要点
    assert "要点A" in ai.prompts[-1]


@pytest.mark.asyncio
async def test_summary_mode_falls_back_when_final_call_fails():
    material = make_material(pages=4, per_page=3000)
    sections = sections_of(material)
    groups = group_sections(sections, material.content)
    ai = FakeAI(json_reply='{"points": ["要点A"], "pages": [1, 2]}', fail_on=(len(groups) + 1, len(groups) + 2))
    result = await run_deepread(ai=ai, material=material, sections=sections, mode="summary")

    assert "要点A" in result.content
    assert result.content.startswith("# 精读要点")


@pytest.mark.asyncio
async def test_failed_group_is_recorded_not_fatal():
    material = make_material(pages=4, per_page=3000)
    sections = sections_of(material)
    groups = group_sections(sections, material.content)
    ai = FakeAI(reply="要点 [第 1 页]", fail_on=(1, 2))  # 第 1 段两次都失败
    result = await run_deepread(ai=ai, material=material, sections=sections, mode="concat")

    assert result.failed == [1]
    assert result.calls == len(groups)
    assert result.content  # 其余段落照样出笔记


@pytest.mark.asyncio
async def test_all_groups_failing_raises():
    material = make_material(pages=2, per_page=500)
    sections = sections_of(material) or [Section(index=1, title="全文", start=0, end=len(material.content))]
    ai = FakeAI(fail_on=range(1, 30))
    with pytest.raises(RuntimeError):
        await run_deepread(ai=ai, material=material, sections=sections, mode="concat")


@pytest.mark.asyncio
async def test_unknown_mode_falls_back_to_single():
    material = make_material()
    ai = FakeAI()
    result = await run_deepread(ai=ai, material=material, sections=sections_of(material), mode="weird")
    assert result.mode == "single"


def test_group_sections_respects_call_budget():
    material = make_material(pages=40, per_page=2000)
    sections = sections_of(material)
    groups = group_sections(sections, material.content, max_calls=DEFAULT_MAX_CALLS)
    assert len(groups) <= DEFAULT_MAX_CALLS
    # 分组连续且不丢段
    flat = [s.index for group in groups for s in group]
    assert flat == [s.index for s in sections]


def test_build_note_carries_mode_and_meta():
    material = make_material()
    from app.services.deepread_pipeline import DeepreadResult

    note = build_note(
        user_id=2,
        material=material,
        result=DeepreadResult(content="# 笔记", mode="concat", sections=3, calls=3, failed=[2]),
    )
    assert note.material_id == 9
    assert note.note_type == "summary"
    tags = json.loads(note.tags)
    assert tags[:2] == ["deepread", "concat"]
    assert "failed:1" in tags
