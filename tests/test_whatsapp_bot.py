"""ALFRED on WhatsApp (ASSIST2-018): synthetic, signed Meta webhook deliveries only; no real Meta call is ever made."""
import hashlib
import hmac
import json
import os
import time
from tempfile import TemporaryDirectory
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.test import TestCase, override_settings
from django.urls import path

from alfred_ai import urls, views
from alfred_ai.services import personal_keys, whatsapp_bot

# ASSIST2-018 is owner-descoped (2026-12-03): ALFRED serves none of these routes. The dormant channel is still tested here.
urlpatterns = [*urls.urlpatterns, path("api/settings/whatsapp/", views.whatsapp_api_view),
               path("api/whatsapp/webhook/", views.whatsapp_webhook_view), path("webhooks/whatsapp/", views.whatsapp_webhook_view)]

SECRET, PHONE_ID, NUMBER = "synthetic-app-secret", "100000000000001", "919800000001"


def delivery(text, sender=NUMBER, message_id="wamid.synthetic-1", phone_id=PHONE_ID):
    return json.dumps({"object": "whatsapp_business_account", "entry": [{"changes": [{"field": "messages", "value": {
        "metadata": {"phone_number_id": phone_id},
        "messages": [{"from": sender, "id": message_id, "type": "text", "text": {"body": text}}]}}]}]}).encode()


def sign(body, secret=SECRET):
    return "sha256=" + hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()


