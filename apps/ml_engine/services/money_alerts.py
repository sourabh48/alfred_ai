"""APP2-012: money alerts sent by push. Each only reads records and suggests a question to ask in the chat; none changes
a record. A missing figure means no alert, never a guess."""
import re
from datetime import timedelta
from decimal import Decimal
from statistics import median

from alfred_ai.services.currency import counts_in_rupees, money_text

from . import bills

RECENT_DAYS, UNUSUAL_TIMES = 3, Decimal("3")
# A shortfall's id: its last due day, and its size in steps of a quarter. Two steps apart is always at least a quarter more.
WORSE, SHORTFALL = Decimal("1.25"), re.compile(r"shortfall:(\d{4}-\d\d-\d\d):(-?\d+)")
# The smallest spend worth an alert, about a thousand rupees in each FIN-15 currency; a fixed table, never an FX conversion.
UNUSUAL_FLOORS = {"INR": Decimal("1000"), "USD": Decimal("12"), "EUR": Decimal("10"), "GBP": Decimal("10")}


def _alert(key, title, body, ask):
    return {"id": key, "title": title, "body": body, "ask": ask}


def duplicates(user, today):
    """FIN-10's same account, day, amount and merchant check, for charges of the last few days only."""
    from .task_bots import duplicates as found
    since = (today - timedelta(days=RECENT_DAYS)).isoformat()
    return [_alert(item["id"], "Possible duplicate charge", f"{item['title']}. {item['detail']}",
                   f"Was {item['title']} charged twice?")
            for item in found(user, today) if item["id"].split(":")[2] >= since]


def unusual(user, today):
    """A recent spend over three times the usual (median) amount for its merchant, else its category, in the 90 days before."""
    from apps.expenses.models import Expense
    spend = Expense.objects.filter(user=user, direction="debit", classification="expense")
    before = spend.filter(transaction_date__range=(today - timedelta(days=90), today - timedelta(days=RECENT_DAYS)))
    from django.db.models import Q
    from alfred_ai.services.exchange_rates import home_currency
    home = UNUSUAL_FLOORS.get(home_currency(user)[0] or "INR", UNUSUAL_FLOORS["INR"])  # no currency is read as home currency
    big = (Q(currency="") | Q(currency__isnull=True)) & Q(amount__gte=home)
    for code, floor in UNUSUAL_FLOORS.items():
        big |= Q(currency=code, amount__gte=floor)
    alerts = []
    for row in spend.filter(big, transaction_date__gt=today - timedelta(days=RECENT_DAYS)).order_by("id"):
        for label, past in ((row.merchant, before.filter(merchant__iexact=row.merchant.strip()) if row.merchant.strip() else None),
                            (row.get_category_display(), before.filter(category=row.category))):
            amounts = list(past.filter(currency=row.currency).values_list("amount", flat=True)) if past is not None else []
            if len(amounts) >= 3 and row.amount > median(amounts) * UNUSUAL_TIMES:
                usual = money_text(median(amounts), row.currency)
                alerts.append(_alert(f"unusual:{row.pk}", "Unusual amount",
                                     f"{money_text(row.amount, row.currency)} at {row.merchant or label} on {row.transaction_date:%d %b}; "
                                     f"usually about {usual} for {label}.",
                                     f"Why was {money_text(row.amount, row.currency)} at {row.merchant or label} on {row.transaction_date:%d %b} so high?"))
                break
    return alerts


