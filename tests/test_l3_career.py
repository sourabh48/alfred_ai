"""Career 3.0: signs of a fake posting, old postings, and what came of applications by source. Synthetic; no network."""
from datetime import date
from time import perf_counter

from django.contrib.auth import get_user_model
from django.test import SimpleTestCase, TestCase

from apps.career.models import CareerJobAnalysis
from apps.career.services import evaluation, posting_checks
from apps.career.services.application_kit import by_source
from tests.test_career_application_kit import CV, analysis
from tests.test_career_evaluation import JD, resume

TODAY = date(2026, 3, 1)


def sent(source, stage, *earlier, url=""):
    history = [{"stage": name, "on": "2026-01-01"} for name in (*earlier, stage)]
    return analysis(source_name=source, job_url=url, payload={"application": {"stage": stage, "history": history}})


class SuspiciousPostingTests(SimpleTestCase):
    def titles(self, text):
        return [line.split(":")[0] for line in posting_checks.suspicious(text)]

    def test_each_sign_and_ordinary_postings(self):
        for text, title in (
            ("Please share your Aadhaar and bank details to confirm the slot.", "Asks for codes, identity papers or bank details"),
            ("Send the OTP you receive.", "Asks for codes, identity papers or bank details"),
            ("Interested? Send your CV on WhatsApp 00000.", "Takes applications in a private chat"),
            ("Contact HR via Telegram only.", "Takes applications in a private chat"),
            ("Write to synthetic.hr@gmail.com today", "Uses a free email address"),
            ("Direct joining, no interview.", "Promises a job or daily money without an interview"),
            ("Earn up to 5,000 per day from home", "Promises a job or daily money without an interview"),
        ):
            self.assertEqual(self.titles(text), [title], text)
        for text in ("You will build our WhatsApp and Telegram integrations for banks.", "Write to jobs@synthetic.example",
                     "Experience with bank statements and PAN card verification systems.", "You will earn a bonus every year after an interview.",
                     "Apply on our careers page.", "", None, JD):
            self.assertEqual(self.titles(text), [], text)
        self.assertIn('"no interview". This is how', posting_checks.suspicious("Direct joining, no   interview.")[0])

    def test_a_long_hostile_text_is_checked_quickly(self):
        began = perf_counter()
        for text in ("a" * 12000, "send " * 2400, "earn " * 2400, "a.b+" * 3000 + "@"):
            posting_checks.suspicious(text)
        self.assertLess(perf_counter() - began, 3)

    def test_old_after_45_days_only_with_the_pages_own_date(self):
        def posted(on):
            return analysis(payload={"job_snapshot": {"posted_on": on}})
        self.assertEqual(posting_checks.old_posting(posted("2026-01-15"), today=TODAY), "")  # 16 days of January + 28 + 1 = 45
        self.assertIn("46 days ago", posting_checks.old_posting(posted("2026-01-14"), today=TODAY))
        for unknown in ("", None, "soon", 5, "2026-02-30"):
            self.assertEqual(posting_checks.old_posting(posted(unknown), today=TODAY), "")

    def test_the_evaluation_shows_both(self):
        job = analysis(extracted_text=JD + " Apply through WhatsApp.", payload={"job_snapshot": {"title": "Engineer", "required_skills": ["Python"], "posted_on": "2025-12-01"}})
        shown = str(evaluation.evaluation_report(job, resume(CV), None, today=TODAY)["G"])
        self.assertIn("Takes applications in a private chat", shown)
        self.assertIn("Posted on 2025-12-01, 90 days ago", shown)


class OutcomesBySourceTests(TestCase):
    def test_counts_by_hand(self):
        rows = by_source([
            sent("Lever", "applied"), sent("Lever", "rejected", "applied", "interview"), sent("Lever", "discarded", "applied"),
            sent("Added by you", "hired", "applied", url="https://www.jobs.example/1"), sent("", "responded", "applied"),
            sent("Lever", "evaluated"), sent("Lever", "discarded"), analysis(payload={"application": "broken"}), analysis(extracted_payload=None)])
        self.assertEqual(rows, [
            {"source": "Lever", "sent": 3, "answered": 1, "interviews": 1, "offers": 0},
            {"source": "jobs.example", "sent": 1, "answered": 1, "interviews": 1, "offers": 1},
            {"source": "Not recorded", "sent": 1, "answered": 1, "interviews": 0, "offers": 0}])

    def test_the_page_gets_only_the_owners_own(self):
        owner, other = (get_user_model().objects.create_user(name, password="synthetic-only") for name in ("career-a", "career-b"))
        for user, source in ((owner, "Lever"), (other, "Ashby")):
            CareerJobAnalysis.objects.create(user=user, source_name=source, extracted_payload={"application": {"stage": "applied", "history": []}})
        self.client.force_login(owner)
        self.assertEqual([row["source"] for row in self.client.get("/api/career/patterns/").json()["by_source"]], ["Lever"])
