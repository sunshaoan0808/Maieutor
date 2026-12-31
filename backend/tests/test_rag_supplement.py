"""Evidence-sufficiency check and single supplemental retrieval."""
from __future__ import annotations

import unittest
from types import SimpleNamespace

from app.services import rag_supplement


def _hit(text: str, score: float = 0.9) -> SimpleNamespace:
    return SimpleNamespace(text=text, excerpt=text, score=score)


class NeedsMoreEvidenceTests(unittest.TestCase):
    def test_single_topic_is_covered_once(self):
        hits = [_hit("再流焊 温度曲线 预热区 回流区")]
        self.assertEqual(rag_supplement.needs_more_evidence("再流焊 温度曲线", hits), [])

    def test_compound_query_reports_missing_subtopic(self):
        hits = [
            _hit("再流焊 温度曲线设置指南"),
            _hit("预热区 回流区 工艺参数"),
        ]
        missing = rag_supplement.needs_more_evidence("再流焊 和 波峰焊 的工艺差异", hits)
        self.assertIn("波峰焊", missing)
        self.assertNotIn("再流焊", missing)

    def test_empty_hits_are_insufficient(self):
        missing = rag_supplement.needs_more_evidence("再流焊 波峰焊", [])
        self.assertTrue(missing)

    def test_low_score_is_insufficient_even_when_text_matches(self):
        hits = [_hit("再流焊 波峰焊", score=0.1)]
        missing = rag_supplement.needs_more_evidence(
            "再流焊 波峰焊", hits, score_threshold=0.3
        )
        self.assertTrue(missing)


class SupplementHitsTests(unittest.IsolatedAsyncioTestCase):
    async def test_switch_off_keeps_original_and_never_searches(self):
        calls: list[str] = []

        async def search(query: str, top_k: int):
            calls.append(query)
            return [_hit("波峰焊 工艺差异")]

        original = [_hit("再流焊 温度曲线")]
        merged, supplemented = await rag_supplement.supplement_hits(
            "再流焊 和 波峰焊 的工艺差异",
            original,
            search=search,
            top_k=5,
            enabled=False,
        )

        self.assertFalse(supplemented)
        self.assertEqual(calls, [])
        self.assertEqual(merged, original)

    async def test_duplicate_excerpt_is_not_appended(self):
        async def search(query: str, top_k: int):
            self.assertEqual(top_k, 3)
            return [
                _hit("再流焊 温度曲线设置指南"),
                _hit("波峰焊 与 再流焊 的工艺差异"),
            ]

        original = [_hit("再流焊 温度曲线设置指南")]
        merged, supplemented = await rag_supplement.supplement_hits(
            "再流焊 和 波峰焊 的工艺差异",
            original,
            search=search,
            top_k=5,
        )

        self.assertTrue(supplemented)
        self.assertEqual(len(merged), 2)
        self.assertIs(merged[0], original[0])
        self.assertEqual(merged[1].text, "波峰焊 与 再流焊 的工艺差异")

    async def test_search_failure_degrades_to_original(self):
        async def search(query: str, top_k: int):
            raise RuntimeError("backend unavailable")

        original = [_hit("再流焊 温度曲线")]
        merged, supplemented = await rag_supplement.supplement_hits(
            "再流焊 和 波峰焊 的工艺差异",
            original,
            search=search,
            top_k=5,
        )

        self.assertFalse(supplemented)
        self.assertEqual(merged, original)


if __name__ == "__main__":
    unittest.main()
