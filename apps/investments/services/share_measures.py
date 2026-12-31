"""Measured facts about shares: past moves, risk, what the price assumes, side-by-side comparison and holdings together.

The conventions (simple daily returns, historical one-day loss, drawdown with its recovery, beta on shared dates, two-stage
cash-flow value with a grid, each holding's share of the variance) follow TradingAgents (Apache-2.0, pin d25ed95:
src/compute/risk.ts, portfolio.ts, valuation.ts). Independently written. Statistics describe the past days they name; none
is a forecast, a chance of profit or a price target. Only public exchange symbols go to the price source, never amounts.
"""
from __future__ import annotations

import math
from bisect import bisect_right
from calendar import monthrange
from datetime import date, datetime, timedelta, timezone as dt_timezone
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation

from django.core.cache import cache
from django.utils import timezone

from .research_desk import FETCH_ERRORS, INDEXES, _ema, index_for, listed
from . import research_packet
from .research_packet import SYMBOL, _common_period, build_packet

YEARS, SESSIONS, CACHE_SECONDS, COMPARE_LIMIT, TOGETHER_LIMIT = 3, 252, 3600, 5, 15
LEAST_VOLATILITY, LEAST_TAIL, LEAST_BETA = 20, 100, 60  # daily returns a figure needs before it means something
SPLIT_LIKE = -0.45  # a one-day fall this deep is more likely an unadjusted split than a real move
PRICE_ONLY = "Price moves only: dividends, costs and taxes are left out."
PAST_ONLY = "These figures describe the past days they name. They do not say what happens next."

_round = lambda value, places=1: None if value is None else round(value, places)
_mean = lambda values: sum(values) / len(values)


def _deviation(values) -> float:
    middle = _mean(values)
    return math.sqrt(sum((value - middle) ** 2 for value in values) / (len(values) - 1))


def _returns(closes) -> list:
    return [after / before - 1 for before, after in zip(closes, closes[1:])]


def _by_day(prices: dict) -> dict:
    """{day: close}, oldest first; the last close of a day wins."""
    return {datetime.fromtimestamp(stamp, dt_timezone.utc).date(): float(close)
            for stamp, close in zip(prices.get("timestamp") or [], prices.get("close") or [])}


# ---- one share ----------------------------------------------------------------------------------------------------

def _months_back(day: date, months: int) -> date:
    year, month = divmod(day.year * 12 + day.month - 1 - months, 12)
    return date(year, month + 1, min(day.day, monthrange(year, month + 1)[1]))


def windows(days: list, closes: list) -> list:
    """The move over each period that ends at the last close; a period the prices do not reach back to is left out."""
    last, rows = days[-1], []
    for label, start in (("1 week", last - timedelta(days=7)), ("1 month", _months_back(last, 1)), ("3 months", _months_back(last, 3)),
                         ("6 months", _months_back(last, 6)), ("This year", date(last.year - 1, 12, 31)),
                         ("1 year", _months_back(last, 12)), ("2 years", _months_back(last, 24))):
        at = bisect_right(days, start) - 1
        if at >= 0:
            rows.append({"label": label, "from": days[at].isoformat(), "pct": _round((closes[-1] / closes[at] - 1) * 100)})
    return rows


def measure(days: list, closes: list) -> dict:
    daily, notes = _returns(closes), []
    peak = worst_peak = trough = 0
    deepest = 0.0
    for i, close in enumerate(closes):
        if close > closes[peak]:
            peak = i
        if close / closes[peak] - 1 < deepest:
            deepest, worst_peak, trough = close / closes[peak] - 1, peak, i
    fall = None
    if deepest < 0:
        back = next((i for i in range(trough + 1, len(closes)) if closes[i] >= closes[worst_peak]), None)
        fall = {"pct": _round(deepest * 100), "peak": days[worst_peak].isoformat(), "trough": days[trough].isoformat(),
                "recovered": None if back is None else days[back].isoformat()}
    tail = sorted(daily)[:math.ceil(len(daily) * 0.05)]
    enough = len(daily) >= LEAST_TAIL
    if not enough:
        notes.append(f"A bad-day figure needs {LEAST_TAIL} daily moves; there are {len(daily)}.")
    for i, move in enumerate(daily):
        if move <= SPLIT_LIKE:
            notes.append(f"The {_round(move * 100)}% move on {days[i + 1].isoformat()} looks like a share split or a data error, "
                         "so check it before relying on these figures.")
    best, worst = (max(range(len(daily)), key=daily.__getitem__), min(range(len(daily)), key=daily.__getitem__)) if daily else (0, 0)
    day = lambda i: {"on": days[i + 1].isoformat(), "pct": _round(daily[i] * 100)} if daily else None
    return {"from": days[0].isoformat(), "to": days[-1].isoformat(), "days": len(daily), "windows": windows(days, closes),
            "volatility_pct": _round(_deviation(daily) * math.sqrt(SESSIONS) * 100) if len(daily) >= LEAST_VOLATILITY else None,
            "volatility_month_pct": _round(_deviation(daily[-20:]) * math.sqrt(SESSIONS) * 100) if len(daily) >= LEAST_VOLATILITY else None,
            "worst_fall": fall, "bad_day_pct": _round(-tail[-1] * 100) if enough else None,
            "bad_day_average_pct": _round(-_mean(tail) * 100) if enough else None,
            "best_day": day(best), "worst_day": day(worst), "notes": notes}


