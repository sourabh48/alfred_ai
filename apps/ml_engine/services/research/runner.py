"""Run a research question in the background, within its limits (Research Intelligence R3).

The TravelResearchSession pattern: a conditional UPDATE takes a lease, so one worker at a time works on a run and a
crashed run is picked up again (resume_due) from its first unfinished task. Progress is saved after every task with no
network call inside a transaction. Between tasks the run checks for cancel, its time limit and its call, spend and page
limits; whatever was found before it stopped is kept and the run ends "partial". Model calls run in the worker, so the
AI lane keeps them behind any chat (ai_lane, alfred_native.py).
"""
from __future__ import annotations

from datetime import timedelta
import logging
import re
from time import monotonic
from uuid import uuid4

from django.db.models import F, Q, Value
from django.db.models.functions import Coalesce
from django.utils import timezone

from alfred_ai.services import personal_keys
from apps.ml_engine.models import ResearchRun
from . import claims, pages, planner, providers, workflows

logger = logging.getLogger(__name__)
TERMINAL = ("ready", "partial", "failed", "cancelled")
LEASE = timedelta(minutes=2)
MAX_ATTEMPTS = 3  # starts, counting resumes after a crash
CALL_SECONDS = 30
TRANSIENT = {"timeout", "network_error", "incomplete_response", "quota_exhausted", "provider_busy_or_backoff"}
READABLE = {"wikipedia_news", "job_sites", "web_search"}  # results whose own page is worth opening
ENOUGH_OWN = 3  # this many close matches from the person's own sites and no web search credit is used
ACTIVE_LIMIT = 2
HOURLY_LIMIT = 20
_TERM = re.compile(r"\w{3,}")


class TooManyRuns(Exception):
    pass


def start(user, question, limits=None) -> ResearchRun:
    """Queue a run for a public question; PrivateQuestion, ValueError or TooManyRuns when it cannot start."""
    from ..web_lookup import PRIVATE_MESSAGE, PrivateQuestion, about_someone, check_public
    question = check_public(question)
    if about_someone(user, question):
        raise PrivateQuestion(PRIVATE_MESSAGE)
    kind = workflows.detect(question)
    if limits is not None and not isinstance(limits, dict):
        raise ValueError("Use only the listed research limits.")
    chosen = planner.budget({**workflows.limits(kind), **(limits or {})})
    mine = ResearchRun.objects.filter(user=user)
    if mine.exclude(status__in=TERMINAL).count() >= ACTIVE_LIMIT or \
            mine.filter(created_at__gte=timezone.now() - timedelta(hours=1)).count() >= HOURLY_LIMIT:
        raise TooManyRuns("Wait for a research run to finish before starting another.")
    run = ResearchRun.objects.create(user=user, question=question, kind=kind, budget=chosen.__dict__, usage={}, stage="Queued")
    dispatch(run.pk)
    return run


def cancel(user, run_id) -> bool:
    """Ask a run to stop; a run no worker has picked up stops at once. False when it is not this owner's open run."""
    mine = ResearchRun.objects.filter(pk=run_id, user=user).exclude(status__in=TERMINAL)
    if mine.filter(status="queued", lease_until__isnull=True).update(status="cancelled", cancel_requested=True, stage="Cancelled",
                                                                    completed_at=timezone.now()):
        return True
    return bool(mine.update(cancel_requested=True))


def dispatch(run_id):
    from apps.ml_engine.tasks import research_run
    try:
        if hasattr(research_run, "queued"):
            research_run.delay(run_id)
        else:
            with research_run.app.connection_for_write(connect_timeout=1) as connection:
                research_run.apply_async(args=[run_id], connection=connection, retry=False)
    except Exception:  # resume_due retries; the request that queued it never waits for the worker
        ResearchRun.objects.filter(pk=run_id, status="queued").update(stage="Queued; waiting for the background worker")


def resume_due() -> int:
    now = timezone.now()
    due = ResearchRun.objects.exclude(status__in=TERMINAL).filter(
        Q(lease_until__lt=now) | Q(lease_until=None, created_at__lt=now - timedelta(seconds=30)))
    ids = list(due.values_list("id", flat=True)[:20])
    for run_id in ids:
        dispatch(run_id)
    return len(ids)


def best_passage(text, question) -> str:
    """The page passage that shares the most words with the question."""
    from ..document_knowledge import _passages
    terms = {t.casefold() for t in _TERM.findall(question)}
    scored = [(len(terms & {w.casefold() for w in _TERM.findall(passage)}), -start, passage) for start, _, passage in _passages(text)]
    return max(scored)[2] if scored else ""


def _default_reasoner():
    from alfred_ai.services.ollama_keeper import brain_training_running
    if brain_training_running():
        return None  # the card is training; the question alone is searched
    from ..hybrid_intelligence import OllamaReasoner
    return OllamaReasoner()


def run(run_id, *, reasoner="local"):
    owner = ResearchRun.objects.filter(pk=run_id).values_list("user_id", flat=True).first()
    with personal_keys.acting_for(owner):
        return _run(run_id, reasoner)


