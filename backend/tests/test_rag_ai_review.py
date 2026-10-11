import asyncio
import copy
import json
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, patch

from pydantic import ValidationError

from app.config import settings
from app.services.rag_ai_review import (
    ai_review_fingerprint, apply_spot_checks, automatic_checks, build_audit_plan,
    case_fingerprint, current_ai_review, current_spot_check, parse_judgement,
    render_audit_html, review_summary,
)
from app.services.rag_quality_eval import REVIEW_FIELDS, QualityDataset
from scripts.review_rag_quality import parser, run


def case(key="fallback"):
    return {"id": key, "query": "检索服务不可用时怎么办？", "split": "test", "answerable": True,
        "tags": ["fallback"], "answer_status": "generated", "answer": "回退关键词检索。[material:1:chunk:0]",
        "evidence": [{"document_id": "doc", "quote": "Embedding 不可用时回退关键词检索。"}],
        "required_points": ["关键词回退"], "forbidden_claims": ["仍保证语义召回"],
        "answer_context": [{"id": "material:1:chunk:0", "document_id": "doc", "text": "Embedding 不可用时回退关键词检索。"}],
        "human_review": {"reviewer": "", "scores": {k: None for k in REVIEW_FIELDS}}}


def judgement():
    return {"verdict": "acceptable", "issues": [], "dimensions": {k: {"score": 1,
        "reason": "回答与给定原文一致", "evidence": [{"source": "context", "id": "material:1:chunk:0",
            "quote": "回退关键词检索"}]} for k in REVIEW_FIELDS}}


def complete(row):
    row["ai_review"] = {"status": "completed", "case_sha256": case_fingerprint(row), "judgement": judgement()}
    return row


def report(rows):
    value = {"cases": rows, "quality_verdict": "requires_human_review", "annotation_status": "ai_draft",
        "configuration": {"answer_model": "answer-model"}}
    value["audit_plan"] = build_audit_plan(rows)
    value["ai_review_summary"] = review_summary(value)
    return value


def decision(row, **kwargs):
    return {"case_id": row["id"], "case_sha256": case_fingerprint(row),
        "ai_review_sha256": ai_review_fingerprint(row), "decision": "agree", "notes": "", **kwargs}


