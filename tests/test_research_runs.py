"""Research Intelligence R3: planner, budgets, durable run (lease, retry, cancel, time limit, partial) and the owner-scoped
API. Every source and page is mocked; no model, network or Huey worker runs (synthetic accounts and questions)."""
from datetime import datetime, timedelta, timezone as dt_timezone
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.test import SimpleTestCase, TestCase
from django.utils import timezone
from rest_framework.test import APIClient

from apps.ml_engine.models import ResearchRun
from apps.ml_engine.services.research import pages, planner, providers, runner
from apps.ml_engine.services.research.evidence import Source
from apps.ml_engine.services.web_lookup import PrivateQuestion

NOW = datetime(2026, 12, 22, 9, tzinfo=dt_timezone.utc)


def found(url, provider="wikipedia_news", organisation="Synthetic Times", category="news"):
    return Source(title="Synthetic result", url=url, category=category, retrieved_at=NOW, excerpt="Synthetic snippet.",
                  organisation=organisation, provider=provider)


class FakeReasoner:
    def __init__(self, reply="", error=None):
        self.reply, self.error, self.payloads = reply, error, []

    def reason(self, payload, **kwargs):
        self.payloads.append(payload)
        if self.error:
            raise self.error
        return self.reply


class PlannerTests(SimpleTestCase):
    def test_plan_uses_a_fixed_menu_and_shows_the_blocked_search(self):
        tasks = planner.plan("What is the speed limit on national highways?")
        self.assertEqual([t["provider"] for t in tasks], ["web_search", "wikipedia_news"])
        self.assertTrue(all(t["status"] == "pending" and t["depth"] == 1 for t in tasks))
        self.assertIn("law_bns", [t["provider"] for t in planner.plan("What is the punishment for theft?")])
        self.assertIn("job_sites", [t["provider"] for t in planner.plan("How is the Java developer job market in Bengaluru?")])

    def test_model_wordings_are_checked_and_capped(self):
        model = FakeReasoner("1. Spring Boot 3 Java version\n- my salary is 20 lakh\nSpring Boot 3 Java version\n"
                             "Spring Boot support matrix\nJava 21 LTS end of support\nfourth query\nfifth query")
        tasks = planner.plan("Which Java version does Spring Boot 3 need?", reasoner=model)
        queries = [t["params"]["query"] for t in tasks if t["provider"] == "wikipedia_news"]
        self.assertEqual(queries, ["Which Java version does Spring Boot 3 need?", "Spring Boot 3 Java version",
                                   "Spring Boot support matrix", "Java 21 LTS end of support"])
        self.assertEqual(model.payloads[0]["sources"], [])  # the model sees only the owner's question

    def test_model_failure_falls_back_to_the_question(self):
        tasks = planner.plan("What is a repo rate?", reasoner=FakeReasoner(error=RuntimeError("engine down")))
        self.assertEqual([t["params"]["query"] for t in tasks if t["provider"] == "wikipedia_news"], ["What is a repo rate?"])

    def test_private_question_is_never_planned(self):
        with self.assertRaises(PrivateQuestion):
            planner.plan("Is my 5 lakh FD rate good?")

    def test_limits_are_bounded(self):
        self.assertEqual(planner.budget().max_paid_calls, 0)
        self.assertEqual(planner.budget({"max_page_reads": 12}).max_page_reads, 12)
        for bad in ({"max_page_reads": 13}, {"max_seconds": 0}, {"max_queries": "5"}, {"surprise": 1}, {"max_depth": True}, []):
            with self.subTest(bad), self.assertRaises(ValueError):
                planner.budget(bad)


