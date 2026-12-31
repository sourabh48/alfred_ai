from __future__ import annotations

from collections import defaultdict
from datetime import date, timedelta
from decimal import Decimal, ROUND_HALF_UP
from statistics import median
import re

from django.utils import timezone

from apps.expenses.models import Expense
from apps.expenses.services.statement_import import CREDIT_CARD_KEYWORDS, INVESTMENT_KEYWORDS
from apps.users.models import IncomeBasis


SALARY_KEYWORDS = (
    "SALARY",
    "PAYROLL",
    "PAYDAY",
    "MONTHLY PAY",
    "WAGES",
    "STIPEND",
    "EMPLOYER",
)
NON_SALARY_CREDIT_KEYWORDS = (
    "REFUND",
    "REVERSAL",
    "CASHBACK",
    "INTEREST",
    "REWARD",
    "REWARDS",
    "TRANSFER",
    "SELF",
    "REIMBURSE",
    "REIMB",
    "UPI",
)
NON_SALARY_CATEGORIES = {"transfer", "loan", "investment", "credit_card"}
# These credits are never pay, whatever else their text says.
NEVER_PAY_RE = re.compile(
    r"REFUND|REVERSAL|REVERSED|CASHBACK|REDEMPTION|LOANS?\W+DISBURS|SALARY\W+(?:ADVANCE\W+)?LOANS?\b(?!\W+(?:RECOVERY|DEDUCT|EMI|ADJ))|PAYDAY\W+LOAN"
    r"|LOANS?\W+(?:AGAINST|ON|FROM)\W+(?:SALARY|EMPLOYER)"
)
# Lenders, brokers and card issuers can also be employers, so a credit that says salary still counts.
# Statement text runs words together, so only STOCK and MF need edges.
NOT_PAY_UNLESS_SALARY_RE = re.compile(
    r"LOAN|\bSTOCKS?\b|MF\b|"
    + "|".join(re.escape(word) for word in (*INVESTMENT_KEYWORDS, *CREDIT_CARD_KEYWORDS) if word.strip() not in {"STOCK", "MF"})
)
# Money sent to a salary account says where it landed, not what it was.
SALARY_ACCOUNT_RE = re.compile(r"SALARY\W*(?:A/?C|ACC(?:OUN)?T)\b")
# A lender's disbursal is not pay, but pensions and commissions are paid out in the same words.
PAID_OUT_INCOME_RE = re.compile(r"PENSION|COMMISSION|INCENTIVE|HONORARIUM")
# Older salary credits may belong to a job that has ended.
SALARY_EVIDENCE_MAX_AGE = timedelta(days=92)
# A payer this far behind the newest credit has stopped; paydays can shift by a few days each month.
ACTIVE_PAYER_GAP = timedelta(days=45)
# Pay within this many days of a payday belongs to it (a salary split in two); a later credit is the next month's pay,
# even when a holiday moves both paydays into one calendar month.
PAY_CYCLE_DAYS = 24
PAY_CYCLES = 3
# Pay from an old and a new job overlaps for a month or two, so real second jobs need longer.
CONCURRENT_JOB_MONTHS = 3
# Confirmed income divided by salary credits. Take-home sits well below gross, but credits
# far above a confirmed income are not explained by deductions, so that side is narrow.
INCOME_AGREEMENT_RATIO = (0.9, 1.8)
EMPLOYER_NOISE_TOKENS = {
    "BANK",
    "PAYMENT",
    "CREDIT",
    "ACCOUNT",
    "TRANSFER",
    "SALARY",
    "PAYROLL",
    "EMPLOYER",
    "PRIVATE",
    "PVT",
    "LIMITED",
    "LTD",
}


def is_never_pay(item) -> bool:
    """Statement import files refunds and redemptions as income too, so read the text as well as the category."""
    if item.category in NON_SALARY_CATEGORIES:
        return True
    text = " ".join(str(value or "") for value in (item.company_name, item.counterparty, item.merchant, item.description, item.raw_description)).upper()
    if NEVER_PAY_RE.search(text):
        return True
    described = SALARY_ACCOUNT_RE.sub(" ", text)
    lender_text = NOT_PAY_UNLESS_SALARY_RE.search(text) or ("DISBURS" in text and not PAID_OUT_INCOME_RE.search(text))
    return bool(lender_text) and not any(keyword in described for keyword in SALARY_KEYWORDS)