def risk_facts(prices: dict) -> list:
    """The same measures as plain sentences, for the desk's risk team. Empty when there are too few prices."""
    share = _by_day(prices)
    if len(share) <= LEAST_TAIL:
        return []
    found = measure(list(share), list(share.values()))
    lines = [f"On its worst 1 in 20 days it lost {found['bad_day_pct']}% or more, {found['bad_day_average_pct']}% on average."]
    fall = found["worst_fall"]
    if fall:
        lines.append(f"Its deepest fall was {abs(fall['pct'])}%, from {fall['peak']} to {fall['trough']}, and it "
                     + (f"was back at that level on {fall['recovered']}." if fall["recovered"] else "has not been back at that level since."))
    return lines + found["notes"]


def against(share: dict, index: dict, name: str) -> dict | None:
    """How the share moved with its index on the days both traded. None when they share too few days."""
    days = sorted(share.keys() & index.keys())
    a, b = [share[day] for day in days], [index[day] for day in days]
    if len(days) <= LEAST_BETA:
        return None
    ra, rb = _returns(a), _returns(b)
    ma, mb = _mean(ra), _mean(rb)
    together = sum((x - ma) * (y - mb) for x, y in zip(ra, rb))
    va, vb = sum((x - ma) ** 2 for x in ra), sum((y - mb) ** 2 for y in rb)
    if not va or not vb:
        return None
    return {"index": name, "beta": _round(together / vb, 2), "correlation": _round(together / math.sqrt(va * vb), 2),
            "days": len(ra), "windows": windows(days, b)}


def chart(share: dict, index: dict) -> dict:
    """Daily series for the page, oldest first. A value the prices cannot give yet stays null."""
    days, closes = list(share), list(share.values())
    sums = [0.0]
    for close in closes:
        sums.append(sums[-1] + close)
    average = lambda span: [None if i + 1 < span else round((sums[i + 1] - sums[i + 1 - span]) / span, 2) for i in range(len(closes))]
    peak, fall = 0.0, []
    for close in closes:
        peak = max(peak, close)
        fall.append(round((close / peak - 1) * 100, 1))
    moves, rsi = [0.0] + [b - a for a, b in zip(closes, closes[1:])], []
    for i in range(len(closes)):
        recent = moves[i - 13:i + 1]
        gains, losses = sum(m for m in recent if m > 0), -sum(m for m in recent if m < 0)
        rsi.append(None if i < 14 else 50.0 if not gains and not losses else round(100 * gains / (gains + losses), 1))
    macd = [fast - slow for fast, slow in zip(_ema(closes, 12), _ema(closes, 26))]
    signal, settled = _ema(macd, 9), 35  # the averages need about 35 days before their start stops showing
    late = lambda values: [None if i < settled else round(value, 2) for i, value in enumerate(values)]
    return {"labels": [day.isoformat() for day in days], "close": [round(close, 2) for close in closes], "average50": average(50),
            "average200": average(200), "index": [_round(index.get(day), 2) for day in days], "fall": fall, "rsi": rsi,
            "macd": late(macd), "signal": late(signal), "gap": late([a - b for a, b in zip(macd, signal)])}


# ---- what the price assumes ----------------------------------------------------------------------------------------

STARTING = {"INR": (Decimal(12), Decimal(5)), "USD": (Decimal(9), Decimal("2.5"))}  # yearly return wanted, growth for ever after
LIMITS = {"growth": (Decimal(-20), Decimal(40)), "wanted": (Decimal(4), Decimal(30)), "later": (Decimal(0), Decimal(8))}
HUNDRED, CENT, TENTH = Decimal(100), Decimal("0.01"), Decimal("0.1")
CASH = "CashCashEquivalentsAndShortTermInvestments"


