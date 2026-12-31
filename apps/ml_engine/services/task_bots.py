"""In-app task bots (owner request 2026-11-14: "i need bots to do tasks"); AI-17 propose-then-confirm, WEALTH2-002 stale check.

Each bot reads the owner's own records, deterministically and without a model, and writes one reviewable proposal.
Nothing changes until the owner confirms in the app. The only actions a confirmation can run are travel reminders,
a travel recheck and filing a spend under a category; every money, booking, trading or sending step stays with the owner.
"""
from __future__ import annotations

from alfred_ai.services import personal_keys
import calendar
import json
import logging
import re
import sqlite3
from collections import defaultdict
from datetime import date, timedelta
from decimal import Decimal
from uuid import uuid4

from django.contrib.auth import get_user_model
from django.core.serializers.json import DjangoJSONEncoder
from django.db import transaction
from django.db.models import Q
from django.utils import timezone
from django.utils.crypto import constant_time_compare, salted_hmac

from apps.reports.models import OperationalLog
from apps.reports.services import operational_logging_service
from . import preferences
from .assistant_actions import ActionConflict, ActionError

SCOPE = "assistant_bot"
PENDING, CONFIRMED, DISMISSED, SUPERSEDED = "bot_proposal_pending", "bot_proposal_confirmed", "bot_proposal_dismissed", "bot_proposal_superseded"
SCHEDULE_ATTEMPT = "bot_schedule_attempt"
ITEM_LIMIT = 20
logger = logging.getLogger(__name__)


class BotUnavailable(ActionError):
    pass


def _amount(value, currency):
    # A record that never stored a currency is a legacy rupee amount (the in_rupee_totals convention every page uses).
    from alfred_ai.services.currency import money_text
    return money_text(value, currency)


def _item(key, title, detail, url, action=None):
    return {"id": key, "title": title, "detail": detail, "url": url, "action": action}


def money_review(user, today):
    from alfred_ai.services.currency import counts_in_rupees
    from apps.budgets.services.budget_intelligence import plan_spend_by_category
    from apps.expenses.models import Expense
    spend = Expense.objects.filter(user=user, classification="expense", direction="debit")
    week, previous = (today - timedelta(days=6), today), (today - timedelta(days=13), today - timedelta(days=7))
    codes = Expense.objects.filter(user=user, direction="debit", transaction_date__range=week).values_list("currency", flat=True).distinct()
    items = []
    for currency in sorted({"" if counts_in_rupees(code) else code for code in codes}):
        now, before = (plan_spend_by_category(user, currency, *window) for window in (week, previous))  # as Budgets and the chat count it
        if not now:
            continue
        top = sorted(now.items(), key=lambda pair: (-pair[1], pair[0]))[:3]
        items.append(_item(f"spend:{currency or 'none'}", f"Spent {_amount(sum(now.values()), currency)} in the last 7 days",
            f"The 7 days before: {_amount(sum(before.values(), Decimal('0')), currency)}. Largest: "
            + ", ".join(f"{category} {_amount(total, currency)}" for category, total in top) + ".", "/expenses/"))
    uncategorised = spend.filter(category="other", transaction_date__gte=today - timedelta(days=30)).count()
    if uncategorised:
        items.append(_item("uncategorised", f"{uncategorised} spend(s) in the last 30 days are in Other",
            "Give them a category so budgets and reviews are right.", "/expenses/"))
    return items


def _next_due(day, after):
    """The next date on or after `after` that falls on this day of the month (the last day in a shorter month)."""
    year, month = after.year, after.month
    for _ in range(2):
        due = after.replace(year=year, month=month, day=min(day, calendar.monthrange(year, month)[1]))
        if due >= after:
            return due
        year, month = (year + 1, 1) if month == 12 else (year, month + 1)
    return due


def emis_due(user, today, days=7):
    from apps.loans.models import Loan
    from apps.loans.services.loan_intelligence import full_lender_name
    items = []
    for loan in Loan.objects.confirmed().filter(user=user, is_active=True, status="active", emi__gt=0).order_by("id"):
        anchor = loan.last_payment_date or loan.start_date
        # A payment recorded in the last 20 days covers this month's instalment.
        start = max(today, loan.last_payment_date + timedelta(days=20)) if loan.last_payment_date else today
        due = _next_due(anchor.day, start)
        if due <= today + timedelta(days=days):
            name = full_lender_name(loan.lender) or loan.get_loan_type_display()
            items.append(_item(f"loan:{loan.pk}:{due.isoformat()}", f"EMI {_amount(loan.emi, loan.currency)} to {name} around {due:%d %b}",
                f"Estimated from the day of your {'last recorded payment' if loan.last_payment_date else 'loan start date'}; "
                "check your lender's schedule. ALFRED never pays for you.", "/loans/"))
    return items


def card_statements_due(user, today, days=7):
    """[(statement, its state)] with something left to pay, from each card's latest one; an older one is carried into it by the bank."""
    from apps.loans.models import CreditCardStatement
    from apps.loans.services.credit_cards import assess
    latest = {}
    for statement in CreditCardStatement.objects.filter(user=user, due_date__gte=today - timedelta(days=30)).select_related("card").order_by("statement_date", "id"):
        latest[statement.card_id] = statement
    found = [(row, assess(row, today=today)) for row in sorted(latest.values(), key=lambda row: (row.due_date, row.pk)) if row.due_date <= today + timedelta(days=days)]
    return [(row, state) for row, state in found if state["status"] not in ("paid_in_full", "revolving")]


def cards_due(user, today, days=7):
    from alfred_ai.services.currency import money_text
    items = []
    for statement, state in card_statements_due(user, today, days):
        show = lambda value: money_text(value, statement.card.currency)
        late, open_minimum = state["status"] == "missed", state["paid"] < state["minimum_due"]
        items.append(_item(f"card:{statement.pk}:{statement.due_date.isoformat()}",
                           f"{statement.card.bank_name or 'Credit'} card: {show(state['left'])}, {'was due' if late else 'due'} {statement.due_date:%d %b}",
                           (f"At least {show(state['minimum_due'] - state['paid'])} avoids a late fee; only the full amount avoids interest. " if open_minimum else "The minimum is paid; the rest avoids interest. ")
                           + "Already paid? Record it on Loans. ALFRED never pays for you.", "/loans/"))
    return items


def bills_due(user, today, days=7):
    """Loan instalments, card statements and the person's saved bills. A locked vault must not hide the first two."""
    from . import bills
    try:
        saved = bills.due_items(user, today, days)
    except (RuntimeError, OSError, sqlite3.Error):
        logger.warning("The saved bills could not be read for the due list")
        saved = []
    return emis_due(user, today, days) + cards_due(user, today, days) + saved


