"""Home's money panel and "What ALFRED noticed" (owner brief 2026-12-22). Every figure is the authoritative finance
service's own (build_financial_intelligence and its canonical baseline); this module only picks, labels and checks them,
and says how each one is known, for which period, and when it is missing, old or does not add up. Reading changes nothing.
"""
import logging
from decimal import Decimal

from django.utils import timezone

LOGGER = logging.getLogger(__name__)
BASIS = {"observed": "From your records", "derived": "Worked out from your records", "user-reported": "You entered this"}


def _decimal(value) -> Decimal:
    return Decimal(str(value or 0))


def adds_up(sheet: dict) -> bool:
    """Net worth equals assets minus liabilities, and each side equals its own rows, to the paisa."""
    side = lambda rows: sum((_decimal(row["amount"]) for row in rows), Decimal("0"))
    paisa = Decimal("0.01")
    return (abs(_decimal(sheet["total_assets"]) - _decimal(sheet["total_liabilities"]) - _decimal(sheet["net_worth"])) < paisa
            and abs(side(sheet["assets"]) - _decimal(sheet["total_assets"])) < paisa
            and abs(side(sheet["liabilities"]) - _decimal(sheet["total_liabilities"])) < paisa)


def uncounted_loans(data: dict) -> int:
    """Running loans with an EMI that the balance sheet leaves out, because the owner has not confirmed them or their
    balance is zero. Home says so, instead of showing "you owe nothing" beside their EMIs."""
    return sum(row["status"] == "active" and row["emi"] > 0 and not row["counts_toward_liabilities"] for row in data["loan_portfolio"]["manual_loans"])


def _last_change(user):
    from alfred_ai.context_processors import record_freshness
    found = [state["at"] for key in ("finance", "loans", "investments") if (state := record_freshness(user, key)) and state["at"]]
    return max(found, default=None)


def money_panel(user) -> dict:
    """What Home shows about money, or {"error": True} when the service fails: Home still opens and says so."""
    from apps.expenses.services.financial_intelligence import build_financial_intelligence
    try:
        data = build_financial_intelligence(user)
        base, sheet, trends = data["baseline"], data["balance_sheet"], data["charts"].get("trends") or {}
    except Exception:
        LOGGER.exception("Home's money panel could not be read")
        return {"error": True, "noticed": [], "uncounted": 0}
    states, month = base["metric_states"], base["reference_month"]
    status = lambda key: (states.get(key) or {}).get("status", "unavailable")
    row = lambda rows, label: next((item["amount"] for item in rows if item["label"] == label), None)

    def figure(label, key, period, url, missing, trend=None, amount=None, text=None):
        known = status(key) != "unavailable"
        return dict(label=label, amount=(base[key] if amount is None else amount) if known and text is None else None,
                    text=text if known else None, basis=BASIS.get(status(key), "") if known else "", period=period if known else "",
                    url=url, missing=missing, trend=trend if known and trend and trend.get("values") else None)

    spent = bool(data["summary"].get("transactions"))
    runway = base["liquid_runway_months"]
    card, invested = row(sheet["liabilities"], "Credit card liability"), row(sheet["assets"], "Investments")
    figures = [
        figure("Income a month", "monthly_income", "Usual month", "/settings/", "Add your monthly income", trends.get("income")),
        dict(label="Money out", amount=base["current_month_total_outflow"] if spent else None, text=None, basis=BASIS["observed"] if spent else "",
             period=f"{month}, so far" if month == f"{timezone.localdate():%B %Y}" else month, url="/dashboard/", missing="Add or import transactions",
             trend=trends.get("outflow") if spent and (trends.get("outflow") or {}).get("values") else None),
        figure("EMIs a month", "recurring_emi_burden", "Active loans", "/loans/", "Add a loan if you have one", trends.get("loan") if base["recurring_emi_burden"] else None),
        dict(label="Credit card dues", amount=card, text=None, basis=BASIS["observed"] if card else "", period="Latest balances" if card else "",
             url="/loans/#tab-credit-cards", missing="No card balance recorded", trend=None),
        dict(label="Investments", amount=invested or None, text=None, basis=BASIS["observed"] if invested else "", period="Latest recorded values" if invested else "",
             url="/investments/", missing="Add your investments", trend=None),
        figure("Emergency cushion", "liquid_runway_months", "Bank money ÷ essential costs", "/budgets/", "Add a bank balance and your costs",
               text=f"{runway:g} month{'' if runway == 1 else 's'}"),
    ]
    right = adds_up(sheet)
    if not right:
        LOGGER.error("Home balance sheet does not add up")
    old = spent and month != f"{timezone.localdate():%B %Y}"
    chart = {"labels": trends.get("labels") or [], "income": (trends.get("income") or {}).get("values") or [],
             "outflow": (trends.get("outflow") or {}).get("values") or []}
    return {"uncounted": uncounted_loans(data), "figures": figures, "trends": [item["trend"] and dict(item["trend"], name=item["label"]) for item in figures], "adds_up": right, "assets": sheet["assets"], "liabilities": sheet["liabilities"],
            "total_assets": sheet["total_assets"], "total_liabilities": sheet["total_liabilities"], "net_worth": sheet["net_worth"],
            "has_sheet": bool(sheet["total_assets"] or sheet["total_liabilities"]), "month": month, "old": old,
            "changed": _last_change(user), "chart": chart if len(chart["labels"]) > 1 else None, "noticed": noticed(data)}


