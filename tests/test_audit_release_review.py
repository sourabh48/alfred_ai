"""Second look at the backup, phone, model and job fixes (independent review, 2026-12-31). Synthetic data only."""
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import time
from unittest.mock import patch

from django.conf import settings
from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.test import SimpleTestCase, TestCase, override_settings
from django.utils import timezone
import requests

from alfred_ai import native_tasks
from alfred_ai.services import backup_key, bounded_parser, job_lock, local_models, mobile_uploads, upload_limits, web_push
from scripts import verify_windows_installer
from scripts.exercise_materialized_cache_traffic import _offline_fixture_patches
from tests import test_mobile_devices
from tests.test_backup_key import FakeBucket, FakeDrive, PASS

LOCAL = {"default": {"BACKEND": "django.core.cache.backends.locmem.LocMemCache", "LOCATION": "release-review"}}


class FetchedKeyTests(TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory(prefix="alfred-key-review-")))
        self.enterContext(patch.dict(os.environ, {"ALFRED_DATA_DIR": str(self.root / "pc1")}))
        self.enterContext(patch.object(backup_key, "SCRYPT_N", 2 ** 10))
        self.drive, self.bucket = FakeDrive(), FakeBucket()
        self.enterContext(patch("alfred_ai.services.backup_key.public_http.request", side_effect=self.drive))
        backup_key.make(PASS, PASS)
        backup_key.upload("synthetic-access", "owner@example.invalid")
        backup_key.save_to_r2(self.bucket)

    def fetch(self):
        backup_key.fetch("synthetic-access", "owner@example.invalid")
        backup_key.fetch_from_r2(self.bucket)

    def test_fetching_where_the_key_is_leaves_the_saved_places_alone(self):
        before = backup_key.status()
        self.fetch()
        self.assertEqual(backup_key.status(), before)
        self.assertTrue(before["in_drive"] and before["saved_on"] and before["in_r2"])

    def test_a_copy_from_before_copies_named_their_key_can_be_opened_and_saved_again(self):
        old = {k: v for k, v in json.loads(self.bucket.body).items() if k != "key_id"}
        self.bucket.body = json.dumps(old).encode()
        self.drive.files = {name: self.bucket.body for name in self.drive.files}
        backup_key._write(backup_key._sealed_path(), self.bucket.body)
        backup_key._status_path().unlink()  # what an earlier fetch blanked
        backup_key.fetch("synthetic-access", "owner@example.invalid")
        backup_key.restore(PASS)
        self.assertTrue(backup_key.upload("synthetic-access", "owner@example.invalid")["in_drive"])
        backup_key.fetch_from_r2(self.bucket)
        self.assertTrue(backup_key.restore(PASS)["in_r2"])
        self.assertIn("key_id", json.loads(backup_key.save_to_r2(self.bucket) and self.bucket.body))

    def test_on_a_new_pc_an_opened_copy_counts_as_saved(self):
        with patch.dict(os.environ, {"ALFRED_DATA_DIR": str(self.root / "pc2")}):
            backup_key.fetch("synthetic-access", "owner@example.invalid")
            opened = backup_key.restore(PASS)
            self.assertTrue(opened["in_drive"] and opened["saved_on"])  # what the nightly backup asks for

    def test_a_copy_of_another_key_does_not_take_the_place_of_this_pc_s_copy(self):
        kept = backup_key._sealed_path().read_bytes()
        self.bucket.body = json.dumps(backup_key.seal(backup_key.Fernet.generate_key(), PASS)).encode()
        with self.assertRaisesRegex(backup_key.BackupKeyError, "another backup key"):
            backup_key.fetch_from_r2(self.bucket)
        self.assertEqual(backup_key._sealed_path().read_bytes(), kept)


class PriceRetryTests(SimpleTestCase):
    def setUp(self):
        self.enterContext(override_settings(CACHES=LOCAL))
        cache.clear()
        for name in native_tasks.DAILY_JOBS:
            cache.set(f"native:daily:{name}:success", time.time(), None)
        cache.delete("native:daily:fund-values:success")

    def test_the_large_history_file_is_loaded_once_and_the_prices_are_asked_ever_less_often(self):
        from apps.investments.services.portfolio_intelligence import portfolio_intelligence_service as service
        start, tried = time.time(), []

        def load(*, days, background):
            cache.set(f"investments:amfi:history:{days}:v4", {"series": [1]}, None)
        with patch("apps.investments.services.fund_prices.refresh_fund_values",
                   side_effect=lambda: tried.append(1) or {"checked": 1, "updated": 0, "without_fresh_price": 1}), \
                patch.object(service, "download_amfi_history_report", side_effect=load) as history, patch.object(native_tasks.time, "time") as clock:
            for name in native_tasks.DAILY_JOBS:
                if name != "fund-values":
                    cache.set(f"native:daily:{name}:success", start + 10 ** 7, None)
            for quarter in range(4 * 24 * 3):  # three days, a look every 15 minutes
                clock.return_value = start + quarter * 900
                native_tasks.native_daily_catch_up.call_local()
            self.assertEqual(history.call_count, 1)
            self.assertLessEqual(len(tried), 8)  # after 1, 2, 4, 8 and 16 hours, then once a day
            self.assertGreaterEqual(len(tried), 6)
        with patch("apps.investments.services.fund_prices.refresh_fund_values", return_value={"checked": 1, "updated": 1, "without_fresh_price": 0}), \
                patch.object(service, "download_amfi_history_report", side_effect=load) as history:
            native_tasks._run_daily("fund-values")
        history.assert_called_once()  # new prices: the history has a new day too
        self.assertIsNone(cache.get("native:daily:fund-values:tries"))


