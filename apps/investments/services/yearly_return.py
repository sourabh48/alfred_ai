"""What a holding earned per year, from the dates its money went in (XIRR).

Every instalment is money in and the recorded value is what it is worth on its own date, so there is one answer. It is shown
only when the instalments account for the invested amount; a rate on missing instalments would be wrong, not approximate.
shortcut: money taken out is not recorded, so a holding that was partly sold has no yearly return until withdrawals are kept.
"""
from calendar import monthrange
from decimal import Decimal

from ..models import InvestmentInstalment
from ..money import investment_total_float

MAX_INSTALMENTS = 600  # fifty years of monthly payments
ROUNDING = Decimal("0.001")  # statements leave stamp duty (0.005%) out of the invested amount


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
    """The yearly percentage at which (days before the value's date, amount) grow into value; None when no rate does."""
    grown = lambda factor: sum(amount * factor ** (days / 365) for days, amount in flows)
    high = 1.0
    while grown(high) < value:
        high *= 2
        if high > 1e6:
            return None
    if grown(0.0) > value:
        return None
    low = 0.0
    for _ in range(100):
        middle = (low + high) / 2
        low, high = (middle, high) if grown(middle) < value else (low, middle)
    return round((high - 1) * 100, 1)


def yearly_return(holding):
    rows = list(holding.instalments.all()) if holding.pk else []
    total = sum((row.amount for row in rows), Decimal("0"))
    valued_on, percent = holding.valued_on, None
    if not rows:
        state = "none"
    elif abs(total - holding.invested_amount) > holding.invested_amount * ROUNDING:
        state = "incomplete"
    elif valued_on is None:
        state = "undated"
    elif max(row.paid_on for row in rows) > valued_on:
        state = "newer"
    elif (valued_on - min(row.paid_on for row in rows)).days < 365:
        state = "short"  # a few months stretched to a year would mislead
    else:
        percent = solve([((valued_on - row.paid_on).days, float(row.amount)) for row in rows], float(holding.current_value))
        state = "unavailable" if percent is None else "ready"
    return {"state": state, "percent": percent, "count": len(rows), "total": investment_total_float(total),
            "missing": investment_total_float(holding.invested_amount - total)}


def portfolio_yearly_return(holdings):
    """One yearly rate for all holdings whose own return can be worked out, each instalment counted up to that holding's own value date."""
    counted = [holding for holding in holdings if yearly_return(holding)["state"] == "ready"]
    flows = [((holding.valued_on - row.paid_on).days, float(row.amount)) for holding in counted for row in holding.instalments.all()]
    return {"percent": solve(flows, float(sum(holding.current_value for holding in counted))) if counted else None, "counted": len(counted), "of": len(holdings)}


def add_instalments(holding, paid_on, amount, monthly_until=None):
    """Save one instalment or a monthly series; the ones already saved are left alone. Returns how many are new."""
    dates = monthly_dates(paid_on, monthly_until) if monthly_until else [paid_on]
    known = set(holding.instalments.filter(amount=amount).values_list("paid_on", flat=True))
    fresh = [day for day in dates if day not in known]
    if holding.instalments.count() + len(fresh) > MAX_INSTALMENTS:
        raise ValueError(f"A holding can have up to {MAX_INSTALMENTS} instalments.")
    InvestmentInstalment.objects.bulk_create(
        [InvestmentInstalment(user=holding.user, investment=holding, paid_on=day, amount=amount) for day in fresh])
    return len(fresh)
