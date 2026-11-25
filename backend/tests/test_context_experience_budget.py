"""Long experiences keep selected evidence under actual assembly budgets."""
import unittest
from copy import deepcopy

from app.services.context_builder import ContextBuilder
from app.services.context_excerpt import source_excerpt


class ExperienceBudgetTests(unittest.TestCase):
    def experience(self):
        return {"id":"evidence-1","version":"canonical-version","outcome":"interrupted",
            "stop_reason":"distracted","quality_flags":["self_report"],
            "note":"开头核心：先画图。" + "重复无关过程。" * 600 + "末尾细节编号BLUE-729，核对维度。",
            "recorded_at":"2026-01-01","epistemic_type":"reported_experience"}

    def test_long_experience_is_excerpted_instead_of_dropped(self):
        content = self.experience()
        original = deepcopy(content)
        builder = ContextBuilder(token_budget=1600, kind_budgets={"experience":1200})
        builder.add("experience:evidence-1","experience",content,version="canonical-version",
                    truncatable=True,truncation_query="BLUE编号和画图")
        result = builder.build()
        self.assertEqual(len(result.items),1)
        item = result.items[0]
        self.assertEqual(item.content["id"],"evidence-1")
        self.assertEqual(item.content["version"],"canonical-version")
        self.assertEqual(item.content["outcome"],"interrupted")
        self.assertEqual(item.content["stop_reason"],"distracted")
        self.assertEqual(item.content["quality_flags"],["self_report"])
        self.assertIn("BLUE-729",item.content["note"])
        self.assertIn("先画图",item.content["note"])
        self.assertTrue(item.content["truncated"])
        self.assertLessEqual(result.diagnostics["by_kind"]["experience"],1200)
        self.assertEqual(content,original)

    def test_two_long_experiences_share_budget_and_preserve_counterexample(self):
        builder = ContextBuilder(token_budget=2700,kind_budgets={"experience":2400})
        for ident,outcome in [("support","completed"),("counter","interrupted")]:
            item = {**self.experience(),"id":ident,"outcome":outcome}
            builder.add("experience:"+ident,"experience",item,truncatable=True,
                        truncation_query="BLUE编号")
        result = builder.build()
        self.assertEqual({item.content["id"] for item in result.items},{"support","counter"})
        self.assertEqual({item.content["outcome"] for item in result.items},{"completed","interrupted"})
        self.assertLessEqual(result.diagnostics["by_kind"]["experience"],2400)

    def test_middle_query_and_bookends_have_valid_input_offsets(self):
        text = "起点" + "甲"*1000 + "UNIQUE-MIDDLE" + "乙"*1000 + "终点"
        clipped, spans = source_excerpt(text,"UNIQUE-MIDDLE",300)
        self.assertIn("起点",clipped)
        self.assertIn("UNIQUE-MIDDLE",clipped)
        self.assertIn("终点",clipped)
        self.assertEqual(clipped,"…".join(text[left:right] for left,right in spans))
        self.assertLessEqual(sum(right-left for left,right in spans),300)
        self.assertTrue(all(left < right for left,right in spans))

    def test_small_budget_never_bypasses_limit_or_mutates_atomic_hypothesis(self):
        builder = ContextBuilder(token_budget=500,kind_budgets={"experience":150,"hypothesis":200})
        builder.add("experience:one","experience",self.experience(),truncatable=True)
        hypothesis = {"statement":"条件假设","counter":["失败记录"*100]}
        builder.add("hypothesis:one","hypothesis",hypothesis,truncatable=False)
        result = builder.build()
        self.assertLessEqual(result.diagnostics["estimated_tokens"],500)
        self.assertFalse(any(i.kind=="hypothesis" for i in result.items))
        self.assertEqual(hypothesis["counter"],["失败记录"*100])
