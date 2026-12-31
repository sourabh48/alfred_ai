"""ASSIST2-029 to 033: remembered approvals, the activity log, routines and the notes folder. Synthetic only."""
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from django.conf import settings
from django.contrib.auth import get_user_model
from django.test import TestCase, override_settings

from apps.ml_engine.services import activity_log, everyday, home_control, notes_folder, routines, standing_permissions
from apps.ml_engine.services.assistant_actions import ActionError, propose
from apps.ml_engine.services.chat_reminders import listing, listing_raw
from apps.ml_engine.services.persistent_memory import MemoryStore, _owner
from tests.test_everyday import NOW
from tests.test_persistent_memory import SyntheticEmbeddings

STATES = [{"entity_id": "light.hall", "state": "on", "attributes": {"friendly_name": "Hall light"}},
          {"entity_id": "light.desk", "state": "on", "attributes": {"friendly_name": "Desk light"}},
          {"entity_id": "scene.movie", "state": "unknown", "attributes": {"friendly_name": "Movie", "entity_id": ["light.hall", "light.desk"]}},
          {"entity_id": "lock.front", "state": "locked", "attributes": {"friendly_name": "Front lock"}}]


class Base(TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory(prefix="alfred-rules-synthetic-")))
        self.enterContext(override_settings(ALFRED_MEMORY_DIR=str(self.root / "vault")))
        self.enterContext(patch("apps.ml_engine.services.persistent_memory.OllamaEmbeddings", return_value=SyntheticEmbeddings()))
        self.enterContext(patch("apps.ml_engine.services.smart_actions.understand", return_value=None))
        self.enterContext(patch.object(home_control, "connection", return_value={"url": "http://192.168.1.20:8123", "token": "synthetic"}))
        self.calls = []
        self.enterContext(patch.object(home_control, "_call", side_effect=lambda saved, method, path, body=None: self.calls.append((path, body)) or STATES))
        users = get_user_model().objects
        self.owner, self.other = users.create_user("synthetic-rules"), users.create_user("synthetic-rules-other")
        self.client.force_login(self.owner)

    def post(self, path, data):
        with self.captureOnCommitCallbacks(execute=True):
            return self.client.post(f"/api/ai/{path}/", data, content_type="application/json")

    def ask(self, text):
        return self.post("actions/propose", {"text": text}).json()

    def switched(self):
        return [body["entity_id"] for path, body in self.calls if body]

    def log(self):
        return [entry["what"] for entry in activity_log.review(self.owner)["entries"]]


class RememberedYesTests(Base):
    def confirm(self, proposal, **extra):
        return self.post("actions/confirm", {**{key: proposal[key] for key in ("proposal_id", "action", "fields")}, "confirmed": True, **extra})

    def test_a_remembered_device_is_switched_at_once_and_only_that_device(self):
        card = self.ask("turn off the hall light")["proposal"]
        self.assertTrue(card["can_remember"])
        self.assertEqual(self.switched(), [])
        self.assertEqual(self.confirm(card, remember=True).status_code, 201)
        done = self.ask("turn on the hall light")
        self.assertEqual((done["proposal"], done["done"]["remembered"], self.switched()), (None, True, ["light.hall", "light.hall"]))
        self.assertIsNotNone(self.ask("turn off the desk light")["proposal"])
        self.assertEqual(standing_permissions.listing(self.other), [])
        rules = self.client.get("/api/ai/rules/").json()
        self.assertEqual([item["label"] for item in rules["remembered"]], ["Home: Hall light"])
        self.assertEqual(self.post("rules", {"forget": "home_switch:light.hall"}).json()["remembered"], [])
        self.assertIsNotNone(self.ask("turn off the hall light")["proposal"])

    def test_a_scene_switches_several_devices_so_it_always_asks(self):
        card = self.ask("start the movie scene")["proposal"]
        self.assertNotIn("can_remember", card)
        self.assertEqual(self.confirm(card, remember=True).status_code, 201)
        self.assertEqual(standing_permissions.listing(self.owner), [])
        standing_permissions._change(self.owner, lambda saved: saved.update({"home_switch:scene.movie": {"label": "saved by an older version", "since": ""}}))
        self.assertIsNotNone(self.ask("start the movie scene")["proposal"])

    def test_money_trips_and_routines_always_ask(self):
        card = self.ask("create a savings goal called Synthetic for 5000")["proposal"]
        self.assertNotIn("can_remember", card)
        self.assertEqual(self.confirm(card, remember=True).status_code, 201)
        self.assertEqual(standing_permissions.listing(self.owner), [])
        standing_permissions._change(self.owner, lambda saved: saved.update({name: {"label": "forged", "since": ""} for name in ("add_expense", "create_savings_goal", "save_routine")}))
        self.assertIsNotNone(self.ask("create a savings goal called Another for 5000")["proposal"])
        for action in ("add_expense", "create_savings_goal", "update_savings_goal", "plan_weekend", "draft_recruiter_reply", "save_routine"):
            self.assertIsNone(standing_permissions.key(action, {}))


