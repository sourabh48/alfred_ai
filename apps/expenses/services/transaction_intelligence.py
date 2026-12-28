from __future__ import annotations

from collections import Counter, defaultdict
from datetime import timedelta
import hashlib
import re
from statistics import mean

from django.db.models import Avg
from django.utils import timezone

from apps.behavioral.models import BehavioralSignal
from apps.expenses.models import BankAccount, Expense, StatementTransactionEvidence
from apps.expenses.money import expense_money, identity_amount, identity_values
from apps.expenses.services.statement_import import classify_transaction_text
from apps.ml_engine.core.alfred_inference import alfred_engine


DISCRETIONARY_CATEGORIES = {"food", "shopping", "travel", "subscription", "entertainment"}
EMOTIONAL_KEYWORDS = (
    "SALE",
    "LIMITED OFFER",
    "FLASH",
    "SWIGGY",
    "ZOMATO",
    "AMAZON",
    "MYNTRA",
    "FLIPKART",
    "LUXURY",
    "PREMIUM",
)
KNOWN_COMPANIES = {
    "AMAZON": "Amazon",
    "FLIPKART": "Flipkart",
    "MYNTRA": "Myntra",
    "SWIGGY": "Swiggy",
    "ZOMATO": "Zomato",
    "GROWW": "Groww",
    "ZERODHA": "Zerodha",
    "CRED": "CRED",
    "HDFC": "HDFC Bank",
    "ICICI": "ICICI Bank",
    "SBI": "State Bank of India",
    "INDIAN OIL": "Indian Oil",
    "JIO": "Jio",
    "NETFLIX": "Netflix",
    "SPOTIFY": "Spotify",
    "GOOGLE PAY": "Google Pay",
    "NOBROKER": "NoBroker",
    "BAJAJ": "Bajaj Finance",
    "POONAWALLA": "Poonawalla Fincorp",
    "ONECARD": "OneCard",
}
MERCHANT_PROFILE_MIN_OBSERVATIONS = 2
MERCHANT_PROFILE_DOMINANCE_THRESHOLD = 0.6
MERCHANT_PROFILE_LOAN_THRESHOLD = 0.75
MERCHANT_PROFILE_STOPWORDS = {
    "UPI",
    "PAY",
    "PAYMENT",
    "BANK",
    "STORE",
    "MANDATEEXECUTE",
    "EXECUTE",
    "ME",
    "TO",
    "FOR",
    "ON",
    "VIA",
    "THE",
    "A",
    "AN",
}
MERCHANT_PROFILE_REPLACEMENTS = {
    "PLAYSTORE": "GOOGLE PLAY",
    "GOOGLEPLAY": "GOOGLE PLAY",
    "GPAY": "GOOGLE PAY",
    "G PAY": "GOOGLE PAY",
    "NETFLIXCOM": "NETFLIX",
    "YOUTUBEPREMIUM": "YOUTUBE",
}
NON_LOAN_PROTECTED_KEYWORDS = (
    "GOOGLE PLAY",
    "PLAYSTORE",
    "GOOGLE PAY",
    "GOOGLEPAY",
    "GPAY",
    "NETFLIX",
    "SPOTIFY",
    "YOUTUBE",
    "SUBSCRIPTION",
    "MEMBERSHIP",
)
PROTECTED_MERCHANT_KEYS = ("GOOGLE PAY", "GOOGLE PLAY", "NETFLIX", "SPOTIFY", "YOUTUBE")


