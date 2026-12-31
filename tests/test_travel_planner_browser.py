import os
from contextlib import nullcontext
from pathlib import Path
import threading
import unittest
from datetime import timedelta
from tempfile import TemporaryDirectory
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.contrib.staticfiles.testing import StaticLiveServerTestCase
from django.core.cache import cache
from django.core.handlers.base import BaseHandler
from django.db import connection
from django.test import override_settings
from django.utils import timezone

from apps.mobility.models import TravelPlan
from apps.mobility.services.travel_research import run_research
from apps.mobility.services.travel.cache import query
from apps.mobility.services.travel.providers.base import ProviderResult
from tests.test_travel_planner import weather_fixture
from tests import test_document_review_browser as browser_support
from scripts.exercise_materialized_cache_traffic import _offline_fixture_patches


@unittest.skipUnless(browser_support.RUN_BROWSER_TESTS, "Set ALFRED_RUN_BROWSER_TESTS=true.")
class TravelPlannerBrowserTests(StaticLiveServerTestCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        from selenium import webdriver
        from selenium.webdriver.common.by import By
        from selenium.webdriver.support.ui import WebDriverWait
        cls.By = By
        cls.browser = browser_support.DocumentReviewBrowserTests._create_driver(webdriver)
        from selenium.common.exceptions import StaleElementReferenceException
        # A card re-rendered between finding and reading it is looked up again, as in the user-data class.
        cls.wait = WebDriverWait(cls.browser, 45, ignored_exceptions=(StaleElementReferenceException,))
        cls.pending = 0
        cls.lock = threading.Lock()
        # As in UserDataBrowserTests: a direct run on one shared in-memory SQLite connection takes requests in turn.
        shared_memory = connection.vendor == "sqlite" and connection.creation.is_in_memory_db(str(connection.settings_dict["NAME"]))
        turn = threading.Lock() if shared_memory else nullcontext()
        original = BaseHandler.get_response
        def tracked(handler, request):
            with cls.lock: cls.pending += 1
            try:
                with turn: return original(handler, request)
            finally:
                with cls.lock: cls.pending -= 1
        tracker = patch.object(BaseHandler, "get_response", tracked)
        tracker.start(); cls.addClassCleanup(tracker.stop)

    @classmethod
    def tearDownClass(cls):
        if getattr(cls, "browser", None): cls.browser.quit()
        super().tearDownClass()

    def setUp(self):
        self.browser.execute_cdp_cmd("Emulation.clearDeviceMetricsOverride", {})
        self.browser.set_window_size(1440, 1100)
        # Its own limits folder, or attempts by other tests on this PC count here too.
        self.enterContext(override_settings(ALFRED_ABUSE_THROTTLE_DIR=str(Path(self.enterContext(
            TemporaryDirectory(prefix="alfred-planner-limits-", ignore_cleanup_errors=True))) / "runtime-limits")))
        cache.clear()
        self.offline = _offline_fixture_patches()
        self.addCleanup(self.offline.close)
        self.user = get_user_model().objects.create_user("planner_browser",password="Test12345!",city="Bengaluru")
        self.client.force_login(self.user)
        def route_fixture(provider, parameters, **kwargs):
            if provider.category != "routing":
                return query(provider, parameters, **kwargs)
            now = timezone.now()
            return ProviderResult(provider.name, provider.category, success=True, status="ok", freshness="LIVE",
                confidence="LIKELY", source_url="https://www.google.com/maps", retrieved_at=now.isoformat(),
                expires_at=(now+timedelta(days=1)).isoformat(), payload={"routes":[{
                    "distance_km":250, "duration_hours":5,
                    "geometry":{"type":"LineString", "coordinates":[parameters["start"],parameters["end"]]}}]})
        for target, kw in [
            ("apps.mobility.services.travel_research.dispatch", {"side_effect":run_research}),
            ("apps.mobility.services.travel.research.weather_result", {"side_effect":weather_fixture}),
            ("apps.mobility.services.travel.research.query", {"side_effect":route_fixture}),
            ("apps.mobility.services.travel.cache.query", {"side_effect":route_fixture}),  # routing goes through the free-first fallback chain
            ("apps.mobility.services.travel.providers.base.request", {"side_effect":AssertionError("Browser tests must mock providers")}),
            ("apps.mobility.planner_views.map_configuration", {"return_value":{"provider":"openstreetmap","tile_url":"","attribution":"Fixture map","attribution_url":"https://www.openstreetmap.org/copyright"}}),
            ("apps.mobility.services.travel.providers.places.GoogleDestinations.unavailable_reason", {"return_value":""}),
            ("apps.mobility.services.travel.providers.places.GoogleDestinations.fetch", {"return_value":({"places":[
                {"id":"t42","displayName":{"text":"Talakadu"},"location":{"latitude":12.18,"longitude":77.03}},
                {"id":"t43","displayName":{"text":"Chikmagalur"},"location":{"latitude":13.32,"longitude":75.77}},
                {"id":"t44","displayName":{"text":"Belur"},"location":{"latitude":13.16,"longitude":75.87}}]},"fixture-hash")})]:
            p=patch(target,**kw);p.start();self.addCleanup(p.stop)
        self.browser.get(self.live_server_url+"/login/")
        self.browser.add_cookie({"name":"sessionid","value":self.client.cookies["sessionid"].value,"path":"/"})
        self.artifacts=Path(os.environ.get("ALFRED_BROWSER_ARTIFACT_DIR","artifacts/browser"))/"travel-planner"
        self.artifacts.mkdir(parents=True,exist_ok=True)

    def tearDown(self):
        import json
        self.browser.save_screenshot(str(self.artifacts/(self._testMethodName+".png")))
        (self.artifacts/(self._testMethodName+"-console.json")).write_text(json.dumps(self.browser.get_log("browser"),indent=2),encoding="utf-8")
        self.browser.get("about:blank")
        self.wait.until(lambda _: self.pending == 0)
        super().tearDown()

    def assert_hidden(self, by, value):
        self.assertFalse(self.browser.find_element(by, value).is_displayed())

    def text(self, ident): return self.browser.find_element(self.By.ID,ident).text

    def test_automatic_shortlist_photo_on_each_card_and_mobile_review(self):
        image = "data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+jRZkAAAAASUVORK5CYII="
        turned_away = []
        def photo(provider, parameters, **kwargs):
            if provider.category == "photos":
                if not turned_away:  # owner check 2026-11-19: a photo turned away while another loads is retried, not lost
                    turned_away.append(parameters)
                    return ProviderResult(provider.name, "photos", error="provider_busy_or_backoff")
                return ProviderResult(provider.name, "photos", success=True, payload={"count": 2, "index": parameters["index"], "image": image, "authors": [{"name": "Synthetic photo credit", "url": "https://example.com/credit"}]})
            return query(provider, parameters, **kwargs)
        with patch("apps.mobility.planner_views.query", side_effect=photo):
            self.browser.get(self.live_server_url+"/mobility/")
            self.assertFalse(self.browser.find_elements(self.By.ID, "plannerGallery"))  # no separate gallery any more
            self.wait.until(lambda _: self.browser.find_element(self.By.ID,"plannerSend").is_enabled())
            self.send("I have a 2 day holiday. Plan a trip from Bengaluru.")
            self.wait.until(lambda _: any(b.is_enabled() for b in self.browser.find_elements(self.By.CSS_SELECTOR, '.travel-candidate [data-planner-message^="Choose "]')))
            # The photo sits at the top of each suggestion card, with its credit.
            self.wait.until(lambda _: self.browser.execute_script(
                "const cards = [...document.querySelectorAll('.travel-candidate')];"
                "return cards.length > 0 && cards.every(c => c.querySelector(':scope > .travel-card-photo:first-child img'));"))
            self.assertEqual(len(turned_away), 1)
            # Weekend ideas would only repeat the trip's own cards, so they step aside (owner, 2026-11-19).
            self.wait.until(lambda _: 'Ideas for your free weekend' not in self.text('plannerSuggestions'))
            first = self.browser.find_element(self.By.CSS_SELECTOR, '#plannerCandidates .travel-candidate .travel-card-photo')
            self.assertIn('Synthetic photo credit', first.text)
            self.assertTrue(first.find_element(self.By.TAG_NAME, 'img').get_attribute('alt'))
            self.browser.execute_script("document.querySelector('.travel-candidate').scrollIntoView()")
            self.browser.save_screenshot(str(self.artifacts/'workflow-card-photos.png'))
            self.click('.travel-candidate [data-planner-message^="Choose "]')
            self.wait.until(lambda _: self.browser.find_element(self.By.ID,'plannerItinerary').is_displayed())
            self.assertIn('draft is ready',self.text('plannerNextStep'))
            self.browser.set_window_size(390,844)
            self.assertTrue(self.browser.execute_script('return document.documentElement.scrollWidth <= window.innerWidth'))
            self.browser.save_screenshot(str(self.artifacts/'workflow-mobile.png'))
            self.browser.set_window_size(1440,1100)

    def test_minimal_settings_and_assistant_controls(self):
        self.browser.get(self.live_server_url+'/settings/')
        self.wait.until(lambda _: self.browser.find_elements(self.By.ID,'settingsGemini'))
        self.assertFalse(self.browser.find_elements(self.By.ID,'privateMemoryPanel'))  # memory runs by itself; its tools are in App health
        # Font Awesome icons: a fixed one on Save key, and one added from the label of a plain button, without changing its words.
        self.assertTrue(self.browser.find_elements(self.By.CSS_SELECTOR,'#memoryReasoningKeyForm .fa-key'))
        self.wait.until(lambda _: self.browser.find_elements(self.By.CSS_SELECTOR,'#memoryReasoningForm button .alfred-btn-icon.fa-floppy-disk'))
        self.assertEqual(self.browser.find_element(self.By.CSS_SELECTOR,'#memoryReasoningForm button').text.strip(),'Save Gemini settings')
        self.assertFalse(self.browser.find_elements(self.By.ID,'alfredSessionTimer'))
        self.assert_hidden(self.By.ID, 'travelPreferenceForm')
        self.browser.get(self.live_server_url+'/settings/#memory-'+'a'*32)  # citations saved before the move still open the memory
        self.wait.until(lambda _: self.browser.current_url.endswith('/settings/diagnostics/#memory-'+'a'*32))
        self.assertTrue(self.browser.find_element(self.By.ID,'memoryHealth').get_attribute('open'))
        self.browser.get(self.live_server_url+'/ai/insights/')
        self.wait.until(lambda _: self.browser.find_elements(self.By.ID,'intelligenceQuery'))
        self.assertTrue(self.browser.find_element(self.By.ID,'intelligenceQuery').is_displayed())
        self.assert_hidden(self.By.ID, 'intelligenceStatement')  # a picker shows only for the place it belongs to
        self.browser.save_screenshot(str(self.artifacts/'assistant-minimal.png'))

    def test_research_search_history_and_optional_notes(self):
        from apps.investments.models import ResearchSearch, Investment
        from apps.investments.services.research_packet import build_packet
        from tests.test_research_packet import _fund, _prices, RISING
        packet=build_packet('SYNTH.NS',_fund(),_prices(RISING))
        with patch('apps.investments.research_views._packet',return_value=(packet,None)):
            self.browser.get(self.live_server_url+'/investments/')
            self.wait.until(lambda _: self.browser.find_elements(self.By.ID,'researchPacketSymbol'))
            self.assert_hidden(self.By.ID, 'researchDecisionForm')
            self.browser.find_element(self.By.ID,'researchPacketSymbol').send_keys('SYNTH.NS')
            self.click('#researchPacketForm button[type=submit]')
            self.wait.until(lambda _: 'SYNTH.NS' in self.text('researchSearches'))
            self.assertIn('not a real-time trading quote',self.text('researchPacket'))
            self.assertEqual(ResearchSearch.objects.filter(user=self.user).count(),1)
            self.assertFalse(Investment.objects.filter(user=self.user).exists())
            self.browser.save_screenshot(str(self.artifacts/'research-searches.png'))
            self.click('#researchSearchClear')
            self.wait.until(lambda _: 'No journal entry is required' in self.text('researchSearches'))
            self.assertFalse(ResearchSearch.objects.filter(user=self.user).exists())

    def test_charts_follow_theme_and_reduced_motion(self):
        self.browser.get(self.live_server_url+'/dashboard/')
        self.wait.until(lambda _: self.browser.execute_script('return !!window.Chart && Object.keys(Chart.instances).length>0'))
        self.browser.execute_script('styleCharts(false)')
        before=self.browser.execute_script('return chartTheme.surface')
        self.browser.execute_script('styleCharts(true)')
        self.assertNotEqual(before,self.browser.execute_script('return chartTheme.surface'))
        self.browser.execute_cdp_cmd('Emulation.setEmulatedMedia',{'features':[{'name':'prefers-reduced-motion','value':'reduce'}]})
        self.browser.execute_script('styleCharts(true)')
        self.assertEqual(self.browser.execute_script('return Chart.defaults.animation.duration'),0)
        self.browser.execute_cdp_cmd('Emulation.setEmulatedMedia',{'features':[{'name':'prefers-reduced-motion','value':'no-preference'}]})
        self.browser.execute_script('styleCharts(false)')
        self.assertEqual(self.browser.execute_script('return Chart.defaults.animation.duration'),600)  # --t-chart
        self.browser.execute_cdp_cmd('Emulation.setEmulatedMedia',{'features':[{'name':'prefers-reduced-motion','value':'reduce'}]})

    def test_motorcycle_restriction_review_status_retry_conflict_withdrawal_and_expiry(self):
        from copy import deepcopy
        from django.http import JsonResponse
        from apps.mobility.models import TravelResearchSession
        from apps.mobility.services.travel_conversation import new_session
        from apps.mobility.services.travel_discovery import candidates_for, fact
        from apps.mobility.services.travel_itinerary import build_itinerary
        from apps.mobility.services.travel.mapping import map_features
        from apps.mobility.services.travel.restrictions import _identity
        from apps.expenses.models import BankAccount, Expense
        from apps.investments.models import Investment
        from apps.loans.models import Loan
        from tests.test_travel_route_choices import route_fixture
        from selenium.webdriver.support.ui import Select
        import json

        Expense.objects.create(user=self.user, description="Synthetic untouched financial record", amount="123.45", transaction_date=timezone.localdate())
        financial_before = [list(model.objects.values()) for model in (BankAccount, Expense, Investment, Loan)]
        session = new_session(self.user)
        session.state.update({k: fact(v) for k, v in {"origin":"Bengaluru", "transport_mode":"ride", "trip_duration":3, "budget":15000,
            "available_start_date":str(timezone.localdate()+timedelta(days=2)), "available_end_date":str(timezone.localdate()+timedelta(days=4))}.items()})
        candidate = candidates_for(self.user, session.state)[0]
        candidate.update(route_result=route_fixture().as_dict(), distance_km=80, travel_hours=2)
        route_id = candidate["route_result"]["payload"]["routes"][0]["route_id"]
        candidate["selected_route_id"] = route_id
        candidate["map"] = map_features(candidate)
        session.candidates = [candidate]; session.itinerary = build_itinerary(session.state, candidate); session.save()
        run = TravelResearchSession.objects.create(session=session, status="ready")
        before_itinerary = deepcopy(session.itinerary)
        self.browser.get(self.live_server_url+f"/mobility/?session={session.pk}")
        parent = ".travel-route-choices"
        proof = f'[data-restriction-route="{route_id}"]'
        form = proof+" form"
        def open_routes():
            self.wait.until(lambda _: self.browser.find_elements(self.By.CSS_SELECTOR, parent))
            if not self.browser.find_element(self.By.CSS_SELECTOR, parent).get_attribute("open"):
                self.click(parent+" > summary")
        def open_form():
            open_routes()
            detail = self.browser.find_element(self.By.CSS_SELECTOR, proof+" > details")
            if not detail.get_attribute("open"): self.click(proof+" > details > summary")
        def settled():
            self.wait.until(lambda _: self.browser.find_element(self.By.ID, "plannerSend").is_enabled())
        def status(expected):
            settled(); open_routes()
            self.wait.until(lambda _: "Restriction reference: "+expected in self.browser.find_element(self.By.CSS_SELECTOR, proof).text)
        def fill(source, claim="PROHIBITED", quote="Synthetic fixture only: motorcycles prohibited. <script>window.restrictionXss=1</script>"):
            open_form()
            for name, text in (("road", "Synthetic road <img src=x>"), ("source_url", source), ("quote", quote)):
                element = self.browser.find_element(self.By.CSS_SELECTOR, form+f' [name="{name}"]')
                element.clear(); element.send_keys(text)
            Select(self.browser.find_element(self.By.CSS_SELECTOR, form+' [name="restriction"]')).select_by_value(claim)
            self.browser.execute_script("for (const [name, minutes] of [['checked_at',-5],['expires_at',60]]) { const d=new Date(Date.now()+minutes*60000); arguments[0].elements[name].value=new Date(d.getTime()-d.getTimezoneOffset()*60000).toISOString().slice(0,16); }", self.browser.find_element(self.By.CSS_SELECTOR, form))
            checkbox = self.browser.find_element(self.By.CSS_SELECTOR, form+' [name="reviewed"]')
            if not checkbox.is_selected(): self.click(form+' [name="reviewed"]')

        status("UNKNOWN")
        fill("https://morth.nic.in.evil.example/synthetic")
        self.click(form+' button[type="submit"]')
        self.wait.until(lambda _: bool(self.text("plannerAlert")))
        self.assertIn("public government reference", self.text("plannerAlert"))
        self.assertFalse(run.evidence.exists())
        self.assertIn("evil.example", self.browser.find_element(self.By.CSS_SELECTOR, form+' [name="source_url"]').get_attribute("value"))
        fill("https://morth.nic.in/synthetic-fixture-not-a-real-notice")
        original = BaseHandler.get_response
        entered, release = threading.Event(), threading.Event()
        failed = []
        def unavailable(handler, request):
            if (not failed and request.method == "POST" and "/planner/sessions/" in request.path
                    and json.loads(request.body).get("action") == "restriction_review"):
                failed.append(True); entered.set(); release.wait(timeout=10)
                return JsonResponse({"detail":"Restriction review temporarily unavailable; retry."}, status=503)
            return original(handler, request)
        with patch.object(BaseHandler, "get_response", unavailable):
            try:
                self.click(form+' button[type="submit"]')
                self.wait.until(lambda _: entered.is_set())
                self.assertFalse(self.browser.find_element(self.By.CSS_SELECTOR, form+' [name="quote"]').is_enabled())
            finally: release.set()
            self.wait.until(lambda _: "temporarily unavailable" in self.text("plannerAlert"))
            settled()
            self.assertIn("<script>", self.browser.find_element(self.By.CSS_SELECTOR, form+' [name="quote"]').get_attribute("value"))
            self.click(form+' button[type="submit"]')
            self.wait.until(lambda _: "Saved your reviewed restriction" in self.text("plannerMessages"))
        status("VERIFIED")
        self.assertIn("your reviewed reference", self.browser.find_element(self.By.CSS_SELECTOR, proof).text)
        self.assertIn("not independent source authentication", self.browser.find_element(self.By.CSS_SELECTOR, proof).text)
        self.assertIsNone(self.browser.execute_script("return window.restrictionXss"))
        self.assertEqual(self.browser.find_element(self.By.CSS_SELECTOR, proof+' a').get_attribute("href"), "https://morth.nic.in/synthetic-fixture-not-a-real-notice")
        self.browser.save_screenshot(str(self.artifacts/"restriction-reviewed-desktop.png"))
        self.browser.refresh(); status("VERIFIED")
        fill("https://morth.nic.in/synthetic-conditional", "CONDITIONAL", "Synthetic fixture only: motorcycles require a time-limited permit.")
        self.click(form+' button[type="submit"]')
        self.wait.until(lambda _: run.evidence.count() == 2)
        status("UNKNOWN")
        self.assertIn("references conflict", self.browser.find_element(self.By.CSS_SELECTOR, proof).text)
        last = run.evidence.order_by("-pk").first()
        self.click(f'[data-restriction-withdraw="{last.pk}"]')
        self.wait.until(lambda _: "Withdrew your review" in self.text("plannerMessages"))
        status("VERIFIED")
        first = run.evidence.order_by("pk").first()
        first.retrieved_at = timezone.now()-timedelta(hours=2)
        first.verified_at = first.retrieved_at+timedelta(minutes=1)
        first.valid_until = timezone.now()-timedelta(hours=1)
        first.response_hash = _identity(first.finding, first.source_url, first.retrieved_at, first.valid_until)
        first.save()
        self.browser.refresh(); status("STALE")
        self.browser.execute_cdp_cmd("Emulation.setDeviceMetricsOverride", {"width":390,"height":844,"deviceScaleFactor":1,"mobile":False})
        self.browser.execute_script("arguments[0].scrollIntoView({block:'center',behavior:'instant'});", self.browser.find_element(self.By.CSS_SELECTOR, proof))
        self.browser.save_screenshot(str(self.artifacts/"restriction-stale-narrow.png"))
        self.assertLessEqual(self.browser.execute_script("return document.documentElement.scrollWidth"), 390)
        session.refresh_from_db()
        session.candidates[0]["route_result"]["expires_at"] = (timezone.now()-timedelta(seconds=1)).isoformat()
        session.save(update_fields=["candidates"])
        self.browser.refresh(); status("UNAVAILABLE"); open_form()
        self.assertFalse(self.browser.find_element(self.By.CSS_SELECTOR, form+' [name="quote"]').is_enabled())
        session.refresh_from_db(); self.assertEqual(session.itinerary, before_itinerary)
        self.assertEqual(run.evidence.count(), 2)
        session.candidates[0]["route_result"]["payload"]["routes"] = []
        session.save(update_fields=["candidates"])
        self.browser.refresh()
        self.wait.until(lambda _: "Restriction reference: UNAVAILABLE. No current route identity" in self.text("plannerCandidates"))
        self.assertEqual([list(model.objects.values()) for model in (BankAccount, Expense, Investment, Loan)], financial_before)

    def test_route_comparison_choice_rebuild_retry_expiry_and_reopen(self):
        from apps.mobility.models import TravelPlanningSession
        from apps.mobility.services.travel.providers.routing import GoogleRoutes
        from apps.expenses.models import BankAccount, Expense
        from apps.investments.models import Investment
        from apps.loans.models import Loan
        from django.http import JsonResponse
        import json

        financial_before = [list(model.objects.values()) for model in (BankAccount, Expense, Investment, Loan)]
        def compared(provider, params, **kwargs):
            if provider.category != "routing": return query(provider, params, **kwargs)
            routes = [{"distanceMeters": 80000, "duration": "7200s", "description": "NH 275"}]
            if params.get("alternatives"):
                routes.append({"distanceMeters": 90000, "duration": "10800s", "description": "SH 17"})
            now = timezone.now()
            return ProviderResult(provider.name, provider.category, success=True, status="ok", freshness="LIVE", confidence="LIKELY",
                source_url="https://www.google.com/maps", retrieved_at=now.isoformat(), expires_at=(now+timedelta(days=1)).isoformat(),
                payload=GoogleRoutes().normalize({"routes": routes}, params))

        with patch("apps.mobility.services.travel.research.query", side_effect=compared), patch("apps.mobility.services.travel.cache.query", side_effect=compared):
            self.browser.get(self.live_server_url+"/mobility/")
            self.wait.until(lambda _: "destination is optional" in self.text("plannerMessages"))
            start, end = timezone.localdate()+timedelta(days=2), timezone.localdate()+timedelta(days=4)
            self.send(f"3-day motorcycle trip from {start} to {end}. Budget 15000. Suggest me somewhere.")
            self.wait.until(lambda _: len(self.browser.find_elements(self.By.CSS_SELECTOR, ".travel-candidate")) == 3 and "Talakadu" in self.text("plannerCandidates"))
            panel = '[data-destination="Talakadu"] .travel-route-choices'
            def open_routes():
                if not self.browser.find_element(self.By.CSS_SELECTOR, panel).get_attribute("open"):
                    self.click(panel+" > summary")
            open_routes()
            self.wait.until(lambda _: "Route 2" in self.browser.find_element(self.By.CSS_SELECTOR, panel).text)
            self.assertIn("motorcycle legality", self.browser.find_element(self.By.CSS_SELECTOR, panel).text.lower())
            original = BaseHandler.get_response
            failed = []
            def unavailable(handler, request):
                if (not failed and request.method == "POST" and "/planner/sessions/" in request.path
                        and json.loads(request.body).get("action") == "route_choice"):
                    failed.append(True)
                    return JsonResponse({"detail": "Route choice temporarily unavailable; retry."}, status=503)
                return original(handler, request)
            with patch.object(BaseHandler, "get_response", unavailable):
                self.click(panel+' > div:nth-of-type(2) button[data-route-choice]')
                self.wait.until(lambda _: "temporarily unavailable" in self.text("plannerAlert"))
                self.assertTrue(self.browser.find_element(self.By.CSS_SELECTOR, panel+' > div:nth-of-type(2) button[data-route-choice]').is_enabled())
                self.click(panel+' > div:nth-of-type(2) button[data-route-choice]')
                self.wait.until(lambda _: self.browser.find_element(self.By.ID, "plannerSend").is_enabled() and not self.text("plannerAlert"))
            open_routes()
            self.assertIn("Route 2", self.browser.find_element(self.By.CSS_SELECTOR, panel).text)
            self.assertFalse(self.browser.find_element(self.By.CSS_SELECTOR, panel+' > div:nth-of-type(2) button[data-route-choice]').is_enabled())
            self.browser.save_screenshot(str(self.artifacts/"route-choice-desktop.png"))
            self.click('[data-planner-message="Choose Talakadu"]')
            self.wait.until(lambda _: len(self.browser.find_elements(self.By.CSS_SELECTOR, ".travel-day")) == 3)
            self.browser.execute_script("arguments[0].scrollIntoView({block:'center',behavior:'instant'});", self.browser.find_element(self.By.ID, "plannerItinerary"))
            self.wait.until(lambda _: "~3.0 hours per leg" in self.text("plannerItinerary"))
            self.click("#plannerSave")
            self.wait.until(lambda _: "Travel Plan saved." in self.text("plannerAlert"))
            session = TravelPlanningSession.objects.get(user=self.user)
            chosen = next(c for c in session.candidates if c["name"] == "Talakadu")
            self.assertEqual(session.itinerary["route"]["selected_route_id"], chosen["selected_route_id"])
            before_expiry = session.itinerary
            chosen["route_result"]["expires_at"] = (timezone.now()-timedelta(seconds=1)).isoformat()
            session.save(update_fields=["candidates"])
            open_routes()
            self.click(panel+' > div:nth-of-type(1) button[data-route-choice]')
            self.wait.until(lambda _: "expired" in self.text("plannerAlert"))
            session.refresh_from_db()
            self.assertEqual(session.itinerary, before_expiry)
            self.browser.refresh()
            self.wait.until(lambda _: "Talakadu" in self.text("plannerCandidates"))
            open_routes()
            self.assertIn("Recheck Trip before choosing", self.browser.find_element(self.By.CSS_SELECTOR, panel).text)
            self.assertTrue(all(not b.is_enabled() for b in self.browser.find_elements(self.By.CSS_SELECTOR, panel+' button[data-route-choice]')))
            self.browser.execute_cdp_cmd("Emulation.setDeviceMetricsOverride", {"width":390,"height":844,"deviceScaleFactor":1,"mobile":False})
            self.browser.execute_script("arguments[0].scrollIntoView({block:'start',behavior:'instant'});", self.browser.find_element(self.By.CSS_SELECTOR, panel))
            self.browser.save_screenshot(str(self.artifacts/"route-choice-narrow.png"))
            self.assertLessEqual(self.browser.execute_script("return document.documentElement.scrollWidth"), 390)
        self.assertEqual([list(model.objects.values()) for model in (BankAccount, Expense, Investment, Loan)], financial_before)

    def send(self,text):
        self.wait.until(lambda _: self.browser.find_element(self.By.ID,"plannerSend").is_enabled())
        input=self.browser.find_element(self.By.ID,"plannerInput")
        input.clear();input.send_keys(text)
        self.click("#plannerSend")
        self.wait.until(lambda _: text in self.text("plannerMessages") and self.browser.find_element(self.By.ID,"plannerSend").is_enabled())

    def click(self,selector):
        element=self.browser.find_element(self.By.CSS_SELECTOR,selector)
        self.wait.until(lambda _: element.is_enabled())
        # WebDriver also scrolls before a native click; its scroll must finish
        # immediately instead of racing the main panel's smooth scrolling.
        self.browser.execute_script("const main=arguments[0].closest('.alfred-main');if(main)main.style.scrollBehavior='auto';arguments[0].scrollIntoView({block:'center',behavior:'instant'});",element)
        self.wait.until(lambda _: self.browser.execute_script("const e=arguments[0],r=e.getBoundingClientRect(),h=document.elementFromPoint(r.x+r.width/2,r.y+r.height/2);return h===e||e.contains(h);",element))
        element.click()

    def test_pending_action_disables_suggestions_until_response_finishes(self):
        self.browser.get(self.live_server_url+'/mobility/')
        self.wait.until(lambda _: 'destination is optional' in self.text('plannerMessages'))
        self.wait.until(lambda _: self.text('plannerPlans').strip() and self.pending==0)
        entered, release = threading.Event(), threading.Event()
        original = BaseHandler.get_response

        def delayed_list(handler,request):
            response=original(handler,request)
            if request.method=='GET' and request.path=='/api/mobility/planner/sessions/':
                entered.set(); release.wait(timeout=10)
            return response

        with patch.object(BaseHandler,'get_response',delayed_list):
            try:
                self.browser.find_element(self.By.ID,'plannerInput').send_keys('3-day quiet trip. Budget 15000.')
                self.click('#plannerSend')
                self.wait.until(lambda _: entered.is_set())
                self.assertFalse(self.browser.find_element(self.By.ID,'plannerSend').is_enabled())
                suggestions=self.browser.find_elements(self.By.CSS_SELECTOR,'[data-planner-message]')
                self.assertTrue(suggestions)
                self.assertTrue(all(not button.is_enabled() for button in suggestions))
                self.assertFalse(self.browser.find_element(self.By.ID,'plannerNew').is_enabled())
            finally:
                release.set()
            self.wait.until(lambda _: self.browser.find_element(self.By.ID,'plannerSend').is_enabled())
            self.assertTrue(all(button.is_enabled() for button in self.browser.find_elements(self.By.CSS_SELECTOR,'[data-planner-message]:not([data-batch-unavailable="true"])')))

    def test_chat_to_saved_plan_desktop_and_mobile(self):
        self.browser.set_window_size(1440,1100)
        self.browser.get(self.live_server_url+"/mobility/")
        self.wait.until(lambda _: "destination is optional" in self.text("plannerMessages"))
        self.assert_hidden(self.By.ID, "travelPlanForm")
        self.assertEqual(self.browser.find_element(self.By.ID,"plannerInput").tag_name,"input")
        self.send("I have holiday from 2 October to 5 October. Budget is ₹15,000. Suggest me somewhere.")
        self.wait.until(lambda _: len(self.browser.find_elements(self.By.CSS_SELECTOR,".travel-candidate"))==3 and "Talakadu" in self.text("plannerCandidates"))
        self.assertIn("Talakadu",self.text("plannerCandidates"))
        self.assertNotIn("Use that?",self.text("plannerMessages"))
        self.assertIn("15,000",self.text("plannerContext"))
        self.click("#plannerCompare")
        self.wait.until(lambda _: "Expected budget" in self.text("plannerComparison"))
        self.assertIn("Expected budget",self.text("plannerComparison"))
        self.browser.save_screenshot(str(self.artifacts/"desktop-comparison.png"))
        self.wait.until(lambda _: self.browser.find_element(self.By.ID,"plannerSend").is_enabled())
        self.click('[data-planner-message="Choose Chikmagalur"]')
        self.wait.until(lambda _: len(self.browser.find_elements(self.By.CSS_SELECTOR,".travel-day"))==4)
        self.send("Show cheaper hotels")
        # The POST queues work on commit; wait for its polled result before
        # comparing day edits with the latest researched allowances.
        self.wait.until(lambda _: self.text("plannerResearch").startswith("Ready"))
        self.wait.until(lambda _: "Booking.com" in self.text("plannerEvidenceBody"))
        self.assertIn("Live stay pricing/availability could not be retrieved",self.text("plannerEvidenceBody"))
        self.assertIn("Search link — open to check latest availability.",self.text("plannerEvidenceBody"))
        self.assertTrue(self.browser.execute_script("return [...document.querySelectorAll('#plannerEvidence a[target=\"_blank\"]')].every(a=>a.rel.includes('noopener')&&a.rel.includes('noreferrer')&&a.protocol==='https:')"))
        self.assertFalse(self.browser.find_elements(self.By.ID,"plannerLoadMap"))  # the map opens by itself (owner, 2026-11-19)
        self.wait.until(lambda _: self.browser.find_elements(self.By.CSS_SELECTOR,'#plannerMap .leaflet-overlay-pane path[fill="none"]'))
        self.assertIn("No background map: add a Google Maps key",self.text("plannerMapStatus"))
        self.assertFalse(self.browser.find_elements(self.By.CSS_SELECTOR,"#plannerMap img.leaflet-tile"))
        self.assertTrue(self.browser.execute_script("return [...document.querySelectorAll('#plannerMap path:not([fill=\"none\"])')].every(p=>p.getBoundingClientRect().width<=20)"))
        self.browser.save_screenshot(str(self.artifacts/"research-map-desktop.png"))
        first=self.browser.find_element(self.By.CSS_SELECTOR,'[data-day="1"]').text
        self.send("Day 2 is too busy. Make it relaxed.")
        self.wait.until(lambda _: "relaxed" in self.browser.find_element(self.By.CSS_SELECTOR,'[data-day="2"]').text)
        self.assertIn("Booking.com",self.text("plannerEvidenceBody"))
        self.assertEqual(first,self.browser.find_element(self.By.CSS_SELECTOR,'[data-day="1"]').text)
        self.click("#plannerSave")
        self.wait.until(lambda _: TravelPlan.objects.filter(user=self.user,status="planned").exists())
        self.wait.until(lambda _: "Travel Plan saved" in self.text("plannerAlert"))
        url=self.browser.current_url
        self.browser.get(url)
        self.wait.until(lambda _: len(self.browser.find_elements(self.By.CSS_SELECTOR,".travel-day"))==4)
        self.wait.until(lambda _: "relaxed" in self.browser.find_element(self.By.CSS_SELECTOR,'[data-day="2"]').text)
        for width in (390,768):
            self.browser.set_window_size(width,1000)
            self.browser.execute_cdp_cmd("Emulation.setDeviceMetricsOverride",{"width":width,"height":1000,"deviceScaleFactor":1,"mobile":True})
            self.assertEqual(self.browser.execute_script("return innerWidth"),width)
            self.assertTrue(self.browser.execute_script("return document.documentElement.scrollWidth <= innerWidth+1"),f"overflow at {width}")
            self.browser.execute_script("document.getElementById('travelPlanner').scrollIntoView({behavior:'instant'})")
            self.browser.save_screenshot(str(self.artifacts/f"chat-{width}.png"))
        errors=[x for x in self.browser.get_log("browser") if x["level"]=="SEVERE" and ("TypeError" in x["message"] or "SyntaxError" in x["message"])]
        self.assertEqual(errors,[])

    def test_staff_provider_configuration_panel(self):
        self.user.is_staff = True
        self.user.save(update_fields=["is_staff"])
        self.browser.get(self.live_server_url+"/mobility/")
        self.wait.until(lambda _: "destination is optional" in self.text("plannerMessages"))
        self.send("3-day bike trip. Budget 15000.")
        self.wait.until(lambda _: self.text("plannerResearch").startswith("Ready"))
        self.click("#plannerQuota summary")
        self.click("#plannerLoadQuota")
        self.wait.until(lambda _: "google_routes · routing" in self.text("plannerQuotaBody"))
        self.assertIn("google_destinations · destinations",self.text("plannerQuotaBody"))
        self.assertIn("skyscanner · flights",self.text("plannerQuotaBody"))
        self.assertIn("local budget left",self.text("plannerQuotaBody"))
        self.assertIn("per month",self.text("plannerQuotaBody"))

    def test_date_change_keeps_edited_days_and_does_not_resurrect_old_forecast(self):
        self.browser.get(self.live_server_url + "/mobility/")
        self.wait.until(lambda _: "destination is optional" in self.text("plannerMessages"))
        self.send("Plan a 3-day bike trip from Bengaluru to Coorg. Budget 15000.")
        self.wait.until(lambda _: len(self.browser.find_elements(self.By.CSS_SELECTOR, ".travel-day")) == 3)
        self.send("Make day 2 relaxed")
        start = timezone.localdate() + timedelta(days=5)
        self.send(f"{start} to {start + timedelta(days=2)}")
        self.assertIn("Dates changed. Recheck weather", self.text("plannerItinerary"))
        self.assertIn(str(start), self.browser.find_element(self.By.CSS_SELECTOR, '[data-day="1"]').text)
        self.assertIn("relaxed", self.browser.find_element(self.By.CSS_SELECTOR, '[data-day="2"]').text)
        self.send("Build itinerary")
        self.assertIn("Dates changed. Recheck weather", self.text("plannerItinerary"))
        self.assertIn("Recheck needed", self.text("plannerResearch"))
        self.assertNotIn("current weather forecast(s) available", self.text("plannerResearch"))
        self.browser.execute_script("document.getElementById('plannerItinerary').scrollIntoView({block:'start',behavior:'instant'})")
        self.browser.save_screenshot(str(self.artifacts / "changed-dates-no-old-forecast.png"))

    def test_quick_ideas_draft_and_preferences(self):
        self.browser.set_window_size(390,1000)
        self.browser.execute_cdp_cmd("Emulation.setDeviceMetricsOverride",{"width":390,"height":1000,"deviceScaleFactor":1,"mobile":True})
        self.browser.get(self.live_server_url+"/mobility/")
        self.wait.until(lambda _: self.browser.find_elements(self.By.CSS_SELECTOR,'[data-planner-message="3-day bike trip"]'))
        self.click('[data-planner-message="3-day bike trip"]')
        self.wait.until(lambda _: "Days available" in self.text("plannerContext"))
        self.wait.until(lambda _: self.browser.find_element(self.By.ID,"plannerSend").is_enabled())
        self.click("#plannerDraft")
        self.wait.until(lambda _: TravelPlan.objects.filter(user=self.user,status="draft",destination=None).exists())
        self.browser.get(self.live_server_url+"/settings/#travelPreferences")
        self.wait.until(lambda _: self.browser.find_element(self.By.ID,"travelPreferenceForm").is_displayed())
        self.click('#travelPreferenceForm button[type="submit"]')
        self.wait.until(lambda _: "mountains: true" in self.text("travelPreferenceList"))
        self.assertTrue(self.browser.execute_script("return document.documentElement.scrollWidth <= innerWidth+1"))

    def test_world_dataset_counts_places_flags_trips_and_suggests_names_offline(self):
        TravelPlan.objects.create(user=self.user,title="Coast",destination="Goa",status="completed",start_date=timezone.localdate()-timedelta(days=9),end_date=timezone.localdate()-timedelta(days=7))
        TravelPlan.objects.create(user=self.user,title="Abroad",destination="Kathmandu, Nepal",status="planned",start_date=timezone.localdate()+timedelta(days=9),end_date=timezone.localdate()+timedelta(days=12))
        self.browser.get(self.live_server_url+"/mobility/")
        cards=lambda: self.browser.execute_script("return document.getElementById('mobilitySummaryCards').textContent.replace(/\s+/g,' ')")
        self.wait.until(lambda _: "Countries 1 1 states or regions" in cards())
        self.wait.until(lambda _: "Goa, India" in self.text("travelPlanList"))
        self.assertIn("Kathmandu, Nepal ·",self.text("travelPlanList"))
        self.browser.execute_script("document.getElementById('logLocation').focus()")
        self.wait.until(lambda _: self.browser.execute_script("return [...document.querySelectorAll('#worldPlaces option')].some(o => o.value === 'Goa, India')"))
        self.assertTrue(self.browser.execute_script("return document.documentElement.scrollWidth <= innerWidth+1"))

    def test_preferences_wait_for_initial_load_and_save(self):
        reading, release_read, writing, release_write = (threading.Event() for _ in range(4))
        original = BaseHandler.get_response
        def delayed(handler, request):
            response = original(handler, request)
            if request.path == '/api/mobility/planner/preferences/':
                entered, release = (reading, release_read) if request.method == 'GET' else (writing, release_write)
                entered.set()
                release.wait(timeout=10)
            return response
        with patch.object(BaseHandler, 'get_response', delayed):
            try:
                self.browser.get(self.live_server_url + '/settings/#travelPreferences')
                self.wait.until(lambda _: reading.is_set())
                button = self.browser.find_element(self.By.CSS_SELECTOR, '#travelPreferenceForm button[type="submit"]')
                self.assertFalse(button.is_enabled())
                self.assertEqual(self.browser.find_element(self.By.ID, 'travelPreferences').get_attribute('aria-busy'), 'true')
                release_read.set()
                self.wait.until(lambda _: button.is_enabled())
                self.click('#travelPreferenceForm button[type="submit"]')
                self.wait.until(lambda _: writing.is_set())
                self.assertFalse(button.is_enabled())
                self.assertFalse(self.browser.find_element(self.By.ID, 'travelLearning').is_enabled())
                self.assertFalse(self.browser.find_element(self.By.ID, 'travelResetPreferences').is_enabled())
                release_write.set()
                self.wait.until(lambda _: 'mountains: true' in self.text('travelPreferenceList'))
                self.wait.until(lambda _: button.is_enabled())
                self.assertEqual(self.browser.find_element(self.By.ID, 'travelPreferences').get_attribute('aria-busy'), 'false')
            finally:
                release_read.set()
                release_write.set()

    def test_preferences_load_failure_does_not_enable_unknown_privacy_controls(self):
        from django.http import JsonResponse
        original = BaseHandler.get_response
        def unavailable(handler, request):
            if request.method == 'GET' and request.path == '/api/mobility/planner/preferences/':
                return JsonResponse({'detail': 'Preference service unavailable.'}, status=503)
            return original(handler, request)
        with patch.object(BaseHandler, 'get_response', unavailable):
            self.browser.get(self.live_server_url + '/settings/#travelPreferences')
            self.wait.until(lambda _: 'Preference service unavailable.' in self.text('travelPreferencesAlert'))
            self.assertFalse(self.browser.find_element(self.By.ID, 'travelLearning').is_enabled())
            self.assertFalse(self.browser.find_element(self.By.ID, 'travelMediaLearning').is_enabled())
            self.assertFalse(self.browser.find_element(self.By.ID, 'travelResetPreferences').is_enabled())
            self.assertEqual(self.browser.find_element(self.By.ID, 'travelPreferences').get_attribute('aria-busy'), 'false')

    def test_proactive_next_step_needs_confirm_and_trip_idea_fills_the_chat(self):
        from apps.expenses.models import Expense
        from apps.loans.models import Loan
        from apps.mobility.services.travel import reminders
        from apps.mobility.services.travel_conversation import new_session, save_plan
        session = new_session(self.user)
        save_plan(session, draft=True)
        session.refresh_from_db()
        start = timezone.localdate()+timedelta(days=5)
        TravelPlan.objects.filter(pk=session.plan_id).update(status="planned", start_date=start, end_date=start+timedelta(days=2), transport_mode="ride")
        before = [list(model.objects.values()) for model in (Expense, Loan)]
        self.browser.get(self.live_server_url+f"/mobility/?session={session.pk}")
        self.wait.until(lambda _: "Add a reminder for the evening before" in self.text("plannerSuggestions"))
        self.assertIn("Confirm where you stay", self.text("plannerSuggestions"))
        self.assertTrue(self.browser.execute_script("return [...document.querySelectorAll('#plannerSuggestions a')].every(a=>a.rel.includes('noopener')&&a.protocol==='https:')"))
        self.click(f'[data-suggestion-review="{session.plan_id}:reminder"]')
        self.wait.until(lambda _: "turn on reminders for this trip" in self.text("plannerSuggestions"))
        self.browser.execute_script("document.getElementById('plannerSuggestions').scrollIntoView({behavior:'instant'})")
        self.browser.save_screenshot(str(self.artifacts/"suggestions-review-desktop.png"))
        self.assertNotIn(reminders.KEY, TravelPlan.objects.get(pk=session.plan_id).planning_state)  # Review alone changes nothing
        self.click(f'[data-suggestion-confirm="{session.plan_id}:reminder"]')
        self.wait.until(lambda _: "Reminder added." in self.text("plannerSuggestionsStatus"))
        policy = TravelPlan.objects.get(pk=session.plan_id).planning_state[reminders.KEY]
        self.assertEqual([(r["local_time"], r["status"]) for r in policy["reminders"]], [(f"{start-timedelta(days=1)}T18:00", "scheduled")])
        self.wait.until(lambda _: "Add a reminder for the evening before" not in self.text("plannerSuggestions") and self.pending == 0)
        # Weekend ideas use the same card as the trip's places, photo slot first (owner, 2026-11-19).
        self.assertTrue(self.browser.execute_script("const c=[...document.querySelectorAll('#plannerSuggestions .travel-candidate')];return c.length>0&&c.every(a=>a.querySelector('[data-suggestion-idea]')&&a.querySelector('h3'))"))
        self.click("[data-suggestion-idea]")
        self.assertTrue(self.browser.find_element(self.By.ID, "plannerInput").get_attribute("value").startswith("Plan a 2-day trip to "))
        self.assertIn("not checked yet", self.text("plannerSuggestions"))
        self.assertEqual(before, [list(model.objects.values()) for model in (Expense, Loan)])
        self.browser.set_window_size(390, 1000)
        self.assertTrue(self.browser.execute_script("return document.documentElement.scrollWidth <= innerWidth+1"))
        errors = [x for x in self.browser.get_log("browser") if x["level"] == "SEVERE" and ("TypeError" in x["message"] or "SyntaxError" in x["message"])]
        self.assertEqual(errors, [])

    def test_conversation_cards_open_delete_and_the_chat_survives_other_pages_until_the_window_closes(self):
        from apps.mobility.models import TravelPlanningSession
        from apps.mobility.services.travel_conversation import new_session, save_plan, send_message
        old = send_message(new_session(self.user).id, self.user, "Somewhere cool")
        save_plan(old, draft=True); old.refresh_from_db()
        def kept(): return int(self.browser.execute_script("return sessionStorage.getItem('alfredTravelSession')") or 0)
        def loaded(): self.wait.until(lambda _: 'destination is optional' in self.text('plannerMessages') and self.text('plannerPlans').strip() and self.pending == 0)
        self.browser.execute_script("sessionStorage.clear()")
        self.browser.get(self.live_server_url+"/mobility/"); loaded()
        fresh = kept()
        self.assertNotIn(fresh, (0, old.pk))  # A new window starts a fresh chat, not the last one (owner, 2026-11-19).
        self.assertNotIn("Somewhere cool", self.text("plannerMessages"))
        self.assertTrue(self.browser.find_element(self.By.ID, "planDetails").get_attribute("hidden"))
        self.assertIn(old.title, self.text("plannerPlans"))
        self.click("#travelPlanner details:has(#plannerSessions) > summary")
        self.click(f'#plannerSessions [data-session="{old.pk}"]')
        self.wait.until(lambda _: "Somewhere cool" in self.text("plannerMessages") and self.pending == 0)
        self.assertEqual(self.browser.execute_script("return [...document.querySelectorAll('#plannerSessions [data-open-now]:not([hidden])')].map(e=>e.closest('article').querySelector('[data-session]').dataset.session)"), [str(old.pk)])
        self.browser.get(self.live_server_url+"/settings/diagnostics/")
        self.browser.get(self.live_server_url+"/mobility/")  # Another ALFRED page and back keeps the chat.
        self.wait.until(lambda _: "Somewhere cool" in self.text("plannerMessages") and self.pending == 0)
        self.assertEqual(kept(), old.pk)
        self.browser.execute_script("sessionStorage.clear()")  # As when the window closes.
        self.browser.get(self.live_server_url+"/mobility/"); loaded()
        self.assertEqual(kept(), fresh)  # The untouched chat is reused, not piled up.
        self.assertEqual(TravelPlanningSession.objects.filter(user=self.user).count(), 2)
        self.click("#travelPlanner details:has(#plannerSessions) > summary")
        self.browser.execute_script("document.getElementById('plannerSessions').scrollIntoView({block:'center',behavior:'instant'})")
        self.browser.save_screenshot(str(self.artifacts/"conversation-cards-desktop.png"))
        self.click(f'[data-delete-session="{old.pk}"]')
        dialog = self.browser.switch_to.alert
        self.assertIn("a plan you saved from it stays", dialog.text); dialog.accept()
        self.wait.until(lambda _: not self.browser.find_elements(self.By.CSS_SELECTOR, f'[data-delete-session="{old.pk}"]') and self.pending == 0)
        self.assertFalse(TravelPlanningSession.objects.filter(pk=old.pk).exists())
        self.assertTrue(TravelPlan.objects.filter(pk=old.plan_id, user=self.user).exists())
        self.assertIn(old.title, self.text("plannerPlans"))
        self.assertEqual(kept(), fresh)
        self.browser.set_window_size(390, 1000)
        self.assertTrue(self.browser.execute_script("return document.documentElement.scrollWidth <= innerWidth+1"))
        errors = [x for x in self.browser.get_log("browser") if x["level"] == "SEVERE" and ("TypeError" in x["message"] or "SyntaxError" in x["message"])]
        self.assertEqual(errors, [])

    def test_health_run_all_bots_and_one_confirm_files_a_spend(self):
        from apps.expenses.models import Expense
        for days in (40, 50):
            Expense.objects.create(user=self.user, merchant="Synthetic Cafe", amount="120.00", currency="INR", category="food",
                                   transaction_date=timezone.localdate()-timedelta(days=days))
        target = Expense.objects.create(user=self.user, merchant="Synthetic Cafe", amount="130.00", currency="INR", category="other",
                                        transaction_date=timezone.localdate()-timedelta(days=1))
        self.browser.get(self.live_server_url+"/settings/diagnostics/")
        self.wait.until(lambda _: self.browser.find_elements(self.By.CSS_SELECTOR, '[data-bot-run-all]'))
        self.click("#botRecovery > summary")
        self.click('[data-bot-run-all]')
        self.wait.until(lambda _: "review(s) ready" in self.text("taskBotsStatus") and "File under Food" in self.text("taskBotsList"))
        box = self.browser.find_element(self.By.CSS_SELECTOR, '[data-bot-item^="category:"]')
        self.assertTrue(box.is_selected())  # pre-ticked; Confirm still has to be pressed
        target.refresh_from_db(); self.assertEqual(target.category, "other")
        box.find_element(self.By.XPATH, "ancestor::article").find_element(self.By.CSS_SELECTOR, "[data-bot-confirm]").click()
        self.wait.until(lambda _: "Synthetic Cafe filed under Food." in self.text("taskBotsStatus"))
        target.refresh_from_db(); self.assertEqual((target.category, str(target.amount)), ("food", "130.00"))
        errors = [x for x in self.browser.get_log("browser") if x["level"] == "SEVERE" and ("TypeError" in x["message"] or "SyntaxError" in x["message"])]
        self.assertEqual(errors, [])

    def test_home_assistant_bot_review_confirm_and_dismiss(self):
        from apps.expenses.models import Expense
        from apps.reports.models import OperationalLog
        Expense.objects.create(user=self.user, description="Synthetic bot spend", amount="250.00", currency="INR", category="food",
                               transaction_date=timezone.localdate()-timedelta(days=1))
        before = list(Expense.objects.values())
        self.browser.get(self.live_server_url+"/settings/diagnostics/")
        self.wait.until(lambda _: self.browser.find_elements(self.By.CSS_SELECTOR, '[data-bot-run="money_review"]'))
        self.click("#botRecovery > summary")
        self.assertIn("No reviews waiting", self.text("taskBotsList"))
        self.assertFalse(self.browser.find_element(self.By.CSS_SELECTOR, '[data-bot-run="money_review"]').is_displayed())  # folded under Run one check
        self.click("#taskBotsRun summary")
        self.click('[data-bot-run="money_review"]')
        self.wait.until(lambda _: "Spent ₹250.00 in the last 7 days" in self.text("taskBotsList"))
        self.click("[data-bot-confirm]")
        self.wait.until(lambda _: "Marked as reviewed. Nothing else changed." in self.text("taskBotsStatus"))
        self.wait.until(lambda _: "No reviews waiting" in self.text("taskBotsList"))
        self.assertEqual(OperationalLog.objects.get(scope="assistant_bot", user=self.user).payload["state"], "confirmed")
        Expense.objects.create(user=self.user, description="Synthetic second spend", amount="1.00", currency="INR", transaction_date=timezone.localdate())
        self.click('[data-bot-run="money_review"]')
        self.wait.until(lambda _: "Spent ₹251.00" in self.text("taskBotsList"))
        self.click("[data-bot-dismiss]")
        self.wait.until(lambda _: "Dismissed. Nothing was changed." in self.text("taskBotsStatus"))
        self.assertEqual(len(Expense.objects.all()), len(before)+1)
        errors = [x for x in self.browser.get_log("browser") if x["level"] == "SEVERE" and ("TypeError" in x["message"] or "SyntaxError" in x["message"])]
        self.assertEqual(errors, [])