class ActivityLogTests(Base):
    def test_what_was_done_is_logged_and_a_question_is_not(self):
        everyday.run(self.owner, "add synthetic milk to my shopping list", NOW)
        everyday.run(self.owner, "what's on my shopping list", NOW)
        self.assertEqual(self.log(), ["Added to your shopping list: synthetic milk."])
        self.assertEqual(activity_log.review(self.other)["count"], 0)
        everyday.run(self.owner, "add a synthetic water bill of 450 due 20 march", NOW)
        self.assertEqual(everyday.run(self.owner, "when is my synthetic water bill due", NOW) is None, False)
        everyday.run(self.owner, "paid the synthetic water bill", NOW)
        self.assertEqual(len(self.log()), 3)  # saved and marked paid, but not the question

    def test_a_log_that_cannot_be_written_never_holds_an_action_back(self):
        with patch.object(activity_log, "_digest", side_effect=OSError("synthetic")), self.assertLogs(activity_log.logger, "WARNING"):
            self.assertIn("synthetic milk", everyday.run(self.owner, "add synthetic milk to my shopping list", NOW))
        self.assertEqual(([row["text"] for row in listing_raw(self.owner).values()], self.log()), (["synthetic milk"], []))

    def test_a_changed_removed_or_cut_log_is_noticed(self):
        store, owner = MemoryStore(settings.ALFRED_MEMORY_DIR), _owner(self.owner)
        for number in range(1, 5):
            activity_log.add(self.owner, f"Synthetic {number}", "you asked")
        self.assertTrue(activity_log.review(self.owner)["intact"])
        with store._transaction() as db:
            rows = db.execute("SELECT number,record FROM activity_log WHERE owner=? ORDER BY number", (owner,)).fetchall()
            forged = store._cipher(db).encrypt(json.dumps([json.dumps({"at": "2027-01-01T00:00:00+00:00", "what": "forged", "how": "x"}), "0" * 64]).encode())
        attacks = {"changed": (2, "UPDATE activity_log SET record=? WHERE number=2", (forged,)), "removed": (2, "DELETE FROM activity_log WHERE number=2", ()),
                   "cut short": (4, "DELETE FROM activity_log WHERE number=4", ()), "emptied": (1, "DELETE FROM activity_log", ())}
        for name, (place, statement, values) in attacks.items():
            with self.subTest(name):
                with store._transaction() as db:
                    db.execute(statement, values)
                found = activity_log.review(self.owner)
                self.assertEqual((found["intact"], found["broken_at"]), (False, place))
                with store._transaction() as db:
                    db.execute("DELETE FROM activity_log")
                    db.executemany("INSERT INTO activity_log VALUES(?,?,?)", [(owner, number, record) for number, record in rows])
        self.assertTrue(activity_log.review(self.owner)["intact"])

    def test_remove_my_data_clears_it_with_the_reminders(self):
        everyday.run(self.owner, "add synthetic milk to my shopping list", NOW)
        self.assertEqual(self.client.post("/api/users/profile/clear-data/", {}, content_type="application/json").status_code, 200)
        self.assertEqual((listing_raw(self.owner), activity_log.review(self.owner)["count"], activity_log.review(self.owner)["intact"]), ({}, 0, True))