def hydrate_expense_data(*, user, payload: dict, initial_data: dict | None = None, instance: Expense | None = None) -> dict:
    data = dict(payload)
    provided_fields = set((initial_data or {}).keys())
    if instance is not None:
        for field in ("classification", "category", "payment_mode", "merchant", "external_reference",
                      "raw_description", "description", "counterparty", "company_name"):
            data.setdefault(field, getattr(instance, field))

    direction = data.get("direction") or getattr(instance, "direction", "debit")
    evidence = getattr(instance, "transaction_identity", {})
    identity = {}
    for field in ("amount", "closing_balance"):
        current = data.get(field, getattr(instance, field, None))
        previous = getattr(instance, field, None)
        unchanged = instance is not None and (
            (current is None and previous is None)
            or (current is not None and previous is not None and expense_money(current) == expense_money(previous))
        )
        identity[field] = (
            (initial_data or {})[field]
            if field in provided_fields and not unchanged
            else identity_amount(evidence, field, current)
        )
    data["transaction_identity"] = identity_values(identity["amount"], identity["closing_balance"])
    amount = float(data.get("amount", getattr(instance, "amount", 0)) or 0)
    transaction_date = data.get("transaction_date") or getattr(instance, "transaction_date", timezone.localdate())
    source_text = (
        data.get("raw_description")
        or data.get("description")
        or getattr(instance, "raw_description", "")
        or getattr(instance, "description", "")
        or data.get("merchant")
        or getattr(instance, "merchant", "")
    )

    inferred = classify_transaction_text(source_text, direction) if source_text and instance is None else {}
    if inferred:
        inferred = apply_transaction_history_learning(
            user=user,
            direction=direction,
            source_text=source_text,
            details=inferred,
            exclude_expense_id=getattr(instance, "pk", None),
        )

    for field in ("classification", "category", "payment_mode", "merchant", "external_reference"):
        if instance is None and _should_fill(field, data, provided_fields):
            fallback = getattr(instance, field, Expense._meta.get_field(field).get_default())
            data[field] = inferred.get(field) or data.get(field) or fallback

    if instance is None and _should_fill("raw_description", data, provided_fields):
        data["raw_description"] = inferred.get("raw_description", source_text)
    if instance is None and _should_fill("description", data, provided_fields):
        data["description"] = inferred.get("description", source_text[:140] if source_text else "")

    counterparty = data["counterparty"] if instance is not None else data.get("counterparty") or inferred.get("counterparty") or data.get("merchant") or ""
    company_name = data["company_name"] if instance is not None else data.get("company_name") or inferred.get("company_name") or _infer_company_name(counterparty, source_text)
    emotional = _detect_emotional_spend(
        user=user,
        amount=amount,
        category=data.get("category", getattr(instance, "category", "other")) or "other",
        direction=direction,
        merchant=data.get("merchant", getattr(instance, "merchant", "")) or "",
        description=data.get("raw_description") or source_text,
        transaction_date=transaction_date,
        instance=instance,
    )

    data["counterparty"] = counterparty
    data["company_name"] = company_name
    fingerprint = build_transaction_fingerprint(
        bank_account=data.get("bank_account", getattr(instance, "bank_account", None)),
        transaction_date=transaction_date,
        amount=identity["amount"],
        direction=direction,
        external_reference=data.get("external_reference", getattr(instance, "external_reference", "")),
        raw_description=data["raw_description"] if instance is not None else data.get("raw_description") or source_text,
        closing_balance=identity["closing_balance"],
    )
    if instance is not None and instance.transaction_fingerprint and fingerprint == build_transaction_fingerprint(
        bank_account=instance.bank_account,
        transaction_date=instance.transaction_date,
        amount=identity_amount(evidence, "amount", instance.amount),
        direction=instance.direction,
        external_reference=instance.external_reference,
        raw_description=instance.raw_description,
        closing_balance=identity_amount(evidence, "closing_balance", instance.closing_balance),
    ):
        fingerprint = instance.transaction_fingerprint  # nothing that identifies the row changed, so a repeated card row keeps its number
    data["transaction_fingerprint"] = fingerprint
    data["is_emotional"] = emotional["is_emotional"]
    data["model_confidence"] = emotional["confidence"]
    data["ai_summary"] = _build_ai_summary(
        amount=amount,
        direction=direction,
        counterparty=counterparty,
        company_name=company_name,
        category=data.get("category", getattr(instance, "category", "other")),
        payment_mode=data.get("payment_mode", getattr(instance, "payment_mode", "BANK")),
        emotional=emotional["is_emotional"],
        emotion_reason=emotional["reason"],
    )
    return data


