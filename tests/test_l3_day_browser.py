"""ALFRED 3.0 daily life on the real pages: photo frame, family calendar, leave-now, city warnings, planned cuts, voice. Synthetic only."""
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from django.core.files.base import ContentFile
from django.test import override_settings

from tests import test_user_data_browser as pages

AXE = Path(__file__).resolve().parents[1] / "artifacts/tools/package/axe.min.js"


class DayBrowserTests(pages.UserDataBrowserTests):
    def setUp(self):
        super().setUp()
        self.root = Path(self.enterContext(TemporaryDirectory(prefix="alfred-browser-day-", ignore_cleanup_errors=True))).resolve()
        self.enterContext(override_settings(ALFRED_MEMORY_DIR=str(self.root / "vault"), MEDIA_ROOT=str(self.root / "media")))
        self.owner = self.scenario["user"]

    def open(self, path):
        self.browser.get(self.live_server_url + path)
        self.settle_page()

    def run_js(self, script, *args):
        return self.browser.execute_script(script, *args)

    def check_section(self, selector, name):
        """Readable at desktop and phone width, light and dark: nothing sideways and no accessibility fault in this part."""
        if AXE.exists():
            self.run_js(AXE.read_text(encoding="utf-8"))
        self.addCleanup(self.browser.execute_cdp_cmd, "Emulation.clearDeviceMetricsOverride", {})
        for width in (1280, 390):
            self.browser.execute_cdp_cmd("Emulation.setDeviceMetricsOverride", dict(width=width, height=844, deviceScaleFactor=1, mobile=False))
            for theme in ("light", "dark"):
                self.run_js("alfredSetTheme(arguments[0]); document.querySelector(arguments[1]).scrollIntoView({behavior:'instant'})", theme == "dark", selector)
                self.wait.until(lambda _: self.run_js("return document.getAnimations().filter(a=>a.effect.getTiming().iterations!==Infinity).every(a=>['finished','idle'].includes(a.playState))"))
                self.browser.save_screenshot(str(self.artifacts / f"{name}-{width}-{theme}.png"))
                self.assertFalse(self.run_js("return document.documentElement.scrollWidth > innerWidth"), (name, width, theme))
                if AXE.exists():
                    found = self.browser.execute_async_script("const done=arguments[1];axe.run(document.querySelector(arguments[0]),{runOnly:{type:'tag',values:['wcag2a','wcag2aa','wcag21aa']}}).then(r=>done(r.violations.map(v=>[v.id,v.nodes.map(n=>n.target.join(' '))])));", selector)
                    self.assertEqual(found, [], (name, width, theme))
        self.browser.execute_cdp_cmd("Emulation.clearDeviceMetricsOverride", {})

    def album(self):
        from apps.mobility.models import TravelPlan, TripPhoto
        from tests.test_l3_frame import drawn
        self.enterContext(patch.dict(os.environ, {"LOCALAPPDATA": str(self.root / "local"), "APPDATA": str(self.root / "roaming")}))
        trip = TravelPlan.objects.create(user=self.owner, title="Synthetic <b>hills</b>", destination="Synthetic Hills")
        photo = TripPhoto(user=self.owner, travel_plan=trip)
        photo.image.save("synthetic.jpg", ContentFile(drawn("green", (1200, 800))))
        folder = self.root / "photos"
        folder.mkdir()
        (folder / "own.jpg").write_bytes(drawn("blue", (800, 1200)))
        return trip, photo, folder

    def test_photos_are_ticked_and_hidden_in_settings(self):
        trip, photo, folder = self.album()
        self.login()
        self.open("/settings/#photoFrame")
        self.wait.until(lambda _: "Synthetic <b>hills</b>" in self.text("photoTripList"))
        self.memory_click(f'#photoTripList input[value="{trip.pk}"]')
        self.memory_click("#photoTripsSave")
        self.wait.until(lambda _: self.text("photoStatus") == "Saved.")
        self.run_js("document.getElementById('photoFolderPath').value=arguments[0]; document.getElementById('photoFolder').requestSubmit()", str(folder))
        self.wait.until(lambda _: "1 picture in the folder" in self.text("photoStatus"))
        self.memory_click("#photoPicturesSummary")
        self.wait.until(lambda _: self.run_js("return [...document.querySelectorAll('#photoGrid img')].filter(i=>i.complete&&i.naturalWidth).length") == 2)
        self.memory_click(f'[data-photo="t{photo.pk}"]')
        self.wait.until(lambda _: "1, 1 hidden" in self.text("photoPicturesSummary"))
        self.check_section("#photoFrame", "photo-frame-settings")

    def test_the_wall_rests_on_the_photos_and_one_that_leaves_the_frame_leaves_the_screen(self):
        from apps.ml_engine.services import household, photo_frame
        trip, photo, folder = self.album()
        photo_frame.change(self.owner, "folder", {"path": str(folder)}, 0)
        self.login()
        self.run_js("localStorage.setItem('alfred.wall', JSON.stringify({from: '00:00', to: '00:00'}))")  # no night look, whatever the clock says
        self.open("/display/")
        self.run_js("wall.dataset.photoSeconds = 1; wall.dataset.idleSeconds = 1")
        source = lambda: self.run_js("return document.getElementById('wallPhoto').getAttribute('src') || ''")
        self.wait.until(lambda _: "/display/photo/f" in source())
        self.assertEqual(self.run_js("return wall.dataset.view"), "rest")
        self.browser.save_screenshot(str(self.artifacts / "wall-photo.png"))
        self.assertGreater(self.run_js("return document.getElementById('wallPhoto').getBoundingClientRect().height"), 500)
        self.assertEqual(self.run_js("const b=document.getElementById('wallClock').getBoundingClientRect(); return document.elementFromPoint(b.x+b.width/2,b.y+b.height/2).id"), "wallClock")
        (folder / "own.jpg").unlink()
        photo_frame.change(self.owner, "trips", {"trips": [trip.pk]}, household.load(self.owner)["revision"])
        self.wait.until(lambda _: f"/display/photo/t{photo.pk}/" in source())
        photo_frame.change(self.owner, "trips", {"trips": []}, household.load(self.owner)["revision"])
        self.wait.until(lambda _: source() == "" and not self.run_js("return wall.hasAttribute('data-photo')"))
        self.run_js("wall.dataset.idleSeconds = 600")
        self.run_js("document.body.click()")
        self.wait.until(lambda _: self.run_js("return wall.dataset.view") == "full")

    def test_the_family_calendar_is_chosen_on_the_family_page_and_guarded_on_the_wall(self):
        from datetime import timedelta
        from django.utils import timezone
        from apps.mobility.models import TravelPlan
        today = timezone.localdate()
        TravelPlan.objects.create(user=self.owner, title="Synthetic <b>coast</b>", destination="Synthetic Coast", status="ready", start_date=today + timedelta(days=2), end_date=today + timedelta(days=3))
        self.login()
        self.open("/family/")
        self.wait.until(lambda _: "No calendar shows here yet" in self.text("familyCalendarRows"))
        self.run_js("document.getElementById('familyCalendarChoose').open = true; document.getElementById('source-trips').value = 'titles'; document.getElementById('source-google').value = 'busy'")
        self.memory_click("#familyCalendarAdd")
        self.run_js("for (const [id, text] of [['otherName0', 'Synthetic club'], ['otherAddress0', 'nowhere']]) document.getElementById(id).value = text")
        self.memory_click("#familyCalendarForm [type=submit]")
        self.wait.until(lambda _: "Calendar ID" in self.text("familyCalendarStatus"))
        self.run_js("document.getElementById('otherAddress0').value = 'synthetic.club@group.calendar.google.com'")
        self.memory_click("#familyCalendarForm [type=submit]")
        self.wait.until(lambda _: self.text("familyCalendarStatus") == "Saved.")
        self.assertIn("You: Trip: Synthetic <b>coast</b>", self.text("familyCalendarRows"))
        self.assertIn("Your Google Calendar is not connected", self.text("familyCalendarProblems"))
        self.check_section("#familyCalendar", "family-calendar")
        self.memory_click("[data-remove]")
        self.assertFalse(self.run_js("return !!document.querySelector('[data-other]')"))

        self.run_js("localStorage.setItem('alfred.wall', JSON.stringify({from: '00:00', to: '00:00'}))")
        self.open("/display/")
        self.wait.until(lambda _: "Busy" in self.text("wall-family"))
        self.assertNotIn("coast", self.text("wall-family"))
        self.memory_click("#wallDetails")
        self.wait.until(lambda _: "You: Trip: Synthetic <b>coast</b>" in self.text("wall-family"))
        self.browser.save_screenshot(str(self.artifacts / "wall-family.png"))

    def test_leave_times_are_set_in_settings_and_shown_on_home(self):
        from datetime import timedelta
        from django.utils import timezone
        from alfred_ai.services import google_sync
        from apps.ml_engine.services import leave_now
        begins = timezone.localtime() + timedelta(hours=2)
        shown = {"id": "synthetic-1", "title": "Synthetic <b>dentist</b>", "begins": begins, "ends": None, "all_day": False, "private": False, "place": "Synthetic Clinic"}
        self.enterContext(patch.object(google_sync, "status", return_value={"reads_calendar": True}))
        self.enterContext(patch.object(google_sync, "calendar_events", return_value=[shown]))
        self.enterContext(patch.object(leave_now, "_minutes", return_value=25))
        self.enterContext(patch.object(leave_now, "_rain", return_value=("Synthetic City", True)))
        self.enterContext(patch.dict(os.environ, {"TRAVEL_GOOGLE_MAPS_API_KEY": "synthetic"}))
        self.login()
        self.open("/settings/#leaveNow")
        self.wait.until(lambda _: self.run_js("return document.getElementById('leaveMode').options.length") == 4)
        self.memory_click("#leaveOn")
        self.run_js("document.getElementById('leaveStart').value = 'Synthetic Start, Synthetic City'")
        self.memory_click("#leaveForm [type=submit]")
        leave = f"Leave by {begins - timedelta(minutes=25):%H:%M} for Synthetic <b>dentist</b> at {begins:%H:%M}"
        self.wait.until(lambda _: leave in self.text("leaveEvents"))
        self.check_section("#leaveNow", "leave-now")
        self.open("/")
        self.assertIn(leave, self.run_js("return document.getElementById('homeToday').textContent.replace(/\\s+/g, ' ')"))
        self.open("/settings/#leaveNow")
        self.wait.until(lambda _: leave in self.text("leaveEvents"))
        self.memory_click('[data-event="synthetic-1"]')
        self.wait.until(lambda _: "Left out by you" in self.text("leaveEvents"))
        self.assertEqual(leave_now.items(self.owner), [])

    def test_city_warnings_and_advice_open_on_the_briefing_page(self):
        from alfred_ai.services import daily_digest
        weather = {"ok": True, "city": "Synthetic City", "high": 41, "low": 28, "rain_mm": 0, "risks": ["heat"], "text": "Synthetic City: 28-41 °C.", "note": "Forecast, not an official warning.",
                   "source": "Synthetic weather", "stale": False, "as_of": "2027-02-28T03:00:00+00:00"}
        self.enterContext(patch.object(daily_digest, "weather", return_value=weather))
        self.enterContext(patch.object(daily_digest, "news", return_value={"ok": False, "text": "No news.", "items": []}))
        self.enterContext(patch.object(daily_digest, "_place", return_value=({"lat": 18.5, "lon": 73.8, "name": "Synthetic City"}, None)))
        self.enterContext(patch("apps.mobility.services.travel.proactive.official_alerts", return_value=("2027-02-28T03:00:00+00:00", [("x", "Severe alert: <b>Heat</b>", "Synthetic.", "NDMA SACHET")])))
        self.owner.city = "Synthetic City"
        self.owner.save()
        self.login()
        self.open("/briefing/")
        self.assertIn("Hot in Synthetic City today: up to 41 °C", self.text("homeBriefing"))
        self.memory_click("#homeDigestTitle")
        self.wait.until(lambda _: "Older people, hot" in self.text("homeDigestWarnings"))
        shown = self.text("homeDigestWarnings")
        for words in ("Severe alert: <b>Heat</b>", "Children, hot", "Asthma, hot", "not medical advice", "Air quality is not covered here", "Official alerts from NDMA, checked"):
            self.assertIn(words, shown)
        self.check_section("#homeDigest", "city-warnings")

    def test_a_pasted_notice_becomes_a_planned_cut_on_the_bills_page(self):
        from datetime import timedelta
        from django.utils import timezone
        soon = timezone.localdate() + timedelta(days=3)
        self.login()
        self.open("/bills/#outages")
        self.wait.until(lambda _: "No planned cut saved" in self.text("outageRows"))
        self.memory_click("#outageSummary")
        self.run_js("document.getElementById('outageText').value = arguments[0]", f"Power supply will be interrupted on {soon:%d/%m/%Y} from 10 am to 5.30 pm")
        self.memory_click("#outageRead [type=submit]")
        self.wait.until(lambda _: "Filled in" in self.text("outageStatus"))
        self.assertEqual(self.run_js("return ['outageKind','outageOn','outageFrom','outageTo'].map(id => document.getElementById(id).value)"), ["power", soon.isoformat(), "10:00", "17:30"])
        self.run_js("document.getElementById('outageArea').value = 'Synthetic <b>Layout</b>'")
        self.memory_click("#outageForm [type=submit]")
        self.wait.until(lambda _: "10:00 to 17:30" in self.text("outageRows"))
        self.assertIn("Synthetic <b>Layout</b>", self.text("outageRows"))
        self.memory_click("#outageLinkBox summary")
        self.run_js("document.getElementById('outagePowerLink').value = 'https://power.example.org/cuts'")
        self.memory_click("#outageLinkForm [type=submit]")
        self.wait.until(lambda _: "Open the power company's notices" in self.text("outageLinks"))
        self.memory_click("#outageRows [data-act=edit]")
        self.assertEqual(self.text("outageSummary"), "Change this cut")
        self.check_section("#outages", "planned-cuts")

    def voice(self, seconds=0.2):
        """An installed offline voice that says `seconds` of near silence, and a microphone that hears nothing."""
        from apps.ml_engine.services import alarm_clock, speech
        from tests.test_speech import wav_bytes
        self.enterContext(patch.object(alarm_clock, "_sound"))
        self.enterContext(patch.object(speech, "status", return_value={"listen": True, "speak": True, "wake": False}))
        self.enterContext(patch.object(speech, "wake_paused", return_value=False))
        spoken = self.enterContext(patch.object(speech, "speak", side_effect=lambda text, *more: wav_bytes(seconds)))
        fake = self.browser.execute_cdp_cmd("Page.addScriptToEvaluateOnNewDocument", {"source": """
            window.__mic = 0;
            navigator.mediaDevices.getUserMedia = async () => { window.__mic += 1; return new AudioContext().createMediaStreamDestination().stream; };"""})
        self.addCleanup(self.browser.execute_cdp_cmd, "Page.removeScriptToEvaluateOnNewDocument", {"identifier": fake["identifier"]})
        self.addCleanup(self.browser.execute_cdp_cmd, "Storage.clearDataForOrigin", {"origin": self.live_server_url, "storageTypes": "local_storage"})
        return spoken

    def test_the_voice_is_stopped_on_any_page_and_the_follow_up_can_be_switched_off(self):
        from selenium.webdriver.common.keys import Keys
        from tests.test_speech import wav_bytes
        spoken = self.voice(seconds=20)
        self.login()
        self.open("/bills/")
        talk = "window.__end='talking'; AlfredVoice.speak('Synthetic words').then(end => { window.__end = end; });"
        self.memory_click("h1")  # a browser plays no sound before the first touch
        self.run_js(talk)
        self.wait.until(lambda _: self.browser.find_elements(self.By.ID, "voiceStop"))
        self.check_section("#voiceStop", "voice-talking")
        self.memory_click("#voiceStop")
        self.wait.until(lambda _: self.run_js("return window.__end") is False)
        self.assertFalse(self.browser.find_elements(self.By.ID, "voiceStop"))
        self.run_js(talk)
        self.wait.until(lambda _: self.browser.find_elements(self.By.ID, "voiceStop"))
        self.browser.find_element(self.By.TAG_NAME, "body").send_keys(Keys.ESCAPE)
        self.wait.until(lambda _: self.run_js("return window.__end") is False and not self.run_js("return AlfredVoice.speaking"))
        spoken.side_effect = lambda text, *more: wav_bytes(0.2)
        ask = "document.dispatchEvent(new CustomEvent('alfred:voice-question',{detail:{text:'set a timer for 10 minutes'}}))"
        self.open("/ai/insights/")
        self.memory_click("h1")
        self.run_js(ask)
        self.wait.until(lambda _: "Listening a few seconds for a follow-up" in self.text("intelligenceFeedback"))
        self.assertIn("Timer set for 10 minutes", spoken.call_args.args[0])
        self.assertEqual(self.text("intelligenceMic"), "Stop listening")
        self.wait.until(lambda _: "No speech was heard." in self.text("intelligenceFeedback"))  # it closes by itself
        self.open("/settings/#settingsVoiceDevices")
        self.wait.until(lambda _: self.browser.find_element(self.By.ID, "followUpSwitch").is_selected())
        self.memory_click("#followUpSwitch")
        self.wait.until(lambda _: "stops listening after a spoken answer" in self.text("voiceDevicesStatus"))
        self.check_section("#settingsVoiceDevices", "voice-settings")
        self.open("/ai/insights/")
        calls = spoken.call_count
        self.memory_click("h1")
        self.run_js(ask)
        self.wait.until(lambda _: spoken.call_count > calls and not self.run_js("return AlfredVoice.speaking"))
        self.assertEqual(self.run_js("return [window.__mic, AlfredVoice.listening]"), [0, False])  # the microphone never opened

    def test_an_announcement_shows_on_the_named_wall_display(self):
        from apps.ml_engine.services import announcements, everyday
        spoken = self.voice()
        self.login()
        self.open("/display/")
        self.memory_click("#homeCustomise")
        self.run_js("for (const id of ['wallNightFrom','wallNightTo']) { const at=document.getElementById(id); at.value='00:00'; at.dispatchEvent(new Event('change')); }")  # no night, whatever the clock says
        name = self.browser.find_element(self.By.ID, "wallName")
        name.send_keys("Kitchen")
        self.check_section("#homeLayoutDialog", "wall-name")
        self.memory_click("#homeLayoutDialog .cc-layout-foot [value='done']")
        self.wait.until(lambda _: "kitchen" in announcements.displays(self.owner))
        self.assertIn("Announced on Kitchen", everyday.run(self.owner, "announce on the kitchen display: <b>dinner</b> is ready"))
        self.wait.until(lambda _: self.text("wallSayText") == "<b>dinner</b> is ready")
        self.wait.until(lambda _: spoken.called)
        self.assertEqual(spoken.call_args.args[0], "<b>dinner</b> is ready")
        self.check_section("#wallSay", "wall-announcement")
        self.memory_click("#wallSay button")
        self.wait.until(lambda _: not self.run_js("return document.getElementById('wallSay').open"))
        self.wait.until(lambda _: self.run_js("return fetch('/api/display/?parts=&name=Kitchen').then(r=>r.json()).then(d=>Boolean(d.announcement))"))
        self.assertFalse(self.run_js("return document.getElementById('wallSay').open"))  # said once, though the server still holds it

    def test_a_suggestion_is_put_off_on_home_and_the_week_shows_money_in(self):
        from datetime import timedelta
        from django.utils import timezone
        from apps.expenses.models import Expense
        from apps.ml_engine.services import task_bots
        today = timezone.localdate()
        spend = dict(user=self.owner, source="manual", currency="INR", transaction_date=today - timedelta(days=1))
        for _ in range(2):
            Expense.objects.create(merchant="Synthetic <b>Store</b>", category="food", amount="100", direction="debit", classification="expense", **spend)
        Expense.objects.create(merchant="Synthetic Employer", category="income", amount="50000", direction="credit", **spend)
        found = task_bots.run(self.owner, "duplicates", today)
        self.login()
        self.open("/")
        review = f'[data-bot-proposal="{found["proposal_id"]}"]'
        self.wait.until(lambda _: self.browser.find_elements(self.By.CSS_SELECTOR, review))
        self.run_js("const row=document.querySelector(arguments[0]); row.closest('details:not([data-bot-proposal])')?.setAttribute('open',''); row.open=true", review)
        self.check_section(review, "home-later")
        self.memory_click(f"{review} [data-bot-later]")
        self.wait.until(lambda _: "Put off until" in self.text("taskBotsStatus"))
        self.wait.until(lambda _: not self.browser.find_elements(self.By.CSS_SELECTOR, review))
        self.open("/briefing/")
        self.run_js("document.querySelector('#weekReview details').open=true")
        words = self.text("weekReview")
        self.assertIn("Came in: ₹50,000.00 in the last 7 days", words)
        self.assertIn("Scam of the week", words)
        self.assertNotIn("One suggestion", words)  # the only one was put off
        self.check_section("#weekReview", "week-review")


for _name in dir(pages.UserDataBrowserTests):  # only the page helpers are wanted, not every test a second time
    if _name.startswith("test"):
        setattr(DayBrowserTests, _name, None)


def load_tests(loader, tests, pattern):  # nor the imported base class
    return loader.loadTestsFromTestCase(DayBrowserTests)
