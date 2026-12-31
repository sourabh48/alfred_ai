"""Audit 2026-12-30: CV skills and years (CAREER-03, 06), employer replies (CAREER-04, 05), pay comparison (07), missing economy data (08)."""
from datetime import date, datetime, timezone
from types import SimpleNamespace
from unittest.mock import patch

from django.test import SimpleTestCase

from apps.career.services import application_extras as extras, application_kit as kit
from apps.career.services import evaluation, job_sources, posting_checks, projection_engine, reply_watch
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
                            ("Age limit 35 years. Experience: 2 years", 2), ("A 2 year contract", 0), ("The last 10 years were great", 0),
                            ("We want a developer who has 5+ years of experience", 5), ("Candidate with over 5 years of experience", 5),
                            ("Looking for a Java expert with over 6 years of experience", 6), ("Our client requires 5 years of Java", 5),
                            ("Our client is looking for an analyst with minimum 4 years", 4), ("Join our team - 3+ years experience", 3),
                            ("5 - 8 years | Bengaluru", 5), ("Java Developer (5-8 Yrs)\nPune", 5), ("Pune | 2 to 4 yrs | Full time", 2),
                            # The company's own history, an age and a contract are not asked of the person.
                            ("A company with over 25 years of experience in logistics", 0), ("Synthco, with over 30 years of experience, is hiring", 0),
                            ("We are a firm who has 40 years of experience", 0), ("Our 25+ years of experience help our clients", 0),
                            ("Our team has 15+ years of experience", 0), ("Age: 18 - 35 years | Pune", 0), ("Age\n18-35 years\nPune", 0),
                            ("Contract duration\n2-3 years\nPune", 0), ("Service bond (2-3 years)", 0)):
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
        raw = self.lines(self.macro(4.172000000001, 2.39884954182294))  # as the source gives them
        self.assertIn("unemployment in India is 4.2% and prices rise 2.4% a year".capitalize().replace("india", "India"), raw)


