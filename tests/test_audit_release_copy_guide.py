"""Audit 2026-12-30, REL-06 and REL-08: the steps in docs/BACKUP_AND_RESTORE.md must work with the code. Synthetic folders only."""
from contextlib import closing
import os
from pathlib import Path
import shutil
import sqlite3
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import alfred_native
from alfred_private_storage import PrivateStorageUnavailable, private_directory, refuse_loosened

GUIDE = (Path(__file__).resolve().parents[1] / "docs" / "BACKUP_AND_RESTORE.md").read_text(encoding="utf-8")


@unittest.skipUnless(os.name == "nt", "Windows permissions")
class CopyGuideTests(unittest.TestCase):
    def setUp(self):
        folder = TemporaryDirectory(prefix="alfred-copy-guide-")
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.copy = self.root / "plain copy"
        (self.copy / "artifacts" / "private-memory-v2" / "user-1").mkdir(parents=True)
        (self.copy / "artifacts" / "private-memory-v2" / "user-1" / "vault.sqlite3").write_bytes(b"synthetic")
        with closing(sqlite3.connect(self.copy / "db.sqlite3")) as db:
            db.execute("CREATE TABLE ledger (amount TEXT)")

    def test_a_folder_made_in_file_explorer_is_refused_and_one_alfred_made_takes_the_copy(self):
        with self.assertRaises(PrivateStorageUnavailable):
            private_directory(self.copy)
        made = self.root / "new data"
        self.assertIsNone(alfred_native.running_state(made))  # "ALFRED.exe status --data-dir": the first step of the guide
        shutil.copytree(self.copy, made, dirs_exist_ok=True)
        for name in ("", "artifacts", "artifacts/private-memory-v2", "artifacts/private-memory-v2/user-1", "artifacts/native"):
            private_directory(made / name)
        refuse_loosened([made / "db.sqlite3", made / "artifacts/private-memory-v2/user-1/vault.sqlite3"])
        alfred_native.check_database(made)

    def test_a_restored_folder_stays_private_when_it_takes_the_normal_name(self):
        restored = private_directory(self.root / "ALFRED-restored")
        (restored / "db.sqlite3").write_bytes(b"synthetic")
        restored.rename(self.root / "ALFRED")
        private_directory(self.root / "ALFRED")
        refuse_loosened([self.root / "ALFRED" / "db.sqlite3"])

    def test_the_guide_and_the_start_message_name_the_swap(self):
        restore = GUIDE.split("### Restore on a new PC after a loss", 1)[1].split("\n### ", 1)[0]
        for words in ("ALFRED-before-restore", "Move-Item", "fetch the\n   locked copy once more"):
            self.assertIn(words, restore)
        for words in ("db.sqlite3-wal", "db.sqlite3-shm"):
            self.assertIn(words, GUIDE.split("### The copy made before an update", 1)[1].split("\n### ", 1)[0])
        data = self.root / "data"
        nightly = self.root / "data-backups" / "nightly" / "20260102T000000Z"
        nightly.mkdir(parents=True)
        (nightly / "local-restore.json").write_text("{}")
        (data / "artifacts" / "backup-key").mkdir(parents=True)
        (data / "artifacts" / "backup-key" / "backup.key").write_text("synthetic")
        with patch.object(alfred_native, "FROZEN", True):
            self.assertIn("the ALFRED shortcut opens the old folder", alfred_native.restore_help(data, data / "db.sqlite3", "Synthetic."))