def enrich_imported_expense(
    *,
    user,
    amount: float,
    classification: str,
    category: str,
    payment_mode: str,
    merchant: str,
    description: str,
    raw_description: str,
    direction: str,
    transaction_date,
    external_reference: str,
    counterparty: str = "",
    company_name: str = "",
    merchant_profiles: dict | None = None,
) -> dict:
    resolved = apply_transaction_history_learning(
        user=user,
        direction=direction,
        source_text=raw_description or description or merchant,
        details={
            "classification": classification,
            "category": category,
            "payment_mode": payment_mode,
            "merchant": merchant,
            "description": description,
            "raw_description": raw_description,
            "external_reference": external_reference,
            "counterparty": counterparty,
            "company_name": company_name,
        },
        merchant_profiles=merchant_profiles,
    )
    classification = resolved["classification"]
    category = resolved["category"]
    payment_mode = resolved["payment_mode"]
    merchant = resolved["merchant"]
    description = resolved["description"]
    raw_description = resolved["raw_description"]
    external_reference = resolved["external_reference"]
    counterparty = resolved["counterparty"]
    company_name = resolved["company_name"]
    emotional = _detect_emotional_spend(
        user=user,
        amount=amount,
        category=category,
        direction=direction,
        merchant=merchant,
        description=raw_description or description,
        transaction_date=transaction_date,
    )
    effective_counterparty = counterparty or merchant or "Unspecified"
    effective_company = company_name or _infer_company_name(merchant, raw_description or description)
    fingerprint = build_transaction_fingerprint(
        bank_account=None,
        transaction_date=transaction_date,
        amount=amount,
        direction=direction,
        external_reference=external_reference,
        raw_description=raw_description or description,
        closing_balance=None,
    )
    return {
        "classification": classification,
        "category": category,
        "payment_mode": payment_mode,
        "merchant": merchant,
        "description": description,
        "raw_description": raw_description,
        "direction": direction,
        "external_reference": external_reference,
        "counterparty": effective_counterparty,
        "company_name": effective_company,
        "transaction_fingerprint": fingerprint,
        "is_emotional": emotional["is_emotional"],
        "model_confidence": emotional["confidence"],
        "ai_summary": _build_ai_summary(
            amount=amount,
            direction=direction,
            counterparty=effective_counterparty,
            company_name=effective_company,
            category=category,
            payment_mode=payment_mode,
            emotional=emotional["is_emotional"],
            emotion_reason=emotional["reason"],
        ),
    }


def build_user_merchant_profiles(*, user, exclude_expense_id: int | None = None) -> dict[tuple[str, str], dict]:
    queryset = Expense.objects.filter(user=user).only(
        "id",
        "source",
        "direction",
        "classification",
        "category",
        "payment_mode",
        "merchant",
        "company_name",
        "counterparty",
        "raw_description",
        "description",
    )
    if exclude_expense_id:
        queryset = queryset.exclude(pk=exclude_expense_id)

    grouped: dict[tuple[str, str], dict] = defaultdict(
        lambda: {
            "count": 0,
            "pairs": Counter(),
            "merchants": Counter(),
            "companies": Counter(),
            "counterparties": Counter(),
            "payment_modes": Counter(),
        }
    )

    # What each imported row was filed as; a different category now means the owner corrected it (audit 2026-12-28).
    filed = dict(StatementTransactionEvidence.objects.filter(expense__user=user).values_list("expense_id", "source_values__category"))
    for item in queryset.iterator():
        sample = _history_sample_details(item)
        if filed.get(item.pk) and filed[item.pk] != item.category:
            sample.update(classification=item.classification, category=item.category)
        sample = _normalize_protected_transaction_details(sample, item.direction)
        keys = _merchant_profile_keys(
            merchant=sample["merchant"],
            company_name=sample["company_name"],
            counterparty=sample["counterparty"],
            raw_text=sample["raw_description"] or sample["description"],
        )
        for key in keys:
            bucket = grouped[(item.direction, key)]
            bucket["count"] += 1
            bucket["pairs"][(sample["classification"], sample["category"])] += 1
            if sample["merchant"]:
                bucket["merchants"][sample["merchant"]] += 1
            if sample["company_name"]:
                bucket["companies"][sample["company_name"]] += 1
            if sample["counterparty"]:
                bucket["counterparties"][sample["counterparty"]] += 1
            if sample["payment_mode"]:
                bucket["payment_modes"][sample["payment_mode"]] += 1

    profiles: dict[tuple[str, str], dict] = {}
    for key, bucket in grouped.items():
        total = int(bucket["count"] or 0)
        if total < MERCHANT_PROFILE_MIN_OBSERVATIONS:
            continue
        (classification, category), dominant_count = bucket["pairs"].most_common(1)[0]
        dominance = dominant_count / total
        threshold = MERCHANT_PROFILE_LOAN_THRESHOLD if classification == "loan" else MERCHANT_PROFILE_DOMINANCE_THRESHOLD
        if dominance < threshold:
            continue
        profiles[key] = {
            "classification": classification,
            "category": category,
            "merchant": _counter_winner(bucket["merchants"]),
            "company_name": _counter_winner(bucket["companies"]),
            "counterparty": _counter_winner(bucket["counterparties"]),
            "payment_mode": _counter_winner(bucket["payment_modes"]),
            "count": total,
            "dominance": round(dominance, 3),
        }

    return profiles


