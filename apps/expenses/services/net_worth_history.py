"""Net worth, saved once a day. The figures are Money overview's own (build_financial_intelligence); nothing is worked out again.

Only today's row is ever written, by the background worker: earlier days are neither invented nor corrected, and opening a page writes nothing.
"""
import logging
from decimal import Decimal

from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.utils import timezone

from ..models import BankAccount, NetWorthDay
from .balance_roll_forward import balance_check
from .financial_intelligence import _normalize_account_number, build_financial_intelligence

logger = logging.getLogger(__name__)


def _missing(user, data):
    """What the figures leave out, as (what you own, what you owe): plain sentences with counts only."""
    from alfred_ai.services.home_money import uncounted_loans
    from apps.investments.models import Investment
    sheet = data["balance_sheet"]
    accounts = BankAccount.objects.filter(user=user, is_active=True)
    holdings = list(Investment.objects.filter(user=user).in_rupee_totals())
    numbers = {_normalize_account_number(item.account_number) for item in holdings} - {""}
    unsure = [row for row in accounts.in_rupee_totals() if (row.current_balance is None or balance_check(row))
              and not (row.account_type == "investment" and _normalize_account_number(row.account_number) in numbers)]  # its holdings carry the value
    cards = sum(row.account_type == "credit" for row in unsure)
    cards_abroad = accounts.in_other_currencies().filter(account_type="credit").count()
    vehicles = [row["valuation_status"] for row in sheet["vehicle_positions"]]
    abroad = "other_currency_not_converted"
    say = lambda count, one, many, rest: [f"{count} {one if count == 1 else many} {rest}"] if count else []
    owned = (say(len(unsure) - cards, "bank account", "bank accounts", "with no balance, or one that needs checking")
             + say(sum(not row.current_value and bool(row.invested_amount or not row.valued_on) for row in holdings), "holding", "holdings", "with no value")
             + say(sum(status not in ("user_estimate", abroad) for status in vehicles), "vehicle", "vehicles", "with no value")
             + say(sheet["excluded_other_currency_investments"] + sheet["excluded_other_currency_accounts"] - cards_abroad + vehicles.count(abroad),
                   "account, holding or vehicle", "accounts, holdings or vehicles", "in another currency"))
    owed = (say(cards, "credit card", "credit cards", "with no balance, or one that needs checking")
            + say(uncounted_loans(data), "running loan", "running loans", "not confirmed, or with a zero balance")
            + say(sheet["excluded_other_currency_loans"] + cards_abroad, "loan or card", "loans or cards", "in another currency"))
    return owned, owed


def record(user, today=None):
    """Save or refresh today's row; no row while nothing is recorded. A side of which nothing is known stays empty, never zero."""
    today = today or timezone.localdate()
    data = build_financial_intelligence(user)
    sheet, (no_owned, no_owed) = data["balance_sheet"], _missing(user, data)
    owned, owed = (Decimal(str(sheet[key])).quantize(Decimal("0.01")) for key in ("total_assets", "total_liabilities"))
    if not (owned or owed or no_owned or no_owed):
        NetWorthDay.objects.filter(user=user, day=today).delete()
        return
    figures = {"owned": owned or (None if no_owned else owned), "owed": owed or (None if no_owed else owed), "missing": no_owned + no_owed}
    if not NetWorthDay.objects.filter(user=user, day=today, **figures).exists():
        NetWorthDay.objects.update_or_create(user=user, day=today, defaults=figures)


def refresh_changed():
    """Today's row again for everyone whose records changed since the last look."""
    from alfred_ai.services.live_version import _key
    done = 0
    for user in get_user_model().objects.filter(is_active=True).order_by("id"):
        version, seen = cache.get(_key(user.id)), f"alfred:net-worth-seen:{user.id}"
        if version is None or version == cache.get(seen):
            continue
        try:
            record(user)
        except Exception as error:  # one person's failure never stops the rest; it is tried again next time
            logger.warning("Net worth was not saved for one account (%s)", type(error).__name__)
            continue
        cache.set(seen, version, timeout=None)
        done += 1
    return {"status": "completed", "processed": done}


def history(user):
    """Every saved day, oldest first, with the change since the first known day and since the one before the latest, in rupees."""
    money = lambda amount: None if amount is None else format(amount, ".2f")
    days = [{"day": row.day, "owned": row.owned, "owed": row.owed, "missing": row.missing,
             "net": None if row.owned is None or row.owed is None else row.owned - row.owed} for row in NetWorthDay.objects.filter(user=user)]
    known = [row for row in days if row["net"] is not None]
    changes = [{"since": known[index]["day"], "to": known[-1]["day"], "amount": money(known[-1]["net"] - known[index]["net"])}
               for index in ([0] if len(known) == 2 else [0, -2] if len(known) > 2 else [])]
    return {"days": [{**row, **{key: money(row[key]) for key in ("owned", "owed", "net")}} for row in days], "changes": changes}
