"""LINK2-002..004: phones pair by QR code and passkey approved on the PC, sign in with short tokens, are blocked when
removed, approve drafts and send files.

A simulated authenticator (P-256 keys from the cryptography package) plays the phone; no real phone, Tailscale or
internet is involved, and requests "through the edge" carry the headers alfred-link.exe adds.
"""
import base64
import hashlib
import json
import os
import struct
import time
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import skipUnless
from unittest.mock import patch

from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.asymmetric.utils import decode_dss_signature
from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.test import TestCase

from alfred_ai.services import mobile_devices, passkeys
from alfred_ai.services.mobile_uploads import scan as real_scan

HOST = "alfred-ab12.synthetic.ts.net"
SECRET = "synthetic-edge-secret"


def b64(data):
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


def cbor(value):
    """Just enough CBOR to build what a phone sends."""
    def head(major, n):
        if n < 24:
            return bytes([major << 5 | n])
        for info, size in ((24, 1), (25, 2), (26, 4)):
            if n < 1 << (8 * size):
                return bytes([major << 5 | info]) + n.to_bytes(size, "big")
        raise ValueError
    if isinstance(value, bool):
        return bytes([0xF5 if value else 0xF4])
    if isinstance(value, int):
        return head(0, value) if value >= 0 else head(1, -1 - value)
    if isinstance(value, bytes):
        return head(2, len(value)) + value
    if isinstance(value, str):
        return head(3, len(value.encode())) + value.encode()
    if isinstance(value, dict):
        return head(5, len(value)) + b"".join(cbor(k) + cbor(v) for k, v in value.items())
    raise TypeError(value)


class Phone:
    """A simulated phone: a passkey on its authenticator and its own WebCrypto-style device key."""
    def __init__(self, host=HOST):
        self.host, self.passkey, self.device_key = host, ec.generate_private_key(ec.SECP256R1()), ec.generate_private_key(ec.SECP256R1())
        self.credential, self.count = os.urandom(32), 0

    def raw_sign(self, key, message: bytes) -> str:
        r, s = decode_dss_signature(key.sign(message, ec.ECDSA(hashes.SHA256())))
        return b64(r.to_bytes(32, "big") + s.to_bytes(32, "big"))

    def spki(self):
        return b64(self.device_key.public_key().public_bytes(serialization.Encoding.DER, serialization.PublicFormat.SubjectPublicKeyInfo))

    def client(self, kind, challenge, origin=None):
        return json.dumps({"type": kind, "challenge": challenge, "origin": origin or f"https://{self.host}", "crossOrigin": False}).encode()

    def auth_data(self, flags, extra=b"", rp=None):
        self.count += 1
        return hashlib.sha256((rp or self.host).encode()).digest() + bytes([flags]) + struct.pack(">I", self.count) + extra

    def create(self, challenge, *, flags=0x45, origin=None, rp=None):
        numbers = self.passkey.public_key().public_numbers()
        cose = cbor({1: 2, 3: -7, -1: 1, -2: numbers.x.to_bytes(32, "big"), -3: numbers.y.to_bytes(32, "big")})
        data = self.auth_data(flags, bytes(16) + struct.pack(">H", len(self.credential)) + self.credential + cose, rp)
        return {"clientDataJSON": b64(self.client("webauthn.create", challenge, origin)),
                "attestationObject": b64(cbor({"fmt": "none", "attStmt": {}, "authData": data})),
                "deviceSignature": self.raw_sign(self.device_key, f"pair.{challenge}".encode())}

    def get(self, challenge, *, count=None):
        if count is not None:
            self.count = count - 1
        client, data = self.client("webauthn.get", challenge), self.auth_data(0x05)
        signature = self.passkey.sign(data + hashlib.sha256(client).digest(), ec.ECDSA(hashes.SHA256()))
        return {"id": b64(self.credential), "clientDataJSON": b64(client), "authenticatorData": b64(data), "signature": b64(signature)}


