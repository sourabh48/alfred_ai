"""What a holding earned per year, from the dates its money went in (XIRR).

Each entry is money paid in, or money taken out with what that part had cost. A rate is shown only when the payments less
the cost of the parts taken out equal the invested amount; a rate on missing entries would be wrong, not approximate.
A dividend or interest that was paid out and not entered cannot be noticed this way, so the page says so.
"""
from calendar import monthrange
from collections import Counter
from datetime import date
from decimal import Decimal
from itertools import accumulate
from math import exp, log, log1p

from django.utils import timezone

from ..models import InvestmentInstalment
from ..money import investment_total_float

MAX_INSTALMENTS = 600  # fifty years of monthly payments
ROUNDING = Decimal("0.001")  # statements leave stamp duty (0.005%) out of the invested amount
SOLD_ROUNDING = Decimal("0.0001")  # the same duty on everything ever paid in, once little or nothing is left


def monthly_dates(first, until):
    """The first date and the same day of each later month, on the last day of a shorter month."""
    dates, year, month = [], first.year, first.month
    while len(dates) <= MAX_INSTALMENTS:
        day = first.replace(year=year, month=month, day=min(first.day, monthrange(year, month)[1]))
        if day > until:
            break
        dates.append(day)
        year, month = (year + 1, 1) if month == 12 else (year, month + 1)
    return dates


def solve(flows, value):
    """The one yearly percentage at which (days before the value's date, amount; below zero when taken out) grow into value.

    None when no rate does, or when more than one does: money going in after some came out can allow that, so every
    possible rate is looked for instead of stopping at the first.
    """
    net = Counter()
    for days, amount in flows:
        net[days] += amount
    net[0] -= value
    terms = sorted((days, amount) for days, amount in net.items() if amount)
    if all(amount > 0 for _, amount in terms):
        return -100.0 if terms and terms[0][0] else None  # nothing ever came back
    terms = [(days, float(amount)) for days, amount in terms]
    turns = sum((first > 0) != (second > 0) for (_, first), (_, second) in zip(terms, terms[1:]))

    def sizes(rate, side, slope=False):  # rate is the logarithm of a day's growth; each term only rises or only falls with it
        start = terms[0 if side < 0 else -1][0]  # keeps every power below 1
        return [amount * exp((days - start) * rate) * (days - start if slope else 1) for days, amount in terms]

    # Cauchy's bound: no rate lies outside these limits.
    largest = max(abs(amount) for _, amount in terms)
    open_ranges, found = [(-log1p(largest / abs(terms[0][1])), 0.0), (0.0, log1p(largest / abs(terms[-1][1])))], []
    while open_ranges:
        low, high = open_ranges.pop()
        side = low or 1
        at_low, at_high = sizes(low, side), sizes(high, side)
        if sum(map(min, at_low, at_high)) > 0 or sum(map(max, at_low, at_high)) < 0:
            continue  # cannot be zero anywhere in between
        slopes = sizes(low, side, True), sizes(high, side, True)
        # One turn from in to out allows one rate at most (Descartes); otherwise look at a range where the sum only rises or only falls.
        if turns == 1 or sum(map(min, *slopes)) >= 0 or sum(map(max, *slopes)) <= 0:
            if (sum(at_low) >= 0) != (sum(at_high) >= 0):
                found.append((low, high, side))
        elif high - low < 1e-10:
            return None  # two rates too close to tell apart
        else:
            open_ranges += [(low, (low + high) / 2), ((low + high) / 2, high)]
    if len(found) != 1:
        return None
    low, high, side = found[0]
    rising = sum(sizes(high, side)) >= 0
    for _ in range(60):
        middle = (low + high) / 2
        low, high = (low, middle) if (sum(sizes(middle, side)) >= 0) == rising else (middle, high)
    if high * 365 > log(1e6):
        return None
    return round((exp(high * 365) - 1) * 100, 1) or 0.0


def yearly_return(holding):
    rows = sorted(holding.instalments.all(), key=lambda row: (row.paid_on, -row.amount)) if holding.pk else []  # paid in before taken out within a day
    # What should still be invested after each entry: a payment adds its amount, money taken out removes what that part had cost.
    left = list(accumulate(row.amount if row.cost is None else -row.cost for row in rows))
    total = left[-1] if left else Decimal("0")
    slack = max(holding.invested_amount * ROUNDING, sum(row.amount for row in rows if row.amount > 0) * SOLD_ROUNDING)
    valued_on, percent = holding.valued_on, None
    if not rows:
        state = "none"
    elif rows[0].amount < 0 or min(left) < -slack:
        state = "early"
    elif abs(total - holding.invested_amount) > slack:
        state = "incomplete"
    elif valued_on is None:
        state = "undated"
    elif rows[-1].paid_on > valued_on:
        state = "newer"
    elif (valued_on - rows[0].paid_on).days < 365:
        state = "short"  # a few months stretched to a year would mislead
    else:
        percent = solve([((valued_on - row.paid_on).days, row.amount) for row in rows], holding.current_value)
        state = "unavailable" if percent is None else "ready"
    found = {"state": state, "percent": percent, "count": len(rows), "taken_out": sum(row.amount < 0 for row in rows), "total": investment_total_float(total),
            "missing": investment_total_float(holding.invested_amount - total)}
    if holding.asset_type == "ppf":  # paid in since 1 April, to compare with the scheme's yearly limit
        today = timezone.localdate()
        found["ppf_this_year"] = investment_total_float(sum((row.amount for row in rows if row.amount > 0 and row.paid_on >= date(today.year - (today.month < 4), 4, 1)), Decimal("0")))
    return found


def portfolio_yearly_return(holdings):
    """One yearly rate for all holdings whose own return can be worked out, each entry counted up to that holding's own value date."""
    counted = [holding for holding in holdings if yearly_return(holding)["state"] == "ready"]
    flows = [((holding.valued_on - row.paid_on).days, row.amount) for holding in counted for row in holding.instalments.all()]
    return {"percent": solve(flows, sum(holding.current_value for holding in counted)) if counted else None, "counted": len(counted), "of": len(holdings)}


def add_instalments(holding, paid_on, amount, cost=None, monthly_until=None):
    """Save one entry or a monthly series; the ones already saved are left alone. Returns how many are new."""
    dates = monthly_dates(paid_on, monthly_until) if monthly_until else [paid_on]
    if holding.instalments.filter(amount=amount, paid_on__in=dates).exclude(cost=cost).exists():
        raise ValueError("The same amount was already taken out on that date with another cost. Remove that entry first.")
    known = set(holding.instalments.filter(amount=amount).values_list("paid_on", flat=True))
    fresh = [day for day in dates if day not in known]
    if holding.instalments.count() + len(fresh) > MAX_INSTALMENTS:
        raise ValueError(f"A holding can have up to {MAX_INSTALMENTS} entries.")
    InvestmentInstalment.objects.bulk_create(
        [InvestmentInstalment(user=holding.user, investment=holding, paid_on=day, amount=amount, cost=cost) for day in fresh])
    return len(fresh)