class SmallCareerTests(SimpleTestCase):
    """The low items L1 to L8 of the audit (L6 was already fixed with CAREER-01)."""

    def test_a_busy_news_week_is_not_a_risk_to_the_role(self):
        macro = {"payload": {"unemployment": {"latest_value": 7}, "market": {"one_month_return_pct": 1}}, "evidence": []}
        for headlines in (0, 8):
            news = {"items": [{"title": f"Layoffs {n}"} for n in range(headlines)], "evidence": {"status": "fresh"}}
            with self.subTest(headlines=headlines), patch.object(job_intelligence, "_news_search", return_value=news):
                self.assertEqual(job_intelligence.market_outlook("Analyst", macro=macro)["risk_score"], 16)  # (7 - 5) x 8; headlines add nothing

    def test_a_closing_day_without_a_year_is_read_from_the_day_the_job_was_saved(self):
        text, today = "Apply by 30 June.", date(2026, 12, 30)
        saved_in_june = SimpleNamespace(extracted_payload={}, extracted_text=text, created_at=datetime(2026, 6, 1, tzinfo=timezone.utc))
        found = posting_checks.closes(saved_in_june, today=today)
        self.assertEqual((found["on"], found["days_left"]), ("2026-06-30", -183))  # July 31, August 31, September 30, October 31, November 30, December 30
        saved_now = SimpleNamespace(extracted_payload={}, extracted_text="Apply by 5 January", created_at=datetime(2026, 12, 29, tzinfo=timezone.utc))
        self.assertEqual(posting_checks.closes(saved_now, today=today)["on"], "2027-01-05")

    def test_long_experience_reaches_the_top_levels(self):
        self.assertGreaterEqual(evaluation._candidate_rank(20), evaluation._seniority("Principal Engineer")[1])
        self.assertLess(evaluation._candidate_rank(6), evaluation._seniority("Director, Data")[1])
        for title, label in (("Associate Director", "Director"), ("Senior Associate", "Senior"), ("Associate Analyst", "Junior")):
            self.assertEqual(evaluation._seniority(title)[0], label)

    def test_a_refused_remote_and_part_words_are_not_matches(self):
        for text, found in (("This is not a remote role.", False), ("Remote work is not available", False), ("No remote option", False), ("Fully remote role", True),
                            ("Remote", True), ("Not only remote, but flexible", True), ("We do not pay for travel. Remote role", True), ("Remote, not hybrid", True),
                            ("Remote work is available", True), ("No bond | Remote", True), ("No relocation needed - remote", True), ("Not hybrid: fully remote", True),
                            ("Do not miss this remote opportunity", True), ("The remote position is under the CTO", True), ("No bond\nRemote", True),
                            ("This remote role is not for freshers", True), ("No service bond (remote)", True), ("Remote work is unavailable", False),
                            ("This is not a fully remote job", False), ("We do not offer remote work", False), ("Remote: No", False), ("Remote: No | Pune", False),
                            ("Non-remote role", False), ("Remote is currently not possible", False)):
            with self.subTest(text=text):
                self.assertEqual(kit.offers_remote(text), found)
        posting = SimpleNamespace(extracted_payload={}, extracted_text="No bond\nRemote", job_title="Analyst", company="Synthco", location="")
        found = kit.triage(posting, kit.clean_brief({"remote_ok": True}), today=date(2026, 12, 31))
        self.assertIn("Remote is mentioned", str(found))  # each line of a posting is read on its own
        self.assertFalse(kit.has_phrase("an international team", "intern"))
        self.assertTrue(kit.has_phrase("two interns join", "intern") and kit.has_phrase("service bond of 2 years", "service bond"))

    def test_a_job_not_found_page_is_not_open(self):
        for text, status in (("Job not found. Apply for other jobs here.", "closed"), ("Sorry, we couldn't find that job. Apply now for similar roles", "closed"),
                             ("The position you are looking for does not exist. Apply", "closed"), ("Backend Engineer. Apply now", "open"),
                             ("We found no better place to work. Apply now", "open")):
            page = SimpleNamespace(status=200, content=f"<html><body><p>{text}</p></body></html>".encode())
            with self.subTest(text=text), patch.object(job_sources.public_http, "robots_txt_allows", return_value=True), patch.object(job_sources, "get", return_value=page):
                self.assertEqual(job_sources.still_open("https://jobs.example.test/1")["status"], status)

    def test_an_interview_counts_as_moving_forward_after_a_rejection(self):
        rows = [{"application": {"stage": "rejected", "history": [{"stage": "applied", "on": "2026-10-01"}, {"stage": "interview", "on": "2026-10-10"},
                                                                  {"stage": "rejected", "on": "2026-10-20"}]}}] * 4 + [{"application": {"stage": "applied"}}] * 6
        found = kit.patterns([SimpleNamespace(extracted_payload=row) for row in rows])
        # Ten sent and four of them reached an interview: 40%. All four decided ones moved forward first: 100%.
        self.assertEqual((found["conversion_rate"], found["decided"], found["decided_rate"]), (40, 4, 100))
        rows[0:2] = [{"application": {"stage": "applied", "history": [{"stage": "interview", "on": "2026-10-10"}, {"stage": "applied", "on": "2026-10-11"}]}}] * 2
        found = kit.patterns([SimpleNamespace(extracted_payload=row) for row in rows])
        # Two put back from interview to applied and two rejected after an interview: 4 of 4 decided, never 4 of 2.
        self.assertEqual((found["conversion_rate"], found["decided"], found["decided_rate"]), (40, 4, 100))

    def test_the_lowest_pay_you_accept_is_not_given_away(self):
        resume = SimpleNamespace(pk=1, extracted_payload={"role": "Analyst", "skills": ["SQL"]}, extracted_text="Cut costs by 20% in one year for the team", file_name="cv", parser_status="parsed")
        analysis = SimpleNamespace(extracted_payload={}, extracted_text="", job_title="Analyst", company="Synthco", location="")
        found = extras.negotiation_points(analysis, resume, None, {"pay_floor": "2500000", "pay_currency": "INR"})
        self.assertNotIn("2500000", " ".join(point["say"] for point in found["points"]))