class PhoneCase(TestCase):
    def setUp(self):
        cache.clear()
        mobile_devices._rp.update(at=0.0, id="")
        self.root = Path(self.enterContext(TemporaryDirectory(prefix="alfred-mobile-synthetic-")))
        self.enterContext(patch.dict(os.environ, {"ALFRED_DATA_DIR": str(self.root), "ALFRED_LINK_EDGE_SECRET": SECRET}))
        self.enterContext(patch("alfred_ai.services.alfred_link.status", return_value={"address": f"https://{HOST}/"}))
        self.alert = self.enterContext(patch.object(mobile_devices, "alert"))
        users = get_user_model().objects
        self.owner = users.create_superuser("synthetic-phone-owner", password="unused-synthetic-pass-1")
        self.other = users.create_user("synthetic-phone-other", password="unused-synthetic-pass-1")
        self.client.force_login(self.owner)

    def edge(self, method, path, body=None, token=None, **headers):
        extra = {"HTTP_X_ALFRED_EDGE": "funnel", "HTTP_X_ALFRED_EDGE_SECRET": SECRET, "HTTP_X_ALFRED_CLIENT_IP": "8.8.4.4", **headers}
        if token:
            extra["HTTP_AUTHORIZATION"] = f"Bearer {token}"
        call = self.client.post if method == "POST" else self.client.get
        return call(path, json.dumps(body) if body is not None else None, content_type="application/json", **extra) if method == "POST" \
            else call(path, **extra)

    def pc(self, body):
        return self.client.post("/api/settings/mobile-devices/", json.dumps(body), content_type="application/json")

    def pair(self, phone=None, name="Synthetic Pixel"):
        phone = phone or Phone()
        started = self.pc({"action": "pair"}).json()
        secret = started["url"].split("#", 1)[1]
        options = self.edge("POST", "/pair/api/", {"action": "options", "ticket": secret}).json()
        reply = self.edge("POST", "/pair/api/", {"action": "register", "ticket": secret, "name": name,
                                                 "credential": phone.create(options["challenge"]), "device_key": phone.spki()})
        self.assertEqual(reply.status_code, 200, reply.content)
        return phone, started, secret, options, reply.json()["code"]

    def finish(self, started, secret):
        self.assertEqual(self.pc({"action": "approve", "ticket": started["ticket"]}).status_code, 200)
        return self.edge("POST", "/pair/api/", {"action": "status", "ticket": secret}).json()