def assumption(name: str, raw) -> Decimal | None:
    """A percentage the owner typed, or None when left blank."""
    if raw in (None, ""):
        return None
    low, high = LIMITS[name]
    try:
        value = Decimal(str(raw))
    except InvalidOperation:
        value = None
    if value is None or not value.is_finite() or not low <= value <= high:
        raise ValueError(f"Enter a percentage from {low} to {high}.")
    return value


def _worth(cash: Decimal, growth: Decimal, wanted: Decimal, later: Decimal, net_debt: Decimal, shares: Decimal) -> Decimal:
    """Value of one share: ten years of free cash flow (five at the growth rate, five easing to the later rate), then for ever."""
    total, factor, rate = Decimal(0), Decimal(1), 1 + wanted / HUNDRED
    for year in range(1, 11):
        step = growth if year <= 5 else growth + (later - growth) * (year - 5) / 5
        cash *= 1 + step / HUNDRED
        factor /= rate
        total += cash * factor
    total += cash * (1 + later / HUNDRED) / ((wanted - later) / HUNDRED) * factor
    return (total - net_debt) / shares


def price_assumes(symbol: str, fundamentals: dict, prices: dict, *, growth=None, wanted=None, later=None, today=None) -> dict:
    """What growth today's price needs, and the value under stated assumptions with a grid. Every input is dated or typed."""
    today = today or timezone.localdate()
    no = lambda reason: {"status": "unavailable", "reason": reason}
    currency = prices.get("currency")
    # One currency only, as in the evidence packet: ALFRED never converts money inside a calculation.
    rows = {name: [row for row in values if row[0] <= today and row[1].is_finite() and (name == "DilutedAverageShares" or row[2] == currency)]
            for name, values in fundamentals.items()}
    period = _common_period(rows, "FreeCashFlow", "DilutedAverageShares", "TotalDebt", CASH)
    if not currency or not prices.get("close"):
        return no("Needs a recent price with its currency.")
    reported = {row[2] for row in fundamentals.get("FreeCashFlow") or [] if row[2]}
    if reported and currency not in reported:
        return no(f"The company reports in {', '.join(sorted(reported))} and the price is in {currency}; ALFRED does not convert currencies here.")
    if not period or (today - period).days > 550:
        return no("Needs one recent year with free cash flow, shares, debt and cash, all in the price's currency. At least one is missing.")
    at = lambda name: next(row[1] for row in rows[name] if row[0] == period)
    cash, shares, net_debt, price = at("FreeCashFlow"), at("DilutedAverageShares"), at("TotalDebt") - at(CASH), Decimal(str(prices["close"][-1]))
    if cash <= 0 or shares <= 0:
        return no("The company used more cash than it made in its latest year, so growing that figure would mean nothing.")
    sales = [row for row in rows.get("TotalRevenue") or [] if row[1] > 0][-4:]
    past = None
    if len(sales) >= 2:
        years = (sales[-1][0] - sales[0][0]).days / 365.25
        past = Decimal(str(((float(sales[-1][1] / sales[0][1])) ** (1 / years) - 1) * 100)).quantize(TENTH, ROUND_HALF_UP)
    default_wanted, default_later = STARTING.get(currency, (Decimal(10), Decimal("2.5")))
    wanted, later = default_wanted if wanted is None else wanted, default_later if later is None else later
    if growth is None:
        growth = min(max(past, Decimal(0)), Decimal(15)) if past is not None else later
    if wanted - later < 2:
        raise ValueError("The yearly return you want must be at least 2 points above the growth after ten years.")
    worth = lambda g, w=wanted: _worth(cash, g, w, later, net_debt, shares)
    low, high = LIMITS["growth"]
    if worth(low) > price:
        needs = {"beyond": "below", "pct": str(low)}
    elif worth(high) < price:
        needs = {"beyond": "above", "pct": str(high)}
    else:
        for _ in range(30):
            middle = (low + high) / 2
            low, high = (middle, high) if worth(middle) < price else (low, middle)
        needs = {"beyond": None, "pct": str(((low + high) / 2).quantize(TENTH, ROUND_HALF_UP))}
    money = lambda value: str(value.quantize(CENT, ROUND_HALF_UP))
    growths = [g for g in (growth - 5, growth, growth + 5)]
    returns = [w for w in (wanted - 2, wanted, wanted + 2) if w - later >= 2]
    return {"status": "estimated", "currency": currency, "price": money(price), "worth": money(worth(growth)), "needs": needs,
            "growth": str(growth), "wanted": str(wanted), "later": str(later), "past_growth": None if past is None else str(past),
            "past_from": sales[0][0].isoformat() if past is not None else None, "period": period.isoformat(),
            "grid": {"growth": [str(g) for g in growths], "wanted": [str(w) for w in returns],
                     "worth": [[money(worth(g, w)) for g in growths] for w in returns]},
            "limits": ["This is arithmetic on assumptions you can change, not a price target. Small changes move the answer a lot, as the table shows.",
                       "It starts from one year of free cash flow, which can be unusually high or low.",
                       f"The share count is of {period.isoformat()}. After a later split or bonus the worth per share is too high until the next results.",
                       "It does not suit banks, insurers and lenders."]}



