"""Settings > Connected accounts: one sign-in serves every ticked use, a refused right stops only its own use, and disconnecting one use
does not cut off the others. Google is faked; no network."""
import json
import os
from tempfile import TemporaryDirectory
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit

from django.contrib.auth import get_user_model
from django.test import TestCase

from alfred_ai.services import connected_accounts, google_library, google_sync, mailbox, social_login
from alfred_ai.services.public_http import PublicResponse
from apps.career.services import career_mail

KEYS = {"ALFRED_GOOGLE_CLIENT_ID": "g-id", "ALFRED_GOOGLE_CLIENT_SECRET": "g-secret",
        "ALFRED_MICROSOFT_CLIENT_ID": "m-id", "ALFRED_MICROSOFT_CLIENT_SECRET": "m-secret"}


class ConnectedAccountsTests(TestCase):
    def setUp(self):
        self.enterContext(patch.dict(os.environ, {**KEYS, "ALFRED_DATA_DIR": self.enterContext(TemporaryDirectory())}))
        self.owner = get_user_model().objects.create_user("synthetic-accounts", email="owner@example.org")
        self.owner.email_identities.create(provider="google", subject="g-1", email="owner@example.org")
        self.client.force_login(self.owner)

    def start(self, provider, *uses):
        return self.client.get(f"/auth/{provider}/start/", {"purpose": "accounts", "use": uses})

    def connect(self, *uses, refuse=()):
        """Sign in once with Google; the person may leave some boxes on Google's screen unticked."""
        self.query = query = parse_qs(urlsplit(self.start("google", *uses)["Location"]).query)
        granted = " ".join(scope for scope in query["scope"][0].split() if scope not in refuse)

        def google(method, url, **options):
            if "token" in url:
                return PublicResponse(json.dumps({"access_token": "short", "refresh_token": "lasting-secret", "scope": granted}).encode(), "application/json", 200)
            return PublicResponse(json.dumps({"sub": "g-1", "email": "owner@example.org", "email_verified": True}).encode(), "application/json", 200)
        with patch.object(social_login.public_http, "request", side_effect=google):
            response = self.client.get("/auth/google/callback/", {"code": "c", "state": query["state"][0]})
        self.assertEqual(response["Location"], "/settings/#settingsConnectedAccounts")

    def on(self):
        return {use["id"] for account in connected_accounts.status(self.owner) if account["id"] == "google" for use in account["uses"] if use["account"]}

    def test_one_sign_in_connects_every_ticked_use_and_asks_for_nothing_else(self):
        self.connect("inbox", "calendar", "library")
        asked = self.query["scope"][0].split()
        self.assertIn(mailbox.READ["google"], asked)
        for never in (mailbox.MODIFY["google"], career_mail.SEND["google"], google_sync.READ_SCOPE):
            self.assertNotIn(never, asked)
        self.assertEqual(self.query["include_granted_scopes"], ["true"])
        self.assertEqual(self.on(), {"inbox", "calendar", "library"})
        self.connect("career", "briefing")  # added later; the earlier ones stay
        self.assertEqual(self.on(), {"inbox", "calendar", "briefing", "library", "career"})
        page = self.client.get("/settings/").content.decode()
        self.assertIn('id="settingsConnectedAccounts"', page)
        self.assertNotIn("lasting-secret", page)

    def test_a_right_refused_on_googles_screen_stops_only_that_use_and_says_so(self):
        self.connect("inbox", "career", refuse=(career_mail.SEND["google"],))
        self.assertEqual(self.on(), {"inbox"})
        self.assertContains(self.client.get("/settings/"), "Career email: send what I approve one by one, and watch for replies: Tick")
        self.assertNotContains(self.client.get("/settings/"), "watch for replies: Tick")  # shown once

    def test_nothing_ticked_or_an_unknown_use_asks_for_nothing(self):
        for provider, uses in (("github", ("inbox",)), ("microsoft", ("library",)), ("google", ("everything",)), ("google", ())):
            with self.subTest(provider=provider, uses=uses):
                self.assertEqual(self.start(provider, *uses)["Location"], "/settings/#settingsConnectedAccounts")
        self.assertContains(self.client.get("/settings/"), "Tick at least one thing")

    def test_outlook_asks_for_its_own_rights(self):
        asked = parse_qs(urlsplit(self.start("microsoft", "inbox", "career", "library")["Location"]).query)["scope"][0]
        self.assertIn("Mail.Read", asked)
        self.assertIn("Mail.Send", asked)
        self.assertNotIn("Mail.ReadWrite", asked)
        self.assertNotIn("googleapis", asked)

    def test_disconnecting_one_use_keeps_google_access_until_the_last_one_goes(self):
        self.connect("inbox", "calendar", "library")
        with patch.object(connected_accounts.public_http, "request", return_value=PublicResponse({}, "application/json", 200)) as google:
            google_library.disconnect(self.owner)
            mailbox.disconnect(self.owner, "google")
            google.assert_not_called()  # revoking here would also have ended the calendar sync
            self.assertEqual(self.on(), {"calendar"})
            google_sync.disconnect(self.owner)
        google.assert_called_once()
        self.assertEqual(self.on(), set())

    def test_an_inbox_that_may_be_organized_keeps_that_right(self):
        identity = {"provider": "google", "email": "owner@example.org"}
        mailbox.connect(self.owner, identity, "wider-secret", mailbox.MODIFY["google"], True)
        self.assertEqual(connected_accounts.connect(self.owner, identity, "narrow-secret", mailbox.READ["google"], ["inbox"]), [])
        self.assertTrue(mailbox.status(self.owner)["google"]["organize"])
