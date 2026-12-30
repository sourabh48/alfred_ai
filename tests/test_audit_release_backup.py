"""Audit 2026-12-30, REL-09, REL-11 and REL-12: how the nightly backup behaves on a bad line and without cloud storage.
Synthetic folders and a stand-in cloud only."""
from contextlib import closing
import json
import sqlite3
from unittest.mock import patch

from django.core.cache import cache
from django.test import SimpleTestCase

from alfred_ai.services import auto_backup, backup_key
from alfred_ai.services.public_http import PublicHTTPError
from apps.ml_engine.services.memory_sync import SyncUnavailable
from scripts import cloud_backup
from scripts import release_recovery as recovery
from tests.test_auto_backup import PASS, Clock, R2Setup


class BadLineTests(R2Setup):
    def setUp(self):
        super().setUp()
        cache.clear()
        self.enterContext(patch.object(auto_backup, "datetime", Clock()))

    def ready(self):
        backup_key.make(PASS, PASS)
        backup_key.save_to_r2(self.client)

    def offline(self):
        return patch("apps.ml_engine.services.memory_r2.request", side_effect=PublicHTTPError("network_error"))

    def here(self):
        return [folder.name for folder in auto_backup._finished()]

    def test_sixty_nights_without_internet_use_no_try_and_keep_the_newest_two_here(self):
        self.ready()
        with self.offline(), patch.object(cloud_backup, "create", side_effect=self.quick):
            for _ in range(60):
                with self.assertRaises(SyncUnavailable):
                    auto_backup.run(self.client)
        self.assertEqual((auto_backup.status().get("tries") or {}).get("count", 0), 0)
        self.assertEqual(len(self.here()), 2)
        self.assertIn("kept on this PC", auto_backup.status()["error"])
        self.assertEqual(auto_backup.run(self.client)["status"], "saved")
        self.assertEqual((auto_backup.status()["tries"]["count"], len(self.here())), (1, 1))

    @staticmethod
    def quick(runtime, destination, key_file, *, live):
        (destination / "independent-local-restore").mkdir(parents=True)
        (destination / "local-restore.json").write_text("{}")
        (destination / "backup.json").write_text(json.dumps({"archive_sha256": "0" * 64, "archive_bytes": 10}))

    def test_an_archive_that_did_not_reach_the_cloud_is_sent_again_and_opens(self):
        self.ready()
        now = auto_backup.datetime.now()
        with patch.object(auto_backup.datetime, "now", return_value=now), self.offline(), self.assertRaises(SyncUnavailable):
            auto_backup.run(self.client)
        kept, = self.here()
        with patch.object(auto_backup.datetime, "now", return_value=now + auto_backup.timedelta(hours=1)), \
                patch.object(cloud_backup, "create", side_effect=AssertionError("a second archive is not made")):
            self.assertEqual(auto_backup.run(self.client)["status"], "saved")
        recovery.restore(auto_backup.nightly_folder() / kept, backup_key.key_path(), self.root / "drill")
        with closing(sqlite3.connect(self.root / "drill/db.sqlite3")) as db:
            self.assertEqual(db.execute("SELECT owner, amount FROM ledger ORDER BY id").fetchall(), [("alice", 123.45), ("bob", 67.89)])

    def test_without_cloud_storage_the_backup_is_kept_on_this_pc_and_says_so(self):
        self.assertEqual(auto_backup.run(None), {"status": "not_set_up"})
        self.assertEqual(self.here(), [])  # no key yet, so nothing can be encrypted
        backup_key.make(PASS, PASS)
        self.assertEqual(auto_backup.run(None), {"status": "not_set_up"})
        self.assertEqual(len(self.here()), 1)
        self.assertIn("only on this PC", backup_key.status()["auto"]["error"])
        self.assertTrue(backup_key.status()["auto"]["last_local"])
        self.assertEqual([key for key in self.wire.objects if key.startswith(cloud_backup.PREFIX)], [])


class SlowLineTests(SimpleTestCase):
    def test_a_part_gets_the_time_a_slow_line_needs(self):
        """8 MiB is 67.1 million bits: at 0.5 Mbit/s that is 134 seconds, and the limit was 20."""
        limit = cloud_backup.slow()
        self.assertGreaterEqual(limit["max_seconds"], 8 * 1024 * 1024 * 8 / 500_000)
        with patch("apps.ml_engine.services.memory_r2.request") as request:
            from apps.ml_engine.services.memory_r2 import R2Bucket
            from tests.test_memory_r2 import PROFILE
            R2Bucket(PROFILE)._send("PUT", "synthetic", data=b"x", **limit)
        self.assertEqual(request.call_args.kwargs["max_seconds"], limit["max_seconds"])


class MonthlyLimitWordsTests(SimpleTestCase):
    def test_home_names_a_backup_that_waits_for_next_month(self):
        from alfred_ai import views
        rows = [{"key": "cloud-backup", "label": "Encrypted backup", "state": "waiting"}, {"key": "task-bots", "label": "Hourly checks", "state": "active"}]
        with patch.object(views, "automation_rows", return_value=rows):
            said = views._job_words()
        self.assertTrue(said["problem"])
        self.assertIn("next month", said["text"])
