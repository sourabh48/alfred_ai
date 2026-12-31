"""ASSIST2-027: scheduled questions and news topics. Synthetic only; no model, web or push service is called."""
from datetime import datetime, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.test import TestCase, override_settings
from django.utils import timezone

from apps.ml_engine.services import everyday, standing_questions as standing, web_lookup
from apps.ml_engine.services.chat_reminders import ReminderError, due_items, listing, listing_raw
from tests.test_everyday import NOW, at
from tests.test_persistent_memory import SyntheticEmbeddings


def story(title):
    return {"title": title, "snippet": "", "url": f"https://news.example/{len(title)}", "source": "Synthetic", "published": ""}


class StandingQuestionTests(TestCase):
    def setUp(self):
        root = Path(self.enterContext(TemporaryDirectory(prefix="alfred-standing-synthetic-")))
        self.enterContext(override_settings(ALFRED_MEMORY_DIR=str(root / "vault")))
        self.enterContext(patch("apps.ml_engine.services.persistent_memory.OllamaEmbeddings", return_value=SyntheticEmbeddings()))
        self.push = self.enterContext(patch("alfred_ai.services.web_push.send"))
        users = get_user_model().objects
        self.owner, self.other = users.create_user("synthetic-asker"), users.create_user("synthetic-asker-other")
        self.client.force_login(self.owner)

    def say(self, text, now=NOW):
        return everyday.run(self.owner, text, now)

    def only(self):
        return next(iter(listing_raw(self.owner).values()))

    def due(self, moment):
        with patch("django.utils.timezone.now", return_value=moment):
            return standing.run_due()

    def test_schedules_are_read_from_the_words_and_ordinary_questions_pass_by(self):
        cases = {  # NOW is Wednesday 10 March 2027, 8:30 pm
            "every Monday at 8 am, summarise my spending": ("summarise my spending", at(15, 8)),
            "Every morning tell me what is due this week": ("tell me what is due this week", at(11, 8)),
            "every weekday at 6:30 pm how much did I spend today?": ("how much did I spend today", at(11, 18, 30)),
            "summarise my spending every Friday evening": ("summarise my spending", at(12, 19)),
            "give me my briefing every day at 7": ("give me my briefing", at(11, 7)),
            "every month on the 1st, what did I spend last month?": ("what did I spend last month", timezone.make_aware(datetime(2027, 4, 1, 8))),
            "each week list my goals": ("list my goals", at(17, 8)),
        }
        for text, (question, first) in cases.items():
            with self.subTest(text=text):
                self.assertIn(f'"{question}"', self.say(text))
                key, item = next(iter(listing_raw(self.owner).items()))
                self.assertEqual((item["kind"], item["text"], datetime.fromisoformat(item["at"])), ("question", question, first))
                self.client.post("/api/ai/reminders/", {"action": "remove", "id": key, "revision": listing(self.owner)["revision"]}, content_type="application/json")
        for text in ("how much do I spend every month?", "show me what I spend every month", "tell me how much I spend every day", "every month I spend too much, why?",
                     "what happens every Monday at the market?", "is rent due every month?", "tell me a joke", "keep an eye on my budget", "any news about my application?"):
            with self.subTest(text=text):
                self.assertIsNone(self.say(text))
        self.assertEqual(listing_raw(self.owner), {})
        with self.assertRaises(ReminderError):
            self.say("every 3 hours tell me the score")

    def test_a_due_question_is_answered_once_shown_and_moved_to_its_next_time(self):
        self.say("every Monday at 8 am, summarise my spending")
        with patch.object(standing, "_answer", return_value=("You spent ₹1,200.", True)) as answer:
            self.assertEqual(self.due(at(15, 7, 59)), 0)
            self.assertEqual(self.due(at(16, 9)), 1)  # the PC was off on Monday: once, late
            self.assertEqual(self.due(at(16, 9, 5)), 0)
        answer.assert_called_once()
        self.assertEqual(datetime.fromisoformat(self.only()["at"]), at(22, 8))
        with patch("django.utils.timezone.now", return_value=at(16, 10)):
            item = due_items(self.owner, at(16, 10).date())[0]
            self.assertEqual((item["title"], item["detail"]), ("You asked: summarise my spending", "You spent ₹1,200."))
            shown = self.client.get("/api/ai/reminders/").json()["items"][0]
            self.assertEqual((shown["result"]["text"], shown["paused"]), ("You spent ₹1,200.", False))
        with patch("django.utils.timezone.now", return_value=at(17, 10)):
            self.assertEqual(due_items(self.owner, at(17, 10).date()), [])
        self.assertEqual(self.push.call_args.args[:3], (self.owner, "summarise my spending", "You spent ₹1,200."))
        self.assertEqual(listing_raw(self.other), {})

    def test_a_busy_model_is_tried_again_then_said_plainly(self):
        self.say("every day at 7 am tell me what is due")
        with patch.object(standing, "_answer", return_value=("", False)):
            self.assertEqual(self.due(at(11, 7)), 0)
            self.assertEqual(datetime.fromisoformat(self.only()["at"]), at(11, 7, 15))
            self.assertEqual(self.due(at(11, 7, 15)), 0)
            self.assertEqual(self.due(at(11, 7, 30)), 1)
        self.assertTrue(self.only()["result"]["failed"])
        self.assertEqual(datetime.fromisoformat(self.only()["at"]), at(12, 7))
        self.push.assert_not_called()

    def test_records_questions_stay_with_the_local_reader(self):
        result = {"answer": "Synthetic.", "sources": []}
        with patch("apps.ml_engine.services.cross_research.research_answer", return_value=result) as local, \
                patch("apps.ml_engine.services.hybrid_intelligence.hybrid_answer", return_value=result) as general:
            self.assertEqual(standing._answer(self.owner, "compare my trips with my job applications"), ("Synthetic.", True))
            general.assert_not_called(); local.assert_called_once()
            standing._answer(self.owner, "explain the repo rate")
            general.assert_called_once()

    def test_a_question_about_the_persons_records_never_goes_out_whatever_its_words(self):
        # None of these says "my": they used to be looked up online, and given to Gemini when it was on.
        from apps.ml_engine.services import hybrid_intelligence
        for text in ("show the salary credited this month", "how much was spent on food this month", "list today's transactions", "what is the bank balance now",
                     "how much was debited yesterday", "are any bills due this week", "total for groceries this month", "what were the expenses last month"):
            with self.subTest(text=text), patch("apps.ml_engine.services.cross_research.research_answer", return_value={"answer": "Synthetic.", "sources": []}) as local, \
                    patch("apps.ml_engine.services.instant_answers.instant_answer", return_value=None), \
                    patch("alfred_ai.services.public_http.request", side_effect=AssertionError("went online")):
                self.assertEqual(standing._answer(self.owner, text), ("Synthetic.", True))
                local.assert_called_once()
                self.assertFalse(web_lookup.should_search(text))
                self.assertIsNone(web_lookup.public_part(text))
                with patch("apps.ml_engine.services.memory_reasoning.answers_by_itself", return_value=True):
                    self.assertFalse(hybrid_intelligence._gemini_by_itself(None, self.owner, text))
        for text in ("what is the repo rate today", "who won the election today", "what is the net worth of a synthetic billionaire", "how are gold prices this week",
                     "show the latest cricket scores"):
            with self.subTest(text=text):
                self.assertTrue(web_lookup.clearly_public(text))

    def test_a_topic_tells_only_what_is_new_and_private_topics_are_refused(self):
        said = self.say("tell me when there is news about the electric scooter subsidy every Friday")
        self.assertIn("Only those words go to Google News", said)
        self.assertEqual((self.only()["kind"], self.only()["text"], datetime.fromisoformat(self.only()["at"])), ("topic", "the electric scooter subsidy", at(12, 8)))
        with patch.object(web_lookup, "news", return_value=[story("Subsidy extended"), story("New scooter plant")]) as news:
            self.assertEqual(self.due(at(12, 8)), 1)
            news.assert_called_once_with("the electric scooter subsidy")
            self.assertEqual([link["title"] for link in self.only()["result"]["links"]], ["Subsidy extended", "New scooter plant"])
            self.assertEqual(self.due(at(19, 8)), 0)  # the same headlines are not told twice
            news.return_value.append(story("Subsidy ends in June"))
            self.assertEqual(self.due(at(26, 8)), 1)
        self.assertEqual(self.only()["result"]["text"], "Subsidy ends in June")
        for text in ("follow news about someone@example.com", "follow news about the PAN of Asha"):
            with self.subTest(text=text), self.assertRaises(ReminderError):
                self.say(text)

    def test_a_watched_page_tells_only_what_changed(self):
        from apps.ml_engine.services.research import pages
        def page(*lines):
            return pages.Page("https://shop.example/bike", "Bike", "\n".join(lines), at(10, 21), None, "x")
        said = self.say("watch https://shop.example/bike#offers for changes every Friday")
        self.assertIn("shop.example/bike every Friday at 8:00 am", said)
        self.assertEqual((self.only()["kind"], self.only()["text"]), ("page", "https://shop.example/bike"))
        with patch.object(pages, "read_page", return_value=page("Price 100", "In stock", "Seen 3 minutes ago")) as read:
            self.assertEqual(self.due(at(10, 20, 32)), 0)  # the first look only remembers the page
            self.assertEqual(datetime.fromisoformat(self.only()["at"]), at(12, 8))
            read.return_value = page("Price 100", "In stock", "Seen 9 minutes ago")
            self.assertEqual(self.due(at(12, 8)), 0)
            read.return_value = page("Price 90", "In stock")
            self.assertEqual(self.due(at(19, 8)), 1)
            self.assertEqual(self.only()["result"]["links"], [{"title": "New: Price 90", "url": "https://shop.example/bike"}])
            self.assertEqual(self.push.call_args.args[1], "The page you watch: shop.example/bike")
            read.return_value = page("Price 90")
            self.assertEqual(self.due(at(26, 8)), 1)
            self.assertEqual(self.only()["result"]["text"], "Some of its text was taken away.")

    def test_page_addresses_are_checked_and_a_refusal_is_said(self):
        from apps.ml_engine.services.research import pages
        for text in ("watch https://127.0.0.1/admin", "watch http://router.local/", "tell me when https://me:secret@shop.example/ changes"):
            with self.subTest(text=text), self.assertRaises(ReminderError):
                self.say(text)
        self.assertIsNone(self.say("what is on https://shop.example/bike?"))
        self.say("let me know if www.shop.example/bike changes")
        self.assertEqual(self.only()["text"], "https://www.shop.example/bike")
        with patch.object(pages, "read_page", side_effect=pages.PageError("robots_refused")):
            for minute in (32, 47):
                self.assertEqual(self.due(at(10, 20, minute)), 0)
            self.assertEqual(self.due(at(10, 21, 2)), 1)
        self.assertIn("does not let programs read it", self.only()["result"]["text"])
        self.push.assert_not_called()

    def test_pause_resume_and_removal_while_answering(self):
        self.say("every day at 7 am tell me what is due")
        def post(action, user=self.owner):
            self.client.force_login(user)
            data = listing(self.owner)
            return self.client.post("/api/ai/reminders/", {"action": action, "id": data["items"][0]["id"], "revision": data["revision"]}, content_type="application/json")
        self.assertIn(post("pause", self.other).status_code, (400, 409))
        self.assertTrue(post("pause").json()["items"][0]["paused"])
        with patch.object(standing, "_answer") as answer:
            self.assertEqual(self.due(at(30, 9)), 0)
            answer.assert_not_called()
        with patch("django.utils.timezone.now", return_value=at(30, 9)):
            self.assertFalse(post("resume").json()["items"][0]["paused"])
        self.assertEqual(datetime.fromisoformat(self.only()["at"]), at(31, 7))
        def removed(user, question):
            post("remove")
            return "Late answer", True
        with patch.object(standing, "_answer", side_effect=removed):
            self.assertEqual(self.due(at(31, 7)), 0)
        self.assertEqual(listing_raw(self.owner), {})
