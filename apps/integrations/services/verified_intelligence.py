from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone as datetime_timezone
from decimal import Decimal, InvalidOperation
import hashlib
import json
import os
from math import isfinite
from pathlib import Path
import re
from urllib.parse import quote_plus, unquote

import feedparser
from alfred_ai.services import public_http
from alfred_ai.services.currency import INR_TOKEN
from alfred_ai.services.api_errors import safe_error_details
from alfred_ai.services.values import as_bool, as_int, project_path
from django.core.cache import cache
from django.db import transaction
from django.db.models import Count, F, Max, Min, Q
from django.utils import timezone
from django.utils.text import slugify

from apps.integrations.models import VerifiedExternalInsight


@dataclass
class InsightResult:
    payload: dict
    evidence: dict
    cached: bool


EVIDENCE_REFRESH_PROOF_ENV = "ALFRED_VERIFIED_EVIDENCE_REFRESH_PROOF"
EVIDENCE_REFRESH_PROOF_DEFAULT_PATH = "artifacts/evidence/verified_evidence_refresh_summary.json"
EVIDENCE_REFRESH_PROOF_SOURCE = "verified_evidence_refresh_probe"


JOB_SALARY_SNIPPET_RE = re.compile(
    rf"(?:(?:{INR_TOKEN}|USD|\$)\s*)?\d[\d,]*(?:\.\d+)?\s*"
    r"(?:k|lpa|lakhs?|lacs?|l\b|crore|cr|million|m)?"
    rf"(?:\s*(?:-|to)\s*(?:(?:{INR_TOKEN}|USD|\$)\s*)?\d[\d,]*(?:\.\d+)?\s*"
    r"(?:k|lpa|lakhs?|lacs?|l\b|crore|cr|million|m)?)?"
    r"\s*(?:(?:(?:rupees?|rs|inr)\b|/-)\s*)?(?:per\s+annum|per\s+year|/year|yearly|annual|annum|lpa|per\s+month|/month|monthly|month|pm)?",
    re.IGNORECASE,
)


def evidence_refresh_proof_path(proof_path: str | Path | None = None) -> Path:
    if proof_path:
        return project_path(proof_path)
    configured_path = os.environ.get(EVIDENCE_REFRESH_PROOF_ENV, "").strip()
    if configured_path:
        return project_path(configured_path)
    return project_path(EVIDENCE_REFRESH_PROOF_DEFAULT_PATH)


def _proof_default(*, path: str = "", recorded: bool = False, blockers: list[str] | None = None) -> dict:
    return {
        "path": path,
        "recorded": recorded,
        "accepted": False,
        "state": "missing" if not recorded else "failed",
        "blockers": blockers or ["evidence refresh proof artifact missing"],
        "summary_version": 0,
        "source": "",
        "generated_at_utc": "",
        "active_records": 0,
        "fresh_records": 0,
        "watchlist_records": 0,
        "due_records": 0,
        "failed_records": 0,
        "capacity_gap_records": 0,
        "processed": 0,
        "refreshed": 0,
        "skipped": 0,
        "summary": "No accepted evidence refresh proof has been recorded.",
    }


def validate_evidence_refresh_proof(payload: dict, *, proof_path: str = "") -> dict:
    if not isinstance(payload, dict):
        return _proof_default(
            path=proof_path,
            recorded=True,
            blockers=["evidence refresh proof artifact is not a JSON object"],
        )

    blockers: list[str] = []
    source = str(payload.get("source") or "")
    summary_version = as_int(payload.get("summary_version"))
    generated_at_utc = str(payload.get("generated_at_utc") or "")
    refresh_result = dict(payload.get("refresh_result") or {})
    refresh_health = dict(payload.get("refresh_health") or {})

    active_records = as_int(refresh_health.get("active_records"))
    fresh_records = as_int(refresh_health.get("fresh_records"))
    watchlist_records = as_int(refresh_health.get("watchlist_records"))
    due_records = as_int(refresh_health.get("due_records"))
    failed_records = as_int(refresh_result.get("failed"))
    skipped_records = as_int(refresh_result.get("skipped"))
    processed_records = as_int(refresh_result.get("processed"))
    refreshed_records = as_int(refresh_result.get("refreshed"))
    capacity_gap_records = as_int(refresh_health.get("capacity_gap_records", refresh_result.get("capacity_gap_records")))
    scheduled_refresh_healthy = as_bool(refresh_health.get("scheduled_refresh_healthy", refresh_health.get("healthy")))

    if source != EVIDENCE_REFRESH_PROOF_SOURCE:
        blockers.append(f"source is not {EVIDENCE_REFRESH_PROOF_SOURCE}")
    if summary_version < 1:
        blockers.append("summary_version is missing or unsupported")
    if not generated_at_utc:
        blockers.append("generated_at_utc is missing")
    if active_records <= 0:
        blockers.append("refresh proof must include at least one active evidence record")
    if fresh_records != active_records:
        blockers.append("not all active evidence records are fresh after refresh")
    if watchlist_records:
        blockers.append("watchlist records remain after refresh")
    if due_records:
        blockers.append("due records remain after refresh")
    if failed_records:
        blockers.append("refresh run recorded failed records")
    if capacity_gap_records:
        blockers.append("scheduled refresh capacity gap remains")
    if not scheduled_refresh_healthy:
        blockers.append("scheduled refresh health is not healthy after refresh")

    accepted = not blockers
    return {
        "path": proof_path,
        "recorded": True,
        "accepted": accepted,
        "state": "accepted" if accepted else "failed",
        "blockers": blockers,
        "summary_version": summary_version,
        "source": source,
        "generated_at_utc": generated_at_utc,
        "active_records": active_records,
        "fresh_records": fresh_records,
        "watchlist_records": watchlist_records,
        "due_records": due_records,
        "failed_records": failed_records,
        "capacity_gap_records": capacity_gap_records,
        "processed": processed_records,
        "refreshed": refreshed_records,
        "skipped": skipped_records,
        "summary": (
            f"Accepted evidence refresh proof covers {fresh_records}/{active_records} fresh active record(s), "
            f"{processed_records} processed, {refreshed_records} refreshed, {skipped_records} skipped, and zero failed records."
            if accepted
            else f"Evidence refresh proof is present but not accepted: {'; '.join(blockers[:3])}."
        ),
    }


def load_evidence_refresh_proof(proof_path: str | Path | None = None) -> dict:
    path = evidence_refresh_proof_path(proof_path)
    path_label = str(path)
    if not path.exists():
        return _proof_default(path=path_label)
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        return _proof_default(
            path=path_label,
            recorded=True,
            blockers=[f"evidence refresh proof artifact is unreadable: {exc}"],
        )
    return validate_evidence_refresh_proof(payload, proof_path=path_label)


def _parse_stale_after(value):
    if not value:
        return None
    if isinstance(value, datetime):
        parsed = value
    elif isinstance(value, str):
        try:
            parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
        except ValueError:
            return None
    else:
        return None
    if timezone.is_naive(parsed):
        parsed = timezone.make_aware(parsed)
    return parsed


def freshness_snapshot(items: list[dict]) -> dict:
    active = [item for item in items if item]
    now = timezone.now()
    stale_after_values = []
    fresh_records = 0
    stale_or_due_records = 0
    missing_source_records = 0
    missing_freshness_records = 0
    for item in active:
        status = item.get("status") or ""
        stale_after = _parse_stale_after(item.get("stale_after"))
        if stale_after:
            stale_after_values.append(stale_after)
        elif status == "fresh":
            missing_freshness_records += 1
        if not item.get("source_url"):
            missing_source_records += 1
        is_due = bool(stale_after and stale_after <= now)
        if status == "fresh" and stale_after and not is_due:
            fresh_records += 1
        else:
            stale_or_due_records += 1
    next_stale_after = min(stale_after_values).isoformat() if stale_after_values else ""
    return {
        "tracked_records": len(active),
        "fresh_records": fresh_records,
        "stale_or_due_records": stale_or_due_records,
        "missing_source_records": missing_source_records,
        "missing_freshness_records": missing_freshness_records,
        "next_stale_after": next_stale_after,
        "proof_complete": bool(active)
        and fresh_records == len(active)
        and missing_source_records == 0
        and missing_freshness_records == 0,
    }


