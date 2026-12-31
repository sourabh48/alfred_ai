"""L3-ASSIST: 50 household tasks on made-up data, with no network: was each answered rightly, and how fast.

Run `python scripts/benchmark_household.py`. It uses a throwaway database and vault, stops the clock at one fixed morning,
blocks and names every network call (the local AI engine on this PC too), prints a table and writes artifacts/household_benchmark.json. It measures the time
from the typed words to ALFRED's own words. It does not measure hearing, speaking, false wakes or the AI model, and no
other assistant ran these tasks, so it can never show that ALFRED is better than one.
"""
from __future__ import annotations

import json
import math
import os
import platform
import re
import sys
import tempfile
from contextlib import ExitStack
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path
from statistics import median
from time import perf_counter
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
REPORT = ROOT / "artifacts" / "household_benchmark.json"
NOW = "2031-05-14T09:00:00+05:30"  # a Wednesday morning in India
STATES = [{"entity_id": "light.hall", "state": "on", "attributes": {"friendly_name": "Hall Light"}},
          {"entity_id": "sensor.bedroom_temperature", "state": "24.5", "attributes": {"friendly_name": "Bedroom Temperature", "unit_of_measurement": "°C"}}]

# (group, what is asked, what the answer must hold). They run in this order: later ones use what earlier ones saved.
TASKS = (
    ("Time and dates", "What time is it?", r"^It is 9:00 am\.$"),
    ("Time and dates", "What's the date today?", r"^Today is Wednesday 14 May 2031"),
    ("Time and dates", "How many days until 25 December?", r"^225 days"),
    ("Time and dates", "What day is 1 January 2032?", r"^1 January 2032 is a Thursday\.$"),
    ("Sums and units", "What is 18% of 2,450?", r"= 441$"),
    ("Sums and units", "Add 18% GST to 500", r"makes 590\.$"),
    ("Sums and units", "20% off 1500", r"leaves 1,200\.$"),
    ("Sums and units", "Convert 5 miles to km", r"8\.0467 km"),
    ("Sums and units", "100 f to c", r"37\.8 °C"),
    ("Alarms and timers", "Hey ALFRED, set an alarm for 6:30 am tomorrow", r"^Alarm set for 6:30 am tomorrow, Thursday 15 May"),
    ("Alarms and timers", "Set an alarm for 6 am every weekday", r"^Alarm set for 6:00 am every weekday, first tomorrow, Thursday 15 May"),
    ("Alarms and timers", "Set a timer for 10 minutes", r"^Timer set for 10 minutes, until 9:10 am"),
    ("Alarms and timers", "Start a 25 minute pasta timer", r"^Pasta timer set for 25 minutes, until 9:25 am"),
    ("Alarms and timers", "Remind me to call the plumber at 6 pm", r"^I will remind you to call the plumber at 6:00 pm today"),
    ("Alarms and timers", "Show my alarms", r"^You have 2 alarms: 6:00 am every weekday.*; 6:30 am tomorrow"),
    ("Alarms and timers", "How long is left on my pasta timer?", r"Rings at 9:25 am, 25 minutes left"),
    ("Alarms and timers", "Cancel the pasta timer", r"^Cancelled 1 timer\.$"),
    ("Alarms and timers", "Cancel my 6:30 alarm", r"^Cancelled 1 alarm\.$"),
    ("Lists", "Add milk, eggs and bread to my shopping list", r"^Added to your shopping list: milk, eggs, bread\.$"),
    ("Lists", "Take eggs off my shopping list", r"^Taken off your shopping list: eggs\.$"),
    ("Lists", "What's on my shopping list?", r"^Your shopping list: milk, bread\.$"),
    ("Lists", "Add book the electrician to my to-do list", r"^Added to your to-do list: book the electrician\.$"),
    ("Lists", "Read my to-do list", r"^Your to-do list: book the electrician\.$"),
    ("Lists", "Clear my shopping list", r"^Cleared 2 things from your shopping list\.$"),
    ("Kitchen", "We bought 2 kg rice and 2 litres of milk", r"Rice: 2 kg; Milk: 2 l"),
    ("Kitchen", "Do we have rice?", r"^Rice: 2 kg"),
    ("Kitchen", "Is there any sugar in the kitchen?", r"^I do not see sugar in your kitchen list\.$"),
    ("Where things are", "I kept my passport in the top drawer", r"^Noted\. Passport: in the top drawer\.$"),
    ("Where things are", "Where is my passport?", r"^Passport: in the top drawer\.$"),
    ("Where things are", "Where did I keep my drill?", r"^You have not told me where your drill is\."),
    ("Bills", "Add my electricity bill of 1,240 due 20 May", r"^Saved\..*1,240"),
    ("Bills", "When is my electricity bill due?", r"20 May"),
    ("Bills", "What is due this week?", r"[Ee]lectricity.*1,240"),
    ("Bills", "I paid the electricity bill", r"^Marked as paid"),
    ("Money", "How much did I spend this month?", r"₹1,650\.50 this month"),
    ("Money", "How much did I spend on food this month?", r"Food.* ₹450\.50"),
    ("Money", "How much did I spend this week?", r"₹150\.50 this week"),
    ("Money", "How are my savings goals doing?", r"Synthetic cycle: ₹40,000.* of ₹1,00,000.*\(40\.0%\)"),
    ("Money", "I have 5000 and save 1500 a month. How many months until I have 20000?", r"^10 months"),
    ("The day", "What's next today?", r"^Next: Synthetic dentist at 11:30 am, in 2 hours 30 minutes\. Then: call the plumber at 6:00 pm\.$"),
    ("The day", "When is my next meeting?", r"^Next: Synthetic dentist at 11:30 am"),
    ("The day", "When is my next trip?", r"Synthetic Hills"),
    ("Routines", "When I say good night, set an alarm for 5 am and add water to my to-do list", r"^Save the routine \"good night\""),
    ("Routines", "Good night", r"^Alarm set for 5:00 am tomorrow.*Added to your to-do list: water\.$"),
    ("Home", "Is the hall light on?", r"Hall Light is on"),
    ("Home", "What's the bedroom temperature?", r"24\.5 °C"),
    ("Home", "Turn off the hall light", r"Hall Light.*off|off.*Hall Light"),
    ("Notes and safety", "Take a note: the water meter reads 4521", r"4521|[Nn]oted|[Ss]aved"),
    ("Notes and safety", "Is this a scam: Your account is blocked. Share the OTP now at http://kyc-update.example.xyz", r"[Ss]cam"),
    ("Rooms", "Announce on the kitchen display: dinner is ready", r"^Announced on Kitchen: \"dinner is ready\""),
)