def apply_transaction_history_learning(
    *,
    user,
    direction: str,
    source_text: str,
    details: dict,
    merchant_profiles: dict | None = None,
    exclude_expense_id: int | None = None,
) -> dict:
    resolved = _normalize_protected_transaction_details(dict(details), direction)
    profiles = merchant_profiles if merchant_profiles is not None else build_user_merchant_profiles(
        user=user,
        exclude_expense_id=exclude_expense_id,
    )
    if not profiles:
        return resolved

    match = _match_merchant_profile(
        merchant_profiles=profiles,
        direction=direction,
        merchant=resolved.get("merchant", ""),
        company_name=resolved.get("company_name", ""),
        counterparty=resolved.get("counterparty", ""),
        raw_text=source_text,
    )
    if not match:
        return resolved

    if match.get("merchant"):
        resolved["merchant"] = match["merchant"]
    if match.get("company_name"):
        resolved["company_name"] = match["company_name"]
    if match.get("counterparty"):
        resolved["counterparty"] = match["counterparty"]
    if match.get("payment_mode") and (not resolved.get("payment_mode") or resolved.get("payment_mode") == "BANK"):
        resolved["payment_mode"] = match["payment_mode"]

    if _should_override_with_profile(current=resolved, profile=match):
        resolved["classification"] = match["classification"]
        resolved["category"] = match["category"]

    if _is_generated_description(resolved.get("description", "")) or not resolved.get("description"):
        resolved["description"] = _build_inferred_description(
            raw_description=resolved.get("raw_description") or source_text,
            classification=resolved.get("classification", "expense"),
            category=resolved.get("category", "other"),
        )

    return resolved


def remember_transaction_profile(*, merchant_profiles: dict, details: dict, direction: str) -> None:
    details = _normalize_protected_transaction_details(dict(details), direction)
    keys = _merchant_profile_keys(
        merchant=details.get("merchant", ""),
        company_name=details.get("company_name", ""),
        counterparty=details.get("counterparty", ""),
        raw_text=details.get("raw_description") or details.get("description") or "",
    )
    for key in keys:
        merchant_profiles[(direction, key)] = {
            "classification": details.get("classification", "expense"),
            "category": details.get("category", "other"),
            "merchant": details.get("merchant", ""),
            "company_name": details.get("company_name", ""),
            "counterparty": details.get("counterparty", ""),
            "payment_mode": details.get("payment_mode", "BANK"),
            "count": max(int(merchant_profiles.get((direction, key), {}).get("count", 0)) + 1, MERCHANT_PROFILE_MIN_OBSERVATIONS),
            "dominance": 1.0,
        }


def resolve_bank_account(
    *,
    user,
    bank_name: str = "",
    account_holder: str = "",
    account_number: str = "",
    account_type: str = "savings",
    current_balance: float | None = None,
) -> BankAccount | None:
    if current_balance is not None:
        current_balance = expense_money(current_balance)
    normalized_number = _normalize_account_number(account_number)
    if not normalized_number:
        return None

    account, created = BankAccount.objects.get_or_create(
        user=user,
        account_number=normalized_number,
        defaults={
            "bank_name": bank_name,
            "account_holder": account_holder,
            "account_type": account_type or "savings",
            "current_balance": current_balance,
            "last_synced_at": timezone.now(),
        },
    )

    changed_fields: list[str] = []
    # A statement fills gaps; what the owner entered stays. New accounts already took these as defaults.
    if bank_name and not account.bank_name:
        account.bank_name = bank_name
        changed_fields.append("bank_name")
    if account_holder and not account.account_holder:
        account.account_holder = account_holder
        changed_fields.append("account_holder")
    if account_type and account.account_type == "other":
        account.account_type = account_type
        changed_fields.append("account_type")
    if current_balance is not None and account.current_balance != current_balance:
        account.current_balance = current_balance
        changed_fields.append("current_balance")
    if created or account.last_synced_at is None:
        account.last_synced_at = timezone.now()
        changed_fields.append("last_synced_at")
    elif current_balance is not None:
        account.last_synced_at = timezone.now()
        changed_fields.append("last_synced_at")

    if changed_fields:
        account.save(update_fields=sorted(set(changed_fields)))

    return account