class RunnerTests(TestCase):
    def setUp(self):
        self.enterContext(patch.dict("os.environ", {"ALFRED_TAVILY_API_KEY": ""}))  # never a real search from a test
        self.user = get_user_model().objects.create_user(username="research-owner", email="owner@example.com", password="x-synthetic-1")
        self.calls = []

    def make(self, tasks=None, **limits):
        run = ResearchRun.objects.create(user=self.user, question="What is a synthetic highway?",
                                         budget=planner.budget(limits).__dict__, tasks=tasks or [])
        return run

    def tasks(self, *names):
        return [planner.task(i, name, {"query": "What is a synthetic highway?"}) for i, name in enumerate(names, 1)]

    def provider(self, results):
        """results: provider name -> list of results or exceptions, used in order."""
        def fake(name, params, *, deadline=None):
            self.calls.append(name)
            outcome = results[name].pop(0) if isinstance(results[name], list) else results[name]
            if isinstance(outcome, Exception):
                raise outcome
            return outcome
        return patch.object(providers, "run", side_effect=fake)

    def go(self, run):
        runner.run(run.pk, reasoner=None)
        run.refresh_from_db()
        return run

    def test_complete_run_opens_pages_and_is_ready(self):
        run = self.make(self.tasks("wikipedia_news"))
        page = pages.Page("https://news.example/story", "Synthetic story", "Intro.\n" + "A synthetic highway is a test road. " * 10,
                          NOW, NOW, "hash", ())
        with self.provider({"wikipedia_news": [[found("https://news.example/story"), found("https://en.wikipedia.org/wiki/Synthetic", organisation="Wikimedia", category="reference")]]}), \
                patch.object(pages, "read_page", return_value=page) as read:
            run = self.go(run)
        self.assertEqual((run.status, run.error, run.stage), ("ready", "", "Done"))
        read.assert_called_once()  # Wikipedia already gave its full article
        story = next(s for s in run.sources if s["url"] == "https://news.example/story")
        self.assertTrue(story["opened"])
        self.assertIn("synthetic highway", story["excerpt"])
        self.assertEqual((story["organisation"], story["provider"]), ("Synthetic Times", "page_read"))
        self.assertEqual(run.usage["queries"], 2)
        self.assertEqual((run.lease_token, run.lease_until), ("", None))

    def test_blocked_source_is_reported_and_spends_nothing(self):
        run = self.make(self.tasks("web_search", "wikipedia_news"), max_depth=1)
        with self.provider({"web_search": providers.ProviderBlocked("no_tavily_key"),
                            "wikipedia_news": [[found("https://news.example/a")]]}):
            run = self.go(run)
        self.assertEqual(run.status, "partial")
        self.assertEqual(run.tasks[0]["status"], "blocked")
        self.assertEqual(run.usage["queries"], 1)
        self.assertEqual(runner.payload(run)["blocked"], ["no_tavily_key"])

    def test_temporary_failure_is_retried_and_permanent_is_not(self):
        run = self.make(self.tasks("wikipedia_news", "job_sites"), max_depth=1, max_retries=2)
        with self.provider({"wikipedia_news": [providers.ProviderFailed("timeout"), [found("https://news.example/a")]],
                            "job_sites": [providers.ProviderFailed("malformed_response")]}):
            run = self.go(run)
        first, second = run.tasks
        self.assertEqual((first["status"], first["attempts"]), ("ok", 2))
        self.assertEqual((second["status"], second["attempts"], second["error"]), ("failed", 1, "malformed_response"))
        self.assertEqual(run.status, "partial")

    def test_retries_stop_at_the_limit(self):
        run = self.make(self.tasks("wikipedia_news"), max_depth=1, max_retries=1)
        with self.provider({"wikipedia_news": [providers.ProviderFailed("timeout")] * 5}):
            run = self.go(run)
        self.assertEqual((run.tasks[0]["attempts"], run.tasks[0]["status"]), (2, "failed"))
        self.assertEqual((run.status, run.error), ("failed", "no_sources"))

    def test_query_spend_and_source_limits(self):
        run = self.make(self.tasks("wikipedia_news", "wikipedia_news", "wikipedia_news", "job_sites"), max_depth=1, max_queries=2, max_sources=3)
        many = [found(f"https://news.example/{i}") for i in range(5)]
        with self.provider({"wikipedia_news": [many, many[:1], many[:1]], "job_sites": [[]]}):
            run = self.go(run)
        self.assertEqual([t["status"] for t in run.tasks], ["ok", "ok", "skipped", "skipped"])
        self.assertEqual([t["error"] for t in run.tasks][2:], ["query_limit", "query_limit"])
        self.assertEqual(len(run.sources), 3)
        run = self.make([planner.task(1, "google_places_nearby", {"latitude": 1, "longitude": 2})], max_depth=1)
        with self.provider({"google_places_nearby": [[]]}), patch.dict("os.environ", {"TRAVEL_GOOGLE_MAPS_API_KEY": "synthetic-key"}):
            run = self.go(run)
        self.assertEqual((run.tasks[0]["status"], run.tasks[0]["error"]), ("skipped", "spend_limit"))
        self.assertNotIn("google_places_nearby", self.calls)

    def test_page_reads_are_limited_and_failures_kept(self):
        run = self.make(self.tasks("wikipedia_news"), max_page_reads=1)
        with self.provider({"wikipedia_news": [[found("https://a.example/1"), found("https://b.example/2")]]}), \
                patch.object(pages, "read_page", side_effect=pages.PageError("robots_refused")):
            run = self.go(run)
        reads = [t for t in run.tasks if t["provider"] == "page_read"]
        self.assertEqual([(t["status"], t["error"]) for t in reads], [("failed", "robots_refused")])
        self.assertEqual(run.status, "partial")
        self.assertFalse(any(s.get("opened") for s in run.sources))

    def test_cancel_between_tasks_keeps_what_was_found(self):
        run = self.make(self.tasks("wikipedia_news", "job_sites"), max_depth=1)

        def first(*args, **kwargs):
            ResearchRun.objects.filter(pk=run.pk).update(cancel_requested=True)
            return [found("https://news.example/a")]
        with patch.object(providers, "run", side_effect=first) as call:
            run = self.go(run)
        self.assertEqual(call.call_count, 1)
        self.assertEqual((run.status, run.stage), ("cancelled", "Cancelled"))
        self.assertEqual([t["status"] for t in run.tasks], ["ok", "cancelled"])
        self.assertEqual(len(run.sources), 1)

    def test_cancel_before_a_worker_starts(self):
        run = self.make(self.tasks("wikipedia_news"))
        other = get_user_model().objects.create_user(username="someone-else", email="other@example.com", password="x-synthetic-2")
        self.assertFalse(runner.cancel(other, run.pk))
        self.assertTrue(runner.cancel(self.user, run.pk))
        run.refresh_from_db()
        self.assertEqual(run.status, "cancelled")
        with self.provider({}):
            self.assertEqual(runner.run(run.pk, reasoner=None), "already_claimed_or_finished")

    def test_time_limit_ends_partial(self):
        run = self.make(self.tasks("wikipedia_news", "job_sites"), max_depth=1, max_seconds=60)
        shift, real_now = [timedelta(0)], timezone.now

        def slow(*args, **kwargs):
            shift[0] = timedelta(seconds=120)  # this call took two minutes
            return [found("https://news.example/a")]
        with patch.object(providers, "run", side_effect=slow), patch.object(runner.timezone, "now", side_effect=lambda: real_now() + shift[0]):
            run = self.go(run)
        self.assertEqual((run.status, run.error), ("partial", "time_limit"))
        self.assertEqual(run.tasks[1]["status"], "skipped")

    def test_lease_held_elsewhere_and_resume_after_crash(self):
        tasks = self.tasks("wikipedia_news", "job_sites")
        tasks[0].update(status="ok", found=1)
        run = self.make(tasks, max_depth=1)
        run.sources = [found("https://news.example/a").as_dict()]
        run.status, run.lease_token, run.lease_until = "running", "other", timezone.now() + timedelta(minutes=1)
        run.save()
        with self.provider({"job_sites": [[found("https://jobs.example/1", provider="job_sites")]]}):
            self.assertEqual(runner.run(run.pk, reasoner=None), "already_claimed_or_finished")
            ResearchRun.objects.filter(pk=run.pk).update(lease_until=timezone.now() - timedelta(seconds=1))
            with patch.object(runner, "dispatch") as dispatch:
                self.assertEqual(runner.resume_due(), 1)
            dispatch.assert_called_once_with(run.pk)
            run = self.go(run)
        self.assertEqual(self.calls, ["job_sites"])  # finished work is not repeated
        self.assertEqual((run.status, len(run.sources)), ("ready", 2))

    def test_too_many_restarts_fail(self):
        run = self.make(self.tasks("wikipedia_news"))
        ResearchRun.objects.filter(pk=run.pk).update(attempts=runner.MAX_ATTEMPTS)
        with self.provider({}):
            run = self.go(run)
        self.assertEqual((run.status, run.error), ("failed", "too_many_restarts"))

    def test_planning_happens_in_the_worker(self):
        run = self.make()
        with self.provider({"web_search": providers.ProviderBlocked("no_tavily_key"), "wikipedia_news": [[]]}):
            run = self.go(run)
        self.assertEqual([t["provider"] for t in run.tasks], ["web_search", "wikipedia_news"])
        self.assertEqual((run.status, run.error), ("failed", "no_sources"))

    def test_best_passage_prefers_matching_words(self):
        text = "Unrelated opening words. " * 40 + "The synthetic highway fuel stop opens at five." + " Filler." * 100
        self.assertIn("synthetic highway fuel stop", runner.best_passage(text, "When does the synthetic highway fuel stop open?"))