def _people_and_records():
    """One made-up person. Nothing here is copied from anybody."""
    from django.contrib.auth import get_user_model
    from apps.budgets.models import SavingsGoal
    from apps.expenses.models import Expense
    from apps.mobility.models import TravelPlan
    user = get_user_model().objects.create_user("synthetic-household")
    for day, category, amount in ((2, "groceries", "1200"), (10, "food", "300"), (14, "food", "150.50")):
        Expense.objects.create(user=user, description=f"Synthetic {category}", category=category, amount=Decimal(amount), currency="INR", direction="debit",
                               transaction_date=date(2031, 5, day), merchant="Synthetic Mart")
    SavingsGoal.objects.create(user=user, name="Synthetic cycle", target_amount=Decimal("100000"), saved_amount=Decimal("40000"), currency="INR", target_date=date(2032, 5, 14))
    TravelPlan.objects.create(user=user, title="Synthetic Hills", destination="Synthetic Hills", start_date=date(2031, 6, 20), end_date=date(2031, 6, 23))
    return user


def _say(user, text):
    """The order Ask ALFRED uses before any model: done at once, a card that waits for Confirm, or a figure from the records."""
    from apps.ml_engine.services import everyday
    from apps.ml_engine.services.assistant_actions import ActionError, confirm, prepare
    from apps.ml_engine.services.instant_answers import instant_answer
    try:
        if done := everyday.run(user, text):
            return done, None
        if card := prepare(user, text):
            return card["summary"], card
    except (everyday.ReminderError, ActionError) as error:
        return str(error), None
    found = instant_answer(user, text)
    return (found["answer"], None) if found else ("", None)