def build_transaction_fingerprint(
    *,
    bank_account: BankAccount | None,
    transaction_date,
    amount: float,
    direction: str,
    external_reference: str = "",
    raw_description: str = "",
    closing_balance: float | None = None,
) -> str:
    account_key = _normalize_account_number(getattr(bank_account, "account_number", "")) if bank_account else ""
    reference = _normalize_reference(external_reference)
    description = _normalize_description(raw_description)
    closing = f"{float(closing_balance):.2f}" if closing_balance not in {None, ""} else ""
    payload = "|".join(
        [
            account_key,
            str(transaction_date or ""),
            f"{float(amount or 0):.2f}",
            str(direction or ""),
            reference,
            description[:90],
            closing,
        ]
    )
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def statement_row_fingerprints(*, closing_balance, **row) -> list[str]:
    """The row's fingerprint first. Card rows saved before 2026-12-23 hold 0 for "no balance printed", so that form is a duplicate too."""
    forms = [closing_balance] if closing_balance is not None else [None, 0]
    return [build_transaction_fingerprint(closing_balance=value, **row) for value in forms]


def build_reference_signature(
    *,
    transaction_date,
    amount: float,
    direction: str,
    external_reference: str = "",
    raw_description: str = "",
) -> tuple:
    return (
        transaction_date,
        float(amount or 0),
        str(direction or ""),
        _normalize_reference(external_reference),
        _normalize_description(raw_description)[:48],
    )


def duplicate_finder(existing_rows, bank_account, items):
    """A function giving each statement row's (fingerprint, is it already recorded), for the import and its preview alike.

    Equal rows printed without a balance (two metro rides at one fare) are separate purchases, so each repeat in the file gets
    its own fingerprint; reading the same file again finds every one of them (audit 2026-12-28).
    A row printed with a running balance is known by its day, amount, direction and that balance, when its text starts the
    same and names the same reference: a better reader may print the rest differently. Each recorded row answers for one
    row of the file only, so a bounced payment and its return, or the same payment tried twice, are all kept.
    """
    def printed(day, amount, direction, closing):
        return day, expense_money(amount), direction, expense_money(closing)

    def same_text(row, item):
        old, new = _normalize_description(row["raw_description"]), _normalize_description(item.raw_description)
        return old[:12] == new[:12] and _normalize_reference(item.external_reference) in _normalize_reference(row["raw_description"] + row["external_reference"])

    in_file = defaultdict(list)
    for item in items:
        if item.closing_balance is not None:
            in_file[printed(item.transaction_date, item.amount, item.direction, item.closing_balance)].append(item)
    recorded, known_by_text = set(), []
    for row in existing_rows:
        waiting = [] if row["closing_balance"] is None else in_file[printed(
            row["transaction_date"], identity_amount(row["transaction_identity"], "amount", row["amount"]), row["direction"],
            identity_amount(row["transaction_identity"], "closing_balance", row["closing_balance"]))]
        match = next((item for item in waiting if same_text(row, item)), None)
        if match is None:
            known_by_text.append(row)
        else:
            waiting.remove(match)
            recorded.add(id(match))
    existing_rows = known_by_text
    fingerprints = {row["transaction_fingerprint"] for row in existing_rows if row["transaction_fingerprint"]}
    signatures = {build_reference_signature(
        transaction_date=row["transaction_date"], amount=identity_amount(row["transaction_identity"], "amount", row["amount"]),
        direction=row["direction"], external_reference=row["external_reference"], raw_description=row["raw_description"],
    ) for row in existing_rows if row["external_reference"]}
    repeats = Counter()

    def check(item) -> tuple[str, bool]:
        row = {name: getattr(item, name) for name in ("transaction_date", "amount", "direction", "external_reference", "raw_description")}
        fingerprint, *older_forms = statement_row_fingerprints(bank_account=bank_account, closing_balance=item.closing_balance, **row)
        signature = build_reference_signature(**row)
        if item.closing_balance is None:
            repeats[fingerprint] += 1
            if repeats[fingerprint] > 1:
                fingerprint, older_forms = hashlib.sha256(f"{fingerprint}|{repeats[fingerprint]}".encode()).hexdigest(), []
        duplicate = id(item) in recorded or not fingerprints.isdisjoint([fingerprint, *older_forms]) or bool(signature[3] and signature in signatures)
        fingerprints.add(fingerprint)
        if signature[3] and item.closing_balance is None:
            signatures.add(signature)
        return fingerprint, duplicate
    return check


