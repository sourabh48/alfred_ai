"""Remove My Data leaves nothing behind: every table, the private vault and every file kept for the person. Synthetic only."""
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from django.conf import settings
from django.contrib.auth import get_user_model
from django.test import TestCase, override_settings

from alfred_ai.services import agent_link, google_sync, mailbox, mobile_uploads, web_push, whatsapp_import
from alfred_ai.services.upload_privacy import stored_file_names
from apps.career.services import career_mail
from apps.ml_engine.services import activity_log, chat_reminders, household, skills
from apps.ml_engine.services.persistent_memory import MemoryStore, _owner
from apps.ml_engine.services.research import own_index
from tests.synthetic_rows import owner_models, seed
from tests.test_persistent_memory import SyntheticEmbeddings

KEPT = {"EmailIdentity": "how the person signs in; the account itself stays"}  # any other table with a link to a person must be emptied
SYNC_ONLY = {"owner", "enabled", "revision", "identity", "ack", "pending", "failures", "retry_at", "conflict", "learning_revision", "knowledge_hub"}


class CompleteResetTests(TestCase):
    def setUp(self):
        root = Path(self.enterContext(TemporaryDirectory(prefix="alfred-reset-synthetic-")))
        self.media = root / "media"
        self.enterContext(override_settings(ALFRED_MEMORY_DIR=str(root / "vault"), MEDIA_ROOT=str(self.media)))
        self.enterContext(patch("apps.ml_engine.services.persistent_memory.OllamaEmbeddings", return_value=SyntheticEmbeddings()))
        self.enterContext(patch.dict("os.environ", {"ALFRED_DATA_DIR": str(root)}))
        self.enterContext(patch("alfred_ai.services.public_http.request", side_effect=AssertionError("no outside service")))
        users = get_user_model().objects
        self.owner, self.other = users.create_user("synthetic-reset-owner"), users.create_user("synthetic-reset-other")
        for number, user in ((71, self.owner), (72, self.other)):
            seed(user, number)
            self.fill(user)

    def fill(self, user):
        with chat_reminders.editing(user) as items:
            items["synthetic"] = {"kind": "list", "text": "Synthetic"}
        with household.editing(user) as data:
            for part in household.PARTS:
                data[part] = {"synthetic": "Synthetic"}
        activity_log.add(user, "Synthetic", "test")
        store = MemoryStore(settings.ALFRED_MEMORY_DIR)
        with store._transaction() as db:
            state = store._sync_state(db, _owner(user))
            for key in ("investment_value_alerts", "investment_record_review", "noticed_facts", "notes_folder", "remembered_actions"):
                state[key] = {"revision": 1, "text": "Synthetic"}
            store._write_sync_state(db, _owner(user), state)
        whatsapp_import._write(whatsapp_import._folder(user) / "0123456789abcdef.json", {"title": "Synthetic", "messages": [], "imported": []})
        mobile_uploads._save_rules(user, {"synthetic": 3})
        own_index.add(user.pk, "https://example.test/")
        skills.save(user, {"name": "Synthetic", "description": "Synthetic", "scope": next(iter(skills.SCOPES)), "text": "Always answer in short synthetic sentences."})
        mailbox._change(user, lambda _: {"microsoft": {"email": "synthetic@example.test", "log": [{"subject": "Synthetic"}]}})
        career_mail._store(user, {"email": "synthetic@example.test", "provider": "microsoft"})
        google_sync._store(user, {"email": "synthetic@example.test"})
        web_push._write(web_push._person_path(user), {"held": [["Synthetic", "Synthetic", "/", ""]], "hour": 7})
        agent_link.new_token(user)

    def files(self, user):
        return [len(whatsapp_import.chats(user)), len(mobile_uploads._saved_rules(user)), len(own_index.sites(user.pk)), len(skills.listed(user)),
                len(mailbox._load(user)), len(career_mail._load(user)), len(google_sync._load(user) or ()), len(web_push._person(user)["held"]), agent_link.count(user)]

    def vault(self, user):
        store = MemoryStore(settings.ALFRED_MEMORY_DIR)
        with store._transaction() as db:
            return set(store._sync_state(db, _owner(user))) - SYNC_ONLY, db.execute("SELECT count(*) FROM activity_log WHERE owner=?", (_owner(user),)).fetchone()[0]

    def tables(self, user):
        return {model.__name__ for model, path in owner_models().items() if model.objects.filter(**{path: user}).exists()}

    def test_every_table_the_vault_and_every_file_is_emptied_for_this_person_only(self):
        before = self.vault(self.other)
        self.client.force_login(self.owner)
        self.assertEqual(self.client.post("/api/users/profile/clear-data/", {}, content_type="application/json").status_code, 200)
        self.assertEqual(self.tables(self.owner), set(KEPT))
        self.assertEqual(self.vault(self.owner), (set(), 0))
        self.assertEqual(self.files(self.owner), [0] * 9)
        self.assertEqual(web_push._person(self.owner)["hour"], 7)  # a setting of the device, not something put into ALFRED
        self.assertEqual({path.relative_to(self.media).as_posix() for path in self.media.rglob("*") if path.is_file()}, stored_file_names(self.other.pk))
        self.assertEqual(self.tables(self.other), {model.__name__ for model in owner_models()})
        self.assertEqual(self.vault(self.other), before)
        self.assertNotIn(0, self.files(self.other))

    def test_deleting_an_account_takes_its_files_and_vault_too(self):
        gone = get_user_model().objects.get(pk=self.owner.pk)
        with self.captureOnCommitCallbacks(execute=True):
            get_user_model().objects.get(pk=self.owner.pk).delete()
        self.assertEqual((self.vault(gone), self.files(gone)), ((set(), 0), [0] * 9))
        self.assertEqual({path.relative_to(self.media).as_posix() for path in self.media.rglob("*") if path.is_file()}, stored_file_names(self.other.pk))
        self.assertNotIn(0, self.files(self.other))
