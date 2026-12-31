"""ALFRED 3.0 family calendar (L3-FAMCAL): who sees whose events, and what of them. Synthetic people; Google is faked."""
from datetime import date, datetime
from types import SimpleNamespace
from unittest.mock import patch
from urllib.parse import unquote

from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.utils import timezone

from alfred_ai.services import google_sync
from apps.family.models import FamilyAccountLink
from apps.ml_engine.services import family_calendar, household
from apps.mobility.models import TravelPlan
from tests.test_google_sync import ConnectedGoogle, Google
from tests.test_persistent_memory import SyntheticEmbeddings

URL = "/api/ai/family-calendar/"
CLUB = "synthetic.club@group.calendar.google.com"
EVENTS = {"primary": [
    {"id": "a", "summary": "Synthetic dentist", "start": {"dateTime": "2027-02-27T09:00:00Z"}, "end": {"dateTime": "2027-02-27T09:30:00Z"}},
    {"id": "b", "summary": "Synthetic secret", "visibility": "private", "start": {"dateTime": "2027-02-28T10:00:00Z"}, "end": {"dateTime": "2027-02-28T11:00:00Z"}},
    {"id": "c", "summary": "Synthetic fair", "start": {"date": "2027-02-26"}, "end": {"date": "2027-03-02"}}],
    CLUB: [{"id": "d", "summary": "Synthetic practice", "start": {"dateTime": "2027-03-01T18:00:00Z"}, "end": {"dateTime": "2027-03-01T19:00:00Z"}}]}


class Calendars(Google):
    """Answers any calendar's event list."""
    def __call__(self, method, url, **kwargs):
        if "/calendars/" in url and "/events?" in url and method == "GET" and "holiday" not in url:
            self.calls.append((method, url, kwargs))
            name = unquote(url.split("/calendars/")[1].split("/events")[0])
            return SimpleNamespace(status=200 if name in EVENTS else 404, json=lambda: {"items": EVENTS.get(name, [])})
        return super().__call__(method, url, **kwargs)