class MobileDeviceTests(PhoneCase):
    def test_a_phone_pairs_with_a_passkey_after_the_pc_approves_the_same_code_and_then_signs_in(self):
        phone, started, secret, options, code = self.pair()
        self.assertTrue(started["url"].startswith(f"https://{HOST}/pair/#"))
        self.assertIn("<svg", started["qr"])
        self.assertEqual(options["rp"]["id"], HOST)
        self.assertEqual(options["authenticatorSelection"]["userVerification"], "required")
        self.assertEqual(self.edge("POST", "/pair/api/", {"action": "status", "ticket": secret}).json(), {"state": "ready", "code": code})
        state = self.pc({"action": "status", "ticket": started["ticket"]}).json()
        self.assertEqual((state["state"], state["code"], state["name"]), ("ready", code, "Synthetic Pixel"))
        tokens = self.finish(started, secret)
        self.assertEqual(tokens["state"], "approved")
        self.assertEqual(self.edge("POST", "/pair/api/", {"action": "status", "ticket": secret}).status_code, 404)  # handed over once
        me = self.edge("GET", "/api/m/me/", token=tokens["access"])
        self.assertEqual(me.status_code, 200, me.content)
        self.assertEqual(me.json()["device"], "Synthetic Pixel")
        self.alert.assert_called_once()
        listed = self.pc({"action": "status", "ticket": "gone"})
        self.assertEqual(listed.status_code, 404)
        device, = self.client.get("/api/settings/mobile-devices/").json()["devices"]
        self.assertEqual([a["action"] for a in device["audit"]][:2], ["me", "paired"])
        stored = (self.root / "artifacts" / "mobile-devices" / "devices.json").read_text(encoding="utf-8")
        self.assertNotIn(tokens["refresh"], stored)
        self.assertNotIn("Synthetic Pixel", stored)  # the file is encrypted

    def test_the_pc_can_reject_and_a_used_or_wrong_qr_code_is_refused(self):
        phone, started, secret, options, code = self.pair()
        self.assertEqual(self.pc({"action": "reject", "ticket": started["ticket"]}).json()["state"], "rejected")
        self.assertEqual(self.edge("POST", "/pair/api/", {"action": "status", "ticket": secret}).json()["state"], "rejected")
        self.assertEqual(self.edge("POST", "/pair/api/", {"action": "options", "ticket": secret}).status_code, 409)
        self.assertEqual(self.edge("POST", "/pair/api/", {"action": "options", "ticket": "x" * 43}).status_code, 404)
        self.client.force_login(self.other)
        self.assertEqual(self.pc({"action": "approve", "ticket": started["ticket"]}).status_code, 404)  # not their pairing

    def test_a_passkey_for_another_address_or_without_unlocking_or_an_old_challenge_is_refused(self):
        for broken in ({"origin": "https://evil.example"}, {"rp": "evil.example"}, {"flags": 0x41}):
            with self.subTest(broken=broken):
                phone = Phone()
                started = self.pc({"action": "pair"}).json()
                secret = started["url"].split("#", 1)[1]
                options = self.edge("POST", "/pair/api/", {"action": "options", "ticket": secret}).json()
                reply = self.edge("POST", "/pair/api/", {"action": "register", "ticket": secret, "name": "x",
                                                         "credential": phone.create(options["challenge"], **broken), "device_key": phone.spki()})
                self.assertEqual(reply.status_code, 400, reply.content)
        phone = Phone()
        started = self.pc({"action": "pair"}).json()
        secret = started["url"].split("#", 1)[1]
        self.edge("POST", "/pair/api/", {"action": "options", "ticket": secret})
        reply = self.edge("POST", "/pair/api/", {"action": "register", "ticket": secret, "name": "x",
                                                 "credential": phone.create(b64(b"old challenge" * 3)), "device_key": phone.spki()})
        self.assertEqual(reply.status_code, 400)

    def test_phone_paths_refuse_requests_that_did_not_come_through_alfred_link(self):
        self.assertEqual(self.client.post("/pair/api/", json.dumps({"action": "options"}), content_type="application/json").status_code, 403)
        self.assertEqual(self.client.get("/api/m/me/").status_code, 403)
        forged = self.client.get("/api/m/me/", HTTP_X_ALFRED_EDGE="funnel", HTTP_X_ALFRED_EDGE_SECRET="guess")
        self.assertEqual(forged.status_code, 403)
        # Tailscale identity headers never sign anyone in
        tailscale = self.edge("GET", "/api/m/me/", HTTP_TAILSCALE_USER_LOGIN=self.owner.username, HTTP_TAILSCALE_USER_NAME="Owner")
        self.assertEqual(tailscale.status_code, 401)
        self.assertEqual(self.edge("GET", "/settings/").status_code, 404)

    def test_refresh_needs_the_phones_own_key_rotates_and_a_passkey_is_needed_after_seven_days(self):
        phone, started, secret, _, _ = self.pair()
        tokens = self.finish(started, secret)
        device, refresh = tokens["device"], tokens["refresh"]

        def ask(token, key=None, stamp=None):
            stamp = stamp or int(time.time())
            return self.edge("POST", "/api/m/token/", {"action": "refresh", "device": device, "refresh": token, "stamp": stamp,
                                                      "signature": phone.raw_sign(key or phone.device_key, f"refresh.{device}.{stamp}.{token}".encode())})
        self.assertEqual(ask(refresh, key=ec.generate_private_key(ec.SECP256R1())).status_code, 401)  # another key
        self.assertEqual(ask(refresh, stamp=int(time.time()) - 600).status_code, 401)  # an old signature
        fresh = ask(refresh)
        self.assertEqual(fresh.status_code, 200, fresh.content)
        self.assertEqual(ask(refresh).status_code, 401)  # the old refresh token no longer works
        newer = fresh.json()["refresh"]
        with patch.object(mobile_devices, "_now", return_value=time.time() + 8 * 86400):
            needed = ask(newer, stamp=int(time.time() + 8 * 86400))
        self.assertEqual((needed.status_code, needed.json().get("passkey")), (401, True))
        challenge = self.edge("POST", "/api/m/token/", {"action": "challenge", "device": device}).json()
        self.assertEqual(challenge["allowCredentials"][0]["id"], b64(phone.credential))
        signed = self.edge("POST", "/api/m/token/", {"action": "passkey", "device": device, "assertion": phone.get(challenge["challenge"])})
        self.assertEqual(signed.status_code, 200, signed.content)
        me = self.edge("GET", "/api/m/me/", token=signed.json()["access"]).json()
        self.assertTrue(me["passkey_fresh"])
        challenge = self.edge("POST", "/api/m/token/", {"action": "challenge", "device": device}).json()
        replay = self.edge("POST", "/api/m/token/", {"action": "passkey", "device": device, "assertion": phone.get(challenge["challenge"], count=1)})
        self.assertEqual(replay.status_code, 401)  # the signature counter went backwards: a copied passkey

    def test_an_access_token_lasts_fifteen_minutes(self):
        _, started, secret, _, _ = self.pair()
        tokens = self.finish(started, secret)
        with patch("django.core.signing.time.time", return_value=time.time() + 16 * 60):
            self.assertEqual(self.edge("GET", "/api/m/me/", token=tokens["access"]).status_code, 401)

    def test_a_removed_phone_is_blocked_at_once_and_told_to_wipe(self):
        _, started, secret, _, _ = self.pair()
        tokens = self.finish(started, secret)
        self.client.force_login(self.other)
        self.assertEqual(self.pc({"action": "revoke", "device": tokens["device"]}).status_code, 404)  # not theirs
        self.client.force_login(self.owner)
        self.assertEqual(self.pc({"action": "revoke", "device": tokens["device"]}).status_code, 200)
        blocked = self.edge("GET", "/api/m/me/", token=tokens["access"])
        self.assertEqual((blocked.status_code, blocked.json().get("revoked")), (401, True))
        refused = self.edge("POST", "/api/m/token/", {"action": "challenge", "device": tokens["device"]})
        self.assertEqual((refused.status_code, refused.json().get("revoked")), (401, True))
        self.assertTrue(self.client.get("/api/settings/mobile-devices/").json()["devices"][0]["revoked"])

    def test_a_burst_of_failed_sign_ins_alerts_the_owner_once(self):
        for _ in range(12):
            self.edge("GET", "/api/m/me/", token="forged")
        self.alert.assert_called_once()
        self.assertEqual(self.alert.call_args.args[0], self.owner)

    def test_an_unsigned_callers_device_text_never_grows_the_audit_log(self):
        """Audit 2026-12-22: a 200 KB "device" from the internet was written whole to the phone audit log on each refusal."""
        for _ in range(3):
            refused = self.edge("POST", "/api/m/token/", {"action": "refresh", "device": "x" * 200_000})
            self.assertEqual(refused.status_code, 401)
        lines = (mobile_devices.folder() / "audit.jsonl").read_text(encoding="utf-8").splitlines()
        self.assertTrue(lines)
        self.assertLessEqual(max(map(len, lines)), 300)

    def test_pairing_needs_remote_access_set_up_and_the_phone_pages_load(self):
        with patch("alfred_ai.services.alfred_link.status", return_value={"address": ""}):
            mobile_devices._rp.update(at=0.0, id="")
            self.assertEqual(self.pc({"action": "pair"}).status_code, 409)
        for path in ("/pair/", "/m/"):
            page = self.edge("GET", path)
            self.assertEqual((page.status_code, page["Cache-Control"]), (200, "no-store"))
            self.assertIn('src="/m/assets/link.js"', page.content.decode())
        script = self.edge("GET", "/m/assets/link.js")
        self.assertIn("deleteDatabase", script.content.decode())
        self.assertEqual(self.edge("GET", "/m/assets/settings.js").status_code, 404)


