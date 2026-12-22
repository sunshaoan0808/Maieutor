"""Pure-logic tests for the remaining source_ref backfill script."""
from types import SimpleNamespace

from scripts.backfill_source_ref_remaining import (
    build_task_ref,
    parse_task_chapter_number,
    top_level_chapter_map,
)


def test_parse_task_chapter_number_reads_explicit_chapter_only():
    assert parse_task_chapter_number("第1章 1.1–1.5：SMT 定位") == 1
    assert parse_task_chapter_number("第 7 章 后段 + 阶段小结") == 7
    assert parse_task_chapter_number("上篇总复盘与自测") is None
    assert parse_task_chapter_number("专项练习：助焊剂") is None


def test_top_level_chapter_map_skips_micro_rows_and_duplicates():
    chapters = [
        SimpleNamespace(id=38, material_id=9, order_index=0, title="第1 章 表面组装技术基础"),
        SimpleNamespace(id=39, material_id=9, order_index=1, title="第2 章 工艺辅料"),
        SimpleNamespace(id=60, material_id=9, order_index=1501, title="1.1 电子封装工程"),
        SimpleNamespace(id=90, material_id=9, order_index=2, title="第3章 核心工艺"),
        SimpleNamespace(id=91, material_id=9, order_index=3, title="第3章 核心工艺（重复）"),
    ]
    mapping = top_level_chapter_map(chapters)
    assert mapping[9] == {1: 38, 2: 39}


def test_build_task_ref_prefers_chapter_id_then_title_then_material_only():
    mapping = {9: {1: 38, 2: 39}}
    assert build_task_ref(material_id=9, chapter_id=39, title="随便", chapter_map=mapping) == {
        "v": 1, "material_id": 9, "chapter_id": 39,
    }
    assert build_task_ref(material_id=9, chapter_id=None, title="第2章 工艺辅料", chapter_map=mapping) == {
        "v": 1, "material_id": 9, "chapter_id": 39,
    }
    assert build_task_ref(material_id=9, chapter_id=None, title="上篇总复盘与自测", chapter_map=mapping) == {
        "v": 1, "material_id": 9,
    }
    assert build_task_ref(material_id=9, chapter_id=None, title="第8章 不存在", chapter_map=mapping) == {
        "v": 1, "material_id": 9,
    }
    assert build_task_ref(material_id=None, chapter_id=None, title="第1章", chapter_map=mapping) is None
