"""REL-05: trouble with the chat memory file never stops ALFRED, and the damaged file is kept and named."""
from contextlib import closing
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
from unittest import skipUnless
from unittest.mock import patch
import os

from django.contrib.auth import get_user_model
from django.core.management import CommandError, call_command
from django.test import TestCase, override_settings

from apps.ml_engine.services.persistent_memory import MemoryStore, damaged_files, set_aside_damaged


@skipUnless(os.name == "nt", "The private memory vault requires Windows key protection")
class DamagedMemoryTests(TestCase):
    def setUp(self):
        self.folder = Path(self.enterContext(TemporaryDirectory(prefix="alfred-damaged-synthetic-")))
        self.enterContext(override_settings(ALFRED_MEMORY_DIR=str(self.folder)))
        self.file = self.folder / "verified.sqlite3"
        MemoryStore(self.folder)

    def test_a_damaged_file_is_kept_aside_and_a_new_one_starts(self):
        damaged = b"made-up damage " * 500
        self.file.write_bytes(damaged)
        call_command("prune_private_memory", verbosity=0)
        (kept, _), = damaged_files(self.folder)
        self.assertEqual(kept.read_bytes(), damaged)
        self.assertFalse(self.file.exists())
        self.assertEqual(MemoryStore(self.folder).expire_all(), 0)

        owner = get_user_model().objects.create_user(username="synthetic-damaged-owner")
        self.client.force_login(owner)
        self.assertContains(self.client.get("/settings/diagnostics/"), kept.name)
        from alfred_ai.views import _attention_items
        self.assertIn("memory:damaged", [item["key"] for item in _attention_items(owner, [])])

    def test_a_busy_file_is_left_where_it_is(self):
        with closing(sqlite3.connect(self.file)) as other:
            other.execute("BEGIN EXCLUSIVE")
            busy = sqlite3.connect
            with patch("sqlite3.connect", side_effect=lambda *args, **options: busy(*args, **options | {"timeout": 0.01})):
                with self.assertRaises(CommandError):
                    call_command("prune_private_memory", verbosity=0)
                self.assertIsNone(set_aside_damaged(self.folder))
            other.rollback()
        self.assertTrue(self.file.exists())
        self.assertEqual(damaged_files(self.folder), [])

    def _aside(self, *people):
        """A set-aside file with one memory of each person, as SQLite would still read most of a damaged file."""
        from tests.test_persistent_memory import SyntheticEmbeddings
        store = MemoryStore(self.folder, embedder=SyntheticEmbeddings())
        for person in people:
            store.save_verified(person, {"statement": "Synthetic hill walk"}, {"source": "Synthetic"}, verified=True)
        aside = self.folder / "verified.damaged-20261230-101010.sqlite3"
        self.file.rename(aside)
        return aside

    def _owners(self, path):
        with closing(sqlite3.connect(path)) as db:
            tables = [name for name, in db.execute("SELECT name FROM sqlite_master WHERE type='table' AND name!='events'").fetchall()]
            return {owner for table in tables if "owner" in [column[1] for column in db.execute(f"PRAGMA table_info({table})")]
                    for owner, in db.execute(f"SELECT owner FROM {table}")}

    def test_remove_my_data_and_deleting_an_account_reach_the_file_kept_aside(self):
        from apps.ml_engine.services.persistent_memory import _owner
        from apps.users.services import clear_user_fed_data
        first, second, third = (get_user_model().objects.create_user(username=f"synthetic-aside-{n}") for n in (1, 2, 3))
        aside, ids = self._aside(first, second, third), [_owner(person) for person in (first, second, third)]
        self.assertEqual(self._owners(aside), set(ids))
        self.assertEqual(clear_user_fed_data(first)["damaged_files_not_read"], [])
        self.assertEqual(self._owners(aside), {ids[1], ids[2]})  # the others keep theirs
        second.delete()
        self.assertEqual(self._owners(aside), {ids[2]})

    def test_a_file_that_cannot_be_read_is_kept_and_named(self):
        owner = get_user_model().objects.create_user(username="synthetic-aside-owner")
        aside = self.folder / "verified.damaged-20261230-101010.sqlite3"
        aside.write_bytes(b"made-up damage " * 500)
        self.client.force_login(owner)
        reply = self.client.post("/api/users/profile/clear-data/").json()
        self.assertTrue(aside.exists())
        self.assertIn(aside.name, reply["detail"])
        self.assertIn("could not be read", reply["detail"])