class MobileHomeTests(PhoneCase):
    """LINK2-003: the phone's home and its draft approvals."""

    def setUp(self):
        super().setUp()
        from django.test import override_settings
        from scripts.exercise_materialized_cache_traffic import _offline_fixture_patches
        self.enterContext(override_settings(MEDIA_ROOT=self.root / "media", ALFRED_ABUSE_THROTTLE_DIR=str(self.root / "limits")))
        self.enterContext(_offline_fixture_patches())

    def stage(self, user=None):
        from django.core.files.uploadedfile import SimpleUploadedFile
        from apps.expenses.services.statement_lifecycle import apply_parsed_statement_upload
        from tests.test_expense_money_identity import parsed_fixture
        return apply_parsed_statement_upload(user=user or self.owner, parsed=parsed_fixture(), statement_kind="bank_statement",
            statement_file=SimpleUploadedFile("synthetic.pdf", b"%PDF-1.4 synthetic retained source")).upload

    def test_home_lists_drafts_without_amounts_and_approving_money_needs_a_fresh_passkey(self):
        from apps.expenses.models import Expense
        upload = self.stage()
        self.stage(self.other)  # never shown to the owner's phone
        _, started, secret, _, _ = self.pair()
        access = self.finish(started, secret)["access"]
        with patch("alfred_ai.services.briefing.build", return_value=[{"section": "Today", "text": "Synthetic line", "url": "/x/"}]):
            home = self.edge("GET", "/api/m/home/", token=access)
        self.assertEqual(home.status_code, 200, home.content)
        draft, = home.json()["drafts"]
        self.assertEqual((draft["id"], draft["ready"], draft["duplicates"]), (upload.pk, True, 0))
        self.assertGreater(draft["new"], 0)
        self.assertNotIn("amount", json.dumps(home.json()))
        self.assertEqual(home.json()["briefing"], [{"section": "Today", "text": "Synthetic line"}])
        self.assertEqual(self.client.get("/api/m/home/").status_code, 403)  # not through ALFRED Link
        with patch.object(mobile_devices, "_now", return_value=time.time() + 600):
            stale = self.edge("POST", "/api/m/drafts/", {"approve": "all"}, token=access)
        self.assertEqual((stale.status_code, stale.json().get("passkey")), (403, True))
        self.assertFalse(Expense.objects.exists())
        self.assertEqual(self.edge("POST", "/api/m/drafts/", {"approve": ["x"]}, token=access).status_code, 400)
        done = self.edge("POST", "/api/m/drafts/", {"approve": "all"}, token=access)
        self.assertEqual(done.status_code, 200, done.content)
        self.assertEqual(done.json()["approved"][0]["id"], upload.pk)
        self.assertEqual(Expense.objects.filter(user=self.owner).count(), done.json()["approved"][0]["imported"])
        self.assertFalse(Expense.objects.filter(user=self.other).exists())
        self.assertEqual(self.edge("GET", "/api/m/home/", token=access).json()["drafts"], [])
        device, = self.client.get("/api/settings/mobile-devices/").json()["devices"]
        self.assertIn("approve drafts", [a["action"] for a in device["audit"]])

    def test_notifications_are_turned_on_from_the_phone_app_and_stop_when_the_phone_is_removed(self):
        from alfred_ai.services import web_push
        _, started, secret, _, _ = self.pair()
        access = self.finish(started, secret)["access"]
        key = ec.generate_private_key(ec.SECP256R1()).public_key().public_bytes(serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint)
        subscription = {"endpoint": "https://fcm.googleapis.com/fcm/send/synthetic-phone", "keys": {"p256dh": b64(key), "auth": b64(b"0" * 16)}}
        self.assertTrue(self.edge("POST", "/api/m/push/", {"action": "key"}, token=access).json()["public_key"])
        self.assertEqual(self.edge("POST", "/api/m/push/", {"action": "subscribe", "subscription": {"endpoint": "https://evil.example/x"}}, token=access).status_code, 400)
        on = self.edge("POST", "/api/m/push/", {"action": "subscribe", "subscription": subscription}, token=access)
        self.assertEqual(on.status_code, 200, on.content)
        self.assertEqual([d["name"] for d in web_push.status(self.owner)["devices"]], ["Synthetic Pixel"])
        self.assertEqual([d["phone"] for d in web_push._person(self.owner)["devices"]], [True])  # APP2-012: taps open /m/
        self.assertTrue(self.edge("GET", "/api/m/home/", token=access).json()["push"])
        device, = self.client.get("/api/settings/mobile-devices/").json()["devices"]
        self.pc({"action": "revoke", "device": device["id"]})
        self.assertEqual(web_push.status(self.owner)["devices"], [])  # a removed phone gets no more notifications

    def test_the_phone_app_installs_from_its_own_address_and_the_pc_shows_who_can_read_each_channel(self):
        manifest = self.edge("GET", "/m/assets/manifest.webmanifest")
        self.assertEqual(manifest["Content-Type"], "application/manifest+json")
        self.assertEqual((manifest.json()["scope"], manifest.json()["start_url"]), ("/m/", "/m/"))
        for icon in manifest.json()["icons"]:
            self.assertEqual(self.edge("GET", icon["src"])["Content-Type"], "image/png")
        self.assertIn('rel="manifest"', self.edge("GET", "/m/").content.decode())
        self.assertEqual(manifest.json()["share_target"]["action"], "/m/share/")
        self.assertEqual([(i["short_name"], i["url"]) for i in manifest.json()["shortcuts"]], [("Ask", "/m/?go=ask"), ("Snap", "/m/?go=snap"), ("Talk", "/m/?go=talk"), ("Today", "/m/?go=today")])
        self.assertEqual({k: v for k, v in manifest.json()["share_target"]["params"].items() if k != "files"}, {"title": "title", "text": "text", "url": "url"})
        worker = self.edge("GET", "/m/assets/sw.js")
        self.assertEqual((worker["Service-Worker-Allowed"], worker["Content-Type"]), ("/m/", "text/javascript; charset=utf-8"))
        self.assertEqual(self.edge("POST", "/m/share/", {})["Location"], "/m/?shared=none")  # before the service worker is installed
        page = self.client.get("/settings/").content.decode()
        for who in ("Only you. ALFRED Link", "You and Telegram.", "You and Google."):
            self.assertIn(who, page)
        self.assertNotIn("You and Meta.", page)  # WhatsApp channel owner-descoped 2026-12-03
        for path in ("/admin/", "/api/settings/online-services/", "/api/backup/", "/settings/diagnostics/"):
            self.assertEqual(self.edge("GET", path).status_code, 404, path)


