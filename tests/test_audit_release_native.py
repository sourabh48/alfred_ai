"""Audit 2026-12-30: starting, updating, stopping and background work of the Windows app, on throw-away folders. No installed
ALFRED, registry entry or scheduled task is touched."""
from contextlib import closing
import json
import logging
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
from tempfile import TemporaryDirectory
import time
import unittest
from unittest.mock import Mock, patch

from django.conf import settings
from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.test import SimpleTestCase, TestCase, override_settings

import alfred_native
from alfred_ai import native_tasks
from alfred_ai.services import alfred_link, job_lock, local_models, mobile_chat, ocr_process, ollama_keeper
from alfred_ai.services.bounded_parser import windows_job
from alfred_private_storage import PrivateStorageUnavailable
from scripts import release_validation, verify_windows_installer
from tests import test_native_runtime

LOCAL = {"default": {"BACKEND": "django.core.cache.backends.locmem.LocMemCache", "LOCATION": "audit-release-native"}}
LOCKED = sqlite3.OperationalError("database is locked")


class Folder(SimpleTestCase):
    def setUp(self):
        self.data = Path(self.enterContext(TemporaryDirectory(prefix="alfred-native-audit-"))).resolve()  # a GitHub runner names its own folder in the short form
        self.native = alfred_native.runtime_directory(self.data)


class PriceJobTests(SimpleTestCase):
    """DATA-11: a PC asleep at the two fund hours kept old values until the next evening."""
    def setUp(self):
        self.enterContext(override_settings(CACHES=LOCAL))
        cache.clear()

    def test_missed_price_and_evidence_jobs_are_caught_up_first(self):
        self.assertEqual(list(native_tasks.DAILY_JOBS)[:3], ["fund-values", "crypto-values", "intelligence-refresh"])

    def test_a_source_that_did_not_answer_is_asked_again(self):
        for result, done in (({"checked": 2, "updated": 0, "without_fresh_price": 2}, False), ({"checked": 2, "updated": 0, "without_fresh_price": 1}, True),
                             ({"checked": 0, "updated": 0, "without_fresh_price": 0}, True)):
            cache.clear()
            with self.subTest(result=result), patch("apps.investments.services.crypto_prices.refresh_crypto_values", return_value=result):
                native_tasks.native_crypto_value_refresh.call_local()
                self.assertEqual(cache.get("native:daily:crypto-values:success") is not None, done)


