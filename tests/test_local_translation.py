"""ASSIST2-017: translations come only from the local model, keep the original, and never change a number."""
import re
from pathlib import Path
from unittest.mock import Mock, patch

from django.contrib.auth import get_user_model
from django.test import TestCase

from apps.ml_engine.services import local_translation
from apps.ml_engine.services.local_embeddings import EmbeddingUnavailable

URL = "/api/ai/translate/"
TEXT = "Your EMI of 12,500 is due on 5 January [loan-1]."


class LocalTranslationTests(TestCase):
    def setUp(self):
        self.client.force_login(get_user_model().objects.create_user("synthetic-translate"))
        self.local = Mock(model="synthetic-model")
        self.enterContext(patch("apps.ml_engine.services.hybrid_intelligence.OllamaReasoner", return_value=self.local))
        self.gemini = self.enterContext(patch("apps.ml_engine.services.hybrid_intelligence.reason_with_memory",
                                              side_effect=AssertionError("never Gemini")))

    def post(self, **body):
        return self.client.post(URL, body, content_type="application/json")

    def test_local_model_translates_with_the_original_kept_and_numbers_unchanged(self):
        self.local.reason.return_value = "आपकी 12,500 की EMI 5 जनवरी को देय है [loan-1]।"
        body = self.post(text=TEXT, language="Hindi").json()
        self.assertEqual((body["translation"], body["original"], body["withheld"], body["model"]),
                         ("आपकी 12,500 की EMI 5 जनवरी को देय है [loan-1]।", TEXT, False, "synthetic-model"))
        payload = self.local.reason.call_args.args[0]
        self.assertEqual(payload["response_style"], "translate")
        self.assertTrue(payload["query"].startswith("Translate into Hindi.") and payload["query"].endswith(TEXT))
        self.local.reason.return_value = "आपकी १२,५०० की EMI ५ जनवरी को देय है।"  # Devanagari digits are the same numbers
        self.assertFalse(self.post(text=TEXT, language="Hindi").json()["withheld"])

    def test_an_invented_source_ref_is_dropped_and_a_real_one_kept(self):
        self.local.reason.return_value = "आपकी 12,500 की EMI 5 जनवरी को देय है [loan-1] [web-1]।"  # qwen3.5:4b, 2026-12-03
        body = self.post(text=TEXT, language="Hindi").json()
        self.assertEqual((body["translation"], body["withheld"]), ("आपकी 12,500 की EMI 5 जनवरी को देय है [loan-1]।", False))

    def test_an_answer_not_in_the_language_asked_for_is_withheld(self):
        for reply, language, withheld in (("Your EMI of 12,500 is due on 5 January [loan-1].", "Tamil", True),
                                          ("आपकी 12,500 की EMI 5 जनवरी को देय है [loan-1]।", "Urdu", True),
                                          ("तुमचा 12,500 चा EMI 5 जानेवारीला आहे [loan-1].", "Marathi", False)):
            self.local.reason.return_value = reply
            self.assertIs(self.post(text=TEXT, language=language).json()["withheld"], withheld, language)

    def test_a_question_becomes_english_and_a_made_up_figure_never_stays_in_it(self):
        ask = lambda query, reply: local_translation.question_in_english(query, local=Mock(reason=Mock(return_value=reply)))
        self.assertEqual(ask("मेरा बैंक बैलेंस कितना है?", "What is my bank balance?"), "What is my bank balance?")
        self.assertEqual(ask("लंच पर 250 जोड़ो", "Add 250 for lunch."), "Add 250 for lunch.")
        self.assertEqual(ask("इस महीने खाने पर कितना खर्च किया?", "This month, I spent ₹1,200 on food."), "This month, I spent on food.")
        for query, wrong in (("क्या मैं 2 लाख की बाइक ले सकता हूँ?", "Can I get a bike worth 20,000?"), ("कल मौसम कैसा है?", "")):
            self.assertEqual(ask(query, wrong), query)  # asked as it was
        self.assertEqual(local_translation.question_in_english("नमस्ते", local=Mock(reason=Mock(side_effect=EmbeddingUnavailable("off")))), "नमस्ते")

    def test_a_changed_or_added_number_withholds_the_translation(self):
        for wrong in ("आपकी 12,000 की EMI 5 जनवरी को देय है।", "आपकी 12,500 की EMI 15 जनवरी को देय है।", ""):
            with self.subTest(wrong=wrong):
                self.local.reason.return_value = wrong
                body = self.post(text=TEXT, language="Hindi").json()
                self.assertEqual((body["translation"], body["withheld"]), (None, True))
                self.assertIn("numbers did not match", body["note"])

    def test_bad_requests_and_an_unavailable_model_send_nothing_elsewhere(self):
        for body in ({"text": TEXT, "language": "Klingon"}, {"text": "", "language": "Hindi"},
                     {"text": "x" * 3001, "language": "Hindi"}, {"text": TEXT, "language": "Hindi", "provider": "gemini"}):
            with self.subTest(body=list(body)):
                self.assertEqual(self.post(**body).status_code, 400)
        self.local.reason.side_effect = EmbeddingUnavailable("synthetic: Ollama down")
        self.assertEqual(self.post(text=TEXT, language="Hindi").status_code, 503)
        self.gemini.assert_not_called()
        self.client.logout()
        self.assertIn(self.post(text=TEXT, language="Hindi").status_code, (401, 403))

    def test_the_page_lists_the_same_languages_as_the_service(self):
        script = (Path(__file__).resolve().parents[1] / "static/js/translate.js").read_text(encoding="utf-8")
        listed = re.search(r"const LANGUAGES = \[(.*?)\];", script, re.S).group(1)
        self.assertEqual(tuple(re.findall(r'"([^"]+)"', listed)), local_translation.LANGUAGES)