def fund_review(user, today):
    from apps.investments.services.beginner_guide import beginner_guide
    try:
        holdings = beginner_guide(user, {"available": False})["holdings"]
    except Exception as error:  # AMFI prices may be unreachable offline; the bot reports that rather than guessing.
        raise BotUnavailable("Fund prices from AMFI are not available right now. Try again later.") from error
    return [_item(f"fund:{row['id']}:{row['action']}", f"{row['name']}: {row['action'].title()}", row["text"]
                  + " A guide from AMFI prices, not financial advice; ALFRED never buys or sells.", "/investments/")
            for row in holdings if row["action"] in ("review", "check")]


def fx_rates(user, today):
    """Fetch the ECB reference table and fill missing days, so money in other currencies shows at its own day's rate."""
    from alfred_ai.services.currency import RUPEE
    from alfred_ai.services.exchange_rates import STALE_DAYS, display_currency, rate_table
    from apps.expenses.models import BankAccount, Expense
    from apps.integrations.services import verified_intelligence
    from apps.investments.models import Investment
    from apps.loans.models import Loan
    # Online only when this owner needs a rate: money recorded in another currency, or pages shown in one.
    if display_currency(user)[0] == RUPEE and not any(
            model.objects.filter(user=user).exclude(currency__isnull=True).exclude(currency__in=("", RUPEE)).exists()
            for model in (BankAccount, Expense, Loan, Investment)):
        return []
    verified_intelligence.exchange_rates()
    try:
        verified_intelligence.exchange_rate_history()
    except Exception as error:  # offline or the ECB source is down: the last stored rates stay in use
        raise BotUnavailable("ECB exchange rates are not reachable right now. Pages keep the last stored rates.") from error
    table = rate_table()
    if table and not table["stale"]:
        return []
    when = f"from {table['date']}" if table else "not stored yet"
    return [_item(f"fx:{table['date'] if table else 'none'}", "Exchange rates are out of date",
                  f"The newest ECB reference rate is {when}, more than {STALE_DAYS} days old, so approximate figures in other "
                  "currencies may be off. Your records and rupee totals never change.", DIAGNOSTICS)]


def paperwork(user, today):
    from apps.investments.models import Investment
    from apps.mobility.models import BikeServiceRecord
    from apps.mobility.services.bike_service_intelligence import due_record
    from .household import paper_name, vehicle_papers
    items = []
    for doc in vehicle_papers(user):
        if doc.expiry_date <= today + timedelta(days=30):
            word = "expired" if doc.expiry_date < today else "expires"
            items.append(_item(f"doc:{doc.pk}:{doc.expiry_date.isoformat()}", f"{doc.bike_name} {paper_name(doc)} {word} {doc.expiry_date:%d %b %Y}",
                "From your saved vehicle document. Renew it with the issuer and upload the new copy.", "/bike-service/"))
    for holding in Investment.objects.filter(user=user, matures_on__range=(today, today + timedelta(days=30))).order_by("matures_on", "id"):
        items.append(_item(f"matures:{holding.pk}:{holding.matures_on.isoformat()}", f"{holding.asset_name} matures {holding.matures_on:%d %b %Y}",
            "Decide what to do with the money before the bank renews it on its own terms.", "/investments/"))
    per_bike = {}
    for service in BikeServiceRecord.objects.filter(user=user).order_by("-service_date", "-id"):
        per_bike.setdefault(service.bike_profile_id or service.bike_name, []).append(service)
    for service in filter(None, map(due_record, per_bike.values())):
        if service.next_service_date and service.next_service_date <= today + timedelta(days=14):
            items.append(_item(f"service:{service.pk}:{service.next_service_date.isoformat()}", f"{service.bike_name} service due {service.next_service_date:%d %b %Y}",
                "The next-service date on your last service record.", "/bike-service/"))
    return items


def career_follow_ups(user, today):
    from apps.career.models import CareerJobAnalysis
    from apps.career.services import application_tracker, posting_checks
    items = []
    for analysis in CareerJobAnalysis.objects.filter(user=user).order_by("-updated_at", "-id")[:300]:
        payload = analysis.extracted_payload if isinstance(analysis.extracted_payload, dict) else {}
        status = application_tracker.follow_up_status(payload.get("application"), today=today)
        if status["status"] == "due":
            items.append(_item(f"career:{analysis.pk}:{status['due_on']}", f"Follow up: {analysis.job_title} at {analysis.company}",
                status["detail"] + " Draft it on Career; nothing is sent without your approval.", "/career/"))
        elif application_tracker.GROUPS[application_tracker._clean(payload.get("application"))["stage"]] == "ready":
            closes = posting_checks.closes(analysis, today=today)
            if closes and 0 <= closes["days_left"] <= 7:
                items.append(_item(f"career-close:{analysis.pk}:{closes['on']}", f"Apply soon: {analysis.job_title} at {analysis.company}",
                    f"The posting says applications close on {closes['on']}, and you have not applied yet.", "/career/"))
    return items


def new_jobs(user, today):
    """What the last daily check found. It only reads this PC; run() does the online part, so a confirmation never goes online."""
    from apps.career.services import job_watch
    return [_item(f"job:{job['id']}", f"New job: {job['title']} at {job['company'] or 'an unnamed company'}",
                  " · ".join(part for part in (job["location"], job["source"]) if part) + ". Check it against your CV on Career.", "/career/#careerFindTitle")
            for job in job_watch.status(user, today)["new"]]


def travel_prep(user, today):
    from apps.mobility.services.travel.proactive import upcoming_steps
    soon = (today + timedelta(days=7)).isoformat()
    return [_item(f"travel:{step['id']}", f"{step['trip']}: {step['title']}", step["detail"], "/mobility/"
                  + (f"?session={step['session_id']}" if step["session_id"] else ""),
                  {**step["action"], "plan_id": step["plan_id"]} if step["action"] else None)
            for step in upcoming_steps(user, today) if step["action"] or (step["due_on"] or "9999") <= soon]


def categorise(user, today):
    """Spends in Other whose merchant the owner has already categorised the same way at least twice (75% of the time)."""
    from apps.expenses.models import Expense
    rows = Expense.objects.filter(user=user, direction="debit")
    history = defaultdict(lambda: defaultdict(int))
    for merchant, category in rows.exclude(category="other").exclude(merchant="").values_list("merchant", "category"):
        history[merchant.strip().lower()][category] += 1
    labels, items = dict(Expense.CATEGORY_CHOICES), []
    for expense in rows.filter(category="other", transaction_date__gte=today - timedelta(days=60)).exclude(merchant="").order_by("-transaction_date", "-id")[:200]:
        counts = history.get(expense.merchant.strip().lower())
        if not counts:
            continue
        category, seen = max(sorted(counts.items()), key=lambda pair: pair[1])
        if seen >= 2 and seen * 4 >= sum(counts.values()) * 3:
            label = labels.get(category, category)
            items.append(_item(f"category:{expense.pk}:{category}", f"{expense.merchant} {_amount(expense.amount, expense.currency)} on {expense.transaction_date:%d %b} to {label}",
                f"You filed {seen} earlier {expense.merchant} spend(s) under {label}.", "/expenses/",
                {"type": "categorise", "expense_id": expense.pk, "category": category, "label": label}))
    return items


