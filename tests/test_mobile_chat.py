"""LINK2-006: Ask ALFRED from the phone app, through the PC's own Ask ALFRED; synthetic phone, model and records only."""
import time
from pathlib import Path
from unittest.mock import patch

from django.test import override_settings

from alfred_ai.services import mobile_chat, mobile_devices
from apps.ml_engine.services import chat_reminders
from apps.ml_engine.services.conversation_history import ConversationHistory
from apps.ml_engine.services.persistent_memory import MemoryStore
from tests.test_mobile_devices import PhoneCase
from tests.test_persistent_memory import SyntheticEmbeddings

ANSWER = {"answer": "SYNTHETIC-PHONE-ANSWER", "provider": "ollama", "local_model": "synthetic", "answer_seconds": 1.5,
          "classification": "ai_generated_hypothesis", "financial_authority": False,
          "sources": [{"ref": "canonical-finance", "classification": "canonical_financial_baseline", "url": "/expenses/",
                       "data": {"balance": "SYNTHETIC-NOT-SENT-TO-THE-PHONE"}}]}


@override_settings(ALFRED_CONVERSATION_HISTORY_AUTHORIZED=True)
class MobileChatTests(PhoneCase):
    def setUp(self):
        super().setUp()
        from scripts.exercise_materialized_cache_traffic import _offline_fixture_patches
        self.enterContext(override_settings(ALFRED_MEMORY_DIR=str(self.root / "vault"), ALFRED_ABUSE_THROTTLE_DIR=str(self.root / "limits"),
                                            MEDIA_ROOT=self.root / "media"))
        self.enterContext(_offline_fixture_patches())
        self.enterContext(patch("apps.ml_engine.services.persistent_memory.OllamaEmbeddings", return_value=SyntheticEmbeddings()))
        self.model = self.enterContext(patch("apps.ml_engine.api.views.hybrid_answer", return_value=dict(ANSWER)))
        _, started, secret, _, _ = self.pair()
        self.access = self.finish(started, secret)["access"]

    def ask(self, body, token=None):
        return self.edge("POST", "/api/m/chat/", body, token=token or self.access)

    def test_the_pcs_ask_alfred_answers_for_its_owner_and_nothing_is_cached(self):
        ConversationHistory(MemoryStore(Path(self.root / "vault"))).configure(self.owner, enabled=False)
        reply = self.ask({"query": "How am I doing this month?"})
        self.assertEqual(reply.status_code, 200, reply.content)
        self.assertEqual(reply["Cache-Control"], "no-store")
        data = reply.json()
        self.assertEqual((data["answer"], data["provider"]), ("SYNTHETIC-PHONE-ANSWER", "ollama"))
        self.assertEqual(data["sources"], [{"ref": "canonical-finance", "classification": "canonical_financial_baseline"}])
        self.assertNotIn("SYNTHETIC-NOT-SENT", reply.content.decode())
        user, query = self.model.call_args.args[1:3]
        self.assertEqual((user, query), (self.owner, "How am I doing this month?"))
        kwargs = self.model.call_args.kwargs
        self.assertEqual((kwargs["scope"], kwargs["cloud_consent"], kwargs["query_sensitivity"]), ("general", False, "sensitive"))
        self.assertNotIn("conversation", data)  # history is off, so nothing is saved anywhere
        self.assertEqual(self.client.post("/api/m/chat/", {"query": "x"}, content_type="application/json").status_code, 403)  # not via Link
        self.assertEqual(self.edge("POST", "/api/m/chat/", {"query": "x"}).status_code, 401)  # no token
        self.assertEqual(self.ask({"query": "x", "scope": "documents"}).status_code, 400)
        self.assertEqual(self.ask({"query": "x" * 1100}).status_code, 400)

    def test_app2_001_a_common_money_question_gets_the_pcs_instant_answer_with_no_model(self):
        from apps.expenses.models import BankAccount
        from apps.ml_engine.services.hybrid_intelligence import hybrid_answer
        BankAccount.objects.create(user=self.owner, account_number="SYN-PHONE", currency="INR", current_balance="42000.00")
        ConversationHistory(MemoryStore(Path(self.root / "vault"))).configure(self.owner, enabled=False)
        with patch("apps.ml_engine.api.views.hybrid_answer", hybrid_answer), \
                patch("apps.ml_engine.services.hybrid_intelligence.OllamaReasoner", side_effect=AssertionError("no model")):
            reply = self.ask({"query": "What's my bank balance?"})
        self.assertEqual(reply.status_code, 200, reply.content)
        data = reply.json()
        self.assertEqual(data["provider"], "local_evidence")
        self.assertIn("You hold ₹42,000.00 in your bank accounts [canonical-finance].", data["answer"])
        self.assertEqual(data["sources"], [{"ref": "canonical-finance", "classification": "canonical_record"}])  # no record data
        self.assertEqual(data["how"]["brain"], "ALFRED's own records, no AI model")  # APP2-004 on the phone

    def test_app2_006_a_private_chat_leaves_no_history_and_teaches_nothing(self):
        from apps.ml_engine.services import brain
        history = ConversationHistory(MemoryStore(Path(self.root / "vault")))
        history.configure(self.owner, enabled=True, consent=True)
        learned = []
        self.model.side_effect = lambda *a, **k: (learned.append(brain.try_remember(self.owner, "public_answer", {"question": "q", "answer": "a"})),
                                                  dict(ANSWER))[1]
        reply = self.ask({"query": "What is a mutual fund?", "private": True})
        self.assertEqual(reply.status_code, 200, reply.content)
        self.assertNotIn("conversation", reply.json())
        self.assertEqual((learned, history.policy(self.owner)["conversations"]), ([False], 0))
        self.assertEqual(self.ask({"query": "x", "private": "yes"}).status_code, 400)
        self.ask({"query": "What is a mutual fund?"})  # an ordinary chat is saved and may teach
        self.assertEqual((learned, history.policy(self.owner)["conversations"]), ([False, True], 1))

    def test_app2_006_the_phone_lists_memories_with_sources_and_pauses_learning(self):
        from apps.ml_engine.services import brain
        store = MemoryStore(Path(self.root / "vault"))
        store.save_verified(self.owner, {"statement": "SYNTHETIC I ride a Himalayan"}, {"source": "Ask ALFRED chat"}, verified=True,
                            sensitivity="personal")
        store.save_verified(self.other, {"statement": "SYNTHETIC-OTHER secret"}, {"source": "x"}, verified=True, sensitivity="personal")
        memory = lambda body: self.edge("POST", "/api/m/memory/", body, token=self.access)
        reply = memory({})
        self.assertEqual((reply.status_code, reply["Cache-Control"]), (200, "no-store"))
        data = reply.json()
        self.assertEqual([(item["text"], item["source"]) for item in data["items"]], [("SYNTHETIC I ride a Himalayan", "Ask ALFRED chat")])
        self.assertFalse(data["learning_paused"])
        self.assertIn("on your PC", data["note"])  # editing and forgetting stay on the PC
        self.assertTrue(memory({"learning_paused": True}).json()["learning_paused"])
        self.assertFalse(brain.try_remember(self.owner, "public_answer", {"question": "q", "answer": "a"}, store=store))
        self.assertTrue(brain.try_remember(self.other, "public_answer", {"question": "q", "answer": "a"}, store=store))  # theirs only
        self.assertFalse(memory({"learning_paused": False}).json()["learning_paused"])
        self.assertTrue(brain.try_remember(self.owner, "public_answer", {"question": "q", "answer": "a"}, store=store))
        self.assertEqual(memory({"forget": "everything"}).status_code, 400)
        feedback = self.edge("POST", "/api/m/feedback/", {"question": "Service interval?", "answer": "3,000 km", "verdict": "down",
                                                          "correction": "5,000 km"}, token=self.access)  # APP2-015 from the phone
        self.assertEqual((feedback.status_code, feedback.json()["saved"]), (200, True))
        self.assertEqual([item["correction"] for item in brain.corrections(self.owner, store=store)], ["5,000 km"])
        self.assertEqual(self.edge("POST", "/api/m/feedback/", {"verdict": "sideways"}, token=self.access).status_code, 400)
        self.assertEqual(self.edge("POST", "/api/m/memory/", {}).status_code, 401)

    def test_the_chat_joins_the_pcs_private_history_and_another_persons_conversation_is_never_used(self):
        history = ConversationHistory(MemoryStore(Path(self.root / "vault")))
        history.configure(self.owner, enabled=True, consent=True)
        first = self.ask({"query": "First synthetic question"}).json()
        second = self.ask({"query": "Second synthetic question", "conversation": {"id": first["conversation"]["id"]}}).json()
        self.assertEqual(first["conversation"]["id"], second["conversation"]["id"])
        saved = history.get(self.owner, first["conversation"]["id"])
        self.assertEqual([turn["query"] for turn in saved["turns"]], ["First synthetic question", "Second synthetic question"])
        history.configure(self.other, enabled=True, consent=True)
        other = mobile_chat.ask(self.other, {"id": "synthetic-other-phone"}, {"query": "Mine", "conversation": first["conversation"]},
                                still_signed_in=lambda: None)
        self.assertNotEqual(other["conversation"]["id"], first["conversation"]["id"])
        self.assertEqual(len(history.get(self.owner, first["conversation"]["id"])["turns"]), 2)

    def test_a_phone_removed_while_answering_gets_nothing(self):
        def remove_then_answer(*_args, **_kwargs):
            device, = mobile_devices.devices(self.owner)
            mobile_devices.revoke(self.owner, device["id"])
            return dict(ANSWER)
        self.model.side_effect = remove_then_answer
        reply = self.ask({"query": "Synthetic question"})
        self.assertIn(reply.status_code, (401, 403))
        self.assertNotIn("SYNTHETIC-PHONE-ANSWER", reply.content.decode())

    def test_each_phone_is_limited_to_twenty_questions_in_five_minutes(self):
        for _ in range(mobile_chat.RATE):
            self.assertEqual(self.ask({"query": "Synthetic"}).status_code, 200)
        self.assertEqual(self.ask({"query": "Synthetic"}).status_code, 429)

    def test_a_reminder_waits_for_the_confirm_tap_and_a_savings_goal_also_needs_a_fresh_passkey(self):
        proposal = self.ask({"query": "remind me to check in on mum tomorrow"}).json()["proposal"]
        self.model.assert_not_called()
        self.assertFalse(proposal["needs_passkey"])
        self.assertEqual(chat_reminders.listing(self.owner)["items"], [])  # nothing saved before the tap
        body = {key: proposal[key] for key in ("proposal_id", "action", "fields")}
        self.assertEqual(self.edge("POST", "/api/m/chat/confirm/", body, token=self.access).status_code, 400)  # not confirmed
        done = self.edge("POST", "/api/m/chat/confirm/", {**body, "confirmed": True}, token=self.access)
        self.assertEqual(done.status_code, 200, done.content)
        self.assertEqual(len(chat_reminders.listing(self.owner)["items"]), 1)
        self.assertEqual(chat_reminders.listing(self.other)["items"], [])

        from apps.budgets.models import SavingsGoal
        goal = self.ask({"query": "add a savings goal Synthetic bike of 1000.25"}).json()["proposal"]
        self.assertTrue(goal["needs_passkey"])
        body = {**{key: goal[key] for key in ("proposal_id", "action", "fields")}, "confirmed": True}
        with patch.object(mobile_devices, "_now", return_value=time.time() + 600):
            stale = self.edge("POST", "/api/m/chat/confirm/", body, token=self.access)
        self.assertEqual((stale.status_code, stale.json().get("passkey")), (403, True))
        self.assertFalse(SavingsGoal.objects.exists())
        self.assertEqual(self.edge("POST", "/api/m/chat/confirm/", body, token=self.access).status_code, 200)
        self.assertEqual(SavingsGoal.objects.get().user, self.owner)

        cancelled = self.ask({"query": "remind me to pay rent on the 5th"}).json()["proposal"]
        self.assertEqual(self.edge("POST", "/api/m/chat/confirm/", {"cancel": True, "proposal_id": cancelled["proposal_id"]},
                                   token=self.access).status_code, 200)
        self.assertEqual(len(chat_reminders.listing(self.owner)["items"]), 1)

    def test_the_phone_app_has_the_chat_and_keeps_no_chat_text(self):
        page = self.edge("GET", "/m/").content.decode()
        self.assertIn('id="appChat"', page)
        self.assertIn('addEventListener("pagehide", clearChat)', page)
        for storage in ("localStorage", "sessionStorage", "caches."):
            self.assertNotIn(storage, page)
        worker = Path("static/js/mobile_sw.js").read_text(encoding="utf-8")
        self.assertNotIn("/api/m/chat", worker)
        self.assertNotIn("caches.", worker)
