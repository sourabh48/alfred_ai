"""TEST-05: an outage of Google or Microsoft is called an outage; only a refusal asks the person to connect again."""
from types import SimpleNamespace
from unittest.mock import patch

from django.test import SimpleTestCase

from alfred_ai.services import backup_key, mailbox, social_login
from alfred_ai.services.public_http import PublicHTTPError
from apps.career.services import career_mail


class OutageTests(SimpleTestCase):
    def said(self, error, call):
        with patch.object(social_login, "_client", return_value=("synthetic-id", "synthetic-secret")), \
                patch("apps.integrations.models._decrypt_token", return_value="synthetic"), \
                patch("alfred_ai.services.public_http.request", side_effect=error), self.assertRaises((mailbox.MailboxError, career_mail.MailError, backup_key.BackupKeyError)) as caught:
            call()
        return str(caught.exception)

    def test_only_a_refusal_asks_to_connect_again(self):
        person = SimpleNamespace(pk=1)
        calls = {
            "inbox": (lambda: mailbox._access(person, "google", {"refresh": "x"}), "connect it again"),
            "career": (lambda: career_mail._access(person, {"provider": "google", "refresh": "x"}), "choose your address again"),
            "backup": (lambda: backup_key._call("GET", "https://www.googleapis.com/drive/v3/files", "x"), "refused ALFRED's access"),
        }
        for name, (call, again) in calls.items():
            with self.subTest(service=name):
                self.assertIn("Could not reach", self.said(PublicHTTPError("api_error", status=503), call))
                self.assertIn("Could not reach", self.said(PublicHTTPError("quota_exhausted"), call))
                self.assertIn(again, self.said(PublicHTTPError("api_error", status=400), call))
                self.assertIn(again, self.said(PublicHTTPError("authorization_failed"), call))
