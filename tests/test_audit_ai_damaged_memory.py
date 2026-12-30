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