def defender_running():
    if os.name != "nt" or not Path(os.environ.get("ProgramFiles", "C:/Program Files"), "Windows Defender", "MpCmdRun.exe").exists():
        return False
    import subprocess
    try:
        state = subprocess.run(["sc", "query", "WinDefend"], capture_output=True, text=True, timeout=20).stdout
    except (OSError, subprocess.TimeoutExpired):
        return False
    return "RUNNING" in state


class MobileUploadTests(PhoneCase):
    """LINK2-004: files from the phone, chunked, encrypted, checked, scanned; statements become drafts."""

    def setUp(self):
        super().setUp()
        from django.test import override_settings
        from scripts.exercise_materialized_cache_traffic import _offline_fixture_patches
        self.enterContext(override_settings(MEDIA_ROOT=self.root / "media", ALFRED_ABUSE_THROTTLE_DIR=str(self.root / "limits")))
        self.enterContext(_offline_fixture_patches())
        self.scan = self.enterContext(patch("alfred_ai.services.mobile_uploads.scan", return_value="clean"))
        _, started, secret, _, _ = self.pair()
        self.access = self.finish(started, secret)["access"]

    def png(self):
        from io import BytesIO
        from PIL import Image
        out = BytesIO()
        Image.new("RGB", (40, 30), (20, 90, 160)).save(out, "PNG")
        return out.getvalue()

    def send(self, raw, name="receipt.png", kind="keep", chunk=None, token=None):
        import hashlib
        token = token or self.access
        begun = self.edge("POST", "/api/m/uploads/", {"action": "begin", "name": name, "size": len(raw),
                                                      "sha256": hashlib.sha256(raw).hexdigest(), "kind": kind}, token=token)
        self.assertEqual(begun.status_code, 200, begun.content)
        if "receipt" in begun.json():
            return begun
        upload, size = begun.json()["upload"], chunk or begun.json()["chunk"]
        for index, start in enumerate(range(begun.json()["next"] * size, len(raw), size)):
            sent = self.client.post(f"/api/m/uploads/{upload}/{index + begun.json()['next']}/", raw[start:start + size],
                                    content_type="application/octet-stream", HTTP_AUTHORIZATION=f"Bearer {token}",
                                    HTTP_X_ALFRED_EDGE="funnel", HTTP_X_ALFRED_EDGE_SECRET=SECRET, HTTP_X_ALFRED_CLIENT_IP="8.8.4.4")
            self.assertEqual(sent.status_code, 200, sent.content)
        return self.edge("POST", "/api/m/uploads/", {"action": "finish", "upload": upload}, token=token)

    def test_a_photo_arrives_in_chunks_with_a_matching_receipt_is_kept_encrypted_and_the_pc_can_open_and_remove_it(self):
        import hashlib
        from alfred_ai.services import mobile_uploads
        raw = self.png()
        with patch.object(mobile_uploads, "CHUNK", 64):
            done = self.send(raw)
        self.assertEqual(done.status_code, 200, done.content)
        self.assertEqual(done.json(), {"receipt": hashlib.sha256(raw).hexdigest(), "state": "received", "scan": "clean"})
        self.assertEqual(self.send(raw).json()["receipt"], hashlib.sha256(raw).hexdigest())  # a resend only gets the receipt
        stored = b"".join(path.read_bytes() for path in (self.root / "artifacts" / "mobile-uploads").rglob("*") if path.is_file())
        self.assertNotIn(raw[8:40], stored)  # encrypted at rest
        item, = self.client.get("/api/settings/phone-files/").json()["files"]
        self.assertEqual((item["name"], item["device"], item["scan"]), ("receipt.png", "Synthetic Pixel", "clean"))
        opened = self.client.get(f"/api/settings/phone-files/?open={item['id']}")
        self.assertEqual(opened.content, raw)
        self.client.force_login(self.other)
        self.assertEqual(self.client.get(f"/api/settings/phone-files/?open={item['id']}").status_code, 404)
        self.assertEqual(self.client.get("/api/settings/phone-files/").json()["files"], [])
        self.client.force_login(self.owner)
        self.assertEqual(self.edge("GET", "/api/settings/phone-files/").status_code, 404)  # not through ALFRED Link
        self.client.post("/api/settings/phone-files/", json.dumps({"action": "remove", "id": item["id"]}), content_type="application/json")
        self.assertEqual(self.client.get("/api/settings/phone-files/").json()["files"], [])

    def test_the_standing_rule_files_a_kept_pdf_into_the_document_library_logs_it_and_undo_takes_it_back_out(self):
        """LINK2-003: off by default; when the owner turns it on, a PDF sent to keep goes into their encrypted document library,
        logged with Undo; Undo takes it out again and the phone's file stays. Set on the PC only; never another person's."""
        from django.test import override_settings
        from apps.ml_engine.services.document_corpus import DocumentCorpus
        from apps.ml_engine.services.persistent_memory import MemoryStore
        from tests.test_document_knowledge import text_pdf
        from tests.test_persistent_memory import SyntheticEmbeddings
        self.enterContext(override_settings(ALFRED_MEMORY_DIR=str(self.root / "vault")))
        self.enterContext(patch("apps.ml_engine.services.persistent_memory.OllamaEmbeddings", return_value=SyntheticEmbeddings()))
        library = lambda user: DocumentCorpus(MemoryStore(self.root / "vault")).list(user)["documents"]
        url = "/api/settings/phone-files/"
        post = lambda body: self.client.post(url, json.dumps(body), content_type="application/json")
        self.assertEqual(self.client.get(url).json()["rules"], {"library": False, "log": []})
        self.assertEqual(self.send(text_pdf(), name="synthetic-policy.pdf").json()["state"], "received")  # rule off: stays here
        self.assertEqual(library(self.owner), [])
        self.assertEqual(post({"action": "rule", "library": "yes"}).status_code, 400)
        self.assertEqual(self.edge("POST", url, {"action": "rule", "library": True}).status_code, 404)  # never from the phone
        self.assertTrue(post({"action": "rule", "library": True}).json()["rules"]["library"])
        self.assertEqual(self.send(self.png(), name="photo.png").json()["state"], "received")  # only PDF and text files
        raw = text_pdf() + b"\n% second synthetic copy"
        self.assertEqual(self.send(raw, name="synthetic-warranty.pdf").json()["state"], "filed")
        self.assertEqual([d["document_name"] for d in library(self.owner)], ["synthetic-warranty.pdf"])
        listed = self.client.get(url).json()
        entry, = listed["rules"]["log"]
        self.assertEqual((entry["file"], entry["did"], entry["undone"]), ("synthetic-warranty.pdf", "Added to your document library", False))
        self.assertIn("filed", [f["state"] for f in listed["files"]])
        self.client.force_login(self.other)
        self.assertEqual(post({"action": "undo", "id": entry["upload"]}).status_code, 404)
        self.assertEqual(self.client.get(url).json()["rules"], {"library": False, "log": []})
        self.client.force_login(self.owner)
        after = post({"action": "undo", "id": entry["upload"]}).json()
        self.assertEqual(library(self.owner), [])
        self.assertTrue(after["rules"]["log"][0]["undone"])
        self.assertEqual({f["name"]: f["state"] for f in after["files"]}["synthetic-warranty.pdf"], "received")  # the phone's file stays
        self.assertEqual(post({"action": "undo", "id": entry["upload"]}).status_code, 409)
        import fitz
        from tests.test_document_knowledge import image_pdf
        with fitz.open(stream=image_pdf(), filetype="pdf") as raster:
            scanned = raster.tobytes(deflate=True)
        self.assertEqual(self.send(scanned, name="synthetic-scan.pdf").json()["state"], "filed")  # DOC-07: read in the background
        corpus = DocumentCorpus(MemoryStore(self.root / "vault"))
        self.assertEqual([s["state"] for s in corpus.scans(self.owner)], ["reading"])
        newest = self.client.get(url).json()["rules"]["log"][0]
        self.assertEqual(newest["did"], "Sent to your document library; the scan is being read on this PC")
        post({"action": "undo", "id": newest["upload"]})
        self.assertEqual(corpus.scans(self.owner), [])

    def test_a_whatsapp_export_shared_from_the_phone_waits_on_documents_and_other_zips_are_refused(self):
        """ASSIST2-023: the phone app's share sheet takes a chat export (.txt or .zip) and holds it for the person."""
        import io
        import zipfile
        from alfred_ai.services import whatsapp_import
        from tests.test_whatsapp_import import ANDROID
        done = self.send(ANDROID.encode(), name="WhatsApp Chat with Synthetic Asha.txt")
        self.assertEqual((done.status_code, done.json()["state"]), (200, "received"), done.content)
        self.assertEqual(whatsapp_import.shared_name(self.owner), "Synthetic Asha")
        self.assertEqual(whatsapp_import.chats(self.owner), [])  # nothing imported until the person confirms
        item, = self.client.get("/api/settings/phone-files/").json()["files"]
        self.assertIn("WhatsApp chats", item["note"])
        zipped = io.BytesIO()
        with zipfile.ZipFile(zipped, "w") as archive:
            archive.writestr("notes.csv", "a,b\n1,2\n")
        refused = self.send(zipped.getvalue(), name="synthetic.zip")
        self.assertEqual(refused.status_code, 422)
        plain = self.send(b"Synthetic shopping list\n", name="list.txt")
        self.assertEqual((plain.status_code, plain.json()["state"]), (200, "received"))  # a plain text file stays a phone file
        self.assertEqual(len(self.client.get("/api/settings/phone-files/").json()["files"]), 2)

    def test_damaged_out_of_order_oversized_and_wrong_type_files_are_refused(self):
        import hashlib
        from alfred_ai.services import mobile_uploads
        raw = self.png()
        bad = self.edge("POST", "/api/m/uploads/", {"action": "begin", "name": "run.exe", "size": 10, "sha256": "a" * 64, "kind": "keep"}, token=self.access)
        self.assertEqual(bad.status_code, 400)
        huge = self.edge("POST", "/api/m/uploads/", {"action": "begin", "name": "a.pdf", "size": 10 ** 10, "sha256": "a" * 64, "kind": "keep"}, token=self.access)
        self.assertEqual(huge.status_code, 413)
        begun = self.edge("POST", "/api/m/uploads/", {"action": "begin", "name": "a.png", "size": len(raw), "sha256": "b" * 64, "kind": "keep"}, token=self.access).json()
        post = lambda index, body: self.client.post(f"/api/m/uploads/{begun['upload']}/{index}/", body, content_type="application/octet-stream",
            HTTP_AUTHORIZATION=f"Bearer {self.access}", HTTP_X_ALFRED_EDGE="funnel", HTTP_X_ALFRED_EDGE_SECRET=SECRET, HTTP_X_ALFRED_CLIENT_IP="8.8.4.4")
        self.assertEqual(post(1, raw).status_code, 409)  # out of order
        self.assertEqual(post(0, raw + b"x").status_code, 413)  # more than announced
        self.assertEqual(post(0, raw).status_code, 200)
        damaged = self.edge("POST", "/api/m/uploads/", {"action": "finish", "upload": begun["upload"]}, token=self.access)
        self.assertEqual(damaged.status_code, 409)  # SHA-256 differs: nothing kept, the phone sends again
        self.assertEqual(self.client.get("/api/settings/phone-files/").json()["files"], [])
        self.assertEqual(self.client.post(f"/api/m/uploads/{begun['upload']}/0/", raw, content_type="application/octet-stream").status_code, 403)

    def test_a_defender_threat_is_deleted_and_alerted_and_unsafe_archive_paths_are_refused(self):
        from io import BytesIO
        import zipfile
        self.scan.return_value = "threat"
        refused = self.send(self.png())
        self.assertEqual(refused.status_code, 422)
        self.assertIn("Defender", refused.json()["detail"])
        self.assertIn("Defender", self.alert.call_args.args[1])
        self.assertEqual(self.client.get("/api/settings/phone-files/").json()["files"], [])
        self.scan.return_value = "clean"
        for member in ("../evil.xml", "/abs.xml", "C:/x.xml", "/".join(["d"] * 12) + "/x.xml"):
            out = BytesIO()
            with zipfile.ZipFile(out, "w") as archive:
                archive.writestr("[Content_Types].xml", "<x/>")
                archive.writestr(member, "<x/>")
            with self.subTest(member=member):
                self.assertEqual(self.send(out.getvalue(), name="book.xlsx").status_code, 422)

    def test_a_statement_becomes_a_draft_only_after_a_clean_scan(self):
        from apps.expenses.models import Expense, StatementUpload
        from tests.test_expense_money_identity import parsed_fixture
        with patch("apps.expenses.services.statement_import.parse_bank_statement", return_value=parsed_fixture()):
            self.scan.return_value = "unscanned"
            held = self.send(b"%PDF-1.4 synthetic one", name="march.pdf", kind="statement")
            self.assertEqual((held.status_code, held.json()["scan"]), (200, "unscanned"))
            self.assertFalse(StatementUpload.objects.exists())  # not read without a scan
            self.scan.return_value = "clean"
            done = self.send(b"%PDF-1.4 synthetic two", name="april.pdf", kind="statement")
        self.assertEqual(done.status_code, 200, done.content)
        upload = StatementUpload.objects.get(user=self.owner)
        self.assertEqual(upload.extracted_payload["import_review"]["state"], "pending")
        self.assertFalse(Expense.objects.exists())  # a draft, never posted
        self.assertEqual([d["id"] for d in self.edge("GET", "/api/m/home/", token=self.access).json()["drafts"]], [upload.pk])
        states = {f["name"]: f["state"] for f in self.client.get("/api/settings/phone-files/").json()["files"]}
        self.assertEqual(states, {"march.pdf": "received", "april.pdf": "draft"})

    @skipUnless(defender_running(), "Microsoft Defender is not running here (CI runners often turn it off)")
    def test_microsoft_defender_really_scans_a_clean_synthetic_file(self):
        path = self.root / "clean-synthetic.txt"
        path.write_text("synthetic clean text", encoding="utf-8")
        self.assertEqual(real_scan(path), "clean")
        with patch.dict(os.environ):  # CI's sandbox has no SystemDrive; Defender needs it to start
            os.environ.pop("SystemDrive", None)
            self.assertEqual(real_scan(path), "clean")

    def test_a_defender_that_could_not_start_is_unscanned_not_a_threat(self):
        from subprocess import CompletedProcess
        path = self.root / "clean-synthetic.txt"
        path.write_text("synthetic clean text", encoding="utf-8")
        failed = CompletedProcess([], 2, b"autoInitMpCmdRun.Initialize failed with 0x800700a1\r\n", b"")
        with patch("alfred_ai.services.mobile_uploads.os.name", "nt"), patch.object(Path, "exists", return_value=True), \
                patch("alfred_ai.services.mobile_uploads.subprocess.run", return_value=failed):
            self.assertEqual(real_scan(path), "unscanned")


class PasskeyParsingTests(TestCase):
    def test_broken_cbor_is_refused_not_crashed(self):
        for raw in (b"", b"\xff", b"\x5f", b"\xa1\x01", b"\x9b" + b"\xff" * 8, b"\x81" * 20 + b"\x00",
                    b"\x61\xff", b"\xa1\x80\x00", b"\xa1\xa0\x00"):  # not UTF-8; a list or a map as a key (audit 2026-12-22, S10)
            with self.subTest(raw=raw), self.assertRaises(passkeys.PasskeyError):
                passkeys.cbor(raw)
