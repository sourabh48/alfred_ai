"""Plain-language fund guide for a first-time investor (owner 2026-11-14: tell me what to buy, track it, tell me when to sell).

Picks are the top of the AMFI watchlist, already ranked and spread across fund houses. Owned funds with an AMFI code get
Hold / Review / Check from the same official NAV history. Everything is computed on this PC from public AMFI prices; no
holding leaves it, and nothing is ever bought or sold for the person.
"""
import re
from decimal import Decimal

from django.utils import timezone

from apps.loans.services.prepayment import SAFE_RUNWAY_MONTHS, liquidity_after
from apps.ml_engine.services.affordability import safe_baseline

from ..models import Investment
from .fund_prices import nav_is_fresh
from .portfolio_intelligence import WATCHLIST_HISTORY_DAYS, WATCHLIST_MIN_OBSERVATIONS, portfolio_intelligence_service

PICKS = 3
CHECK_DROP_PCT = Decimal("15")   # this far below its recent high: a big fall, worth finding out why
REVIEW_DROP_PCT = Decimal("8")   # this far below: keep an eye on it
MAX_LOAN_DTI = 40  # EMIs above this share of income: the same line the loan scenarios and budget advice draw
NOTE = ("A guide built from official AMFI prices, not financial advice. Past prices do not promise future returns, and "
        "ALFRED tested the pick rule on AMFI prices from 2023 to 2026: over the next three months its three picks rose 5.4% on "
        "average and a Nifty 50 index fund 3.0%, but over a year they did about the same as other funds of their kind. "
        "ALFRED never buys or sells for you.")


def _risk_word(volatility):
    # Shown as "price swings": it is the last 60 days' volatility, not the category risk Portfolio guidance uses.
    return "Low" if volatility < 3 else "Medium" if volatility < 6 else "High"


def _pick(item):
    return {"scheme_code": item["scheme_code"], "name": item["scheme_name"], "fund_house": item["fund_house"],
            "kind": item["family_label"], "nav": item["nav_source_value"], "nav_date": item["nav_date"],
            "risk": _risk_word(item["realized_volatility_pct"]),
            "why": (f"Up {item['return_30d_pct']:.1f}% in the last month. Its worst fall in the last "
                    f"{item['history_days']} days was {abs(item['max_drawdown_pct']):.1f}%."),
            "how": "Start small with a monthly SIP, buy the Direct Growth plan, and plan to stay invested for years."}


def holding_signal(navs):
    """Hold / Review / Check from a fund's NAVs in date order; the drop is measured from its highest NAV in the window."""
    if len(navs) < 2:
        return None
    drop = (1 - navs[-1] / max(navs)) * 100
    if drop >= CHECK_DROP_PCT:
        # Backtest 2026-12-23 (audit I1), 231 such falls with a year of later prices: staying gave 11.2% on average, an index fund 10.7%
        # and debt funds 7.0%. A "sell" here had no evidence behind it, so ALFRED does not say it.
        return "check", (f"It is {drop:.1f}% below its recent high. That is a big fall, so find out why. In ALFRED's test on 2023 to 2026 "
                         "prices, staying did better on average than selling at this point. Sell only if you need the money or the fund itself has changed.")
    if drop >= REVIEW_DROP_PCT:
        return "review", f"It is {drop:.1f}% below its recent high. Nothing to do yet; ALFRED keeps checking it every day."
    return "hold", "It is close to its recent high. Keep holding and keep your SIP going."


def pays_out(rows):
    """An income plan (IDCW, once called Dividend): every payout lowers its price, and AMFI's prices do not say by how much."""
    return any(re.search(r"\b(?:IDCW|DIVIDEND|PAYOUT|INCOME DISTRIBUTION)\b", str(row.get("scheme_name", "")).upper()) for row in rows)


