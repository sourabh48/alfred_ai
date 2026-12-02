"""Web Push notifications (owner decision 2026-12-03): synthetic subscriptions, a mocked push service, and real RFC 8291
decryption and VAPID signature checks."""
import base64
import json
import os
from tempfile import TemporaryDirectory
from unittest.mock import patch

from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.asymmetric.utils import encode_dss_signature
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from django.contrib.auth import get_user_model
from django.test import TestCase
from django.utils import timezone

from alfred_ai.services import web_push
from alfred_ai.services.public_http import PublicResponse

FCM = "https://fcm.googleapis.com/fcm/send/synthetic-device-1"


def b64(data):
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


def device():
    key = ec.generate_private_key(ec.SECP256R1())
    public = key.public_key().public_bytes(serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint)
    auth = os.urandom(16)
    return key, {"endpoint": FCM, "keys": {"p256dh": b64(public), "auth": b64(auth)}}


def decrypt(body, key, subscription):
    """What the browser does: RFC 8291 in reverse with the device's private key."""
    public, auth = web_push._unb64(subscription["keys"]["p256dh"]), web_push._unb64(subscription["keys"]["auth"])
    salt, size, length = body[:16], int.from_bytes(body[16:20], "big"), body[20]
    server_public, ciphertext = body[21:21 + length], body[21 + length:]
    assert size == 4096
    shared = key.exchange(ec.ECDH(), ec.EllipticCurvePublicKey.from_encoded_point(ec.SECP256R1(), server_public))
    ikm = web_push._hkdf(auth, shared, b"WebPush: info\x00" + public + server_public, 32)
    plain = AESGCM(web_push._hkdf(salt, ikm, b"Content-Encoding: aes128gcm\x00", 16)).decrypt(
        web_push._hkdf(salt, ikm, b"Content-Encoding: nonce\x00", 12), ciphertext, None)
    assert plain.endswith(b"\x02")
    return json.loads(plain[:-1])


class WebPushTests(TestCase):
    def setUp(self):
        self.enterContext(patch.dict(os.environ, {"ALFRED_DATA_DIR": self.enterContext(TemporaryDirectory(prefix="alfred-web-push-synthetic-"))}))
        self.sent = []
        self.status = 201
        self.enterContext(patch("alfred_ai.services.public_http.request", side_effect=self.push_service))
        users = get_user_model().objects
        self.owner = users.create_user("synthetic-push-owner", password="synthetic-pass-123")
        self.other = users.create_user("synthetic-push-other", password="synthetic-pass-123")

    def push_service(self, method, url, *, data=None, headers=None, **_options):
        self.sent.append((method, url, data, headers))
        return PublicResponse(b"", "", self.status)

    def test_only_known_push_services_and_valid_keys_are_accepted(self):
        _key, good = device()
        for endpoint in ("http://fcm.googleapis.com/x", "https://127.0.0.1/x", "https://evil.example/push", "https://user@fcm.googleapis.com/x"):
            with self.assertRaises(web_push.PushError):
                web_push.subscribe(self.owner, {**good, "endpoint": endpoint})
        with self.assertRaises(web_push.PushError):
            web_push.subscribe(self.owner, {**good, "keys": {"p256dh": b64(b"x" * 65), "auth": good["keys"]["auth"]}})
        self.assertTrue(web_push.allowed_endpoint("https://wns2-par02p.notify.windows.com/w/?token=x"))
        web_push.subscribe(self.owner, good, "Synthetic phone")
        self.assertEqual([d["name"] for d in web_push.status(self.owner)["devices"]], ["Synthetic phone"])
        self.assertEqual(web_push.status(self.other)["devices"], [])
        stored = (web_push._root() / f"user-{self.owner.pk}.json").read_text(encoding="utf-8")
        self.assertNotIn("fcm.googleapis.com", stored)  # encrypted at rest

    def test_payload_is_end_to_end_encrypted_and_the_request_is_vapid_signed(self):
        key, subscription = device()
        web_push.subscribe(self.owner, subscription)
        self.assertEqual(web_push.send(self.owner, "Synthetic title", "Synthetic EMI ₹12,000 due", "/loans/"), 1)
        method, url, body, headers = self.sent[0]
        self.assertEqual((method, url, headers["Content-Encoding"], headers["TTL"]), ("POST", FCM, "aes128gcm", "86400"))
        self.assertNotIn("Synthetic".encode(), body)
        self.assertEqual(decrypt(body, key, subscription), {"title": "Synthetic title", "body": "Synthetic EMI ₹12,000 due", "url": "/loans/"})
        token, vapid_key = headers["Authorization"].removeprefix("vapid t=").split(", k=")
        head, claims, signature = token.split(".")
        self.assertEqual(json.loads(web_push._unb64(claims))["aud"], "https://fcm.googleapis.com")
        self.assertEqual(vapid_key, web_push.public_key())
        raw = web_push._unb64(signature)
        public = ec.EllipticCurvePublicKey.from_encoded_point(ec.SECP256R1(), web_push._unb64(vapid_key))
        public.verify(encode_dss_signature(int.from_bytes(raw[:32], "big"), int.from_bytes(raw[32:], "big")),
                      f"{head}.{claims}".encode(), ec.ECDSA(hashes.SHA256()))
        self.assertEqual(web_push.public_key(), vapid_key)  # one key per PC, kept

    def test_dead_subscriptions_are_removed(self):
        web_push.subscribe(self.owner, device()[1])
        self.status = 410
        self.assertEqual(web_push.send(self.owner, "t", "b"), 0)
        self.assertEqual(web_push.status(self.owner)["devices"], [])

    def test_briefing_goes_once_at_the_chosen_hour_only(self):
        web_push.subscribe(self.owner, device()[1])
        hour = timezone.localtime().hour
        with patch("alfred_ai.services.briefing.build", return_value=[{"text": "Synthetic step"}]), \
                patch("alfred_ai.services.briefing.as_text", return_value="Synthetic step"):
            self.assertEqual(web_push.push_due(), 0)  # off until the person picks an hour
            web_push.set_hour(self.owner, hour)
            self.assertEqual(web_push.push_due(), 1)
            self.assertEqual(web_push.push_due(), 0)
        with self.assertRaises(web_push.PushError):
            web_push.set_hour(self.owner, 24)

    def test_api_subscribe_test_and_remove_are_owner_only(self):
        self.assertEqual(self.client.get("/api/settings/web-push/").status_code, 302)
        self.client.force_login(self.owner)
        data = self.client.post("/api/settings/web-push/", {"action": "subscribe", "subscription": device()[1], "name": "Synthetic laptop"},
                                content_type="application/json").json()
        self.assertEqual(len(data["devices"]), 1)
        self.assertEqual(self.client.post("/api/settings/web-push/", {"action": "test"}, content_type="application/json").json()["delivered"], 1)
        self.client.force_login(self.other)
        self.assertEqual(self.client.get("/api/settings/web-push/").json()["devices"], [])
        self.client.post("/api/settings/web-push/", {"action": "remove", "id": data["devices"][0]["id"]}, content_type="application/json")
        self.client.force_login(self.owner)
        self.assertEqual(len(self.client.get("/api/settings/web-push/").json()["devices"]), 1)  # another person cannot remove it
        self.client.post("/api/settings/web-push/", {"action": "remove", "id": data["devices"][0]["id"]}, content_type="application/json")
        self.assertEqual(self.client.get("/api/settings/web-push/").json()["devices"], [])
        self.assertEqual(self.client.get("/service-worker.js")["Service-Worker-Allowed"], "/")
