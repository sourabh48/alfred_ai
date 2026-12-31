"""Audit 2026-12-30, DATA-07 and DATA-08: the web server and the worker write the same small files. Google and Telegram are
stand-ins; no network."""
import os
from datetime import timedelta
from pathlib import Path
import subprocess
import sys
import tempfile
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.utils import timezone

from alfred_ai.services import google_sync, private_files, telegram_bot, web_push
from alfred_ai.services.public_http import PublicHTTPError
from apps.mobility.models import TravelPlan
from tests import test_google_sync, test_telegram_bot

HOLD = """import sys, time
sys.path.insert(0, sys.argv[2])
from alfred_ai.services.private_files import locked
with locked(sys.argv[1]):
    print("held", flush=True)
    sys.stdin.readline()
"""


class OtherProcess:
    """Another ALFRED process that is changing the file right now."""
    def __init__(self, path):
        Path(path).parent.mkdir(parents=True, exist_ok=True)
        self.path = path

    def __enter__(self):
        self.child = subprocess.Popen([sys.executable, "-c", HOLD, str(self.path), str(Path(__file__).resolve().parents[1])],
                                      stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)
        assert self.child.stdout.readline().strip() == "held"

    def __exit__(self, *_):
        self.child.communicate("\n", timeout=30)


def refused(path):
    """Every read of one file fails, as when another program holds it."""
    real = Path.read_text

    def read(found, *args, **kwargs):
        if found == path:
            raise PermissionError(13, "synthetic")
        return real(found, *args, **kwargs)
    return patch.object(Path, "read_text", read)


class GoogleSyncTests(test_google_sync.ConnectedGoogle):
    def setUp(self):
        super().setUp()
        self.connect()
        self.today = timezone.localdate()

    def trips(self, count):
        for number in range(count):
            TravelPlan.objects.create(user=self.owner, title=f"Trip {number}", destination="Goa", status="planned",
                                      start_date=self.today + timedelta(days=10 + number), end_date=self.today + timedelta(days=11 + number))

    def sync(self, google):
        with patch.object(google_sync.public_http, "request", google):
            return google_sync.sync(self.owner)

    def test_after_an_error_only_what_google_does_not_have_is_sent(self):
        """Five trips, Google fails at the third: 2 arrive, then 3 more, so 5 events and never a double."""
        self.trips(5)

        class Failing(test_google_sync.Google):
            sent = 0

            def __call__(self, method, url, **kwargs):
                if method == "POST" and url.endswith("/events"):
                    self.sent += 1
                    if self.sent == 3:
                        raise PublicHTTPError("api_error")
                return super().__call__(method, url, **kwargs)
        first, second = Failing(), test_google_sync.Google()
        second.next_id = 100
        with self.assertRaises(google_sync.SyncError):
            self.sync(first)
        self.assertEqual(google_sync.status(self.owner)["events"], 2)
        self.assertEqual(self.sync(second)["events"], 5)
        posted = [kw["json_body"]["summary"] for google in (first, second) for method, url, kw in google.calls if method == "POST" and url.endswith("/events")]
        self.assertEqual(sorted(posted), [f"Trip: Trip {number}" for number in range(5)])
        self.assertEqual([url for method, url, _ in second.calls if method == "POST" and url.endswith(("/calendars", "/lists"))], [])

    def test_disconnect_during_a_sync_stays_disconnected(self):
        self.trips(2)
        owner = self.owner

        class Pressed(test_google_sync.Google):
            def __call__(self, method, url, **kwargs):
                if method == "POST" and url.endswith("/events"):
                    google_sync.disconnect(owner)
                return super().__call__(method, url, **kwargs)
        with self.assertRaises(google_sync.SyncError):
            self.sync(Pressed())
        self.assertFalse(google_sync._path(self.owner).exists())
        self.assertFalse(google_sync.status(self.owner)["connected"])

    def test_two_syncs_never_run_at_once(self):
        self.trips(1)
        google = test_google_sync.Google()
        with OtherProcess(google_sync._folder() / f"user-{self.owner.pk}-sync.lock"), self.assertRaisesRegex(google_sync.SyncError, "right now"):
            self.sync(google)
        self.assertEqual(google.calls, [])

    def test_a_connection_that_cannot_be_read_is_kept(self):
        path = google_sync._path(self.owner)
        before = path.read_bytes()
        with patch("time.sleep"), refused(path):
            for work in (google_sync.sync, google_sync.disconnect):
                with self.assertRaises(google_sync.SyncError):
                    work(self.owner)
        self.assertEqual(path.read_bytes(), before)


