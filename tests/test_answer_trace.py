"""APP2-004: every Ask ALFRED answer says how it was got: who answered, the steps, the sources and what was removed."""
from django.test import SimpleTestCase

from apps.ml_engine.services.answer_trace import how
from apps.ml_engine.services.hybrid_intelligence import present_answer


class AnswerTraceTests(SimpleTestCase):
    def test_own_figures_this_pcs_model_and_gemini_are_each_named(self):
        own = how({"provider": "local_evidence", "grounding": "instant_month_spend",
                   "sources": [{"ref": "month-spend", "classification": "canonical_record"}]})
        self.assertEqual(own["brain"], "ALFRED's own records, no AI model")
        self.assertIn("the way Budgets does", own["steps"][0])
        self.assertEqual(own["sources"], [{"ref": "month-spend", "kind": "your records"}])
        self.assertFalse(own["outside"])
        local = how({"provider": "ollama", "local_model": "qwen3.5:9b", "sources": [{"ref": "m1", "classification": "owner_verified_statement"}]})
        self.assertEqual((local["brain"], local["steps"][0]), ("This PC's own model (qwen3.5:9b)", "Read 1 source on this PC."))
        gemini = how({"provider": "gemini", "web_search_text": "repo rate India", "sources": [{"ref": "w1", "classification": "public_web_result"}]})
        self.assertEqual(gemini["brain"], "Gemini (Google), for a public question only")
        self.assertTrue(gemini["outside"])
        self.assertEqual(gemini["steps"][0], "Searched the web for: repo rate India")
        self.assertIn("none of your records", gemini["steps"][1])

    def test_lines_the_number_check_removed_are_listed(self):
        result = present_answer({"provider": "ollama", "answer": "Walks are good for you.\nThe trek costs 4500 rupees.\nTake water.", "sources": []},
                                "general", "Plan a walk")
        self.assertEqual(result["removed_lines"], ["The trek costs 4500 rupees."])
        trace = how(result)
        self.assertEqual(trace["removed"], ["The trek costs 4500 rupees."])
        self.assertIn("removed 1 line", trace["steps"][-1])
        withheld = how({"provider": "ollama", "narrative_withheld": True, "sources": []})
        self.assertIn("withheld the model's text", withheld["steps"][-1])