def dated_navs(rows, today):
    """A fund's NAVs in date order with their latest date, or the reason its history cannot support a signal.

    The watchlist's evidence rules: one agreed identity, one price per day, nothing dated in the future, a latest price
    within the accepted age, and enough observations inside the history window.
    """
    by_day, identities = {}, set()
    for row in rows:
        day = row["nav_date"]
        if day > today:
            return None, None, "AMFI sent a price dated in the future"
        if (today - day).days > WATCHLIST_HISTORY_DAYS:
            continue
        if by_day.setdefault(day, row["nav"]) != row["nav"]:
            return None, None, f"AMFI lists two different prices for {day:%d %b %Y}"
        identities.add(tuple(str(row.get(field, "")).casefold() for field in ("scheme_name", "isin_growth", "isin_reinvestment")))
    if len(identities) > 1:
        return None, None, "its AMFI records do not agree on which fund this is"
    if not by_day:
        return None, None, "AMFI has no recent prices for it"
    days = sorted(by_day)
    if not nav_is_fresh(days[-1], today):
        return None, days[-1], f"its latest AMFI price is from {days[-1]:%d %b %Y}, which is too old"
    if len(days) < WATCHLIST_MIN_OBSERVATIONS:
        return None, days[-1], f"AMFI has only {len(days)} recent prices for it"
    return [by_day[day] for day in days], days[-1], ""


def loans_first(baseline):
    """(why the EMIs rule out new investing, whether the EMI share is known): one rule for fund picks, the fund list and single shares."""
    if (baseline["metric_states"].get("loan_dti") or {}).get("status") in (None, "unavailable"):
        return "", False
    share = baseline["loan_dti"]
    return (f"Bring your loans down first: EMIs take {share:.0f}% of your income, over the {MAX_LOAN_DTI}% limit ALFRED uses."
            if share > MAX_LOAN_DTI else ""), True


def _not_ready(user):
    """(why new money should not go into funds yet, what could not be checked), from the owner's canonical figures."""
    baseline = safe_baseline(user)
    known = lambda name: (baseline["metric_states"].get(name) or {}).get("status") not in (None, "unavailable")
    cash = liquidity_after(baseline, Decimal("0")) if known("liquid_cash") else {"status": "unknown"}
    heavy, dti_known = loans_first(baseline)
    if heavy:
        return f"{heavy} New fund picks wait until then.", ""
    if cash["status"] in ("thin", "short"):
        return (f"Build your emergency fund first: your bank balances, less card debt and unpaid bills, cover {cash['runway_months_after']} months of what you need, "
                f"under the {SAFE_RUNWAY_MONTHS}-month target. New fund picks wait until then."), ""
    missing = [label for label, ok in (("emergency savings", cash["status"] != "unknown"), ("EMIs against income", dti_known)) if not ok]
    return "", f" ALFRED could not check your {' or '.join(missing)}: add your bank and card balances, spending and income." if missing else ""


def beginner_guide(user, watchlist):
    picks, wait, unchecked = [], "", ""
    if watchlist.get("available"):
        wait, unchecked = _not_ready(user)
        picks = [] if wait else [_pick(item) for item in (watchlist.get("items") or [])[:PICKS]]
    owned = list(Investment.objects.filter(user=user, currency="INR").exclude(amfi_scheme_code="").only("id", "asset_name", "amfi_scheme_code"))
    holdings = []
    if owned:
        # The watchlist has just loaded this window, so this normally reads the cache rather than downloading again.
        report = portfolio_intelligence_service._get_amfi_history_report(days=WATCHLIST_HISTORY_DAYS)
        history = report["series"]
        missing = "" if history else str(report.get("evidence", {}).get("summary", "")).rstrip(".")
        codes = {item.amfi_scheme_code for item in owned}
        series, today = {}, timezone.localdate()
        for row in history:
            if row["scheme_code"] in codes:
                series.setdefault(row["scheme_code"], []).append(row)
        for item in owned:
            navs, as_of, reason = dated_navs(series.get(item.amfi_scheme_code, []), today)
            reason = missing or reason  # no history at all: say why (downloading, or AMFI failed), not "no recent prices"
            signal = holding_signal(navs) if navs else None
            if signal and signal[0] != "hold" and pays_out(series[item.amfi_scheme_code]):
                signal, reason = None, "it is a plan that pays money out, and each payout lowers its price, so a fall here may be money you received"
            if signal:
                action, text = signal[0], f"{signal[1]} Based on AMFI prices up to {as_of:%d %b %Y}."
            else:  # no hold, review or sell without dated, complete evidence
                action, text = "unknown", f"ALFRED cannot judge this fund now: {reason or 'its prices are incomplete'}. No signal is given."
            holdings.append({"id": item.id, "name": item.asset_name, "action": action, "text": text,
                             "as_of": as_of.isoformat() if as_of else None})
    return {"picks": picks, "holdings": holdings, "note": NOTE + (unchecked if picks else ""),
            "picks_reason": wait if watchlist.get("available") else watchlist.get("summary") or ""}