class AIReviewContractTests(unittest.TestCase):
    def test_judge_cannot_cite_a_retrieved_but_undelivered_chunk(self):
        row = case()
        row["retrieved"] = [{"id": "material:2:chunk:0", "text": "语义召回不受影响"}]
        value = judgement()
        value["dimensions"]["faithfulness"]["evidence"] = [{"source": "context", "id": "material:2:chunk:0", "quote": "语义召回不受影响"}]
        with self.assertRaisesRegex(ValueError, "not_in_supplied_source"):
            parse_judgement(json.dumps(value), row)
        value = judgement()
        value["dimensions"]["correctness"]["evidence"][0]["quote"] = "模型编造的不存在原文"
        with self.assertRaises(ValueError):
            parse_judgement(json.dumps(value), row)

    def test_invalid_judge_scores_dimensions_or_structure_are_not_accepted(self):
        for score in (True, -1, 2, float("nan")):
            value = judgement()
            value["dimensions"]["correctness"]["score"] = score
            with self.assertRaises(ValidationError):
                parse_judgement(json.dumps(value), case())
        value = judgement()
        del value["dimensions"]["faithfulness"]
        with self.assertRaises(ValidationError):
            parse_judgement(json.dumps(value), case())

    def test_absent_answer_or_missing_actual_context_cannot_be_judged(self):
        row = case()
        del row["answer_context"]
        row["retrieved"] = case()["answer_context"]
        self.assertFalse(automatic_checks(row)["judge_eligible"])
        row = case()
        row["answer_status"] = "failed"
        self.assertFalse(automatic_checks(row)["judge_eligible"])

    def test_unknown_answer_can_be_judged_without_awarding_citation_scores(self):
        row = case()
        row.update(answerable=False, evidence=[], answer_context=[], answer="资料中未提供价格，无法确定。")
        value = judgement()
        for name, dimension in value["dimensions"].items():
            dimension["evidence"] = [{"source": "answer", "id": "answer", "quote": "无法确定"}]
            if name in {"citation_support", "citation_coverage"}:
                dimension["score"] = None
        self.assertTrue(automatic_checks(row)["judge_eligible"])
        parsed = parse_judgement(json.dumps(value), row)
        self.assertIsNone(parsed["dimensions"]["citation_support"]["score"])

    def test_audit_includes_risks_and_random_apparent_passes_reproducibly(self):
        rows = [complete(case(str(i))) for i in range(100)]
        rows[0]["ai_review"]["judgement"]["verdict"] = "uncertain"
        rows[1]["answer"] += "[invented-id]"
        rows[1]["ai_review"]["case_sha256"] = case_fingerprint(rows[1])
        rows[2]["ai_review"]["judgement"]["dimensions"]["faithfulness"]["score"] = .5
        rows[-1]["tags"] = ["rare"]
        plan = build_audit_plan(rows, seed="a")
        chosen = {r["case_id"]: r["reasons"] for r in plan["cases"]}
        self.assertEqual(plan["flagged_cases"], 3)
        self.assertEqual(plan["random_pass_samples"], 10)
        self.assertIn("99", chosen)
        self.assertTrue({"0", "1", "2"} <= set(chosen))
        self.assertEqual(set(chosen), {r["case_id"] for r in build_audit_plan(list(reversed(rows)), seed="a")["cases"]})
        self.assertNotEqual(chosen, {r["case_id"]: r["reasons"] for r in build_audit_plan(rows, seed="b")["cases"]})

    def test_human_checks_are_bound_to_answer_and_exact_ai_judgement(self):
        row = complete(case())
        value = report([row])
        before = copy.deepcopy(row["human_review"])
        submitted = {"reviewer": "tester", "decisions": [decision(row)]}
        apply_spot_checks(value, submitted)
        self.assertEqual(row["human_review"], before)
        self.assertEqual(review_summary(value)["spot_checks"]["agree"], 1)
        row["ai_review"]["judgement"]["dimensions"]["correctness"]["score"] = 0
        self.assertIsNone(current_spot_check(row))
        with self.assertRaisesRegex(ValueError, "ai_review_changed"):
            apply_spot_checks(value, submitted)
        row["answer"] = "另一个回答"
        self.assertIsNone(current_ai_review(row))
        with self.assertRaisesRegex(ValueError, "stale"):
            apply_spot_checks(value, submitted)

    def test_no_judge_cannot_be_approved_and_import_is_atomic(self):
        first, second = complete(case("a")), case("b")
        value = report([first, second])
        with self.assertRaisesRegex(ValueError, "missing_ai_review"):
            apply_spot_checks(value, {"reviewer": "tester", "decisions": [decision(first), decision(second)]})
        self.assertNotIn("human_spot_check", first)

    def test_disagreement_requires_calibration_and_is_not_mixed_with_ai_or_human_scores(self):
        row = complete(case())
        value = report([row])
        apply_spot_checks(value, {"reviewer": "tester", "decisions": [decision(row, decision="disagree", notes="参考标注有误")]})
        summary = review_summary(value)
        self.assertTrue(summary["calibration_required"])
        self.assertFalse(summary["automatic_quality_pass"])
        self.assertEqual(summary["ai_scores"]["correctness"]["mean"], 1)
        self.assertIsNone(row["human_review"]["scores"]["correctness"])

    def test_audit_html_escapes_model_and_identifier_content(self):
        row = complete(case('</script><img src=x onerror="alert(1)">'))
        row["query"] = "<script>alert('query')</script>"
        value = report([row])
        page = render_audit_html(value)
        self.assertNotIn('<img src=x', page)
        self.assertNotIn("<script>alert('query')", page)
        self.assertIn("\\u003c/script>", page)
        self.assertEqual(page.count("<script>"), 1)

    def test_ai_labels_cannot_be_claimed_human_reviewed_without_reviewer(self):
        path = Path(__file__).parent / "fixtures" / "rag_quality_template.json"
        raw = json.loads(path.read_text())
        raw["annotation_status"] = "ai_draft"
        self.assertEqual(QualityDataset.model_validate(raw).annotation_status, "ai_draft")
        raw["annotation_status"] = "human_reviewed"
        with self.assertRaises(ValidationError):
            QualityDataset.model_validate(raw)