def build_employment_income_signals(*, user, latest_resume=None, profile=None, today: date | None = None) -> dict:
    today = today or timezone.localdate()
    resume_payload = (latest_resume.extracted_payload or {}) if latest_resume and latest_resume.parser_status == "parsed" else {}
    resume_employer = str(
        resume_payload.get("current_company")
        or resume_payload.get("company")
        or ""
    ).strip()
    credits = list(
        Expense.objects.in_rupee_totals().filter(user=user, direction="credit", transaction_date__lte=today)
        .only(
            "id",
            "amount",
            "merchant",
            "company_name",
            "counterparty",
            "description",
            "raw_description",
            "transaction_date",
            "category",
        )
        .order_by("-transaction_date", "-id")[:240]
    )
    own_names = {_normalize_employer_key(name) for name in (user.get_full_name(), user.username) if name}
    salary_candidates = _build_salary_credit_candidates(credits, own_names)
    current_salaries = _current_salary_candidates(salary_candidates, today)
    best_salary_signal = current_salaries[0] if current_salaries else None

    # FIN-15: only rupee (or not recorded) amounts feed rupee income; nothing is converted.
    # Money is worked in Decimal paise, half-up as in the financial baseline (audit B4); the API keeps its numbers.
    profile_last_salary = _money(getattr(profile, "rupee_last_salary", 0))
    reported_value = _money(getattr(user, "rupee_monthly_income", 0)) or profile_last_salary
    variable_income = _money(getattr(user, "rupee_variable_income", 0))
    observed_salary = _money(sum((Decimal(str(item["monthly_amount"])) for item in current_salaries), Decimal("0")))
    reported_mode = _reported_income_mode(reported_value, user.monthly_income_basis)
    # An employer outlasts the 92-day rule for amounts: statements imported months ago still name who pays you.
    last_payer = best_salary_signal or next((item for item in salary_candidates if item["described_as_salary"] and item["employer"]), None)
    entered_take_home = _money(getattr(user, "rupee_take_home_monthly", 0))
    bonus = Decimal(str(getattr(user, "rupee_annual_bonus", 0) or 0))
    take_home = (take_home_from_ctc(max(reported_value - bonus, Decimal("0")), today=today)
                 # Only a salaried CTC has PF and professional tax; a freelancer's yearly income does not.
                 if reported_mode == "annual_ctc" and not entered_take_home and (resume_employer or last_payer) else None)
    reported_monthly_equivalent = {  # what the person says lands each month wins over the estimate
        "annual_ctc": entered_take_home or (_money(take_home["monthly"]) if take_home else _money(reported_value / 12)),
        "monthly": reported_value,
    }.get(reported_mode, Decimal("0"))
    # Credits are judged against CTC/12 as before: real in-hand pay lands between the estimate and that, inside the band.
    income_conflict = _income_conflict(float(observed_salary), float(_money(reported_value / 12) if reported_mode == "annual_ctc"
                                       and not entered_take_home else reported_monthly_equivalent))
    # A confirmed income is never silently replaced by what the credits suggest.
    salary_monthly = Decimal("0") if income_conflict else observed_salary
    monthly_cash_income = salary_monthly or reported_monthly_equivalent
    annualized_compensation = reported_value if reported_mode == "annual_ctc" else monthly_cash_income * 12

    current_employer = resume_employer or str(last_payer.get("employer", "") if last_payer else "").strip()
    employer_source = "resume" if resume_employer else (
        "salary_credit" if best_salary_signal else "salary_credit_last_seen" if last_payer else "not_evidenced")
    salary_source = "salary_credits" if salary_monthly else {
        "annual_ctc": "reported_annual_ctc", "monthly": "reported_monthly_income", "unconfirmed": "reported_income_unconfirmed",
    }.get(reported_mode, "not_evidenced")
    source_summary = _build_source_summary(
        employer=current_employer,
        employer_source=employer_source,
        salary_source=salary_source,
        salary_signal=best_salary_signal,
        reported_mode=reported_mode,
        income_conflict=income_conflict,
        stale_salary_signal=None if current_salaries or not salary_candidates else salary_candidates[0],
    )

    return {
        "current_employer": current_employer,
        "current_employer_source": employer_source,
        "monthly_cash_income": float(monthly_cash_income),
        "annualized_compensation": float(annualized_compensation),
        "income_is_take_home": reported_mode != "annual_ctc",  # a month's pay x 12 is after PF and tax; a CTC is before them
        "variable_income": float(variable_income),
        "reported_income": {
            "value": float(reported_value),
            "mode": reported_mode,
            "monthly_equivalent": float(reported_monthly_equivalent),
        },
        "salary_signal_count": len(current_salaries),
        "salary_credit_signal": best_salary_signal,
        "income_conflict": income_conflict,
        "source_summary": source_summary,
    }