def budget_pace(user, today):
    from apps.budgets.services.budget_intelligence import budget_spent, current_budget_plan
    plan = current_budget_plan(user, today=today)
    if plan is None or not plan.inflation_adjusted or plan.inflation_adjusted <= 0:
        return []
    spent = budget_spent(plan, today=today) or Decimal("0")
    days = calendar.monthrange(today.year, today.month)[1]
    used, elapsed = spent / plan.inflation_adjusted, Decimal(today.day) / days
    if used < Decimal("0.9") and used <= elapsed + Decimal("0.1"):
        return []
    left, days_left = plan.inflation_adjusted - spent, days - today.day + 1
    per_day = (max(left, Decimal("0")) / days_left).quantize(Decimal("0.01"))
    currency = plan.currency or "INR"  # a plan without a recorded currency counts as legacy INR (FIN-15)
    return [_item(f"budget:{plan.pk}:{today.isoformat()}", f"Budget: {_amount(spent, currency)} of {_amount(plan.inflation_adjusted, currency)} spent ({used * 100:.0f}%)",
        f"{today.day} of {days} days have gone ({elapsed * 100:.0f}%). "
        + (f"About {_amount(per_day, currency)} a day keeps you inside it." if left > 0 else f"You are {_amount(-left, currency)} over."), "/budgets/")]


def goal_check(user, today):
    from apps.budgets.models import SavingsGoal
    from apps.budgets.money import goal_progress
    items = []
    for goal in SavingsGoal.objects.filter(user=user).order_by("target_date", "id"):
        progress = goal_progress(goal.target_amount, goal.saved_amount, goal.target_date, today)
        if progress["status"] == "overdue":
            items.append(_item(f"goal:{goal.pk}:overdue", f"{goal.name}: target date {goal.target_date:%d %b %Y} has passed",
                f"{_amount(progress['remaining'], goal.currency)} still to save ({progress['percent']}% done). Set a new date or record what you saved.", "/budgets/"))
        elif progress["status"] == "open" and progress["months_left"] and progress["months_left"] <= 3:
            items.append(_item(f"goal:{goal.pk}:{progress['remaining']}", f"{goal.name}: {_amount(progress['monthly_needed'], goal.currency)} a month to finish",
                f"{_amount(progress['remaining'], goal.currency)} left with {progress['months_left']} month(s) to go.", "/budgets/"))
    return items


def recurring_charges(user, today):
    """Each merchant's debits of the last 120 days, oldest first, by (merchant, currency). Rent, utilities, loan EMIs and
    card payments recur too, but nobody forgets them, so they are left out."""
    from apps.expenses.models import Expense
    charges = defaultdict(list)
    for row in (Expense.objects.filter(user=user, direction="debit", transaction_date__gte=today - timedelta(days=120))
                .exclude(merchant="").exclude(classification__in=("transfer", "investment", "loan"))
                .exclude(category__in=("rent", "utilities", "loan", "credit_card", "investment", "transfer")).order_by("transaction_date", "id")
                .values("id", "merchant", "currency", "amount", "transaction_date")):
        charges[(row["merchant"].strip().lower(), row["currency"])].append(row)
    return charges


def steady_charges(user, today):
    """The same merchant charged in three or more different months of the last 120 days, at a steady amount: (merchant, currency, last charge, months)."""
    for (name, currency), rows in sorted(recurring_charges(user, today).items(), key=lambda pair: (pair[0][0], pair[0][1] or "")):
        months = {(row["transaction_date"].year, row["transaction_date"].month) for row in rows}
        amounts = [row["amount"] for row in rows]
        if len(months) >= 3 and max(amounts) <= min(amounts) * Decimal("1.1"):
            yield name, currency, rows[-1], len(months)


def subscriptions(user, today):
    return [_item(f"subscription:{name}:{currency or 'none'}", f"{last['merchant']}: about {_amount(last['amount'], currency)} every month",
                  f"Charged in {months} different months since {today - timedelta(days=120):%d %b}, last on {last['transaction_date']:%d %b}. "
                  "Still using it? Cancel with the provider if not; ALFRED never cancels for you.", "/expenses/")
            for name, currency, last, months in steady_charges(user, today)]


def duplicates(user, today):
    """Two or more entries with the same account, day, amount, direction and merchant in the last 60 days."""
    from django.db.models import Count
    from apps.expenses.models import Expense
    groups = (Expense.objects.filter(user=user, transaction_date__gte=today - timedelta(days=60)).exclude(merchant="")
              .values("bank_account", "transaction_date", "amount", "direction", "merchant", "currency")
              .annotate(rows=Count("id"), references=Count("external_reference", distinct=True)).filter(rows__gt=1)
              .order_by("-transaction_date", "merchant"))
    # As many distinct bank references as entries means separate payments; an empty reference counts as one value.
    return [_item(f"duplicate:{g['bank_account']}:{g['transaction_date'].isoformat()}:{g['amount']}:{g['merchant'].strip().lower()}",
                  f"{g['rows']} x {_amount(g['amount'], g['currency'])} at {g['merchant']} on {g['transaction_date']:%d %b}",
                  "Same account, day, amount and merchant. If it was charged once, delete the extra entry on Expenses.", "/expenses/")
            for g in groups if g["references"] < g["rows"]]


def statements_due(user, today):
    from apps.expenses.models import BankAccount, Expense
    items = []
    for account in BankAccount.objects.filter(user=user, is_active=True).order_by("id"):
        last = (Expense.objects.filter(user=user, bank_account=account, statement_upload__isnull=False)
                .order_by("-transaction_date").values_list("transaction_date", flat=True).first())
        if last and last < today - timedelta(days=35):
            items.append(_item(f"statement:{account.pk}:{last.isoformat()}", f"Upload a new statement for {account.display_name}",
                f"The latest imported entry is from {last:%d %b %Y}; balances and reviews after that are estimates.", "/expenses/"))
        gaps = _missing_months(user, account) if last else []
        if gaps:
            names = ", ".join(f"{month:%b %Y}" for month in gaps[:6]) + (f" and {len(gaps) - 6} more" if len(gaps) > 6 else "")
            items.append(_item(f"statement-gap:{account.pk}:{gaps[0].isoformat()}:{len(gaps)}", f"No statement for {names}: {account.display_name}",
                "Spending and averages leave these months out until you upload their statement.", "/documents/"))
    return items


