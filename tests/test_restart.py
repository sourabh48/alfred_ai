"""The PC stops in the middle of a background job: after the restart the work goes on, once. Made-up records only."""
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase, override_settings

from alfred_ai.durable_queue import REPLAY_SAFE
from alfred_ai.services import auto_backup
from apps.expenses.models import Expense, StatementUpload
from apps.expenses.services.statement_lifecycle import apply_parsed_statement_upload
from apps.expenses.tasks import retry_low_confidence_statement_uploads
from apps.investments.models import Investment, InvestmentImportDocument
from apps.investments.services import research_debate
from apps.investments.tasks import read_investment_document
from apps.ml_engine.services import standing_questions
from apps.ml_engine.training import orchestrator
from tests.test_expense_money_identity import parsed_fixture

LOCKS = {
    "standing-questions": lambda: standing_questions.run_due(),
    "alfred:auto-backup:running": lambda: auto_backup.run(),
    "alfred:ml-training:global-lock": lambda: orchestrator.run_training_cycle(),
    "research-desk:debating": lambda: research_debate.debate_due(),
}


@override_settings(CACHES={"default": {"BACKEND": "django.core.cache.backends.locmem.LocMemCache", "LOCATION": "restart"}})
class RestartTests(TestCase):
    def setUp(self):
        root = self.enterContext(TemporaryDirectory(ignore_cleanup_errors=True))
        self.enterContext(override_settings(MEDIA_ROOT=root, ALFRED_MEMORY_DIR=str(Path(root) / "vault")))
        cache.clear()
        self.owner = get_user_model().objects.create_user("restart-owner", password="synthetic")

    def test_a_job_cut_off_by_a_crash_runs_again_at_once_and_a_running_one_is_left_alone(self):
        gone = subprocess.Popen([sys.executable, "-c", ""])
        gone.wait()
        inside = {
            "standing-questions": patch.object(standing_questions, "listing_raw", side_effect=lambda user: self.seen("standing-questions") or {}),
            "alfred:auto-backup:running": patch.object(auto_backup, "_run", side_effect=lambda client: self.seen("alfred:auto-backup:running") or {"status": "completed"}),
            "alfred:ml-training:global-lock": patch.object(orchestrator, "_run_training_spec", side_effect=lambda spec, **_: self.seen("alfred:ml-training:global-lock") or
                                                            {"status": "skipped", "inference_ready": False, "confidence_estimate": 0}),
            "research-desk:debating": patch.object(research_debate, "reflect_due", side_effect=lambda **_: self.seen("research-desk:debating") or 0),
        }
        for lock, job in LOCKS.items():
            with self.subTest(job=lock), inside[lock]:
                self.holders = []
                cache.set(lock, gone.pid, 3600)  # its worker is gone
                job()
                self.assertTrue(self.holders, "the job did not run")
                self.assertEqual(set(self.holders), {os.getpid()})  # held by this process while it works
                self.assertIsNone(cache.get(lock))
                self.holders = []
                cache.set(lock, os.getppid(), 3600)  # another program of ALFRED is doing it now
                job()
                self.assertEqual((self.holders, cache.get(lock)), ([], os.getppid()))
                cache.delete(lock)

    def seen(self, lock):
        self.holders.append(cache.get(lock))

    def test_an_interrupted_scan_is_read_again_and_a_confirmed_one_is_not_reopened(self):
        self.assertIn("apps.investments.tasks.read_investment_document", REPLAY_SAFE)
        document = InvestmentImportDocument.objects.create(
            user=self.owner, uploaded_file=SimpleUploadedFile("synthetic.pdf", b"%PDF-1.4 synthetic"), file_name="synthetic.pdf")
        parsed = {"parser_status": "needs_review", "confidence": 0.9, "broker": "Synthetic", "extracted_text": "Synthetic", "investments": [],
                  "payload": {}}
        with patch("apps.investments.services.portfolio_intelligence.portfolio_intelligence_service.parse_portfolio_document", return_value=parsed) as read:
            read_investment_document.run(document.pk)
            read_investment_document.run(document.pk)  # killed after saving, before it was marked done
            self.assertEqual((InvestmentImportDocument.objects.count(), Investment.objects.count()), (1, 0))
            document.refresh_from_db()
            document.extracted_payload["import_review"]["state"] = "confirmed"
            document.save(update_fields=["extracted_payload"])
            read.reset_mock()
            self.assertEqual(read_investment_document.run(document.pk), "superseded")
            read.assert_not_called()
        document.refresh_from_db()
        self.assertEqual(document.extracted_payload["import_review"]["state"], "confirmed")

    def upload(self, name):
        upload = apply_parsed_statement_upload(user=self.owner, parsed=parsed_fixture(), statement_kind="bank_statement",
                                               statement_file=SimpleUploadedFile(name, b"%PDF-1.4 synthetic retained source")).upload
        upload.parser_status = "needs_review"
        upload.save(update_fields=["parser_status"])
        return upload

    def test_statements_that_cannot_be_read_do_not_hold_up_the_next_one(self):
        for number in range(3):
            stuck = self.upload(f"unreadable-{number}.pdf")
            stuck.extracted_payload["background_retry"] = {"state": "exhausted", "retry_count": 6}
            stuck.save(update_fields=["extracted_payload"])
        lost = self.upload("lost.pdf")
        Path(lost.original_file.path).unlink()  # its file is gone from the disk
        cut = self.upload("cut-off.pdf")
        cut.extracted_payload["background_retry"] = {"state": "running", "retry_count": 1}  # the PC stopped while reading it
        cut.save(update_fields=["extracted_payload"])
        with patch("apps.expenses.services.statement_lifecycle.parse_bank_statement", return_value=parsed_fixture()) as reader:
            with self.assertLogs("apps.expenses.tasks", "WARNING") as logs:
                result = retry_low_confidence_statement_uploads.run()
        self.assertEqual([row["upload_id"] for row in result["results"]], [cut.pk])
        reader.assert_called_once()
        self.assertNotIn("lost.pdf", "".join(logs.output))
        self.assertNotEqual(StatementUpload.objects.get(pk=cut.pk).extracted_payload["background_retry"]["state"], "running")
        self.assertFalse(Expense.objects.exists())
