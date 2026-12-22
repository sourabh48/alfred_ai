from django.conf import settings
from django.db import models


class ResearchRun(models.Model):
    """One research question worked through in the background (Research Intelligence R3). Owner-scoped.

    The question is public text only (it passed web_lookup.check_public); sources are public pages and results. Tasks,
    usage and sources stay JSON, like TravelResearchSession, until research memory (R4) gives sources and claims their own
    freshness rows.
    """

    STATUSES = ("queued", "running", "ready", "partial", "failed", "cancelled")

    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="research_runs")
    question = models.CharField(max_length=300)
    status = models.CharField(max_length=16, default="queued", db_index=True)
    stage = models.CharField(max_length=80, blank=True)
    error = models.CharField(max_length=64, blank=True)
    cancel_requested = models.BooleanField(default=False)
    budget = models.JSONField(default=dict)
    usage = models.JSONField(default=dict)
    tasks = models.JSONField(default=list)
    sources = models.JSONField(default=list)
    attempts = models.PositiveSmallIntegerField(default=0)
    lease_token = models.CharField(max_length=36, blank=True)
    lease_until = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    started_at = models.DateTimeField(null=True, blank=True)
    completed_at = models.DateTimeField(null=True, blank=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-id"]
        indexes = [models.Index(fields=["user", "created_at"], name="research_run_owner_time_idx")]