class StartTests(Folder):
    def test_pages_of_another_build_replace_newer_files(self):
        """REL-13. Django keeps a collected file that is newer than the program's own."""
        source, target = self.data / "program", self.native / "static"
        (source / "static").mkdir(parents=True)
        (source / "static" / "app.js").write_text("old version")
        os.utime(source / "static" / "app.js", (1_700_000_000, 1_700_000_000))
        target.mkdir()
        (target / "app.js").write_text("newer version")
        (source / "build-provenance.json").write_text('{"commit": "older"}')
        with patch.object(alfred_native, "FROZEN", True), patch.object(alfred_native.sys, "executable", str(source / "ALFRED.exe")), \
                override_settings(STATICFILES_DIRS=[source / "static"], STATIC_ROOT=target, STORAGES={
                    **settings.STORAGES, "staticfiles": {"BACKEND": "django.contrib.staticfiles.storage.StaticFilesStorage"}}):
            alfred_native.collect_pages(self.data)
            self.assertEqual((target / "app.js").read_text(), "old version")
            (target / "app.js").write_text("untouched")
            alfred_native.collect_pages(self.data)  # the same build again copies nothing
            self.assertEqual((target / "app.js").read_text(), "untouched")

    def test_a_failed_update_names_the_copy_and_the_way_back(self):
        """REL-14."""
        copies = self.native / "before-upgrade"
        copies.mkdir()
        with patch("django.core.management.call_command", side_effect=RuntimeError("synthetic")):
            with self.assertRaisesRegex(RuntimeError, "synthetic"):
                alfred_native.upgrade(self.data)  # nothing was there to copy: the plain error
            kept = copies / "db-20260101T000000Z.pending.sqlite3"
            kept.write_text("synthetic")
            with self.assertRaises(alfred_native.StartRefused) as refused:
                alfred_native.upgrade(self.data)
        for words in (str(kept), "db.sqlite3-wal", "Install the older ALFRED"):
            self.assertIn(words, str(refused.exception))
        self.assertEqual(kept.read_text(), "synthetic")

    def test_a_busy_queue_does_not_stop_the_start(self):
        """REL-15."""
        with patch.object(alfred_native.time, "sleep"):
            self.assertEqual(alfred_native.queued(Mock(side_effect=[LOCKED, LOCKED, "queued"])), "queued")
            with patch.object(alfred_native.time, "monotonic", side_effect=[0, 61]), self.assertRaises(alfred_native.StartRefused):
                alfred_native.queued(Mock(side_effect=LOCKED))

    def test_a_damaged_job_list_is_named_and_the_records_are_not_blamed(self):
        jobs = self.native / "jobs.sqlite3"
        jobs.write_bytes(b"synthetic garbage" * 500)
        with closing(sqlite3.connect(self.data / "db.sqlite3")) as connection:
            connection.execute("CREATE TABLE ledger (amount TEXT)")
        with self.assertRaisesRegex(alfred_native.StartRefused, "Your records are in another file"):
            alfred_native.check_database(self.data)
        self.assertTrue(jobs.exists())
        jobs.unlink()
        alfred_native.check_database(self.data)

    def test_a_large_log_becomes_the_one_old_copy(self):
        log = self.native / "server.log"
        for text in ("first", "second"):
            log.write_text(text)
            self.assertEqual(alfred_native.fresh_log(log, 3), log)
        self.assertFalse(log.exists())
        self.assertEqual((self.native / "server.old.log").read_text(), "second")
        log.write_text("small")
        alfred_native.fresh_log(log)
        self.assertEqual(log.read_text(), "small")


class UpdateWaitsTests(TestCase):
    def test_an_update_waits_for_the_old_worker(self):
        data, connection, recorder, _ = test_native_runtime.UpgradeSafetyTests.upgrade_folder(self)
        recorder.record_unapplied("expenses", max(name for app, name in recorder.applied_migrations() if app == "expenses"))
        with alfred_native.InstanceLock(data, "worker.lock"), self.assertRaisesRegex(alfred_native.StartRefused, "finishing its last job"):
            alfred_native.before_upgrade(data, connection)
        alfred_native.before_upgrade(data, connection)
        self.assertEqual(len(list((data / "artifacts" / "native" / "before-upgrade").glob("*.pending.sqlite3"))), 1)


