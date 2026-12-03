"""UI2-002: every page is reachable from the sidebar within two clicks, and the sidebar lists each existing page once."""
import re

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import URLPattern, URLResolver, get_resolver

# Not pages a signed-in person browses to: sign-in flow, machine endpoints, files and redirects.
SKIP = re.compile(r"^/(api|admin|auth|health|media|static|accounts)/|^/(login|signup|signin|logout|phone|phone/approve|favicon\.ico|m|pair)/?$")  # /m/ and /pair/: the phone app, opened through ALFRED Link
LINK = re.compile(r'href="(/[^"#?]*)')


def page_paths(patterns=None, prefix=""):
    """Every parameter-free route, as a path."""
    for entry in patterns if patterns is not None else get_resolver().url_patterns:
        route = str(entry.pattern)
        if "<" in route or route.startswith("^"):
            continue
        if isinstance(entry, URLResolver):
            yield from page_paths(entry.url_patterns, prefix + route)
        elif isinstance(entry, URLPattern):
            yield "/" + prefix + route


class NavigationTests(TestCase):
    def setUp(self):
        self.client.force_login(get_user_model().objects.create_superuser("nav_synthetic", "nav@example.invalid", "unused-synthetic-pass-1"))

    def html(self, path):
        response = self.client.get(path)
        if response.status_code != 200 or "text/html" not in response.get("Content-Type", ""):
            return None
        return response.content.decode()

    def sidebar(self):
        page = self.html("/")
        nav = page[page.index('id="sidebarMenu"'):page.index("</nav>", page.index('id="sidebarMenu"'))]
        return re.findall(r'href="([^"]+)"', nav)

    def test_sidebar_entries_are_unique_and_each_opens_a_page(self):
        links = self.sidebar()
        self.assertEqual(len(links), len(set(links)), links)
        for link in links:
            with self.subTest(link=link):
                self.assertIsNotNone(self.html(link.split("#")[0]), link)

    def test_every_page_is_reachable_within_two_clicks_of_the_sidebar(self):
        pages = {path for path in page_paths() if not SKIP.search(path) and self.html(path) is not None}
        self.assertGreater(len(pages), 15)
        seen, frontier = set(), {link.split("#")[0] for link in self.sidebar()}
        for _ in range(2):
            seen |= frontier
            found = set()
            for path in frontier:
                found |= set(LINK.findall(self.html(path) or ""))
            frontier = found - seen
        seen |= frontier
        self.assertEqual(sorted(pages - seen), [])
