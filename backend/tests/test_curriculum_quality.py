from types import SimpleNamespace

import pytest

from app.services.curriculum_quality import (
    MAX_LESSON_CHARS,
    audit_curriculum,
    build_canonical_lessons,
    chapter_key_from_title,
    normalize_course_outcomes,
    split_text_into_lessons,
)
from app.services.lesson_pack import _source_excerpt
from app.services.curriculum_repair import plan_row_assignments


def test_split_long_text_keeps_every_lesson_coverable():
    pages = "\n".join(f"[第 {i} 页]\n" + ("封装工艺需要考虑场景、因素、方案和适用边界。" * 12) for i in range(1, 31))
    chunks = split_text_into_lessons(pages)
    assert len(chunks) > 1
    assert max(len(chunk) for chunk in chunks) <= MAX_LESSON_CHARS
    assert all(len(chunk) >= 3000 for chunk in chunks[:-1])
    assert chunks[0].startswith("[第 1 页]")
    assert "第 30 页" in chunks[-1]
    assert "".join(chunks).replace("\n", "") == pages.replace("\n", "")


def test_split_prefers_page_boundaries_and_does_not_cut_marker():
    pages = "\n".join(f"[第 {i} 页]\n" + ("A" * 1400) + "\n" for i in range(1, 9))
    chunks = split_text_into_lessons(pages, min_chars=3000, max_chars=6000)
    assert len(chunks) == 2
    for chunk in chunks:
        assert "[第" in chunk
        assert "[" not in chunk.replace("[第", "")


def test_audit_flags_mixed_appendices_and_oversize():
    rows = [
        SimpleNamespace(id=1, parent_id=None, title="第1章 基础", content="正文" * 100, page_start=1, page_end=5, lesson_json={}),
        SimpleNamespace(id=2, parent_id=None, title="附录B 术语", content="第1章\n第2章\n第3章\n" + "正文" * 4000, page_start=6, page_end=80, lesson_json=None),
        SimpleNamespace(id=3, parent_id=2, title="1.1 电子封装工程", content="x" * 100, page_start=6, page_end=10, lesson_json=None),
    ]
    report = audit_curriculum(None, rows)
    codes = {issue["code"] for issue in report["issues"]}
    assert report["status"] == "block"
    assert {"mixed_chapter_content", "misparented_children", "oversized_lessons", "missing_lesson_packs"} <= codes


def test_audit_healthy_structure_is_ok():
    rows = [
        SimpleNamespace(id=1, parent_id=None, title="第1章 基础", content="甲" * 4000, page_start=1, page_end=5, lesson_json={}),
        SimpleNamespace(id=2, parent_id=None, title="第1章 基础（2/2）", content="乙" * 5000, page_start=6, page_end=10, lesson_json={}),
    ]
    report = audit_curriculum(None, rows)
    assert report["status"] == "ok"
    assert report["metrics"]["top_level_lessons"] == 2
    assert report["metrics"]["pack_ready"] == 2


def test_chapter_key_and_outcomes_normalization():
    assert chapter_key_from_title("第 3 章　核心工艺") == "chapter:3"
    assert chapter_key_from_title("附录B 术语·缩写·简称") == "appendix:B"
    outcomes = normalize_course_outcomes(
        {"outcomes": [
            {"text": "能解释回流焊窗口", "lesson_ids": [1, 999]},
            {"text": "能判断缺陷原因", "lesson_ids": ["2"]},
            {"text": "能完成综合小测", "lesson_ids": [2]},
            {"text": "第四条", "lesson_ids": []},
            {"text": "第五条", "lesson_ids": []},
            {"text": "第六条应被丢弃", "lesson_ids": []},
        ]},
        [1, 2],
    )
    assert len(outcomes) == 5
    assert outcomes[0]["lesson_ids"] == [1]
    assert chapter_key_from_title("普通说明") is None