class FamilyCalendarTests(ConnectedGoogle):
    def setUp(self):
        super().setUp()
        self.enterContext(patch("apps.ml_engine.services.persistent_memory.OllamaEmbeddings", return_value=SyntheticEmbeddings()))
        self.enterContext(timezone.override("UTC"))
        cache.clear()
        google_sync._calendars.clear()
        self.now = datetime.fromisoformat("2027-02-27T08:00:00+00:00")
        self.google = Calendars(scope=f"openid email {google_sync.SCOPES} {google_sync.READ_SCOPE}")
        self.enterContext(patch.object(google_sync.public_http, "request", self.google))
        self.partner = get_user_model().objects.create_user("synthetic-partner", first_name="Synthetic", last_name="Partner")
        self.stranger = get_user_model().objects.create_user("synthetic-stranger")
        self.link = FamilyAccountLink.objects.create(created_by=self.owner, linked_user=self.partner, invite_code_hash="synthetic", status="accepted",
                                                     expires_at=timezone.now(), accepted_at=timezone.now())

    def choose(self, user, google="", trips="", others=()):
        family_calendar.change(user, "save", {"shows": {"google": google, "trips": trips}, "others": list(others)}, household.load(user)["revision"])

    def lines(self, user, now=None):
        rows, problems = family_calendar.week(user, now or self.now)
        return [(row["on"], row["when"], row["who"], row["title"]) for row in rows], problems

    def test_nothing_shows_until_the_person_chooses_and_a_private_event_is_only_busy(self):
        self.connect(self.google)
        self.google.calls.clear()
        self.assertEqual((self.lines(self.owner), self.lines(self.partner)), (([], []), ([], [])))
        self.assertEqual(self.google.calls, [])  # not chosen: not even asked for
        self.choose(self.owner, "titles")
        mine = [("2027-02-27", "All day, until 1 Mar", "You", "Synthetic fair"), ("2027-02-27", "09:00 to 09:30", "You", "Synthetic dentist"),
                ("2027-02-28", "10:00 to 11:00", "You", "Busy")]
        self.assertEqual(self.lines(self.owner), (mine, []))
        self.assertEqual([row[2:] for row in self.lines(self.partner)[0]], [(self.owner.username, "Synthetic fair"), (self.owner.username, "Synthetic dentist"), (self.owner.username, "Busy")])
        self.choose(self.owner, "busy")
        self.assertEqual({row[3] for row in self.lines(self.partner)[0]}, {"Busy"})
        self.assertEqual(len([url for _, url, _ in self.google.calls if "/events?" in url]), 1)  # one reading of Google serves them all for five minutes
        self.assertEqual(self.lines(self.stranger), ([], []))

    def test_unlinking_ends_it_and_a_hidden_profile_has_no_name(self):
        self.connect(self.google)
        self.choose(self.owner, "titles")
        FamilyAccountLink.objects.update(share_profile_summary=False)
        self.assertEqual({row[2] for row in self.lines(self.partner)[0]}, {"Family member"})
        FamilyAccountLink.objects.update(status="revoked")
        self.assertEqual(self.lines(self.partner), ([], []))

    def test_other_calendars_and_one_that_cannot_be_read(self):
        self.connect(self.google)
        self.choose(self.owner, others=[{"name": "Club", "address": CLUB, "show": "titles"}, {"name": "Gone", "address": "gone@group.calendar.google.com", "show": "busy"}])
        self.assertEqual(self.lines(self.owner), ([("2027-03-01", "18:00 to 19:00", "You", "Synthetic practice")], ["One of your other calendars could not be read. Check its address."]))
        for others in ([{"name": "Club", "address": "https://example.com/x", "show": "busy"}], [{"name": "", "address": CLUB, "show": "busy"}], [{"name": "Club", "address": CLUB, "show": "all"}],
                       [{"name": "Club", "address": CLUB, "show": []}], [{"name": "Club", "address": CLUB, "show": ""}] * 6, ["x"], "x"):
            body = {"action": "save", "fields": {"shows": {"google": "", "trips": ""}, "others": others}, "revision": household.load(self.owner)["revision"]}
            self.assertEqual(self.client.post(URL, body, content_type="application/json").status_code, 400, others)
        for shows in ({"google": "busy"}, {"google": "busy", "trips": 1}, [], {"google": [], "trips": ""}):
            self.assertEqual(self.client.post(URL, {"action": "save", "fields": {"shows": shows, "others": []}, "revision": 1}, content_type="application/json").status_code, 400, shows)

    def test_alfreds_own_trips_show_without_google_and_job_dates_never_do(self):
        TravelPlan.objects.create(user=self.owner, title="Synthetic hills", destination="Synthetic Hills", status="ready", start_date=date(2027, 2, 25), end_date=date(2027, 2, 28))
        TravelPlan.objects.create(user=self.owner, title="Synthetic later", status="ready", start_date=date(2027, 3, 6), end_date=date(2027, 3, 8))
        TravelPlan.objects.create(user=self.owner, title="Synthetic last", status="ready", start_date=date(2027, 3, 5), end_date=date(2027, 3, 5))
        own = {"follow-up-1": {"summary": "Follow up: Synthetic employer", "start": {"date": "2027-02-27"}, "end": {"date": "2027-02-28"}}, **google_sync.events(self.owner, date(2027, 2, 27))}
        self.choose(self.owner, trips="titles")
        with patch.object(google_sync, "events", return_value=own):
            self.assertEqual(self.lines(self.partner)[0], [("2027-02-27", "All day, until 28 Feb", self.owner.username, "Trip: Synthetic hills"), ("2027-03-05", "All day", self.owner.username, "Trip: Synthetic last")])
        self.choose(self.owner, "busy")
        self.assertEqual(self.lines(self.owner)[1], ["Your Google Calendar is not connected. Allow it in Settings, under Phone calendar and tasks."])

    def test_the_wall_tells_a_guest_only_that_somebody_is_busy(self):
        self.connect(self.google)
        self.choose(self.owner, "titles")
        with patch("django.utils.timezone.now", return_value=self.now):
            guest, own = (self.client.get(f"/api/display/?parts=family{extra}") for extra in ("", "&details=1"))
        for word in ("dentist", "fair", self.owner.username, "You"):
            self.assertNotIn(word, guest.content.decode())
        self.assertEqual(guest.json()["parts"]["family"]["rows"][1], {"text": "Busy", "on": "2027-02-27", "when": "09:00 to 09:30"})
        self.assertEqual(own.json()["parts"]["family"]["rows"][1]["text"], "You: Synthetic dentist")

    def test_the_page_answers_only_the_person(self):
        self.assertEqual(self.client.get(URL).json()["linked"], 1)
        self.client.logout()
        self.assertIn(self.client.get(URL).status_code, (401, 403))
