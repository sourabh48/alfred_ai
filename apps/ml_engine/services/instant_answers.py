"""APP2-001 (owner 2026-12-03): common personal questions answered straight from ALFRED's services, with no model.

"How much did I spend this month?", "my balance", "next EMI", "bills due", "net worth", "goal progress", "next trip"…
Each figure is read from the same service its page uses (the canonical baseline, Budgets' month spend, the task bots), so
the answer equals the page and comes back in well under a second. Anything that asks for reasoning (why, should,
compare, forecast…) or matches nothing returns None and goes to the model as before. Read only; nothing is saved.
"""
import calendar
import re
from datetime import date, timedelta
from decimal import ROUND_CEILING, Decimal

from django.utils import timezone

from alfred_ai.services.currency import money_text

REASONING = re.compile(r"\b(?:why|should|would|could|compare|versus|vs|predict|forecast|reduce|cut|tips?|advice|if|"
                       r"afford|last|previous|average|next month|next year|explain|help me|"
                       r"statements?|periods?|transactions?|records?|documents?|save|saved|remember|told|said|notes?)\b", re.I)
MONTH_SPEND = re.compile(r"\b(?:spen[dt]|spending|expenses?)\b", re.I)
# Calendar sums and tax slabs were where the local model went wrong most (APP2-009 on qwen3.5:9b, 2026-12-04: 13 December
# 2026 called a Tuesday, 39 days for 40, the 87A rebate taken off income); ALFRED's own calendar and tax rules answer them.
_MONTH = "|".join(sorted({name.lower() for name in (*calendar.month_name[1:], *calendar.month_abbr[1:])} | {"sept"}, key=len, reverse=True))
DATE = re.compile(rf"\b(?:(?P<y>\d{{4}})-(?P<m>\d{{1,2}})-(?P<d>\d{{1,2}})|(?P<d2>\d{{1,2}})(?:st|nd|rd|th)?\s+(?:of\s+)?(?P<mon2>{_MONTH})\.?"
                  rf"(?:,?\s+(?P<y2>\d{{4}}))?|(?P<mon3>{_MONTH})\.?\s+(?P<d3>\d{{1,2}})(?:st|nd|rd|th)?(?:,?\s+(?P<y3>\d{{4}}))?)\b", re.I)
YEARS = re.compile(r"\b(?:fy|ay)\b|\b(?:19|20)\d{2}(?:-\d{2,4})?\b", re.I)  # "FY 2026-27" is a year, not the income
NOT_SALARY_TAX = re.compile(r"\b(?:gains?|shares?|stocks?|ltcg|stcg|capital|gst|property|crypto|interest|dividends?|tds|"
                            r"senior|pension|nri|non-resident|surcharge on)\b", re.I)
