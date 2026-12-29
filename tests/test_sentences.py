"""Ordinary sentences typed into Ask ALFRED, and where each must go. Synthetic person and records only.

Each row is (sentence, route, words the reply must hold). Routes: done (at once), card (waits for Confirm), asks (says what
is missing), instant (ALFRED's own figures) and model (no fixed answer: nothing was done, the model or research answers).
"""
from datetime import datetime
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.test import TestCase, override_settings
from django.utils import timezone

from apps.investments.models import Investment
from apps.ml_engine.api.memory import memory_store
from apps.ml_engine.services import alarm_clock, everyday, household
from apps.ml_engine.services.assistant_actions import ActionError, propose
from apps.ml_engine.services.chat_reminders import ReminderError, listing_raw
from apps.ml_engine.services.instant_answers import instant_answer
from tests.test_persistent_memory import SyntheticEmbeddings

NOW = timezone.make_aware(datetime(2027, 3, 10, 20, 30))  # Wednesday, half past eight in the evening

ALARMS = (
    ("set an alarm for 5 am tomorrow", "done", "5:00 am tomorrow"),
    ("hey Alfred, set an alarm for 5 a.m. tomorrow.", "done", "5:00 am tomorrow"),
    ("could you please set an alarm for 5:15 am?", "done", "5:15 am tomorrow"),
    ("wake me up at 6", "done", "6:00 am tomorrow"),
    ("wake me at half past six every weekday", "done", "6:30 am every weekday"),
    ("wake me every morning at 6", "done", "6:00 am every day"),
    ("wake me up in 20 minutes", "done", "8:50 pm today"),
    ("wake me at 5 am for the 7 am flight tomorrow", "done", "5:00 am tomorrow, Thursday 11 March (7 am flight)"),
    ("set an alarm for the 5 am flight at 3 am", "done", "3:00 am tomorrow"),
    ("set an alarm for 6.30 am", "done", "6:30 am"),
    ("set an alarm for 18:45", "done", "6:45 pm tomorrow"),
    ("set an alarm at midnight", "done", "12:00 am tomorrow"),
    ("set an alarm for noon on Sunday", "done", "12:00 pm on Sunday 14 March"),
    ("set an alarm for 7 tomorrow evening", "done", "7:00 pm tomorrow"),
    ("set an alarm for a quarter past 9 tonight", "done", "9:15 pm today"),
    ("set an alarm for 1 tonight", "done", "1:00 am tomorrow"),
    ("set an alarm for 8 tonight", "asks", "already passed"),
    ("set an alarm for 6 am next Monday", "done", "Monday 15 March"),
    ("set an alarm for 6 am the day after tomorrow", "done", "Friday 12 March"),
    ("set an alarm for 6 am on the 31st", "done", "Wednesday 31 March"),
    ("set an alarm for 7am and 8am", "asks", "one time at a time"),
    ("set an alarm for 7 and 8", "asks", "one time at a time"),
    ("set an alarm for 7 am on Monday and Thursday", "asks", "every Monday and Thursday"),
    ("set an alarm for 6 am on 31 April", "asks", "does not exist"),
    ("set an alarm for 7 am on 29 February", "done", "Tuesday 29 February"),
    ("set an alarm for 25:00", "asks", "Say when"),
    ("wake me when the match starts", "asks", "Say when"),
    ("set an alarm for 6 am every month", "asks", "every Monday"),
    ("is my alarm set for tomorrow", "done", "no alarms set"),
    ("do I have any alarms", "done", "no alarms set"),
    ("change my alarm to 7", "done", "cannot change a saved alarm"),
    ("move my 6 am alarm to 7 am", "done", "cannot change a saved alarm"),
    ("change my alarm company", "model", ""),
    ("what is an alarm clock", "model", ""),
    ("how do I set an alarm on my phone", "model", ""),
    ("why did my alarm not ring", "model", ""),
    ("the alarm rang at 6 today", "model", ""),
    ("list alarm systems for home", "model", ""),
)
TIMERS = (
    ("set a timer for 10 minutes", "done", "10 minutes, until 8:40 pm"),
    ("10 minute pasta timer", "done", "Pasta timer set for 10 minutes"),
    ("half hour timer", "done", "30 minutes"),
    ("timer for an hour and a half", "done", "1 hour 30 minutes"),
    ("start a 1 hour 30 minute timer", "done", "1 hour 30 minutes"),
    ("set a timer for twenty five minutes", "done", "25 minutes"),
    ("timer 5 min", "done", "5 minutes"),
    ("set a timer", "asks", "Say how long"),
    ("set a timer for 2 days", "asks", "Say how long"),
    ("how long is left on my timer", "done", "no timers set"),
    ("add 5 minutes to my timer", "done", "cannot change a saved timer"),
    ("what is a pomodoro timer", "model", ""),
    ("show me how to set a timer", "model", ""),
)
REMINDERS = (
    ("remind me to call the bank at 6 pm", "done", "call the bank at 6:00 pm tomorrow"),
    ("remind me to take medicine at 9 every night", "done", "take medicine at 9:00 pm every day"),
    ("remind me every evening at 7 to walk", "done", "walk at 7:00 pm every day"),
    ("remind me about the meeting at 3", "done", "about meeting at 3:00 pm tomorrow"),
    ("remind me at 8 to take the bins out", "done", "take the bins out at 8:00 am tomorrow"),
    ("remind me at 5 pm to meet Ravi at 7 pm", "done", "meet Ravi at 7 pm at 5:00 pm tomorrow"),
    ("remind me to meet Ravi at 7 pm at 5 pm", "done", "meet Ravi at 7 pm at 5:00 pm tomorrow"),
    ("remind me at 5 pm to book the 7 pm show", "done", "book the 7 pm show at 5:00 pm"),
    ("remind me to book a table for 8 at 7 pm", "done", "book a table for 8 at 7:00 pm"),
    ("remind me to buy 2 kg rice at 5 pm", "done", "buy 2 kg rice at 5:00 pm"),
    ("remind me in 2 hours to check the oven", "done", "10:30 pm today"),
    ("remind me tomorrow at 9 to call dad", "done", "9:00 am tomorrow"),
    ("remind me to take medicine at 9 pm and 10 pm", "asks", "one time at a time"),
    ("show my reminders", "done", "no reminders set"),
    ("update my reminder for rent", "done", "cannot change a saved reminder"),
    ("do you remember my birthday", "model", ""),
)
# Records in the person's name are read only when every word of the question fits; a look-alike goes to the model.
OWN_FIGURES = tuple((text, "instant", words) for text, words in (
    ("what's my net worth", "Your net worth is"), ("net worth", "Your net worth is"), ("What is my bank balance?", "bank balances"), ("how much cash do I have", "bank balances"),
    ("how much money do I have in the bank", "bank balances"), ("cash", "bank balances"), ("how much do I owe", "You owe"), ("how much do I owe in total", "You owe"), ("total debt", "You owe"),
    ("loan balance", "You owe"), ("my monthly income", "monthly income"), ("how much is my salary", "monthly income"), ("total EMIs", "monthly EMIs"), ("what are my emis", "monthly EMIs"),
    ("when is my next EMI", "No EMI is due"), ("how many EMIs are left", "no EMIs are left"), ("how is my budget", "no budget"), ("how much budget is left", "no budget"), ("goals", "no savings goals"),
    ("how are my savings goals doing", "no savings goals"), ("what is my next trip", "No saved trip"), ("how many days until my next trip", "No saved trip"),
    ("daily briefing", "Nothing needs you"), ("What is in today's briefing?", "Nothing needs you"),
    ("how much did I spend this month", "this month"), ("food expenses this month", "Food"), ("how much did I spend on food in the last 3 months", "from 11 Dec 2026 to 10 Mar 2027: Food"),
    ("how much did I spend at Swiggy last month", "at Swiggy from 01 Feb 2027 to 28 Feb 2027"), ("how much did I spend last month", "from 01 Feb 2027 to 28 Feb 2027")))
