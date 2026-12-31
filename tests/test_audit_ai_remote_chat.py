"""AI-12: a question from Telegram, WhatsApp or a linked agent passes the same gates as one typed on the PC."""
import os
from tempfile import TemporaryDirectory
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.test import TestCase, override_settings

from alfred_ai.services import agent_link, telegram_bot
from apps.family.models import Dependent

LOCAL = "apps.ml_engine.services.hybrid_intelligence.OllamaReasoner"
WEB = [{"ref": "web-1", "classification": "public_web_result", "url": "https://en.wikipedia.org/wiki/Repo_rate",
        "data": {"title": "Repo rate", "snippet": "The repo rate is 5.25 percent."}}]


@override_settings(ALFRED_ASSISTANT_AUTO_WEB=True)
class RemoteChatTests(TestCase):
    def setUp(self):
        self.enterContext(patch.dict(os.environ, {"ALFRED_DATA_DIR": self.enterContext(TemporaryDirectory(prefix="alfred-remote-synthetic-"))}))
        self.owner = get_user_model().objects.create_user("synthetic-remote", password="synthetic-pass-123")
        self.enterContext(patch(LOCAL + ".__init__", return_value=None))
        self.enterContext(patch(LOCAL + ".use_quick_model"))
        self.reason = self.enterContext(patch(LOCAL + ".reason", return_value="Lima."))
        self.search = self.enterContext(patch("apps.ml_engine.services.web_lookup.search", return_value=WEB))

    def test_personal_questions_are_not_looked_up(self):
        Dependent.objects.create(user=self.owner, name="Synthia Example", age=9, relation="child")
        for question in ("What is the PAN of Asha?", "What is Synthia doing today?", "What is my loan balance today?"):
            self.assertIn("looks personal", telegram_bot.answer_for(self.owner, question), question)
        reply = agent_link.handle(self.owner, {"jsonrpc": "2.0", "id": 1, "method": "message/send", "params": {
            "message": {"parts": [{"text": "What is the PAN of Asha?"}]}}})
        self.assertIn("looks personal", reply["result"]["artifacts"][0]["parts"][0]["text"])
        self.search.assert_not_called()
        self.reason.assert_not_called()

    def test_a_question_the_pc_would_not_look_up_by_itself_is_answered_without_the_web(self):
        for question in ("Tell me about you", "Kya aaj barish hogi"):
            self.assertIn("Not looked up online", telegram_bot.answer_for(self.owner, question), question)
        with override_settings(ALFRED_ASSISTANT_AUTO_WEB=False):
            self.assertIn("Not looked up online", telegram_bot.answer_for(self.owner, "What is the capital of Peru?"))
        self.search.assert_not_called()

    def test_invented_figures_and_false_references_are_removed(self):
        self.reason.return_value = "The repo rate is 5.25 percent [web-1].\nBanks lend at 9.99 percent [web-1].\nSee also [web-9]."
        reply = telegram_bot.answer_for(self.owner, "What is the repo rate today?")
        self.assertIn("5.25 percent [web-1]", reply)
        self.assertNotIn("9.99", reply)
        self.assertNotIn("web-9", reply)
        self.assertIn("https://en.wikipedia.org/wiki/Repo_rate", reply)