def _run(run_id, reasoner):
    token, now = str(uuid4()), timezone.now()
    taken = ResearchRun.objects.filter(pk=run_id).exclude(status__in=TERMINAL).filter(
        Q(lease_until__isnull=True) | Q(lease_until__lt=now)).update(
        lease_token=token, lease_until=now + LEASE, status="running", attempts=F("attempts") + 1,
        started_at=Coalesce("started_at", Value(now)))
    if not taken:
        return "already_claimed_or_finished"
    item = ResearchRun.objects.get(pk=run_id)
    limits = planner.Budget(**item.budget)
    ends = item.started_at + timedelta(seconds=limits.max_seconds)
    tasks, sources, usage = item.tasks, item.sources, {"queries": 0, "paid_calls": 0, "page_reads": 0, **item.usage}

    def save(stage, **extra):
        """Save progress and renew the lease; (still ours, cancel asked)."""
        mine = ResearchRun.objects.filter(pk=run_id, lease_token=token)
        if not mine.update(**{"tasks": tasks, "sources": sources, "usage": usage, "stage": stage, "lease_until": timezone.now() + LEASE, **extra}):
            return False, False
        return True, mine.filter(cancel_requested=True).exists()

    def finish(status, error="", stage="Done"):
        for t in tasks:
            if t["status"] == "pending":
                t.update(status="skipped" if status != "cancelled" else "cancelled", error=error or t["error"])
        found = workflows.claims(item.kind, item.question, tasks, sources)
        if item.kind != "travel_route":  # the ride's findings are its own; loose sentences would bury them
            found += claims.extract(item.question, [s for s in sources if s["provider"] != "stock_packet"], workflows.claim_kind(item.kind))
        save(stage, status=status, error=error, completed_at=timezone.now(), lease_until=None, lease_token="", claims=found)
        return status

    if item.attempts > MAX_ATTEMPTS:
        return finish("failed", "too_many_restarts")
    if item.cancel_requested:
        return finish("cancelled", stage="Cancelled")
    if not tasks:
        save("Planning")
        model = _default_reasoner() if reasoner == "local" else reasoner
        tasks = planner.plan(item.question, reasoner=model, kind=item.kind, user_email=item.user.email,
                             deadline=monotonic() + min(CALL_SECONDS, max(1, (ends - timezone.now()).total_seconds())))
    while True:
        pending = [t for t in tasks if t["status"] == "pending"]
        if not pending and limits.max_depth >= 2:
            if later := workflows.expand(item.kind, item.question, tasks, sources):
                tasks += [planner.task(len(tasks) + i, provider, params, depth=2) for i, (provider, params) in enumerate(later, 1)]
                continue
        if not pending and limits.max_depth >= 2 and not usage.get("expanded"):
            usage["expanded"] = True
            opened = {s["url"] for s in sources if s.get("opened")}
            for s in [s for s in sources if s["provider"] in READABLE and s["organisation"] != "Wikimedia" and s["url"] not in opened
                      and not s["url"].startswith("https://news.google.com/")]:  # its links are closed to readers (robots)
                if sum(t["provider"] == "page_read" for t in tasks) >= limits.max_page_reads:
                    break
                tasks.append(planner.task(len(tasks) + 1, "page_read", {"url": s["url"]}, depth=2))
            continue
        if not pending:
            break
        current = pending[0]
        alive, cancelled = save("Opening source pages" if current["depth"] == 2 else "Searching")
        if not alive:
            return "lease_lost"
        if cancelled:
            return finish("cancelled", stage="Cancelled")
        left = (ends - timezone.now()).total_seconds()
        if left <= 0:
            return finish("partial" if sources else "failed", "time_limit")
        _do(current, item.question, limits, usage, sources, deadline=monotonic() + min(CALL_SECONDS, left))
        logger.info("Research run %s: source=%s status=%s code=%s found=%s", run_id, current["provider"], current["status"],
                    current["error"], current["found"])
    status = "failed" if not sources else "partial" if any(t["status"] != "ok" and t["error"] != "own_sites_enough" for t in tasks) else "ready"
    return finish(status, "" if sources else "no_sources")


def _limit_reached(task, limits, usage):
    if usage["queries"] >= limits.max_queries:
        return "query_limit"
    if task["provider"] in planner.PAID and usage["paid_calls"] >= limits.max_paid_calls:
        return "spend_limit"
    if task["provider"] == "page_read" and usage["page_reads"] >= limits.max_page_reads:
        return "page_limit"
    return ""