class RoutineTests(Base):
    TEXT = "When I say good night, turn off the hall light, set an alarm for 6:30 am and add milk and eggs to my shopping list"

    def save(self, text):
        card = self.ask(text)["proposal"]
        return card, self.post("actions/confirm", {"proposal_id": card["proposal_id"], "action": card["action"], "fields": card["fields"], "confirmed": True})

    def test_a_confirmed_routine_does_every_step_when_its_phrase_is_said(self):
        card, saved = self.save(self.TEXT)
        self.assertEqual(card["fields"], {"phrase": "good night", "steps": ["turn off the hall light", "set an alarm for 6:30 am", "add milk and eggs to my shopping list"]})
        self.assertNotIn("can_remember", card)
        self.assertEqual((saved.status_code, self.switched()), (201, []))
        said = self.ask("Good night, please!")["done"]["message"]
        for part in ("Turned off Hall light.", "Alarm set for 6:30 am", "milk, eggs"):
            self.assertIn(part, said)
        self.assertEqual((self.switched(), sorted(row["kind"] for row in listing_raw(self.owner).values())), (["light.hall"], ["alarm", "list", "list", "routine"]))
        self.assertIn("Routine saved: good night", self.log())
        self.assertIn("routine", {item["kind"] for item in listing(self.owner)["items"]})
        self.assertIsNone(routines.run(self.other, "good night", NOW))

    def test_a_step_that_fails_is_said_and_the_rest_still_runs(self):
        self.save(self.TEXT)
        with patch.object(home_control, "_states", side_effect=home_control.HomeError("Home Assistant is not answering on your home network.")):
            said = self.ask("good night")["done"]["message"]
        self.assertIn("Not done, turn off the hall light: Home Assistant is not answering", said)
        self.assertIn("Alarm set for 6:30 am", said)

    def test_only_harmless_steps_and_free_phrases_are_accepted(self):
        for text in ("When I say pay day, add 5000 to savings", "when I say bye, turn off the front lock", "when I say bye, set an alarm",
                     "when I say set a timer for 5 minutes, turn off the hall light", "when I say done, clear my shopping list"):
            with self.subTest(text=text), self.assertRaises(ActionError):
                propose(self.owner, text)
        self.assertIsNone(self.ask("good night").get("done"))


