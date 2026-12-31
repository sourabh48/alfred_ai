"""Gmail and Outlook summary, triage and organizing (ASSIST2-019/020) against synthetic in-memory mailboxes; no real
provider is ever called."""
import base64
import json
import os
from tempfile import TemporaryDirectory
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit

from django.contrib.auth import get_user_model
from django.test import TestCase

from alfred_ai.services import mailbox, social_login
from alfred_ai.services.public_http import PublicHTTPError, PublicResponse

KEYS = {"ALFRED_GOOGLE_CLIENT_ID": "x-google-id", "ALFRED_GOOGLE_CLIENT_SECRET": "x-google-secret",
        "ALFRED_MICROSOFT_CLIENT_ID": "x-ms-id", "ALFRED_MICROSOFT_CLIENT_SECRET": "x-ms-secret"}
G = "https://gmail.googleapis.com/gmail/v1/users/me"
M = "https://graph.microsoft.com/v1.0/me"


def reply(body=None, status=200):
    return PublicResponse(json.dumps(body or {}).encode(), "application/json", status)


class FakeProviders:
    """Synthetic Gmail and Outlook mailboxes that record every call."""

    def __init__(self):
        self.calls = []
        self.deleted = set()  # listed, then gone, as when mail is deleted on the phone meanwhile
        self.gmail = {
            "g1": {"from": "Synthetic Bank <alerts@synthetic-bank.example>", "subject": "Your invoice for November", "snippet": "Amount due soon", "labels": {"INBOX", "UNREAD"}},
            "g2": {"from": "Synthetic Deals <newsletter@synthetic-shop.example>", "subject": "Weekly offers", "snippet": "Big sale", "labels": {"INBOX", "CATEGORY_PROMOTIONS"}},
            "g3": {"from": "Synthetic Friend <friend@synthetic.example>", "subject": "Lunch", "snippet": "Are we meeting Friday?", "labels": {"INBOX", "UNREAD"}},
            "g4": {"from": "Synthetic Colleague <colleague@synthetic.example>", "subject": "Notes", "snippet": "Here are the notes", "labels": {"INBOX"}},
        }
        self.labels = [{"id": "INBOX", "name": "INBOX"}]
        self.outlook = {
            "o1": {"from": "newsletter@synthetic-news.example", "subject": "Morning digest", "preview": "unsubscribe here", "isRead": False, "flag": "notFlagged", "categories": [], "folder": "inbox"},
            "o2": {"from": "boss@synthetic.example", "subject": "Report?", "preview": "Can you send the report?", "isRead": False, "flag": "notFlagged", "categories": ["Work"], "folder": "inbox"},
        }

    def __call__(self, method, url, *, params=None, headers=None, json_body=None, data=None, **_options):
        self.calls.append((method, url, dict(headers or {}), json_body))
        path = urlsplit(url).path
        if url.endswith("/token"):
            return reply({"access_token": "synthetic-access"})
        if url.endswith("/revoke"):
            return reply({})
        if url.startswith(G):
            return self.gmail_call(method, url[len(G):], params or {}, json_body)
        if url.startswith(M):
            return self.graph_call(method, url[len(M):], params or {}, json_body)
        raise AssertionError(f"unexpected call {method} {url} {path}")

    def gmail_call(self, method, rest, params, body):
        if rest == "/messages" and method == "GET":
            return reply({"messages": [{"id": key} for key in [*self.deleted, *(key for key, m in self.gmail.items() if "INBOX" in m["labels"])]]})
        if rest == "/labels":
            if method == "POST":
                self.labels.append({"id": f"Label_{len(self.labels)}", "name": body["name"]})
                return reply(self.labels[-1])
            return reply({"labels": self.labels})
        parts = rest.strip("/").split("/")
        if parts[1] in self.deleted:
            raise PublicHTTPError("api_error", status=404)
        message = self.gmail[parts[1]]
        if len(parts) == 2:
            return reply({"id": parts[1], "labelIds": sorted(message["labels"]), "snippet": message["snippet"],
                          "payload": {"headers": [{"name": "From", "value": message["from"]}, {"name": "Subject", "value": message["subject"]}]}})
        if parts[2] == "modify":
            message["labels"] |= set(body.get("addLabelIds", []))
            message["labels"] -= set(body.get("removeLabelIds", []))
        elif parts[2] == "trash":
            message["labels"] = (message["labels"] - {"INBOX"}) | {"TRASH"}
        elif parts[2] == "untrash":
            message["labels"] = (message["labels"] - {"TRASH"}) | {"INBOX"}
        else:
            raise AssertionError(rest)
        return reply({"id": parts[1]})

    def graph_call(self, method, rest, params, body):
        if rest == "/mailFolders/inbox/messages":
            return reply({"value": [{"id": key, "subject": m["subject"], "from": {"emailAddress": {"address": m["from"]}}, "isRead": m["isRead"],
                                     "flag": {"flagStatus": m["flag"]}, "categories": m["categories"], "bodyPreview": m["preview"]}
                                    for key, m in self.outlook.items() if m["folder"] == "inbox"]})
        if rest == "/calendarView":
            return reply({"value": [{"subject": "Synthetic standup", "start": {"dateTime": "2026-12-04T09:30:00.0000000"},
                                     "end": {"dateTime": "2026-12-04T09:45:00.0000000"}, "location": {"displayName": "Room 1"}, "isAllDay": False}]})
        parts = rest.strip("/").split("/")
        message = self.outlook[parts[1]]
        if len(parts) == 3 and parts[2] == "move":
            message["folder"] = body["destinationId"]
            return reply({"id": parts[1]}, 201)
        if method == "PATCH":
            message["isRead"] = body.get("isRead", message["isRead"])
            message["flag"] = (body.get("flag") or {}).get("flagStatus", message["flag"])
            message["categories"] = body.get("categories", message["categories"])
            return reply({"id": parts[1]})
        if params.get("$select") == "subject,from,body":
            return reply({"id": parts[1], "subject": message["subject"], "from": {"emailAddress": {"address": message["from"]}},
                          "body": {"contentType": "text", "content": message["preview"]}})
        return reply({"id": parts[1], "isRead": message["isRead"], "flag": {"flagStatus": message["flag"]}, "categories": message["categories"]})