class AIReviewRunnerTests(unittest.IsolatedAsyncioTestCase):
    def make_args(self, directory, rows, *extra):
        source = Path(directory) / "source.json"
        source.write_text(json.dumps(report(rows)))
        return parser().parse_args(["--report", str(source), "--output", str(Path(directory) / "review.json"), *extra])

    def provider(self, response=None):
        return SimpleNamespace(model="judge-model", api_protocol="test", max_context_tokens=16000,
            max_output_tokens=2500, chat=AsyncMock(return_value=response or json.dumps(judgement())),
            clear_last_usage=lambda: None, get_last_usage=lambda: {"input_tokens": 100, "output_tokens": 80, "configured_cost_usd": None},
            close_extraction=AsyncMock())

    async def test_offline_render_makes_no_calls_and_preserves_human_scores(self):
        with tempfile.TemporaryDirectory() as directory:
            args = self.make_args(directory, [case()])
            with patch("scripts.review_rag_quality.AIProviderFactory.create_provider", side_effect=AssertionError("offline")):
                value = await run(args)
            self.assertEqual(value["review_status"], "awaiting_ai_review")
            self.assertTrue(args.output.with_suffix(".html").exists())
            self.assertEqual(value["quality_verdict"], "requires_human_review")

    async def test_ai_uses_owned_provider_separate_prompt_and_counts_attempts(self):
        with tempfile.TemporaryDirectory() as directory:
            args = self.make_args(directory, [case("1"), case("2")], "--mode", "ai", "--user-id", "7", "--max-model-calls", "1")
            provider = self.provider()
            with patch("scripts.review_rag_quality.AIProviderFactory.create_provider", AsyncMock(return_value=provider)) as factory, \
                 patch.object(settings, "DATABASE_URL", "sqlite+aiosqlite:///" + str(Path(directory) / "settings.db")):
                value = await run(args)
            self.assertEqual(factory.await_args.kwargs["user_id"], 7)
            self.assertEqual(value["cases"][0]["ai_review"]["status"], "completed")
            self.assertEqual(value["cases"][1]["ai_review"]["status"], "budget_exhausted")
            self.assertEqual(value["ai_review_runs"][0]["status"], "partial")
            self.assertEqual(len(value["ai_review_runs"][0]["calls"]), 1)
            self.assertIsNone(value["ai_review_runs"][0]["configured_cost_usd"])
            self.assertFalse(value["ai_review_runs"][0]["same_model_as_answer"])
            self.assertNotIn("answer-model", provider.chat.await_args.kwargs["messages"][0]["content"])
            provider.close_extraction.assert_awaited_once()

    async def test_failed_judge_consumes_budget_and_does_not_leak_response_or_error(self):
        for failure in (RuntimeError("secret-key-in-provider-error"), None):
            with tempfile.TemporaryDirectory() as directory:
                args = self.make_args(directory, [case("1"), case("2")], "--mode", "ai", "--user-id", "7", "--max-model-calls", "1")
                provider = self.provider("secret-key-invalid-json")
                if failure:
                    provider.chat.side_effect = failure
                with patch("scripts.review_rag_quality.AIProviderFactory.create_provider", AsyncMock(return_value=provider)), \
                     patch.object(settings, "DATABASE_URL", "sqlite+aiosqlite:///" + str(Path(directory) / "settings.db")):
                    value = await run(args)
                self.assertEqual(value["cases"][0]["ai_review"]["status"], "failed")
                self.assertEqual(value["cases"][1]["ai_review"]["status"], "budget_exhausted")
                self.assertNotIn("secret-key", args.output.read_text())

    async def test_preflight_checks_configuration_without_judging(self):
        with tempfile.TemporaryDirectory() as directory:
            args = self.make_args(directory, [case()], "--mode", "ai", "--user-id", "7", "--preflight")
            provider = self.provider()
            with patch("scripts.review_rag_quality.AIProviderFactory.create_provider", AsyncMock(return_value=provider)), \
                 patch.object(settings, "DATABASE_URL", "sqlite+aiosqlite:///" + str(Path(directory) / "settings.db")):
                value = await run(args)
            provider.chat.assert_not_awaited()
            self.assertEqual(value["ai_review_runs"][0]["status"], "configuration_ready_remote_not_tested")

    async def test_input_budget_cannot_be_bypassed_by_unbounded_report_context(self):
        with tempfile.TemporaryDirectory() as directory:
            args = self.make_args(directory, [case()], "--mode", "ai", "--user-id", "7", "--max-input-tokens", "1")
            provider = self.provider()
            with patch("scripts.review_rag_quality.AIProviderFactory.create_provider", AsyncMock(return_value=provider)), \
                 patch.object(settings, "DATABASE_URL", "sqlite+aiosqlite:///" + str(Path(directory) / "settings.db")):
                value = await run(args)
            provider.chat.assert_not_awaited()
            self.assertEqual(value["cases"][0]["ai_review"]["status"], "budget_exhausted")

    async def test_timeout_is_bounded_counted_and_queued_for_audit(self):
        with tempfile.TemporaryDirectory() as directory:
            args = self.make_args(directory, [case("1"), case("2")], "--mode", "ai", "--user-id", "7",
                "--max-model-calls", "1", "--timeout-seconds", ".001")
            provider = self.provider()
            async def slow(**kwargs):
                await asyncio.sleep(.1)
            provider.chat.side_effect = slow
            with patch("scripts.review_rag_quality.AIProviderFactory.create_provider", AsyncMock(return_value=provider)), \
                 patch.object(settings, "DATABASE_URL", "sqlite+aiosqlite:///" + str(Path(directory) / "settings.db")):
                value = await run(args)
            self.assertEqual(value["ai_review_runs"][0]["calls"][0]["error_type"], "TimeoutError")
            self.assertEqual(value["cases"][1]["ai_review"]["status"], "budget_exhausted")
            self.assertEqual(value["audit_plan"]["flagged_cases"], 2)


if __name__ == "__main__":
    unittest.main()