class CrashingFileTests(test_mobile_devices.PhoneCase):
    png, send = test_mobile_devices.MobileUploadTests.png, test_mobile_devices.MobileUploadTests.send

    def setUp(self):
        super().setUp()
        self.enterContext(override_settings(MEDIA_ROOT=self.root / "media", ALFRED_ABUSE_THROTTLE_DIR=str(self.root / "limits")))
        self.enterContext(_offline_fixture_patches())
        self.enterContext(patch("alfred_ai.services.mobile_uploads.scan", return_value="clean"))
        self.enterContext(patch("alfred_ai.services.mobile_uploads.OPEN_SECONDS", -1))  # each try comes after the kept parts were dropped
        _, started, secret, _, _ = self.pair()
        self.access = self.finish(started, secret)["access"]

    def later(self):
        """Ten minutes on: the short pause between two counted tries is over."""
        for key in [call.args[0] for call in self.added.call_args_list if str(call.args[0]).endswith(":pause")]:
            cache.delete(key)

    def test_a_file_that_always_stops_the_reader_is_refused_after_three_tries(self):
        self.added = self.enterContext(patch.object(mobile_uploads.cache, "add", side_effect=cache.add))
        with patch.object(bounded_parser, "run_bounded_parser", side_effect=upload_limits.UploadReaderStopped()):
            answers = [self.send(self.png(), name="photo.png") for _ in range(4)]  # at once, one after the other: counted once
            for _ in range(2):
                self.later()
                answers.append(self.send(self.png(), name="photo.png"))
        self.assertEqual([answer.status_code for answer in answers], [503] * 5 + [422])
        self.assertIn("three times", answers[-1].json()["detail"])
        self.assertEqual(self.send(self.png(), name="photo.png").json()["state"], "received")  # sent again by hand

    def test_trouble_that_is_not_the_file_s_never_refuses_it(self):
        self.added = self.enterContext(patch.object(mobile_uploads.cache, "add", side_effect=cache.add))
        with patch.object(bounded_parser, "run_bounded_parser", side_effect=OSError("synthetic: no memory")):
            for _ in range(5):
                self.later()
                self.assertEqual(self.send(self.png(), name="photo.png").status_code, 503)


class StandInModelTests(SimpleTestCase):
    def setUp(self):
        self.enterContext(override_settings(CACHES=LOCAL, ALFRED_MEMORY_OLLAMA_MODEL="alfred-main", ALFRED_QUICK_OLLAMA_MODEL="alfred-main:latest",
                                            ALFRED_TRAVEL_READING_MODEL="other:1b"))
        self.enterContext(patch.dict(os.environ, {"ALFRED_DATA_DIR": self.enterContext(TemporaryDirectory(prefix="alfred-model-review-"))}))
        self.enterContext(patch.object(local_models, "_stood_in", {}))
        cache.clear()

    def models(self):
        return settings.ALFRED_MEMORY_OLLAMA_MODEL, settings.ALFRED_QUICK_OLLAMA_MODEL

    def test_the_chosen_model_comes_back_when_it_is_listed_again(self):
        with patch.object(local_models, "installed", return_value=["qwen3.5:4b"]):
            self.assertEqual([local_models.replace_missing(), local_models.replace_missing()], [None, "qwen3.5:4b"])
            self.assertEqual(self.models(), ("qwen3.5:4b", "qwen3.5:4b"))
            self.assertIsNone(local_models.replace_missing())
        self.assertFalse(local_models.online_services.config_path().exists())  # the choice itself is never rewritten
        with patch.object(local_models, "installed", return_value=["alfred-main:latest", "qwen3.5:4b"]):
            self.assertIsNone(local_models.replace_missing())
        self.assertEqual(self.models(), ("alfred-main", "alfred-main:latest"))

    def test_the_other_process_follows_and_goes_back(self):
        cache.set(local_models.REPLACED, {"missing": "alfred-main", "now": "qwen3.5:4b"}, None)
        local_models.follow()
        self.assertEqual(self.models(), ("qwen3.5:4b", "qwen3.5:4b"))
        cache.delete(local_models.REPLACED)
        local_models.follow()
        self.assertEqual(self.models(), ("alfred-main", "alfred-main:latest"))

    @override_settings(ALFRED_TRAVEL_READING_MODEL="alfred-main")
    def test_a_new_main_model_also_reads_trips_when_theirs_is_missing(self):
        with patch.object(local_models, "installed", return_value=["qwen3.5:4b"]):
            local_models.replace_missing(), local_models.replace_missing()
            local_models.choose({"ALFRED_MEMORY_OLLAMA_MODEL": "qwen3.5:4b"})
            local_models.follow()
        self.assertEqual((*self.models(), settings.ALFRED_TRAVEL_READING_MODEL), ("qwen3.5:4b",) * 3)

    def test_a_choice_made_meanwhile_stays(self):
        with patch.object(local_models, "installed", return_value=["other:1b", "qwen3.5:4b"]):
            local_models.replace_missing(), local_models.replace_missing()
            local_models.choose({"ALFRED_MEMORY_OLLAMA_MODEL": "qwen3.5:4b", "ALFRED_QUICK_OLLAMA_MODEL": "qwen3.5:4b"})
            local_models.follow()
            self.assertIsNone(local_models.replace_missing())
        with patch.object(local_models, "installed", return_value=["alfred-main:latest", "qwen3.5:4b"]):
            local_models.replace_missing()
        self.assertEqual(self.models(), ("qwen3.5:4b", "qwen3.5:4b"))


