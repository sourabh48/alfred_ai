"""Audit 2026-12-30, SEC-04: another device on the home network that uses plain http is signed in for hours, not a year."""
from datetime import timedelta
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.contrib.sessions.models import Session
from django.test import Client, TestCase, override_settings
from django.utils import timezone

from apps.users.models import EmailIdentity

HOURS = 12
DAY = 24 * 60 * 60
PHONE = {"REMOTE_ADDR": "192.168.1.50", "HTTP_HOST": "192.168.1.20:8000", "SERVER_PORT": "8000"}
SECURE = {**PHONE, "HTTP_HOST": "192.168.1.20:8443", "SERVER_PORT": "8443", "secure": True}
THIS_PC = {"HTTP_HOST": "localhost:8000", "SERVER_PORT": "8000"}


@override_settings(ALFRED_LAN_ACCESS=True, ALLOWED_HOSTS=["192.168.1.20", "localhost", "testserver"])
class HomeSignInTests(TestCase):
    def setUp(self):
        self.enterContext(patch("alfred_ai.services.native_web.lan_addresses", return_value=["192.168.1.20"]))
        self.owner = get_user_model().objects.create_user("home-synthetic", password="unused-synthetic")
        EmailIdentity.objects.create(user=self.owner, provider="google", email="home@example.test", subject="home-1")

    def left(self, client):
        """Seconds until the sign-in kept on this PC ends."""
        return (Session.objects.get(pk=client.session.session_key).expire_date - timezone.now()).total_seconds()

    def signed_in(self, **where):
        client = Client()
        client.force_login(self.owner)  # Django's own year, as before
        self.assertGreater(self.left(client), 300 * DAY)
        self.assertEqual(client.get("/settings/", **where).status_code, 200)
        return client

    def test_plain_http_from_another_device_ends_after_twelve_hours_and_visits_do_not_extend_it(self):
        phone = self.signed_in(**PHONE)
        self.assertAlmostEqual(self.left(phone), HOURS * 3600, delta=120)
        self.assertLessEqual(phone.cookies["sessionid"]["max-age"], HOURS * 3600)
        later = timezone.now() + timedelta(hours=11)
        with patch("django.utils.timezone.now", return_value=later):
            self.assertEqual(phone.get("/settings/", **PHONE).status_code, 200)
        self.assertAlmostEqual(self.left(phone), HOURS * 3600, delta=120)
        with patch("django.utils.timezone.now", return_value=later + timedelta(hours=2)):
            self.assertEqual(phone.get("/settings/", **PHONE).status_code, 302)  # to the sign-in page

    def test_a_sign_in_that_was_sent_in_plain_does_not_become_a_year_over_https(self):
        phone = self.signed_in(**PHONE)
        phone.get("/settings/", **SECURE)
        self.assertLess(self.left(phone), HOURS * 3600 + 120)

    def test_https_and_this_pc_keep_the_year(self):
        for where in (SECURE, THIS_PC, {**THIS_PC, "REMOTE_ADDR": "192.168.1.20", "HTTP_HOST": "192.168.1.20:8000"}):
            with self.subTest(where=where):
                self.assertGreater(self.left(self.signed_in(**where)), 300 * DAY)

    def test_a_phone_approved_on_the_pc_starts_with_the_short_sign_in(self):
        from alfred_ai.services import social_login
        phone, pc = Client(), Client()
        pc.force_login(self.owner)
        with patch.object(social_login, "configured", return_value=["google"]):
            code = phone.get("/phone/", **PHONE).context["code"]
            sent = pc.post("/phone/approve/", {"code": code}, content_type="application/json", **THIS_PC)
            self.assertEqual(sent.status_code, 200, sent.content)
            self.assertEqual(phone.get("/phone/?check=1", **PHONE).json()["state"], "approved")
        self.assertAlmostEqual(self.left(phone), HOURS * 3600, delta=120)