def _build_salary_credit_candidates(credits: list[Expense], own_names=frozenset()) -> list[dict]:
    buckets: dict[str, dict] = defaultdict(
        lambda: {
            "employer": "",
            "months": set(),
            "days": [],
            "keyword_hits": 0,
            "items": [],
        }
    )

    for item in credits:
        amount = _money(item.amount)
        if is_never_pay(item):
            continue
        raw_text = " ".join(
            str(value or "")
            for value in [
                item.company_name,
                item.counterparty,
                item.merchant,
                item.description,
                item.raw_description,
            ]
            if value
        ).upper()
        if not raw_text:
            continue
        has_salary_keyword = any(keyword in raw_text for keyword in SALARY_KEYWORDS)
        if amount < 10000 and not has_salary_keyword:  # a small part of a split salary still counts
            continue
        has_non_salary_marker = any(keyword in raw_text for keyword in NON_SALARY_CREDIT_KEYWORDS)
        if has_non_salary_marker and not has_salary_keyword:
            continue
        employer = _extract_employer_label(item, raw_text, own_names)
        if not employer:
            continue

        key = _normalize_employer_key(employer)
        bucket = buckets[key]
        bucket["employer"] = employer
        bucket["months"].add((item.transaction_date.year, item.transaction_date.month))
        bucket["days"].append(item.transaction_date.day)
        if has_salary_keyword:
            bucket["keyword_hits"] += 1
        bucket["items"].append(
            {
                "id": item.id,
                "amount": float(amount),
                "transaction_date": item.transaction_date.isoformat(),
                "merchant": item.merchant or item.company_name or item.counterparty or "",
            }
        )

    candidates: list[dict] = []
    for bucket in buckets.values():
        amounts = _pay_cycle_totals(bucket["items"])[-PAY_CYCLES:]
        # Two paydays far apart (a bonus, or new pay) do not say which is usual, so the lower one stands until a third.
        unclear = len(amounts) == 2 and max(amounts) > min(amounts) * Decimal("1.2")
        monthly_amount = float(min(amounts) if unclear else _money(median(amounts)))
        if monthly_amount < 10000:
            continue
        months_count = len(bucket["months"])
        variability = (float(max(amounts) - min(amounts)) / max(monthly_amount, 1)) if len(amounts) > 1 else 0.0
        day_span = (max(bucket["days"]) - min(bucket["days"])) if len(bucket["days"]) > 1 else 0
        score = 0
        if bucket["keyword_hits"]:
            score += 3
        if months_count >= 2:
            score += 2
        if months_count >= 3:
            score += 1
        if variability <= 0.2:
            score += 2
        elif variability <= 0.35:
            score += 1
        if day_span <= 6:
            score += 1
        if monthly_amount >= 25000:
            score += 1

        # One credit proves nothing unless its own text says it is salary.
        if score < 4 or not (bucket["keyword_hits"] or months_count > 1):
            continue

        confidence = min(0.95, 0.35 + (0.08 * bucket["keyword_hits"]) + (0.1 * min(months_count, 4)) + (0.12 if variability <= 0.2 else 0.04))
        candidates.append(
            {
                "employer": bucket["employer"],
                "monthly_amount": round(monthly_amount, 2),
                "months_observed": months_count,
                "months": sorted(f"{year}-{month:02d}" for year, month in bucket["months"]),
                "last_credit": max(item["transaction_date"] for item in bucket["items"]),
                "described_as_salary": bool(bucket["keyword_hits"]),
                "transactions_observed": len(bucket["items"]),
                "confidence": round(confidence, 3),
                "supporting_transactions": bucket["items"][:6],
            }
        )

    candidates.sort(
        key=lambda item: (
            float(item["confidence"]),
            int(item["months_observed"]),
            float(item["monthly_amount"]),
        ),
        reverse=True,
    )
    return candidates


def _pay_cycle_totals(items: list[dict]) -> list[Decimal]:
    """One payer's credits added up per payday, oldest first."""
    cycles: list[list] = []
    for item in sorted(items, key=lambda row: row["transaction_date"]):
        day = date.fromisoformat(item["transaction_date"])
        if not cycles or (day - cycles[-1][0]).days >= PAY_CYCLE_DAYS:
            cycles.append([day, Decimal("0")])
        cycles[-1][1] += _money(item["amount"])
    return [total for _, total in cycles]


