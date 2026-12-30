"""Audit 2026-12-30: CV skills and years (CAREER-03, 06), employer replies (CAREER-04, 05), pay comparison (07), missing economy data (08)."""
from datetime import date
from types import SimpleNamespace

from django.test import SimpleTestCase

from apps.career.services import projection_engine, reply_watch
from apps.career.services.job_intelligence import JobPostingSnapshot, job_intelligence
from apps.career.services.resume_intelligence import SKILL_CATALOG, extract_skill_terms, resume_intelligence


def job(description, skills=("Python",), years=None):
    return JobPostingSnapshot(source_name="Synthetic", job_url="https://jobs.example.test/1", apply_url="", company="Synthco", title="Backend Engineer",
                              location="Pune", description=description, required_skills=list(skills),
                              experience_years=job_intelligence._extract_experience(description) if years is None else years)


class SkillTests(SimpleTestCase):
    def test_a_long_cv_keeps_every_known_skill(self):
        self.assertEqual(len(extract_skill_terms(" ; ".join(sorted(SKILL_CATALOG)), SKILL_CATALOG)), len(SKILL_CATALOG))
        found = extract_skill_terms("agile airflow analytics aws azure ci/cd content dbt django docker etl excel fastapi finance flask gcp git hadoop java jenkins sql",
                                    SKILL_CATALOG)
        self.assertEqual(len(found), 21)
        self.assertIn("SQL", found)


class ExperienceTests(SimpleTestCase):
    def test_a_posting_asks_for_the_lower_end(self):
        for text, years in (("3-5 years of experience", 3), ("3 to 5 yrs exp in Python", 3), ("Experience: 4 - 6 years", 4), ("5+ years in data engineering", 5),
                            ("Minimum 2 years in sales", 2), ("Experience required: 1.5 years", 1.5), ("25 years in business", 0),
                            ("We have over 25 years of experience in logistics. You need 3+ years of experience.", 3),
                            ("Age limit 35 years. Experience: 2 years", 2), ("A 2 year contract", 0), ("The last 10 years were great", 0)):
            with self.subTest(text=text):
                self.assertEqual(job_intelligence._extract_experience(text), years)

    def test_four_years_fit_a_three_to_five_year_job(self):
        fit = job_intelligence.compare_resume_to_job({"role": "Backend Engineer", "experience_years": 4, "skills": ["Python"]}, job("3-5 years of experience"))
        self.assertEqual(fit["fit_score"], 99)  # all skills, enough years and the same role: 100, shown as 99 at most
        self.assertFalse([gap for gap in fit["gaps"] if "below" in gap])

    def test_unknown_years_are_never_zero_years(self):
        for years in (None, 0, 0.0, ""):
            with self.subTest(years=years):
                fit = job_intelligence.compare_resume_to_job({"role": "Backend Engineer", "experience_years": years, "skills": ["Python"]}, job("3 years experience"))
                self.assertIsNone(fit["fit_score"])
                self.assertIsNone(fit["sources"][0]["experience_years"])
                self.assertNotIn("Your 0 years", " ".join(fit["gaps"]))

    def test_a_cv_with_only_job_dates_gives_the_years_they_add_up_to(self):
        cv = "Asha Rao\nBackend Engineer\nExperience\nSynthco\nJan 2020 - Dec 2022\nEducation\nB.Tech 2015 - 2019"
        # January 2020 to December 2022, both counted: 36 months = 3 years. The four college years do not count.
        self.assertEqual(resume_intelligence._extract_experience(cv, today=date(2026, 12, 31)), 3)
        self.assertEqual(resume_intelligence._extract_experience("Summary: 6+ years of backend experience.\n" + cv, today=date(2026, 12, 31)), 6)
        for unknown in ("Backend Engineer. Python, SQL.", "Volunteer at a school that is 40 years old", "B.Tech 2015 - 2019"):
            with self.subTest(unknown=unknown):
                self.assertIsNone(resume_intelligence._extract_experience(unknown, today=date(2026, 12, 31)))


def mail(subject, body="", sender="hr@mailer.example.test", name="Synthco Careers"):
    return {"id": "m1", "from": sender, "from_name": name, "subject": subject, "body": body, "on": "2026-12-22"}


def saved(*rows):
    return [SimpleNamespace(pk=pk, company=company, job_title=role, extracted_payload={"application": {"stage": stage}})
            for pk, (company, role, stage) in enumerate(rows, 1)]


