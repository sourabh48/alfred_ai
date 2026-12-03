"""APP2-003: a synthetic receipt photo becomes a draft spend card with the right Decimal amount, read only by this PC's
vision model; low confidence asks the owner to check; nothing is saved before Confirm."""
import json
from datetime import date
from decimal import Decimal
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.test import TestCase

from apps.expenses.models import Expense
from apps.ml_engine.services import action_cards
from apps.ml_engine.services.local_embeddings import OllamaEmbeddings
from tests.test_image_questions import FakeOllama, photo

TODAY = date(2026, 12, 3)


class ReceiptOllama(FakeOllama):
    def __init__(self, reading):
        super().__init__()
        self.reading = reading

    def __call__(self, method, path, payload=None, *, deadline=None):
        if path == "/api/chat":
            self.calls.append((path, payload))
            return {"model": payload["model"], "done": True, "message": {"role": "assistant", "content": json.dumps(self.reading)}}
        return super().__call__(method, path, payload, deadline=deadline)


READING = {"kind": "receipt", "merchant": "Synthetic Cafe", "total": "₹1,240.50", "currency": "INR", "date": "2026-12-02", "legible": "high"}


class ReceiptCardTests(TestCase):
    def setUp(self):
        self.owner = get_user_model().objects.create_user("receipt-synthetic")
        self.client.force_login(self.owner)
        self.enterContext(patch("apps.ml_engine.services.action_cards._home", return_value="INR"))
        self.outside = self.enterContext(patch("alfred_ai.services.public_http.request", side_effect=AssertionError("no outside call")))

    def snap(self, reading=READING, data=None):
        self.ollama = ReceiptOllama(reading)
        with patch.object(OllamaEmbeddings, "_request", side_effect=self.ollama), patch("django.utils.timezone.localdate", return_value=TODAY):
            return self.client.post("/api/ai/actions/receipt/", data or photo("JPEG"), content_type="image/jpeg")

    def test_a_clear_receipt_becomes_a_spend_card_and_only_confirm_saves_it(self):
        card = self.snap().json()["proposal"]
        self.assertEqual((card["action"], card["fields"]["amount"], card["fields"]["merchant"], card["fields"]["date"]),
                         ("add_expense", "1240.50", "Synthetic Cafe", "2026-12-02"))
        self.assertEqual((card["confidence"], card["needs_review"]), (1.0, False))
        self.assertIn("Read from your photo by this PC's own AI (gemma-vision:4b)", card["summary"])
        chat = [payload for path, payload in self.ollama.calls if path == "/api/chat"][0]
        self.assertEqual((chat["format"]["properties"]["legible"]["enum"], chat["options"]["temperature"]), (["high", "medium", "low"], 0))
        self.assertFalse(Expense.objects.exists())
        saved = self.client.post("/api/ai/actions/confirm/", {**{k: card[k] for k in ("proposal_id", "action", "fields")}, "confirmed": True},
                                 content_type="application/json")
        self.assertEqual(saved.status_code, 201)
        spend, = Expense.objects.all()
        self.assertEqual((spend.amount, spend.merchant, spend.transaction_date), (Decimal("1240.50"), "Synthetic Cafe", date(2026, 12, 2)))
        self.outside.assert_not_called()

    def test_low_confidence_asks_the_owner_and_unread_values_are_never_zero(self):
        card = self.snap({**READING, "merchant": "", "date": "", "legible": "low"}).json()["proposal"]
        self.assertTrue(card["needs_review"])
        self.assertLess(card["confidence"], action_cards.RECEIPT_REVIEW)
        self.assertIn("Low confidence", card["summary"])
        self.assertEqual(card["fields"]["date"], "2026-12-03")  # unread: today, flagged by the low confidence
        self.assertIn("could not read a total", self.snap({**READING, "total": ""}).json()["detail"])
        self.assertIn("could not read a total", self.snap({**READING, "total": "0"}).json()["detail"])
        self.assertIn("in USD", self.snap({**READING, "currency": "USD"}).json()["detail"])
        future = self.snap({**READING, "date": "2027-06-01"}).json()["proposal"]
        self.assertEqual(future["fields"]["date"], "2026-12-03")  # a future date is treated as misread
        self.assertEqual(self.snap(data=b"not an image").status_code, 400)
        self.assertFalse(Expense.objects.exists())

    def test_the_phone_card_needs_a_passkey(self):
        from alfred_ai.services.mobile_chat import receipt
        self.ollama = ReceiptOllama(READING)
        with patch.object(OllamaEmbeddings, "_request", side_effect=self.ollama), patch("alfred_ai.services.mobile_chat._limit"):
            card = receipt(self.owner, {"id": "synthetic-phone"}, photo("JPEG"))["proposal"]
        self.assertEqual((card["needs_passkey"], card["fields"]["amount"]), (True, "1240.50"))
