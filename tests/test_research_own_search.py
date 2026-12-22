"""ALFRED's own on-PC search over listed sites (owner 2026-12-23), with every page read faked (synthetic sites)."""
from datetime import datetime, timezone
from pathlib import Path
import tempfile
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.test import TestCase

from alfred_ai.services import personal_keys
from apps.ml_engine.services.research import own_index, pages, planner, runner

NOW = datetime(2026, 12, 20, tzinfo=timezone.utc)
QUESTION = "What is the synthetic permit fee?"
SITE = {
    "https://a.example/stable/": ("https://a.example/6.1/", "Synthetic permits home.",
                                  ["https://a.example/6.1/fee", "https://a.example/6.1/rules#part", "https://a.example/6.1/hours",
                                   "https://a.example/6.1/form.pdf", "https://a.example/6.1/list?page=2", "https://elsewhere.example/x",
                                   "https://a.example/6.1/private"]),
    "https://a.example/6.1/fee": (None, "The synthetic permit fee is 40 units.", []),
    "https://a.example/6.1/rules": (None, "Each synthetic permit fee is paid before the permit is issued.", []),
    "https://a.example/6.1/hours": (None, "The synthetic permit fee counter opens on weekdays.", []),
}


def read(url, *, deadline=None, links=False, robots=None):
    if url not in SITE:
        raise pages.PageError("robots_refused")
    moved, text, found = SITE[url]
    return pages.Page(moved or url, "Synthetic permit fee", text, NOW, None, "hash", links=tuple(found))


class OwnSearchTests(TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(folder.cleanup)
        for target, name, value in ((own_index, "_path", lambda: Path(folder.name) / "index.sqlite3"), (own_index, "PAUSE", 0),
                                    (pages, "read_page", read)):
            patcher = patch.object(target, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)
        self.enterContext(patch.dict("os.environ", {"ALFRED_TAVILY_API_KEY": "synthetic-tavily", "TRAVEL_GOOGLE_MAPS_API_KEY": ""}))
        users = get_user_model().objects
        self.user = users.create_user(username="own", email="own@example.com", password="x-synthetic-1")
        self.other = users.create_user(username="other", email="other@example.com", password="x-synthetic-2")

    def test_reads_only_under_the_listed_address_and_searches_only_for_its_owner(self):
        own_index.add(self.user.pk, "a.example/stable/")
        self.assertEqual(own_index.crawl(seconds=20), 5)  # the home page, three pages under where it moved, one refused
        self.assertEqual([(s["pages"], s["waiting"]) for s in own_index.sites(self.user.pk)], [(4, 0)])
        found = own_index.search(self.user.pk, QUESTION)
        self.assertIn("https://a.example/6.1/fee", [f["url"] for f in found])
        self.assertEqual((own_index.search(self.other.pk, QUESTION), own_index.sites(self.other.pk)), ([], []))
        self.assertEqual(own_index.search(self.user.pk, "unrelated volcano chemistry"), [])
        site = own_index.sites(self.user.pk)[0]["id"]
        self.assertFalse(own_index.remove(self.other.pk, site))
        self.assertTrue(own_index.remove(self.user.pk, site))
        self.assertEqual(own_index.search(self.user.pk, QUESTION), [])

    def test_close_matches_from_your_sites_save_the_web_search(self):
        own_index.add(self.user.pk, "https://a.example/stable/")
        own_index.crawl(seconds=20)
        with personal_keys.acting_for(self.user):
            self.assertEqual([t["provider"] for t in planner.plan(QUESTION)][:2], ["own_sites", "web_search"])
        with personal_keys.acting_for(self.other):
            self.assertEqual(planner.plan(QUESTION)[0]["provider"], "web_search")
        with patch.object(runner, "dispatch"), patch("apps.ml_engine.services.web_lookup.search", return_value=[]), \
                patch("apps.ml_engine.services.research.providers.public_http.request") as web:
            run = runner.start(self.user, QUESTION)
            runner.run(run.pk, reasoner=None)
        web.assert_not_called()
        run.refresh_from_db()
        self.assertEqual({t["provider"]: (t["status"], t["error"]) for t in run.tasks}["web_search"], ("skipped", "own_sites_enough"))
        self.assertEqual(run.status, "ready")
        self.assertTrue(any("40 units" in c["text"] for c in run.claims))

    def test_site_list_api_is_private_to_each_person(self):
        url = "/api/ai/research/sites/"
        self.assertIn(self.client.get(url).status_code, (401, 403))
        self.client.force_login(self.user)
        self.assertEqual(self.client.post(url, {"url": "http://127.0.0.1/"}, content_type="application/json").status_code, 400)
        added = self.client.post(url, {"url": "a.example/stable/"}, content_type="application/json").json()["sites"]
        self.assertEqual([(s["url"], s["waiting"]) for s in added], [("https://a.example/stable/", 1)])
        self.client.force_login(self.other)
        self.assertEqual(self.client.get(url).json(), {"sites": []})
        self.assertEqual(self.client.post(url, {"remove": added[0]["id"]}, content_type="application/json").status_code, 404)
        self.assertEqual(len(self.client.post(url, {"starter": True}, content_type="application/json").json()["sites"]), len(own_index.STARTER))