def noticed(data: dict) -> list[dict]:
    """Plain observations worked out by fixed rules from the same figures, each with its reason and a link to the records
    behind it. Not advice, not a model's guess, and nothing is changed by reading one."""
    from alfred_ai.services.currency import money_text
    base, charts, found = data["baseline"], data["charts"], []
    known = lambda key: (base["metric_states"].get(key) or {}).get("status", "unavailable") != "unavailable"
    if known("liquid_runway_months") and known("liquid_cash") and 0 < base["liquid_runway_months"] < 3:
        found.append(dict(text=f"Your bank money covers about {base['liquid_runway_months']:g} months of essential costs.",
                          why=f"{money_text(_decimal(base['liquid_cash']))} in the bank against {money_text(_decimal(base['essential_monthly_outflow']))} of essential costs a month. Many people aim for three to six months.",
                          url="/expenses/#bankAccountsPanel", link="See the balances"))
    if known("loan_dti") and base["loan_dti"] >= 40:
        found.append(dict(text=f"EMIs take {base['loan_dti']:g}% of your monthly income.",
                          why=f"{money_text(_decimal(base['recurring_emi_burden']))} of EMIs against {money_text(_decimal(base['monthly_income']))} of income. Lenders often treat 40% as high.",
                          url="/loans/", link="See the loans"))
    change = ((charts.get("trends") or {}).get("outflow") or {}).get("change")
    if change and abs(change["percent"]) >= 10:
        values = charts["trends"]["outflow"]["values"]
        found.append(dict(text=f"Money out was {abs(change['percent']):.0f}% {'higher' if change['percent'] > 0 else 'lower'} in {change['month']} than in {change['against']}.",
                          why=f"{money_text(_decimal(values[-1]))} against {money_text(_decimal(values[-2]))}, from your confirmed transactions.",
                          url="/dashboard/", link="See each month"))
    if charts["category_labels"] and (charts.get("category_shares") or [0])[0] >= 25:
        found.append(dict(text=f"{charts['category_labels'][0]} is your biggest cost, at {charts['category_shares'][0]:.0f}% of money out.",
                          why=f"{money_text(_decimal(charts['category_values'][0]))} of {money_text(_decimal(charts['category_total']))} across every month you have recorded.",
                          url="/dashboard/", link="See every category"))
    review = data["summary"].get("history_review_required") or 0
    if review:
        found.append(dict(text="Some debits still need a category, so your totals may be low.",
                          why=f"{money_text(_decimal(review))} is held out of every total until you check it.",
                          url="/expenses/?classification=other#timelineFilterForm", link="Review them"))
    return found


def questions(user, panel: dict, life: list[dict]) -> list[str]:
    """Up to three questions worth asking, chosen by what this person has recorded. They only fill in the question box."""
    has = {row["key"]: not row["value"].startswith(("None", "No ")) for row in life}
    figures = {item["label"]: item["amount"] or item["text"] for item in panel.get("figures", [])}
    options = [("Where did most of my money go last month?", figures.get("Money out")),
               ("Which loan should I pay off first?", figures.get("EMIs a month")),
               ("How are my investments doing?", has.get("investments")),
               ("What is left to do before my trip?", has.get("travel")),
               ("What service does my vehicle need next?", has.get("vehicle"))]
    return ([text for text, ready in options if ready] or ["What can you help me with?", "How do I add a bank statement?"])[:3]
