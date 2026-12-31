"""ALFRED 3.0 knowledge vault (L3-KNOW): links, backlinks, tags, collections, sources and topics on the Notes page. Synthetic words only."""
from apps.ml_engine.services import everyday, household, voice_notes
from apps.mobility.models import BikeDocument
from tests.test_voice_notes import URL, VoiceNotesTests

BLANK = {"text": "", "link": "", **dict.fromkeys(voice_notes.DETAILS, "")}


class KnowledgeNotesTests(VoiceNotesTests):
    def keep(self, text, status=200, **fields):
        response = self.send("save_note", {**BLANK, "text": text, **fields})
        self.assertEqual(response.status_code, status, response.content)
        return response.json()

    def by_title(self):
        return {row["title"]: row for row in self.client.get(URL).json()["notes"]}

    def test_links_and_backlinks_follow_a_renamed_note(self):
        self.keep("Serviced in June", title="Boiler")
        self.keep("Ask about the [[boiler]] and the [[Roof]]\n  second line  ", title="Plumber")
        rows = self.by_title()
        self.assertEqual(rows["Plumber"]["text"], "Ask about the [[boiler]] and the [[Roof]]\n  second line")
        self.assertEqual(rows["Plumber"]["links"], [{"title": "boiler", "id": rows["Boiler"]["id"]}, {"title": "Roof", "id": None}])
        self.assertEqual(rows["Boiler"]["backlinks"], [{"title": "Plumber", "id": rows["Plumber"]["id"]}])
        self.keep("Serviced in June", id=rows["Boiler"]["id"], title="Old boiler")
        rows = self.by_title()
        self.assertIn("[[Old boiler]]", rows["Plumber"]["text"])
        self.assertEqual(len(rows["Old boiler"]["backlinks"]), 1)
        self.send("remove_note", {"id": rows["Old boiler"]["id"]})
        self.assertIsNone(self.by_title()["Plumber"]["links"][0]["id"])

    def test_every_note_has_a_source_and_old_notes_keep_working(self):
        self.note("An old style note")
        self.assertEqual(self.client.get(URL).json()["notes"][0]["source"], "Your own words")
        row = self.keep("Fact", title="Fact", source="Synthetic Times, 3 May 2026", source_url="https://example.com/a?b=1")["notes"][0]
        self.assertEqual((row["source"], row["source_url"]), ("Synthetic Times, 3 May 2026", "https://example.com/a?b=1"))
        self.send("link_note", {"id": row["id"], "link": ""})  # changing what it is about keeps the rest
        self.assertEqual(self.by_title()["Fact"]["source"], "Synthetic Times, 3 May 2026")
        self.assertEqual(self.keep("Fact", id=row["id"], title="Fact")["notes"][0]["source"], "Your own words")

    def test_a_document_must_be_the_persons_own(self):
        mine, theirs = (BikeDocument.objects.create(user=user, bike_name="Synthetic bike", document_type="insurance") for user in (self.owner, self.other))
        self.assertEqual(self.keep("x", document=f"vehicle:{mine.pk}")["notes"][0]["document_text"], "Synthetic bike insurance")
        for reference in (f"vehicle:{theirs.pk}", "vehicle:x", "user:1"):
            self.keep("x", 400, document=reference)
        mine.delete()
        self.assertEqual(self.client.get(URL).json()["notes"][0]["document_text"], "a document that is no longer in ALFRED")

    def test_tags_collections_and_the_topic_list(self):
        self.keep("Compost #Garden #soil #garden", collection="House")
        self.keep("Seeds #garden https://example.com/page#anchor and a#b and #1", collection="House")
        self.keep("#बगीचा में पानी")
        topics = {(row["kind"], row["name"]): row for row in self.client.get(URL).json()["topics"]}
        self.assertEqual({key: row["count"] for key, row in topics.items()}, {("tag", "garden"): 2, ("collection", "House"): 2, ("tag", "soil"): 1, ("tag", "बगीचा"): 1})
        self.assertEqual(topics["tag", "garden"]["with"], [{"kind": "collection", "name": "House", "count": 2}, {"kind": "tag", "name": "soil", "count": 1}])
        self.assertEqual(self.client.get(URL).json()["collections"], ["House"])

    def test_bad_fields_save_nothing(self):
        self.keep("One", title="Boiler")
        for fields in ({"title": " BOILER "}, {"title": "a]]b"}, {"title": "x" * 81}, {"source_url": "javascript:alert(1)"}, {"source_url": 'https://x"y'}, {"collection": 5}, {"extra": "x"}):
            with self.subTest(fields=fields):
                self.keep("Two", 400, **fields)
        self.keep("", 400); self.keep("x" * 2001, 400); self.keep(["x"], 400)
        self.assertEqual(len(household.load(self.owner)["voice"]), 1)
        self.client.force_login(self.other)
        self.assertEqual((self.client.get(URL).json()["notes"], self.client.get(URL).json()["topics"]), ([], []))

    def test_chat_finds_a_note_by_its_title(self):
        self.keep("Call before nine", title="Synthetic plumber")
        self.assertIn("Call before nine", everyday.run(self.owner, "what did I note about the synthetic plumber?"))


for _name in dir(VoiceNotesTests):  # only its helpers are wanted, not its tests a second time
    if _name.startswith("test"):
        setattr(KnowledgeNotesTests, _name, None)


def load_tests(loader, tests, pattern):
    return loader.loadTestsFromTestCase(KnowledgeNotesTests)
