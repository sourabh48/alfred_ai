"""Audit 2026-12-30 in a real browser: TRAVEL-02 trip totals, BIKE-01 two vehicles, TRAVEL-15 the reminder form."""
from contextlib import nullcontext
from datetime import date, datetime, timedelta, timezone as utc
import threading
import unittest
from unittest.mock import patch
from uuid import uuid4

from django.contrib.auth import get_user_model
from django.contrib.staticfiles.testing import StaticLiveServerTestCase
from django.core.cache import cache
from django.core.handlers.base import BaseHandler
from django.db import connection

from apps.mobility.models import BikeConditionSnapshot, BikeProfile, FuelRefillLog, TravelPlan, TripLog
from apps.mobility.services.travel import reminders
from apps.mobility.services.travel_conversation import new_session, save_plan
from apps.mobility.services.travel_discovery import fact
from tests import test_document_review_browser as browser_support


@unittest.skipUnless(browser_support.RUN_BROWSER_TESTS, "Set ALFRED_RUN_BROWSER_TESTS=true.")
class LifeAuditBrowserTests(StaticLiveServerTestCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        from selenium import webdriver
        from selenium.common.exceptions import StaleElementReferenceException
        from selenium.webdriver.common.by import By
        from selenium.webdriver.support.ui import WebDriverWait
        cls.By = By
        cls.browser = browser_support.DocumentReviewBrowserTests._create_driver(webdriver)
        cls.addClassCleanup(cls.browser.quit)
        cls.wait = WebDriverWait(cls.browser, 45, ignored_exceptions=(StaleElementReferenceException,))
        # As in the other browser classes: one shared in-memory SQLite connection takes requests in turn.
        shared_memory = connection.vendor == "sqlite" and connection.creation.is_in_memory_db(str(connection.settings_dict["NAME"]))
        turn, original = threading.Lock() if shared_memory else nullcontext(), BaseHandler.get_response
        def in_turn(handler, request):
            with turn:
                return original(handler, request)
        cls.enterClassContext(patch.object(BaseHandler, "get_response", in_turn))

    def setUp(self):
        cache.clear()
        self.user = get_user_model().objects.create_user("life_browser", password="Test12345!", city="Bengaluru")
        self.client.force_login(self.user)
        self.enterContext(patch("apps.mobility.services.travel.providers.base.request", side_effect=AssertionError("No live provider")))
        self.enterContext(patch("apps.mobility.services.travel_research.dispatch"))
        self.browser.get(self.live_server_url + "/login/")
        self.browser.add_cookie({"name": "sessionid", "value": self.client.cookies["sessionid"].value, "path": "/"})
        self.addCleanup(self.browser.get, "about:blank")

    def one(self, selector):
        return self.wait.until(lambda _: next(iter(self.browser.find_elements(self.By.CSS_SELECTOR, selector)), None))

    def js(self, script, *args):
        return self.browser.execute_script(script, *args)

    def test_a_trip_card_counts_every_note_not_the_latest_twelve(self):
        trip = TravelPlan.objects.create(user=self.user, title="Synthetic long trip", destination="Hampi", budget=20000)
        other = TravelPlan.objects.create(user=self.user, title="Synthetic later trip", destination="Goa", budget=5000)
        for day in range(13):  # 13 notes of 100 rupees and 10 km: 1,300 rupees and 130 km
            TripLog.objects.create(user=self.user, travel_plan=trip, title=f"Day {day}", log_date=date(2026, 1, 1) + timedelta(days=day),
                                   spend_amount=100, distance_km=10)
        TripLog.objects.create(user=self.user, travel_plan=trip, title="Paid in dollars", log_date=date(2026, 1, 20), spend_amount=50, currency="USD")
        TripLog.objects.create(user=self.user, travel_plan=other, title="Other trip", log_date=date(2026, 2, 1), spend_amount=7, distance_km=3)
        self.browser.get(self.live_server_url + "/mobility/")
        self.one("#travelPlanList .trip-card")
        cards = self.js("return [...document.querySelectorAll('#travelPlanList .trip-card')].map(c => c.textContent.replace(/\\s+/g, ' '))")
        card = next(text for text in cards if "Synthetic long trip" in text)
        self.assertIn("Spent ₹1,300", card)
        self.assertIn("130 km", card)
        self.assertIn("Spent ₹7", next(text for text in cards if "Synthetic later trip" in text))

    def test_fuel_and_condition_entries_go_to_the_vehicle_chosen_on_their_own_form(self):
        first = BikeProfile.objects.create(user=self.user, display_name="First bike", model_name="Shine", is_primary=True)
        second = BikeProfile.objects.create(user=self.user, display_name="Second bike", model_name="Splendor", is_primary=False)
        self.browser.get(self.live_server_url + "/bike-service/")
        self.wait.until(lambda _: self.js("return document.getElementById('bikeRefillProfile').options.length") == 2)
        for form, fields in (("bikeRefillForm", {"bikeRefillProfile": second.id, "bikeRefillDate": "2026-12-01", "bikeRefillFuelLiters": 5}),
                             ("bikeConditionForm", {"bikeConditionProfile": second.id})):
            for field, value in fields.items():
                self.js("const e=document.getElementById(arguments[0]);e.value=arguments[1];e.dispatchEvent(new Event('change',{bubbles:true}))", field, str(value))
            self.js("document.getElementById(arguments[0]).requestSubmit()", form)
        self.wait.until(lambda _: FuelRefillLog.objects.filter(user=self.user).exists() and BikeConditionSnapshot.objects.filter(user=self.user).exists())
        self.assertEqual(FuelRefillLog.objects.get(user=self.user).bike_profile_id, second.id)
        self.assertEqual(BikeConditionSnapshot.objects.get(user=self.user).bike_profile_id, second.id)
        self.assertNotEqual(first.id, second.id)

    def test_an_open_reminder_form_stays_open_while_the_page_refreshes(self):
        self.enterContext(patch.object(reminders, "current_time", return_value=datetime(2035, 1, 1, tzinfo=utc.utc)))
        session = new_session(self.user)
        session.state.update(origin=fact("Bengaluru"), trip_duration=fact(2))
        session.save()
        save_plan(session, draft=True)
        session.refresh_from_db()
        url = f"/api/mobility/planner/sessions/{session.pk}/"
        def change(operation, **fields):
            revision = self.client.get(url).json()["travel_reminders"]["revision"]
            answer = self.client.post(url, {"action": "reminders", "operation": operation, "request_id": str(uuid4()), "reminder_revision": revision, **fields},
                                      content_type="application/json")
            self.assertEqual(answer.status_code, 200, answer.content)
        change("consent", enabled=True)
        for name in ("Pack", "Fuel"):
            change("create", reminder_id=str(uuid4()), label=f"Synthetic {name}", zone="UTC", local_time="2035-01-02T10:00")
        self.browser.get(self.live_server_url + f"/mobility/?session={session.pk}")
        self.one("[data-reminder-cancel]")
        rows = self.js("return [...document.querySelectorAll('[data-reminder-id]')].map(e => e.dataset.reminderId)")
        # The list of trips answers late, so the page sits between its two redraws until it is released.
        self.js("""const original=window.fetch;window.held=[];window.fetch=(url,options)=>/planner\\/sessions\\/$/.test(String(url))
            ?original(url,options).then(r=>new Promise(done=>window.held.push(()=>done(r)))):original(url,options);
            document.querySelector(`[data-reminder-cancel="${arguments[0]}"]`).click();""", rows[0])
        self.wait.until(lambda _: self.js("return window.held.length") == 1)
        details = f'[data-reminder-id="{rows[0]}"] details'
        self.js("window.before=document.querySelector(arguments[0]);", details)
        self.js("document.querySelector(arguments[0]+' summary').click()", details)
        self.js("window.held.forEach(release=>release());")
        self.wait.until(lambda _: self.js("return !document.querySelector(arguments[0]+' [name=label]').disabled", details))
        self.assertTrue(self.js("return document.querySelector(arguments[0]).open", details))
        # One change redraws once: a click between two redraws would land on a button that is gone.
        self.assertTrue(self.js("return window.before.isConnected"))
        # A refresh that brings nothing new leaves the form alone, with the cursor where it was.
        self.js("const f=document.querySelector(arguments[0]+' [name=label]');f.focus();window.kept=f;", details)
        same = self.js("""return fetch(arguments[0]).then(r=>r.json()).then(s=>{TravelReminders.render(s);TravelReminders.render(s);
            return document.activeElement===window.kept&&window.kept.isConnected;})""", url)
        self.assertTrue(same)
        # A form opened in the same moment as a redraw that does bring something new stays open.
        kept = self.js("""const box=[...document.querySelectorAll('[data-reminder-id] details')].at(-1),key=box.firstElementChild.nextElementSibling.dataset.reminderForm;
            return fetch(arguments[0]).then(r=>r.json()).then(s=>{box.open=true;s.travel_reminders.reminders.forEach(row=>{row.label+=' new';});TravelReminders.render(s);
            return document.querySelector(`[data-reminder-form="${key}"]`).parentElement.open;})""", url)
        self.assertTrue(kept)
        # A saved form closes and stays closed, with the focus on its heading.
        form = f'[data-reminder-form="{rows[1]}"]'
        self.js("const f=document.querySelector(arguments[0]);f.parentElement.open=true;f.label.value='Synthetic saved';f.querySelector('button').focus();f.querySelector('button').click()", form)
        self.wait.until(lambda _: "Synthetic saved" in self.js("return document.querySelector(arguments[0]+' strong').textContent", f'[data-reminder-id="{rows[1]}"]'))
        # The list may be asked for after the new label shows, so it is released until the form is free again.
        self.wait.until(lambda _: self.js("window.held.splice(0).forEach(release=>release());return !document.querySelector(arguments[0]+' button').disabled", form))
        self.browser.execute_async_script("const done=arguments[0];requestAnimationFrame(()=>requestAnimationFrame(()=>done()))")
        self.assertEqual(self.js("const d=document.querySelector(arguments[0]).parentElement;return [d.open,document.activeElement===d.querySelector('summary')]", form), [False, True])