def newer_balance_recorded(bank_account: BankAccount | None, day) -> bool:
    """An older statement or entry never replaces the balance a later one recorded (audit 2026-12-28)."""
    return bank_account is not None and Expense.objects.filter(
        bank_account=bank_account, closing_balance__isnull=False, transaction_date__gt=day).exists()


def holds_loan_statements(bank_account: BankAccount) -> bool:
    """A loan statement's closing balance is the amount owed, never cash in the account (audit 2026-12-22)."""
    return bool(bank_account.pk) and bank_account.statement_uploads.filter(source="loan_statement").exists()


def sync_account_balance(bank_account: BankAccount | None, closing_balance: float | None) -> None:
    if bank_account is None or closing_balance is None or holds_loan_statements(bank_account):
        return
    bank_account.current_balance = expense_money(closing_balance)
    bank_account.last_synced_at = timezone.now()
    bank_account.save(update_fields=["current_balance", "last_synced_at"])


def _detect_emotional_spend(*, user, amount: float, category: str, direction: str, merchant: str, description: str, transaction_date, instance: Expense | None = None) -> dict:
    amount = float(amount)
    if direction == "credit" or amount <= 0:
        return {"is_emotional": False, "confidence": 0.05, "reason": "Cash-in transactions are not treated as emotional spend."}

    payload = {"amount": amount, "category": category, "description": description or merchant}
    try:
        base = alfred_engine.predict_emotional_spend(payload)
        base_confidence = float(base.get("confidence", 0) or 0)
        base_emotional = bool(base.get("is_emotional"))
    except Exception:
        base_confidence = 0.0
        base_emotional = False

    history_qs = Expense.objects.filter(user=user, direction="debit")
    if instance is not None and instance.pk:
        history_qs = history_qs.exclude(pk=instance.pk)

    category_avg = history_qs.filter(category=category).aggregate(avg=Avg("amount"))["avg"] or 0.0
    overall_avg = history_qs.aggregate(avg=Avg("amount"))["avg"] or 0.0
    recent_emotional_count = history_qs.filter(
        transaction_date__gte=timezone.localdate() - timedelta(days=7),
        is_emotional=True,
    ).count()
    stress_score = _recent_stress_score(user)

    score = 0.0
    reasons: list[str] = []

    if category in DISCRETIONARY_CATEGORIES:
        score += 0.25
        reasons.append("category is discretionary")

    comparison_base = float(category_avg or overall_avg)
    if comparison_base and amount >= comparison_base * 1.35:
        score += 0.25
        reasons.append("ticket size is above your normal pattern")

    text = f"{merchant} {description}".upper()
    if any(keyword in text for keyword in EMOTIONAL_KEYWORDS):
        score += 0.15
        reasons.append("merchant pattern resembles impulse-oriented spending")

    if stress_score >= 6.5:
        score += 0.2
        reasons.append("recent behavioral stress is elevated")

    if recent_emotional_count >= 2:
        score += 0.1
        reasons.append("similar emotional spends appeared recently")

    if transaction_date and getattr(transaction_date, "weekday", lambda: 0)() >= 4 and category in DISCRETIONARY_CATEGORIES:
        score += 0.05
        reasons.append("timing matches weekend discretionary behavior")

    confidence = _clamp((base_confidence * 0.45) + (score * 0.75), 0.05, 0.99)
    is_emotional = base_emotional or score >= 0.45
    reason = "; ".join(reasons[:3]) if reasons else "behavior pattern stays within your normal range"

    return {
        "is_emotional": is_emotional,
        "confidence": round(confidence, 3),
        "reason": reason,
    }