def measure():
    """Run every task once: [{group, task, ok, ms, answer}]. Needs an empty database and a private vault folder."""
    from django.core.cache import cache
    from django.utils import timezone
    from alfred_ai.services import google_sync
    from apps.ml_engine.services import alarm_clock, announcements, home_control
    from apps.ml_engine.services.assistant_actions import confirm
    now = datetime.fromisoformat(NOW)
    meeting = {"id": "synthetic", "title": "Synthetic dentist", "begins": datetime.fromisoformat("2031-05-14T11:30:00+05:30"), "ends": datetime.fromisoformat("2031-05-14T12:00:00+05:30"),
               "all_day": False, "private": False, "place": ""}
    rows = []
    with ExitStack() as fixed:
        for change in (timezone.override("Asia/Kolkata"), patch("django.utils.timezone.now", return_value=now),
                       patch.object(alarm_clock, "_sound"), patch.object(alarm_clock, "_tell"),
                       patch.object(google_sync, "status", return_value={"reads_calendar": True}),
                       patch.object(google_sync, "calendar_events", side_effect=lambda user, first, *more: [dict(meeting)] if first == now.date() else []),
                       patch.object(home_control, "connection", return_value={"url": "http://home.invalid", "token": "synthetic"}),
                       patch.object(home_control, "_call", side_effect=lambda connection, method, path, body=None: STATES if method == "GET" else [])):
            fixed.enter_context(change)
        cache.clear()
        user = _people_and_records()
        announcements.seen(user, "Kitchen")
        for group, task, expected in TASKS:
            begins = perf_counter()
            try:
                answer, card = _say(user, task)
            except Exception as error:  # a crash is a failed task, not a stopped benchmark
                answer, card = f"{type(error).__name__}: {error}", None
            took = (perf_counter() - begins) * 1000
            if card:  # the person presses Confirm; their time is not ALFRED's
                confirm(user, card["proposal_id"], card["action"], card["fields"])
            rows.append({"group": group, "task": task, "ok": bool(re.search(expected, answer)), "ms": round(took, 1), "answer": answer})
    return rows


def summary(rows, network):
    times = sorted(row["ms"] for row in rows)
    return {"tasks": len(rows), "right": sum(row["ok"] for row in rows), "median_ms": round(median(times), 1), "p95_ms": times[math.ceil(len(times) * .95) - 1],
            "slowest_ms": times[-1], "blocked_addresses": network,
            "not_measured": "hearing, speaking, false wakes, the AI model, and any other assistant, so this says nothing about being better than one. The tasks are ones ALFRED has fixed rules for"}


def main():
    sys.path.insert(0, str(ROOT))
    os.chdir(ROOT)
    from alfred_private_storage import private_directory
    tried = []

    def blocked(*args, **kwargs):
        tried.append(str(args[0]))
        raise OSError("The network is off in this benchmark.")

    with tempfile.TemporaryDirectory(prefix="alfred-household-benchmark-", ignore_cleanup_errors=True) as folder, ExitStack() as isolated:
        where = Path(folder) / "run"
        for name in ("", "data", "media"):
            private_directory(where / name)
        isolated.enter_context(patch.dict(os.environ, {
            "DJANGO_SETTINGS_MODULE": "alfred_ai.settings", "ALFRED_LOCAL_RUNTIME": "true", "ALFRED_AUTO_TRAIN_ON_STARTUP": "false", "ALFRED_LOCAL_ENV_FILE": str(where / "absent.env"),
            "ALFRED_DATA_DIR": str(where / "data"), "ALFRED_MEDIA_ROOT": str(where / "media"), "ALFRED_REGISTRY_PATH": str(where / "registry"), "DB_NAME": str(where / "db.sqlite3"), "DATABASE_URL": ""}))
        for target in ("socket.socket.connect", "socket.socket.connect_ex", "socket.create_connection", "socket.getaddrinfo"):
            isolated.enter_context(patch(target, side_effect=blocked))
        import django
        django.setup()
        from django.db import connections
        from django.test.runner import DiscoverRunner
        runner = DiscoverRunner(verbosity=0, interactive=False)
        runner.setup_test_environment()
        databases = runner.setup_databases()
        try:
            rows = measure()
        finally:
            runner.teardown_databases(databases)
            runner.teardown_test_environment()
            connections.close_all()
    found = summary(rows, sorted(set(tried)))
    REPORT.parent.mkdir(parents=True, exist_ok=True)
    REPORT.write_text(json.dumps({"on": datetime.now().astimezone().isoformat(timespec="seconds"), "machine": platform.processor(), "summary": found, "tasks": rows}, indent=1, ensure_ascii=False), encoding="utf-8")
    for row in rows:
        print(f"{'ok  ' if row['ok'] else 'FAIL'} {row['ms']:8.1f} ms  {row['group']}: {row['task']}" + ("" if row["ok"] else f"\n     said: {row['answer']}"))
    print(f"\n{found['right']} of {found['tasks']} right. Median {found['median_ms']} ms, 95% within {found['p95_ms']} ms, slowest {found['slowest_ms']} ms. "
          f"Addresses tried and blocked: {', '.join(found['blocked_addresses']) or 'none'}.\nNot measured: {found['not_measured']}.\nWritten to {REPORT}")
    return 0 if found["right"] == found["tasks"] else 1


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    raise SystemExit(main())