LOOK_ALIKES = tuple((text, "model", "") for text in (
    "what is my credit card balance", "my PPF balance", "EPF balance", "what is my HDFC balance", "how much money is in my SBI account", "savings account balance", "what is a balance transfer",
    "balance sheet of TCS", "what is a balance sheet", "how much cash can I deposit per day", "how much cash does Apple have", "what is cash flow", "what is net worth", "how is net worth calculated",
    "what is the net worth of Mukesh Ambani", "what is an EMI", "what is debt", "what is a debt fund", "how much do I owe on my car loan", "when is my car loan EMI due", "how many goals did Messi score",
    "who scored the most goals", "world cup goals today", "what are the goals of yoga", "when is the union budget", "Union budget 2027 highlights", "what is a budget", "food budget this month",
    "what is the income of a CA", "20 percent of my salary", "salary of a pilot", "how much did mom spend this month", "what did India spend on defence this month",
    "how much did I spend on petrol this month", "how much did I spend on petrol last month", "how much did India spend on defence last year", "how much did I spend from January to March",
    "how much did I spend from my HDFC account last month", "how much can I spend this month", "expenses this year so far", "next trip of the space station", "White House briefing today"))
DATES_AND_SUMS = (
    ("what is 15% of 2 lakh", "instant", "30,000"), ("2+2", "instant", "2+2 = 4"), ("what's 1200/4", "instant", "= 300"), ("1,00,000 / 12", "instant", "8,333.3333"),
    ("convert 10 km to miles", "instant", "6.2137 miles"), ("how many cm in 5 feet", "instant", "152.4 cm"), ("how many days until 31 December", "instant", "296 days"),
    ("how many days until 29 February", "instant", "356 days"), ("how many days until 10 March", "instant", "That is today"), ("what day is 29 February 2028", "instant", "Tuesday"), ("what day is 31 April", "model", ""),
    ("what day was 15 August 1947", "instant", "Friday"), ("how old is someone born on 29 February 2000", "instant", "27 years old"), ("what is today's date", "instant", "Wednesday 10 March 2027"),
    ("what time is it", "instant", "8:30 pm"), ("what time is it in New York", "model", ""), ("how many days until Diwali", "model", ""), ("24/7", "model", ""), ("12-10-2026", "model", ""), ("11/12", "model", ""),
    ("income tax on 12 lakh", "instant", "Estimated income tax"), ("my income tax", "model", ""))