@override_settings(ROOT_URLCONF=__name__)
class WhatsAppBotTests(TestCase):
    def setUp(self):
        cache.clear()
        self.enterContext(patch.dict(os.environ, {"ALFRED_DATA_DIR": self.enterContext(TemporaryDirectory(prefix="alfred-whatsapp-synthetic-"))}))
        self.sent = self.enterContext(patch("alfred_ai.services.public_http.request"))
        users = get_user_model().objects
        self.owner = users.create_user("synthetic-whatsapp-owner", password="synthetic-pass-123")
        self.other = users.create_user("synthetic-whatsapp-other", password="synthetic-pass-123")
        personal_keys.save(self.owner, {whatsapp_bot.TOKEN: "synthetic-access-token", whatsapp_bot.PHONE_ID: PHONE_ID,
                                        whatsapp_bot.APP_SECRET: SECRET})

    def deliver(self, text, **kwargs):
        body = delivery(text, **kwargs)
        return [whatsapp_bot.handle(*item) for item in whatsapp_bot.receive(body, sign(body))]

    def linked(self):
        whatsapp_bot.update(self.owner, on=True)
        self.assertEqual(self.deliver("link " + whatsapp_bot.new_code(self.owner), message_id="wamid.link"), [True])
        self.assertTrue(self.sent.call_args.kwargs["json_body"]["text"]["body"].startswith("Linked."))
        self.sent.reset_mock()

    def test_another_home_device_cannot_link_a_number_and_can_take_one_away(self):
        self.client.force_login(self.owner)
        whatsapp_bot.update(self.owner, on=True)
        ask = lambda body, address: self.client.post("/api/settings/whatsapp/", body, content_type="application/json", REMOTE_ADDR=address)
        for body in ({"action": "code"}, {"action": "switch", "on": True}):
            refused = ask(body, "192.168.77.12")
            self.assertEqual(refused.status_code, 403)
            self.assertIn("on the PC that runs ALFRED", refused.json()["detail"])
            self.assertEqual(ask(body, "127.0.0.1").status_code, 200)
        for body in ({"action": "unlink"}, {"action": "switch", "on": False}):
            self.assertEqual(ask(body, "192.168.77.12").status_code, 200)

    def test_off_by_default_and_needs_the_persons_own_keys(self):
        self.assertFalse(whatsapp_bot.status(self.other)["on"])
        with self.assertRaisesRegex(ValueError, "Save your WhatsApp"):
            whatsapp_bot.update(self.other, on=True)
        self.assertEqual(self.deliver("hello"), [])  # off: no owner for this phone number ID, so nothing is answered
        self.sent.assert_not_called()

    def test_alfred_link_refuses_the_webhook_and_a_forged_signature_is_refused_before_the_body_is_read(self):
        """Descoped: ALFRED Link no longer lets the webhook through; directly, Meta's signature is still checked first."""
        whatsapp_bot.update(self.owner, on=True)
        edge = {"HTTP_X_ALFRED_EDGE": "funnel", "HTTP_X_ALFRED_EDGE_SECRET": "synthetic-edge-secret", "HTTP_X_ALFRED_CLIENT_IP": "8.8.4.4"}
        body = delivery("hello")
        with patch.dict(os.environ, {"ALFRED_LINK_EDGE_SECRET": "synthetic-edge-secret"}),                 patch.object(whatsapp_bot, "handle") as handle, patch("json.loads", wraps=json.loads) as parsed:
            for forged in (None, "sha256=" + "0" * 64, sign(body, "another-secret")):
                with self.subTest(signature=forged):
                    extra = {**edge, **({"HTTP_X_HUB_SIGNATURE_256": forged} if forged else {})}
                    self.assertEqual(self.client.post("/webhooks/whatsapp/", body, content_type="application/json", **extra).status_code, 404)
                    self.assertEqual(self.client.post("/webhooks/whatsapp/", body, content_type="application/json",
                                                      **{k: v for k, v in extra.items() if k == "HTTP_X_HUB_SIGNATURE_256"}).status_code, 403)
            self.assertEqual(self.client.post("/webhooks/whatsapp/", body, content_type="application/json", HTTP_X_HUB_SIGNATURE_256=sign(body), **edge).status_code, 404)
            self.assertFalse(any(call.args and call.args[0] == body for call in parsed.call_args_list))
            handle.assert_not_called()
            reply = self.client.post("/webhooks/whatsapp/", body, content_type="application/json", HTTP_X_HUB_SIGNATURE_256=sign(body))
            self.assertEqual(reply.status_code, 200)
            for _ in range(50):
                if handle.called:
                    break
                time.sleep(0.05)
            handle.assert_called_once()

    def test_unsigned_or_wrongly_signed_deliveries_are_ignored(self):
        whatsapp_bot.update(self.owner, on=True)
        body = delivery("link 12345678")
        self.assertEqual(whatsapp_bot.receive(body, None), [])
        self.assertEqual(whatsapp_bot.receive(body, sign(body, "wrong-secret")), [])
        self.assertEqual(whatsapp_bot.receive(b"not json", sign(b"not json")), [])

    def test_a_code_links_one_number_and_strangers_get_silence(self):
        self.linked()
        self.assertEqual(self.deliver("/trip", sender="919800000002", message_id="wamid.stranger"), [False])
        self.sent.assert_not_called()
        self.assertEqual(self.deliver("/trip", message_id="wamid.trip"), [True])
        self.assertEqual(self.sent.call_args.args[1], f"{whatsapp_bot.GRAPH}/{PHONE_ID}/messages")
        payload = self.sent.call_args.kwargs["json_body"]
        self.assertEqual((payload["to"], payload["type"]), (NUMBER, "text"))  # free-form text only, never a paid template
        self.assertEqual(self.sent.call_args.kwargs["headers"], {"Authorization": "Bearer synthetic-access-token"})
        self.assertIn("Unlinked", (self.deliver("unlink", message_id="wamid.unlink"), self.sent.call_args.kwargs["json_body"]["text"]["body"])[1])
        self.sent.reset_mock()
        self.assertEqual(self.deliver("/trip", message_id="wamid.after"), [False])
        self.sent.assert_not_called()

    def test_wrong_codes_are_limited_and_a_code_is_single_use(self):
        whatsapp_bot.update(self.owner, on=True)
        code = whatsapp_bot.new_code(self.owner)
        self.assertEqual(whatsapp_bot.reply_text(self.owner, NUMBER, "link " + code)[:7], "Linked.")
        self.assertIn("wrong or has expired", whatsapp_bot.reply_text(self.owner, "919800000003", "link " + code))
        for _ in range(4):
            whatsapp_bot.reply_text(self.owner, "919800000003", "link 00000000")
        self.assertIn("Too many", whatsapp_bot.reply_text(self.owner, "919800000003", "link " + whatsapp_bot.new_code(self.owner)))

    def test_meta_retries_are_answered_once(self):
        self.linked()
        self.assertEqual(self.deliver("/trip", message_id="wamid.same"), [True])
        self.assertEqual(self.deliver("/trip", message_id="wamid.same"), [False])
        self.assertEqual(self.sent.call_count, 1)

    def test_replies_only_inside_the_24_hour_window_and_under_the_monthly_free_limit(self):
        self.linked()
        self.assertTrue(whatsapp_bot._send(self.owner, NUMBER, "inside"))
        with patch("alfred_ai.services.whatsapp_bot.time.time", return_value=time.time() + whatsapp_bot.WINDOW_SECONDS + 1):
            self.assertFalse(whatsapp_bot._send(self.owner, NUMBER, "outside"))
        state = whatsapp_bot._load()
        state["people"][str(self.owner.pk)]["sent"] = whatsapp_bot.MONTHLY_LIMIT
        whatsapp_bot._save(state)
        self.assertFalse(whatsapp_bot._send(self.owner, NUMBER, "over the limit"))
        self.assertEqual(self.sent.call_count, 1)
        self.assertTrue(whatsapp_bot.status(self.owner)["limit_reached"])  # Settings tells the person
        self.assertLess(whatsapp_bot.MONTHLY_LIMIT, 1000)

    def test_chat_only_alfred_never_starts_a_whatsapp_message(self):
        """Owner decision 2026-12-03: briefings and alerts go through Telegram and Web Push; WhatsApp only answers."""
        from alfred_ai import native_tasks
        self.assertFalse(hasattr(whatsapp_bot, "push_due"))
        with patch("alfred_ai.services.telegram_bot.push_due", return_value=0), patch("alfred_ai.services.web_push.push_due", return_value=0):
            self.assertEqual(native_tasks.native_telegram_briefing.call_local(), 0)
        self.sent.assert_not_called()

    def test_webhook_verify_and_post_and_settings_api_are_owner_scoped(self):
        token = whatsapp_bot.status(self.owner)["verify_token"]
        good = self.client.get("/api/whatsapp/webhook/", {"hub.mode": "subscribe", "hub.verify_token": token, "hub.challenge": "4242"})
        self.assertEqual((good.status_code, good.content), (200, b"4242"))
        self.assertEqual(self.client.get("/api/whatsapp/webhook/", {"hub.mode": "subscribe", "hub.verify_token": "nope", "hub.challenge": "1"}).status_code, 403)
        self.assertEqual(self.client.post("/api/whatsapp/webhook/", delivery("hi"), content_type="application/json").status_code, 403)  # unsigned: refused
        self.sent.assert_not_called()
        self.assertEqual(self.client.get("/api/settings/whatsapp/").status_code, 302)
        self.client.force_login(self.owner)
        self.assertEqual(self.client.post("/api/settings/whatsapp/", {"action": "code"}, content_type="application/json").status_code, 400)
        data = self.client.post("/api/settings/whatsapp/", {"action": "switch", "on": True}, content_type="application/json").json()
        self.assertTrue(data["on"] and data["keys_saved"])
        self.assertRegex(self.client.post("/api/settings/whatsapp/", {"action": "code"}, content_type="application/json").json()["code"], r"^\d{8}$")
        self.assertNotIn("synthetic-access-token", json.dumps(data))
        self.client.force_login(self.other)
        self.assertFalse(self.client.get("/api/settings/whatsapp/").json()["on"])


class WhatsAppDescopedTests(TestCase):
    """ASSIST2-018 owner-descoped (2026-12-03): no route, Settings card or key field lets anyone start the channel."""

    def test_alfred_serves_no_whatsapp_setup_or_webhook(self):
        from alfred_ai.services.online_services import KEYS
        for path in ("/api/settings/whatsapp/", "/api/whatsapp/webhook/", "/webhooks/whatsapp/", "/webhooks/whatsapp"):
            self.assertEqual(self.client.get(path).status_code, 404, path)
        self.assertFalse([name for name in KEYS if "WHATSAPP" in name])
        self.client.force_login(get_user_model().objects.create_user("synthetic-whatsapp-settings", password="synthetic-pass-123"))
        page = self.client.get("/settings/").content.decode()
        self.assertNotIn("settingsWhatsapp", page)
        self.assertNotIn("whatsapp.js", page)
