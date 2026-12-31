"""Smart actions: a freely worded command is read by the local model (faked here) into ALFRED's fixed wording, then the
usual parser builds the proposal, so its checks and the owner's approval still apply. Questions never reach the model."""
from datetime import date
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.test import TestCase, override_settings

from apps.ml_engine.services import assistant_actions, smart_actions
from apps.ml_engine.services.local_embeddings import EmbeddingUnavailable

TODAY = date(2026, 12, 13)


def reply(tool, **arguments):
    return {"message": {"role": "assistant", "content": "", "tool_calls": [{"function": {"name": tool, "arguments": arguments}}]}}


class SmartActionTests(TestCase):
    def setUp(self):
        self.owner = get_user_model().objects.create_user("smart-synthetic")
        self.enterContext(patch("apps.ml_engine.services.action_cards._home", return_value="INR"))
        self.sent = []

    def model(self, answer):
        def fake(_self, method, path, payload=None, **kw):
            if path != "/api/chat" and not isinstance(answer, Exception):
                return {"models": [{"name": _self.model, "digest": "a" * 64}], "model_info": {"synthetic.context_length": 4096}}
            self.sent.append(payload)
            if isinstance(answer, Exception):
                raise answer
            return answer
        return patch("apps.ml_engine.services.hybrid_intelligence.OllamaReasoner._request", fake)

    def test_free_wording_becomes_the_usual_expense_card(self):
        with self.model(reply("add_expense", amount=450, what="lunch at Swiggy", when="yesterday")):
            card = assistant_actions.propose(self.owner, "I paid 450 for lunch at Swiggy yesterday", TODAY)
        self.assertEqual(card["action"], "add_expense")
        self.assertEqual((card["fields"]["amount"], card["fields"]["description"], card["fields"]["date"]), ("450.00", "lunch at Swiggy", "2026-12-12"))
        self.assertEqual(len(self.sent), 1)
        self.assertFalse(self.sent[0]["think"])
        self.assertIn("Sunday 13 December 2026", self.sent[0]["messages"][0]["content"])

    def test_reminder_goal_and_alert_wordings(self):
        cases = [(reply("add_reminder", task="pay rent", when="every month on the 5th"), "ping me every month on the 5th to pay rent", "add_reminder"),
                 (reply("create_savings_goal", name="Goa trip", target="60,000", by="March 2027"), "start saving for a Goa trip, 60000 by March 2027", "create_savings_goal"),
                 (reply("alert_when", name="nifty 50", direction="below", level=22000), "let me know when nifty 50 drops below 22000", "add_watch")]
        for answer, text, action in cases:
            with self.subTest(text=text), self.model(answer):
                self.assertEqual(assistant_actions.propose(self.owner, text, TODAY)["action"], action)

    def test_fixed_wording_and_questions_never_call_the_model(self):
        with self.model(reply("add_expense", amount=1, what="x")):
            self.assertEqual(assistant_actions.propose(self.owner, "add 250 lunch", TODAY)["fields"]["amount"], "250.00")
            for text in ("What did I spend on food last month?", "how old is my car loan", "add some salt?"):
                self.assertIsNone(assistant_actions.propose(self.owner, text, TODAY))
        self.assertEqual(self.sent, [])

    def test_no_tool_call_bad_values_or_no_engine_give_no_card(self):
        for answer in ({"message": {"content": "none"}}, reply("add_expense", amount=-5, what="lunch"), reply("add_expense", amount=5, what="1\nx"),
                       reply("add_reminder", task="pay rent", when="sometime soon"), reply("delete_everything"), EmbeddingUnavailable("down"),
                       ConnectionRefusedError()):
            with self.subTest(answer=answer), self.model(answer):
                self.assertIsNone(assistant_actions.propose(self.owner, "I paid for lunch", TODAY))

    def test_the_model_answer_still_meets_the_parsers_limits(self):
        with self.model(reply("add_expense", amount=5000000, what="a car")), self.assertRaises(assistant_actions.ActionError):
            assistant_actions.propose(self.owner, "I paid 50 lakh for a car", TODAY)

    @override_settings(ALFRED_SMART_ACTIONS=False)
    def test_switched_off(self):
        with self.model(reply("add_expense", amount=450, what="lunch")):
            self.assertIsNone(assistant_actions.propose(self.owner, "I paid 450 for lunch", TODAY))
        self.assertEqual(self.sent, [])

    def test_wording_for_every_tool(self):
        self.assertEqual(smart_actions.wording("update_savings_goal", {"name": "emergency fund", "saved": 150000}), "update emergency fund saved to 150000")
        self.assertEqual(smart_actions.wording("plan_weekend", {"place": "Lonavala"}), "plan a weekend in Lonavala")
        self.assertEqual(smart_actions.wording("draft_recruiter_reply", {}), "draft a reply to the recruiter")
        self.assertEqual(smart_actions.wording("alert_when", {"name": "HDFC Bank", "direction": "above", "level": "2,00,000"}), "tell me when HDFC Bank rises above 200000")
        self.assertEqual(smart_actions.wording("add_expense", {"amount": 12.5, "what": "tea"}), "add 12.50 tea")
        self.assertEqual(len(smart_actions.tools()), len(smart_actions.TOOLS))