class ResearchAPITests(TestCase):
    def setUp(self):
        self.enterContext(patch.dict("os.environ", {"ALFRED_TAVILY_API_KEY": ""}))  # never a real search from a test
        users = get_user_model().objects
        self.owner = users.create_user(username="research-api-owner", email="api-owner@example.com", password="x-synthetic-3")
        self.other = users.create_user(username="research-api-other", email="api-other@example.com", password="x-synthetic-4")
        self.client = APIClient()
        self.client.force_authenticate(self.owner)
        dispatch = patch.object(runner, "dispatch")
        self.dispatch = dispatch.start()
        self.addCleanup(dispatch.stop)

    def test_start_list_read_and_cancel(self):
        response = self.client.post("/api/ai/research/", {"question": "What is a synthetic highway?", "limits": {"max_page_reads": 2}}, format="json")
        self.assertEqual(response.status_code, 202)
        run = response.json()["run"]
        self.dispatch.assert_called_once_with(run["id"])
        self.assertEqual((run["status"], run["budget"]["max_page_reads"]), ("queued", 2))
        self.assertEqual([r["id"] for r in self.client.get("/api/ai/research/").json()["runs"]], [run["id"]])
        self.assertEqual(self.client.get(f"/api/ai/research/{run['id']}/").json()["run"]["question"], "What is a synthetic highway?")
        cancelled = self.client.post(f"/api/ai/research/{run['id']}/", {"operation": "cancel"}, format="json").json()
        self.assertEqual(cancelled["run"]["status"], "cancelled")

    def test_private_or_bad_requests_are_refused(self):
        for body in ({"question": "Is my 5 lakh FD rate good?"}, {"question": "What is the PAN of Asha?"}, {"question": ""},
                     {"question": "What is a highway?", "limits": {"max_paid_calls": 99}}, {"question": "x", "extra": 1}, {}):
            with self.subTest(body):
                self.assertEqual(self.client.post("/api/ai/research/", body, format="json").status_code, 400)
        self.assertFalse(ResearchRun.objects.exists())
        self.dispatch.assert_not_called()

    def test_owner_isolation(self):
        theirs = ResearchRun.objects.create(user=self.other, question="What is a synthetic highway?")
        self.assertEqual(self.client.get(f"/api/ai/research/{theirs.pk}/").status_code, 404)
        self.assertEqual(self.client.post(f"/api/ai/research/{theirs.pk}/", {"operation": "cancel"}, format="json").status_code, 404)
        self.assertEqual(self.client.get("/api/ai/research/").json()["runs"], [])
        theirs.refresh_from_db()
        self.assertFalse(theirs.cancel_requested)

    def test_active_run_cap(self):
        for _ in range(runner.ACTIVE_LIMIT):
            self.assertEqual(self.client.post("/api/ai/research/", {"question": "What is a highway?"}, format="json").status_code, 202)
        self.assertEqual(self.client.post("/api/ai/research/", {"question": "What is a highway?"}, format="json").status_code, 429)

    def test_sign_in_required_and_reset_removes_runs(self):
        self.assertIn(APIClient().get("/api/ai/research/").status_code, (401, 403))
        ResearchRun.objects.create(user=self.owner, question="What is a synthetic highway?")
        from apps.users.services import clear_user_fed_data
        self.assertEqual(clear_user_fed_data(self.owner)["research_runs"], 1)
        self.assertFalse(ResearchRun.objects.filter(user=self.owner).exists())
