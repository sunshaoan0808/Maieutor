"""Stage6 D3: evidence-backed study cards, no answer leaks and zero evidence fallback."""
import unittest

from app.services.mcp_today_brief_service import build_today_card, due_review_preview, MAX_CARD_CHARS


class TodayBriefTests(unittest.TestCase):
    def test_zero_evidence_is_empty_not_invented(self):
        state = {'current_focus': None, 'due_review_count': 0, 'due_reviews': []}
        brief = build_today_card(state)
        self.assertEqual(brief['card'], '')
        self.assertFalse(brief['has_evidence'])
        self.assertEqual(brief['source_refs'], [])

    def test_learning_card_contains_only_evidence_and_is_bounded(self):
        state = {'current_focus': {'id': 42, 'title': 'Tool Calling'},
                 'due_review_count': 2,
                 'due_reviews': [{'item_type':'question','title':'What is a function?','knowledge_point':'Functions',
                                  'answer':'SECRET_ANSWER', 'explanation':'SECRET_EXPLANATION'}]}
        brief = build_today_card(state, {'focus_concepts':[{'name':'Python context managers'}]})
        self.assertTrue(brief['has_evidence'])
        self.assertIn('Tool Calling', brief['card'])
        self.assertIn('2', brief['card'])
        self.assertIn('Python context managers', brief['card'])
        self.assertNotIn('SECRET_ANSWER', str(brief))
        self.assertNotIn('SECRET_EXPLANATION', str(brief))
        self.assertEqual(brief['source_refs'], ['task:42','review_schedule:due','output_evaluation:next_step'])
        self.assertEqual(due_review_preview(state)['items'],
            [{'item_type': 'question','title':'What is a function?','concept':'Functions'}])

    def test_extreme_user_title_cannot_exceed_card_limit(self):
        state = {'current_focus': {'id': 1, 'title': 'Title'*300},
                 'due_review_count':1, 'due_reviews':[]}
        result = build_today_card(state, {'focus_concepts':[{'name':'abc'*200}]*10})
        self.assertLessEqual(len(result['card']), MAX_CARD_CHARS)


if __name__ == '__main__':
    unittest.main()