def _current_salary_candidates(candidates: list[dict], today: date) -> list[dict]:
    cutoff = (today - SALARY_EVIDENCE_MAX_AGE).isoformat()
    recent = [item for item in candidates if item["last_credit"] >= cutoff]
    if not recent:
        return []
    newest = max(date.fromisoformat(item["last_credit"]) for item in recent)
    active = [item for item in recent if newest - date.fromisoformat(item["last_credit"]) <= ACTIVE_PAYER_GAP]
    # A lone credit may be a bonus or stipend, so it waits until any recurring pay has stopped.
    pool = [item for item in active if item["months_observed"] > 1] or active
    payers = [item for item in pool if item["described_as_salary"]] or pool
    primary = max(payers, key=lambda item: item["monthly_amount"])
    return [primary, *(
        item for item in active
        if item is not primary and item["described_as_salary"]
        and len(set(item["months"]) & set(primary["months"])) >= CONCURRENT_JOB_MONTHS
    )]


def _money(value) -> Decimal:
    return Decimal(str(value or 0)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


def _income_conflict(observed_salary: float, reported_monthly: float) -> dict | None:
    if not observed_salary or not reported_monthly:
        return None
    low, high = INCOME_AGREEMENT_RATIO
    if low <= reported_monthly / observed_salary <= high:
        return None
    return {
        "salary_monthly": observed_salary,
        "reported_monthly": reported_monthly,
        "message": (
            f"Recent salary credits of about \u20b9{observed_salary:,.0f} a month differ from your confirmed income of "
            f"\u20b9{reported_monthly:,.0f} a month. ALFRED keeps using your confirmed income; update it in Settings if it has changed."
        ),
    }


# "NEFT CR-<ref>-TATA CONSULTANCY SER CITIN0123 VICES LIMITED-<beneficiary>-..." (owner statement, 2026-11-20): the remitter
# is the third part; statement wrapping can put a reference inside a word, which is dropped and the word rejoined.
BANK_CREDIT_RE = re.compile(r"\b(?:NEFT|RTGS|IMPS)\s*CR\s*-\s*[^-]*-\s*([^-]{3,120})-")
ORGANISATION_WORDS = {"SERVICES", "TECHNOLOGIES", "CONSULTANCY", "CONSULTING", "SOLUTIONS", "SYSTEMS", "SOFTWARE", "LIMITED",
                      "PRIVATE", "INFOTECH", "CORPORATION", "INDUSTRIES", "ENTERPRISES", "INTERNATIONAL"}


def _bank_credit_remitter(raw_text: str) -> str:
    match = BANK_CREDIT_RE.search(raw_text)
    if not match:
        return ""
    tokens = [token for token in match.group(1).split() if not any(char.isdigit() for char in token)]
    joined = []
    for token in tokens:
        if joined and joined[-1] + token in ORGANISATION_WORDS:
            joined[-1] += token
        else:
            joined.append(token)
    return " ".join(joined)


def _extract_employer_label(item: Expense, raw_text: str, own_names=frozenset()) -> str:
    # The statement often names the account holder, who is never their own employer.
    for value in (item.company_name, item.counterparty, item.merchant, _bank_credit_remitter(raw_text)):
        label = _clean_employer_label(value)
        if label and _normalize_employer_key(label) not in own_names:
            return label

    field_match = re.search(
        r"\b(?:SALARY|PAYROLL|EMPLOYER|CREDIT)\b[\s:/-]+([A-Z][A-Z0-9&.,'() -]{2,80})",
        raw_text,
    )
    if field_match:
        label = _clean_employer_label(field_match.group(1))
        if label:
            return label

    return ""


def _clean_employer_label(value: str) -> str:
    text = re.sub(r"\s+", " ", str(value or "").replace("/", " ").replace("-", " ").strip())
    if not text:
        return ""
    upper = text.upper()
    if upper in {"SELF", "TRANSFER"}:
        return ""
    if len(upper.split()) == 1 and upper in EMPLOYER_NOISE_TOKENS:
        return text.title()

    parts = []
    for token in re.sub(r"[^A-Z0-9& ]", " ", upper).split():
        if len(token) <= 1:
            continue
        if token in EMPLOYER_NOISE_TOKENS and parts:
            continue
        parts.append(token)
        if len(parts) >= 4:
            break
    return " ".join(parts).title()[:120]


def _normalize_employer_key(value: str) -> str:
    return re.sub(r"\s+", " ", re.sub(r"[^A-Z0-9 ]", " ", str(value or "").upper())).strip()


# India salary structure (owner check 2026-11-20: CTC 6,72,000 lands as about 49,000 a month). Under the Code on Wages, in
# force from 21 November 2025, basic wages are at least half of pay; PF is 12% of basic from the employee and again from the
# employer inside CTC; most states charge professional tax of 200 a month; income tax comes from ALFRED's verified rules.
BASIC_SHARE, PF_RATE, PROFESSIONAL_TAX_MONTHLY = Decimal("0.50"), Decimal("0.12"), Decimal("200")
# Gratuity provision inside CTC: 15/26 of a month's basic a year = 4.81% of basic (owner formula 2026-11-20). Insurance, employer
# NPS and a PF wage cap vary by employer and are unknown here; the person's entered in-hand pay overrides the estimate.
GRATUITY_RATE = Decimal("0.0481")


def take_home_from_ctc(annual_ctc, *, today: date) -> dict:
    """Estimated monthly in-hand pay for an Indian salaried annual CTC, with the parts it subtracts."""
    from apps.ml_engine.services.tax_policy import calculate_income_tax, default_financial_year
    ctc = Decimal(str(annual_ctc))
    pf = (ctc * BASIC_SHARE * PF_RATE).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)  # a year, from each side
    gratuity = (ctc * BASIC_SHARE * GRATUITY_RATE).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    gross = ctc - pf - gratuity  # employer PF and gratuity are part of CTC but never paid out monthly
    tax = calculate_income_tax(gross, "new", financial_year=default_financial_year(today))["final_tax"]
    monthly = ((gross - pf - tax) / 12 - PROFESSIONAL_TAX_MONTHLY).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    return {"monthly": max(monthly, Decimal("0.00")), "employee_pf_monthly": (pf / 12).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP),
            "employer_pf_monthly": (pf / 12).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP),
            "gratuity_monthly": (gratuity / 12).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP),
            "professional_tax_monthly": PROFESSIONAL_TAX_MONTHLY, "income_tax_monthly": (tax / 12).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)}