DATED_REMINDERS = (
    ("remind me tomorrow to call dad", "card", "Remind you to call dad on Thu 11 Mar 2027"), ("remind me every month on the 5th to pay rent", "card", "pay rent every month on day 5"),
    ("remind me in 3 days to renew the pass", "card", "renew the pass on Sat 13 Mar 2027"), ("remind me on Friday to call the bank", "card", "call the bank on Fri 12 Mar 2027"),
    ("remind me to call the bank by Friday", "card", "call the bank on Fri 12 Mar 2027"), ("remind me to call the bank on Wednesday", "card", "on Wed 17 Mar 2027"),
    ("remind me to send the form by tomorrow", "card", "Remind you to send the form on Thu 11 Mar 2027"), ("remind me next week to call mum", "card", "call mum on Wed 17 Mar 2027"),
    ("remind me to talk to Asha on 29 February", "card", "talk to Asha on Tue 29 Feb 2028"), ("remind me to go to the bank on 31 March", "card", "go to the bank on Wed 31 Mar 2027"),
    ("remind me tomorrow morning", "asks", "what to remind you about"), ("remind me tomorrow", "asks", "what to remind you about"), ("remind me on Friday", "asks", "what to remind you about"),
    ("remind me tomorrow morning to call the bank", "asks", "What time in the morning"), ("remind me to call the bank this evening", "asks", "What time in the evening"),
    ("remind me to call the bank on Friday night", "asks", "What time at night"), ("remind me to buy night cream tomorrow", "card", "buy night cream on Thu 11 Mar 2027"),
    ("remind me to pay rent", "asks", "Say when"), ("remind me what I spent this month", "instant", "this month"), ("remind me why the sky is blue", "model", ""), ("remind me of my net worth", "instant", "Your net worth is"))