def _missing_months(user, account):
    """Whole months between the first and last imported entry that no entry and no statement period covers."""
    from apps.expenses.models import Expense, StatementUpload
    months = set(Expense.objects.filter(user=user, bank_account=account, statement_upload__isnull=False).dates("transaction_date", "month"))
    first, last = min(months), max(months)
    following = lambda month: (month + timedelta(days=32)).replace(day=1)
    for start, end in StatementUpload.objects.filter(user=user, bank_account=account, imported_count__gt=0, statement_start__isnull=False,
                                                     statement_end__isnull=False).values_list("statement_start", "statement_end"):
        month = max(start.replace(day=1), first)
        while month <= min(end, last):
            months.add(month)
            month = following(month)
    gaps, month = [], first
    while month < last:
        if month not in months:
            gaps.append(month)
        month = following(month)
    return gaps

# The seven checks below only read and report (owner request 2026-11-15). None carries an action: a correction,
# posting, upload, restart or deletion always stays with the owner.
DIAGNOSTICS = "/settings/diagnostics/"
BACKUP_MAX_AGE_DAYS, OLD_UPLOAD_DAYS, LOW_DISK_BYTES = 7, 90, 5 * 1024 ** 3


def reconciliation(user, today):
    from apps.expenses.models import BankAccount
    from apps.expenses.services.balance_roll_forward import balance_roll_forward
    from apps.investments.models import Investment
    from apps.investments.money import investment_money
    from apps.loans.models import Loan
    from apps.loans.services.home_question import home_question
    items = []
    loans = list(Loan.objects.filter(user=user, loan_type="home"))
    for loan in loans:
        if question := home_question(loan, loans):
            items.append(_item(f"home:{loan.pk}", f"{loan.lender or 'Home loan'}: a question about this home", question["text"], "/loans/"))
    for account in BankAccount.objects.filter(user=user, is_active=True).order_by("id"):
        roll = balance_roll_forward(account)
        if roll["status"] == "estimated" and roll["estimated_balance"] != roll["anchor_balance"]:
            items.append(_item(f"balance:{account.pk}", f"{account.display_name}: the balance may be out of date",
                f"The statement to {roll['anchor_date']} closed at {_amount(roll['anchor_balance'], account.currency)}. "
                f"{roll['entries']} later entries bring it to about {_amount(roll['estimated_balance'], account.currency)}. "
                "Import a newer statement or correct the balance yourself; ALFRED changes no balance.", "/expenses/"))
    for holding in Investment.objects.filter(user=user, units__isnull=False, nav__isnull=False).order_by("asset_name", "id"):
        try:
            expected = investment_money(holding.units * holding.nav)
        except ValueError:
            continue
        if expected != investment_money(holding.current_value):
            items.append(_item(f"holding:{holding.pk}", f"{holding.asset_name}: value does not match units x price",
                f"Units x price gives {_amount(expected, holding.currency)}, but the saved value is "
                f"{_amount(investment_money(holding.current_value), holding.currency)}. Open the holding and correct it yourself.",
                "/investments/"))
    return items


def document_inbox(user, today):
    from alfred_ai.services.data_sources import data_sources_snapshot
    items = []
    for source in data_sources_snapshot(user)["sources"]:
        imports = source.get("imports") or {}
        page = (source["reviews"][0]["url"] if source["reviews"] else source["links"][-1][1])
        if imports.get("awaiting_review"):
            items.append(_item(f"review:{source['label']}", f"{imports['awaiting_review']} {source['label']} upload(s) wait for your review",
                "Nothing from these files is posted to your records until you check and confirm it.", page))
        if imports.get("failed"):
            items.append(_item(f"failed:{source['label']}", f"{imports['failed']} {source['label']} upload(s) could not be read",
                "Open the upload to see why, then upload a clearer copy or enter the record yourself.", source["links"][-1][1]))
    return items


def backup_guardian(user, today):
    from datetime import datetime, timezone as zones
    from pathlib import Path
    from django.conf import settings
    from django.utils import timezone
    from alfred_ai.services import auto_backup
    from alfred_ai.services.online_services import can_manage
    if not can_manage(user):
        return []
    page = "/settings/#settingsBackupKey"
    try:  # the nightly backup writes its last good run here, after it was read back and checked
        newest = datetime.strptime(auto_backup.status().get("last_ok") or "", "%Y-%m-%d %H:%M UTC").replace(tzinfo=zones.utc).timestamp()
    except (TypeError, ValueError):
        newest = None
    unreadable = False
    if settings.ALFRED_BACKUP_DIR:
        try:
            folder = Path(settings.ALFRED_BACKUP_DIR)
            for path in [*folder.glob("backup.json"), *folder.glob("*/backup.json")]:
                # shortcut: "complete" in backup.json is the proof used, as written by scripts/release_recovery.py; other backup tools need their own check
                if path.stat().st_size <= 65536 and json.loads(path.read_text(encoding="utf-8")).get("complete") is True:
                    newest = max(newest or 0, path.stat().st_mtime)
        except (OSError, ValueError, AttributeError):
            unreadable = True
    made = newest and timezone.localdate(datetime.fromtimestamp(newest, zones.utc))
    if made and (today - made).days <= BACKUP_MAX_AGE_DAYS:
        return []
    if unreadable:
        return [_item("backup:unreadable", "The backup folder could not be read", "Check that the folder in ALFRED_BACKUP_DIR exists and opens.", DIAGNOSTICS)]
    if not made:
        return [_item("backup:none", "No finished backup found", "Open Settings, Backup key, and turn on the nightly encrypted backup, "
            "or make a backup yourself and keep its key with it.", page)]
    return [_item(f"backup:old:{made.isoformat()}", f"Your last complete backup is from {made.isoformat()}",
        f"That is more than {BACKUP_MAX_AGE_DAYS} days ago. Open Settings, Backup key, to check the nightly backup, or make a new backup yourself.", page)]