ADVISORY_PROOF_REQUIRED_FEATURES = (
    "source_url",
    "stale_after",
    "scheduled_refresh",
    "circuit_breaker",
    "stale_fallback",
)
ADVISORY_REFRESH_CONTRACT = {
    "scheduled_refresh": "refresh_due_records",
    "stale_after_required": True,
    "source_url_required": True,
    "circuit_breaker": True,
    "stale_fallback": True,
}
ADVISORY_PROOF_SURFACE_CONTRACTS = (
    {
        "key": "recommendation_overview",
        "label": "Recommendation overview",
        "surface_type": "recommendation",
        "payload_path": "apps.integrations.views._build_recommendation_overview_payload",
        "required_sources": ["Yahoo Finance", "World Bank"],
        "contract_features": list(ADVISORY_PROOF_REQUIRED_FEATURES),
    },
    {
        "key": "investment_summary",
        "label": "Investment summary and watchlist",
        "surface_type": "recommendation",
        "payload_path": "apps.investments.views._investment_summary_payload",
        "required_sources": ["Yahoo Finance", "World Bank"],
        "contract_features": list(ADVISORY_PROOF_REQUIRED_FEATURES),
    },
    {
        "key": "travel_advisor_preview",
        "label": "Travel advisor preview",
        "surface_type": "recommendation",
        "payload_path": "apps.mobility.services.travel_advisor.TravelAdvisorService.build_advice",
        "required_sources": ["Powered by Google"],
        "contract_features": list(ADVISORY_PROOF_REQUIRED_FEATURES),
    },
    {
        "key": "risk_outlook",
        "label": "Risk outlook",
        "surface_type": "recommendation",
        "payload_path": "apps.risk.services.risk_intelligence.RiskIntelligenceService.build_outlook",
        "required_sources": ["World Bank"],
        "contract_features": list(ADVISORY_PROOF_REQUIRED_FEATURES),
    },
    {
        "key": "relationship_alignment",
        "label": "Relationship alignment",
        "surface_type": "relationship-adjacent",
        "payload_path": "apps.relationship.services.relationship_intelligence.build_relationship_alignment",
        "required_sources": ["Yahoo Finance", "World Bank"],
        "contract_features": list(ADVISORY_PROOF_REQUIRED_FEATURES),
    },
    {
        "key": "behavioral_fingerprint",
        "label": "Behavioral fingerprint",
        "surface_type": "relationship-adjacent",
        "payload_path": "apps.behavioral.services.build_behavioral_fingerprint",
        "required_sources": ["Yahoo Finance", "World Bank"],
        "contract_features": list(ADVISORY_PROOF_REQUIRED_FEATURES),
    },
    {
        "key": "behavioral_stress",
        "label": "Behavioral stress advisor",
        "surface_type": "relationship-adjacent",
        "payload_path": "apps.behavioral.services.build_behavioral_stress",
        "required_sources": ["Yahoo Finance", "World Bank"],
        "contract_features": list(ADVISORY_PROOF_REQUIRED_FEATURES),
    },
    {
        "key": "family_growth",
        "label": "Family growth planning",
        "surface_type": "relationship-adjacent",
        "payload_path": "apps.family.views._family_growth_payload",
        "required_sources": ["India Post", "NPS Trust"],
        "contract_features": list(ADVISORY_PROOF_REQUIRED_FEATURES),
    },
    {
        "key": "tax_optimizer",
        "label": "Tax optimizer",
        "surface_type": "recommendation",
        "payload_path": "apps.integrations.views._build_tax_optimizer_overview_payload",
        "required_sources": ["Income Tax Department", "India Post", "NPS Trust"],
        "contract_features": list(ADVISORY_PROOF_REQUIRED_FEATURES),
    },
)


def _normalize_evidence_items(evidence_items) -> list[dict]:
    if isinstance(evidence_items, dict):
        return [evidence_items]
    return [item for item in evidence_items or [] if isinstance(item, dict)]


def proof_contract_payload(*, evidence_items, freshness=None, required_sources=None, advisory_surface: str = "") -> dict:
    evidence = _normalize_evidence_items(evidence_items)
    freshness = freshness or freshness_snapshot(evidence)
    required_sources = list(required_sources or [])
    observed_sources = sorted(
        {
            str(item.get("source_name") or "").strip()
            for item in evidence
            if str(item.get("source_name") or "").strip()
        }
    )
    missing_required_sources = [source for source in required_sources if source not in observed_sources]
    return {
        "complete": bool(freshness.get("proof_complete")) and not missing_required_sources,
        "advisory_surface": advisory_surface,
        "required_sources": required_sources,
        "observed_sources": observed_sources,
        "tracked_records": freshness.get("tracked_records", 0),
        "fresh_records": freshness.get("fresh_records", 0),
        "stale_or_due_records": freshness.get("stale_or_due_records", 0),
        "missing_source_records": freshness.get("missing_source_records", 0),
        "missing_freshness_records": freshness.get("missing_freshness_records", 0),
        "missing_required_sources": missing_required_sources,
        "refresh_contract": dict(ADVISORY_REFRESH_CONTRACT),
    }


def advisory_proof_contract_snapshot() -> dict:
    surfaces = []
    for contract in ADVISORY_PROOF_SURFACE_CONTRACTS:
        contract_features = list(contract.get("contract_features", []))
        missing_features = [feature for feature in ADVISORY_PROOF_REQUIRED_FEATURES if feature not in contract_features]
        surfaces.append(
            {
                **contract,
                "missing_contract_features": missing_features,
                "complete": not missing_features,
            }
        )
    covered_surface_count = sum(1 for surface in surfaces if surface["complete"])
    return {
        "required_features": list(ADVISORY_PROOF_REQUIRED_FEATURES),
        "surface_count": len(surfaces),
        "covered_surface_count": covered_surface_count,
        "uncovered_surface_count": len(surfaces) - covered_surface_count,
        "scheduled_refresh": ADVISORY_REFRESH_CONTRACT["scheduled_refresh"],
        "healthy": covered_surface_count == len(surfaces),
        "new_signal_rule": "Do not add a new recommendation or relationship-adjacent signal unless it declares required sources, source URLs, stale-after deadlines, scheduled refresh, stale fallback, and circuit-breaker behavior.",
        "summary": (
            f"{covered_surface_count}/{len(surfaces)} recommendation or relationship-adjacent surface(s) declare the full proof contract."
        ),
        "surfaces": surfaces,
    }


BUDGET_YEAR_RE = re.compile(r"Budget\s*(20\d\d)\s*[-–]\s*(?:20)?(\d\d)\b", re.IGNORECASE)


def latest_budget_year(text: str, current_year: int) -> str:
    """Newest 'Budget YYYY-YY' named in page text, as '2026-27'; implausible years are ignored."""
    years = [int(start) for start, end in BUDGET_YEAR_RE.findall(text)
             if int(end) == (int(start) + 1) % 100 and 2020 <= int(start) <= current_year + 1]
    return f"{max(years)}-{str(max(years) + 1)[-2:]}" if years else ""


def _iso_or_empty(value) -> str:
    return value.isoformat() if value else ""