class StopTests(Folder):
    def test_a_folder_other_people_can_read_can_still_be_stopped(self):
        """REL-17: an update and the uninstaller ask ALFRED to stop first."""
        alfred_native.write_json(self.native / "runtime.json", {"status": "running", "instance": "synthetic"})
        with patch.object(alfred_native, "private_directory", side_effect=PrivateStorageUnavailable("synthetic")):
            self.assertEqual(alfred_native.stop(self.data), 0)
            with self.assertRaises(PrivateStorageUnavailable):  # starting still refuses it
                alfred_native.runtime_directory(self.data)
        self.assertEqual(alfred_native.read_state(self.data)["status"], "stopped")

    def test_released_locks_mean_stopped_although_a_full_disk_kept_the_old_status(self):
        alfred_native.write_json(self.native / "runtime.json", {"status": "running", "instance": "synthetic"})
        running = alfred_native.InstanceLock(self.data)
        running.__enter__()
        with patch.object(alfred_native.time, "sleep", side_effect=lambda _: running.__exit__()):
            self.assertEqual(alfred_native.stop(self.data), 0)

    def test_one_failing_shutdown_step_does_not_skip_the_others(self):
        """REL-18."""
        child, server = Mock(poll=Mock(return_value=None), pid=4242), Mock()
        server.run.side_effect = lambda: time.sleep(0.2)
        failing = Mock(side_effect=OSError("synthetic full disk"))
        logging.disable(logging.CRITICAL)
        self.addCleanup(logging.disable, logging.NOTSET)
        with patch.multiple(alfred_native, configure=Mock(), before_upgrade=Mock(), upgrade=Mock(), after_upgrade=Mock(), collect_pages=Mock(),
                            spawn=Mock(return_value=child), queued=Mock(), check_database=Mock(),
                            first_answer=Mock(side_effect=lambda *_: ({"probe_id": os.environ["ALFRED_NATIVE_INSTANCE"]}, child))), \
                patch("django.core.management.call_command"), patch("alfred_ai.services.native_web.create_native_server", return_value=server), \
                patch("alfred_ai.services.upload_limits.clear_abandoned_uploads"), patch("alfred_tray.start_tray", return_value=None), \
                patch("apps.ml_engine.services.alarm_clock.start"), patch("apps.ml_engine.services.alarm_clock.close", failing), \
                patch.object(alfred_link, "boot"), patch.object(alfred_link, "stop") as link, patch.dict(os.environ), \
                override_settings(ALFRED_LAN_ACCESS=False), self.assertRaisesRegex(RuntimeError, "web server stopped"):
            alfred_native.serve(self.data, 49127)
        failing.assert_called_once()
        link.assert_called_once()
        server.close.assert_called_once()
        child.wait.assert_called_once()
        self.assertEqual(len(list(self.native.glob("worker-stop-*"))), 1)
        self.assertEqual(alfred_native.read_state(self.data)["status"], "stopped")
        with alfred_native.InstanceLock(self.data):
            pass


class QueueTests(SimpleTestCase):
    def test_a_finished_job_is_acknowledged_after_a_short_lock(self):
        """REL-16: without it the job runs again after the next start."""
        from alfred_ai.durable_queue import DurableSqliteHuey
        with TemporaryDirectory(prefix="alfred-queue-audit-") as folder:
            queue = DurableSqliteHuey("audit", filename=str(Path(folder) / "jobs.sqlite3"))

            @queue.task()
            def work():
                return {"status": "completed"}
            work()
            task, real, tries = queue.dequeue(), queue.storage._finish, []

            def busy(*args, **kwargs):
                tries.append(1)
                if len(tries) < 3:
                    raise LOCKED
                return real(*args, **kwargs)
            with patch.object(queue.storage, "_finish", busy), patch("alfred_ai.durable_queue.time.sleep"):
                queue.execute(task)
            self.assertEqual(queue.storage.sql("SELECT COUNT(*) FROM native_claim", (), results=True)[0][0], 0)
            self.assertEqual(queue.storage.sql("SELECT outcome FROM native_history", (), results=True), [("complete",)])
            queue.storage.close()