def _recent_stress_score(user) -> float:
    try:
        signals = list(
            BehavioralSignal.objects.filter(user=user).order_by("-timestamp").values_list("stress_score", flat=True)[:7]
        )
    except Exception:
        return 0.0

    if not signals:
        return 0.0
    return mean(float(value or 0) for value in signals)


def _build_ai_summary(*, amount: float, direction: str, counterparty: str, company_name: str, category: str, payment_mode: str, emotional: bool, emotion_reason: str) -> str:
    actor = company_name or counterparty or "an unknown counterparty"
    verb = "Received" if direction == "credit" else "Paid"
    category_label = dict(Expense.CATEGORY_CHOICES).get(category, str(category).replace("_", " ").title())
    summary = f"{verb} INR {amount:,.0f} {'from' if direction == 'credit' else 'to'} {actor} via {payment_mode}."
    summary += f" ALFRED classified it as {category_label.lower()}."
    if emotional and direction == "debit":
        summary += f" Emotional-spend signal is elevated because {emotion_reason}."
    return summary[:255]


def _history_sample_details(item: Expense) -> dict:
    raw_text = item.raw_description or item.description or item.merchant or item.company_name or item.counterparty
    if item.source == "bank_statement" and raw_text:
        inferred = classify_transaction_text(raw_text, item.direction)
        return {
            "classification": inferred.get("classification", item.classification),
            "category": inferred.get("category", item.category),
            "payment_mode": inferred.get("payment_mode", item.payment_mode),
            "merchant": inferred.get("merchant", item.merchant),
            "company_name": inferred.get("company_name", item.company_name),
            "counterparty": inferred.get("counterparty", item.counterparty),
            "description": inferred.get("description", item.description),
            "raw_description": inferred.get("raw_description", item.raw_description),
        }
    return {
        "classification": item.classification,
        "category": item.category,
        "payment_mode": item.payment_mode,
        "merchant": item.merchant,
        "company_name": item.company_name,
        "counterparty": item.counterparty,
        "description": item.description,
        "raw_description": item.raw_description,
    }


def _match_merchant_profile(*, merchant_profiles: dict, direction: str, merchant: str, company_name: str, counterparty: str, raw_text: str) -> dict | None:
    match = None
    for key in _merchant_profile_keys(
        merchant=merchant,
        company_name=company_name,
        counterparty=counterparty,
        raw_text=raw_text,
    ):
        candidate = merchant_profiles.get((direction, key))
        if not candidate:
            continue
        if match is None or int(candidate.get("count", 0)) > int(match.get("count", 0)):
            match = candidate
    return match


def _merchant_profile_keys(*, merchant: str = "", company_name: str = "", counterparty: str = "", raw_text: str = "") -> list[str]:
    keys: list[str] = []
    for value in (company_name, merchant, counterparty, raw_text):
        key = _normalize_merchant_profile_key(value)
        if key and key not in keys:
            keys.append(key)
    return keys


def _normalize_merchant_profile_key(value: str) -> str:
    text = str(value or "").upper()
    if not text:
        return ""
    for source, target in MERCHANT_PROFILE_REPLACEMENTS.items():
        text = text.replace(source, target)
    for protected_key in PROTECTED_MERCHANT_KEYS:
        if protected_key in text:
            return protected_key
    normalized = re.sub(r"[^A-Z0-9 ]", " ", text)
    tokens: list[str] = []
    for token in normalized.split():
        if len(token) <= 1:
            continue
        if token in MERCHANT_PROFILE_STOPWORDS:
            continue
        if token.isdigit():
            continue
        if len(token) > 8 and any(char.isdigit() for char in token):
            continue
        if token.startswith(("YESB", "UTIB", "HDFC", "ICIC", "KKBK", "FDRL", "AIRP", "RZP")):
            continue
        if token not in tokens:
            tokens.append(token)
        if len(tokens) >= 3:
            break
    return " ".join(tokens)


