"""One cache/budget boundary for every travel adapter. No network in transactions."""
from copy import deepcopy
from datetime import timedelta
import hashlib
import json
from time import monotonic, sleep
from uuid import uuid4

import requests
from django.conf import settings
from django.core.exceptions import ImproperlyConfigured
from django.db.models import Avg, Count, Max, Q
from django.utils import timezone

from apps.integrations.models import VerifiedExternalInsight
from apps.mobility.models import TravelProviderRequest, TravelProviderState
from .providers.base import ProviderError, ProviderResult

# A call that is only waiting for the provider's pacing (or for one call already in flight) waits this long instead of
# being refused; a real provider backoff, which is minutes away, is still refused at once.
PACE_WAIT_SECONDS = 4


def _cache_result(record, error=""):
    data = deepcopy(record.payload)
    stale = record.stale_after <= timezone.now()
    data.update(cached=True, stale=stale, error=error,
                status="stale" if stale else "ok",
                freshness="CACHED" if stale else "RECENTLY_VERIFIED")
    if stale:
        data["confidence"] = "UNKNOWN"
    return ProviderResult(**data)


def budget_status(provider, *, now=None):
    """Application budgets only; a provider's own plan quota is reported separately when exposed."""
    now = now or timezone.now()
    calls = TravelProviderRequest.objects.filter(provider=provider.name, network_call=True)
    local = timezone.localtime(now)  # Day and month follow the owner's clock, like "calls today".
    starts = {"minute": now-timedelta(minutes=1), "hour": now-timedelta(hours=1),
              "day": local.replace(hour=0, minute=0, second=0, microsecond=0),
              "month": local.replace(day=1, hour=0, minute=0, second=0, microsecond=0)}
    status = {}
    for period, limit in provider.limits.items():
        used = calls.filter(created_at__gte=starts[period]).count()
        status[period] = {"limit": limit, "used": used, "remaining": max(limit-used, 0), "exhausted": used >= limit}
    return status


def query(provider, parameters, *, force=False, cache_only=False):
    try:
        parameters = provider.parameters(parameters)
    except (ValueError, TypeError, KeyError, ProviderError):
        return ProviderResult(provider.name, provider.category, error="invalid_parameters")
    digest = hashlib.sha256((provider.cache_partition+json.dumps(parameters, sort_keys=True, allow_nan=False)).encode()).hexdigest()
    key = f"{provider.name}:{provider.category}:{provider.version}:{digest}"
    record = VerifiedExternalInsight.objects.filter(scope="travel_provider", cache_key=key, is_active=True).first() if provider.cacheable else None

    def log(status, network=False, latency=0, error=""):
        TravelProviderRequest.objects.create(provider=provider.name, category=provider.category,
            cache_key=key, parameters=parameters if provider.logs_parameters else {}, status=status if len(status) <= 32 else "failed", network_call=network,
            latency_ms=latency, error=error)

    # Withdrawn terms, use mode or configuration stop cached data too, not only new calls.
    reason = provider.unavailable_reason()
    if reason:
        log("unavailable", error=reason)
        return ProviderResult(provider.name, provider.category, request_parameters=parameters,
            source_url=provider.source_url, attribution=provider.attribution, error=reason)
    if record and record.is_fresh and not force:
        log("cache_hit")
        return _cache_result(record)

    def unavailable(code):
        log("unavailable", error=code)
        if record:
            return _cache_result(record, code)
        return ProviderResult(provider.name, provider.category, request_parameters=parameters,
            source_url=provider.source_url, attribution=provider.attribution, error=code)

    if cache_only:
        if record:
            log("cache_hit")
            return _cache_result(record)
        return unavailable("refresh_not_requested")

    state, _ = TravelProviderState.objects.get_or_create(provider=provider.name)
    token = str(uuid4())
    give_up = monotonic() + PACE_WAIT_SECONDS
    while True:
        now = timezone.now()
        claimed = TravelProviderState.objects.filter(pk=state.pk).filter(
            Q(lease_until__isnull=True) | Q(lease_until__lte=now)).filter(
            Q(next_allowed_at__isnull=True) | Q(next_allowed_at__lte=now)).update(
            lease_token=token, lease_until=now+timedelta(seconds=90))
        if claimed:
            break
        state.refresh_from_db(fields=["next_allowed_at"])
        pause = max((state.next_allowed_at - now).total_seconds(), 0.2) if state.next_allowed_at and state.next_allowed_at > now else 0.2
        if monotonic() + pause > give_up:
            return unavailable("provider_busy_or_backoff")
        sleep(pause)
    now = timezone.now()
    start = monotonic()
    delay = provider.min_interval
    called = False
    event = None
    try:
        if any(item["exhausted"] for item in budget_status(provider, now=now).values()):
            return unavailable("local_quota_exhausted")
        called = True
        event = TravelProviderRequest.objects.create(provider=provider.name, category=provider.category,
            cache_key=key, parameters=parameters if provider.logs_parameters else {}, status="in_progress", network_call=True)
        raw, response_hash = provider.fetch(parameters)
        payload = provider.normalize(raw, parameters)
        if not isinstance(payload, dict) or not payload:
            raise ProviderError("malformed_response")
        json.dumps(payload, allow_nan=False)
        retrieved = timezone.now()
        expires = provider.expires_at(payload, parameters, retrieved)
        result = ProviderResult(provider.name, provider.category, success=True, status="ok",
            freshness="LIVE", confidence="LIKELY", payload=payload,
            source_url=provider.source_url, attribution=provider.attribution,
            retrieved_at=retrieved.isoformat(), verified_at=retrieved.isoformat(),
            expires_at=expires.isoformat(),
            response_hash=response_hash, request_parameters=parameters)
        if provider.cacheable:
            VerifiedExternalInsight.objects.update_or_create(scope="travel_provider", cache_key=key,
                defaults={"title": f"{provider.category} from {provider.name}", "source_name": provider.name,
                    "source_url": provider.source_url, "payload": result.as_dict(), "checksum": response_hash,
                    "status": "fresh", "fetched_at": retrieved, "verified_at": retrieved,
                    "stale_after": expires, "is_active": True})
        TravelProviderRequest.objects.filter(pk=event.pk).update(status="ok", latency_ms=round((monotonic()-start)*1000))
        return result
    except requests.Timeout:
        code = "timeout"
    except requests.RequestException:
        code = "network_error"
    except ProviderError as exc:
        code, delay = exc.code, exc.retry_after
    except (ValueError, TypeError, KeyError, IndexError, AttributeError, OverflowError):
        code = "malformed_response"
    except Exception:
        # Adapter bugs are visible as failures, but don't discard other research.
        # Do not log raw exceptions that can include credentials or private URLs.
        code = "provider_fault"
    finally:
        TravelProviderState.objects.filter(pk=state.pk, lease_token=token).update(
            lease_until=None, lease_token="", next_allowed_at=timezone.now()+timedelta(seconds=delay))
    if event:
        TravelProviderRequest.objects.filter(pk=event.pk).update(status=code if len(code) <= 32 else "failed", error=code, latency_ms=round((monotonic()-start)*1000))
    else:
        log(code, called, round((monotonic()-start)*1000), code)
    if record:
        return _cache_result(record, code)
    return ProviderResult(provider.name, provider.category, status="failed", error=code,
        source_url=provider.source_url, request_parameters=parameters)