class TelegramLinksTests(TestCase):
    def setUp(self):
        self.enterContext(patch.dict(os.environ, {"ALFRED_DATA_DIR": self.enterContext(tempfile.TemporaryDirectory(prefix="alfred-shared-")),
                                                  **test_telegram_bot.TOKEN}))
        self.owner = get_user_model().objects.create_user("shared-owner", password="synthetic-pass-123")
        telegram_bot._path().parent.mkdir()
        telegram_bot._save({"links": {"111": self.owner.pk}, "offset": 5, "push": {}})
        self.before = telegram_bot._path().read_bytes()

    def test_a_file_that_cannot_be_read_does_not_unlink_everyone(self):
        self.client.force_login(self.owner)
        with patch("time.sleep"), refused(telegram_bot._path()):
            self.assertRaises(OSError, telegram_bot.set_push, self.owner, True)
            reply = self.client.post("/api/settings/telegram/", {"action": "unlink"}, content_type="application/json")
        self.assertEqual(reply.status_code, 503)
        self.assertEqual(telegram_bot._path().read_bytes(), self.before)

    def test_a_damaged_file_is_kept_aside(self):
        telegram_bot._path().write_text('{"links": {"111"')
        telegram_bot.set_push(self.owner, True, 7)
        kept, = telegram_bot._path().parent.glob("telegram-links.json.damaged-*")
        self.assertEqual(kept.read_text(), '{"links": {"111"')
        self.assertEqual(telegram_bot.push_setting(self.owner), {"on": True, "hour": 7})

    def test_a_change_waits_for_the_other_process(self):
        real = private_files.locked
        with patch.object(private_files, "locked", side_effect=lambda path: real(path, 0.2)), \
                OtherProcess(telegram_bot._path().with_suffix(".lock")), self.assertRaises(TimeoutError):
            telegram_bot.unlink(self.owner)
        self.assertEqual(telegram_bot._path().read_bytes(), self.before)
        self.assertEqual(telegram_bot.unlink(self.owner), 1)


    def test_a_question_that_names_a_relative_is_not_sent_out(self):
        """Security item N9."""
        from apps.family.models import Dependent
        Dependent.objects.create(user=self.owner, name="Synthetika", age=9, relation="Child")
        with patch("apps.ml_engine.services.web_lookup.search") as search:
            self.assertIn("looks personal", telegram_bot.answer_for(self.owner, "Who is Synthetika in the news today?"))
        search.assert_not_called()


class PushDevicesTests(TestCase):
    def setUp(self):
        self.enterContext(patch.dict(os.environ, {"ALFRED_DATA_DIR": self.enterContext(tempfile.TemporaryDirectory(prefix="alfred-shared-"))}))
        self.owner = get_user_model().objects.create_user("push-owner", password="synthetic-pass-123")
        self.key = web_push.public_key()
        web_push._write(web_push._person_path(self.owner), {"devices": [{"id": "d1", "endpoint": "https://fcm.googleapis.com/synthetic", "name": "Phone"}], "hour": 7})

    def test_a_file_that_cannot_be_read_keeps_the_devices_and_the_key(self):
        person, vapid = web_push._person_path(self.owner), web_push._root() / "vapid.json"
        before = person.read_bytes(), vapid.read_bytes()
        with patch("time.sleep"), refused(person), self.assertRaises(web_push.PushError):
            web_push.set_hour(self.owner, 9)
        with patch("time.sleep"), refused(vapid), self.assertRaises(web_push.PushError):
            web_push.public_key()
        self.assertEqual((person.read_bytes(), vapid.read_bytes()), before)
        self.assertEqual((web_push.public_key(), web_push.status(self.owner)["devices"][0]["id"]), (self.key, "d1"))

    def test_a_damaged_file_is_kept_aside(self):
        path = web_push._person_path(self.owner)
        path.write_text("damaged")
        web_push.set_hour(self.owner, 9)
        self.assertEqual([found.read_text() for found in path.parent.glob("*.damaged-*")], ["damaged"])
        self.assertEqual(web_push.status(self.owner)["hour"], 9)

    def test_a_removed_phone_whose_notifications_could_not_stop_is_not_called_done(self):
        from alfred_ai.services import mobile_devices
        mobile_devices._save({"devices": {"p1": {"user": self.owner.pk, "name": "Phone", "push": "https://fcm.googleapis.com/synthetic"}}})
        with patch("time.sleep"), refused(web_push._person_path(self.owner)), self.assertRaisesRegex(mobile_devices.MobileError, "was removed, but"):
            mobile_devices.revoke(self.owner, "p1")
        self.assertTrue(mobile_devices.devices(self.owner)[0]["revoked"])
        mobile_devices.revoke(self.owner, "p1")
        self.assertEqual(web_push.status(self.owner)["devices"], [])
