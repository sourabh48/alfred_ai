"""ALFRED 3.0 publishing desk (L3-PUBLISH). Synthetic articles only; the model is faked and nothing goes online."""
from unittest.mock import patch

from apps.ml_engine.services import household, publishing
from apps.ml_engine.services.local_embeddings import EmbeddingUnavailable
from tests.test_l3_know import BLANK
from tests.test_voice_notes import VoiceNotesTests

URL = "/api/ai/publishing/"


class Writer:
    model = "synthetic:latest"

    def __init__(self, text):
        self.text, self.asked = text, []

    def _digest(self, **_):
        return ""

    def _request(self, method, path, body, **_):
        self.asked.append(body)
        return {"message": {"content": self.text}}


class PublishingTests(VoiceNotesTests):
    def setUp(self):
        super().setUp()
        self.own = self.send("save_note", {**BLANK, "text": "Our compost pit is ten years old", "title": "Pit"}).json()["notes"][0]["id"]
        self.cited = self.send("save_note", {**BLANK, "text": "Compost needs air, water\nand time.", "source": "Synthetic Garden Book, page 4", "source_url": "https://example.com/book"}).json()["notes"][0]["id"]

    def act(self, action, fields, status=200):
        response = self.client.post(URL, {"action": action, "fields": fields, "revision": self.client.get(URL).json()["revision"]}, content_type="application/json")
        self.assertEqual(response.status_code, status, response.content)
        return response.json()

    def article(self, status=200, **fields):
        return self.act("save", {"title": "Compost", "issue": "Spring", "due": "2026-02-28", "stage": "writing", "body": "", "notes": [], **fields}, status)

    def only(self):
        return self.client.get(URL).json()["articles"][0]

    def copy(self):
        return self.client.get(URL, {"text": self.only()["id"]})

    def test_a_quote_needs_a_note_that_names_its_source(self):
        self.article(body='They say "compost needs air water and time" often.\n> Our compost pit is ten years old\n“Never heard of this one” and a "short quote".')
        self.assertEqual([(row["ok"], row["source"]) for row in self.only()["quotes"]], [(False, ""), (True, "Synthetic Garden Book, page 4"), (False, "")])
        self.assertIn("without a source", self.only()["quotes"][0]["why"])
        refused = self.copy()
        self.assertEqual(refused.status_code, 400)
        self.assertIn("2 quotes have no source", refused.json()["detail"])
        self.article(id=self.only()["id"], body='They say "Compost needs air, water and time."')
        text = self.copy().json()["text"]
        self.assertEqual(text, 'Compost\n\nThey say "Compost needs air, water and time."\n\nSources:\n- Synthetic Garden Book, page 4, https://example.com/book\n')

    def test_notes_are_laid_out_with_sources_and_the_label_stays(self):
        self.article(notes=[self.own, self.cited], body="Start.")
        row = self.act("lay_out", {"id": self.only()["id"]})["articles"][0]
        self.assertEqual(row["body"], "Start.\n\nOur compost pit is ten years old\n\n> Compost needs air, water\n> and time.\n(Synthetic Garden Book, page 4)")
        self.assertEqual([quote["ok"] for quote in row["quotes"]], [True])
        self.assertTrue(self.copy().json()["text"].startswith(publishing.LABEL))
        self.article(id=row["id"], body="Rewritten by hand")
        self.assertEqual(self.only()["label"], publishing.LABEL)

    def test_the_draft_comes_from_this_pcs_model_and_cannot_invent_a_quote(self):
        self.article(notes=[self.cited])
        writer = Writer('Compost is alive. "It is the best thing ever" said nobody.')
        with patch("apps.ml_engine.services.hybrid_intelligence.OllamaReasoner", return_value=writer), patch("apps.ml_engine.services.local_ai_limits.context_tokens", return_value=8192), \
                patch("alfred_ai.services.public_http.request", side_effect=AssertionError("went online")):
            row = self.act("write_draft", {"id": self.only()["id"]})["articles"][0]
            self.assertEqual((row["body"], row["quotes"], row["ai"]), ("Compost is alive. It is the best thing ever said nobody.", [], True))
            self.assertNotIn("ten years", writer.asked[0]["messages"][1]["content"])  # only the notes that were ticked
        with patch("apps.ml_engine.services.hybrid_intelligence.OllamaReasoner", side_effect=EmbeddingUnavailable("off")):
            self.assertIn("did not answer", self.act("write_draft", {"id": row["id"]}, 400)["detail"])
        self.assertEqual(self.only()["body"], row["body"])

    def test_bad_input_limits_and_owners(self):
        for fields in ({"title": " "}, {"stage": "sent"}, {"stage": []}, {"due": "2026-02-30"}, {"notes": "x"}, {"notes": [[]]}, {"body": 5}, {"body": "x" * 12001}, {"extra": 1}):
            with self.subTest(fields=fields):
                self.article(400, **fields)
        self.article(notes=["gone", self.own])
        self.assertEqual(self.only()["notes"], [self.own])
        self.assertEqual((self.only()["late"], self.only()["stage_text"]), (True, "Writing"))
        identity = self.only()["id"]
        with patch.object(publishing, "LIMIT", 1):
            self.article(400)
        with patch.object(publishing, "BODY", 10):
            self.act("lay_out", {"id": identity}, 400)
        self.assertEqual(self.copy().status_code, 400)  # no draft yet
        for action, fields in (("publish", {"id": identity}), ("remove", {}), ("lay_out", {}), ("lay_out", {"id": []}), ("remove", {"id": "x"})):
            self.act(action, fields, 400)
        self.client.force_login(self.other)
        self.assertEqual(self.client.get(URL).json()["articles"], [])
        self.act("remove", {"id": identity}, 400); self.act("lay_out", {"id": identity}, 400)
        self.assertEqual(self.client.get(URL, {"text": identity}).status_code, 400)
        self.client.force_login(self.owner)
        self.assertEqual(self.act("remove", {"id": identity})["articles"], [])
        self.assertEqual(household.load(self.owner)["publish"], {})


for _name in dir(VoiceNotesTests):  # only its helpers are wanted, not its tests a second time
    if _name.startswith("test"):
        setattr(PublishingTests, _name, None)


def load_tests(loader, tests, pattern):
    return loader.loadTestsFromTestCase(PublishingTests)