def _do(task, question, limits, usage, sources, *, deadline):
    if task["provider"] == "web_search" and sum(s["provider"] == "own_sites" and s["data"].get("strong", False) for s in sources) >= ENOUGH_OWN:
        task.update(status="skipped", error="own_sites_enough")
        return
    if task["provider"] != "page_read" and (reason := providers.blocked(task["provider"])):
        task.update(status="blocked", error=reason)  # a missing key or decision is reported as such, before any limit
        return
    for attempt in range(limits.max_retries + 1):
        if reason := _limit_reached(task, limits, usage):
            task.update(status="skipped", error=reason)
            return
        task["attempts"] += 1
        try:
            if task["provider"] == "page_read":
                found = [_open(task["params"]["url"], task["params"].get("about") or question, sources, deadline)]
            else:
                found = [s.as_dict() for s in providers.run(task["provider"], task["params"], deadline=deadline)]
                for source in found:
                    if source["provider"] in READABLE:
                        source["category"] = workflows.category(source["url"], source["category"])
        except providers.ProviderBlocked as exc:  # refused before any network call, so it spends nothing
            task.update(status="blocked", error=exc.reason)
            return
        except (providers.ProviderFailed, pages.PageError) as exc:
            _spent(task, usage)
            task["error"] = exc.code
            if exc.code in TRANSIENT and attempt < limits.max_retries and monotonic() < deadline:
                continue
            task["status"] = "failed"
            return
        _spent(task, usage)
        task.update(status="ok", error="", found=len(found))
        known = {s["url"]: i for i, s in enumerate(sources)}
        for source in found:
            if source["url"] in known:
                sources[known[source["url"]]] = source  # the opened page replaces the snippet
            elif len(sources) < limits.max_sources:
                known[source["url"]] = len(sources)
                sources.append(source)
        return


def _spent(task, usage):
    usage["queries"] += 1
    usage["paid_calls"] += task["provider"] in planner.PAID
    usage["page_reads"] += task["provider"] == "page_read"


def _open(url, question, sources, deadline) -> dict:
    page = pages.read_page(url, deadline=deadline)
    before = next((s for s in sources if s["url"] == url), {})
    source = page.source(best_passage(page.text, question), category=workflows.category(page.url, before.get("category", "unknown")),
                         organisation=before.get("organisation", ""), provider="page_read")
    return {**source.as_dict(), "url": url, "final_url": page.url, "opened": True,
            "injection_lines_removed": page.injection_lines_removed}


def recall(item: ResearchRun, limit=3) -> list:
    """This owner's earlier research on much the same question, each finding judged as of today (research memory)."""
    wanted = claims.terms(item.question)
    found = []
    for old in ResearchRun.objects.filter(user_id=item.user_id, status__in=("ready", "partial"), pk__lt=item.pk)[:50]:
        if claims.overlap(wanted, claims.terms(old.question)) >= 0.5:
            judged = claims.judged(old.claims, old.sources)
            found.append({"id": old.pk, "question": old.question, "completed_at": old.completed_at.isoformat() if old.completed_at else None,
                          "claims": len(judged), "outdated": sum(c["status"] == "OUTDATED" for c in judged)})
        if len(found) == limit:
            break
    return found


def payload(item: ResearchRun, *, full=True) -> dict:
    data = {"id": item.pk, "question": item.question, "status": item.status, "stage": item.stage, "error": item.error,
            "kind": item.kind, "kind_label": workflows.KINDS.get(item.kind, workflows.KINDS["general"])[0],
            "cancel_requested": item.cancel_requested, "created_at": item.created_at.isoformat(),
            "completed_at": item.completed_at.isoformat() if item.completed_at else None, "source_count": len(item.sources)}
    if full:
        data.update(budget=item.budget, usage={k: v for k, v in item.usage.items() if k != "expanded"},
                    tasks=[{k: t[k] for k in ("id", "provider", "params", "depth", "status", "attempts", "error", "found")} for t in item.tasks],
                    sources=item.sources, claims=claims.judged(item.claims, item.sources), earlier=recall(item), blocked=sorted({t["error"] for t in item.tasks if t["status"] == "blocked"}))
    return data


def _plain(text) -> str:
    """Source text inside the export: one line, with the characters Markdown or HTML would act on escaped."""
    return re.sub(r"([\\`*_\[\]<>|#])", r"\\\1", " ".join(str(text or "").split()))


def markdown(item: ResearchRun) -> str:
    data = payload(item)
    lines = [f"# Research: {_plain(item.question)}", "", f"{data['kind_label']} · {item.status} · {data['completed_at'] or 'not finished'}",
             "Statuses are judged on the day this file was made.", ""]
    if data["blocked"]:
        lines += ["Not available: " + ", ".join(data["blocked"]).replace("_", " ") + ".", ""]
    lines += ["## Findings", ""]
    for claim in data["claims"]:
        cites = "".join(f" [{c['n']}]" for c in claim["support"])
        lines.append(f"- **{claim['status'].replace('_', ' ')}**{' (gap)' if claim['gap'] else ''}: {_plain(claim['text'])}{cites}")
        lines += [f"  - Disagrees [{c['n']}]: {_plain(c['quote'])}" for c in claim["against"]]
        lines.append(f"  - {_plain(' '.join(claim['reasons']))}")
    lines += ["", "## Sources", ""]
    lines += [f"{n}. {_plain(s['title'])} ({s['category']}, read {(s['retrieved_at'] or '')[:10] or 'date unknown'}) <{s['url']}>"
              for n, s in enumerate(item.sources, 1) if re.fullmatch(r"https://[^\s<>]+", s["url"])
              ]
    return "\n".join(lines) + "\n"
