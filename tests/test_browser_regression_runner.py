import json
from contextlib import redirect_stdout
from io import StringIO
import os
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from unittest import TestCase
from unittest.mock import Mock, patch
from types import SimpleNamespace

from scripts import run_browser_regressions


class BrowserRegressionRunnerTests(TestCase):
    def test_failure_notes_name_each_failed_test_with_its_error_once(self):
        from scripts.run_browser_regressions import failure_notes
        block = "FAIL: test_a (tests.x.Y.test_a)\n-----\nTraceback:\n  File x\nAssertionError: Lists differ: ['contrast'] != []\n\nmore\n"
        self.assertEqual(failure_notes("ok\n" + block * 2 + "ERROR: test_b (tests.x.Y.test_b)\n-----\nselenium.TimeoutException: Message:\n"),
                         ["FAIL: test_a (tests.x.Y.test_a) AssertionError: Lists differ: ['contrast'] != []",
                          "ERROR: test_b (tests.x.Y.test_b) selenium.TimeoutException: Message:"])

    def test_child_runtime_and_media_cannot_inherit_operator_or_cloud_configuration(self):
        with tempfile.TemporaryDirectory() as directory:
            args=SimpleNamespace(artifact_dir=directory,browser='Chrome',require_browser=True,
                                 proof_label='synthetic',test_labels=('tests.synthetic',), profile_tests=False,
                                 collect_only=False,shard_index=0,shard_count=1,durations_file=None)
            process=Mock(stdout=['Found 1 test(s).\n','Ran 1 test in 0.1s\n','OK\n'])
            process.wait.return_value=0

            def child(*args, **kwargs):
                path=next(value.split('=',1)[1] for value in args[0] if value.startswith('--browser-report='))
                Path(path).write_text(json.dumps(dict(complete=True,inventory=['tests.synthetic'],
                    selected=['tests.synthetic'],tests=[dict(id='tests.synthetic',status='passed',seconds=.1)])))
                return process

            with patch.object(run_browser_regressions,'parse_args',return_value=args), \
                 patch.object(run_browser_regressions.subprocess,'Popen',side_effect=child) as spawn, \
                 patch.dict(os.environ,{'ALFRED_DATA_DIR':'C:/synthetic-production',
                     'ALFRED_MEDIA_ROOT':'C:/synthetic-production/media','OPENAI_API_KEY':'synthetic-secret',
                     'ALFRED_MEMORY_CLOUD_AUTHORIZED':'true'}),redirect_stdout(StringIO()):
                self.assertEqual(run_browser_regressions.main(),0)
            env=spawn.call_args.kwargs['env']
            self.assertNotIn('OPENAI_API_KEY',env)
            self.assertNotIn('synthetic-production',json.dumps(env))
            self.assertEqual(env['ALFRED_MEMORY_CLOUD_AUTHORIZED'],'false')
            self.assertTrue(Path(env['ALFRED_DATA_DIR']).is_relative_to(Path(directory).resolve()))
            self.assertEqual(Path(env['ALFRED_MEDIA_ROOT']).parent,Path(env['ALFRED_DATA_DIR']))
            with patch.object(run_browser_regressions,'parse_args',return_value=args), \
                 patch.object(run_browser_regressions.subprocess,'Popen',side_effect=child) as second,redirect_stdout(StringIO()):
                self.assertEqual(run_browser_regressions.main(),0)
            other=second.call_args.kwargs['env']
            self.assertNotEqual(env['ALFRED_DATA_DIR'],other['ALFRED_DATA_DIR'])
            self.assertNotEqual(env['DATABASE_URL'],other['DATABASE_URL'])
            self.assertNotEqual(env['ALFRED_REGISTRY_PATH'],other['ALFRED_REGISTRY_PATH'])
            self.assertEqual(env['CACHE_BACKEND'],'django.core.cache.backends.locmem.LocMemCache')

    def test_summary_records_driver_backed_success_when_required_suite_runs_without_skips(self):
        summary = run_browser_regressions.build_run_summary(
            command=["python", "manage.py", "test", "tests.test_document_review_browser"],
            output="Found 2 test(s).\nRan 2 tests in 12.34s\nOK\n",
            return_code=0,
            require_browser=True,
            browser="Chrome",
            artifact_dir=Path("artifacts/browser"),
            test_labels=("tests.test_document_review_browser",),
            started_at=datetime(2026, 8, 5, tzinfo=timezone.utc),
            finished_at=datetime(2026, 8, 5, 0, 0, 13, tzinfo=timezone.utc),
            duration_seconds=12.7,
            run_browser_tests_env="true",
            run_context="local",
            proof_label="local-chrome",
            github_actions={},
        )

        self.assertEqual(summary["status"], "passed")
        self.assertEqual(summary["runner_return_code"], 0)
        self.assertEqual(summary["skipped_count"], 0)
        self.assertEqual(summary["tests_run_count"], 2)
        self.assertTrue(summary["driver_backed_success"])
        self.assertEqual(summary["run_context"], "local")
        self.assertEqual(summary["proof_label"], "local-chrome")
        self.assertEqual(summary["artifact_contract"]["labeled_summary_filename"], "browser_regression_summary.local-chrome.json")
        self.assertEqual(summary["github_actions"], {})

    def test_required_browser_summary_fails_when_selenium_suite_is_skipped(self):
        summary = run_browser_regressions.build_run_summary(
            command=["python", "manage.py", "test", "tests.test_document_review_browser"],
            output="Found 2 test(s).\nRan 2 tests in 0.01s\nOK (skipped=2)\n",
            return_code=0,
            require_browser=True,
            browser="Chrome",
            artifact_dir=Path("artifacts/browser"),
            test_labels=("tests.test_document_review_browser",),
            started_at=datetime(2026, 8, 5, tzinfo=timezone.utc),
            finished_at=datetime(2026, 8, 5, 0, 0, 1, tzinfo=timezone.utc),
            duration_seconds=0.5,
            run_browser_tests_env="true",
            run_context="ci",
            proof_label="ci-chrome",
        )

        self.assertEqual(summary["status"], "skipped")
        self.assertEqual(summary["runner_return_code"], 2)
        self.assertEqual(summary["skipped_count"], 2)
        self.assertFalse(summary["driver_backed_success"])
        self.assertEqual(summary["run_context"], "ci")

    def test_ci_summary_records_github_actions_metadata(self):
        github_actions = {
            "enabled": True,
            "event_name": "pull_request",
            "workflow": "Browser Regression",
            "run_id": "987654321",
            "run_attempt": "1",
            "repository": "sourabh48/alfred_ai",
            "sha": "f12d062614f87fbc9be411245d28563e60ef8193",
            "ref": "refs/pull/1/merge",
            "ref_name": "1/merge",
            "head_ref": "agent/browser-regression-maturity-gate",
            "base_ref": "master",
            "server_url": "https://github.com",
            "run_url": "https://github.com/sourabh48/alfred_ai/actions/runs/987654321",
        }
        summary = run_browser_regressions.build_run_summary(
            command=["python", "manage.py", "test", "tests.test_document_review_browser"],
            output="Found 2 test(s).\nRan 2 tests in 12.34s\nOK\n",
            return_code=0,
            require_browser=True,
            browser="Chrome",
            artifact_dir=Path("artifacts/browser"),
            test_labels=("tests.test_document_review_browser",),
            started_at=datetime(2026, 8, 5, tzinfo=timezone.utc),
            finished_at=datetime(2026, 8, 5, 0, 0, 13, tzinfo=timezone.utc),
            duration_seconds=12.7,
            run_browser_tests_env="true",
            run_context="ci",
            proof_label="ci-chrome",
            github_actions=github_actions,
        )

        self.assertEqual(summary["status"], "passed")
        self.assertTrue(summary["driver_backed_success"])
        self.assertTrue(summary["github_actions"]["enabled"])
        self.assertEqual(summary["github_actions"]["event_name"], "pull_request")
        self.assertEqual(summary["github_actions"]["run_url"], "https://github.com/sourabh48/alfred_ai/actions/runs/987654321")

    def test_required_browser_rejects_empty_or_missing_test_run(self):
        for output in ("Found 0 test(s).\nRan 0 tests in 0.01s\nOK\n", "Found 3 test(s).\n"):
            with self.subTest(output=output):
                summary = run_browser_regressions.build_run_summary(
                    command=["python", "manage.py", "test"], output=output,
                    return_code=0, require_browser=True, browser="Edge",
                    artifact_dir=Path("artifacts/browser"), test_labels=(),
                    started_at=datetime(2026, 9, 16, tzinfo=timezone.utc),
                    finished_at=datetime(2026, 9, 16, tzinfo=timezone.utc),
                    duration_seconds=0, run_browser_tests_env="true",
                )
                self.assertEqual(summary["runner_return_code"], 2)
                self.assertEqual(summary["status"], "failed")
                self.assertFalse(summary["driver_backed_success"])

    def test_github_actions_metadata_builds_run_url_from_environment(self):
        with patch.dict(
            os.environ,
            {
                "GITHUB_ACTIONS": "true",
                "GITHUB_EVENT_NAME": "workflow_dispatch",
                "GITHUB_WORKFLOW": "Browser Regression",
                "GITHUB_RUN_ID": "123",
                "GITHUB_RUN_ATTEMPT": "2",
                "GITHUB_REPOSITORY": "sourabh48/alfred_ai",
                "GITHUB_SHA": "abc123",
                "GITHUB_REF": "refs/heads/agent/browser-regression-maturity-gate",
                "GITHUB_REF_NAME": "agent/browser-regression-maturity-gate",
                "GITHUB_SERVER_URL": "https://github.com",
            },
            clear=False,
        ):
            metadata = run_browser_regressions.github_actions_metadata()

        self.assertTrue(metadata["enabled"])
        self.assertEqual(metadata["event_name"], "workflow_dispatch")
        self.assertEqual(metadata["workflow"], "Browser Regression")
        self.assertEqual(metadata["run_id"], "123")
        self.assertEqual(metadata["run_url"], "https://github.com/sourabh48/alfred_ai/actions/runs/123")

    def test_summary_file_is_written_to_browser_artifact_directory(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            artifact_dir = Path(tmpdir)
            summary_path = run_browser_regressions.write_summary(
                artifact_dir,
                {"status": "passed", "skipped_count": 0, "proof_label": "ci-chrome"},
            )

            self.assertEqual(summary_path.name, run_browser_regressions.SUMMARY_FILENAME)
            self.assertTrue((artifact_dir / "browser_regression_summary.ci-chrome.json").exists())
            payload = json.loads(summary_path.read_text(encoding="utf-8"))
            self.assertEqual(payload["status"], "passed")
            self.assertEqual(payload["skipped_count"], 0)

    def test_ci_summary_contract_names_failure_artifacts_uploaded_from_same_directory(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            artifact_dir = Path(tmpdir)
            for name in (
                "failed-test.png",
                "failed-test.html",
                "failed-test.browser.log",
                "failed-test.json",
            ):
                (artifact_dir / name).write_text("artifact", encoding="utf-8")

            summary = run_browser_regressions.build_run_summary(
                command=["python", "manage.py", "test", "tests.test_document_review_browser"],
                output="Found 2 test(s).\nRan 2 tests in 12.34s\nFAILED (failures=1)\n",
                return_code=1,
                require_browser=True,
                browser="Chrome",
                artifact_dir=artifact_dir,
                test_labels=("tests.test_document_review_browser",),
                started_at=datetime(2026, 8, 5, tzinfo=timezone.utc),
                finished_at=datetime(2026, 8, 5, 0, 0, 13, tzinfo=timezone.utc),
                duration_seconds=12.7,
                run_browser_tests_env="true",
                run_context="ci",
                proof_label="ci-chrome",
            )

            self.assertEqual(summary["status"], "failed")
            self.assertEqual(summary["runner_return_code"], 1)
            self.assertEqual(summary["artifact_contract"]["summary_filename"], "browser_regression_summary.json")
            self.assertEqual(summary["artifact_contract"]["upload_path"], str(artifact_dir))
            for suffix in (".png", ".html", ".browser.log", ".json"):
                self.assertIn(suffix, summary["artifact_contract"]["failure_artifact_suffixes"])
            inventory_names = {item["file_name"] for item in summary["artifact_inventory"]}
            self.assertIn("failed-test.png", inventory_names)
            self.assertIn("failed-test.browser.log", inventory_names)