class JobAfterRestartTests(SimpleTestCase):
    def test_a_new_worker_with_the_dead_one_s_number_takes_the_job_over(self):
        self.enterContext(override_settings(CACHES=LOCAL))
        cache.clear()
        began = job_lock.process_started(os.getpid()) or time.time()
        cache.set("job", os.getpid(), 3600)
        cache.set(f"job:since:{os.getpid()}", began - 3600, 3600)  # taken before this process existed
        with patch.object(job_lock, "process_started", return_value=began):
            self.assertTrue(job_lock.take_job("job", 3600))
            self.assertFalse(job_lock.take_job("job", 3600))  # now it really is this process


class UnsentPushTests(TestCase):
    def setUp(self):
        self.enterContext(patch.dict(os.environ, {"ALFRED_DATA_DIR": self.enterContext(TemporaryDirectory(prefix="alfred-push-review-"))}))
        self.people = [get_user_model().objects.create_user(f"push-review-{n}", password="synthetic-pass-123") for n in range(2)]
        for person in self.people:
            web_push._write(web_push._person_path(person), {"devices": [{"id": "d1", "endpoint": "https://fcm.googleapis.com/synthetic", "name": "Phone"}],
                                                            "hour": timezone.localtime().hour, "held": [["Held one", "a", "/", ""], ["Held two", "b", "/", ""]]})
        self.enterContext(patch("alfred_ai.services.briefing.build", return_value=[{"text": "x"}]))
        self.enterContext(patch("alfred_ai.services.briefing.as_text", return_value="Synthetic step"))

    def held(self, person):
        return [item[0] for item in web_push._person(person)["held"]]

    def test_what_could_not_be_sent_waits_and_the_next_person_gets_theirs(self):
        first, sent = self.people[0], []

        def send(user, title, *_, **__):
            if user == first and title != "Held one":
                raise web_push.PushError("synthetic: settings busy")
            sent.append((user, title))
            return 1
        with patch.object(web_push, "send", side_effect=send):
            self.assertEqual(web_push.push_due(), 4)
        self.assertEqual([title for user, title in sent if user == self.people[1]][:2], ["Held one", "Held two"])
        waiting = self.held(first)
        self.assertEqual((waiting[0], len(waiting)), ("Held two", 2))
        self.assertIn("briefing", waiting[1])
        with patch.object(web_push, "send", return_value=1):
            self.assertEqual(web_push.push_due(), 2)  # both, once; the briefing is not made again
            self.assertEqual(web_push.push_due(), 0)

    def test_a_long_message_in_an_indian_script_fits(self):
        from tests.test_web_push import device
        web_push.subscribe(self.people[0], device()[1])
        web_push.remove(self.people[0], device_id="d1")
        with patch("alfred_ai.services.public_http.request") as request:
            request.return_value.status = 201
            self.assertEqual(web_push.send(self.people[0], "ALFRED", "नमस्ते " * 500, urgent=True), 1)


class InstallerProofTests(SimpleTestCase):
    def test_the_session_reaches_a_page_on_localhost(self):
        """With sign-in keys in the build, 127.0.0.1 is sent on to localhost, where a cookie of the other name is unknown."""
        session = requests.Session()
        verify_windows_installer.sign_in(session, "synthetic")
        asked = session.prepare_request(requests.Request("GET", "http://localhost:8090/settings/"))
        self.assertEqual(asked.headers.get("Cookie"), "sessionid=synthetic")

    def test_a_page_that_was_sent_to_sign_in_is_no_proof(self):
        answer = requests.Response()
        answer.status_code, answer.url = 200, "http://localhost:8090/login/?next=/settings/"
        with self.assertRaises(AssertionError):
            verify_windows_installer.opened(answer, "/settings/")
        answer.url = "http://localhost:8090/settings/"
        verify_windows_installer.opened(answer, "/settings/")
