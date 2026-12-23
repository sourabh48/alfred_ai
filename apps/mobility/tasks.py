from datetime import timedelta

from django.db.models import Q
from django.utils import timezone

from alfred_ai.background import shared_task


@shared_task
def cleanup_travel_request_history():
    from .services.travel.cache import cleanup_request_history
    from .services.travel import google_keep
    from .services.travel.short_keep import purge
    # Amadeus terms: its expired flight offers are not kept anywhere (short_keep).
    # These go first: a problem in ALFRED's own history clean-up must not keep a provider's data past its terms.
    removed = {"short_keep_removed": purge(), "google_removed": google_keep.purge(timezone.now())}
    return {**cleanup_request_history(apply=True), **removed}


@shared_task
def keep_trip_addresses(plan_id):
    from .services.travel.google_keep import keep_addresses
    return keep_addresses(plan_id)


@shared_task
def research_travel(run_id):
    from .services.travel_research import run_research
    return run_research(run_id)


@shared_task
def resume_travel_research():
    from .models import TravelResearchSession
    from .services.travel_research import TERMINAL, dispatch
    now = timezone.now()
    due = TravelResearchSession.objects.exclude(status__in=TERMINAL).filter(
        Q(lease_until__lt=now) | Q(lease_until=None, created_at__lt=now-timedelta(seconds=30)))
    ids = list(due.values_list("id", flat=True)[:20])
    for run_id in ids:
        dispatch(run_id)
    return {"resumed": len(ids)}