# Audit V9 (2026-12-09): "on food in the last 3 months", "at Swiggy" got no sources and the model refused; sums of the
# person's own records need no model.
_COUNT = {"one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "nine": 9, "twelve": 12}
SPEND_PERIOD = re.compile(r"\b(?:last|past|previous)\s+(?P<n>\d{1,2}|" + "|".join(_COUNT) + r")?\s*(?P<unit>days?|weeks?|months?|years?)\b", re.I)
SPEND_AT = re.compile(r"\b(?:at|from)\s+(?!(?i:my|the|an?|our|home|work|last|this|next|" + _MONTH + r")\b)(?P<name>[A-Za-z][\w&'.-]{1,40}(?:\s+[A-Z][\w&'.-]{1,40}){0,3})")
DATED = ("weekday", "days_until", "in_week", "age")
EMIS_LEFT = re.compile(r"\b(?:months?|emis?|instal+ments?)\b.*\b(?:left|remaining|to go)\b|\bhow many emis\b", re.I)
LOAN_WORD = re.compile(r"\b(?:loans?|emis?|instal+ments?)\b", re.I)
# 2026-12-17: alfred-q35b got "weeks until I have ₹X" right 2-5 times in 8; ALFRED counts it instead.
_RUPEES = r"(?:₹|rs\.?\s*|inr\s*)?(?P<{}>\d[\d,]*(?:\.\d+)?)"
SAVE_TIME = re.compile(r"\bhave\s+" + _RUPEES.format("have") + r"\b.*?\b(?:add|save|put (?:aside|away)|deposit)\s+" +
                       _RUPEES.format("per") + r"\s+(?:every|each|a|per)\s+(?P<unit>day|week|month)\b.*?\bhow (?:many|long)\b.*?"
                       r"\b(?:until|till|before|to (?:reach|have|get))\b\D*?" + _RUPEES.format("need"), re.I | re.S)
TIME_NOW = re.compile(r"^(?:hey\s+alfred[\s,]*)?(?:what(?:'s| is) the time|what time is it|tell me the time|time)(?:\s+(?:right\s+)?now)?\s*[?.!]*$", re.I)
INTENTS = (  # first match wins: specific before general
    ("today", re.compile(r"\bwhat(?:'s| is) (?:the )?(?:date )?today\s*[?.!]*$|\btoday'?s date\b|\bwhat (?:is the )?date is it\b|"
                         r"\bwhat day is (?:it )?today\b", re.I)),
    ("in_week", re.compile(r"\bin this week\b|\bwithin this week\b|\bthis week or\b", re.I)),
    ("weekday", re.compile(r"\bwhat day(?: of the week)? (?:is|was|will be|falls?)\b|\bwhich day(?: of the week)?\b", re.I)),
    # 2026-12-13: the trained 4B counted ages month by month ("220 years" for 18); ALFRED's calendar counts them.
    ("age", re.compile(r"\bhow old\b|\bwhat (?:is|was|will be) (?:his|her|their|my|the) age\b", re.I)),
    ("days_until", re.compile(r"\bhow many days\b|\bdays (?:left )?(?:until|till|to|before)\b", re.I)),
    ("income_tax", re.compile(r"\b(?:income tax|tax (?:on|for|payable|do i pay|will i pay|would i pay))\b", re.I)),
    ("briefing", re.compile(r"\bbriefing\b|\bwhat changed since yesterday\b", re.I)),
    ("next_emi", re.compile(r"\b(?:next|upcoming) emi\b|\bemi due\b|\bwhen is my (?:next )?emi\b|\bdays\b.*\bemi\b", re.I)),
    ("emi_total", re.compile(r"\bemis?\b", re.I)),
    ("bills_due", re.compile(r"\bbills?\b.*\bdue\b|\bdue this week\b|\bwhat(?:'s| is) due\b", re.I)),
    ("budget", re.compile(r"\bbudget\b", re.I)),
    ("month_spend", MONTH_SPEND),
    ("net_worth", re.compile(r"\bnet ?worth\b", re.I)),
    ("owed", re.compile(r"\bhow much do i owe\b|\bdebts?\b|\bloans? (?:outstanding|left|balance)\b|\boutstanding loans?\b|\bliabilit", re.I)),
    ("cash", re.compile(r"\b(?:bank )?balances?\b|\bcash\b|\bmoney (?:do i have|in (?:my )?bank)\b", re.I)),
    ("income", re.compile(r"\b(?:my )?(?:monthly )?(?:income|salary)\b(?! tax)", re.I)),  # not "income tax"
    ("goals", re.compile(r"\b(?:savings? )?goals?\b", re.I)),
    ("trip", re.compile(r"\b(?:next|upcoming) trip\b|\btrip (?:status|plan)\b", re.I)),
)
# An instant answer needs a question made only of its own words. One unknown word (a card, PPF, a bank's name, Messi, the
# Union budget) means it asks about something else, and a right-looking wrong figure is worse than the model's slower answer.
_PLAIN = set("""a an the my me i we our us mine is are was do does did have has had got be it so how much many what what's whats which when show tell
    give say check see please hey hi hello ok okay alfred now right currently current today today's todays this month week month's so far of in on for to at and
    with total all overall altogether left remaining still any there up add going doing remind""".split())
VOCABULARY = {name: _PLAIN | set(words.split()) for name, words in {
    "briefing": "briefing daily morning evening brief changed since yesterday latest news read",
    "next_emi": "next upcoming emi emis due payment loan loans pay date day days until till before",
    "emi_total": "emi emis monthly per every each month come comes pay paying loan loans",
    "budget": "budget budgets monthly month spent spend used use over under within",
    "month_spend": "spend spent spending expense expenses money category categories monthly " + " ".join(
        "food groceries grocery shopping bills utilities travel fuel health subscription subscriptions entertainment rent".split()),
    "net_worth": "net worth networth",
    "owed": "owe owed debt debts loan loans outstanding balance balances liability liabilities money",
    "cash": "bank account accounts balance balances cash money available",
    "income": "income salary monthly earn",
    "goals": "goal goals saving savings progress far close going doing track",
    "trip": "next upcoming trip trips plan status where saved day days until till",
}.items()}
DEFINITION = re.compile(r"^what(?:'s|\s+is|\s+are)\s+(?:an?\s.*|(?:net ?worth|debts?|cash|money|income|salary|emis?|(?:bank )?balance|budgets?|liabilit\w+)\s*[?.!]*)$", re.I)


def _about_own(name, query):
    """True when every word of the question belongs to this instant answer and it does not ask what a word means."""
    query = query.replace("\u2019", "'").strip()
    return not DEFINITION.match(query) and set(re.findall(r"[^\W_]+(?:'[^\W_]+)?", query.lower())) <= VOCABULARY[name]


BASELINE = {"cash": ("liquid_cash", "You hold {} in your bank accounts", "your bank balances in rupees", "/expenses/", "Spending"),
            "net_worth": ("net_worth", "Your net worth is {}", "your net worth", "/", "Home"),
            "owed": ("total_liabilities", "You owe {} in total", "your total debt", "/loans/", "Loans"),
            "income": ("monthly_income", "Your monthly income is {}", "your monthly income", "/settings/", "Settings"),
            "emi_total": ("recurring_emi_burden", "Your EMIs come to {} a month", "your monthly EMIs", "/loans/", "Loans")}


def intent(query):
    """The instant-answer kind for a short, plain personal question, or None (the model answers)."""
    if not isinstance(query, str) or len(query) > 120:
        return None
    if MONTH_SPEND.search(query) and (SPEND_PERIOD.search(query) or SPEND_AT.search(query)) and not REASONING.search(SPEND_PERIOD.sub(" ", query)) \
            and _about_own("month_spend", re.sub(r"\bthis year\b", " ", SPEND_PERIOD.sub(" ", SPEND_AT.sub(" ", query)), flags=re.I)):
        return "spend_range"
    if SAVE_TIME.search(query):  # before REASONING, which skips anything that says "save"
        return "save_time"
    if REASONING.search(query):
        return None
    if MONTH_SPEND.search(query) and not re.search(r"\bthis month\b|\bso far\b|\bmonth\b|\btoday\b|\bthis week\b", query, re.I) \
            and not re.search(r"\bbudget\b", query, re.I):
        return None  # "spend" with no period is ambiguous: the model asks
    if EMIS_LEFT.search(query) and LOAN_WORD.search(query):
        return "emis_left"  # audit V10: the EMI total never said how many were left
    from .affordability import AMOUNT
    for name, pattern in INTENTS:
        if not pattern.search(query) or (name in DATED and not DATE.search(query)) or (name in VOCABULARY and not _about_own(name, query)):
            continue
        if name == "income_tax" and (NOT_SALARY_TAX.search(query) or not AMOUNT.search(YEARS.sub(" ", DATE.sub(" ", query)))):
            continue
        return name
    return None


def _date(query, today):
    """The first written date; a date with no year is its next occurrence from today. None for an impossible date."""
    match = DATE.search(query)
    return None if match is None else _match_date(match, today)


def _dates(query, today):
    """Every written date in order, or None when any of them is impossible."""
    found = [_match_date(match, today) for match in DATE.finditer(query)]
    return None if None in found else found


def _match_date(match, today):
    parts = match.groupdict()
    month = parts["m"] or parts["mon2"] or parts["mon3"]
    if not month.isdigit():
        month = next(n for n in range(1, 13) if calendar.month_name[n].lower().startswith(month.lower()[:3]))
    day, year = int(parts["d"] or parts["d2"] or parts["d3"]), parts["y"] or parts["y2"] or parts["y3"]
    try:
        if year:
            return date(int(year), int(month), day)
    except ValueError:
        return None
    for ahead in range(9):  # 29 February comes back within eight years; 31 April never
        try:
            if (found := date(today.year + ahead, int(month), day)) >= today:
                return found
        except ValueError:
            pass
    return None


def _calendar(kind, query, today):
    """Today's date, a date's weekday, days until a date, or whether a date is in this Monday-to-Sunday week."""
    if kind == "today":
        from django.conf import settings
        return _reply(f"Today is {today:%A} {today.day} {today:%B %Y} ({settings.TIME_ZONE}).", [], "today")
    days = _dates(query, today)
    if not days:
        return None  # "31 February": the model explains
    day, text = days[0], f"{days[0].day} {days[0]:%B %Y}"
    if kind == "age":
        return _age(query, days, today)
    if kind == "days_until" and len(days) >= 2:  # "from 3 March to 17 March": between the two dates, not from today
        start, end = sorted(days[:2])
        gap = (end - start).days
        return _reply(f"{gap} day{'s' if gap != 1 else ''} ({gap // 7} weeks and {gap % 7} days) from {start:%A} {start.day} "
                      f"{start:%B %Y} to {end:%A} {end.day} {end:%B %Y}.", [], "days_between")
    if kind == "weekday":
        verb = "is" if day >= today else "was"
        return _reply(f"{text} {verb} a {day:%A}.", [], "weekday")
    if kind == "days_until":
        gap = (day - today).days
        answer = (f"{gap} day{'s' if gap != 1 else ''} from today ({today:%A} {today.day} {today:%B %Y}) to {day:%A} {text}."
                  if gap > 0 else "That is today." if gap == 0 else f"{text} was {-gap} day{'s' if gap != -1 else ''} ago.")
        return _reply(answer, [], "days_until")
    monday = today - timedelta(days=today.weekday())
    sunday = monday + timedelta(days=6)
    inside = monday <= day <= sunday
    return _reply(f"{'Yes' if inside else 'No'}: this week runs from Monday {monday.day} {monday:%B} to Sunday {sunday.day} "
                  f"{sunday:%B %Y}, and {text} is a {day:%A}{'' if inside else ' outside it'}.", [], "in_week")


def _age(query, days, today):
    """Age in whole years on the second date (or today) for someone born on the first; None when no birth year is written."""
    if not re.search(r"\b(?:19|20)\d{2}\b", query) or not re.search(r"\bborn\b|\bbirth", query, re.I):
        return None  # "how old will I be in May": the birth date is not in the question
    born, on = days[0], days[1] if len(days) > 1 else today
    if on < born:
        return None
    years = on.year - born.year - ((on.month, on.day) < (born.month, born.day))
    months = (on.year - born.year) * 12 + on.month - born.month - (on.day < born.day) - years * 12
    year, month = divmod(born.month - 1 + years * 12 + months, 12)
    year, month = born.year + year, month + 1
    rest = (on - date(year, month, min(born.day, calendar.monthrange(year, month)[1]))).days
    when = "today" if on == today else f"on {on.day} {on:%B %Y}"
    return _reply(f"{years} years old {when} ({years} years, {months} month{'s' if months != 1 else ''} and {rest} "
                  f"day{'s' if rest != 1 else ''} after being born on {born.day} {born:%B %Y}).", [], "age")


def _save_time(query):
    """Whole days, weeks or months of saving a fixed amount until a target; None when the figures make no sense."""
    found = SAVE_TIME.search(query)
    have, per, need = (Decimal(found.group(k).replace(",", "")) for k in ("have", "per", "need"))
    unit = found.group("unit").lower()
    if per <= 0:
        return None
    if have >= need:
        return _reply(f"No more {unit}s needed: you already have ₹{have:,} of the ₹{need:,}.", [], "save_time")
    count = ((need - have) / per).to_integral_value(rounding=ROUND_CEILING)  # the last part-week still has to happen
    plural = "s" if count != 1 else ""
    return _reply(f"{count} {unit}{plural}: ₹{need - have:,} is still needed, and ₹{per:,} a {unit} for {count} {unit}{plural} "
                  f"takes ₹{have:,} to ₹{have + count * per:,}, which reaches ₹{need:,}.", [], "save_time")


def _income_tax(query, today):
    """Tax on a stated income from ALFRED's dated tax rules (the Tax page's estimate); the assumptions are in the answer."""
    from .affordability import AMOUNT, SCALE
    from .tax_policy import TaxPolicyError, calculate_income_tax, default_financial_year
    number, unit = AMOUNT.search(YEARS.sub(" ", DATE.sub(" ", query))).groups()
    income = Decimal(number.replace(",", "")) * SCALE.get((unit or "").lower(), 1)
    regime = "old" if re.search(r"\bold regime\b", query, re.I) else "new"
    salary = not re.search(r"\b(?:business|freelanc\w*|professional|consult\w*|rental|rent)\b", query, re.I)
    try:
        result = calculate_income_tax(income, regime, financial_year=default_financial_year(today),
                                      income_type="salary" if salary else "ordinary")
    except (TaxPolicyError, ArithmeticError, ValueError):
        return None
    source = _source("tax-estimate", "/tax-optimizer/", {key: format(result[key], "f") for key in (
        "annual_income", "standard_deduction", "taxable_income", "base_tax", "rebate_87a", "rebate_marginal_relief",
        "surcharge", "cess", "final_tax")} | {"financial_year": result["financial_year"], "regime": regime})
    relief = result["rebate_87a"] + result["rebate_marginal_relief"]
    steps = [f"{'salary' if salary else 'income'} {money_text(income, 'INR')}"]
    if result["standard_deduction"]:
        steps.append(f"less the {money_text(result['standard_deduction'], 'INR')} standard deduction")
    steps.append(f"taxable {money_text(result['taxable_income'], 'INR')}, slab tax {money_text(result['base_tax'], 'INR')}")
    if relief:
        steps.append(f"less {money_text(relief, 'INR')} section 87A rebate{' and marginal relief' if result['rebate_marginal_relief'] else ''}")
    if result["surcharge"]:
        steps.append(f"plus {money_text(result['surcharge'], 'INR')} surcharge")
    if result["cess"]:
        steps.append(f"plus {money_text(result['cess'], 'INR')} cess")
    return _reply(f"Estimated income tax: {money_text(result['final_tax'], 'INR')} for {result['financial_year']} under the {regime} "
                  f"regime [tax-estimate] ({'; '.join(steps)}). Assumes a resident under 60 with no other deductions; "
                  "open Tax to add deductions or compare regimes.", [source], "income_tax")


def _reply(answer, sources, kind):
    return dict(answer=answer, provider="local_evidence", classification="owner_recorded_fact", financial_authority=False,
                grounding=f"instant_{kind}", sources=sources, narrative_withheld=False, context_omitted=0,
                memory_retrieval_available=None)


def _source(ref, url, data):
    return dict(ref=ref, classification="canonical_record", url=url, available=True, verified_at=None, data=data)


def _baseline(user, kind):
    from .canonical_evidence import baseline_source
    key, sentence, missing, url, page = BASELINE[kind]
    source = baseline_source(user) | {"ref": "canonical-finance"}
    value = source["data"]["amounts"][key]["amount"]
    if value is None and key in ("net_worth", "total_liabilities"):
        # The chat's evidence withholds balance-sheet totals, but Home shows them; the answer equals the page (audit V8,
        # 2026-12-09). Records in another currency stay out of both, as on Home.
        from apps.expenses.services.financial_intelligence import resolve_canonical_financial_baseline
        base = resolve_canonical_financial_baseline(user)
        if base["metric_states"][key]["status"] != "unavailable":
            value, source = base["decimal_amounts"][key], _source("home-balance-sheet", url, {key: base["decimal_amounts"][key]})
    if value is None:
        return _reply(f"ALFRED does not know {missing} yet: the records it needs are missing or in another currency. "
                      f"Open {page} to add them [canonical-finance].", [source], kind)
    text = sentence.format(money_text(Decimal(str(value)), "INR")) + f" [{source['ref']}]."
    if key == "monthly_income" and source["data"]["amounts"][key]["provenance"] == "reported_annual_ctc":
        text += " It is worked out from the yearly pay in Settings; your in-hand pay can differ."
    if key == "monthly_income" and source["data"]["amounts"][key]["evidence_status"] == "estimated":
        text += (" It is an estimate from money that keeps coming into your accounts, because ALFRED found no salary payment. "
                 "Add your income in Settings to make it exact.")
    if key == "net_worth":
        text += " It is your recorded assets minus your recorded debts; prices may be out of date."
    if key in ("net_worth", "total_liabilities"):
        from apps.expenses.services.financial_intelligence import resolve_canonical_financial_baseline
        if cards := resolve_canonical_financial_baseline(user)["unknown_cards"]:
            text += (f" ALFRED does not know what you owe on {', '.join(cards)}, so that is not counted and "
                     f"{'your real net worth may be lower' if key == 'net_worth' else 'you may owe more'}. Add the balance on Spending, under Bank accounts.")
    if source["ref"] == "home-balance-sheet":
        text += " As on Home: rupee records only; accounts and loans in other currencies are kept apart, not converted."
    return _reply(text, [source], kind)


def _month_spend(user, query, today):
    from apps.budgets.services.budget_intelligence import plan_spend_by_category
    from apps.expenses.models import Expense
    if re.search(r"\bthis week\b", query, re.I):  # Monday to today; the dates are in the answer
        start, period, ref = today - timedelta(days=today.weekday()), "this week", "week-spend"
    elif re.search(r"\btoday\b", query, re.I) and not re.search(r"\bmonth\b", query, re.I):
        start, period, ref = today, "today", "day-spend"
    else:
        start, period, ref = today.replace(day=1), "this month", "month-spend"
    kind = ref.replace("-", "_")
    spent = plan_spend_by_category(user, "INR", start, today)  # the Budgets page's spend (rupees; FIN-15)
    labels = dict(Expense.CATEGORY_CHOICES)
    asked = [key for key, label in labels.items() if re.search(rf"\b{re.escape(label.split()[0])}\b|\b{key}\b", query, re.I)]
    data = {"from": start.isoformat(), "to": today.isoformat(), "by_category": {k: format(v, "f") for k, v in spent.items()}}
    source = _source(ref, "/budgets/", data)
    if asked:
        parts = [f"{labels[key]} {money_text(spent.get(key, Decimal('0')), 'INR')}" for key in asked]
        return _reply(f"Spent {period} ({start:%d %b} to {today:%d %b}): {', '.join(parts)} [{ref}].", [source], kind)
    total = sum(spent.values(), Decimal("0"))
    top = sorted(spent.items(), key=lambda item: (-item[1], item[0]))[:3]
    text = f"You have spent {money_text(total, 'INR')} {period} ({start:%d %b} to {today:%d %b}) [{ref}]."
    if top:
        text += " Largest: " + ", ".join(f"{labels.get(key, key)} {money_text(amount, 'INR')}" for key, amount in top) + "."
    return _reply(text + " Rupee spends only, as on Budgets; rent is counted once a month.", [source], kind)


def _months_back(day, months):
    month = day.month - 1 - months
    year, month = day.year + month // 12, month % 12 + 1
    return day.replace(year=year, month=month, day=min(day.day, calendar.monthrange(year, month)[1]))


def _spend_range(user, query, today):
    from django.db.models import Q
    from apps.expenses.models import Expense
    from apps.expenses.services.cashflow_treatment import variable_spend_rows
    match, end = SPEND_PERIOD.search(query), today
    if match:
        raw, unit = (match["n"] or "").lower(), match["unit"].lower().rstrip("s")
        n = int(raw) if raw.isdigit() else _COUNT.get(raw, 0)
        if not n and unit == "month":  # "last month": the whole previous calendar month
            end = today.replace(day=1) - timedelta(days=1)
            start = end.replace(day=1)
        else:
            n = max(n, 1)
            start = (today - timedelta(days=n - 1) if unit == "day" else today - timedelta(weeks=n) + timedelta(days=1) if unit == "week"
                     else _months_back(today, n * (12 if unit == "year" else 1)) + timedelta(days=1))
    elif re.search(r"\bthis week\b", query, re.I):
        start = today - timedelta(days=today.weekday())
    elif re.search(r"\bthis month\b", query, re.I):
        start = today.replace(day=1)
    elif re.search(r"\bthis year\b", query, re.I):
        start = today.replace(month=1, day=1)
    else:  # no period: every record
        first = Expense.objects.filter(user=user).order_by("transaction_date").values_list("transaction_date", flat=True).first()
        start = min(first or today, today)
    labels = dict(Expense.CATEGORY_CHOICES)
    at = SPEND_AT.search(query)
    shop = at["name"].strip(" .?!") if at and at["name"].lower() not in labels else None
    rows = Expense.objects.in_rupee_totals().filter(user=user, transaction_date__gte=start, transaction_date__lte=end, direction="debit")
    if shop:
        rows = rows.filter(Q(merchant__icontains=shop) | Q(counterparty__icontains=shop) | Q(description__icontains=shop))
    spent = {}
    for expense, amount in variable_spend_rows(rows, monthly_housing=user.rupee_rent_or_emi):  # as Budgets counts it
        spent[expense.category] = spent.get(expense.category, Decimal("0")) + amount
    asked = [key for key, label in labels.items() if re.search(rf"\b{re.escape(label.split()[0])}\b|\b{key}\b", SPEND_AT.sub(" ", query), re.I)]
    data = {"from": start.isoformat(), "to": end.isoformat(), "merchant": shop, "by_category": {k: format(v, "f") for k, v in spent.items()}}
    source = _source("spend-range", "/expenses/", data)
    where = f" at {shop}" if shop else ""
    dates = f"{start:%d %b %Y} to {end:%d %b %Y}"
    if asked:
        parts = [f"{labels[key]} {money_text(spent.get(key, Decimal('0')), 'INR')}" for key in asked]
        text = f"Spent{where} from {dates}: {', '.join(parts)} [spend-range]."
    else:
        text = f"You spent {money_text(sum(spent.values(), Decimal('0')), 'INR')}{where} from {dates} [spend-range]."
    text += " Rupee spends only, as on Budgets; transfers, investments and EMIs are not spending."
    if user.rupee_rent_or_emi and (not asked or "rent" in asked):  # left out above, so a month here is smaller than on Money
        text += f" The {money_text(user.rupee_rent_or_emi, 'INR')} a month for rent in your profile is counted apart."
    return _reply(text, [source], "spend_range")


def _budget(user, today):
    from apps.budgets.services.budget_intelligence import budget_spent, current_budget_plan
    plan = current_budget_plan(user, today=today)
    if plan is None or not plan.inflation_adjusted:
        return _reply("You have no budget for this month yet. Open Budgets to set one.", [], "budget")
    spent = budget_spent(plan, today=today)
    currency = plan.currency or "INR"
    source = _source("budget", "/budgets/", {"budget": format(plan.inflation_adjusted, "f"),
                                              "spent": None if spent is None else format(spent, "f")})
    if spent is None:
        return _reply("ALFRED could not read this budget's month. Open Budgets to check it [budget].", [source], "budget")
    left = plan.inflation_adjusted - spent
    return _reply(f"Budget: {money_text(spent, currency)} of {money_text(plan.inflation_adjusted, currency)} spent; "
                  + (f"{money_text(left, currency)} left [budget]." if left >= 0 else f"{money_text(-left, currency)} over [budget]."),
                  [source], "budget")


def _bills(user, today, kind):
    from . import task_bots
    if kind == "next_emi":
        items = task_bots.emis_due(user, today, days=31)
        source = _source("loans", "/loans/", {"items": [item["title"] for item in items]})
        if not items:
            return _reply("No EMI is due in the next month from your active loans [loans].", [source], kind)
        return _reply(f"{items[0]['title']} [loans]. {items[0]['detail']}", [source], kind)
    items = task_bots.bills_due(user, today, days=7)
    saved = [item for item in items if item["id"].startswith("bill:")]
    owed = [item for item in items if item not in saved]  # EMIs and card statements, both on Loans
    sources = [_source("loans", "/loans/", {"items": [item["title"] for item in owed]}), _source("bills", "/bills/", {"items": [item["title"] for item in saved]})]
    if not items:
        return _reply("No EMI or card payment [loans] and no saved bill [bills] is due in the next 7 days.", sources, kind)
    parts = (["; ".join(item["title"] for item in owed) + " [loans]." + (" EMI dates are estimated from your payments; check each lender's schedule."
              if any(item["id"].startswith("loan:") for item in owed) else "")] if owed else []) + (["; ".join(item["title"] for item in saved) + " [bills]."] if saved else [])
    return _reply("Due in the next 7 days: " + " ".join(parts), [source for source, used in zip(sources, (owed, saved)) if used], kind)


def _emis_left(user):
    # The phone always asks in the general scope, where the model has no loan records, so this is answered here.
    from apps.expenses.services.financial_intelligence import _serialize_loans
    from apps.loans.models import Loan
    loans = [loan for loan in Loan.objects.filter(user=user, is_active=True).order_by("start_date", "id")
             if loan.current_status == "active"]
    # The same rows the Loans table reads, so the chat's months left equal the page's (balance, rate and EMI).
    rows = [f"{'Loan' if row['loan_type'] == 'other' else row['loan_type_label']}"
            f"{' from ' + row['lender'] if row['lender'] else ''}: "
            + (f"{row['months_remaining']} EMIs left, " if row['months_remaining'] is not None else "the EMI never repays it at this rate, ")
            + f"{money_text(row['emi'], row['currency'])} a month"
            for row in _serialize_loans([loan for loan in loans if loan.is_confirmed], timezone.localdate())]
    source = _source("loans", "/loans/", {"loans": rows})
    waiting = len(loans) - len(rows)
    note = (f" {waiting} loan{'s are' if waiting > 1 else ' is'} waiting for your review on Loans and not counted."
            if waiting else "")
    if not rows:
        return _reply("You have no active reviewed loan, so no EMIs are left [loans]." + note, [source], "emis_left")
    return _reply("; ".join(rows) + " [loans]. As on Loans: worked out from each balance, rate and EMI; the lender's "
                  "statement is final." + note, [source], "emis_left")


def _goals(user, today):
    from apps.budgets.models import SavingsGoal
    from apps.budgets.money import goal_progress
    rows = []
    for goal in SavingsGoal.objects.filter(user=user).order_by("target_date", "id")[:5]:
        progress = goal_progress(goal.target_amount, goal.saved_amount, goal.target_date, today)
        rows.append(f"{goal.name}: {money_text(goal.saved_amount, goal.currency)} of {money_text(goal.target_amount, goal.currency)} "
                    f"({progress['percent']}%)")
    source = _source("goals", "/budgets/", {"goals": rows})
    return _reply(("Your goals: " + "; ".join(rows) + " [goals].") if rows else
                  "You have no savings goals yet. Open Budgets to add one [goals].", [source], "goals")


def _trip(user, today):
    from apps.mobility.services.travel.proactive import upcoming_steps
    steps = upcoming_steps(user, today)
    source = _source("trips", "/mobility/", {"steps": [f"{step['trip']}: {step['title']}" for step in steps[:5]]})
    if not steps:
        return _reply("No saved trip is coming up. Open Travel to plan one [trips].", [source], "trip")
    trip = steps[0]["trip"]
    todo = [step["title"] for step in steps if step["trip"] == trip][:3]
    return _reply(f"Next trip: {trip}. Next steps: {'; '.join(todo)} [trips].", [source], "trip")


def _briefing(user, today):
    from alfred_ai.services.briefing import as_text, build
    lines = build(user, today)
    source = _source("briefing", "/", {"lines": [f"{line['section']}: {line['text']}" for line in lines]})
    if not lines:
        return _reply("Nothing needs you today: no review, bill, reminder, alert or trip step is due [briefing].", [source], "briefing")
    return _reply(f"Today's briefing [briefing]:\n{as_text(lines)}", [source], "briefing")


def instant_answer(user, query, today=None):
    """A cited answer from ALFRED's own figures, or None when the question needs the model."""
    from .quick_maths import quick_maths
    if isinstance(query, str) and TIME_NOW.match(query.strip()):
        now = timezone.localtime()
        return _reply(f"It is {now.hour % 12 or 12}:{now:%M} {'am' if now.hour < 12 else 'pm'}.", [], "time")
    if worked := quick_maths(query):
        return _reply(worked, [], "maths")
    kind = intent(query)
    if kind is None:
        from .home_control import answer as home  # "is the hall light on?": read from the person's own Home Assistant
        said = home(user, query)
        return _reply(said, [], "home") if said else None
    today = today or timezone.localdate()
    if kind in ("today", *DATED):
        return _calendar(kind, query, today)
    if kind == "income_tax":
        return _income_tax(query, today)
    if kind == "save_time":
        return _save_time(query)
    if kind in BASELINE:
        return _baseline(user, kind)
    if kind == "briefing":
        return _briefing(user, today)
    if kind == "spend_range":
        return _spend_range(user, query, today)
    if kind == "month_spend":
        return _month_spend(user, query, today)
    if kind == "budget":
        return _budget(user, today)
    if kind == "emis_left":
        return _emis_left(user)
    if kind in ("next_emi", "bills_due"):
        return _bills(user, today, kind)
    return _goals(user, today) if kind == "goals" else _trip(user, today)