class VerifiedIntelligenceService:
    USER_AGENT = "AlfredAI/1.0 (verified-intelligence)"
    CIRCUIT_FAILURE_THRESHOLD = 3
    CIRCUIT_OPEN_MINUTES = 20
    REFRESH_BATCH_SIZE = 75
    # The scheduled job never fetches these: a past day's rates do not change, and the Travel planner renews its own rows.
    SELF_KEPT_SCOPES = ("fx-history", "travel_provider")
    STALE_LOOKAHEAD_HOURS = 6

    def cleanup_stale(self, retention_days: int = 90) -> None:
        now = timezone.now()
        VerifiedExternalInsight.objects.filter(status="fresh", stale_after__lt=now).update(status="stale")
        VerifiedExternalInsight.objects.filter(
            status__in=["failed", "rejected"],
            verified_at__lt=now - timedelta(days=retention_days),
        ).delete()
        VerifiedExternalInsight.objects.filter(
            is_active=False,
            verified_at__lt=now - timedelta(days=retention_days),
        ).delete()

    def world_bank_indicator(self, indicator_code: str, title: str, stale_days: int = 30, *, force: bool = False) -> InsightResult:
        endpoint = f"https://api.worldbank.org/v2/country/IND/indicator/{indicator_code}"
        cache_key = f"world-bank:{indicator_code}"
        return self._use_or_refresh(
            scope="macro",
            cache_key=cache_key,
            title=title,
            source_name="World Bank",
            source_url=f"{endpoint}?format=json&per_page=8",
            ttl=timedelta(days=stale_days),
            fetcher=lambda: self._fetch_world_bank(endpoint, title),
            force=force,
        )

    FX_SOURCE_URL = "https://api.frankfurter.dev/v1/latest?base=EUR"
    FX_HISTORY_URL = "https://api.frankfurter.dev/v1/{start}..{end}?base=EUR"
    FX_HISTORY_DAYS = 366

    def exchange_rates(self, *, force: bool = False) -> InsightResult:
        """ECB reference rates through Frankfurter; no user data is sent. A failed refresh keeps the last table."""
        return self._use_or_refresh(
            scope="fx",
            cache_key="ecb-daily",
            title="ECB reference exchange rates",
            source_name="European Central Bank via Frankfurter",
            source_url=self.FX_SOURCE_URL,
            ttl=timedelta(hours=12),
            fetcher=self._fetch_exchange_rates,
            force=force,
        )

    def _fetch_exchange_rates(self) -> tuple[dict, str, str]:
        from time import monotonic
        payload = public_http.request("GET", self.FX_SOURCE_URL, headers={"User-Agent": self.USER_AGENT},
                                      max_bytes=100_000, deadline=monotonic() + 8).json()
        if not isinstance(payload, dict) or payload.get("base") != "EUR" or not isinstance(payload.get("rates"), dict):
            raise ValueError("Exchange rate table has no EUR base.")
        rate_date, rates = self._checked_rates(payload.get("date", ""), payload["rates"])
        return ({"base": "EUR", "date": rate_date.isoformat(), "rates": rates},
                f"ECB reference rates for {rate_date.isoformat()} ({len(rates)} currencies).",
                "Reference rates for display only; recorded amounts keep their own currency.")

    @staticmethod
    def _checked_rates(day, raw) -> tuple[date, dict]:
        rate_date = date.fromisoformat(str(day))
        if rate_date > timezone.localdate() + timedelta(days=1):
            raise ValueError("Exchange rate table is dated in the future.")
        if not isinstance(raw, dict):
            raise ValueError("Exchange rate table has no rates.")
        rates = {"EUR": "1"}
        for code, value in raw.items():
            amount = Decimal(str(value)) if isinstance(value, (int, float, str)) and not isinstance(value, bool) else None
            if not (isinstance(code, str) and re.fullmatch(r"[A-Z]{3}", code) and amount is not None and amount.is_finite() and amount > 0):
                raise ValueError("Exchange rate table has an invalid rate.")
            rates[code] = format(amount, "f")
        if "INR" not in rates:
            raise ValueError("Exchange rate table has no INR rate.")
        return rate_date, rates

    def exchange_rate_history(self) -> int:
        """Keep one ECB table per business day (scope fx-history) so a past amount shows at its own day's rate.

        Fetches only the days missing up to the newest daily table, a year on the first run, in one range request.
        No user data is sent. Days are never overwritten, and cleanup_stale keeps them (they stay active).
        Returns how many days were added.
        """
        from time import monotonic
        from alfred_ai.services.exchange_rates import rate_table

        newest = rate_table()
        if not newest:
            return 0
        end = date.fromisoformat(newest["date"])
        stored = set(VerifiedExternalInsight.objects.filter(scope="fx-history", is_active=True).values_list("cache_key", flat=True))
        last = max(stored, default="")
        if last >= f"ecb:{end.isoformat()}":
            return 0
        start = date.fromisoformat(last[4:]) + timedelta(days=1) if last else end - timedelta(days=self.FX_HISTORY_DAYS)
        url = self.FX_HISTORY_URL.format(start=start.isoformat(), end=end.isoformat())
        if self._circuit_is_open("fx-history", "ecb", self.FX_HISTORY_URL):
            raise ValueError("Exchange rate history refresh is paused after repeated failures.")
        try:
            payload = public_http.request("GET", url, headers={"User-Agent": self.USER_AGENT},
                                          max_bytes=1_500_000, deadline=monotonic() + 20).json()
            if not isinstance(payload, dict) or payload.get("base") != "EUR" or not isinstance(payload.get("rates"), dict):
                raise ValueError("Exchange rate history has no EUR base.")
            days = [self._checked_rates(day, rates) for day, rates in payload["rates"].items()]
        except Exception as exc:
            error = safe_error_details(exc, "Exchange rate history refresh failed.", logger_name=__name__, field="error")
            self._record_circuit_failure("fx-history", "ecb", self.FX_HISTORY_URL, error["error"])
            raise
        self._clear_circuit("fx-history", "ecb", self.FX_HISTORY_URL)
        now = timezone.now()
        rows = []
        for rate_date, rates in days:
            key = f"ecb:{rate_date.isoformat()}"
            if key in stored or not start <= rate_date <= end:
                continue
            stored.add(key)
            table = {"base": "EUR", "date": rate_date.isoformat(), "rates": rates}
            rows.append(VerifiedExternalInsight(scope="fx-history", cache_key=key, title=f"ECB reference rates {rate_date.isoformat()}",
                source_name="European Central Bank via Frankfurter", source_url=url, payload=table,
                checksum=hashlib.sha256(json.dumps(table, sort_keys=True).encode("utf-8")).hexdigest(),
                summary="Reference rates for display only; recorded amounts keep their own currency.",
                status="fresh", fetched_at=now, verified_at=now, stale_after=now))
        VerifiedExternalInsight.objects.bulk_create(rows)
        return len(rows)

    def market_snapshot(self, stale_hours: int = 12, *, force: bool = False) -> InsightResult:
        def fetch():
            payload, summary, notes = self._fetch_market_snapshot()
            self._market_observation_expiry(payload)
            return payload, summary, notes

        result = self._use_or_refresh(
            scope="market",
            cache_key="india-equity-volatility",
            title="India Market Snapshot",
            source_name="Yahoo Finance",
            source_url="https://finance.yahoo.com/quote/%5ENSEI/",
            ttl=timedelta(hours=stale_hours),
            fetcher=fetch,
            force=force,
        )
        try:
            expires = self._market_observation_expiry(result.payload)
        except (ValueError, TypeError, KeyError, OverflowError):
            if result.cached and not force and result.evidence.get("status") == "fresh":
                return self.market_snapshot(stale_hours, force=True)
            return InsightResult({}, {**result.evidence, "status": "stale" if result.evidence.get("status") == "stale" else "failed",
                "summary": "Yahoo market observations unavailable: identity, dates or source coverage are missing, invalid or expired."}, result.cached)
        if result.evidence.get("status") != "fresh":
            return InsightResult({}, result.evidence, result.cached)
        fetched_expiry = _parse_stale_after(result.evidence.get("stale_after"))
        if fetched_expiry and expires < fetched_expiry:
            # Do not shorten a concurrent replacement containing different observations.
            checksum = hashlib.sha256(json.dumps(result.payload, sort_keys=True, default=str).encode("utf-8")).hexdigest()
            VerifiedExternalInsight.objects.filter(scope="market", cache_key="india-equity-volatility",
                source_url=result.evidence["source_url"], checksum=checksum, is_active=True,
                stale_after__gt=expires).update(stale_after=expires)
        result.evidence = {**result.evidence, "stale_after": min(expires, fetched_expiry or expires).isoformat()}
        return result

    def _market_observation_expiry(self, payload: dict) -> datetime:
        if not isinstance(payload, dict) or payload.get("market_schema_version") != 2:
            raise ValueError("Market observation provenance is missing.")
        now = timezone.now()
        expiries = []
        for key, symbol, price_key in (("nifty", "^NSEI", "nifty_close"), ("vix", "^INDIAVIX", "india_vix")):
            observation = payload["market_observations"][key]
            observed = datetime.fromisoformat(observation["observed_at"])
            price = payload[price_key]
            if (observation["symbol"] != symbol or timezone.is_naive(observed) or observed > now
                    or observed + timedelta(days=7) <= now or isinstance(price, bool)
                    or not isfinite(float(price)) or float(price) <= 0
                    or type(observation.get("observation_count")) is not int or not 1 <= observation["observation_count"] <= 400):
                raise ValueError("Market observation is invalid or expired.")
            expiries.append(observed + timedelta(days=7))
        baseline = datetime.fromisoformat(payload["market_observations"]["nifty"]["baseline_at"])
        latest = datetime.fromisoformat(payload["market_observations"]["nifty"]["observed_at"])
        rate = payload["one_month_return_pct"]
        if (timezone.is_naive(baseline) or not timedelta(days=30) <= latest - baseline <= timedelta(days=37)
                or isinstance(rate, bool) or not isfinite(float(rate))):
            raise ValueError("Market lookback evidence is insufficient.")
        volatility = payload.get("realized_volatility_pct")
        if volatility is not None and (isinstance(volatility, bool) or not isfinite(float(volatility))):
            raise ValueError("Market observation volatility is invalid.")
        return min(expiries)

    def _travel_insight(self, provider, parameters: dict, title: str, query: str, shape, force: bool = False) -> InsightResult:
        """Travel lookups use the planner's provider cache, budgets, terms checks and attribution, with no second cache."""
        from apps.mobility.services.travel.cache import query as travel_query
        result = travel_query(provider, parameters, force=force)
        payload = shape(result.payload) if result.success and not result.stale and not result.error else {}
        status = "fresh" if payload else "failed"  # Stale, blocked or failed provider data never counts as fresh.
        summary = f"{title}." if payload else f"{title} is unavailable ({result.error or 'no usable result'})."
        evidence = {**self._synthetic_evidence(title, provider.attribution, result.source_url or provider.source_url, query,
                                               status, summary, provider.attribution),
                    "fetched_at": result.retrieved_at or "", "verified_at": result.verified_at or "",
                    "stale_after": result.expires_at or ""}
        return InsightResult(payload, evidence, result.cached)

    def geocode_destination(self, destination: str, stale_days: int = 30, *, force: bool = False) -> InsightResult:
        from apps.mobility.services.travel.providers.geocoding import GooglePlaceSearch

        def shape(payload):
            items = payload.get("locations", [])
            if not items:
                return {}
            item = items[0]
            return {"display_name": ", ".join(filter(None, [item["name"], item.get("region"), item.get("country")])),
                    "latitude": float(item["lat"]), "longitude": float(item["lon"])}
        return self._travel_insight(GooglePlaceSearch(), {"name": destination}, f"Destination match for {destination}",
                                    destination, shape, force)

    def offbeat_suggestions(self, destination: str, stale_days: int = 14, *, force: bool = False) -> InsightResult:
        # shortcut: the old seven-query Nominatim search had no budget, rate limit or attribution, and the Travel
        # planner's sourced discovery replaces it. Restore only through a budgeted provider in travel/providers.
        title = f"Offbeat suggestions near {destination}"
        return InsightResult({"results": []}, self._synthetic_evidence(title, "Travel planner", "", destination, "failed",
            "Nearby suggestions come from the Travel planner, which applies provider budgets and terms."), False)

    def weather_snapshot(self, latitude: float, longitude: float, start_date: date, end_date: date, stale_hours: int = 8, *, force: bool = False) -> InsightResult:
        from apps.mobility.services.travel.providers.weather import GoogleWeather

        def shape(payload):
            return {key: payload.get(key) for key in ("average_max_temp", "average_min_temp", "precipitation_total", "wind_max")}
        return self._travel_insight(GoogleWeather(), {"latitude": latitude, "longitude": longitude,
            "start_date": start_date.isoformat(), "end_date": end_date.isoformat()},
            f"Weather forecast {start_date.isoformat()} to {end_date.isoformat()}", "", shape, force)

    def google_news_search(self, query: str, stale_hours: int = 8, *, force: bool = False) -> InsightResult:
        slug = slugify(query)[:120] or "news"
        feed_url = f"https://news.google.com/rss/search?q={quote_plus(query)}&hl=en-IN&gl=IN&ceid=IN:en"
        return self._use_or_refresh(
            scope="news",
            cache_key=f"google-news:{slug}",
            title=f"Google News search for {query}",
            source_name="Google News RSS",
            source_url=feed_url,
            ttl=timedelta(hours=stale_hours),
            query=query,
            fetcher=lambda: self._fetch_google_news(feed_url, query),
            force=force,
        )

    def remotive_jobs(self, search_term: str, stale_hours: int = 8, *, force: bool = False) -> InsightResult:
        slug = slugify(search_term)[:120] or "jobs"
        source_url = "https://remotive.com/api/remote-jobs"
        return self._use_or_refresh(
            scope="jobs",
            cache_key=f"remotive:{slug}",
            title=f"Remotive job search for {search_term}",
            source_name="Remotive Jobs API",
            source_url=source_url,
            ttl=timedelta(hours=stale_hours),
            query=search_term,
            fetcher=lambda: self._fetch_remotive_jobs(search_term),
            force=force,
        )

    def arbeitnow_jobs(self, search_term: str, stale_hours: int = 8, *, force: bool = False) -> InsightResult:
        slug = slugify(search_term)[:120] or "jobs"
        source_url = "https://www.arbeitnow.com/api/job-board-api"
        return self._use_or_refresh(
            scope="jobs",
            cache_key=f"arbeitnow:{slug}",
            title=f"Arbeitnow job search for {search_term}",
            source_name="Arbeitnow Job Board API",
            source_url=source_url,
            ttl=timedelta(hours=stale_hours),
            query=search_term,
            fetcher=lambda: self._fetch_arbeitnow_jobs(search_term),
            force=force,
        )

    def remoteok_jobs(self, search_term: str, stale_hours: int = 8, *, force: bool = False) -> InsightResult:
        slug = slugify(search_term)[:120] or "jobs"
        source_url = "https://remoteok.com/api"
        return self._use_or_refresh(
            scope="jobs",
            cache_key=f"remoteok:{slug}",
            title=f"Remote OK job search for {search_term}",
            source_name="Remote OK API",
            source_url=source_url,
            ttl=timedelta(hours=stale_hours),
            query=search_term,
            fetcher=lambda: self._fetch_remoteok_jobs(search_term),
            force=force,
        )

    def tax_regime_reference(self, stale_days: int = 45, *, force: bool = False) -> InsightResult:
        from apps.ml_engine.services.tax_policy import NEW, OLD, POLICY_VERSION, OFFICIAL_SOURCE

        result = self._static_reference(
            scope="tax",
            cache_key=f"india-income-tax-regimes:{POLICY_VERSION}",
            title="India income tax regime reference",
            source_name="Income Tax Department",
            source_url=OFFICIAL_SOURCE,
            ttl=timedelta(days=stale_days),
            payload={
                "financial_year": NEW.financial_year,
                "assessment_year": NEW.assessment_year,
                "policy_version": POLICY_VERSION,
                "rules_verified_at": NEW.verified_at,
                "freshness": "STATIC_REFERENCE",
                "old_regime_basic_exemption": 250000,
                "new_regime_basic_exemption": 400000,
                "standard_deduction_old": int(OLD.standard_deduction),
                "standard_deduction_new": int(NEW.standard_deduction),
            },
            summary="Versioned FY 2025-26 / AY 2026-27 ordinary-income tax policy reference.",
            notes="Static official-source rules verified 2026-10-01. Cache refresh does not re-verify legislation or extend support to another year.",
            force=force,
        )
        if result.payload.get("policy_version") == POLICY_VERSION and result.evidence.get("status") == "fresh":
            # Preserve obsolete evidence for history, but stop refreshing or
            # presenting the unversioned (and incorrect) rule table as active.
            VerifiedExternalInsight.objects.filter(
                scope="tax", cache_key="india-income-tax-regimes", is_active=True,
            ).update(is_active=False)
        return result

    def nps_tax_reference(self, stale_days: int = 45, *, force: bool = False) -> InsightResult:
        return self._static_reference(
            scope="tax",
            cache_key="india-nps-tax-benefit",
            title="NPS tax benefit reference",
            source_name="NPS Trust",
            source_url="https://npstrust.org.in/",
            ttl=timedelta(days=stale_days),
            payload={
                "section": "80CCD(1B)",
                "additional_limit": 50000,
                "instrument": "National Pension System",
            },
            summary="Official NPS Trust reference for additional 80CCD(1B) tax-benefit tracking.",
            notes="Use this as a policy reference only; final eligibility still depends on the user's filed tax profile.",
            force=force,
        )

    def ppf_reference(self, stale_days: int = 45, *, force: bool = False) -> InsightResult:
        return self._static_reference(
            scope="tax",
            cache_key="india-ppf-reference",
            title="PPF contribution reference",
            source_name="India Post",
            source_url="https://www.indiapost.gov.in/Financial/pages/content/post-office-saving-schemes.aspx",
            ttl=timedelta(days=stale_days),
            payload={
                "instrument": "Public Provident Fund",
                "section": "80C",
                "annual_limit": 150000,
            },
            summary="Official India Post reference for PPF contribution treatment under long-term tax-saving planning.",
            notes="PPF is tracked here as an official reference input for Alfred's deduction catalog and planning guidance.",
            force=force,
        )

    BUDGET_SOURCE_URL = "https://www.indiabudget.gov.in/"
    BUDGET_CACHE_KEY = "india-union-budget-publication"

    def budget_publication_check(self, stale_hours: int = 24, *, force: bool = False) -> InsightResult:
        """Notice-only: which Union Budget the official site lists. Never changes tax rules."""
        return self._use_or_refresh(
            scope="tax",
            cache_key=self.BUDGET_CACHE_KEY,
            title="Union Budget publication check",
            source_name="Ministry of Finance (India Budget)",
            source_url=self.BUDGET_SOURCE_URL,
            ttl=timedelta(hours=stale_hours),
            fetcher=self._fetch_budget_publication,
            force=force,
        )

    def stored_budget_publication(self) -> dict | None:
        """Latest successful check from the database; makes no network call."""
        record = (
            VerifiedExternalInsight.objects.filter(scope="tax", cache_key=self.BUDGET_CACHE_KEY, is_active=True,
                                                   status__in=("fresh", "stale"))
            .order_by("-verified_at", "-id").first()
        )
        if not record or not record.payload.get("latest_budget_year"):
            return None
        return {"latest_budget_year": record.payload["latest_budget_year"], "source_url": record.source_url,
                "checked_at": _iso_or_empty(record.verified_at), "status": record.status}

    def _fetch_budget_publication(self) -> tuple[dict, str, str]:
        if not public_http.robots_txt_allows(self.BUDGET_SOURCE_URL, "AlfredAI", headers={"User-Agent": self.USER_AGENT}):
            raise ValueError("The official Budget site's robots.txt does not allow automated reading.")
        response = public_http.request("GET", self.BUDGET_SOURCE_URL, headers={"User-Agent": self.USER_AGENT},
                                       content_types=("text/html",), max_bytes=3_000_000)
        latest = latest_budget_year(response.content.decode("utf-8", "replace"), timezone.localdate().year)
        if not latest:
            raise ValueError("The official Budget page did not name a Budget year.")
        return ({"latest_budget_year": latest, "page_sha256": response.response_hash},
                f"The official Budget site lists Budget {latest}.",
                "Notice only: tax rules change in ALFRED only after the enacted Finance Act is verified.")

    def macro_context(self) -> dict:
        unemployment = self.world_bank_indicator("SL.UEM.TOTL.ZS", "India unemployment rate")
        inflation = self.world_bank_indicator("FP.CPI.TOTL.ZG", "India inflation rate")
        market = self.market_snapshot()

        payload = {
            "unemployment": unemployment.payload,
            "inflation": inflation.payload,
            "market": market.payload,
        }

        evidence = [unemployment.evidence, inflation.evidence, market.evidence]
        return {"payload": payload, "evidence": evidence}

    def household_planning_context(self) -> dict:
        inflation = self.world_bank_indicator("FP.CPI.TOTL.ZG", "India inflation rate")
        market = self.market_snapshot()
        evidence = [inflation.evidence, market.evidence]
        return {
            "payload": {
                "inflation": inflation.payload,
                "market": market.payload,
            },
            "evidence": evidence,
            "freshness": freshness_snapshot(evidence),
            "notes": [
                "Household planning context is source-backed by inflation and market-volatility evidence.",
                "External evidence is used only to contextualize affordability and decision pressure.",
            ],
        }

    def _static_reference(
        self,
        *,
        scope: str,
        cache_key: str,
        title: str,
        source_name: str,
        source_url: str,
        ttl: timedelta,
        payload: dict,
        summary: str,
        notes: str,
        force: bool = False,
    ) -> InsightResult:
        return self._use_or_refresh(
            scope=scope,
            cache_key=cache_key,
            title=title,
            source_name=source_name,
            source_url=source_url,
            ttl=ttl,
            fetcher=lambda: (payload, summary, notes),
            force=force,
        )

    def _use_or_refresh(self, scope: str, cache_key: str, title: str, source_name: str, source_url: str, ttl: timedelta, fetcher, query: str = "", force: bool = False) -> InsightResult:
        record = (
            VerifiedExternalInsight.objects.filter(scope=scope, cache_key=cache_key, source_url=source_url, is_active=True)
            .order_by("-verified_at", "-id")
            .first()
        )
        if record and record.status == "fresh" and not record.is_fresh:  # the daily clean-up does the rest of the table
            record.status = "stale"
            record.save(update_fields=["status"])
        if record and record.is_fresh and not force:
            return InsightResult(record.payload, self._serialize_evidence(record), True)

        if self._circuit_is_open(scope, cache_key, source_url):
            note = self._circuit_note(scope, cache_key, source_url)
            if record:
                if record.status == "fresh":
                    record.status = "stale"
                self._record_refresh_observation(
                    record,
                    "skipped",
                    note,
                    record_status=record.status,
                )
                return InsightResult(record.payload, self._serialize_evidence(record, note), True)
            return InsightResult(
                {},
                self._synthetic_evidence(title, source_name, source_url, query, "failed", f"{title} refresh is paused by the circuit breaker.", note),
                True,
            )

        try:
            payload, summary, notes = fetcher()
        except Exception as exc:
            error = safe_error_details(exc, "External source refresh failed.", logger_name=__name__, field="error")
            breaker_state = self._record_circuit_failure(scope, cache_key, source_url, error["error"])
            breaker_note = self._circuit_state_message(breaker_state)
            if record:
                if record.status == "fresh":
                    record.status = "stale"
                self._record_refresh_observation(
                    record,
                    "failed",
                    f"{error['error']} Reference: {error['error_id']}. {breaker_note}",
                    record_status=record.status,
                )
                return InsightResult(record.payload, self._serialize_evidence(record, breaker_note), True)
            failed = self._store(
                scope=scope,
                cache_key=cache_key,
                title=title,
                source_name=source_name,
                source_url=source_url,
                query=query,
                payload=error,
                summary=f"{title} could not be refreshed.",
                ttl=ttl,
                status="failed",
                notes=f"{error['error']} Reference: {error['error_id']}. {breaker_note}",
            )
            return InsightResult({}, self._serialize_evidence(failed), False)

        self._clear_circuit(scope, cache_key, source_url)
        stored = self._store(
            scope=scope,
            cache_key=cache_key,
            title=title,
            source_name=source_name,
            source_url=source_url,
            query=query,
            payload=payload,
            summary=summary,
            ttl=ttl,
            status="fresh",
            notes=notes,
        )
        return InsightResult(payload, self._serialize_evidence(stored), False)

    def refresh_due_records(
        self,
        batch_size: int | None = None,
        *,
        write_proof: bool = False,
        proof_path: str | Path | None = None,
    ) -> dict:
        self.cleanup_stale()
        now = timezone.now()
        batch_size = max(1, int(batch_size or self.REFRESH_BATCH_SIZE))
        health_before = self.refresh_health_snapshot(now=now)
        candidate_filter = Q(status__in=["stale", "failed", "rejected"]) | Q(
            stale_after__lte=now + timedelta(hours=self.STALE_LOOKAHEAD_HOURS)
        )
        candidate_queryset = VerifiedExternalInsight.objects.filter(is_active=True).exclude(
            scope__in=self.SELF_KEPT_SCOPES).filter(candidate_filter)
        candidate_count = candidate_queryset.count()
        capacity_gap = max(candidate_count - batch_size, 0)
        candidates = list(
            # Longest untried first, so sources that keep failing cannot hold every place in the batch.
            candidate_queryset.order_by(F("last_refresh_attempt_at").asc(nulls_first=True), "stale_after",
                                        "-verified_at", "-id")[:batch_size]
        )

        processed = 0
        refreshed = 0
        skipped = 0
        failed = 0
        seen = set()
        per_scope = {}
        records = []
        for record in candidates:
            key = (record.scope, record.cache_key, record.source_url)
            if key in seen:
                skipped += 1
                self._record_refresh_observation(
                    record,
                    "skipped",
                    "Duplicate active source record skipped within the same refresh batch.",
                )
                self._increment_refresh_scope(per_scope, record.scope, "skipped", processed=False)
                records.append(self._refresh_record_outcome(record, "skipped", "duplicate_source"))
                continue
            seen.add(key)
            processed += 1
            outcome = self._refresh_record(record)
            if outcome == "refreshed":
                refreshed += 1
            elif outcome == "skipped":
                skipped += 1
            else:
                failed += 1
            self._increment_refresh_scope(per_scope, record.scope, outcome)
            records.append(self._refresh_record_outcome(record, outcome))

        health_after = self.refresh_health_snapshot()
        watchlist_before = health_before["watchlist_records"]
        watchlist_after = health_after["watchlist_records"]

        result = {
            "processed": processed,
            "refreshed": refreshed,
            "skipped": skipped,
            "failed": failed,
            "batch_size": batch_size,
            "scheduled_refresh_batch_size": self.REFRESH_BATCH_SIZE,
            "candidate_records": candidate_count,
            "capacity_gap_records": capacity_gap,
            "batch_limited": candidate_count > batch_size,
            "started_at": now.isoformat(),
            "completed_at": timezone.now().isoformat(),
            "watchlist_before": watchlist_before,
            "watchlist_after": watchlist_after,
            "watchlist_reduced": watchlist_after < watchlist_before,
            "last_refresh_attempt_at": health_after["last_refresh_attempt_at"],
            "last_refresh_success_at": health_after["last_refresh_success_at"],
            "per_scope": [per_scope[key] for key in sorted(per_scope)],
            "per_scope_health": health_after["per_scope"],
            "records": records,
        }
        if write_proof or proof_path:
            result["refresh_proof"] = self.write_refresh_proof(result, proof_path=proof_path)
        return result

    def write_refresh_proof(self, refresh_result: dict, *, proof_path: str | Path | None = None) -> dict:
        path = evidence_refresh_proof_path(proof_path)
        refresh_health = self.refresh_health_snapshot()
        refresh_result_payload = {
            key: value
            for key, value in dict(refresh_result).items()
            if key != "refresh_proof"
        }
        summary = {
            "summary_version": 1,
            "source": EVIDENCE_REFRESH_PROOF_SOURCE,
            "generated_at_utc": timezone.now().isoformat(),
            "refresh_result": refresh_result_payload,
            "refresh_health": refresh_health,
        }
        validation = validate_evidence_refresh_proof(summary, proof_path=str(path))
        summary["validation"] = validation
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(summary, indent=2, sort_keys=True, default=str), encoding="utf-8")
        summary["proof_path"] = str(path)
        return summary

    def refresh_health_snapshot(self, now=None) -> dict:
        now = now or timezone.now()
        active = VerifiedExternalInsight.objects.filter(is_active=True).exclude(scope__in=self.SELF_KEPT_SCOPES)
        watchlist_filter = Q(status__in=["stale", "failed", "rejected"]) | Q(stale_after__lte=now)
        scheduled_cutoff = now + timedelta(hours=self.STALE_LOOKAHEAD_HOURS)
        scheduled_filter = Q(status__in=["stale", "failed", "rejected"]) | Q(stale_after__lte=scheduled_cutoff)
        watchlist = active.filter(watchlist_filter)
        fresh = active.filter(status="fresh", stale_after__gt=now)
        due = active.filter(status="fresh", stale_after__lte=now)
        scheduled_candidates = active.filter(scheduled_filter)
        status_counts = {item["status"]: item["count"] for item in active.values("status").annotate(count=Count("id"))}

        last_attempt = active.exclude(last_refresh_attempt_at__isnull=True).aggregate(value=Max("last_refresh_attempt_at"))["value"]
        last_success = active.exclude(last_refresh_success_at__isnull=True).aggregate(value=Max("last_refresh_success_at"))["value"]
        legacy_success = fresh.aggregate(value=Max("verified_at"))["value"]
        if legacy_success and (not last_success or legacy_success > last_success):
            last_success = legacy_success

        per_scope = []
        for scope in sorted(active.order_by().values_list("scope", flat=True).distinct()):
            scoped = active.filter(scope=scope)
            scoped_watchlist = scoped.filter(watchlist_filter)
            scoped_fresh = scoped.filter(status="fresh", stale_after__gt=now)
            scoped_scheduled_candidates = scoped.filter(scheduled_filter)
            scope_last_attempt = scoped.exclude(last_refresh_attempt_at__isnull=True).aggregate(value=Max("last_refresh_attempt_at"))["value"]
            scope_last_success = scoped.exclude(last_refresh_success_at__isnull=True).aggregate(value=Max("last_refresh_success_at"))["value"]
            scope_legacy_success = scoped_fresh.aggregate(value=Max("verified_at"))["value"]
            if scope_legacy_success and (not scope_last_success or scope_legacy_success > scope_last_success):
                scope_last_success = scope_legacy_success
            per_scope.append(
                {
                    "scope": scope,
                    "active_records": scoped.count(),
                    "fresh_records": scoped_fresh.count(),
                    "watchlist_records": scoped_watchlist.count(),
                    "due_records": scoped.filter(status="fresh", stale_after__lte=now).count(),
                    "scheduled_candidate_records": scoped_scheduled_candidates.count(),
                    "stale_records": scoped.filter(status="stale").count(),
                    "failed_records": scoped.filter(status="failed").count(),
                    "rejected_records": scoped.filter(status="rejected").count(),
                    "last_refresh_attempt_at": _iso_or_empty(scope_last_attempt),
                    "last_refresh_success_at": _iso_or_empty(scope_last_success),
                }
            )

        oldest_watchlist_at = watchlist.aggregate(value=Min("stale_after"))["value"]
        next_due_at = oldest_watchlist_at if oldest_watchlist_at else fresh.aggregate(value=Min("stale_after"))["value"]
        active_count = active.count()
        fresh_count = fresh.count()
        watchlist_count = watchlist.count()
        due_count = due.count()
        scheduled_candidate_count = scheduled_candidates.count()
        capacity_gap = max(scheduled_candidate_count - self.REFRESH_BATCH_SIZE, 0)
        scheduled_refresh_healthy = active_count > 0 and watchlist_count == 0 and capacity_gap == 0
        if capacity_gap:
            capacity_summary = (
                f" Scheduled refresh capacity is {self.REFRESH_BATCH_SIZE} record(s), "
                f"leaving a {capacity_gap}-record candidate gap inside the {self.STALE_LOOKAHEAD_HOURS}-hour lookahead."
            )
        elif scheduled_candidate_count:
            capacity_summary = (
                f" {scheduled_candidate_count} record(s) are inside the {self.STALE_LOOKAHEAD_HOURS}-hour refresh lookahead "
                f"and fit in the scheduled batch."
            )
        else:
            capacity_summary = " No active records are due inside the scheduled refresh lookahead."
        return {
            "active_records": active_count,
            "fresh_records": fresh_count,
            "watchlist_records": watchlist_count,
            "due_records": due_count,
            "stale_records": status_counts.get("stale", 0),
            "failed_records": status_counts.get("failed", 0),
            "rejected_records": status_counts.get("rejected", 0),
            "scheduled_candidate_records": scheduled_candidate_count,
            "scheduled_refresh_batch_size": self.REFRESH_BATCH_SIZE,
            "stale_lookahead_hours": self.STALE_LOOKAHEAD_HOURS,
            "capacity_gap_records": capacity_gap,
            "batch_limited": capacity_gap > 0,
            "freshness_healthy": active_count > 0 and watchlist_count == 0,
            "scheduled_refresh_healthy": scheduled_refresh_healthy,
            "last_refresh_attempt_at": _iso_or_empty(last_attempt),
            "last_refresh_success_at": _iso_or_empty(last_success),
            "next_due_at": _iso_or_empty(next_due_at),
            "oldest_watchlist_stale_after": _iso_or_empty(oldest_watchlist_at),
            "per_scope": per_scope,
            "healthy": scheduled_refresh_healthy,
            "summary": (
                f"{fresh_count}/{active_count} active evidence record(s) are fresh; "
                f"{watchlist_count} stale, failed, rejected, or due record(s) are on the watchlist."
                f"{capacity_summary}"
            ),
        }

    def guardrail_snapshot(self) -> dict:
        proof_contract = advisory_proof_contract_snapshot()
        refresh_health = self.refresh_health_snapshot()
        refresh_proof = load_evidence_refresh_proof()
        return {
            "circuit_failure_threshold": self.CIRCUIT_FAILURE_THRESHOLD,
            "circuit_open_minutes": self.CIRCUIT_OPEN_MINUTES,
            "refresh_batch_size": self.REFRESH_BATCH_SIZE,
            "stale_lookahead_hours": self.STALE_LOOKAHEAD_HOURS,
            "proof_contract": proof_contract,
            "refresh_health": refresh_health,
            "refresh_proof": refresh_proof,
            "fault_tolerance": [
                "Repeated upstream failures trip a circuit breaker before more external calls are attempted.",
                "If a verified record already exists, Alfred falls back to the latest stored payload instead of failing the dashboard outright.",
                "Scheduled refresh is batch-limited so one bad source cannot overload the whole refresh cycle, and health telemetry reports when the candidate set exceeds that capacity.",
                "Refresh health exposes processed, refreshed, skipped, failed, per-scope watchlist, due, scheduled-candidate, last-attempt, and last-success outcomes.",
                "The scheduled refresh runner can write an evidence-refresh proof artifact so healthy runs are auditable outside the database.",
                "Stale cleanup only removes failed or inactive records after retention windows instead of deleting active evidence aggressively.",
                proof_contract["new_signal_rule"],
            ],
        }

    @transaction.atomic
    def _store(
        self,
        scope: str,
        cache_key: str,
        title: str,
        source_name: str,
        source_url: str,
        query: str,
        payload: dict,
        summary: str,
        ttl: timedelta,
        status: str,
        notes: str,
    ) -> VerifiedExternalInsight:
        checksum = hashlib.sha256(json.dumps(payload, sort_keys=True, default=str).encode("utf-8")).hexdigest()
        VerifiedExternalInsight.objects.filter(scope=scope, cache_key=cache_key, source_url=source_url, is_active=True).update(is_active=False)
        now = timezone.now()
        return VerifiedExternalInsight.objects.create(
            scope=scope,
            cache_key=cache_key,
            title=title,
            source_name=source_name,
            source_url=source_url,
            query=query,
            summary=summary,
            payload=payload,
            checksum=checksum,
            status=status,
            fetched_at=now,
            verified_at=now,
            stale_after=now + ttl,
            last_refresh_attempt_at=now,
            last_refresh_success_at=now if status == "fresh" else None,
            last_refresh_status="refreshed" if status == "fresh" else status,
            last_refresh_error="" if status == "fresh" else notes[:1000],
            notes=notes,
            is_active=True,
        )

    def _serialize_evidence(self, record: VerifiedExternalInsight, extra_note: str = "") -> dict:
        return {
            "title": record.title,
            "source_name": record.source_name,
            "source_url": record.source_url,
            "summary": record.summary,
            "status": record.status,
            "fetched_at": record.fetched_at.isoformat(),
            "verified_at": record.verified_at.isoformat(),
            "stale_after": record.stale_after.isoformat(),
            "last_refresh_attempt_at": _iso_or_empty(record.last_refresh_attempt_at),
            "last_refresh_success_at": _iso_or_empty(record.last_refresh_success_at),
            "last_refresh_status": record.last_refresh_status,
            "last_refresh_error": record.last_refresh_error,
            "query": record.query,
            "notes": " ".join(part for part in [record.notes, extra_note] if part).strip(),
        }

    def _synthetic_evidence(self, title: str, source_name: str, source_url: str, query: str, status: str, summary: str, notes: str = "") -> dict:
        return {
            "title": title,
            "source_name": source_name,
            "source_url": source_url,
            "summary": summary,
            "status": status,
            "fetched_at": "",
            "verified_at": "",
            "stale_after": "",
            "last_refresh_attempt_at": "",
            "last_refresh_success_at": "",
            "last_refresh_status": status,
            "last_refresh_error": notes,
            "query": query,
            "notes": notes,
        }

    def _refresh_record(self, record: VerifiedExternalInsight) -> str:
        try:
            if record.scope == "macro" and record.cache_key.startswith("world-bank:"):
                indicator = record.cache_key.split(":", 1)[1]
                return self._run_refresh_adapter(record, lambda: self.world_bank_indicator(indicator, record.title, force=True))
            if record.scope == "fx" and record.cache_key == "ecb-daily":
                return self._run_refresh_adapter(record, lambda: self.exchange_rates(force=True))
            if record.scope == "market" and record.cache_key == "india-equity-volatility":
                return self._run_refresh_adapter(record, lambda: self.market_snapshot(force=True))
            if record.scope == "travel":
                # Travel lookups now live in the planner's provider cache; the advisor's old copies are retired, not re-fetched.
                VerifiedExternalInsight.objects.filter(pk=record.pk).update(is_active=False)
                return "skipped"
            if record.scope == "news" and record.query:
                return self._run_refresh_adapter(record, lambda: self.google_news_search(record.query, force=True))
            if record.scope == "jobs" and record.query:
                if record.cache_key.startswith("arbeitnow:"):
                    return self._run_refresh_adapter(record, lambda: self.arbeitnow_jobs(record.query, force=True))
                elif record.cache_key.startswith("remoteok:"):
                    return self._run_refresh_adapter(record, lambda: self.remoteok_jobs(record.query, force=True))
                return self._run_refresh_adapter(record, lambda: self.remotive_jobs(record.query, force=True))
            if record.scope == "tax" and (record.cache_key == "india-income-tax-regimes"
                                           or record.cache_key.startswith("india-income-tax-regimes:")):
                return self._run_refresh_adapter(record, lambda: self.tax_regime_reference(force=True))
            if record.scope == "tax" and record.cache_key == "india-nps-tax-benefit":
                return self._run_refresh_adapter(record, lambda: self.nps_tax_reference(force=True))
            if record.scope == "tax" and record.cache_key == "india-ppf-reference":
                return self._run_refresh_adapter(record, lambda: self.ppf_reference(force=True))
            if record.scope == "tax" and record.cache_key == self.BUDGET_CACHE_KEY:
                return self._run_refresh_adapter(record, lambda: self.budget_publication_check(force=True))
        except Exception as exc:
            fallback_status = "stale" if record.status == "fresh" else record.status
            error = safe_error_details(exc, "External source refresh failed.", logger_name=__name__)
            self._record_refresh_observation(record, "failed", f"{error['detail']} Reference: {error['error_id']}.", record_status=fallback_status)
            return "failed"
        self._record_refresh_observation(record, "skipped", "No refresh adapter is registered for this evidence record.")
        return "skipped"

    def _run_refresh_adapter(self, record: VerifiedExternalInsight, refresh_call) -> str:
        try:
            result = refresh_call()
        except Exception as exc:
            fallback_status = "stale" if record.status == "fresh" else record.status
            error = safe_error_details(exc, "External source refresh failed.", logger_name=__name__)
            self._record_refresh_observation(record, "failed", f"{error['detail']} Reference: {error['error_id']}.", record_status=fallback_status)
            return "failed"
        outcome, note = self._refresh_outcome_from_result(result)
        if outcome == "refreshed":
            self._record_refresh_observation(record, "refreshed", "", success=True)
        elif outcome == "skipped":
            self._record_refresh_observation(record, "skipped", note)
        else:
            fallback_status = "stale" if record.status == "fresh" else record.status
            self._record_refresh_observation(record, "failed", note, record_status=fallback_status)
        return outcome

    def _refresh_outcome_from_result(self, result) -> tuple[str, str]:
        if not isinstance(result, InsightResult):
            return "refreshed", ""
        evidence = result.evidence or {}
        status = evidence.get("status") or ""
        notes = evidence.get("notes") or evidence.get("summary") or ""
        if status == "fresh":
            return ("skipped" if result.cached else "refreshed"), notes
        if "circuit breaker" in notes.lower() or "paused by the circuit" in notes.lower():
            return "skipped", notes
        return "failed", notes

    def _record_refresh_observation(
        self,
        record: VerifiedExternalInsight,
        refresh_status: str,
        error_message: str = "",
        *,
        success: bool = False,
        record_status: str | None = None,
    ) -> None:
        now = timezone.now()
        record.last_refresh_attempt_at = now
        record.last_refresh_status = refresh_status[:32]
        record.last_refresh_error = "" if refresh_status == "refreshed" else (error_message or "")[:1000]
        update_fields = ["last_refresh_attempt_at", "last_refresh_status", "last_refresh_error"]
        if success:
            record.last_refresh_success_at = now
            update_fields.append("last_refresh_success_at")
        if record_status:
            record.status = record_status
            update_fields.append("status")
        record.save(update_fields=update_fields)

    def _increment_refresh_scope(self, per_scope: dict, scope: str, outcome: str, *, processed: bool = True) -> None:
        bucket = per_scope.setdefault(
            scope,
            {
                "scope": scope,
                "processed": 0,
                "refreshed": 0,
                "skipped": 0,
                "failed": 0,
            },
        )
        if processed:
            bucket["processed"] += 1
        if outcome == "refreshed":
            bucket["refreshed"] += 1
        elif outcome == "failed":
            bucket["failed"] += 1
        elif outcome == "skipped":
            bucket["skipped"] += 1
        else:
            bucket["failed"] += 1

    def _refresh_record_outcome(self, record: VerifiedExternalInsight, outcome: str, reason: str = "") -> dict:
        return {
            "id": record.id,
            "scope": record.scope,
            "cache_key": record.cache_key,
            "source_name": record.source_name,
            "status": outcome,
            "reason": reason or record.last_refresh_error,
        }

    def _circuit_cache_key(self, scope: str, cache_key: str, source_url: str) -> str:
        digest = hashlib.sha256(f"{scope}|{cache_key}|{source_url}".encode("utf-8")).hexdigest()[:24]
        return f"verified-intelligence:circuit:{digest}"

    def _read_circuit(self, scope: str, cache_key: str, source_url: str) -> dict:
        return cache.get(self._circuit_cache_key(scope, cache_key, source_url), {}) or {}

    def _clear_circuit(self, scope: str, cache_key: str, source_url: str) -> None:
        cache.delete(self._circuit_cache_key(scope, cache_key, source_url))

    def _circuit_is_open(self, scope: str, cache_key: str, source_url: str) -> bool:
        state = self._read_circuit(scope, cache_key, source_url)
        opened_until = state.get("opened_until")
        if not opened_until:
            return False
        return timezone.now() < datetime.fromisoformat(opened_until)

    def _record_circuit_failure(self, scope: str, cache_key: str, source_url: str, error_message: str) -> dict:
        state = self._read_circuit(scope, cache_key, source_url)
        failures = int(state.get("failure_count", 0)) + 1
        opened_until = ""
        if failures >= self.CIRCUIT_FAILURE_THRESHOLD:
            opened_until = (timezone.now() + timedelta(minutes=self.CIRCUIT_OPEN_MINUTES)).isoformat()
        updated = {
            "failure_count": failures,
            "opened_until": opened_until,
            "last_error": error_message[:300],
            "updated_at": timezone.now().isoformat(),
        }
        timeout_seconds = max(self.CIRCUIT_OPEN_MINUTES * 60, 3600)
        cache.set(self._circuit_cache_key(scope, cache_key, source_url), updated, timeout=timeout_seconds)
        return updated

    def _circuit_state_message(self, state: dict) -> str:
        if state.get("opened_until"):
            return f"Circuit breaker is open until {state['opened_until']} after {state.get('failure_count', 0)} consecutive failures."
        return f"Failure count for this source is now {state.get('failure_count', 0)}."

    def _circuit_note(self, scope: str, cache_key: str, source_url: str) -> str:
        state = self._read_circuit(scope, cache_key, source_url)
        if not state:
            return ""
        return self._circuit_state_message(state)

    def _fetch_world_bank(self, endpoint: str, title: str) -> tuple[dict, str, str]:
        response = public_http.request("GET",
            endpoint,
            params={"format": "json", "per_page": 8},
            headers={"User-Agent": self.USER_AGENT},
        )
        payload = response.json()
        series = payload[1] if isinstance(payload, list) and len(payload) > 1 else []
        items = [{"year": row.get("date"), "value": row.get("value")} for row in series if row.get("value") is not None]
        latest = items[0] if items else {"year": "", "value": None}
        summary = f"{title} latest available India value is {latest['value']} for {latest['year']}."
        return {
            "latest_year": latest["year"],
            "latest_value": latest["value"],
            "series": items[:5],
        }, summary, "Indicator is cached from the World Bank API and marked stale after the configured freshness window."

    def _fetch_market_snapshot(self) -> tuple[dict, str, str]:
        nifty_history = self._fetch_yahoo_chart("%5ENSEI", range_value="3mo", interval="1d")
        vix_history = self._fetch_yahoo_chart("%5EINDIAVIX", range_value="1mo", interval="1d")
        close = nifty_history["close"]
        latest = close[-1]
        observed = datetime.fromtimestamp(nifty_history["timestamp"][-1], datetime_timezone.utc)
        candidates = [(stamp, value) for stamp, value in zip(nifty_history["timestamp"], close)
                      if datetime.fromtimestamp(stamp, datetime_timezone.utc) <= observed - timedelta(days=30)]
        if not candidates or observed - datetime.fromtimestamp(candidates[-1][0], datetime_timezone.utc) > timedelta(days=37):
            raise ValueError("NIFTY 50 lacks a dated 30-day baseline.")
        baseline_stamp, month_ago = candidates[-1]
        month_return = float(round((latest / month_ago - 1) * 100, 2))
        pct_changes = []
        for idx in range(1, len(close)):
            previous = close[idx - 1]
            current = close[idx]
            if previous:
                pct_changes.append(float((current - previous) / previous))
        tail = pct_changes[-20:]
        if len(tail) >= 2:
            avg = sum(tail) / len(tail)
            variance = sum((item - avg) ** 2 for item in tail) / len(tail)
            realized_vol = round((variance ** 0.5) * (252 ** 0.5) * 100, 2)
        else:
            realized_vol = None
        vix_close = vix_history["close"]
        vix_latest = round(float(vix_close[-1]), 2)
        vix_observed = datetime.fromtimestamp(vix_history["timestamp"][-1], datetime_timezone.utc)

        summary = (
            f"NIFTY 50 observed daily value {latest:.2f} at {observed.isoformat()}, "
            f"30-day lookback return {month_return:.2f}% from {datetime.fromtimestamp(baseline_stamp, datetime_timezone.utc).date()}. "
            f"India VIX observed value {vix_latest:.2f} at {vix_observed.isoformat()}. "
            "Daily bars are source observations, not independently verified exchange closing prices."
        )
        return {
            "nifty_close": float(round(latest, 2)),
            "one_month_return_pct": month_return,
            "realized_volatility_pct": realized_vol,
            "india_vix": vix_latest,
            "market_schema_version": 2,
            "market_observations": {
                "nifty": {"symbol": "^NSEI", "observed_at": observed.isoformat(), "observation_count": len(close),
                    "baseline_at": datetime.fromtimestamp(baseline_stamp, datetime_timezone.utc).isoformat()},
                "vix": {"symbol": "^INDIAVIX", "observed_at": vix_observed.isoformat(), "observation_count": len(vix_close)},
            },
        }, summary, "Yahoo observations expire within seven calendar days or the fetch TTL, whichever is earlier. Volatility uses observation returns on a 252-observation scale, not a forecast."

    def _fetch_yahoo_chart(self, symbol: str, range_value: str, interval: str, max_points: int = 400) -> dict:
        response = public_http.request("GET",
            f"https://query1.finance.yahoo.com/v8/finance/chart/{symbol}",
            params={"range": range_value, "interval": interval},
            headers={"User-Agent": self.USER_AGENT},
            accepted_statuses=(200, 404),  # 404: Yahoo is up but has no such symbol, which is not an outage
        )
        if response.status == 404:
            raise ValueError("Yahoo Finance has no prices under that symbol. Check it, or type the company's name in Research.")
        try:
            chart = response.json()["chart"]
            if chart.get("error") or len(chart["result"]) != 1:
                raise ValueError("Yahoo chart is unavailable.")
            result = chart["result"][0]
            if result["meta"]["symbol"] != unquote(symbol):
                raise ValueError("Yahoo instrument identity mismatch.")
            timestamps = result["timestamp"]
            quote = result["indicators"]["quote"][0]
            prices = quote["close"]
            if not isinstance(timestamps, list) or not isinstance(prices, list) or not 1 <= len(timestamps) <= max_points or len(prices) != len(timestamps):
                raise ValueError("Yahoo observation arrays are invalid.")
            observations = {}
            for stamp, raw in zip(timestamps, prices):
                if type(stamp) is not int or stamp <= 0:
                    raise ValueError("Yahoo observation timestamp is invalid.")
                value = None if raw is None else Decimal(str(raw))
                if value is not None and (isinstance(raw, bool) or not value.is_finite() or value <= 0 or not isfinite(float(value))):
                    raise ValueError("Yahoo observed price is invalid.")
                if stamp in observations and observations[stamp] != value:
                    raise ValueError("Yahoo observation conflicts with its duplicate.")
                observations[stamp] = value
            dates = sorted(observations)
            # Yahoo opens the next session's daily bar (no price, often a future start time) around 00:00 UTC.
            while dates and observations[dates[-1]] is None:
                dates.pop()
            if not dates:
                raise ValueError("Latest Yahoo daily value is missing.")
            if datetime.fromtimestamp(dates[-1], datetime_timezone.utc) > timezone.now():
                raise ValueError("Yahoo observation timestamp is invalid.")
            if interval == "1d":  # a day that is still trading has no close yet; its bar holds the price of the moment
                session = (result["meta"].get("currentTradingPeriod") or {}).get("regular") or {}
                if type(session.get("start")) is int and type(session.get("end")) is int and timezone.now().timestamp() < session["end"]:
                    dates = [stamp for stamp in dates if stamp < session["start"]]
            valid = [(stamp, observations[stamp]) for stamp in dates if observations[stamp] is not None]
            if not valid:
                raise ValueError("Yahoo has no daily close yet.")

            def side(name):
                """The day's high or low, aligned with the closes; a missing or invalid value stays None."""
                raw = quote.get(name)
                if not isinstance(raw, list) or len(raw) != len(timestamps):
                    return None
                by_stamp, out = dict(zip(timestamps, raw)), []
                for stamp, _ in valid:
                    value = by_stamp.get(stamp)
                    try:
                        value = None if value is None or isinstance(value, bool) else Decimal(str(value))
                    except InvalidOperation:
                        value = None
                    out.append(value if value is not None and value.is_finite() and value > 0 else None)
                return out

            return {"close": [value for _, value in valid], "timestamp": [stamp for stamp, _ in valid],
                    "high": side("high"), "low": side("low"),
                    "currency": str(result["meta"].get("currency") or "").upper()[:3] or None}
        except (KeyError, TypeError, AttributeError, IndexError, InvalidOperation, OverflowError, OSError) as exc:
            raise ValueError("Yahoo chart evidence is malformed.") from exc

    def _fetch_google_news(self, feed_url: str, query: str) -> tuple[dict, str, str]:
        response = public_http.request("GET", feed_url, headers={"User-Agent": self.USER_AGENT},
            content_types=("application/rss+xml", "application/atom+xml", "application/xml", "text/xml"),
            max_bytes=2_000_000)
        parsed = feedparser.parse(response.content)
        items = []
        for entry in parsed.entries[:8]:
            source = ""
            if getattr(entry, "source", None):
                source = entry.source.get("title", "")
            items.append(
                {
                    "title": entry.get("title", ""),
                    "link": entry.get("link", ""),
                    "published": entry.get("published", ""),
                    "source": source,
                }
            )
        summary = f"Loaded {len(items)} recent news items for query '{query}'."
        return {"items": items}, summary, "News feed is cached from Google News RSS and should be refreshed frequently for latest developments."

    def _fetch_remotive_jobs(self, search_term: str) -> tuple[dict, str, str]:
        response = public_http.request("GET",
            "https://remotive.com/api/remote-jobs",
            params={"search": search_term, "limit": 10},
            headers={"User-Agent": self.USER_AGENT},
        )
        data = response.json()
        jobs = []
        for item in data.get("jobs", [])[:10]:
            job = {
                "title": item.get("title", ""),
                "company": item.get("company_name", ""),
                "location": item.get("candidate_required_location", ""),
                "category": item.get("category", ""),
                "url": item.get("url", ""),
                "publication_date": item.get("publication_date", ""),
                "salary": item.get("salary", ""),
                "tags": item.get("tags", [])[:8],
            }
            jobs.append(job)
        summary = f"Loaded {len(jobs)} remote openings for search term '{search_term}'."
        return {"jobs": jobs}, summary, "Openings are cached from the Remotive Jobs API and refreshed on a short TTL."

    def _fetch_arbeitnow_jobs(self, search_term: str) -> tuple[dict, str, str]:
        response = public_http.request("GET",
            "https://www.arbeitnow.com/api/job-board-api",
            params={"page": 1},
            headers={"User-Agent": self.USER_AGENT, "Accept": "application/json"},
        )
        data = response.json()
        terms = self._job_search_terms(search_term)
        jobs = []
        for item in data.get("data", [])[:80]:
            description = self._clean_html_text(item.get("description", ""))
            tags = self._tag_list(item.get("tags", []))
            combined = " ".join(
                str(value or "")
                for value in [
                    item.get("title", ""),
                    item.get("company_name", ""),
                    item.get("location", ""),
                    description,
                    " ".join(tags),
                ]
            ).lower()
            if terms and not any(term in combined for term in terms):
                continue
            location = item.get("location") or ("Remote" if item.get("remote") else "")
            job_types = self._tag_list(item.get("job_types", []))
            job = {
                "title": item.get("title", ""),
                "company": item.get("company_name", ""),
                "location": location,
                "category": ", ".join(job_types[:3]),
                "url": item.get("url", ""),
                "publication_date": self._iso_from_timestamp(item.get("created_at")),
                "salary": self._salary_snippet(description),
                "tags": tags[:8],
                "description_excerpt": description[:1200],
            }
            jobs.append(job)
            if len(jobs) >= 10:
                break
        summary = f"Loaded {len(jobs)} matching openings from Arbeitnow for search term '{search_term}'."
        return {"jobs": jobs}, summary, "Openings are cached from the Arbeitnow public job-board API and refreshed on a short TTL."

    def _fetch_remoteok_jobs(self, search_term: str) -> tuple[dict, str, str]:
        response = public_http.request("GET",
            "https://remoteok.com/api",
            headers={"User-Agent": self.USER_AGENT, "Accept": "application/json"},
        )
        data = response.json()
        rows = data if isinstance(data, list) else []
        terms = self._job_search_terms(search_term)
        jobs = []
        for item in rows:
            if not isinstance(item, dict):
                continue
            title = item.get("position") or item.get("title") or ""
            if not title:
                continue
            tags = self._tag_list(item.get("tags", []))
            description = self._clean_html_text(item.get("description", ""))
            combined = " ".join(
                str(value or "")
                for value in [
                    title,
                    item.get("company", ""),
                    item.get("location", ""),
                    " ".join(tags),
                    description,
                ]
            ).lower()
            if terms and not any(term in combined for term in terms):
                continue
            salary = item.get("salary") or self._salary_range_text(item.get("salary_min"), item.get("salary_max"), currency="USD")
            job = {
                "title": title,
                "company": item.get("company", ""),
                "location": item.get("location") or "Remote",
                "category": ", ".join(tags[:3]),
                "url": item.get("url") or item.get("apply_url") or "",
                "publication_date": str(item.get("date") or self._iso_from_timestamp(item.get("epoch")) or ""),
                "salary": salary,
                "tags": tags[:8],
                "description_excerpt": description[:1200],
            }
            jobs.append(job)
            if len(jobs) >= 10:
                break
        summary = f"Loaded {len(jobs)} matching remote openings from Remote OK for search term '{search_term}'."
        return {"jobs": jobs}, summary, "Openings are cached from the Remote OK public feed and refreshed on a short TTL."

    def _job_search_terms(self, search_term: str) -> list[str]:
        ignored = {"and", "for", "the", "with", "job", "jobs", "remote"}
        return [
            token
            for token in re.split(r"[^a-z0-9+#.]+", str(search_term or "").lower())
            if len(token) >= 3 and token not in ignored
        ][:8]

    def _clean_html_text(self, value: str) -> str:
        text = re.sub(r"<[^>]+>", " ", str(value or ""))
        return " ".join(text.split())

    def _tag_list(self, value) -> list[str]:
        if isinstance(value, list):
            return [str(item).strip() for item in value if str(item).strip()]
        if isinstance(value, str):
            return [item.strip() for item in re.split(r"[,|/]", value) if item.strip()]
        return []

    def _salary_snippet(self, text: str) -> str:
        for match in JOB_SALARY_SNIPPET_RE.finditer(text or ""):
            candidate = " ".join(match.group(0).split())
            if not candidate:
                continue
            lowered = candidate.lower()
            if any(token in lowered for token in ("lpa", "lakh", "lac", "crore", "cr", "inr", "rs", "rupee", "\u20b9", "usd", "$", "per", "annual", "year", "month")):
                return candidate[:80]
        return ""

    def _salary_range_text(self, minimum, maximum, *, currency: str) -> str:
        try:
            salary_min = float(minimum or 0)
            salary_max = float(maximum or 0)
        except (TypeError, ValueError):
            return ""
        if not salary_min and not salary_max:
            return ""
        if salary_min and salary_max and salary_min != salary_max:
            return f"{currency} {salary_min:.0f}-{salary_max:.0f} per year"
        value = salary_min or salary_max
        return f"{currency} {value:.0f} per year"

    def _iso_from_timestamp(self, value) -> str:
        try:
            return datetime.fromtimestamp(float(value), tz=datetime_timezone.utc).isoformat()
        except (TypeError, ValueError, OSError):
            return str(value or "")


verified_intelligence = VerifiedIntelligenceService()