def test_canonical_lessons_skip_toc_and_regroup_real_chapters(monkeypatch):
    body = "第1章 基础\n" + ("第一章正文内容。" * 700) + "\n[第 3 页]\n第2章 工艺\n" + ("第二章正文内容。" * 700)
    toc = "目录\n第1章 基础 2\n第2章 工艺 8\n"
    full = "封面\n" + toc + "\n" + body

    def fake_sections(text):
        toc_start = text.index("目录")
        toc_end = text.index("第1章 基础\n")
        ch1_start = toc_end
        ch2_marker = text.index("[第 3 页]")
        return [
            SimpleNamespace(title="目录", page_start=1, page_end=1, start=toc_start, end=toc_end),
            SimpleNamespace(title="第1章 基础", page_start=2, page_end=2, start=ch1_start, end=ch2_marker),
            SimpleNamespace(title="第2章 工艺", page_start=3, page_end=3, start=ch2_marker, end=len(text)),
        ]

    monkeypatch.setattr("app.services.deepread_sections.split_sections", fake_sections)
    existing = [
        SimpleNamespace(parent_id=None, title="第 1 章 基础"),
        SimpleNamespace(parent_id=None, title="第 2 章 工艺"),
    ]
    lessons = build_canonical_lessons(full, "测试资料", existing)
    assert [lesson.chapter_key for lesson in lessons].count("chapter:1") >= 1
    assert any(lesson.chapter_key == "chapter:2" for lesson in lessons)
    assert all("目录" not in lesson.content for lesson in lessons)
    assert all(len(lesson.content) <= MAX_LESSON_CHARS for lesson in lessons)


def test_plan_row_assignments_preserves_ids_by_chapter_and_page():
    rows = [
        SimpleNamespace(id=10, parent_id=None, title="第1章 基础", content="目录", page_start=None, page_end=None),
        SimpleNamespace(id=20, parent_id=None, title="第2章 工艺", content="目录", page_start=None, page_end=None),
        SimpleNamespace(id=30, parent_id=None, title="附录B 术语", content="全书", page_start=None, page_end=None),
        SimpleNamespace(id=40, parent_id=30, title="1.1 小节", content="x", page_start=21, page_end=27),
    ]
    lessons = [
        SimpleNamespace(title="第1章 基础（1/2）", content="a", chapter_key="chapter:1", page_start=5, page_end=12),
        SimpleNamespace(title="第1章 基础（2/2）", content="b", chapter_key="chapter:1", page_start=13, page_end=20),
        SimpleNamespace(title="第2章 工艺", content="c", chapter_key="chapter:2", page_start=21, page_end=30),
        SimpleNamespace(title="第2章 工艺（2/2）", content="d", chapter_key="chapter:2", page_start=31, page_end=40),
        SimpleNamespace(title="附录B 术语", content="e", chapter_key="appendix:B", page_start=41, page_end=45),
    ]
    mapping = plan_row_assignments(rows, lessons)  # type: ignore[arg-type]
    assert mapping[0] == 0
    assert mapping[1] == 2
    assert mapping[3] in (1, 3)
    assert mapping[2] == 4
    assert len(mapping) == 4
    assert len(set(mapping.values())) == 4


def test_lesson_pack_source_covers_full_span_not_only_opening():
    short = "[第 1 页]\n短章节"
    assert _source_excerpt(short) == short

    pages = "\n".join(
        f"[第 {i} 页]\nPAGE{i}-HEAD " + ("甲" * 250) + f" PAGE{i}-TAIL"
        for i in range(1, 41)
    )
    excerpt = _source_excerpt(pages)
    assert len(excerpt) <= 6000
    assert "[第 1 页]" in excerpt and "PAGE1-HEAD" in excerpt
    assert "[第 40 页]" in excerpt and "PAGE40-TAIL" in excerpt

    no_markers = "开头内容" + ("乙" * 9000) + "结尾暗号"
    sampled = _source_excerpt(no_markers)
    assert len(sampled) <= 6000
    assert sampled.startswith("[片段 1/8]开头内容")
    assert "结尾暗号" in sampled
