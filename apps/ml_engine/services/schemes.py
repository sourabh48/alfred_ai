"""Government schemes finder (ALFRED 3.0: L3-SCHEME). Six central schemes whose official rules were read on 2026-12-31.

The person answers a few questions; the rules below are compared here and nothing is kept or sent. The answer is at most "may
qualify": the office decides, and only the main conditions of each document are here. Unknown stays unknown. A changed rule
needs a person to read the document again and change it here together with its date.
"""
from __future__ import annotations

from datetime import date
from decimal import Decimal

from . import household
from .chat_reminders import ReminderError

READ = "2026-12-31"
YES_NO = {"account": "Do you have a savings account in a bank or post office?", "taxpayer": "Do you pay income tax now, or did you ever?", "covered": "Are you a member of EPF, ESIC or NPS, or do you get another government pension?",
          "unorganised": "Do you work in the unorganised sector (for example street vending, farm, construction, domestic or home-based work)?",
          "land": "Does your family (you, your spouse and children under 18) have farm land in its name since before 1 February 2019, or inherited it later?",
          "excluded": "Is anyone in that family an income-tax payer last year, a serving or retired government employee, a pensioner with ₹10,000 or more a month, a practising doctor, engineer, lawyer, chartered accountant or architect, or a holder of a constitutional or elected office?",
          "two_girls": "Do two of your daughters already have a Sukanya Samriddhi account?"}
DATES = {"born_on": "Your date of birth", "girl_born_on": "Your daughter's date of birth, if you have one"}


def _age(born, today):
    return today.year - born.year - ((today.month, today.day) < (born.month, born.day))


def _nearest(born, today):
    """Age at the nearer birthday, as the two insurance schemes count their upper limit."""
    def birthday(year):
        try:
            return born.replace(year=year)
        except ValueError:  # born on 29 February
            return date(year, 3, 1)
    age = _age(born, today)
    return age + (birthday(born.year + age + 1) - today < today - birthday(born.year + age))


def _between(facts, today, low, high, nearest=False):
    born = facts["born_on"]
    return None if born is None else _age(born, today) >= low and (_nearest(born, today) if nearest else _age(born, today)) <= high


def _no(answer):
    return None if answer is None else not answer


JANSURAKSHA = "https://jansuraksha.gov.in/Files/"
SCHEMES = (  # each rule: what it asks, and the comparison (True, False, or None when the person did not say)
    {"name": "Atal Pension Yojana", "gives": "A guaranteed pension of ₹1,000 to ₹5,000 a month from the age of 60, for a regular contribution until then.", "url": f"{JANSURAKSHA}APY/ENGLISH/APY.pdf", "dated": "undated; includes the change of 1 October 2022",
     "papers": "Savings bank account details; this document names no others", "rules": (("Age 18 to 40", lambda f, t: _between(f, t, 18, 40)), ("Has a savings account", lambda f, t: f["account"]), ("Is not and never was an income-tax payer", lambda f, t: _no(f["taxpayer"])))},
    {"name": "Pradhan Mantri Jeevan Jyoti Bima Yojana", "gives": "Life cover of ₹2 lakh for ₹436 a year.", "url": f"{JANSURAKSHA}PMJJBY/English/Rules.pdf", "dated": "in force from 1 June 2022",
     "papers": "Bank or post office account and Aadhaar", "rules": (("Age 18 to 50 (nearer birthday)", lambda f, t: _between(f, t, 18, 50, True)), ("Has a bank or post office account", lambda f, t: f["account"]))},
    {"name": "Pradhan Mantri Suraksha Bima Yojana", "gives": "Accident cover of up to ₹2 lakh for ₹20 a year.", "url": f"{JANSURAKSHA}PMSBY/English/Rules.pdf", "dated": "in force from 1 June 2022",
     "papers": "Bank or post office account and Aadhaar", "rules": (("Age 18 to 70 (nearer birthday)", lambda f, t: _between(f, t, 18, 70, True)), ("Has a bank or post office account", lambda f, t: f["account"]))},
    {"name": "Pradhan Mantri Shram Yogi Maandhan", "gives": "A pension of at least ₹3,000 a month from the age of 60. The government pays in as much as you do.", "url": "https://static.pib.gov.in/WriteReadData/specificdocs/documents/2025/mar/doc202534512301.pdf", "dated": "4 March 2025",
     "papers": "Aadhaar, savings account with IFSC, and a mobile number", "rules": (("Age 18 to 40", lambda f, t: _between(f, t, 18, 40)), ("Works in the unorganised sector", lambda f, t: f["unorganised"]),
        ("Earns ₹15,000 a month or less", lambda f, t: None if f["income"] is None else f["income"] <= 15000), ("Is not in EPF, ESIC, NPS or another government pension", lambda f, t: _no(f["covered"])), ("Is not an income-tax payer", lambda f, t: _no(f["taxpayer"])))},
    {"name": "Sukanya Samriddhi Account", "gives": "A savings account for a daughter, from ₹250 to ₹1.5 lakh a year, at a rate the government sets.", "url": "https://www.nsiindia.gov.in/writereaddata/SchemeRules/SukanyaSamriddhiAccountSchemeRule.pdf", "dated": "12 December 2019, changed on 5 May 2020",
     "papers": "The girl's birth certificate and the guardian's papers", "rules": (("Has a daughter under 10 on the day the account is opened", lambda f, t: None if f["girl_born_on"] is None else _age(f["girl_born_on"], t) < 10), ("Fewer than two daughters have one already (more only for twins or triplets)", lambda f, t: _no(f["two_girls"])))},
    {"name": "PM-KISAN", "gives": "₹6,000 a year for a farming family, in three parts.", "url": "https://pmkisan.gov.in/Documents/RevisedFAQ.pdf", "dated": "undated",
     "papers": "Land record, Aadhaar number, and bank account number with IFSC", "rules": (("The family has farm land in its name since before 1 February 2019, or inherited it (the document fixed this date for five years; ask which date counts now)", lambda f, t: f["land"]), ("Nobody in the family is in an excluded group", lambda f, t: _no(f["excluded"])))},
)


def check(fields, today):
    if not isinstance(fields, dict) or set(fields) != {*YES_NO, *DATES, "income"} or not all(isinstance(value, str) for value in fields.values()) or not all(fields[name] in ("yes", "no", "") for name in YES_NO):
        raise ReminderError("Use the form's own fields.")
    facts = {name: {"yes": True, "no": False, "": None}[fields[name]] for name in YES_NO}
    for name, label in DATES.items():
        facts[name] = date.fromisoformat(day) if (day := household._day(fields[name], label)) else None
        if facts[name] and facts[name] > today:
            raise ReminderError(f"{label}: this day is still to come.")
    income = fields["income"].strip()
    facts["income"] = None if not income else Decimal("0") if income == "0" else Decimal(household._amount(income))
    results = []
    for scheme in SCHEMES:
        rules = [{"text": text, "ok": test(facts, today)} for text, test in scheme["rules"]]
        answers = {rule["ok"] for rule in rules}
        state = "no" if False in answers else "unknown" if None in answers else "may"
        results.append({**{name: scheme[name] for name in ("name", "gives", "url", "dated", "papers")}, "state": state, "read": READ, "rules": rules})
    return {"schemes": sorted(results, key=lambda row: ("may", "unknown", "no").index(row["state"]))}