def _counter_winner(counter: Counter) -> str:
    if not counter:
        return ""
    return counter.most_common(1)[0][0]


def _should_override_with_profile(*, current: dict, profile: dict) -> bool:
    current_classification = current.get("classification") or "expense"
    current_category = current.get("category") or "other"
    profile_classification = profile.get("classification") or current_classification
    profile_category = profile.get("category") or current_category
    protected_text = " ".join(
        str(value or "")
        for value in [
            current.get("raw_description"),
            current.get("description"),
            current.get("merchant"),
            current.get("company_name"),
            current.get("counterparty"),
        ]
    ).upper()

    if current_classification == profile_classification and current_category == profile_category:
        return False
    if profile_classification == "loan" and _is_non_loan_protected_text(protected_text):
        return False
    if current_classification == "loan" and profile_classification != "loan":
        return True
    if current_category == "other" and profile_category != "other":
        return True
    if current_classification == "other" and profile_classification == "expense":
        return True
    return int(profile.get("count", 0)) >= MERCHANT_PROFILE_MIN_OBSERVATIONS and float(profile.get("dominance", 0)) >= 0.8


def _is_generated_description(value: str) -> bool:
    text = str(value or "")
    return text.startswith("Auto-classified as ") or text.startswith("Received INR ") or text.startswith("Paid INR ")


def _build_inferred_description(*, raw_description: str, classification: str, category: str) -> str:
    cleaned = str(raw_description or "").strip()
    if classification == "loan":
        return f"Auto-classified as loan payment: {cleaned[:140]}"
    if category == "credit_card":
        return f"Auto-classified as credit card payment: {cleaned[:140]}"
    if category == "investment":
        return f"Auto-classified as investment transfer: {cleaned[:140]}"
    if category == "subscription":
        return f"Auto-classified as subscription spend: {cleaned[:140]}"
    return cleaned[:140]


def _normalize_protected_transaction_details(details: dict, direction: str) -> dict:
    if direction != "debit":
        return details
    raw_text = " ".join(
        str(value or "")
        for value in [
            details.get("raw_description"),
            details.get("description"),
            details.get("merchant"),
            details.get("company_name"),
            details.get("counterparty"),
        ]
    )
    if not _is_non_loan_protected_text(raw_text):
        return details
    inferred = classify_transaction_text(raw_text, direction)
    if inferred.get("classification") == "loan":
        return details
    details["classification"] = inferred.get("classification", details.get("classification", "expense"))
    details["category"] = inferred.get("category", details.get("category", "other"))
    details["payment_mode"] = inferred.get("payment_mode", details.get("payment_mode", "BANK"))
    details["merchant"] = inferred.get("merchant") or details.get("merchant", "")
    details["company_name"] = inferred.get("company_name") or details.get("company_name", "")
    details["counterparty"] = inferred.get("counterparty") or details.get("counterparty", "")
    if _is_generated_description(details.get("description", "")) or not details.get("description"):
        details["description"] = inferred.get("description", details.get("description", ""))
    return details


def _is_non_loan_protected_text(value: str) -> bool:
    text = str(value or "").upper()
    return any(keyword in text for keyword in NON_LOAN_PROTECTED_KEYWORDS)


def _infer_company_name(counterparty: str, raw_text: str) -> str:
    text = f"{counterparty} {raw_text}".upper()
    for keyword, company in KNOWN_COMPANIES.items():
        if keyword in text:
            return company
    cleaned = " ".join(part for part in str(counterparty).replace("/", " ").replace("-", " ").split() if len(part) > 1)
    return cleaned[:255]


def _normalize_account_number(value: str) -> str:
    return "".join(char for char in str(value or "") if char.isalnum())


def _normalize_reference(value: str) -> str:
    return "".join(char for char in str(value or "").upper() if char.isalnum())


def _normalize_description(value: str) -> str:
    return re.sub(r"\s+", " ", re.sub(r"[^A-Z0-9 ]", " ", str(value or "").upper())).strip()


def _should_fill(field: str, data: dict, provided_fields: set[str]) -> bool:
    value = data.get(field)
    return field not in provided_fields or value in {None, ""}


def _clamp(value: float, lower: float = 0.0, upper: float = 1.0) -> float:
    return max(lower, min(upper, value))