SPENDS = (
    ("add 250 lunch", "card", "for \"lunch\" on 10 Mar 2027, category food"), ("paid 2000 rent on 1 March", "card", "for \"rent\" on 01 Mar 2027, category rent"),
    ("spent 500 on groceries on Monday", "card", "for \"groceries\" on 08 Mar 2027, category groceries"), ("spent 300 on fuel on 20 December", "card", "on 20 Dec 2026, category fuel"),
    ("spent 300 on fuel on 29 February", "asks", "Write the day"), ("add 100 taxi on 1 April 2027", "asks", "not come yet"),
    ("add 100 usd coffee", "asks", "other currencies"), ("spent 40 dollars on lunch", "asks", "other currencies"), ("add $40 lunch", "model", ""),
    ("add 5 lakh to my savings goal", "model", ""), ("record 3 hours of sleep", "model", ""), ("log 5 km run", "model", ""), ("add 2 and 3", "model", ""), ("add 5 to 10", "model", ""),
    ("spent 2 hours on homework", "model", ""), ("add 10 push ups to my routine", "model", ""), ("add 2 kg rice", "model", ""), ("add ₹100 for 2 kg rice", "card", "2 kg rice"))
LOANS = (
    ("I lent Rahul 500", "card", "you lent Rahul ₹500.00 on 10 Mar 2027"), ("I lent 500 to Rahul yesterday", "card", "you lent Rahul ₹500.00 on 09 Mar 2027"),
    ("note that I have lent my brother 2 lakh for the car on 1 March", "card", "you lent my brother ₹2,00,000.00 on 01 Mar 2027 (for the car)"),
    ("Rahul borrowed Rs 1,500 from me on Monday", "card", "you lent Rahul ₹1,500.00 on 08 Mar 2027"), ("Rahul owes me 500", "card", "you lent Rahul ₹500.00"),
    ("I borrowed 2k from Priya", "card", "you borrowed ₹2,000.00 from Priya"), ("Priya lent me 2000", "card", "you borrowed ₹2,000.00 from Priya"), ("I owe Priya 300 for lunch", "card", "from Priya on 10 Mar 2027 (for lunch)"),
    ("I lent Rahul 50 dollars", "card", "you lent Rahul $50.00"), ("I lent him 500", "asks", "Say who"), ("I borrowed 5 lakh from HDFC Bank", "asks", "Loans"), ("I lent Rahul 500 on 1 April 2027", "asks", "not come yet"),
    ("I lent Rahul 0", "asks", "above zero"), ("I lent Rahul 5 books", "model", ""), ("I lent Rahul a book", "model", ""), ("I lent Rahul 500 and Priya 300", "model", ""),
    ("should I lend Rahul 500", "model", ""), ("did I lend Rahul 500", "model", ""), ("Rahul owes me an apology", "model", ""), ("I borrowed 3 books from the library", "model", ""))
STANDING = (
    ("tell me every day at 9 how much I spent", "done", "\"how much I spent\" every day at 9:00 am"), ("tell me every Monday at 8 pm what I spent last week", "done", "\"what I spent last week\" every Monday at 8:00 pm"),
    ("send me every Monday a summary of my spending", "done", "\"send me a summary of my spending\" every Monday at 8:00 am"), ("summarise my spending every Monday", "done", "\"summarise my spending\" every Monday"),
    ("tell me every month on the 5th how much I owe", "done", "\"how much I owe\" every month on day 5"), ("tell me how much I spend every day", "model", ""), ("tell me every reason why I spend more", "model", ""),
    ("show me every bill", "model", ""), ("tell me every day what", "model", ""))
HOUSEHOLD = (
    ("where is my passport", "done", "blue bag"), ("where are my keys", "model", ""), ("where did I keep my keys", "done", "where your keys are"), ("tell me where I kept my passport", "done", "blue bag"),
    ("remind me where I kept my passport", "done", "blue bag"), ("how much does Rahul owe me", "done", "₹500"), ("does Rahul owe me money", "done", "₹500"), ("how much does Priya owe me", "done", "no open money lent to Priya"),
    ("how much do I owe Rahul", "model", ""), ("where is the Taj Mahal", "model", ""))