@unittest.skipUnless(os.name == "nt", "Windows only")
class ProcessTests(SimpleTestCase):
    def setUp(self):
        self.enterContext(override_settings(CACHES=LOCAL))
        cache.clear()

    def test_a_process_number_given_to_another_program_does_not_hold_a_job(self):
        """REL-20 and DB-28. This process is alive but began long after the synthetic job was taken."""
        began = job_lock.process_started(os.getpid())
        self.assertLess(0, time.time() - began)
        other = os.getppid()  # alive as well, and not the one asking
        began = job_lock.process_started(other)
        cache.set("job", other, 3600)
        self.assertFalse(job_lock.take_job("job", 3600))  # no time on record: believed, as before
        cache.set(f"job:since:{other}", began + 1, 3600)
        self.assertFalse(job_lock.take_job("job", 3600))  # the same process took it after it began
        cache.set(f"job:since:{other}", began - 60, 3600)
        self.assertTrue(job_lock.take_job("job", 3600))
        self.assertFalse(job_lock.take_job("job", 3600))  # now this process has it

    def test_a_helper_ends_with_the_program_that_started_it(self):
        """REL-19: ALFRED is killed, not stopped."""
        code = ("import subprocess, sys; sys.path.insert(0, sys.argv[1]); from alfred_ai.services.bounded_parser import windows_job; "
                "child = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(120)']); "
                "job = windows_job(0x2000, process=int(child._handle)); print(child.pid, bool(job), flush=True); sys.stdin.readline()")
        parent = subprocess.Popen([sys.executable, "-c", code, str(Path(__file__).resolve().parents[1])], stdin=subprocess.PIPE,
                                  stdout=subprocess.PIPE, text=True, env={**os.environ, "ALFRED_TASK_BACKEND": "huey"})
        pid, made = parent.stdout.readline().split()
        self.assertEqual((made, alfred_native.parent_is_running(int(pid))), ("True", True))
        parent.kill()
        parent.communicate()
        for _ in range(50):
            if not alfred_native.parent_is_running(int(pid)):
                break
            time.sleep(0.1)
        self.assertFalse(alfred_native.parent_is_running(int(pid)))

    def test_the_link_helper_is_put_in_such_a_job(self):
        with TemporaryDirectory(prefix="alfred-link-audit-") as folder, \
                patch.dict(os.environ, {"ALFRED_DATA_DIR": folder, "ALFRED_LINK_COMMAND": json.dumps([sys.executable, "-c", "import time; time.sleep(60)"])}), \
                patch("alfred_ai.services.bounded_parser.windows_job", side_effect=windows_job) as job, patch.object(alfred_link, "STOP_SECONDS", 0):
            alfred_link.start(49128)
            try:
                job.assert_called_once_with(0x2000, process=int(alfred_link._run["process"]._handle))
                self.assertTrue(alfred_link._run["job"])
            finally:
                alfred_link.stop()


class ReaderEnvironmentTests(SimpleTestCase):
    def test_a_program_that_opens_files_gets_none_of_alfreds_keys(self):
        """Security item N5."""
        with patch.dict(os.environ, {"DJANGO_SECRET_KEY": "synthetic", "TRAVEL_GOOGLE_MAPS_API_KEY": "synthetic", "ALFRED_TELEGRAM_BOT_TOKEN": "synthetic"}):
            given = subprocess.run([sys.executable, "-c", "import os; print(' '.join(os.environ))"], capture_output=True, text=True,
                                   **ocr_process.hidden_process_options()).stdout.split()
        self.assertIn("PATH", given)
        self.assertEqual([name for name in given if any(word in name for word in ("KEY", "TOKEN", "SECRET"))], [])