class MailboxTests(TestCase):
    def setUp(self):
        self.enterContext(patch.dict(os.environ, {"ALFRED_DATA_DIR": self.enterContext(TemporaryDirectory(prefix="alfred-mailbox-synthetic-")), **KEYS}))
        self.fake = FakeProviders()
        self.enterContext(patch("alfred_ai.services.public_http.request", side_effect=self.fake))
        users = get_user_model().objects
        self.owner = users.create_user("synthetic-mailbox-owner", password="synthetic-pass-123")
        self.other = users.create_user("synthetic-mailbox-other", password="synthetic-pass-123")
        for number, user in enumerate((self.owner, self.other)):  # the API needs a verified sign-in when providers are set up
            user.email_identities.create(provider="google", subject=f"synthetic-{number}", email=f"synthetic-{number}@gmail.com")

    def connect(self, provider="google", organize=False, user=None):
        granted = mailbox.scope(provider, organize)
        if provider == "microsoft":
            granted = "Mail.Read Calendars.Read" + (" Mail.ReadWrite" if organize else "")
        mailbox.connect(user or self.owner, {"provider": provider, "email": f"synthetic@{provider}.example"}, "synthetic-refresh", granted, organize)

    def never_destructive(self):
        for method, url, _headers, body in self.fake.calls:
            self.assertNotEqual(method, "DELETE")
            self.assertFalse(any(word in url for word in ("/send", "batchDelete", "emptyTrash", "permanentDelete", "generativelanguage")), url)
            if url.endswith("/move"):
                self.assertIn(body["destinationId"], ("archive", "deleteditems", "inbox"))

    def test_sign_in_asks_read_only_first_and_the_right_to_organise_only_when_turned_on(self):
        def scopes(provider, purpose):
            return parse_qs(urlsplit(social_login.start({}, provider, "http://127.0.0.1/cb", purpose=purpose)).query)
        read, organise = scopes("google", "inbox"), scopes("google", "organize")
        self.assertIn("gmail.readonly", read["scope"][0])
        self.assertNotIn("gmail.modify", read["scope"][0])
        self.assertIn("gmail.modify", organise["scope"][0])
        self.assertEqual(organise["include_granted_scopes"], ["true"])
        outlook = scopes("microsoft", "inbox")["scope"][0]
        self.assertTrue(all(s in outlook for s in ("Mail.Read", "Calendars.Read", "offline_access")))
        self.assertNotIn("Mail.ReadWrite", outlook)
        self.assertIn("Mail.ReadWrite", scopes("microsoft", "organize")["scope"][0])
        with self.assertRaises(social_login.SignInError):
            social_login.start({}, "github", "http://127.0.0.1/cb", purpose="inbox")

    def test_a_message_deleted_meanwhile_is_left_out_and_the_rest_is_shown(self):
        self.connect()
        whole = len(mailbox.inbox(self.owner, "google")["messages"])
        self.fake.deleted = {"gone"}
        self.assertEqual(len(mailbox.inbox(self.owner, "google")["messages"]), whole)

    def test_connect_needs_lasting_access_and_the_scope_asked_for(self):
        identity = {"provider": "google", "email": "synthetic@google.example"}
        with self.assertRaisesRegex(mailbox.MailboxError, "lasting access"):
            mailbox.connect(self.owner, identity, None, mailbox.READ["google"], False)
        with self.assertRaisesRegex(mailbox.MailboxError, "read your email"):
            mailbox.connect(self.owner, identity, "synthetic-refresh", "openid email", False)
        with self.assertRaisesRegex(mailbox.MailboxError, "manage your email"):
            mailbox.connect(self.owner, identity, "synthetic-refresh", mailbox.READ["google"], True)
        self.connect()
        stored = (mailbox._path(self.owner)).read_text(encoding="utf-8")
        self.assertNotIn("synthetic-refresh", stored)  # encrypted at rest
        self.assertFalse(mailbox.status(self.owner)["google"]["organize"])
        self.assertFalse(mailbox.status(self.other)["google"]["connected"])

    def test_gmail_inbox_is_summarised_and_triaged_on_this_pc_only(self):
        self.connect()
        result = mailbox.inbox(self.owner, "google")
        buckets = {m["subject"]: m["bucket"] for m in result["messages"]}
        self.assertEqual(buckets, {"Your invoice for November": "bills", "Weekly offers": "newsletters", "Lunch": "needs_reply", "Notes": "other"})
        self.assertEqual(result["summary"]["unread"], 2)
        self.assertEqual(result["summary"]["buckets"], {"needs_reply": 1, "bills": 1, "newsletters": 1, "other": 1})
        hosts = {urlsplit(url).hostname for _m, url, _h, _b in self.fake.calls}
        self.assertEqual(hosts, {"oauth2.googleapis.com", "gmail.googleapis.com"})  # nothing to Gemini or any other service
        with self.assertRaisesRegex(mailbox.MailboxError, "Turn on organizing"):
            mailbox.propose(self.owner, "google")
        self.never_destructive()

    def test_a_reply_is_drafted_by_this_pcs_model_and_never_kept_or_sent(self):
        class Model:
            model, asked, answer = "synthetic-model", [], "Friday works, after 6 pm."

            def _digest(self, *, deadline):
                return "synthetic"

            def _request(self, method, path, body, *, deadline):
                self.asked.append(body)
                return {"message": {"content": self.answer}}
        self.connect()
        self.connect("microsoft")
        before = mailbox._path(self.owner).read_text(encoding="utf-8")
        with patch("apps.ml_engine.services.local_ai_limits.context_tokens", return_value=4096):
            made = mailbox.draft(self.owner, "google", "g3", "yes, after 6 pm", client=Model())
            self.assertEqual(made, {"to": "friend@synthetic.example", "subject": "Re: Lunch", "text": "Friday works, after 6 pm."})
            sent = json.loads(Model.asked[-1]["messages"][1]["content"])
            self.assertEqual((sent["email"]["text"], sent["wish"]), ("Are we meeting Friday?", "yes, after 6 pm"))
            self.assertEqual(mailbox.draft(self.owner, "microsoft", "o2", "", client=Model())["to"], "boss@synthetic.example")
            self.assertEqual(json.loads(Model.asked[-1]["messages"][1]["content"])["email"]["text"], "Can you send the report?")
            Model.answer = "  "
            with self.assertRaisesRegex(mailbox.MailboxError, "could not write a draft"):
                mailbox.draft(self.owner, "google", "g3", "", client=Model())
        for bad in ("../labels", "", None, "x" * 401):
            with self.assertRaisesRegex(mailbox.MailboxError, "Choose a message"):
                mailbox.draft(self.owner, "google", bad, "", client=Model())
        with self.assertRaisesRegex(mailbox.MailboxError, "Choose a message"):
            mailbox.draft(self.owner, "google", "g3", "x" * 501, client=Model())
        with self.assertRaises(mailbox.MailboxError):  # another person has no mailbox connected
            mailbox.draft(self.other, "google", "g3", "", client=Model())
        self.never_destructive()
        self.assertTrue(all(method == "GET" or url.endswith("/token") for method, url, _h, _b in self.fake.calls))
        self.assertEqual(mailbox._path(self.owner).read_text(encoding="utf-8"), before)

    def test_the_words_of_a_long_gmail_message_are_found_in_its_text_part(self):
        words = base64.urlsafe_b64encode("Shall we meet at six? \u0939\u093e\u0901".encode()).decode().rstrip("=")
        message = {"payload": {"headers": [{"name": "From", "value": "A <a@synthetic.example>"}, {"name": "Subject", "value": "Hi"}], "mimeType": "multipart/mixed",
                               "parts": [{"mimeType": "text/html", "body": {"data": "PGI-"}}, {"mimeType": "multipart/alternative", "parts": [{"mimeType": "text/plain", "body": {"data": words}}]}]}}
        with patch("alfred_ai.services.mailbox._call", return_value=message):
            self.assertEqual(mailbox._body_text("t", "google", "g1"), ("a@synthetic.example", "Hi", "Shall we meet at six? \u0939\u093e\u0901"))

    def test_gmail_rules_propose_a_batch_only_ticked_changes_apply_and_undo_restores(self):
        self.connect(organize=True)
        mailbox.add_rule(self.owner, "google", {"name": "Offers", "field": "from", "contains": "newsletter", "action": "archive"})
        mailbox.add_rule(self.owner, "google", {"name": "Bills", "field": "subject", "contains": "invoice", "action": "label", "label": "Synthetic Bills"})
        mailbox.add_rule(self.owner, "google", {"name": "Friend", "field": "from", "contains": "friend", "action": "trash"})
        paused = mailbox.status(self.owner)["google"]["rules"][2]["id"]
        mailbox.change_rule(self.owner, "google", paused, on=False)
        before = {k: set(v["labels"]) for k, v in self.fake.gmail.items()}
        pending = mailbox.propose(self.owner, "google")["google"]["pending"]
        self.assertEqual([(p["id"], p["action"]) for p in pending], [("g1", "label"), ("g2", "archive")])  # the paused rule proposes nothing
        self.assertEqual({k: v["labels"] for k, v in self.fake.gmail.items()}, before)  # proposing changes nothing
        mailbox.apply(self.owner, "google", [1])  # the owner unticked the label
        self.assertNotIn("INBOX", self.fake.gmail["g2"]["labels"])
        self.assertEqual(self.fake.gmail["g1"]["labels"], before["g1"])
        mailbox.propose(self.owner, "google", ids=["g3", "not-in-inbox"], action="trash")
        mailbox.apply(self.owner, "google", [0])
        self.assertIn("TRASH", self.fake.gmail["g3"]["labels"])
        log = mailbox.status(self.owner)["google"]["log"]
        self.assertEqual([len(b["changes"]) for b in log], [1, 1])
        mailbox.undo_last(self.owner, "google")
        self.assertEqual(self.fake.gmail["g3"]["labels"], before["g3"])
        mailbox.undo_last(self.owner, "google")
        self.assertEqual({k: v["labels"] for k, v in self.fake.gmail.items()}, before)
        with self.assertRaisesRegex(mailbox.MailboxError, "no batch"):
            mailbox.undo_last(self.owner, "google")
        mailbox.change_rule(self.owner, "google", paused, delete=True)
        self.assertEqual(len(mailbox.status(self.owner)["google"]["rules"]), 2)
        self.never_destructive()

    def test_gmail_label_is_created_once_and_undo_removes_only_what_it_added(self):
        self.connect(organize=True)
        mailbox.propose(self.owner, "google", ids=["g1", "g4"], action="label", label="Synthetic Keep")
        mailbox.apply(self.owner, "google", [0, 1])
        label = next(l["id"] for l in self.fake.labels if l["name"] == "Synthetic Keep")
        self.assertEqual(sum(l["name"] == "Synthetic Keep" for l in self.fake.labels), 1)
        self.assertTrue(all(label in self.fake.gmail[k]["labels"] for k in ("g1", "g4")))
        mailbox.undo_last(self.owner, "google")
        self.assertFalse(any(label in m["labels"] for m in self.fake.gmail.values()))

    def test_undo_restores_a_message_that_two_rules_changed(self):
        """Audit 2026-12-28: changes were undone first to last, so the second rule's undo put the first rule's change back."""
        self.connect("google", organize=True)
        self.connect("microsoft", organize=True)
        for name in ("First", "Second"):
            mailbox.add_rule(self.owner, "google", {"name": name, "field": "subject", "contains": "invoice", "action": "read"})
            mailbox.add_rule(self.owner, "microsoft", {"name": name, "field": "subject", "contains": "report", "action": "label", "label": name})
        for provider in ("google", "microsoft"):
            mailbox.propose(self.owner, provider)
            mailbox.apply(self.owner, provider, [0, 1])
            mailbox.undo_last(self.owner, provider)
        self.assertIn("UNREAD", self.fake.gmail["g1"]["labels"])
        self.assertEqual(self.fake.outlook["o2"]["categories"], ["Work"])

        self.connect("microsoft", organize=True)
        inbox = mailbox.inbox(self.owner, "microsoft")
        self.assertEqual({m["id"]: m["bucket"] for m in inbox["messages"]}, {"o1": "newsletters", "o2": "needs_reply"})
        self.assertEqual(mailbox.calendar(self.owner)[0]["subject"], "Synthetic standup")
        mailbox.propose(self.owner, "microsoft", ids=["o1"], action="archive")
        mailbox.apply(self.owner, "microsoft", [0])
        mailbox.propose(self.owner, "microsoft", ids=["o2"], action="star")
        mailbox.apply(self.owner, "microsoft", [0])
        mailbox.propose(self.owner, "microsoft", ids=["o2"], action="label", label="Synthetic Urgent")
        mailbox.apply(self.owner, "microsoft", [0])
        self.assertEqual((self.fake.outlook["o1"]["folder"], self.fake.outlook["o2"]["flag"], self.fake.outlook["o2"]["categories"]),
                         ("archive", "flagged", ["Work", "Synthetic Urgent"]))
        moves = [h for m, url, h, _b in self.fake.calls if url.endswith("/move")]
        self.assertTrue(all(h.get("Prefer") == 'IdType="ImmutableId"' for h in moves))
        for _ in range(3):
            mailbox.undo_last(self.owner, "microsoft")
        self.assertEqual((self.fake.outlook["o1"]["folder"], self.fake.outlook["o2"]["flag"], self.fake.outlook["o2"]["categories"]),
                         ("inbox", "notFlagged", ["Work"]))
        self.never_destructive()

    def test_a_rule_added_while_microsoft_answers_is_kept_with_the_new_token(self):
        self.connect("microsoft")
        box = mailbox._box(self.owner, "microsoft")

        def answer(*_args, **_kwargs):
            mailbox.add_rule(self.owner, "microsoft", {"name": "Bank", "field": "from", "contains": "bank", "action": "star"})
            return reply({"access_token": "synthetic-access", "refresh_token": "synthetic-refresh-2"})
        with patch.object(mailbox.public_http, "request", answer):
            mailbox._access(self.owner, "microsoft", box)
        now = mailbox._box(self.owner, "microsoft")
        self.assertEqual([rule["name"] for rule in now["rules"]], ["Bank"])
        with patch.object(mailbox, "_box", side_effect=[box, now, now]):  # another tab read the rules before "Bank" was there
            mailbox.add_rule(self.owner, "microsoft", {"name": "Shop", "field": "from", "contains": "shop", "action": "star"})
        self.assertEqual([rule["name"] for rule in mailbox._box(self.owner, "microsoft")["rules"]], ["Bank", "Shop"])
        self.assertNotEqual(now["refresh"], box["refresh"])

    def test_disconnect_revokes_google_and_removes_the_local_token_for_both(self):
        self.connect()
        self.connect("microsoft")
        mailbox.disconnect(self.owner, "google")
        self.assertTrue(any(url.endswith("/revoke") for _m, url, _h, _b in self.fake.calls))
        self.fake.calls.clear()
        mailbox.disconnect(self.owner, "microsoft")
        self.assertEqual(self.fake.calls, [])  # Microsoft has no revoke call for personal accounts; Settings links its page
        self.assertFalse(any(b["connected"] for b in mailbox.status(self.owner).values()))

    def test_api_is_owner_only_and_reports_errors_plainly(self):
        self.assertEqual(self.client.get("/api/settings/mailbox/").status_code, 302)
        self.connect(organize=True)
        self.client.force_login(self.other)
        self.assertFalse(self.client.get("/api/settings/mailbox/").json()["boxes"]["google"]["connected"])
        response = self.client.post("/api/settings/mailbox/", {"action": "inbox", "provider": "google"}, content_type="application/json")
        self.assertEqual((response.status_code, response.json()["detail"]), (400, "Connect Gmail in Settings first."))
        self.client.force_login(self.owner)
        data = self.client.post("/api/settings/mailbox/", {"action": "inbox", "provider": "google"}, content_type="application/json").json()
        self.assertEqual(data["inbox"]["summary"]["total"], 4)
        self.assertNotIn("synthetic-refresh", json.dumps(data))
        bad = self.client.post("/api/settings/mailbox/", {"action": "add_rule", "provider": "google", "rule": {"name": "x", "field": "body", "contains": "y", "action": "archive"}},
                               content_type="application/json")
        self.assertEqual(bad.status_code, 400)
        self.assertEqual(self.client.post("/api/settings/mailbox/", {"action": "delete_forever", "provider": "google"}, content_type="application/json").status_code, 400)
