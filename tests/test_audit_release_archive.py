"""Audit 2026-12-30, REL-03 and REL-10: what the encrypted archive holds. Synthetic folders only."""
import os
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from cryptography.fernet import Fernet

from scripts import release_recovery as recovery
from tests.test_auto_backup import R2Setup

# Folders features keep their data in today, and one no feature uses yet.
KEPT = ("whatsapp-chats", "mobile-uploads", "mobile-devices", "google-library", "google-sync", "mailbox", "career-mail", "web-push",
        "whatsapp", "local-tls", "research-index", "trip-clean-up-backup", "personal-keys", "private-memory-v2", "made-up-new-feature")


class ArchiveContentsTests(R2Setup):
    def setUp(self):
        super().setUp()
        self.key = self.root / "portable.key"
        self.key.write_bytes(Fernet.generate_key())

    def put(self, name, content="synthetic"):
        path = self.runtime / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content)
        return path

    def restored(self, **kwargs):
        recovery.create(self.runtime, self.root / "backup", self.key, "synthetic-contents", "a" * 40, "b" * 40, live=True, **kwargs)
        recovery.restore(self.root / "backup", self.key, self.root / "restored")
        return self.root / "restored"

    def test_every_feature_folder_is_restored_and_only_named_ones_are_left_out(self):
        for name in KEPT:
            self.put(f"artifacts/{name}/user-1/file.json", f"synthetic {name}")
        self.put("imports/h1b/synthetic.csv")
        self.put("ml_models/alfred/registry.json")
        self.put("artifacts/backup-key/auto-backup.json", '{"history": []}')
        left_out = [self.put(name) for name in (
            "artifacts/backup-key/backup.key", "artifacts/backup-key/sealed.json", "artifacts/alfred-link/state.json", "artifacts/native/server.log",
            "artifacts/brain-training/chats.jsonl", "ml_models/speech/voice.onnx", "ml_models/brain-base/model.safetensors", "artifacts/mailbox/x.lock")]
        restored = self.restored()
        for name in KEPT:
            self.assertEqual((restored / f"artifacts/{name}/user-1/file.json").read_text(), f"synthetic {name}")
        for name in ("imports/h1b/synthetic.csv", "ml_models/alfred/registry.json", "artifacts/backup-key/auto-backup.json",
                     "artifacts/native/jobs.sqlite3", "db.sqlite3", "config/local.env", "media/synthetic.txt"):
            self.assertTrue((restored / name).is_file(), name)
        for path in left_out:
            self.assertFalse((restored / path.relative_to(self.runtime)).exists(), path.name)

    def test_a_small_file_the_app_writes_or_removes_meanwhile_does_not_fail_the_backup(self):
        log, gone = self.put("artifacts/mobile-devices/audit.jsonl", "one\n"), self.put("artifacts/mobile-uploads/user-1/scan/incoming.pdf")
        real = recovery.shutil.copyfile
        written = []

        def copy(source, target, **kwargs):
            if Path(source) == gone:
                gone.unlink()
            done = real(source, target, **kwargs)
            if Path(source) == log and not written:
                written.append(1)
                log.write_text("one\ntwo\n")
            return done
        with patch.object(recovery.shutil, "copyfile", copy), patch.object(recovery.time, "sleep"):
            restored = self.restored()
        self.assertEqual((restored / "artifacts/mobile-devices/audit.jsonl").read_text(), "one\ntwo\n")
        self.assertFalse((restored / "artifacts/mobile-uploads/user-1/scan/incoming.pdf").exists())

    def test_the_archive_is_no_larger_than_what_it_holds(self):
        """Encryption writes 4 letters for 3 bytes, so 3 MiB of photos took 4 MiB: two archives of 3.5 GB did not fit in 9 GB."""
        (self.runtime / "media/photo.jpg").write_bytes(os.urandom(3 * 1024 * 1024))
        recovery.create(self.runtime, self.root / "backup", self.key, "synthetic-size", "a" * 40, "b" * 40, live=True)
        self.assertLess((self.root / "backup/recovery.zip").stat().st_size, 3.3 * 1024 * 1024)

    def test_a_nearly_full_disk_is_refused_before_anything_is_written(self):
        with patch.object(recovery.shutil, "disk_usage", return_value=SimpleNamespace(free=1024)), \
                self.assertRaisesRegex(recovery.release.GateError, "not_enough_disk_space"):
            recovery.create(self.runtime, self.root / "backup", self.key, "synthetic-full", "a" * 40, "b" * 40, live=True)
        self.assertFalse((self.root / "backup").exists())
