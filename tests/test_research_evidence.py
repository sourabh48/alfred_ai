"""Research Intelligence R1: claim statuses, independent sources, freshness by kind and worded confidence (synthetic)."""
from datetime import datetime, timedelta, timezone

from django.test import SimpleTestCase

from apps.ml_engine.services.research.evidence import STATUSES, Claim, Source, assess, independent, site

NOW = datetime(2026, 12, 22, 12, tzinfo=timezone.utc)


def source(url, *, days=1, category="unknown", excerpt="", organisation="", published=True):
    when = NOW - timedelta(days=days)
    return Source(title="Synthetic page", url=url, category=category, retrieved_at=NOW,
                  published_at=when if published else None, excerpt=excerpt, organisation=organisation)


class ResearchEvidenceTests(SimpleTestCase):
    def status(self, claim):
        return assess(claim, NOW).status

    def test_registrable_site(self):
        self.assertEqual(site("https://www.example.co.in/a"), "example.co.in")
        self.assertEqual(site("https://docs.example.com/x"), "example.com")
        self.assertEqual(site("https://tn.gov.in/x"), "tn.gov.in")

    def test_every_status_is_reachable(self):
        a, b = source("https://alpha.example/1", excerpt="One wording."), source("https://beta.example/2", excerpt="Another wording.")
        cases = {
            "VERIFIED": Claim("x", supporting=[a, b]),
            "SINGLE_SOURCE": Claim("x", supporting=[a]),
            "UNVERIFIED": Claim("x"),
            "CONFLICTING": Claim("x", supporting=[a], contradicting=[b]),
            "OUTDATED": Claim("x", kind="opening_hours", supporting=[source("https://alpha.example/1", days=40)]),
            "INFERRED": Claim("x", inferred=True),
            "PARTIALLY_VERIFIED": Claim("x", kind="government_rule", supporting=[a, b]),
        }
        for expected, claim in cases.items():
            with self.subTest(expected):
                self.assertEqual(self.status(claim), expected)
        self.assertEqual(set(cases), set(STATUSES))

    def test_copies_count_once(self):
        same_site = [source("https://alpha.example/1"), source("https://www.alpha.example/2")]
        same_org = [source("https://alpha.example/1", organisation="Google"), source("https://beta.example/2", organisation="google")]
        story = "The synthetic highway stop opens at five in the morning every day of the week"
        syndicated = [source("https://alpha.example/1", excerpt=story), source("https://beta.example/2", excerpt=story + " says a report.")]
        for sources in (same_site, same_org, syndicated):
            with self.subTest(sources[0].url):
                result = assess(Claim("x", supporting=sources), NOW)
                self.assertEqual((result.status, result.independent_sources), ("SINGLE_SOURCE", 1))
                self.assertIn("counts once", " ".join(result.reasons))
        self.assertEqual(len(independent(same_site + [source("https://gamma.example/3", excerpt="Different words here.")])), 2)

    def test_authority_needed_for_some_kinds(self):
        official = source("https://transport.example.gov.in/rule", category="official")
        news = source("https://news.example/rule", category="news")
        self.assertEqual(self.status(Claim("x", kind="government_rule", supporting=[official, news])), "VERIFIED")
        self.assertEqual(self.status(Claim("x", kind="general", supporting=[news, source("https://blog.example/r")])), "VERIFIED")

    def test_freshness_depends_on_kind(self):
        forty_days = [source("https://alpha.example/1", days=40), source("https://beta.example/2", days=40, excerpt="Other text.")]
        self.assertEqual(self.status(Claim("x", kind="opening_hours", supporting=forty_days)), "OUTDATED")
        self.assertEqual(self.status(Claim("x", kind="general", supporting=forty_days)), "VERIFIED")
        old_law = [source("https://law.example.gov.in/bns", days=900, category="official")]
        self.assertEqual(self.status(Claim("x", kind="law", supporting=old_law)), "SINGLE_SOURCE")
        outdated = assess(Claim("x", kind="opening_hours", supporting=forty_days), NOW)
        self.assertIn("2026-11-12", outdated.reasons[0])

    def test_one_recent_source_with_stale_others(self):
        claim = Claim("x", kind="fuel_price", supporting=[source("https://alpha.example/1", days=1),
                                                          source("https://beta.example/2", days=10, excerpt="Old text.")])
        result = assess(claim, NOW)
        self.assertEqual(result.status, "SINGLE_SOURCE")
        self.assertIn("older than 2 days", " ".join(result.reasons))

    def test_stale_contradiction_does_not_conflict(self):
        claim = Claim("x", kind="opening_hours", supporting=[source("https://alpha.example/1")],
                      contradicting=[source("https://beta.example/2", days=90)])
        self.assertEqual(self.status(claim), "SINGLE_SOURCE")

    def test_undated_sources(self):
        undated = Source("Synthetic", "https://alpha.example/1")
        self.assertEqual(self.status(Claim("x", supporting=[undated])), "UNVERIFIED")
        result = assess(Claim("x", supporting=[source("https://alpha.example/1", published=False)]), NOW)
        self.assertEqual(result.status, "SINGLE_SOURCE")
        self.assertIn("no publication date", " ".join(result.reasons))

    def test_confidence_is_words_never_a_probability(self):
        for claim in (Claim("x", supporting=[source("https://alpha.example/1")]), Claim("x"), Claim("x", inferred=True)):
            result = assess(claim, NOW)
            self.assertTrue(result.reasons and result.strength)
            self.assertNotRegex(" ".join(result.reasons) + result.strength, r"%|\b0\.\d|probab")