def query_with_fallback(providers, parameters, *, force=False, cache_only=False, found=None):
    """First current result; with `found`, a current result that answered nothing also moves on to the next provider."""
    attempts, stale, empty = [], None, None
    for provider in providers:
        result = query(provider, parameters, force=force, cache_only=cache_only)
        if result.success and not result.stale and (found is None or found(result)):
            result.fallback = attempts
            return result
        if result.success and not result.stale:
            empty = empty or result
        elif result.success and stale is None:
            stale = result
        attempts.append({"provider": result.provider, "status": result.status, "error": result.error})
    result = stale or empty or ProviderResult("none", providers[0].category if providers else "unknown", error="no_available_provider")
    result.fallback = attempts
    return result


def usage_summary():
    now = timezone.now()
    rows = TravelProviderRequest.objects.filter(created_at__date=timezone.localdate(now)).values("provider").annotate(
        calls_today=Count("id", filter=Q(network_call=True)), requests=Count("id"),
        cache_hits=Count("id", filter=Q(status="cache_hit")),
        failures=Count("id", filter=Q(network_call=True) & ~Q(status="ok")),
        last_call=Max("created_at", filter=Q(network_call=True)),
        average_latency_ms=Avg("latency_ms", filter=Q(network_call=True)))
    remaining = dict(TravelProviderState.objects.values_list("provider", "quota_remaining"))
    return [{**row, "cache_hit_ratio": round(row["cache_hits"]/row["requests"], 3),
             "quota_remaining": remaining.get(row["provider"])} for row in rows]


def cleanup_request_history(*, apply=False):
    """Prune expired telemetry only; shared leases and quota history remain authoritative."""
    days = settings.TRAVEL_PROVIDER_REQUEST_RETENTION_DAYS
    network_days = settings.TRAVEL_PROVIDER_NETWORK_RETENTION_DAYS
    batch = settings.TRAVEL_PROVIDER_CLEANUP_BATCH_SIZE
    if type(apply) is not bool or any(type(value) is not int or not 1 <= value <= maximum
            for value, maximum in ((days, 3650), (network_days, 3650), (batch, 10000))):
        raise ImproperlyConfigured("Invalid Travel request retention configuration.")
    now = timezone.now()
    cutoff = now - timedelta(days=days)
    # query() counts the current local month; pruning must never replenish that quota.
    network_cutoff = min(now - timedelta(days=network_days),
                         timezone.localtime(now).replace(day=1, hour=0, minute=0, second=0, microsecond=0))
    active = TravelProviderState.objects.filter(lease_until__gt=now).values('provider')
    expired = TravelProviderRequest.objects.filter(
        Q(network_call=False, created_at__lt=cutoff) |
        Q(network_call=True, created_at__lt=network_cutoff))
    protected = Q(status='in_progress', provider__in=active)
    due = expired.exclude(protected)
    eligible = due.count()
    ids = list(due.order_by('created_at', 'pk').values_list('pk', flat=True)[:batch])
    # Recheck leases at deletion, including abandoned attempts older than retention.
    deleted = due.filter(pk__in=ids).delete()[0] if apply and ids else 0
    return {'dry_run': not apply, 'eligible': eligible, 'selected': len(ids),
            'deleted': deleted, 'remaining': due.count(), 'retained_active': expired.filter(protected).count(),
            'request_cutoff': cutoff.isoformat(), 'network_cutoff': network_cutoff.isoformat()}