def evidence_check(user, today):
    from alfred_ai.services.data_sources import data_sources_snapshot
    from apps.investments.models import Investment
    from apps.investments.services.fund_prices import nav_state
    items = []
    for holding in Investment.objects.filter(user=user).exclude(amfi_scheme_code="").order_by("asset_name", "id"):
        state = nav_state(holding)
        if state == "stale":
            items.append(_item(f"nav:{holding.pk}:{holding.nav_date}", f"{holding.asset_name}: the price is out of date",
                f"The last AMFI price is from {holding.nav_date}, and the value shown still uses it. ALFRED updates it when AMFI "
                "publishes a fresh price and never replaces a figure you reviewed.", "/investments/"))
        elif state == "waiting":
            items.append(_item(f"nav:{holding.pk}:none", f"{holding.asset_name}: no AMFI price yet",
                "The value shown is the one you entered. It is not checked against AMFI until a fresh price arrives.", "/investments/"))
    for source in data_sources_snapshot(user)["sources"]:
        for review in source["reviews"]:
            if review["status"] == "Expired":
                items.append(_item(f"expired:{review['url']}", f"A {source['label']} import review has expired",
                    "Its extracted figures are no longer offered for posting. Upload the file again if you still need it.", review["url"]))
    return items


def app_health(user, today):
    import shutil
    from pathlib import Path
    from django.conf import settings
    from django.db import connection
    from django.db.models import Count
    from alfred_ai.services.native_readiness import native_readiness_snapshot
    from alfred_ai.services.online_services import can_manage
    if not can_manage(user):
        return []
    items = []
    if getattr(settings, "ALFRED_NATIVE_RUNTIME", False):  # heartbeats exist only under the native launcher
        for check in native_readiness_snapshot()["blocked_checks"]:
            items.append(_item(f"check:{check['key']}", f"{check['label']} needs attention", f"{check['detail']} {check['manual_task']}", DIAGNOSTICS))
    try:
        low = shutil.disk_usage(Path(str(connection.settings_dict["NAME"])).resolve().parent).free < LOW_DISK_BYTES
    except OSError:
        low = False
    if low:
        items.append(_item("disk", "Less than 5 GB is free on the drive that holds your data",
            "Free some space yourself. ALFRED deletes nothing to make room.", DIAGNOSTICS))
    errors = OperationalLog.objects.filter(user=user, severity="error", created_at__gte=timezone.now() - timedelta(hours=24))
    for row in errors.values("module").annotate(total=Count("pk")).order_by("-total", "module"):
        latest = errors.filter(module=row["module"]).order_by("-created_at", "-id").values_list("message", flat=True).first() or ""
        items.append(_item(f"errors:{row['module']}:{row['total']}", f"{row['total']} error(s) in {row['module']} in the last 24 hours",
            f"Latest: {latest[:160]} ALFRED does not restart, upgrade or repair anything by itself.", DIAGNOSTICS))
    return items


def privacy_housekeeping(user, today):
    from apps.career.models import CareerResume
    from apps.expenses.models import StatementUpload
    from apps.investments.models import InvestmentImportDocument
    from apps.loans.models import LoanImportDocument
    before = timezone.now() - timedelta(days=OLD_UPLOAD_DAYS)
    items = []
    for model, field, stamp, label in ((StatementUpload, "original_file", "uploaded_at", "bank statement"),
                                       (LoanImportDocument, "uploaded_file", "created_at", "loan document"),
                                       (InvestmentImportDocument, "uploaded_file", "updated_at", "investment statement"),
                                       (CareerResume, "uploaded_file", "updated_at", "resume")):
        count = model.objects.filter(user=user, parser_status="parsed", **{f"{stamp}__lt": before}).exclude(**{field: ""}).count()
        if count:
            items.append(_item(f"old:{label}:{count}", f"{count} {label} file(s) older than {OLD_UPLOAD_DAYS} days are still stored",
                "Their records are already saved. If you no longer need the original files, delete them yourself in Documents. "
                "ALFRED never deletes a file or changes how long files are kept.", "/documents/"))
    return items


DAILY_FIRST = ("bills_due", "app_health", "backup_guardian", "reconciliation", "document_inbox")


def daily_review(user, today):
    """The first item of the three most pressing open reviews; it adds no check of its own."""
    lists = {}
    for proposal in pending(user):
        lists.setdefault(proposal["bot"], proposal)  # newest pending list per bot
    lists.pop("daily_review", None)
    order = sorted(lists, key=lambda bot: (DAILY_FIRST.index(bot) if bot in DAILY_FIRST else len(DAILY_FIRST), list(BOTS).index(bot)))
    return [_first_of(bot, lists[bot]["items"]) for bot in order[:3]]


def _first_of(bot, items):
    first, more = items[0], len(items) - 1
    return _item(f"{bot}:{first['id']}", f"{BOTS[bot][0]}: {first['title']}",
                 first["detail"] + (f" ({more} more in that review.)" if more else ""), first["url"])


def research_desk(user, today):
    from apps.investments.services.research_desk import notices
    return notices(user, today)


def research_watch(user, today):
    from apps.investments.services.research_searches import review_recent
    return review_recent(user, today)


def value_alerts(user, today):
    from apps.investments.services.value_alerts import crossed
    items = []
    for alert in crossed(user):
        limit = Decimal(alert["below"] if alert["status"] == "below" else alert["above"])
        priced = f" (fund price of {alert['nav_date']})" if alert["nav_date"] else " (the value you recorded)"
        items.append(_item(f"value:{alert['id']}:{alert['status']}:{alert['value']}", f"{alert['name']}: {alert['status']} your limit",
            f"Now {_amount(Decimal(alert['value']), alert['currency'])}{priced}, {alert['status']} your limit of "
            f"{_amount(limit, alert['currency'])}. Not a trading signal; ALFRED never buys or sells.", "/investments/#investmentValueAlerts"))
    return items


def chat_reminders(user, today):
    from .chat_reminders import due_items
    return due_items(user, today)


def household(user, today):
    from . import home_lists, household, kitchen, price_watch, outages, consumer, card_rewards, tax_filing
    return household.due_items(user, today) + kitchen.due_items(user, today) + home_lists.due_items(user, today) + price_watch.due_items(user, today) + outages.due_items(user, today) + consumer.due_items(user, today) + tax_filing.due_items(user, today) + card_rewards.due_items(user, today)


def market_watches(user, today):
    from .chat_reminders import watch_items
    return watch_items(user, today)


