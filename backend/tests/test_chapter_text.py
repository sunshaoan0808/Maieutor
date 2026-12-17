"""Unit tests for chapter body-text resolution."""
from __future__ import annotations

import unittest
from types import SimpleNamespace

from app.services.chapter_text import (
    locate_in_content,
    resolve_chapter_span,
    resolve_chapter_text,
)


def _chapter(title: str, content: str = "", order_index: int = 0):
    return SimpleNamespace(id=1, title=title, content=content, order_index=order_index)


BODY = "第 1 章 表面组装技术基础\n" + ("焊点形成与金相组织。" * 40) + "\n[第 15 页]\n" + ("回流焊峰值温度曲线。" * 40)


class ChapterTextTests(unittest.TestCase):
    def test_prefers_own_content_when_long_enough(self):
        own = "本章原文。" * 120
        text, derived = resolve_chapter_text(BODY, _chapter("第 1 章", own))
        self.assertEqual(text, own)
        self.assertFalse(derived)

    def test_falls_back_to_material_body_when_outline_is_a_stub(self):
        stub = "第 1 章 表面组装技术基础 /3"
        text, derived = resolve_chapter_text(BODY, _chapter("第1 章 表面组装技术基础", stub))
        self.assertTrue(derived)
        self.assertIn("回流焊峰值温度曲线", text)
        self.assertIn("[第 15 页]", text)

    def test_keeps_stub_when_title_never_matches(self):
        text, derived = resolve_chapter_text(BODY, _chapter("第 9 章 不存在的章节", "梗概"))
        self.assertEqual(text, "梗概")
        self.assertFalse(derived)

    def test_force_material_ignores_long_outline_stub(self):
        stub = (
            "第 1 章 表面组装技术基础 /3\n" + "".join(
                f"1.{i} 焊点形成与检测 /{i + 3}\n" for i in range(1, 45)
            )
        )
        self.assertGreaterEqual(len(stub), 400)
        default_text, default_derived = resolve_chapter_text(
            BODY, _chapter("第1 章 表面组装技术基础", stub)
        )
        self.assertEqual(default_text, stub.strip())
        self.assertFalse(default_derived)
        text, derived = resolve_chapter_text(
            BODY,
            _chapter("第1 章 表面组装技术基础", stub),
            force_material=True,
        )
        self.assertTrue(derived)
        self.assertIn("回流焊峰值温度曲线", text)

    def test_unions_repeated_running_headers(self):
        chapter_one = "第 1 章 表面组装技术基础\n" + ("焊点形成。" * 80) + "\n"
        content = chapter_one + "[第 16 页]\n" + chapter_one + "[第 17 页]\n" + chapter_one + \
            "\n第 2 章 工艺辅料\n" + ("焊膏。" * 200)
        text, derived = resolve_chapter_text(content, _chapter("第1 章 表面组装技术基础", "梗概"))
        self.assertTrue(derived)
        self.assertGreater(text.count("焊点形成"), 200)
        self.assertNotIn("焊膏。焊膏。", text)

    def test_span_offset_points_at_the_resolved_body(self):
        """章内 offset + source_start 必须正好落回材料全文的正文起点。"""
        content = (
            "第 1 章 表面组装技术基础\n" + ("焊点形成与金相组织。" * 60)
            + "[第 9 页]\n第 2 章 工艺辅料\n" + ("焊膏与助焊剂。" * 60)
        )
        text, derived, start = resolve_chapter_span(content, _chapter("第2 章 工艺辅料", "梗概", order_index=1))
        self.assertTrue(derived)
        assert start is not None and start > 0
        self.assertEqual(content[start : start + len(text)], text)

    def test_span_offset_for_own_chapter_content(self):
        own = "本章自有正文。" * 60
        content = "目录\n" + own + "\n第 2 章 别的"
        text, derived, start = resolve_chapter_span(content, _chapter("第 1 章", own))
        self.assertFalse(derived)
        assert start is not None
        self.assertEqual(content[start : start + len(own)], own)

    def test_locate_returns_none_when_text_is_absent(self):
        self.assertIsNone(locate_in_content(BODY, "这段话根本不在正文里"))
        self.assertIsNone(locate_in_content(None, "任意"))
        self.assertIsNone(locate_in_content(BODY, "   "))

    def test_matches_by_order_index_when_titles_differ(self):
        content = BODY + "\n第 2 章 工艺辅料\n" + ("焊膏与助焊剂。" * 120)
        text, derived = resolve_chapter_text(content, _chapter("章节二", "", order_index=1))
        self.assertTrue(derived)
        self.assertIn("焊膏与助焊剂", text)


if __name__ == "__main__":
    unittest.main()

