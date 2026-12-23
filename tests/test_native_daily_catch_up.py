"""Daily native jobs run again after their scheduled time passed while ALFRED was off."""
import os
import time
from unittest.mock import Mock, patch

from django.core.cache import cache
from django.test import SimpleTestCase, override_settings

from alfred_ai import native_tasks as tasks


@override_settings(CACHES={"default": {"BACKEND": "django.core.cache.backends.locmem.LocMemCache",
                                       "LOCATION": "native-daily-catch-up"}})
class DailyCatchUpTests(SimpleTestCase):
    def setUp(self):
        cache.clear()
        self.jobs = {name: Mock(return_value={"status": "completed"}) for name in tasks.DAILY_JOBS}
        patcher = patch.dict(tasks.DAILY_JOBS, self.jobs)
        patcher.start()
        self.addCleanup(patcher.stop)

    def mark(self, name, kind, seconds_ago):
        cache.set(f"native:daily:{name}:{kind}", time.time() - seconds_ago, timeout=None)

    def calls(self):
        return {name for name, job in self.jobs.items() if job.called}

    def test_jobs_that_never_ran_are_caught_up_once(self):
        self.assertEqual(tasks.native_daily_catch_up.call_local(), {"status": "completed", "processed": len(tasks.DAILY_JOBS)})
        self.assertEqual(self.calls(), set(tasks.DAILY_JOBS))
        self.assertEqual(tasks.native_daily_catch_up.call_local()["processed"], 0)
        for job in self.jobs.values():
            job.assert_called_once_with()

    def test_only_missed_jobs_run(self):
        for name in tasks.DAILY_JOBS:
            self.mark(name, "success", 3600)
        self.mark("private-memory-cleanup", "success", 26 * 3600)
        self.mark("private-memory-cleanup", "attempt", 26 * 3600)
        tasks.native_daily_catch_up.call_local()
        self.assertEqual(self.calls(), {"private-memory-cleanup"})

    def test_failure_is_retried_after_an_hour_and_does_not_block_other_jobs(self):
        self.jobs["budget-publication-check"].side_effect = RuntimeError("offline")
        with self.assertLogs("alfred_ai.native_tasks", "WARNING"):
            self.assertEqual(tasks.native_daily_catch_up.call_local()["processed"], len(tasks.DAILY_JOBS) - 1)
        self.assertIsNone(cache.get("native:daily:budget-publication-check:success"))
        tasks.native_daily_catch_up.call_local()
        self.assertEqual(self.jobs["budget-publication-check"].call_count, 1, "no retry within the hour")
        self.mark("budget-publication-check", "attempt", 3601)
        self.jobs["budget-publication-check"].side_effect = None
        self.assertEqual(tasks.native_daily_catch_up.call_local()["processed"], 1)
        self.assertIsNotNone(cache.get("native:daily:budget-publication-check:success"))

    def test_scheduled_run_records_success_so_catch_up_skips_it(self):
        self.assertEqual(tasks.native_private_memory_cleanup.call_local(), {"status": "completed"})
        tasks.native_daily_catch_up.call_local()
        self.assertEqual(self.jobs["private-memory-cleanup"].call_count, 1)

    def test_a_running_job_is_never_started_twice(self):
        cache.set("native:daily:nightly-training:running", os.getpid())
        self.assertEqual(tasks.native_nightly_training.call_local(), {"status": "busy"})
        self.assertEqual(tasks.native_daily_catch_up.call_local()["processed"], len(tasks.DAILY_JOBS) - 1)
        self.jobs["nightly-training"].assert_not_called()
        self.assertIsNone(cache.get("native:daily:nightly-training:success"))

    def test_a_long_job_keeps_its_lock_and_a_crashed_one_loses_it(self):
        """Audit 2026-12-22 (W4): the lock ended after two hours, so a longer job could start twice."""
        def look():
            self.assertEqual(cache.get("native:daily:nightly-training:running"), os.getpid())
            return {"status": "completed"}
        self.jobs["nightly-training"].side_effect = look
        cache.set("native:daily:nightly-training:running", 4242)
        with patch("alfred_native.parent_is_running", return_value=False) as alive:
            self.assertEqual(tasks.native_nightly_training.call_local(), {"status": "completed"})
        alive.assert_called_once_with(4242)
        self.assertIsNone(cache.get("native:daily:nightly-training:running"))

    def test_scheduled_failure_still_raises_and_releases_its_lock(self):
        self.jobs["intelligence-cleanup"].side_effect = RuntimeError("disk")
        with self.assertRaises(RuntimeError):
            tasks.native_intelligence_cleanup.call_local()
        self.assertIsNone(cache.get("native:daily:intelligence-cleanup:running"))
        self.assertIsNone(cache.get("native:daily:intelligence-cleanup:success"))

    def test_a_backup_that_saved_nothing_is_never_a_success(self):
        """Audit 2026-12-22: Home showed the encrypted backup as active on a PC where none was ever made."""
        for status, problem in (("not_set_up", "not_set_up"), ("monthly_limit", "monthly_limit"), ("busy", None)):
            with self.subTest(status=status):
                cache.clear()
                self.jobs["cloud-backup"].return_value = {"status": status}
                tasks.native_cloud_backup.call_local()
                self.assertIsNone(cache.get("native:daily:cloud-backup:success"))
                self.assertEqual(cache.get("native:daily:cloud-backup:problem"), problem)
        cache.set("native:daily:cloud-backup:problem", "not_set_up", timeout=None)
        self.jobs["cloud-backup"].return_value = {"status": "saved"}
        tasks.native_cloud_backup.call_local()
        self.assertIsNotNone(cache.get("native:daily:cloud-backup:success"))
        self.assertIsNone(cache.get("native:daily:cloud-backup:problem"))
        self.jobs["cloud-backup"].side_effect = RuntimeError("offline")
        with self.assertRaises(RuntimeError):
            tasks.native_cloud_backup.call_local()
        self.assertEqual(cache.get("native:daily:cloud-backup:problem"), "failed")

    def test_a_missed_training_night_is_caught_up_and_a_missing_setup_is_no_success(self):
        """Audit 2026-12-22: training had one fixed slot, so a PC that was off then skipped it without a word."""
        with patch.dict(tasks.DAILY_JOBS, {"brain-finetune": self.real_jobs["brain-finetune"]}), \
                patch("alfred_ai.services.ollama_keeper.start_brain_finetune", return_value="started") as start:
            tasks.native_daily_catch_up.call_local()
            tasks.native_brain_finetune.call_local()
            self.assertEqual(start.call_count, 2)
            self.assertIsNotNone(cache.get("native:daily:brain-finetune:success"))
            cache.clear(); start.return_value = "python_missing"
            tasks.native_brain_finetune.call_local()
        self.assertIsNone(cache.get("native:daily:brain-finetune:success"))
        self.assertEqual(cache.get("native:daily:brain-finetune:problem"), "python_missing")

    def test_real_job_bindings_are_unchanged(self):
        with patch.object(tasks, "cleanup_verified_external_intelligence", return_value={"status": "ok"}) as cleanup, \
                patch.object(tasks, "run_global_training_cycle", return_value={"status": "completed"}) as train, \
                patch("django.core.management.call_command") as command:
            real = self.real_jobs  # read at class definition, before setUp swaps in mocks
            real["intelligence-cleanup"]()
            real["nightly-training"]()
            real["private-memory-cleanup"]()
        cleanup.assert_called_once_with(retention_days=90)
        train.assert_called_once_with()
        command.assert_called_once_with("prune_private_memory", verbosity=0)

    real_jobs = dict(tasks.DAILY_JOBS)