class ModelTests(SimpleTestCase):
    def setUp(self):
        self.enterContext(override_settings(CACHES=LOCAL, ALFRED_MEMORY_OLLAMA_MODEL="alfred-main:latest", ALFRED_QUICK_OLLAMA_MODEL="alfred-main:latest",
                                            ALFRED_TRAVEL_READING_MODEL="other:1b"))
        self.data = Path(self.enterContext(TemporaryDirectory(prefix="alfred-models-audit-")))
        self.enterContext(patch.dict(os.environ, {"ALFRED_DATA_DIR": str(self.data)}))
        self.enterContext(patch.object(local_models, "_stood_in", {}))
        cache.clear()

    def test_a_restored_copy_without_its_model_answers_with_an_installed_one_and_says_so(self):
        """REL-25."""
        with patch.object(local_models, "installed", return_value=["other:1b", "qwen3.5:4b"]), \
                patch.object(local_models.online_services, "can_manage", return_value=True), \
                patch("apps.ml_engine.services.model_test_set.results", return_value={}):
            self.assertIsNone(local_models.replace_missing())  # one look is not enough
            self.assertEqual(local_models.replace_missing(), "qwen3.5:4b")
            self.assertEqual((settings.ALFRED_MEMORY_OLLAMA_MODEL, settings.ALFRED_QUICK_OLLAMA_MODEL, settings.ALFRED_TRAVEL_READING_MODEL),
                             ("qwen3.5:4b", "qwen3.5:4b", "other:1b"))
            self.assertFalse((self.data / "config").exists())  # the choice itself stays as it was saved
            self.assertIn("alfred-main:latest is not on this PC", local_models.status(None)["error"])
            self.assertIsNone(local_models.replace_missing())
            with override_settings(ALFRED_MEMORY_OLLAMA_MODEL="other:1b"):  # the person chose another one: the note is over
                self.assertEqual(local_models.status(None)["error"], "")

    def test_nothing_changes_when_the_model_is_there_or_none_is(self):
        for names in (["alfred-main:latest", "qwen3.5:4b"], []):
            with self.subTest(names=names), patch.object(local_models, "installed", return_value=names):
                self.assertEqual([local_models.replace_missing() for _ in range(3)], [None] * 3)
        self.assertFalse((self.data / "config").exists())

    def test_an_open_port_that_is_no_model_engine_does_not_count_as_running(self):
        from apps.ml_engine.services.local_embeddings import EmbeddingUnavailable, OllamaEmbeddings
        with patch.object(ollama_keeper, "answering", return_value=True), patch.object(ollama_keeper.subprocess, "Popen") as start, \
                patch.object(OllamaEmbeddings, "_send", side_effect=[{"version": "1"}, EmbeddingUnavailable("synthetic")]):
            self.assertEqual([ollama_keeper.ensure_running(), ollama_keeper.ensure_running()], ["running", "not_answering"])
        start.assert_not_called()

    def test_training_without_its_script_or_with_a_refused_address_is_no_success(self):
        self.assertLessEqual({"trainer_missing", "ollama_address_refused"}, native_tasks.NOT_DONE)
        recipe = (Path(__file__).resolve().parents[1] / "packaging" / "ALFRED.spec").read_text(encoding="utf-8")
        self.assertIn('"brain_finetune.py"), "scripts")', recipe)
        self.assertIn('"persistent_memory.py"), "apps/ml_engine/services")', recipe)


class PhoneVoiceTests(SimpleTestCase):
    def test_a_recording_over_the_limit_is_not_worked_on(self):
        """Security item N8."""
        device = {"id": "synthetic-phone"}
        with override_settings(CACHES=LOCAL), patch("apps.ml_engine.services.speech.transcribe", return_value="") as hear:
            cache.clear()
            for _ in range(mobile_chat.RATE):
                mobile_chat.voice(None, device, b"synthetic", "en", None)
            with self.assertRaises(mobile_chat.MobileError):
                mobile_chat.voice(None, device, b"synthetic", "en", None)
        self.assertEqual(hear.call_count, mobile_chat.RATE)


class ReleaseToolTests(TestCase):
    def test_a_test_run_that_hangs_keeps_what_it_printed(self):
        """TEST-04."""
        with TemporaryDirectory(prefix="alfred-hung-audit-") as folder:
            code = "import sys, time; print('ERROR: test_x (tests.test_y.Z.test_x)', file=sys.stderr, flush=True); time.sleep(60)"
            result = release_validation.run(folder, [sys.executable, "-c", code], None, folder, "hung", 5)
            log = (Path(folder) / result["log"]).read_text(encoding="utf-8")
        self.assertEqual((result["status"], result["code"]), ("FAIL", "suite_timeout"))
        self.assertIn("ERROR: test_x (tests.test_y.Z.test_x)", log)

    def test_the_installer_proof_signs_in_without_a_password(self):
        """REL-21: an installer with sign-in keys has no password sign-up."""
        with patch.dict(os.environ, {"ALFRED_GOOGLE_CLIENT_ID": "x-google-id", "ALFRED_GOOGLE_CLIENT_SECRET": "x-google-secret"}):
            self.client.cookies["sessionid"] = verify_windows_installer.make_session("installer_synthetic")
            page = self.client.get("/settings/")
            self.assertEqual((page.status_code, page.wsgi_request.user.username), (200, "installer_synthetic"))
            self.assertIn("csrftoken", self.client.cookies)
        self.assertFalse(get_user_model().objects.get().is_superuser)