BOTS = {
    "chat_reminders": ("Your reminders", 1, chat_reminders, "Reminders you asked for in chat, on their day."),
    "market_watches": ("Index watches", 1, market_watches, "NIFTY 50 or Sensex levels you asked to hear about once; Yahoo daily close."),
    "research_watch": ("Stock research", 1, research_watch, "Refresh up to three recent stock searches daily; never trade."),
    "research_desk": ("Research desk", 1, research_desk, "New or changed buy, keep or sell calls from the daily research; never trades."),
    "money_review": ("Weekly money review", 7, money_review, "Last 7 days of spending against the week before."),
    "bills_due": ("Bills and EMIs due", 1, bills_due, "Loan instalments, card payments and saved bills due in the next 7 days, and those already late."),
    "fund_review": ("Fund review", 1, fund_review, "Owned funds that dropped from their recent high (AMFI prices)."),
    "value_alerts": ("Value alerts", 1, value_alerts, "Holdings whose value went below or above the limits you set."),
    "fx_rates": ("Exchange rates", 1, fx_rates, "Daily ECB reference rates, kept by date so other currencies show at the right day's rate; sends no personal data."),
    "paperwork": ("Documents and service", 1, paperwork, "Vehicle papers expiring and bike service due."),
    "household": ("Household", 1, household, "Warranties, papers, policies, subscriptions and memberships about to end or renew, money due back, food running low or near its date, prices you recorded that reach your target, planned power and water cuts, complaint dates, card points about to expire, the day to file your income tax return, and what falls due in your home lists."),
    "career_follow_ups": ("Career follow-ups", 1, career_follow_ups, "Applications where a follow-up is due, and saved jobs that close within a week."),
    "new_jobs": ("New jobs", 1, new_jobs, "New openings at the companies you watch, and in the job search you asked to repeat."),
    "travel_prep": ("Travel preparation", 1, travel_prep, "Next steps for trips in the coming weeks."),
    "categorise": ("Auto-categorise", 1, categorise, "Files Other spends under the category you always use for that merchant."),
    "budget_pace": ("Budget pace", 1, budget_pace, "Warns when this month's spending runs ahead of your budget."),
    "goal_check": ("Savings goals", 7, goal_check, "Goals past their date or due within three months."),
    "subscriptions": ("Subscriptions", 7, subscriptions, "Steady monthly charges you may have forgotten."),
    "duplicates": ("Possible duplicates", 1, duplicates, "Entries that look recorded twice."),
    "statements_due": ("Statements due", 7, statements_due, "Accounts without a statement for over 35 days."),
    "reconciliation": ("Reconciliation checker", 1, reconciliation, "Balances and holdings that no longer match their own records."),
    "document_inbox": ("Document inbox", 1, document_inbox, "Uploads waiting for your review or that could not be read."),
    "backup_guardian": ("Backup guardian", 1, backup_guardian, "Warns when your last complete backup is over a week old."),
    "evidence_check": ("Evidence checker", 1, evidence_check, "Fund prices that are out of date and import reviews that expired."),
    "app_health": ("App health", 1, app_health, "Stopped background work, low disk space and recent errors."),
    "privacy_housekeeping": ("Privacy housekeeping", 7, privacy_housekeeping, "Original files kept longer than 90 days."),
    "daily_review": ("Daily review", 1, daily_review, "The three most pressing items from the other bots."),  # keep last: it reads the others
}
# Ideas ALFRED has by itself. "Only answer me" in Settings stops these; the person's own reminders, dates, watches and limits, and the
# app's health and backup warnings, still come.
ADVICE = {"research_watch", "research_desk", "money_review", "fund_review", "travel_prep", "categorise", "budget_pace", "goal_check",
          "subscriptions", "duplicates", "statements_due", "daily_review"}
DAY_COUNTS = {"budget_pace", "subscriptions", "career_follow_ups", "daily_review"}  # their details count days, which is no new fact


LATER = timedelta(days=7)


def catalog():
    return [{"name": name, "label": label, "every_days": days, "description": text} for name, (label, days, _, text) in BOTS.items()]


def _fingerprint(user, bot, items):
    encoded = json.dumps([user.pk, bot, items], cls=DjangoJSONEncoder, sort_keys=True, separators=(",", ":"))
    return salted_hmac("alfred.task-bot.v1", encoded, algorithm="sha256").hexdigest()


def _records(user):
    return OperationalLog.objects.filter(user=user, module="assistant", scope=SCOPE)


def _level(user):
    return preferences.known(user).get("suggestions")


def _key(item):
    return re.sub(r"(budget:\d+):[\d-]+$", r"\1", item["id"])  # the budget check's id carries the day


def _fact(user, bot, item):
    """What an answered item is about, as a keyed hash because the log keeps no vault text: it returns once its own facts
    change and not on the next day."""
    key = _key(item)
    return _fingerprint(user, bot, [key] if bot == "chat_reminders" else [key, item["title"]] if bot in DAY_COUNTS else [key, item["title"], item["detail"]])


def _answered(user, bot):
    """(facts, ids) of what the person dismissed or marked as reviewed. A row from before facts were kept counts by its own
    words where the log still has them, and by id alone where it does not."""
    facts, ids = set(), set()
    for record in _records(user).filter(event_type__in=(CONFIRMED, DISMISSED), payload__bot=bot):
        kept, reviewed = record.payload.get("facts"), record.payload.get("reviewed") or []
        mine = lambda key: record.event_type == DISMISSED or key in reviewed
        if isinstance(kept, dict):
            facts.update(fact for key, fact in kept.items() if mine(key))
            continue
        items = record.payload.get("items")
        for item in items if isinstance(items, list) else []:
            if isinstance(item, dict) and isinstance(item.get("id"), str) and mine(item["id"]):
                facts.add(_fact(user, bot, item)) if "title" in item and "detail" in item else ids.add(_key(item))
    return facts, ids


def _items(user, bot, today, whole=True):
    """The bot's list now. `whole` keeps what the person already dismissed or marked as reviewed: they asked for the check themselves."""
    if bot not in BOTS:
        raise ActionError("Choose one of ALFRED's bots.")
    items = BOTS[bot][2](user, today)
    if items and not whole:
        facts, ids = _answered(user, bot)
        items = [item for item in items if _fact(user, bot, item) not in facts and _key(item) not in ids]
    items = items[:ITEM_LIMIT]
    if any(item.get("action") for item in items) and _level(user) in ("answers", "suggestions"):
        items = [{**item, "action": None} for item in items]  # the person wants ideas at most, not prepared steps
    return items


# These lists hold text from the encrypted vault, and this log is not encrypted: it keeps such an item's id, link and
# fingerprint only, and the words are read from the vault each time they are shown.
VAULT_BOTS = ("household", "chat_reminders", "bills_due", "daily_review")


def _from_vault(bot, key):
    if bot == "daily_review":
        bot, _, key = key.partition(":")
    return bot in ("household", "chat_reminders") or (bot == "bills_due" and key.startswith("bill:"))


def _stored(bot, items):
    return [{name: item.get(name) for name in ("id", "url", "action")} if _from_vault(bot, item["id"]) else item for item in items]


def _shown(user, bot, items, day):
    """The stored items with their words. One removed from the vault since, or a vault that cannot be opened, shows nothing."""
    live = {}
    for source in {item["id"].partition(":")[0] if bot == "daily_review" else bot for item in items if "title" not in item}:
        try:
            found = BOTS[source][2](user, day)
        except (RuntimeError, OSError, sqlite3.Error):
            logger.warning("Private review text could not be read for %s", source)
            continue
        live.update({item["id"]: item for item in ([_first_of(source, [item]) for item in found] if bot == "daily_review" else found)})
    return [item if "title" in item else live[item["id"]] for item in items if "title" in item or item["id"] in live]


