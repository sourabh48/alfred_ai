"""Owner 2026-12-23: the app must not be heavy. Static files are kept by the browser only at an address carrying their own hash, menu pages
fetched ahead of a click change nothing, and Chart.js loads only where a chart is."""
import gzip
import re
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.core.management import call_command
from django.db import connection
from django.http import HttpResponse
from django.test import RequestFactory, TestCase, override_settings
from django.test.utils import CaptureQueriesContext

from alfred_ai.middleware import WRITE_SQL
from alfred_ai.static_versions import KeptStaticFilesMiddleware, digest, version, versioned

ROOT = Path(__file__).resolve().parents[1]


class StaticVersionTests(TestCase):
    def test_every_static_address_in_a_template_gets_the_hash_of_its_file(self):
        now = version("js/app.js")
        self.assertRegex(now, r"^[0-9a-f]{12}$")
        self.assertEqual(versioned('<script src="/static/js/app.js?v=3.5.0"></script><i data-x="/static/js/app.js">'),
                         f'<script src="/static/js/app.js?v={now}"></script><i data-x="/static/js/app.js?v={now}">')
        self.assertEqual(versioned('"/static/js/no-such-file.js?v=1"'), '"/static/js/no-such-file.js?v=1"')
        page = self.client.get("/login/").content.decode()
        found = re.findall(r"""["']/static/([^"'?]+)(?:\?v=([^"']*))?["']""", page)
        self.assertTrue(found)
        self.assertEqual([(name, v) for name, v in found if v != version(name)], [])

    def test_only_the_current_hash_is_kept_and_only_changed_files_are_compressed_again(self):
        with TemporaryDirectory(prefix="alfred-static-") as folder, override_settings(STATIC_ROOT=folder, DEBUG=False):
            call_command("collectstatic", interactive=False, verbosity=0)
            packed = Path(folder, "js", "app.js.gz")
            self.assertEqual(gzip.decompress(packed.read_bytes()), Path(folder, "js", "app.js").read_bytes())
            with patch("whitenoise.compress.Compressor.compress", return_value=[]) as compress:
                call_command("collectstatic", interactive=False, verbosity=0)
            self.assertFalse([call for call in compress.call_args_list if str(call.args[0]).endswith("app.js")])
            serve = KeptStaticFilesMiddleware(lambda request: HttpResponse("page"))
            ask = lambda address, **extra: serve(RequestFactory().get(address, **extra))
            kept = ask(f"/static/js/app.js?v={version('js/app.js')}", headers={"Accept-Encoding": "gzip"})
            self.assertIn("immutable", kept["Cache-Control"]); self.assertEqual(kept["Content-Encoding"], "gzip"); kept.close()
            for address in ("/static/js/app.js", "/static/js/app.js?v=3.5.0"):
                other = ask(address); self.assertNotIn("immutable", other["Cache-Control"]); other.close()
            # A collected copy that is behind the templates is never kept for a year under the new hash.
            Path(folder, "js", "app.js").write_text("old copy", encoding="utf-8"); digest.cache_clear()
            behind = ask(f"/static/js/app.js?v={version('js/app.js')}"); self.assertNotIn("immutable", behind["Cache-Control"]); behind.close()
            self.assertEqual(ask("/anything/").content, b"page")

    def test_chart_library_loads_only_on_pages_with_a_chart(self):
        for path in (ROOT / "templates").rglob("*.html"):
            text = path.read_text(encoding="utf-8")
            if "<canvas" in text and "extends" in text:
                self.assertIn("chart.umd.min.js", text, path.name)
        self.assertNotIn("chart.umd.min.js", (ROOT / "templates" / "base.html").read_text(encoding="utf-8"))


class PrefetchTests(TestCase):
    def setUp(self):
        self.user = get_user_model().objects.create_user("prefetch_user", "prefetch@example.test", "pass")
        self.client.force_login(self.user)

    def test_fetching_a_menu_page_ahead_of_the_click_writes_no_record_and_asks_nobody(self):
        # The sign-in session's own last-seen time moves with every request, as before.
        menu = (ROOT / "templates" / "partials" / "sidebar.html").read_text(encoding="utf-8")
        pages = sorted({href.split("#")[0] for href in re.findall(r'class="nav-link[^>]*?href="(/[^"]*)"', menu)})
        self.assertGreater(len(pages), 15)
        self.client.get("/")  # first-visit rows, if any, are not the prefetch's doing
        for page in pages:
            with self.subTest(page), patch("socket.create_connection", side_effect=AssertionError("outside request")), \
                    patch("alfred_ai.services.usage_analytics.enabled", return_value=True), patch("alfred_ai.services.usage_analytics.record") as counted, \
                    CaptureQueriesContext(connection) as queries:
                response = self.client.get(page, headers={"Sec-Purpose": "prefetch"})
                self.assertIn(response.status_code, (200, 302, 403))
                counted.assert_not_called()
                self.assertEqual([q["sql"][:120] for q in queries if q["sql"].lstrip()[:7].upper().startswith(WRITE_SQL)
                                  and "django_session" not in q["sql"]], [])

    def test_a_saved_change_drops_pages_fetched_ahead(self):
        saved = self.client.post("/api/budgets/goals/", {"name": "Synthetic", "target_amount": "1000.00", "saved_amount": "0"}, content_type="application/json")
        self.assertIn(saved.status_code, (200, 201), saved.content[:200])
        self.assertEqual(saved.headers.get("Clear-Site-Data"), '"prefetchCache"')
        self.assertNotIn("Clear-Site-Data", self.client.get("/").headers)