SCAMS = (
    ("Hey Alfred, is this a scam: share your OTP to get the refund", "done", "OTP"), ("is this a scam? I got a call from CBI and they want me on a video call", "done", "Threat of arrest"),
    ("is this fraud? someone took 5000 from my account", "done", "1930"), ("is it safe to invest in gold", "model", ""), ("is it safe to eat eggs every day", "model", ""),
    ("is this real gold or not, I paid 5000", "model", ""), ("is this link safe http://sbi-kyc-update.xyz/login", "done", "borrows a known name"))


class SentenceTests(TestCase):
    def setUp(self):
        root = Path(self.enterContext(TemporaryDirectory(prefix="alfred-sentences-synthetic-")))
        self.enterContext(override_settings(ALFRED_MEMORY_DIR=str(root / "vault")))
        self.enterContext(patch("apps.ml_engine.services.persistent_memory.OllamaEmbeddings", return_value=SyntheticEmbeddings()))
        for name in ("_sound", "_announce", "_tell"):
            self.enterContext(patch.object(alarm_clock, name))
        for state in (alarm_clock._waiting, alarm_clock._ringing, alarm_clock._stale):
            state.clear()
        self.user = get_user_model().objects.create_user("synthetic-sentences")
        Investment.objects.create(user=self.user, asset_name="Synthetic Bank", asset_type="stock", invested_amount=1000, current_value=1200, currency="INR")

    def route(self, text):
        """The same order as Ask ALFRED: everyday tasks, then action cards, then ALFRED's own figures, then the model."""
        try:
            if said := everyday.run(self.user, text, NOW):
                return "done", said
            if card := propose(self.user, text, NOW.date(), smart=False):
                return "card", card["summary"]
        except (ReminderError, ActionError) as error:
            return "asks", str(error)
        with patch("django.utils.timezone.now", return_value=NOW):
            answer = instant_answer(self.user, text, NOW.date())
        return ("instant", answer["answer"]) if answer else ("model", "")

    def check(self, rows):
        for text, route, words in rows:
            with self.subTest(text=text):
                memory_store().clear_everyday(self.user)
                household.change(self.user, "save_thing", {"name": "Passport", "place": "in the blue bag", "bought_on": "", "ends_on": "", "ending": "expiry", "note": ""}, 0)
                household.change(self.user, "save_money", {"person": "Synthetic Rahul", "direction": "lent", "amount": "500", "currency": "INR",
                                                           "given_on": "2027-03-01", "due_on": "", "note": ""}, 1)
                said = self.route(text)
                self.assertEqual(said[0], route, said)
                self.assertIn(words, said[1])
                if route in ("model", "asks", "card", "instant"):
                    self.assertEqual(listing_raw(self.user), {})  # nothing was saved without a word about it

    def test_alarms(self):
        self.check(ALARMS)

    def test_timers(self):
        self.check(TIMERS)

    def test_reminders(self):
        self.check(REMINDERS)

    def test_reminders_for_a_day(self):
        self.check(DATED_REMINDERS)

    def test_spends_and_what_is_not_a_spend(self):
        self.check(SPENDS)

    def test_money_lent_and_borrowed_waits_for_confirm(self):
        self.check(LOANS)
        self.assertEqual(len(household.load(self.user)["money"]), 1)  # only the one the table starts with

    def test_questions_with_the_time_in_the_middle(self):
        self.check(STANDING)

    def test_household_questions(self):
        self.check(HOUSEHOLD)

    def test_scam_questions(self):
        self.check(SCAMS)

    def test_own_figures(self):
        self.check(OWN_FIGURES)

    def test_look_alikes_never_get_the_persons_own_figure(self):
        self.check(LOOK_ALIKES)

    def test_dates_and_sums(self):
        self.check(DATES_AND_SUMS)

    def test_all_but_one_never_cancels_that_one(self):
        for hour in (5, 6, 7):
            everyday.run(self.user, f"set an alarm for {hour} am tomorrow", NOW)
        for text in ("cancel all alarms except the 6 am one", "cancel all alarms but the 6 am alarm", "delete all my alarms apart from 6 am"):
            with self.subTest(text=text):
                self.assertIn("one at a time", everyday.run(self.user, text, NOW))
                self.assertEqual(len(listing_raw(self.user)), 3)