def _reported_income_mode(reported_value: float, basis: str) -> str:
    """The owner states the period; an amount's size never decides it."""
    if reported_value <= 0:
        return "absent"
    if basis == IncomeBasis.UNCONFIRMED:
        return "unconfirmed"
    # The period also covers a career-profile income used when no income is entered in Settings.
    return "annual_ctc" if basis == IncomeBasis.ANNUAL else "monthly"


def _build_source_summary(
    *,
    employer: str,
    employer_source: str,
    salary_source: str,
    salary_signal: dict | None,
    reported_mode: str,
    income_conflict: dict | None,
    stale_salary_signal: dict | None,
) -> str:
    parts = []
    if income_conflict:
        parts.append(income_conflict["message"])
    if stale_salary_signal:
        parts.append(f"Salary credits last seen on {stale_salary_signal['last_credit']} are too old to set your current income.")
    if employer:
        parts.append(
            f"Current employer is inferred as {employer} from {employer_source.replace('_', ' ')}."
        )
    if salary_signal and not income_conflict:
        parts.append(
            f"Recurring credit history suggests monthly salary cash-in of INR {salary_signal['monthly_amount']:,.0f} across {salary_signal['months_observed']} month(s)."
        )
    elif income_conflict:
        pass  # Its message above already says which income is in use.
    elif salary_source == "reported_annual_ctc":
        parts.append("Monthly cash income falls back to the reported annual CTC because no recurring salary credit pattern is evidenced yet.")
    elif salary_source == "reported_monthly_income":
        parts.append("Monthly cash income falls back to the reported income field because no recurring salary credit pattern is evidenced yet.")
    if reported_mode == "unconfirmed":
        parts.append("The entered income is not used until you confirm in Settings whether it is per month or per year.")
    if reported_mode == "annual_ctc":
        parts.append("With an employer on record, your yearly CTC becomes estimated monthly take-home after PF (12% of a "
                     "basic of half your pay, from you and your employer), gratuity (4.81% of basic), professional tax of INR 200 and income tax; enter "
                     "your in-hand pay per month in Settings if it differs.")
    return " ".join(parts[:3]).strip()