# ---- fetching --------------------------------------------------------------------------------------------------------

def _prices(symbol: str) -> dict:
    key = f"share-measures:prices:{symbol}"
    found = cache.get(key)
    if found is None:
        found = research_packet.fetch_prices(symbol, years=YEARS)
        cache.set(key, found, CACHE_SECONDS)
    return found


def _fundamentals(symbol: str) -> dict:
    key = f"share-measures:results:{symbol}"
    found = cache.get(key)
    if found is None:
        found = {} if symbol.startswith("^") else research_packet.fetch_fundamentals(symbol)
        cache.set(key, found, CACHE_SECONDS)
    return found


def _index(name: str) -> dict:
    """The index's closes by day; empty when it cannot be read, so the share's own figures still show."""
    try:
        return _by_day(_prices(INDEXES[name])) if name else {}
    except FETCH_ERRORS:
        return {}


def _checked(symbol) -> str:
    symbol = str(symbol or "").strip().upper()
    if not SYMBOL.fullmatch(symbol):
        raise ValueError("Enter an exchange symbol such as INFY.NS or TCS.BO.")
    return symbol


def share_view(symbol, *, growth=None, wanted=None, later=None) -> dict:
    """Everything the share chart and its figures show. ValueError or PublicHTTPError when there is no usable price."""
    symbol = _checked(symbol)
    typed = {name: assumption(name, raw) for name, raw in (("growth", growth), ("wanted", wanted), ("later", later))}
    prices = _prices(symbol)
    share = _by_day(prices)
    if len(share) < 2:
        raise ValueError("Too few dated prices came back for that symbol.")
    name = index_for(symbol) if not symbol.startswith("^") else ""
    index = _index(name)
    try:
        results = _fundamentals(symbol)
    except FETCH_ERRORS:
        results = {}
    versus = against(share, index, name) if index else None
    return {"symbol": symbol, "currency": prices.get("currency"), "as_of": max(share).isoformat(), "source": prices.get("source"),
            "measures": measure(list(share), list(share.values())), "against": versus,
            "chart": {**chart(share, index), "index_name": name if versus else ""},
            "value": price_assumes(symbol, results, prices, **typed), "limits": [PAST_ONLY, PRICE_ONLY]}


# ---- side by side ------------------------------------------------------------------------------------------------------

def compare(symbols) -> dict:
    """Two to five shares: their prices from one shared starting day at 100, and the same dated figures for each."""
    if not isinstance(symbols, list) or any(not isinstance(symbol, str) for symbol in symbols):
        raise ValueError("Send the symbols as a list.")
    wanted = list(dict.fromkeys(_checked(symbol) for symbol in symbols if symbol.strip()))
    if not 2 <= len(wanted) <= COMPARE_LIMIT:
        raise ValueError(f"Choose 2 to {COMPARE_LIMIT} different symbols.")
    found, skipped, rows = {}, [], []
    for symbol in wanted:
        try:
            prices = _prices(symbol)
            share = _by_day(prices)
            if len(share) < 2:
                raise ValueError("too few prices")
        except FETCH_ERRORS:
            skipped.append({"symbol": symbol, "reason": "No dated prices came back."})
            continue
        found[symbol] = share
        try:
            packet = build_packet(symbol, _fundamentals(symbol), prices)
        except FETCH_ERRORS:
            packet = {"metrics": {}, "valuation": {}}
        value = lambda metric: str(packet["metrics"][metric]["value"]) if metric in packet["metrics"] else None
        year = [(day, close) for day, close in share.items() if day >= _months_back(max(share), 12)]
        facts = measure([day for day, _ in year], [close for _, close in year])
        rows.append({"symbol": symbol, "currency": prices.get("currency"), "as_of": max(share).isoformat(),
                     "year_pct": next((w["pct"] for w in windows(list(share), list(share.values())) if w["label"] == "1 year"), None),
                     "volatility_pct": facts["volatility_pct"], "worst_fall_pct": (facts["worst_fall"] or {}).get("pct"),
                     "price_to_earnings": str(packet["valuation"]["price_to_earnings"]) if packet["valuation"].get("status") == "estimated" else None,
                     "net_margin_pct": value("net_margin_pct"), "revenue_growth_pct": value("revenue_growth_pct"),
                     "debt_to_equity": value("debt_to_equity"), "results_to": next((packet["metrics"][name]["as_of"] for name in ("net_margin_pct", "revenue_growth_pct", "debt_to_equity") if name in packet["metrics"]), None)})  # the year, not a later quarter
    if len(found) < 2:
        raise ValueError("Fewer than two of these symbols have dated prices, so there is nothing to compare.")
    days = sorted(set.intersection(*(set(share) for share in found.values())))
    days = [day for day in days if day >= _months_back(days[-1], 12)] if days else []
    if len(days) < 2:
        raise ValueError("These shares have no trading days in common.")
    return {"labels": [day.isoformat() for day in days], "rows": rows, "skipped": skipped,
            "series": [{"symbol": symbol, "values": [round(share[day] / share[days[0]] * 100, 1) for day in days]} for symbol, share in found.items()],
            "limits": [PAST_ONLY, PRICE_ONLY, "Each share moves in its own currency; nothing is converted.",
                       "Company figures can end on different dates, and compare fairly only within one industry."]}