class NotesFolderTests(Base):
    def setUp(self):
        super().setUp()
        self.enterContext(patch.dict(os.environ, {"LOCALAPPDATA": str(self.root / "local"), "APPDATA": str(self.root / "roaming")}))  # Temp itself is in there
        self.notes = self.root / "notes"
        (self.notes / "home").mkdir(parents=True)
        (self.notes / ".hidden").mkdir()
        (self.notes / "home" / "Boiler.md").write_text("# Boiler\n\nServiced by a synthetic plumber in March. The pressure should stay near 1.5 bar.", encoding="utf-8")
        (self.notes / "Ideas.md").write_text("A short story about a lighthouse.", encoding="utf-8")
        (self.notes / ".hidden" / "Secret.md").write_text("boiler pressure hidden", encoding="utf-8")
        (self.notes / "photo.png").write_bytes(b"boiler pressure")
        self.learn = self.enterContext(patch.object(notes_folder, "_learn_soon"))  # no thread in tests

    def put(self, path, **extra):
        return self.client.put("/api/ai/notes-folder/", {"path": str(path)}, content_type="application/json", **extra)

    def test_notes_answer_what_they_are_about_and_are_never_changed(self):
        before = {path: path.read_bytes() for path in self.notes.rglob("*") if path.is_file()}
        self.assertEqual(self.put(self.notes).json()["notes"], 2)
        hits = notes_folder.for_chat(self.owner, "what do my notes say about the boiler?")
        self.assertEqual([hit["name"] for hit in hits], [os.path.join("home", "Boiler.md")])
        self.assertIn("1.5 bar", hits[0]["excerpt"])
        self.assertEqual(len(notes_folder.for_chat(self.owner, "what pressure should the boiler have?")), 1)
        for question in ("what is the capital of France?", "how does a boiler heat a large block of flats in winter?", "tell me a story"):
            with self.subTest(question=question):
                self.assertEqual(notes_folder.for_chat(self.owner, question), [])
        self.assertEqual(notes_folder.for_chat(self.other, "what do my notes say about the boiler?"), [])
        self.assertEqual({path: path.read_bytes() for path in self.notes.rglob("*") if path.is_file()}, before)
        (self.notes / "home" / "Boiler.md").unlink()
        self.assertEqual(notes_folder.for_chat(self.owner, "what do my notes say about the boiler?"), [])
        self.assertIsNone(self.put("").json()["path"])

    def test_ask_alfred_answers_from_a_note_on_this_pc_even_with_gemini_on(self):
        from apps.ml_engine.services import hybrid_intelligence
        self.put(self.notes)
        given = []
        class Local:
            model = "synthetic"
            def reason(self, payload, **options):
                given.append(payload)
                return "It should stay near 1.5 bar [document-1]."
        question = "what pressure should the boiler have?"
        with patch("apps.ml_engine.services.memory_reasoning.answers_by_itself", return_value=True), \
                patch("alfred_ai.services.public_http.request", side_effect=AssertionError("went online")):
            self.assertTrue(hybrid_intelligence._gemini_by_itself(MemoryStore(settings.ALFRED_MEMORY_DIR), self.other, question))
            answer = hybrid_intelligence.hybrid_answer(MemoryStore(settings.ALFRED_MEMORY_DIR), self.owner, question, local=Local())
        self.assertEqual(answer["provider"], "ollama")
        self.assertIn("1.5 bar", answer["answer"])
        self.assertIn("1.5 bar", next(source["data"]["text"] for source in given[0]["sources"] if source["ref"] == "document-1"))
        self.assertEqual(next(source["url"] for source in answer["sources"] if source["ref"] == "document-1"), "/settings/#notesFolder")

    def test_notes_are_found_by_meaning_once_read_and_words_work_without_the_model(self):
        from tests.test_document_meaning import FakeEmbeddings
        (self.notes / "Pets.md").write_text("The dog needs its vaccine in June.", encoding="utf-8")
        self.put(self.notes)
        fake, question = FakeEmbeddings(), "when are my animals due at the vet?"
        def learn(files, embedder):
            notes_folder._learning.acquire()
            notes_folder._learn(files, embedder)
        with patch.object(notes_folder, "_store", return_value=type("Store", (), {"embedder": fake})()), patch.object(notes_folder, "folder", return_value=str(self.notes)):
            self.assertEqual(notes_folder.for_chat(self.owner, question), [])
            self.learn.assert_called_once()
            self.learn.side_effect = learn
            notes_folder.for_chat(self.owner, question)
            self.assertEqual([hit["name"] for hit in notes_folder.for_chat(self.owner, question)], ["Pets.md"])
            calls = self.learn.call_count
            notes_folder.for_chat(self.owner, question)
            self.assertEqual(self.learn.call_count, calls)  # nothing changed, nothing read again
            (self.notes / "Pets.md").write_text("Nothing about them any more, only a boat.", encoding="utf-8")
            notes_folder.for_chat(self.owner, question)
            self.assertEqual(notes_folder.for_chat(self.owner, question), [])
            fake.down = True
            self.assertEqual(len(notes_folder.for_chat(self.owner, "what do my notes say about the boiler?")), 1)

    def test_only_an_ordinary_folder_chosen_on_this_pc_is_accepted(self):
        for path in ("C:\\", os.environ["SystemRoot"], str(Path.home()), "\\\\server\\share", "notes", str(self.root / "missing"), str(settings.BASE_DIR), str(self.root), settings.ALFRED_MEMORY_DIR):
            with self.subTest(path=path):
                self.assertEqual(self.put(path).status_code, 400)
        self.assertEqual(self.put(self.notes, REMOTE_ADDR="192.168.77.12").status_code, 403)
        self.assertIsNone(notes_folder.folder(self.owner))