def price_rises(user, today):
    """A subscription (once a month, steady, in two or more earlier months) whose newest charge, this week, is over 5% higher.
    Once a month keeps out shops visited often at similar amounts."""
    from .task_bots import recurring_charges
    alerts = []
    for rows in recurring_charges(user, today).values():
        *earlier, last = rows
        amounts = [row["amount"] for row in earlier]
        months = {(row["transaction_date"].year, row["transaction_date"].month) for row in earlier}
        if (len(months) >= 2 and len(earlier) == len(months) and last["transaction_date"] > today - timedelta(days=7)
                and max(amounts) <= min(amounts) * Decimal("1.1") and last["amount"] > max(amounts) * Decimal("1.05")):
            was, now = money_text(max(amounts), last["currency"]), money_text(last["amount"], last["currency"])
            alerts.append(_alert(f"price:{last['id']}", "Subscription price went up",
                                 f"{last['merchant']} charged {now} on {last['transaction_date']:%d %b}, up from {was}.",
                                 f"Why did {last['merchant']} go up from {was} to {now}?"))
    return alerts


def shortfall(user, today):
    """Rupee EMIs, card statements and unpaid bills due in the next 7 days against the cash ALFRED knows of. An estimate: FIN-07 makes no accuracy claim."""
    from apps.loans.models import Loan
    from .canonical_evidence import baseline_source
    from .task_bots import card_statements_due, emis_due
    due = {int(item["id"].split(":")[1]): item["id"].split(":")[2] for item in emis_due(user, today, days=7)}
    loans = list(Loan.objects.in_rupee_totals().filter(user=user, pk__in=due))
    cards = [(row, state["left"]) for row, state in card_statements_due(user, today, days=7) if counts_in_rupees(row.card.currency)]
    unpaid = bills.unpaid(user, today, today + timedelta(days=7), counted=[*map(bills.loan_words, loans), *(bills.card_words(row.card) for row, _ in cards)])
    kinds = [name for name, there in (("EMIs", loans), ("card payments", cards), ("bills", unpaid["ids"])) if there]
    if not kinds:
        return []
    cash = baseline_source(user)["data"]["amounts"]["liquid_cash"]["amount"]
    emis = sum((loan.emi for loan in loans), Decimal("0"))
    total = emis + sum((left for _, left in cards), Decimal("0")) + unpaid["total"]
    if cash is None or total <= Decimal(str(cash)):
        return []
    said = []
    if loans:
        last = max(due[loan.pk] for loan in loans)
        said.append(f"EMIs of {money_text(emis, 'INR')} are due by {last[8:]}/{last[5:7]}.")
    if cards:
        said.append("Card payments: " + ", ".join(f"{row.card.bank_name or 'Credit'} card {money_text(left)} due {row.due_date:%d %b}" for row, left in cards) + ".")
    said += [unpaid["text"]] if unpaid["text"] else []
    said.append((f"Together that is {money_text(total, 'INR')}. " if len(kinds) > 1 else "") + f"The cash ALFRED knows of is {money_text(Decimal(str(cash)), 'INR')}.")
    last = max([*(due[loan.pk] for loan in loans), *(row.due_date.isoformat() for row, _ in cards), *(key.rsplit(":", 1)[1] for key in unpaid["ids"])])
    size = int((total - Decimal(str(cash))).ln() / WORSE.ln())
    return [_alert(f"shortfall:{last}:{size}", "Possible shortfall (estimate)",
                   " ".join([*said, *unpaid["notes"], *(["EMI due dates are estimated from past payments."] if loans else []), "This is an estimate, not a forecast."]),
                   f"Can I cover my {', '.join(kinds)} due this week?")]


def unseen(alerts, told, today):
    """The alerts to send now. A shortfall already told is told again only when it is at least a quarter bigger, or when that one's
    last day has passed and something new is due."""
    earlier = [(match[1], int(match[2])) for match in map(SHORTFALL.fullmatch, told) if match]

    def known(alert):
        shortfall = SHORTFALL.fullmatch(alert["id"])
        return alert["id"] in told or bool(shortfall and any(last >= min(shortfall[1], today.isoformat()) and int(shortfall[2]) < size + 2 for last, size in earlier))
    return [alert for alert in alerts if not known(alert)]


def collect(user, today):
    return [*duplicates(user, today), *unusual(user, today), *price_rises(user, today), *shortfall(user, today)]