def _strip_stored_text():
    """Rows written before the log stopped keeping vault text, for every account. An entry without an id cannot be looked up, so it goes."""
    for record in OperationalLog.objects.filter(module="assistant", scope=SCOPE, payload__bot__in=VAULT_BOTS, payload__read_live__isnull=True):
        try:
            items = [item for item in record.payload.get("items") or [] if isinstance(item, dict) and isinstance(item.get("id"), str)]
            record.payload = {**record.payload, "items": _stored(record.payload["bot"], items), "read_live": True}
            record.save(update_fields=["payload"])
        except Exception as error:  # one odd old row must not stop everyone's checks
            logger.warning("An old review row could not be cleaned (%s)", type(error).__name__)


def _public(record):
    payload = record.payload
    _, every, _, about = BOTS[payload["bot"]]
    why = f"{'You ran this check' if payload.get('trigger') == 'request' else 'Daily check' if every == 1 else 'Weekly check'}: {about}"
    return {"proposal_id": payload["proposal_id"], "bot": payload["bot"], "label": BOTS[payload["bot"]][0],
            "state": payload["state"], "created_at": record.created_at.isoformat(), "for_date": payload["for_date"],
            "fingerprint": payload["fingerprint"], "why": why,
            "items": _shown(record.user, payload["bot"], payload["items"], date.fromisoformat(payload["for_date"]))}


def run(user, bot, today=None, *, trigger="request"):
    """Prepare or refresh the bot's proposal. Returns it, or None when nothing is due."""
    today = today or timezone.localdate()
    if bot == "new_jobs":
        from apps.career.services import job_watch
        job_watch.refresh(user, today, seconds=120 if trigger == "schedule" else 45)
    # A list the person asked for stays whole while it waits; the timer alone leaves out what they answered.
    whole = trigger == "request" or _records(user).filter(event_type=PENDING, payload__bot=bot, payload__whole=True).exists()
    items = _items(user, bot, today, whole)
    if bot in TOLD_ONCE and not items:
        return None  # a cooldown or outage must not remove an unread successful review
    if bot == "market_watches":  # each watch tells once, so an unread notice stays beside a new one
        unread = _records(user).filter(event_type=PENDING, payload__bot=bot).order_by("-created_at").first()
        kept = [item for item in unread.payload["items"] if item["id"] not in {new["id"] for new in items}] if unread else []
        items = (items + kept)[:ITEM_LIMIT]
    return _save_proposal(user, bot, today, trigger, items, whole)


@transaction.atomic
def _save_proposal(user, bot, today, trigger, items, whole):
    get_user_model().objects.select_for_update().get(pk=user.pk)
    fingerprint = _fingerprint(user, bot, items)
    pending = _records(user).select_for_update().filter(event_type=PENDING, payload__bot=bot)
    same = next((record for record in pending if record.payload["fingerprint"] == fingerprint), None)
    facts = {item["id"]: _fact(user, bot, item) for item in items}
    # A review put off for later stays away while the timer finds nothing new in it; asking for the check shows it at once.
    later = max((record.payload["later_until"] for record in pending if _put_off(record, today)
                 and set(facts.values()) <= set((record.payload.get("facts") or {}).values())), default=None) if trigger == "schedule" else None
    for record in pending:
        if record is not same:
            record.event_type, record.payload = SUPERSEDED, {**record.payload, "state": "superseded"}
            record.save(update_fields=["event_type", "payload"])
    if same:
        if trigger != "schedule" and same.payload.pop("later_until", None):
            same.save(update_fields=["payload"])
        return _public(same)
    if not items:
        return None
    if trigger == "schedule" and _records(user).filter(payload__bot=bot, payload__fingerprint=fingerprint, event_type__in=(CONFIRMED, DISMISSED)).exists():
        return None  # the owner already confirmed or dismissed this exact list; it returns only when something changes
    record = operational_logging_service.log(user=user, module="assistant", category="background" if trigger == "schedule" else "api",
        scope=SCOPE, event_type=PENDING, message=f"{BOTS[bot][0]} prepared a review; nothing changes until the owner confirms.",
        payload=dict(proposal_id=uuid4().hex, bot=bot, state="pending", for_date=today.isoformat(), trigger=trigger,
                     fingerprint=fingerprint, items=_stored(bot, items), whole=whole, facts=facts,
                     **({"later_until": later} if later else {}), **({"read_live": True} if bot in VAULT_BOTS else {})))
    return _public(record)


def _put_off(record, today):
    return record.payload.get("later_until", "") > today.isoformat()


def suggestion(user, bots, today):
    """The first open item of these checks, leaving out what the person answered or put off. Nothing when they want answers only."""
    if _level(user) == "answers":
        return None
    for bot in bots:
        away = {fact for record in _records(user).filter(event_type=PENDING, payload__bot=bot) if _put_off(record, today)
                for fact in (record.payload.get("facts") or {}).values()}
        for item in _items(user, bot, today, whole=False):
            if _fact(user, bot, item) not in away:
                return item
    return None


def pending(user):
    records = [record for record in _records(user).filter(event_type=PENDING).select_related("user").order_by("-created_at", "-id")[:50]
               if record.payload.get("bot") in BOTS]
    unasked = lambda record: record.payload["bot"] in ADVICE and record.payload.get("trigger") == "schedule"
    if any(map(unasked, records)) and _level(user) == "answers":  # an idea from before they said so
        records = [record for record in records if not unasked(record)]
    today = timezone.localdate()
    away = {record.payload["bot"] for record in records if _put_off(record, today)}
    found = [_public(record) for record in records if not _put_off(record, today)]
    for proposal in found:
        if proposal["bot"] == "daily_review":  # it repeats the others' first items
            proposal["items"] = [item for item in proposal["items"] if item["id"].partition(":")[0] not in away]
    return [proposal for proposal in found if proposal["items"]]


def _pending_record(user, identity):
    if not isinstance(identity, str) or len(identity) != 32:
        raise ActionError("Choose a proposal from the list.")
    record = _records(user).select_for_update().filter(payload__proposal_id=identity).first()
    if record is None:
        raise ActionError("This proposal is unavailable. Run the bot again.")
    if record.event_type != PENDING:
        raise ActionConflict(f"This proposal was already {record.payload['state']}. Run the bot again.")
    return record