# ---- holdings together -----------------------------------------------------------------------------------------------

def together(user) -> dict:
    """How the owner's rupee shares move together. The amounts stay here as weights; only symbols are fetched."""
    from apps.investments.models import Investment

    held, left_out = {}, []
    for item in Investment.objects.filter(user=user).in_rupee_totals():
        symbol = listed(item.asset_name) if item.asset_type == "equity" else None
        if symbol and item.asset_name.strip().upper() == symbol and symbol.endswith((".NS", ".BO")) and item.current_value > 0:
            held[symbol] = held.get(symbol, Decimal(0)) + item.current_value
        else:
            left_out.append(item.asset_name)
    kept = sorted(held, key=held.get, reverse=True)
    left_out += kept[TOGETHER_LIMIT:]
    series = {}
    for symbol in kept[:TOGETHER_LIMIT]:
        try:
            share = _by_day(_prices(symbol))
        except FETCH_ERRORS:
            share = {}
        if len(share) > LEAST_BETA:
            series[symbol] = share
        else:
            left_out.append(symbol)
    if len(series) < 2:
        return {"status": "unavailable", "left_out": left_out,
                "reason": "This needs at least two shares you own, recorded by their exchange symbol (for example INFY.NS) with a current value in rupees."}
    days = sorted(set.intersection(*(set(share) for share in series.values())))
    if len(days) <= LEAST_BETA:
        return {"status": "unavailable", "left_out": left_out, "reason": "Your shares have too few trading days in common to measure."}
    total = sum(held[symbol] for symbol in series)
    weights = [float(held[symbol] / total) for symbol in series]
    moves = [_returns([share[day] for day in days]) for share in series.values()]
    centred = [[move - _mean(column) for move in column] for column in moves]
    covariance = [[sum(x * y for x, y in zip(a, b)) / (len(a) - 1) for b in centred] for a in centred]
    pull = [sum(value * weight for value, weight in zip(row, weights)) for row in covariance]
    variance = sum(weight * value for weight, value in zip(weights, pull))
    own = [math.sqrt(covariance[i][i]) for i in range(len(weights))]
    if not variance or not all(own):
        return {"status": "unavailable", "left_out": left_out, "reason": "At least one share did not move at all in these days, so there is nothing to measure."}
    risk = [weight * value / variance for weight, value in zip(weights, pull)]
    path = [100.0]
    for day_moves in zip(*moves):  # the same mix every day, as if kept in balance
        path.append(path[-1] * (1 + sum(weight * move for weight, move in zip(weights, day_moves))))
    names, index = list(series), _index("NIFTY 50")
    return {"status": "measured", "measures": measure(days, path), "against": against(dict(zip(days, path)), index, "NIFTY 50") if index else None,
            "holdings": [{"symbol": name, "money_pct": _round(weights[i] * 100), "risk_pct": _round(risk[i] * 100)} for i, name in enumerate(names)],
            "acts_like": _round(1 / sum(share ** 2 for share in weights)), "left_out": left_out,
            "correlation": {"symbols": names, "rows": [[_round(covariance[i][j] / (own[i] * own[j]), 2) for j in range(len(names))] for i in range(len(names))]},
            "limits": [PAST_ONLY, PRICE_ONLY, "It uses today's mix on past days, not what you really held then."]}