class ReplyTests(SimpleTestCase):
    def test_a_refusal_is_never_an_offer(self):
        for body, category, stage in (
                ("We are unable to make you a job offer.", "Rejected", "rejected"),
                ("We regret to inform you that we will not extend you an offer.", "Rejected", "rejected"),
                ("Thank you for applying. We never charge for a job offer.", "Auto-confirmation", None),
                ("Thank you for applying. If you receive a job offer that asks for money, tell us.", "Auto-confirmation", None),
                ("We are pleased to offer you the role. Your offer letter is attached.", "Offer", "offer"),
                ("We cannot call today, but we are pleased to offer you the role.", "Offer", "offer")):
            with self.subTest(body=body):
                reply = reply_watch.sort_replies([mail("Your application", body)], saved(("Synthco", "Analyst", "applied")))[0]
                self.assertEqual((reply["category"], reply["suggested_stage"]), (category, stage))

    def test_a_reply_goes_to_the_role_it_names(self):
        rows = saved(("Synthco", "Data Analyst", "applied"), ("Synthco", "Data Engineer", "applied"), ("Synthco", "Senior Data Engineer", "applied"))
        for subject, body, pk in (("Data Engineer application", "We regret to inform you.", 2), ("Your application", "For the Data Analyst role: we regret to inform you.", 1),
                                  ("Senior Data Engineer: update", "We regret to inform you.", 3)):
            with self.subTest(subject=subject):
                replies = reply_watch.sort_replies([mail(subject, body)], rows)
                self.assertEqual([(r["opportunity_id"], r["unsure"]) for r in replies], [(pk, False)])

    def test_when_two_applications_fit_the_person_is_asked(self):
        rows = saved(("Synthco", "Data Analyst", "applied"), ("Synthco", "Data Engineer", "applied"), ("Other Corp", "Data Engineer", "applied"))
        replies = reply_watch.sort_replies([mail("Your application", "We regret to inform you.")], rows)
        self.assertEqual([(r["opportunity_id"], r["unsure"], r["mail_id"]) for r in replies], [(1, True, "m1"), (2, True, "m1")])
        self.assertTrue(all("fits 2 of your applications" in r["category"] for r in replies))
        self.assertEqual(reply_watch.new_leads([mail("Your application", "About the position")], rows), [])  # still a reply, not a new job

    def test_a_company_name_is_matched_as_whole_words(self):
        ola = saved(("Ola", "Analyst", "applied"))
        for message, matched in ((mail("Your scholarship result", name="Scholar Desk"), False), (mail("Update", sender="hr@scholarship.test", name="HR"), False),
                                 (mail("Update from Ola", name="HR"), True), (mail("Update", sender="no-reply@careers.ola.test", name="HR"), True),
                                 (mail("Update", sender="hr@ola-careers.test", name="HR"), True)):
            with self.subTest(message=message["subject"], sender=message["from"]):
                self.assertEqual(bool(reply_watch.sort_replies([message], ola)), matched)
        both = saved(("Ola", "Analyst", "applied"), ("Ola Electric", "Analyst", "applied"))
        self.assertEqual([r["opportunity_id"] for r in reply_watch.sort_replies([mail("Your application to Ola Electric", name="HR")], both)], [2])


class PayAndEconomyTests(SimpleTestCase):
    def benchmark(self, **income):
        opening = {"company": "Synthco", "location": "Pune", "salary": "6-7 LPA", "url": "https://jobs.example.test/1", "verified_at": "2026-12-30T00:00:00+00:00"}
        return job_intelligence.compensation_benchmark(role="Analyst", location="", openings=[opening], **income)

    def test_only_yearly_pay_before_deductions_is_compared_with_a_posting(self):
        # A CTC of 6,72,000 is inside 6,00,000 to 7,00,000. The 47,733 a month that lands (5,72,796 a year) is after PF and tax.
        self.assertEqual(self.benchmark(current_income_annual=672000)["comparison"], "within_benchmark")
        take_home = self.benchmark(current_income_annual=572796, income_is_take_home=True)
        self.assertIsNone(take_home["comparison"])
        self.assertIn("before tax", take_home["summary"])
        self.assertNotIn("You earn", take_home["summary"])

    def macro(self, unemployment=None, inflation=None, market=None):
        return {"payload": {"unemployment": {"latest_value": unemployment}, "inflation": {"latest_value": inflation}, "market": {"one_month_return_pct": market}}, "evidence": []}

    def lines(self, macro):
        inputs = {"skills": ["Python"], "experience_years": 4, "current_income": 50000}
        growth = projection_engine.build_growth_context(macro=macro, inputs=inputs)
        reasons = projection_engine.build_projection_reasoning(model_runtime={"available": False, "state": {}}, inputs=inputs, growth_context=growth, macro=macro)
        return " ".join([*projection_engine.economy_lines(growth), *(item["detail"] for item in reasons)])

    def test_missing_economy_figures_are_left_out(self):
        text = self.lines(self.macro())
        for wrong in ("0.0%", "Unemployment", "moved", "None"):
            self.assertNotIn(wrong, text)
        partly = self.lines(self.macro(inflation=4.8))
        self.assertIn("4.8%", partly)
        self.assertNotIn("nemployment", partly)
        full = self.lines(self.macro(7.1, 4.8, -1.2))
        for figure in ("7.1%", "4.8%", "-1.2%"):
            self.assertIn(figure, full)