def _categorise(user, action):
    from types import SimpleNamespace
    from apps.expenses.models import Expense
    from apps.expenses.serializers import ExpenseSerializer
    expense = Expense.objects.select_for_update().filter(user=user, pk=action["expense_id"], category="other").first()
    if expense is None:
        raise ActionConflict("That spend was changed or removed. Run the bot again.")
    # The same validated path as editing the spend on Expenses; only the category changes.
    serializer = ExpenseSerializer(expense, data={"category": action["category"]}, partial=True, context={"request": SimpleNamespace(user=user)})
    serializer.is_valid(raise_exception=True)
    serializer.save()
    return f"{expense.merchant} filed under {action['label']}."


def _apply(user, action):
    if action["type"] == "categorise":
        return _categorise(user, action)
    from apps.mobility.models import TravelPlanningSession
    from apps.mobility.services.travel import reminders
    from apps.mobility.services.travel_research import queue_research
    session = TravelPlanningSession.objects.filter(user=user, plan_id=action["plan_id"]).first()
    if session is None:
        raise ActionConflict("That trip is no longer saved. Run the bot again.")
    if action["type"] == "recheck":
        queue_research(session, recheck=True)
        return "Weather and route recheck started."
    revision = reminders.reminder_payload(session)["revision"]
    if action["enable"]:
        reminders.update_reminders(session, dict(action="reminders", operation="consent", request_id=str(uuid4()),
                                                 reminder_revision=revision, enabled=True))
        revision += 1
    reminders.update_reminders(session, dict(action="reminders", operation="create", request_id=str(uuid4()), reminder_revision=revision,
                                             reminder_id=str(uuid4()), label=action["label"], zone=action["zone"], local_time=action["local_time"]))
    return "Reminder added."


@transaction.atomic
def confirm(user, identity, item_ids, fingerprint, today=None):
    """Apply the chosen items of a reviewed proposal once, if nothing it depends on changed since."""
    record = _pending_record(user, identity)
    payload = record.payload
    if not isinstance(item_ids, list) or not all(isinstance(key, str) for key in item_ids) or len(item_ids) > ITEM_LIMIT:
        raise ActionError("Choose items from this proposal.")
    if not isinstance(fingerprint, str) or not constant_time_compare(fingerprint, payload["fingerprint"]):
        raise ActionError("The reviewed proposal was changed. Run the bot again.")
    items = {item["id"]: item for item in payload["items"]}
    if set(item_ids) - set(items):
        raise ActionError("Choose items from this proposal.")
    # These notices show an already completed check. Acknowledgment must not run another check.
    stock_notice = payload["bot"] in TOLD_ONCE and all(not item.get("action") for item in items.values())
    if not stock_notice and _fingerprint(user, payload["bot"], _items(user, payload["bot"], today or timezone.localdate(), payload.get("whole", True))) != payload["fingerprint"]:
        raise ActionConflict("Your records changed after this review. Run the bot again for a fresh one.")
    results = []
    for key in item_ids:
        if items[key].get("action"):
            results.append({"id": key, "result": _apply(user, items[key]["action"])})
    payload.update(state="confirmed", confirmed_at=timezone.now().isoformat(), applied=results, reviewed=item_ids)
    record.event_type, record.payload = CONFIRMED, payload
    record.message = f"Owner confirmed {BOTS[payload['bot']][0]}; {len(results)} action(s) applied once."
    record.save(update_fields=["event_type", "payload", "message"])
    if results:
        from .activity_log import after_commit
        after_commit(user, " ".join(r["result"] for r in results), "you confirmed")
    return {"message": (" ".join(r["result"] for r in results) or "Marked as reviewed. Nothing else changed."), "applied": results}


@transaction.atomic
def dismiss(user, identity):
    record = _pending_record(user, identity)
    record.event_type, record.payload = DISMISSED, {**record.payload, "state": "dismissed"}
    record.save(update_fields=["event_type", "payload"])
    return {"message": "Dismissed. Nothing was changed."}


@transaction.atomic
def later(user, identity, today=None):
    """Put a waiting review off for a week. It comes back by itself, or sooner when there is something new in it."""
    record = _pending_record(user, identity)
    until = (today or timezone.localdate()) + LATER
    record.payload = {**record.payload, "later_until": until.isoformat()}
    record.save(update_fields=["payload"])
    return {"message": f"Put off until {until.day} {until:%B}. It comes back sooner if there is something new in it."}


# Daily bots that read only this PC's records refresh every hour, so a new spend or statement shows up the same
# day; an unchanged review keeps its fingerprint and is reused, never duplicated. Bots that go online (AMFI, stock
# research, ECB rates) stay once a day, and the weekly bots stay weekly.
TOLD_ONCE = ("research_watch", "market_watches")  # a second run no longer finds what the first one told
NETWORK_BOTS = {"fund_review", "research_watch", "fx_rates", "market_watches", "new_jobs"}


@transaction.atomic
def _claim_network_schedule(user, bot, today):
    get_user_model().objects.select_for_update().get(pk=user.pk)
    date_key = today.isoformat()
    if _records(user).filter(
        Q(payload__for_date=date_key) | Q(created_at__gt=timezone.now()-timedelta(hours=20)),
        payload__bot=bot, payload__trigger="schedule",
    ).exists():
        return False
    operational_logging_service.log(
        user=user, module="assistant", category="background", scope=SCOPE,
        event_type=SCHEDULE_ATTEMPT, message="Scheduled online review started.",
        payload={"bot": bot, "trigger": "schedule", "for_date": date_key},
    )
    return True


def run_scheduled(today=None):
    """Hourly Huey job: save today's net worth and refresh every bot that is due for each active account; one failure never stops the rest."""
    from apps.expenses.services import net_worth_history
    today = today or timezone.localdate()
    ran = failed = 0
    _strip_stored_text()
    for user in get_user_model().objects.filter(is_active=True).order_by("id"):
        try:
            net_worth_history.record(user, today)
        except Exception as error:
            failed += 1
            logger.warning("Net worth was not saved for one account (%s)", type(error).__name__)
        answers_only = _level(user) == "answers"
        for bot, (_, every, _, _) in BOTS.items():
            if answers_only and bot in ADVICE:
                continue
            try:
                if bot in NETWORK_BOTS:
                    if not _claim_network_schedule(user, bot, today):
                        continue
                elif every > 1:
                    last = _records(user).filter(payload__bot=bot, payload__trigger="schedule").order_by("-created_at").first()
                    if last and last.payload.get("for_date", "") > (today - timedelta(days=every)).isoformat():
                        continue
                with personal_keys.acting_for(user):  # weather and maps bots use this person's own keys, if saved
                    run(user, bot, today, trigger="schedule")
                ran += 1
            except Exception as error:
                failed += 1
                logger.warning("Task bot %s failed for one account (%s)", bot, type(error).__name__)
    return {"status": "completed", "processed": ran, "failed": failed}
