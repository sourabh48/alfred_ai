import json
import logging
import os
import re
from decimal import Decimal
from hashlib import sha256

from django.conf import settings
from django.contrib import messages
from django.contrib.auth import login
from django.contrib.auth.forms import AuthenticationForm
from django.contrib.auth.views import LoginView
from django.shortcuts import render
from django.shortcuts import redirect
from django.contrib.auth.decorators import login_required
from django.core.exceptions import BadRequest, ObjectDoesNotExist, PermissionDenied
from django.core.cache import cache
from django.db import connection, models
from django.http import Http404, HttpResponse, JsonResponse
from django.core.serializers.json import DjangoJSONEncoder
from django.urls import reverse
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_http_methods
from django.views.defaults import bad_request

from alfred_ai.services.currency import money_text
from apps.career.forms import CareerOpportunityOutcomeForm
from apps.career.models import CareerProfile
from apps.career.services import build_employment_income_signals
from apps.integrations.services import verified_intelligence
from apps.ml_engine.runtime_control import build_runtime_status
from apps.reports.services import operational_logging_service
from apps.users.forms import AlfredSignUpForm
from .services.api_parsing import json_object
from .services.document_review import SCOPE_MODULE_MAP, apply_correction, build_review_queue, delete_document, retry_review_item
from .project_details import project_details_payload
from .services.exchange_rates import DISPLAY_CURRENCIES

LOGGER = logging.getLogger("alfred.health")
CLIENT_ROUTE_PAYLOAD_KEYS = {
    "page_path",
    "page_url",
    "request_path",
    "requested_path",
    "current_path",
    "current_url",
    "href",
    "src",
}
CLIENT_ROUTE_VALUE_PATTERN = re.compile(
    r"https?://[^\s\"')<>]+|(?<![A-Za-z0-9])/(?:[A-Za-z0-9._~%!$&'()*+,;=:@-]+/?)+"
)


@require_http_methods(["GET"])
def health_live_api_view(request):
    return JsonResponse({"status": "ok"}, status=200, encoder=DjangoJSONEncoder)


@require_http_methods(["GET"])
def health_ready_api_view(request):
    checks = {"database": "ok", "cache": "ok"}
    status_code = 200

    try:
        with connection.cursor() as cursor:
            cursor.execute("SELECT 1")
            cursor.fetchone()
    except Exception:
        checks["database"] = "error"
        status_code = 503

    try:
        cache.set("alfred:readiness", "ok", timeout=30)
        if cache.get("alfred:readiness") != "ok":
            raise RuntimeError("cache probe mismatch")
        cache.delete("alfred:readiness")
    except Exception:
        checks["cache"] = "error"
        status_code = 503

    if status_code != 200:
        LOGGER.warning(
            "readiness_check status=degraded database=%s cache=%s",
            checks["database"],
            checks["cache"],
        )

    return JsonResponse(
        {
            "status": "ready" if status_code == 200 else "not_ready",
            "checks": checks,
        },
        status=status_code,
        encoder=DjangoJSONEncoder,
    )


@require_http_methods(["GET"])
def health_api_view(request):
    checks = {"database": "ok", "cache": "ok", "ml_runtime": "ok", "ml_startup_gate": "ok"}
    status_code = 200

    try:
        with connection.cursor() as cursor:
            cursor.execute("SELECT 1")
            cursor.fetchone()
    except Exception:
        checks["database"] = "error"
        status_code = 503

    try:
        cache.set("alfred:healthcheck", "ok", timeout=30)
        if cache.get("alfred:healthcheck") != "ok":
            raise RuntimeError("cache probe mismatch")
    except Exception:
        checks["cache"] = "error"
        status_code = 503

    try:
        runtime_status = build_runtime_status()
        if not runtime_status["runtime"]["ready"]:
            checks["ml_runtime"] = "degraded"
        if runtime_status["auto_train_enabled"] and not runtime_status["approval"]["granted"]:
            checks["ml_startup_gate"] = "awaiting_approval"
        elif runtime_status["auto_train_enabled"] and not runtime_status["startup_ready"]:
            checks["ml_startup_gate"] = "degraded"
    except Exception:
        checks["ml_runtime"] = "error"
        checks["ml_startup_gate"] = "error"
        status_code = 503

    if status_code != 200:
        LOGGER.warning(
            "health_check status=degraded database=%s cache=%s ml_runtime=%s ml_startup_gate=%s",
            checks["database"],
            checks["cache"],
            checks["ml_runtime"],
            checks["ml_startup_gate"],
        )

    return JsonResponse(
        {
            "status": "ok" if status_code == 200 else "degraded",
            "checks": checks,
        },
        status=status_code,
        encoder=DjangoJSONEncoder,
    )


def _home_figures(user):
    """Home's money: the headline tiles and the money panel, from the canonical baseline every page uses."""
    from apps.expenses.models import Expense
    from apps.expenses.services.financial_intelligence import resolve_canonical_financial_baseline
    from .services import home_money

    base = resolve_canonical_financial_baseline(user)
    known = lambda key: (base["metric_states"].get(key) or {}).get("status", "unavailable") != "unavailable"
    spent = Expense.objects.filter(user=user).exists()
    glance = [
        dict(label="Money in your bank accounts", amount=base["liquid_cash"] if known("liquid_cash") else None,
             note="Latest balances you entered", missing="Add a bank account", url="/expenses/#bankAccountsPanel"),
        dict(label="What you owe", amount=base["total_liabilities"] if known("total_liabilities") else None,
             note="Loans, card balances and overdrafts", missing="Add a loan or card", url="/loans/"),
        dict(label=f"Spent in {base['reference_month']}", amount=base["current_month_variable_spend"] if spent else None,
             note="Day-to-day spending; rent and EMIs are counted separately", missing="Add or import transactions", url="/expenses/"),
        dict(label="Left in a usual month", amount=base["savings_capacity"] if known("savings_capacity") else None,
             note="Income minus rent, EMIs and what you spent this month so far: too early for a usual month"
             if (base["metric_states"].get("savings_capacity") or {}).get("status") == "partial"
             else "Income minus rent, EMIs and your average day-to-day spending of the last 3 months", missing="Add your monthly income", url="/settings/"),
    ]
    # Net worth only when both sides are known, otherwise it says so (never a made-up zero).
    worth = base["net_worth"] if known("net_worth") and known("total_assets") and known("total_liabilities") else None
    panel, attention = home_money.money_panel(user), []
    if not panel.get("error") and not panel["adds_up"]:
        worth = None  # a total that does not add up is not shown as a headline
    if left_out := panel["uncounted"]:
        words = f"{left_out} running loan{'s are' if left_out > 1 else ' is'}"
        attention.append(dict(key="loans:uncounted", area="Money", tone="warning", action="Check loans", url="/loans/",
                              text=f"{words} not counted in what you owe, your net worth or your monthly EMIs: not confirmed yet, or the balance is zero although EMIs are still set."))
        owed = glance[1]
        owed["note"] = f"{words} not counted yet"
        if not owed["amount"]:
            owed.update(amount=None, missing=f"{words} not counted yet: confirm or add the balance")
    return {"money": panel, "glance": glance, "net_worth": worth, "money_attention": attention}


def _home_setup(user):
    from .services.data_sources import data_sources_snapshot
    setup = data_sources_snapshot(user)
    steps = [dict(label=source["label"], done=source["state"] != "Needs data",  # a file to check shows once, under For you today
                  action=source.get("next_action")) for source in setup["sources"]]
    return {"sources": setup["sources"], "setup_steps": steps, "setup_done": sum(step["done"] for step in steps)}


def briefing_text(user):
    """The words "Read my briefing" speaks. Read when asked, because one part (Google Calendar) is online."""
    from .services.briefing import build
    figures = _home_figures(user)
    attention = _attention_items(user, _home_setup(user)["sources"]) + figures["money_attention"]
    return _briefing(user, figures["glance"], attention, build(user))


def today_list(user, figures=None, setup=None):
    """"For you today" (Home and the wall display); Home passes the figures and set-up it has already read."""
    from apps.ml_engine.services import task_bots
    from .services.home_today import for_you_today

    # Job failures are named in the status line under Home's blocks, so they are not listed a second time here.
    attention = [item for item in _attention_items(user, (setup() if setup else _home_setup(user))["sources"]) if not item["key"].startswith("jobs:")]
    try:
        attention += (figures() if figures else _home_figures(user))["money_attention"]
    except Exception:
        LOGGER.exception("Money checks could not be read for Home's list")  # the money block says so itself
    return for_you_today(user, attention, task_bots.pending(user))


HOME_BLOCKS = {"glance": "At a glance", "today": "For you today", "money": "Your money", "goals": "Goals", "status": "PC status", "setup": "Get started"}


def home_blocks(user, known=None):
    """Home's live blocks, each rendered on its own so one failure never blanks another. `known` maps a block to the
    version the page already shows; an unchanged block is left out of the answer."""
    from functools import cache as once
    from django.template.loader import render_to_string
    from django.utils import timezone

    figures, setup = once(lambda: _home_figures(user)), once(lambda: _home_setup(user))
    readers = {"glance": figures, "today": lambda: today_list(user, figures, setup), "money": figures, "goals": lambda: {"goals": _home_goals(user), "today": timezone.localdate()},
               "status": lambda: {"jobs": _job_words()}, "setup": setup}
    found = {}
    for name, label in HOME_BLOCKS.items():
        if known is not None and name not in known:
            continue
        try:
            html = render_to_string(f"home/{name}.html", readers[name]()).strip()
        except Exception:
            LOGGER.exception("Home block %s could not be read", name)
            found[name] = {"error": f"{label} could not be read just now. Your records are unchanged."}
            continue
        version = sha256(html.encode()).hexdigest()[:16]
        if known is None or known[name] != version:
            found[name] = {"version": version, "html": html}
    return found


@login_required
@require_http_methods(["GET"])
def home_blocks_view(request):
    """What changed on Home: ?today=<version>&money=<version>... answers with only the blocks whose content differs."""
    response = JsonResponse({"blocks": home_blocks(request.user, {name: request.GET[name][:32] for name in HOME_BLOCKS if name in request.GET})})
    response["Cache-Control"] = "no-store, private"
    return response


@login_required
def display_view(request):
    """The wall display: the page itself holds no records; they come from the call below."""
    widgets = (("today", "bullseye", "For you today"), ("alarms", "bell", "Alarms and timers"), ("trip", "plane", "Next trip"), ("soon", "calendar-day", "Due soon"),
               ("family", "people-group", "Family calendar"), ("lists", "basket-shopping", "Shopping and to-do"), ("holidays", "umbrella-beach", "Holidays"), ("briefing", "newspaper", "Briefing"))
    return render(request, "display.html", {"wall": True, "hide_sidebar": True, "widgets": widgets})


@require_http_methods(["GET"])
def display_api_view(request):
    """The wall display's widgets: ?parts=today,trip. Private words are left out unless &details=1, which the page asks for
    only on a tap. A plain 401 when sign-in has ended, so the page can tell that from a fault and clear itself."""
    from apps.ml_engine.services import announcements
    from .services import wall_display
    if request.user.is_authenticated:
        details = request.GET.get("details") == "1"
        response = JsonResponse({"details": details, "announcement": announcements.seen(request.user, request.GET.get("name")), "parts": wall_display.read(request.user, request.GET.get("parts", "").split(","), details)})
    else:
        response = JsonResponse({"detail": "Sign in again."}, status=401)
    response["Cache-Control"] = "no-store, private"
    return response


@login_required
@require_http_methods(["GET"])
def display_photo_view(request, identity):
    """One picture of the person's own photo frame, redrawn. ?small=1 is Settings' list, where hidden ones still show."""
    from apps.ml_engine.services import photo_frame
    try:
        found = photo_frame.picture(request.user, identity, small=request.GET.get("small") == "1")
    except (RuntimeError, OSError):  # the private vault cannot be opened
        found = None
    if found is None:
        raise Http404
    response = HttpResponse(found, content_type="image/jpeg")
    response["Cache-Control"] = "no-store, private"
    return response


def _reviews_today(user):
    """How many of the reviews prepared today the owner has already handled (Automations page)."""
    from django.utils import timezone
    from apps.ml_engine.services import task_bots

    today = timezone.localdate()
    prepared = task_bots._records(user).filter(payload__for_date=today.isoformat()).exclude(
        event_type__in=(task_bots.SUPERSEDED, task_bots.SCHEDULE_ATTEMPT))
    handled = prepared.filter(event_type__in=(task_bots.CONFIRMED, task_bots.DISMISSED)).count()
    total = prepared.count()
    return {"handled": handled, "total": total}


# The background jobs Home lists as automations: cache key the native worker writes after each success
# (alfred_ai.native_tasks._run_daily), label, what it does, and how old a success may be before it counts as missed.
AUTOMATIONS = (
    ("task-bots", "Hourly checks", "Checks your own records every hour while ALFRED is on and prepares reviews.", 2),
    ("brain-finetune", "Nightly training", "Trains ALFRED's own model on this PC once a day; it takes over only if it scores better.", 25),
    ("nightly-training", "Prediction models", "Refreshes the small models behind ALFRED's estimates once a day.", 25),
    ("cloud-backup", "Encrypted backup", "Backs up your data, encrypted, once a day.", 25),
    ("research-desk", "Research desk", "Daily buy, keep or sell research on your holdings; never trades.", 25),
    ("retrieval-quality", "Answer quality check", "Checks that ALFRED still finds the right passages in your documents.", 25),
)


PROBLEMS = {"failed": "failed", "monthly_limit": "waiting", "too_few_examples": "waiting"}  # what the worker recorded -> what Home says; the rest are not set up


def automation_rows():
    """What runs by itself, each with when it last finished on this PC. Never finished says so; a success older than its
    slot says missed (usually because the PC was off); a last run that failed or did nothing says that instead. Reading imports no task module and changes nothing."""
    import time
    from datetime import datetime
    from django.utils import timezone
    from alfred_ai.services.ollama_keeper import training_outcome

    now, rows = time.time(), []
    for key, label, text, hours in AUTOMATIONS:
        success = cache.get(f"native:daily:{key}:success")
        problem = cache.get(f"native:daily:{key}:problem")
        state = ("running" if cache.get(f"native:daily:{key}:running") else PROBLEMS.get(problem, "setup") if problem else "never" if not success
                 else "missed" if now - success > hours * 3600 else "active")
        if key == "brain-finetune":  # the daily job only starts the trainer: its own status says how the run went
            outcome, success = training_outcome()
            if outcome in ("running", "failed") and state != "setup":
                state = outcome
        rows.append(dict(key=key, label=label, text=text, state=state,
                         last=datetime.fromtimestamp(success, tz=timezone.get_current_timezone()) if success else None))
    return rows


def _home_automations(user):
    from apps.ml_engine.services import task_bots
    return {"rows": automation_rows(), "pending": len(task_bots.pending(user)), "today": _reviews_today(user)}


def _job_words():
    """The background jobs in one plain line for Home: a failure is named, never hidden behind a count."""
    rows = automation_rows()
    named = lambda state: [row["label"] for row in rows if row["state"] == state]
    failed, missed, fine = named("failed"), named("missed"), len(named("active")) + len(named("running"))
    words = []
    if failed:
        words.append(f"{', '.join(failed)} failed on the last run.")
    if missed:
        words.append(f"{', '.join(missed)} missed the last run, usually because the PC was off.")
    if any(row["key"] == "cloud-backup" and row["state"] == "waiting" for row in rows):
        words.append("Encrypted backup used all its tries for this month, so nothing goes to the cloud until next month.")
    problem = bool(words)
    if not words:
        words.append(f"{fine} of {len(rows)} background jobs on time" if fine else "No background job has run yet")
    return {"text": " ".join(words), "problem": problem}


def _home_mail(user):
    """Connected mailboxes only; the inbox itself is read by the page after it opens, so Home never waits on Gmail."""
    from .services import mailbox
    try:
        found = mailbox.status(user)
    except Exception:
        logging.getLogger(__name__).exception("Mailbox status could not be read for Home")
        return []
    return [dict(provider=provider, label=mailbox.LABEL[provider]) for provider, box in found.items() if box["connected"]]


def _home_goals(user):
    from django.utils import timezone
    from apps.budgets.models import SavingsGoal
    from apps.budgets.money import goal_progress
    from apps.ml_engine.services import task_bots

    goals = []
    for goal in SavingsGoal.objects.filter(user=user).order_by(models.F("target_date").asc(nulls_last=True), "id")[:5]:
        progress = goal_progress(goal.target_amount, goal.saved_amount, goal.target_date, timezone.localdate())
        goals.append(dict(id=goal.pk, name=goal.name, percent=progress["percent"], status=progress["status"], target_date=goal.target_date,
                          saved=task_bots._amount(goal.saved_amount, goal.currency), target=task_bots._amount(goal.target_amount, goal.currency),
                          monthly=progress["monthly_needed"] and task_bots._amount(progress["monthly_needed"], goal.currency)))
    return goals


def _home_questions(user):
    from apps.investments.models import Investment
    from apps.loans.models import Loan
    from apps.expenses.models import Expense
    from apps.mobility.models import BikeProfile, TravelPlan
    from django.utils import timezone
    from .services import home_money
    trips = TravelPlan.objects.filter(user=user, start_date__gte=timezone.localdate()).exclude(status__in=("cancelled", "completed"))
    return home_money.questions({"spending": Expense.objects.filter(user=user).exists(), "loans": Loan.objects.filter(user=user, is_active=True, emi__gt=0).exists(),
                                 "investments": Investment.objects.filter(user=user).exists(), "travel": trips.exists(),
                                 "vehicle": BikeProfile.objects.filter(user=user).exists()})


def _due_soon(user):
    """The bell's dated items: reminders, papers, trip steps, follow-ups and instalments."""
    from datetime import timedelta
    from django.utils import timezone
    from apps.ml_engine.services import task_bots
    from .services.home_today import _vault_reminders

    today = timezone.localdate()
    items = (_vault_reminders(user, today) + task_bots.paperwork(user, today) + task_bots.travel_prep(user, today) + task_bots.career_follow_ups(user, today))[:6]
    return {"items": [_dated(item) for item in items + task_bots.bills_due(user, today, days=30)], "today": today, "tomorrow": today + timedelta(days=1)}


# Item kinds by id prefix (task_bots ids end in the due date when there is one), for the Command Centre timeline.
ITEM_KINDS = {"reminder": ("Reminder", "bell"), "doc": ("Vehicle papers", "file-shield"), "service": ("Service", "screwdriver-wrench"),
              "career": ("Career", "briefcase"), "travel": ("Trip", "plane"), "loan": ("EMI", "indian-rupee-sign"),
              "bill": ("Bill", "file-invoice-dollar"), "card": ("Card", "credit-card")}


def _dated(item):
    from datetime import date
    prefix, _, rest = item["id"].partition(":")
    try:
        day = date.fromisoformat(rest.rsplit(":", 1)[-1])
    except ValueError:
        day = None  # no date in the id: shown as "Soon", never a guessed day
    kind, icon = ITEM_KINDS.get(prefix, ("Due", "circle-dot"))
    return {**item, "kind": kind, "icon": icon, "day": day}


def _briefing(user, glance, attention, lines=()):
    """Home read aloud by the offline voice: the same figures and notices the page shows, and the next trip."""
    from django.utils import timezone
    from apps.mobility.models import TravelPlan

    now = timezone.localtime()
    part = "morning" if now.hour < 12 else "afternoon" if now.hour < 17 else "evening"
    today_lines, lines = lines, [f"Good {part}{', ' + user.first_name if user.first_name else ''}."]
    lines += [f"{tile['label']}: {money_text(tile['amount'])}." for tile in glance if tile["amount"] is not None]
    if attention:
        lines.append(f"{len(attention)} thing{'s' if len(attention) > 1 else ''} need{'' if len(attention) > 1 else 's'} your attention.")
        lines += [f"You have spent {money_text(item['spent'])} of {money_text(item['limit'])}: {item['text']}." if item.get("spent") is not None
                  else item["text"] for item in attention]
    trip = (TravelPlan.objects.filter(user=user, start_date__gte=now.date()).exclude(status__in=("completed", "cancelled"))
            .order_by("start_date").first())
    if trip:
        lines.append(f"Your next trip, {trip.title}, starts on {trip.start_date:%A %d %B}.")
    return " ".join(lines + [f"{line['section']}: {line['text']}" for line in today_lines])


def _attention_items(user, sources):
    """What needs the owner now, read from the services each page already uses. Reading writes nothing."""
    from apps.budgets.services.budget_intelligence import budget_spent, current_budget_plan
    from apps.mobility.services.bike_service_intelligence import bike_service_intelligence
    from .services import online_services, personal_keys, social_login

    items = []
    # Each person may add their own Google Maps key; asked only when neither theirs nor a PC-wide one exists (owner 2026-11-14, 2026-11-19).
    if not personal_keys.own(user, "TRAVEL_GOOGLE_MAPS_API_KEY") and not os.environ.get("TRAVEL_GOOGLE_MAPS_API_KEY"):
        items.append(dict(key="setup:maps", area="Set-up", tone="warning", text="Add your Google Maps Platform key to see maps, places, hotels and weather in Travel.",
                          action="Add key", url="/settings/#settingsOnline"))
    if online_services.can_manage(user):
        if not social_login.configured():
            items.append(dict(key="setup:sign-in", area="Set-up", tone="warning", text="Sign-in is not set up yet, so nobody can sign in with a confirmed email.",
                              action="Set up sign-in", url="/settings/#settingsSignIn"))
    for source in sources:
        if source["state"] in ("Review needed", "Import needs attention", "Unavailable") and source.get("next_action"):
            prefix = {"Review needed": "review", "Import needs attention": "failed"}.get(source["state"], "source")
            items.append(dict(key=f"{prefix}:{source['label']}", area="Your data", tone="warning", text=f"{source['label']}: " + {"Review needed": "a file is waiting for you to check.", "Import needs attention": "ALFRED could not read a file."}.get(source["state"], "could not be read just now."),
                              action=source["next_action"]["label"], url=source["next_action"]["url"]))
    plan = current_budget_plan(user)
    # The figures are shown in rupees, so only a rupee plan is compared here (FIN-15: nothing is converted).
    spent = budget_spent(plan) if plan and plan.currency in (None, "", "INR") else None
    if spent is not None and plan.inflation_adjusted and spent >= plan.inflation_adjusted * Decimal("0.8"):
        over = spent > plan.inflation_adjusted
        items.append(dict(key=f"budget:{plan.pk}", area="Money", tone="danger" if over else "warning", spent=spent, limit=plan.inflation_adjusted,
                          text="over this month's budget" if over else "used 80% or more of this month's budget",
                          action="Open budgets", url="/budgets/"))
    from datetime import timedelta
    from django.utils import timezone
    from apps.investments.models import Investment
    revalued = list(Investment.objects.filter(user=user, currency="INR", value_before_nav__isnull=False,
                                              nav_date__gte=timezone.localdate()-timedelta(days=3)))
    if revalued:
        change = sum(item.current_value - item.value_before_nav for item in revalued)
        latest = max(item.nav_date for item in revalued)
        items.append(dict(key="funds:revalued", area="Money", tone="info", text=(f"{len(revalued)} fund{'s' if len(revalued) > 1 else ''} revalued from AMFI prices of "
                          f"{latest:%d %b}: {'up' if change >= 0 else 'down'} {money_text(abs(change))} since the last update."),
                          action="Open investments", url="/investments/"))
    vehicles = bike_service_intelligence.risk_snapshot(user).get("summary", {})
    for key, tone, words in (("expired_documents", "danger", "expired"), ("expiring_documents", "warning", "expiring soon")):
        if vehicles.get(key):
            items.append(dict(key=f"vehicle:{key.split('_')[0]}", count=vehicles[key], area="Documents", tone=tone, text=f"Vehicle documents {words}: {vehicles[key]}.", action="Open vehicles", url="/bike-service/"))
    from apps.ml_engine.services.persistent_memory import damaged_files
    damaged = damaged_files(settings.ALFRED_MEMORY_DIR)
    if damaged and damaged[0][1].date() >= timezone.localdate() - timedelta(days=30):  # App health keeps showing it after that
        items.append(dict(key="memory:damaged", area="System", tone="warning", text="The file with your saved chats and memories was damaged, so ALFRED kept it aside and started a new one. Your money records are fine.",
                          action="See what to do", url="/settings/diagnostics/"))
    states = [row["state"] for row in automation_rows()]
    if missed := states.count("missed"):
        items.append(dict(key="jobs:missed", area="System", tone="warning", text=f"{missed} background job{'s' if missed > 1 else ''} missed the last run, usually because the PC was off.",
                          action="Open automations", url="/automations/"))
    if failed := states.count("failed"):
        items.append(dict(key="jobs:failed", area="System", tone="warning", text=f"{failed} background job{'s' if failed > 1 else ''} failed on the last run.",
                          action="Open automations", url="/automations/"))
    return items


def index_view(request):
    from .services import social_login
    if request.user.is_authenticated:
        from django.utils import timezone
        hour = timezone.localtime().hour
        return render(request, "dashboard.html", {
            "blocks": home_blocks(request.user), "mail": _home_mail(request.user), "questions": _home_questions(request.user), "today": timezone.localdate(),
            "greeting_part": "morning" if hour < 12 else "afternoon" if hour < 17 else "evening"})
    if request.method == "POST" and social_login.configured():  # the home address follows the provider-only rule too
        request.session["alfred_sign_in_error"] = "Sign in with Google, GitHub or Microsoft. Passwords are not used."
        return redirect("index")

    form = AuthenticationForm(request, data=request.POST or None)
    if request.method == "POST" and form.is_valid():
        login(request, form.get_user())
        return redirect("index")

    return render(
        request,
        "registration/login.html",
        {
            "form": form,
            "hide_sidebar": True,
            "hide_nav_auth_actions": True,
            **_sign_in_context(request),
        },
    )


@login_required
@require_http_methods(["GET", "POST"])
def online_services_api_view(request):
    """Settings > Online services: each person saves their own keys for paid or limited services and can turn off their
    Career email; the person who manages ALFRED also switches free services on, without editing files."""
    from alfred_private_storage import PrivateStorageUnavailable
    from .services import native_web, online_services, personal_keys
    if request.method == "POST":
        try:
            data = json.loads(request.body or b"{}")
            if not isinstance(data, dict):
                raise AttributeError
            own, shared = online_services.key_changes(data), online_services.changes_from(data)
            if any(own.values()) and native_web.elsewhere(request):  # a key can let a chat in; removing one stays possible anywhere
                return JsonResponse({"detail": native_web.PC_ONLY}, status=403)
            if shared and not online_services.can_manage(request.user):
                return JsonResponse({"detail": "Only the person who manages ALFRED on this PC can change free services."}, status=403)
            if shared:  # the shared settings file is rewritten only when a shared setting changes
                online_services.save(shared)
            personal_keys.save(request.user, own)
            if data.get("mail_off") is True:
                from apps.career.services import career_mail
                try:
                    career_mail.disconnect(request.user)
                except career_mail.MailError as exc:
                    return JsonResponse({"detail": str(exc)}, status=503)
        except (ValueError, AttributeError) as exc:
            detail = str(exc) if isinstance(exc, ValueError) and not isinstance(exc, json.JSONDecodeError) else "Send the settings as JSON."
            return JsonResponse({"detail": detail}, status=400)
        except (OSError, PrivateStorageUnavailable):
            logging.getLogger(__name__).exception("Online services could not be saved")
            return JsonResponse({"detail": "ALFRED could not save its settings file. Nothing was changed."}, status=500)
    result = online_services.status(request.user)
    result["mail"]["error"] = request.session.pop("alfred_career_mail_error", "")
    return JsonResponse(result)


@login_required
@require_http_methods(["GET", "POST"])
def local_models_api_view(request):
    """Settings > Local AI models: the person who manages ALFRED picks the main and quick models from those installed."""
    from alfred_private_storage import PrivateStorageUnavailable
    from apps.ml_engine.services.local_embeddings import EmbeddingUnavailable
    from .services import local_models, online_services
    if request.method == "POST":
        if not online_services.can_manage(request.user):
            return JsonResponse({"detail": "Only the person who manages ALFRED on this PC can change the local AI models."}, status=403)
        try:
            data = json.loads(request.body or b"{}")
            local_models.choose(data.get("models") if isinstance(data, dict) else None)
        except ValueError as exc:
            return JsonResponse({"detail": "Send the models as JSON." if isinstance(exc, json.JSONDecodeError) else str(exc)}, status=400)
        except EmbeddingUnavailable:
            return JsonResponse({"detail": "The local AI on this PC is not answering. Nothing was changed."}, status=503)
        except (OSError, PrivateStorageUnavailable):
            logging.getLogger(__name__).exception("Local AI models could not be saved")
            return JsonResponse({"detail": "ALFRED could not save its settings file. Nothing was changed."}, status=500)
    return JsonResponse(local_models.status(request.user))


@login_required
@require_http_methods(["GET", "POST"])
def ai_speed_api_view(request):
    """Settings > AI speed: measured speed per model; the manager runs the speed test and approves its suggestions."""
    from alfred_private_storage import PrivateStorageUnavailable
    from apps.ml_engine.services import ai_speed
    from apps.ml_engine.services.local_embeddings import EmbeddingUnavailable
    from .services import online_services
    if request.method == "POST":
        if not online_services.can_manage(request.user):
            return JsonResponse({"detail": "Only the person who manages ALFRED on this PC can run the speed test or change models."}, status=403)
        try:
            data = json.loads(request.body or b"{}")
            action = data.get("action") if isinstance(data, dict) else None
            if action == "test":
                ai_speed.start_advisor()
            elif action == "approve":
                ai_speed.approve(data.get("role"))
            else:
                raise ValueError("Choose test or approve.")
        except ValueError as exc:
            return JsonResponse({"detail": "Send JSON." if isinstance(exc, json.JSONDecodeError) else str(exc)}, status=400)
        except EmbeddingUnavailable:
            return JsonResponse({"detail": "The local AI on this PC is not answering. Nothing was changed."}, status=503)
        except (OSError, PrivateStorageUnavailable):
            logging.getLogger(__name__).exception("AI speed choice could not be saved")
            return JsonResponse({"detail": "ALFRED could not save its settings file. Nothing was changed."}, status=500)
    return JsonResponse(ai_speed.status(request.user))


@login_required
@require_http_methods(["GET"])
def data_version_api_view(request):
    from .services.live_version import data_version

    response = JsonResponse({"version": data_version(request.user)})
    response["Cache-Control"] = "no-store, private"
    return response


def signup_view(request):
    from .services import social_login
    if request.user.is_authenticated:
        return redirect("index")

    password_open = social_login.password_signup_open()  # once a provider is set up, new accounts need a verified email
    form = AlfredSignUpForm(request.POST or None)
    if request.method == "POST" and password_open and form.is_valid():
        user = form.save()
        login(request, user)
        return redirect("index")

    return render(
        request,
        "registration/signup.html",
        {
            "form": form,
            "hide_sidebar": True,
            "hide_nav_auth_actions": True,
            "password_signup_open": password_open,
            **_sign_in_context(request),
        },
        status=403 if request.method == "POST" and not password_open else 200,
    )


def _sign_in_context(request, next_url=""):
    from .services import social_login
    providers = social_login.configured()
    return {"sign_in_providers": providers, "google_sign_in_ready": any(p["id"] == "google" for p in providers),
            "password_sign_in": not providers,
            "sign_in_error": request.session.pop("alfred_sign_in_error", ""), "next": next_url}


def _safe_next(request, value):
    from django.utils.http import url_has_allowed_host_and_scheme
    return value if value and url_has_allowed_host_and_scheme(value, {request.get_host()}, request.is_secure()) else "/"


@require_http_methods(["GET"])
def social_start_view(request, provider):
    from .services import native_web, social_login
    connect = request.user.is_authenticated and request.GET.get("connect") == "1"
    purpose = request.GET.get("purpose") if request.user.is_authenticated and request.GET.get("purpose") in ("sync", "mail", "backupkey", "inbox", "organize", "library", "accounts") else ""
    hint = "read" if purpose == "sync" and request.GET.get("read") == "1" else ",".join(request.GET.getlist("use")) if purpose == "accounts" else ""
    back = {"sync": "/settings/#settingsGoogleSync", "mail": "/settings/#settingsCareerMail",
            "backupkey": "/settings/#settingsBackupKey", "inbox": "/settings/#settingsMailbox", "organize": "/settings/#settingsMailbox",
            "library": "/settings/#settingsLibrary", "accounts": "/settings/#settingsConnectedAccounts"}.get(purpose) or (
        "/settings/#settingsSignIn" if connect else "/login/")

    def refused(why):
        if purpose == "accounts":
            request.session["alfred_accounts_problems"] = [why]
        else:
            request.session[{"mail": "alfred_career_mail_error", "backupkey": "alfred_backup_key_error", "inbox": "alfred_mailbox_error",
                             "organize": "alfred_mailbox_error", "library": "alfred_library_error",
                             "sync": "alfred_google_sync_error"}.get(purpose, "alfred_sign_in_error")] = why
        return redirect(back)

    if (connect or purpose) and native_web.elsewhere(request):  # one more account that can sign in, or that gets this person's data
        return refused(native_web.PC_ONLY)
    if purpose == "backupkey":
        from .services.online_services import can_manage
        hint = request.GET.get("mode") if request.GET.get("mode") in ("save", "fetch") else ""
        if not can_manage(request.user) or not hint:
            return refused("Only the person who manages ALFRED keeps its backup key.")
    if purpose == "mail":
        from apps.career.services import career_mail
        hint = str(request.GET.get("email") or "").strip().lower()
        if not career_mail.can_start(request.user, provider, hint):
            return refused("Choose one of your own sign-in addresses that Google or Outlook can send from.")
    try:
        url = social_login.start(request.session, provider, request.build_absolute_uri(social_login.callback_path(provider)),
                                 _safe_next(request, request.GET.get("next")), connect, purpose, hint)
    except social_login.SignInError as exc:
        return refused(str(exc))
    return redirect(url)


@require_http_methods(["GET"])
def social_callback_view(request, provider):
    from .services import social_login
    started = request.session.get(social_login.SESSION_KEY) or {}
    connect = bool(started.get("connect")) and request.user.is_authenticated
    if started.get("purpose") == "sync" and request.user.is_authenticated:
        from .services import google_sync
        try:
            identity, pending = social_login.finish(request.session, provider, request.GET)
            google_sync.connect(request.user, identity, pending.get("refresh_token"), pending.get("granted", ""))
        except (social_login.SignInError, google_sync.SyncError) as exc:
            request.session["alfred_google_sync_error"] = str(exc)
        return redirect("/settings/#settingsGoogleSync")
    if started.get("purpose") == "accounts" and request.user.is_authenticated:
        from .services import connected_accounts
        try:
            identity, pending = social_login.finish(request.session, provider, request.GET)
            problems = connected_accounts.connect(request.user, identity, pending.get("refresh_token"), pending.get("granted", ""),
                                                  pending.get("hint", "").split(","))
        except social_login.SignInError as exc:
            problems = [str(exc)]
        request.session["alfred_accounts_problems"] = problems
        return redirect("/settings/#settingsConnectedAccounts")
    if started.get("purpose") in ("inbox", "organize") and request.user.is_authenticated:
        from .services import mailbox
        try:
            identity, pending = social_login.finish(request.session, provider, request.GET)
            mailbox.connect(request.user, identity, pending.get("refresh_token"), pending.get("granted", ""), started["purpose"] == "organize")
        except (social_login.SignInError, mailbox.MailboxError) as exc:
            request.session["alfred_mailbox_error"] = str(exc)
        return redirect("/settings/#settingsMailbox")
    if started.get("purpose") == "library" and request.user.is_authenticated:
        from .services import google_library
        try:
            identity, pending = social_login.finish(request.session, provider, request.GET)
            google_library.connect(request.user, identity, pending.get("refresh_token"), pending.get("granted", ""))
        except (social_login.SignInError, google_library.LibraryError) as exc:
            request.session["alfred_library_error"] = str(exc)
        return redirect("/settings/#settingsLibrary")
    if started.get("purpose") == "backupkey" and request.user.is_authenticated:
        from .services import backup_key
        from .services.online_services import can_manage
        try:
            identity, pending = social_login.finish(request.session, provider, request.GET)
            if not can_manage(request.user):
                raise backup_key.BackupKeyError("Only the person who manages ALFRED keeps its backup key.")
            if backup_key.SCOPE not in pending.get("granted", "").split():
                raise backup_key.BackupKeyError("Tick the Google Drive permission on Google's screen so ALFRED can keep its one file there.")
            work = backup_key.upload if pending.get("hint") == "save" else backup_key.fetch
            work(pending["access_token"], identity["email"])
        except (social_login.SignInError, backup_key.BackupKeyError) as exc:
            request.session["alfred_backup_key_error"] = str(exc)
        return redirect("/settings/#settingsBackupKey")
    if started.get("purpose") == "mail" and request.user.is_authenticated:
        from apps.career.services import career_mail
        try:
            identity, pending = social_login.finish(request.session, provider, request.GET)
            career_mail.connect(request.user, pending.get("hint"), identity, pending.get("refresh_token"), pending.get("granted", ""))
        except (social_login.SignInError, career_mail.MailError) as exc:
            request.session["alfred_career_mail_error"] = str(exc)
        return redirect("/settings/#settingsCareerMail")
    try:
        identity, pending = social_login.finish(request.session, provider, request.GET)
        user = social_login.user_for(identity, request.user if connect else None)
    except social_login.SignInError as exc:
        request.session["alfred_sign_in_error"] = str(exc)
        return redirect("/settings/#settingsSignIn" if connect else "/login/")
    if connect:
        return redirect("/settings/#settingsSignIn")
    first_time = user.last_login is None
    login(request, user, backend="django.contrib.auth.backends.ModelBackend")
    # A new person enters their income first (owner 2026-11-20: "enter the salary on signup, user can modify in settings").
    return redirect("/settings/?welcome=income#settingsProfile" if first_time else pending.get("next") or "/")


class AlfredLoginView(LoginView):
    extra_context = {"hide_sidebar": True, "hide_nav_auth_actions": True}

    def post(self, request, *args, **kwargs):
        from .services import social_login
        if social_login.configured():  # sign-in is only through Google, GitHub or Microsoft (owner 2026-11-19)
            request.session["alfred_sign_in_error"] = "Sign in with Google, GitHub or Microsoft. Passwords are not used."
            return redirect("login")
        return super().post(request, *args, **kwargs)

    def get_context_data(self, **kwargs):
        return super().get_context_data(**kwargs) | _sign_in_context(self.request, self.get_redirect_url())


def admin_login_view(request):
    """The admin site signs in like everyone else once a provider is set up."""
    from django.contrib import admin
    from django.utils.http import urlencode
    from .services import social_login
    if social_login.configured():
        return redirect("/login/?" + urlencode({"next": _safe_next(request, request.GET.get("next") or "/admin/")}))
    return admin.site.login(request)


def not_found_view(request, exception):
    return render(
        request,
        "404.html",
        {
            "hide_sidebar": True,
            "hide_nav_auth_actions": True,
            "exception": exception,
        },
        status=404,
    )


def bad_request_view(request, exception):
    if not request.path.startswith("/api/"):
        return bad_request(request, exception)
    return JsonResponse({"detail": str(exception) if isinstance(exception, BadRequest) else "That request could not be read."}, status=400)


def server_error_view(request):
    return render(
        request,
        "500.html",
        {
            "hide_sidebar": True,
            "hide_nav_auth_actions": True,
        },
        status=500,
    )


@login_required
def dashboard_view(request):
    """Money overview: the charts, score and transactions that used to sit under Home (owner 2026-12-17)."""
    return render(request, "money_overview.html")


@login_required
def briefing_view(request):
    """Today's briefing in full, read aloud on request, with weather and news (the Command Centre shows the first lines)."""
    from django.utils import timezone
    from .services.briefing import build, week
    lines = build(request.user)
    return render(request, "briefing.html", {"briefing_lines": lines, "week": week(request.user), "today": timezone.localdate(),
                                             "briefing": " ".join(f"{line['section']}: {line['text']}" for line in lines)})


@login_required
def hud_view(request):
    """PC meters for the Automations page, or only the local AI engine's state for Home (?pc=engine); the activity log, AI
    speed and job health (?activity=1, once a minute); recent chat titles (?chats=1). Read-only."""
    from .services import hud
    data = {"pc": hud.engine() if request.GET.get("pc") == "engine" else hud.meters()}
    if request.GET.get("activity") == "1":
        data.update(activity=hud.activity(request.user), ai=hud.ai_health())
    if request.GET.get("chats") == "1":
        data["chats"] = hud.recent_chats(request.user)
    return JsonResponse(data)


@login_required
def notifications_view(request):
    """The title bar's bell: what needs the owner, reviews waiting and what is due within two days, as an HTML fragment
    the drawer shows. Read-only, like Home, from the same services."""
    from datetime import timedelta
    from django.utils import timezone
    from apps.ml_engine.services import task_bots
    from .services.data_sources import data_sources_snapshot

    plan = _due_soon(request.user)
    soon_until = timezone.localdate() + timedelta(days=2)
    soon = [item for item in plan["items"] if item["day"] and item["day"] <= soon_until]
    context = {"attention": _attention_items(request.user, data_sources_snapshot(request.user)["sources"]), "soon": soon,
               "pending": len(task_bots.pending(request.user)), "today": plan["today"], "tomorrow": plan["tomorrow"]}
    context["count"] = len(context["attention"]) + len(soon) + (1 if context["pending"] else 0)
    response = render(request, "partials/notifications.html", context)
    response["X-Alfred-Count"] = str(context["count"])
    return response


@login_required
def research_view(request):
    """Research Intelligence workspace; the page reads and writes only the signed-in person's runs through /api/ai/research/."""
    return render(request, "research.html")


@login_required
def automations_view(request):
    """Everything ALFRED does by itself: the background jobs with their last run, and the task bots' reviews."""
    return render(request, "automations.html", {"automations": _home_automations(request.user)})


def _phone_open_context(request) -> dict:
    """A QR code (and the PC's name) that opens the phone sign-in page from a phone on the same home Wi-Fi."""
    import socket
    from .services import qr
    from .services.native_web import phone_address
    if not getattr(settings, "ALFRED_LAN_ACCESS", False):
        return {"phone_lan_off": True}
    address, port = phone_address(), request.get_port()
    if not address:
        return {"phone_lan_off": True}
    link = f"http://{address}:{port}/phone/"
    from .services import local_tls
    https_port, root = local_tls.running_port(), local_tls.root_certificate()
    https = {"phone_https": f"https://{address}:{https_port}/", "phone_cert_link": f"{request.scheme}://{address}:{port}/lan-certificate.crt",
             "phone_cert_fingerprint": local_tls.fingerprint(root)} if https_port and root else {}
    return {"phone_link": link, "phone_name": f"http://{socket.gethostname().lower()}.local:{port}/phone/",
            "phone_qr": qr.svg(link, label="QR code that opens ALFRED's phone sign-in"), **https}


@login_required
def account_settings_view(request):
    from .services import connected_accounts, social_login
    profile = CareerProfile.objects.filter(user=request.user).first()
    return render(request, "settings/account.html", {
        "connected_accounts": connected_accounts.status(request.user),
        "connected_accounts_problems": request.session.pop("alfred_accounts_problems", []),
        **_sign_in_context(request),
        **_phone_open_context(request),
        "email_verified": social_login.is_verified(request.user),
        "email_identities": request.user.email_identities.order_by("provider"),
        "income_conflict": build_employment_income_signals(user=request.user, profile=profile)["income_conflict"],
        "career_income": profile.rupee_last_salary if profile and not request.user.monthly_income else None,
        "display_currencies": DISPLAY_CURRENCIES,
    })


@login_required
def documents_view(request):
    return render(request, "documents.html")


@login_required
@require_http_methods(["GET"])
def loan_closure_evidence_view(request, document_id):
    from apps.ml_engine.services.hybrid_intelligence import source_context
    from apps.ml_engine.services.persistent_memory import MemoryConflict
    from alfred_ai.services.api_errors import safe_error_details
    from django.http import Http404
    from alfred_ai.services.upload_limits import UploadLimitExceeded
    try:
        source = source_context(request.user,'documents',document_id=document_id)[0]
    except PermissionError as exc:
        raise Http404 from exc
    except UploadLimitExceeded as exc:
        response = JsonResponse(safe_error_details(exc, 'Closure source exceeds supported processing limits.', logger_name=__name__), status=413)
    except (ValueError, MemoryConflict) as exc:
        response = JsonResponse(safe_error_details(exc, 'Closure evidence is unavailable. Review the source in Loans.', logger_name=__name__), status=409)
    else:
        source['available'] = True
        source['data'].update(verification='verified_metadata_record',record_type='loan_closure',
            provenance='LoanClosureDocument verification status',limitations=[
                'Recorded verification does not prove independent bank authentication.',
                'Original file is not retained; only verified metadata is available.' if source['source_file_status']=='not_retained' else 'Retained file is accessible to its owner. No OCR text is used in the answer.',
                'Currency was not recorded.'])
        response = render(request,'canonical_evidence.html',{'source':source})
    response['Cache-Control'] = 'no-store, private'
    return response


@login_required
@require_http_methods(["GET"])
def canonical_evidence_view(request, kind, identity):
    from apps.ml_engine.services.canonical_evidence import record_source
    from alfred_ai.services.api_errors import safe_error_details
    from alfred_ai.services.upload_limits import UploadLimitExceeded
    from django.http import Http404
    from django.core.exceptions import PermissionDenied
    try:
        source = record_source(request.user, kind, identity)
    except (Http404, PermissionDenied):
        raise
    except UploadLimitExceeded as exc:
        response = JsonResponse(safe_error_details(exc, 'Financial source exceeds supported processing limits.', logger_name=__name__), status=413)
    except Exception as exc:
        response = JsonResponse(safe_error_details(exc, 'Financial evidence is unavailable. Existing records are preserved.', logger_name=__name__), status=503)
    else:
        if kind == 'expense' and source['url'].startswith('/documents/statements/'):
            response = redirect(source['url'])
        else:
            response = render(request, 'canonical_evidence.html', {'source':source})
    response['Cache-Control'] = 'no-store, private'
    return response


@login_required
@require_http_methods(["GET"])
def investment_evidence_view(request, document_id, identity):
    from apps.investments.services.document_evidence import evidence
    from alfred_ai.services.api_errors import safe_error_details
    from alfred_ai.services.upload_limits import UploadLimitExceeded
    from django.http import Http404
    try:
        detail=evidence(request.user,document_id,identity)
    except Http404:
        raise
    except UploadLimitExceeded as exc:
        response=JsonResponse(safe_error_details(exc, 'Investment source exceeds supported processing limits.', logger_name=__name__), status=413)
    except Exception as exc:
        response=JsonResponse(safe_error_details(exc, 'Investment evidence is unavailable. Existing records are preserved.', logger_name=__name__), status=503)
    else:
        response = render(request, 'document_field_evidence.html', {'evidence':detail,
            'record_kind':'investment','record_module':'investments','record_id':identity})
    response['Cache-Control'] = 'no-store, private'
    return response


@login_required
@require_http_methods(["GET"])
def loan_import_evidence_view(request, document_id, identity):
    from apps.loans.services.document_evidence import evidence
    from alfred_ai.services.api_errors import safe_error_details
    from alfred_ai.services.upload_limits import UploadLimitExceeded
    from django.http import Http404
    try:
        detail=evidence(request.user,document_id,identity)
    except Http404:
        raise
    except UploadLimitExceeded as exc:
        response=JsonResponse(safe_error_details(exc, 'Loan source exceeds supported processing limits.', logger_name=__name__), status=413)
    except Exception as exc:
        response=JsonResponse(safe_error_details(exc, 'Loan evidence is unavailable. Existing records are preserved.', logger_name=__name__), status=503)
    else:
        response=render(request,'document_field_evidence.html',{'evidence':detail,
            'record_kind':'loan','record_module':'loans','record_id':identity})
    response['Cache-Control']='no-store, private'
    return response


@login_required
@require_http_methods(["GET"])
def statement_evidence_view(request, document_id, transaction_id):
    from apps.expenses.services.statement_evidence import evidence
    detail = evidence(request.user, transaction_id, document_id=document_id)
    response = render(request, 'statement_evidence.html', {'evidence':detail})
    response['Cache-Control'] = 'no-store, private'
    return response


@login_required
@require_http_methods(["GET"])
def document_review_queue_api_view(request):
    return JsonResponse({"results": build_review_queue(request.user)}, encoder=DjangoJSONEncoder)


@login_required
@require_http_methods(["POST"])
def document_review_correction_api_view(request):
    try:
        payload = json.loads(request.body or "{}")
        if not isinstance(payload, dict) or not isinstance(payload.get("corrections") or {}, dict):
            raise ValueError("Document corrections must be an object.")
        item = apply_correction(
            request.user,
            scope=str(payload.get("scope") or ""),
            document_id=int(payload.get("id") or 0),
            corrections=payload.get("corrections") or {},
        )
    except ObjectDoesNotExist:
        return JsonResponse({"error": "Document not found."}, status=404)
    except (ValueError, TypeError) as exc:
        if isinstance(locals().get("payload"), dict) and str(payload.get("scope")) in {"loan_document", "loan_closure_document"}:
            from .services.api_errors import safe_error_details
            return JsonResponse(safe_error_details(exc, "Check the loan document correction values.",
                                                  logger_name=__name__, field="error"), status=400)
        return JsonResponse({"error": str(exc)}, status=400)
    return JsonResponse({"item": item}, encoder=DjangoJSONEncoder)


@login_required
@require_http_methods(["POST"])
def document_review_retry_api_view(request):
    payload = json_object(request)
    if str(payload.get("scope")) not in SCOPE_MODULE_MAP or type(payload.get("id")) not in (int, str) or not str(payload["id"]).isdecimal():
        return JsonResponse({"error": "Choose one of your documents."}, status=400)
    try:
        item = retry_review_item(
            request.user,
            scope=payload["scope"],
            document_id=int(payload["id"]),
        )
    except ObjectDoesNotExist:
        return JsonResponse({"error": "Document not found."}, status=404)
    except Exception as exc:
        from apps.loans.services.import_review import LoanReviewConflict
        from apps.investments.services.import_review import InvestmentReviewConflict
        from apps.expenses.services.statement_review import StatementReviewConflict
        if isinstance(exc, (LoanReviewConflict, InvestmentReviewConflict, StatementReviewConflict)):
            return JsonResponse({"error": "The review changed or contains saved corrections. Open the current review before retrying."}, status=409)
        if payload.get("scope") not in {"loan_document", "loan_closure_document", "investment_document"}:
            raise
        from .services.api_errors import safe_error_details
        from .services.upload_limits import UploadLimitExceeded, UploadFormatError, UploadStorageUnavailable, UploadProtectionUnavailable
        resource_error = isinstance(exc, (UploadLimitExceeded, UploadFormatError, UploadStorageUnavailable, UploadProtectionUnavailable))
        message = type(exc).default_detail if resource_error else "Document retry could not be completed. Please retry."
        return JsonResponse(safe_error_details(exc, message, logger_name=__name__, field="error"),
                            status=exc.status_code if resource_error else 500)
    return JsonResponse({"item": item}, encoder=DjangoJSONEncoder)


@login_required
@require_http_methods(["DELETE"])
def document_center_item_delete_api_view(request, scope, pk):
    if scope not in SCOPE_MODULE_MAP:
        return JsonResponse({"error": "Choose one of your documents."}, status=400)
    try:
        delete_document(request.user, scope=scope, document_id=pk)
    except ObjectDoesNotExist:
        return JsonResponse({"error": "Document not found."}, status=404)
    return JsonResponse({"success": True}, encoder=DjangoJSONEncoder)


@login_required
@require_http_methods(["GET"])
def document_diagnostics_api_view(request):
    results = [
        operational_logging_service.serialize(entry)
        for entry in operational_logging_service.recent_for_user(request.user, limit=18)
    ]
    return JsonResponse({"results": results}, encoder=DjangoJSONEncoder)


@login_required
@require_http_methods(["POST"])
def client_operational_log_api_view(request):
    payload = json_object(request)
    event = operational_logging_service.log(
        user=request.user,
        module=str(payload.get("module") or "frontend"),
        category=str(payload.get("category") or "visualization"),
        scope=str(payload.get("scope") or ""),
        event_type=str(payload.get("event_type") or "client_issue"),
        severity=str(payload.get("severity") or "warning"),
        document_id=payload.get("document_id"),
        file_name=str(payload.get("file_name") or ""),
        message=_sanitize_client_operational_text(str(payload.get("message") or "Client issue logged.")),
        payload=_sanitize_client_operational_payload(payload.get("payload") or {}),
    )
    return JsonResponse({"result": operational_logging_service.serialize(event)}, encoder=DjangoJSONEncoder)


def _sanitize_client_operational_payload(value):
    if isinstance(value, dict):
        clean = {}
        for key, item in value.items():
            if str(key).lower() in CLIENT_ROUTE_PAYLOAD_KEYS:
                continue
            clean[key] = _sanitize_client_operational_payload(item)
        return clean
    if isinstance(value, list):
        return [_sanitize_client_operational_payload(item) for item in value]
    if isinstance(value, str):
        return _sanitize_client_operational_text(value)
    return value


def _sanitize_client_operational_text(value: str) -> str:
    return CLIENT_ROUTE_VALUE_PATTERN.sub("[redacted-url]", value)


# UI2-001: the shared colour tokens (style.css and workspace.css), shown on the component page in both themes.
DESIGN_TOKENS = ("ink", "muted", "surface", "surface-strong", "stroke", "primary", "primary-soft", "accent", "good", "warn", "danger")


@login_required
def design_system_view(request):
    """UI2-001 component page: every shared token, component and state, with no personal data."""
    return render(request, "design_system.html", {"tokens": [f"--alfred-{name}" for name in DESIGN_TOKENS],
                                                  "series": [f"--series-{n}" for n in range(1, 9)]})


@login_required
def project_details_view(request):
    if not request.user.is_superuser:
        raise PermissionDenied("Project details are restricted to superusers.")
    return render(
        request,
        "project_details.html",
        _project_details_context(),
    )


@login_required
def project_details_api_view(request):
    if not request.user.is_superuser:
        raise PermissionDenied("Project details are restricted to superusers.")
    return JsonResponse(
        project_details_payload(verified_intelligence.guardrail_snapshot()),
        encoder=DjangoJSONEncoder,
    )


def _project_details_context(*, career_outcome_form=None) -> dict:
    context = project_details_payload(verified_intelligence.guardrail_snapshot())
    context["career_outcome_form"] = career_outcome_form or CareerOpportunityOutcomeForm()
    return context


@login_required
@require_http_methods(["POST"])
def project_details_career_outcome_view(request):
    if not request.user.is_superuser:
        raise PermissionDenied("Career outcome entry is restricted to superusers.")

    form = CareerOpportunityOutcomeForm(request.POST)
    if not form.is_valid():
        return render(
            request,
            "project_details.html",
            _project_details_context(career_outcome_form=form),
            status=400,
        )

    analysis = form.save()
    contract_status = form.contract_status or {}
    messages.success(
        request,
        (
            f"Career outcome saved for job analysis #{analysis.id}; "
            f"maturity contract {'valid' if contract_status.get('valid') else 'not valid'}."
        ),
    )
    return redirect(f"{reverse('project_details')}#careerOutcomeEntry")

@login_required
def recommendations_view(request):
    return render(request, "integrations/recommendations.html")

@login_required
def tax_optimizer_view(request):
    return render(request, "integrations/tax_optimizer.html")

@login_required
def insights_view(request):
    return render(request, "ai_insights.html")


@login_required
def expenses_view(request):
    return render(request, "expenses/list.html")

@login_required
def budgets_view(request):
    from apps.ml_engine.services.life_events import KINDS
    from .services.currency import CURRENCY_CHOICES
    return render(request, "budgets/list.html", {"currencies": CURRENCY_CHOICES, "event_kinds": KINDS.items()})

@login_required
def loans_view(request):
    return render(request, "loans/list.html")

@login_required
def investments_view(request):
    return render(request, "investments/list.html")

@login_required
def family_view(request):
    return render(request, "family/list.html")

@login_required
def household_view(request):
    from .services.currency import CURRENCY_CHOICES
    from apps.ml_engine.services import insurance
    from apps.ml_engine.services.memberships import EVERY, KINDS
    return render(request, "household/list.html", {"policy_kinds": insurance.KINDS.items(), "policy_every": insurance.EVERY.items(), "nominee": insurance.NOMINEE.items(), "currencies": CURRENCY_CHOICES, "kinds": KINDS.items(), "every": EVERY.items()})


@login_required
def bills_view(request):
    from apps.ml_engine.services.bills import KINDS, REPEATS
    from .services.currency import CURRENCY_CHOICES
    return render(request, "bills/list.html", {"currencies": CURRENCY_CHOICES, "kinds": KINDS.items(), "repeats": REPEATS.items()})


@login_required
def kitchen_view(request):
    from apps.ml_engine.services import kitchen, meals, preferences
    from .services.currency import CURRENCY_CHOICES
    return render(request, "household/kitchen.html", {"units": [(key, names[1]) for key, names in kitchen.UNITS.items()], "causes": kitchen.CAUSES,
        "spare": meals.SPARE, "diets": preferences.CHOICES["diet"].items(), "currencies": CURRENCY_CHOICES})


@login_required
def shopping_view(request):
    from apps.ml_engine.services.price_watch import WHY
    from .services.currency import CURRENCY_CHOICES
    return render(request, "household/shopping.html", {"currencies": CURRENCY_CHOICES, "whys": WHY.items()})


@login_required
def home_lists_view(request):
    return render(request, "household/lists.html")


@login_required
def voice_notes_view(request):
    return render(request, "household/notes.html")


@login_required
def rights_view(request):
    from apps.ml_engine.services import consumer, schemes
    return render(request, "rights/list.html", {"questions": schemes.YES_NO.items(), "evidence": consumer.EVIDENCE.items(), "links": consumer.LINKS, "limit": consumer.TIME_LIMIT})


@login_required
def complaint_letter_view(request, identity):
    """The person's own letter as a plain page to print. Never stored as a file."""
    from apps.ml_engine.services import consumer
    try:
        row = consumer.one(request.user, identity)
    except (RuntimeError, OSError):
        row, data = None, {"unavailable": True}
    else:
        if row is None:
            raise Http404
        data = {"letter": row["letter"]}
    response = render(request, "household/print.html", data)
    response["Cache-Control"] = "no-store"
    return response


@login_required
def publishing_view(request):
    from apps.ml_engine.services.publishing import STAGES
    return render(request, "publishing/list.html", {"stages": STAGES.items()})


@login_required
def household_print_view(request, sheet):
    """The emergency card, the family information sheet, a pay slip or rent receipts, as a plain page to print. Built when asked; never stored."""
    from django.utils import timezone
    from apps.ml_engine.services import home_lists, household
    if sheet not in ("card", "family", "staff", "rent"):
        raise Http404
    try:
        if sheet in ("staff", "rent"):
            data = home_lists.sheet(request.user, sheet, request.GET.get("id", ""), timezone.localdate())
            if data is None:
                raise Http404
        else:
            data = {"family": household.family_sheet(request.user)} if sheet == "family" else {
                "card": [(name.replace("_", " ").capitalize(), household.load(request.user)["card"].get(name, "")) for name in household.CARD]}
    except (RuntimeError, OSError):  # the private vault cannot be opened
        data = {"unavailable": True}
    response = render(request, "household/print.html", {**data, "today": timezone.localdate()})
    response["Cache-Control"] = "no-store"
    return response


@login_required
def career_view(request):
    return render(request, "career/list.html")

@login_required
def behavioral_view(request):
    from apps.behavioral.wellbeing import DAYS, EXERCISES
    return render(request, "behavioral/list.html", {"exercises": EXERCISES, "care_days": DAYS})

@login_required
def relationship_view(request):
    return render(request, "relationship/list.html")

@login_required
def risk_view(request):
    return render(request, "risk/list.html")

@login_required
def reports_view(request):
    if not request.user.is_superuser:
        raise PermissionDenied("Reports are restricted to superusers.")
    return render(request, "reports/list.html")

@login_required
def mobility_view(request):
    return render(request, "mobility/dashboard.html")


@login_required
def map_tile_view(request, z, x, y):
    from apps.mobility.services.travel.google_tiles import tile
    found = tile(z, x, y)
    if not found:
        return HttpResponse(status=404)
    response = HttpResponse(found[1], content_type=found[0])
    response["Cache-Control"] = "private, max-age=86400"
    return response


@login_required
def map_tile_status_view(request):
    from apps.mobility.services.travel.google_tiles import problem
    return JsonResponse({"problem": problem()})


@login_required
@require_http_methods(["GET", "POST"])
def speech_models_api_view(request):
    """Settings > Microphone and speakers: whether offline voices are here, and (for the PC's manager) download them."""
    from apps.ml_engine.services import speech, speech_models
    from .services.online_services import can_manage
    if request.method == "POST":
        if not can_manage(request.user):
            return JsonResponse({"detail": "Only the person who manages ALFRED on this PC can download voices."}, status=403)
        try:
            action = json.loads(request.body or b"{}").get("action")
        except (ValueError, AttributeError):
            action = None
        if action not in ("download", "better_listening", "wake_word"):
            return JsonResponse({"detail": "Send {\"action\": \"download\"}, {\"action\": \"better_listening\"} or {\"action\": \"wake_word\"}."}, status=400)
        speech_models.start(settings.SPEECH_MODEL_DIR, better=action == "better_listening", wake=action == "wake_word")
    response = JsonResponse({**speech.status(), "job": speech_models.job(), "can_manage": can_manage(request.user)})
    response["Cache-Control"] = "no-store, private"
    return response


@login_required
@require_http_methods(["GET", "POST"])
def offline_maps_api_view(request):
    """Settings > Offline maps: download a country (size first, then the map), pause, resume or remove it."""
    from apps.mobility.services.travel import offline_maps
    from .services.online_services import can_manage
    if request.method == "POST":
        if not can_manage(request.user):
            return JsonResponse({"detail": "Only the person who manages ALFRED on this PC can add or remove maps."}, status=403)
        result = ""
        try:
            data = json.loads(request.body or b"{}")
            code, action = str(data.get("country", "")), data.get("action")
            if action == "get":  # one press: size, then the download, resuming what a pause kept
                offline_maps.check_size(code, then_download=True)
            elif action == "pause":
                result = offline_maps.pause(code)
            elif action == "size":
                offline_maps.check_size(code)
            elif action == "download":
                offline_maps.download(code, str(data.get("build", "")), data.get("bytes"))
            elif action == "remove":
                result = offline_maps.remove(code)
            else:
                raise ValueError("Choose to check the size, download or remove a map.")
        except (ValueError, AttributeError) as exc:
            detail = str(exc) if type(exc) is ValueError else "Send the choice as JSON."
            return JsonResponse({"detail": detail}, status=400)
    response = JsonResponse({**offline_maps.status(), "can_manage": can_manage(request.user),
                             "result": result if request.method == "POST" else ""})
    response["Cache-Control"] = "no-store, private"
    return response


@login_required
def offline_tile_view(request, z, x, y):
    from apps.mobility.services.travel.offline_maps import tile
    found = tile(z, x, y)
    if found is None:
        return HttpResponse(status=404)
    response = HttpResponse(found, content_type="application/vnd.mapbox-vector-tile")
    response["Content-Encoding"] = "gzip"  # stored exactly as the build compressed it; the browser unpacks it
    response["Cache-Control"] = "private, max-age=86400"
    return response


@login_required
def bike_service_view(request):
    from apps.ml_engine.services.commute import MODES
    from .services.currency import CURRENCY_CHOICES
    return render(request, "mobility/bike_service_dashboard.html", {"currencies": CURRENCY_CHOICES, "modes": MODES.items()})


@login_required
@require_http_methods(["GET", "POST"])
def google_sync_api_view(request):
    """Settings > Phone calendar and tasks: sync now or disconnect. Connecting goes through /auth/google/start/?purpose=sync."""
    from .services import google_sync
    if request.method == "POST":
        try:
            action = json.loads(request.body or b"{}").get("action")
            if action == "sync":
                google_sync.sync(request.user)
            elif action == "disconnect":
                google_sync.disconnect(request.user)
            else:
                raise ValueError("Choose to sync now or disconnect.")
        except google_sync.SyncError as exc:
            return JsonResponse({"detail": str(exc), **google_sync.status(request.user)}, status=502)
        except (ValueError, AttributeError) as exc:
            return JsonResponse({"detail": str(exc) if type(exc) is ValueError else "Send the choice as JSON."}, status=400)
    response = JsonResponse({**google_sync.status(request.user), "error": request.session.pop("alfred_google_sync_error", "")})
    response["Cache-Control"] = "no-store, private"
    return response


@login_required
@require_http_methods(["GET", "POST"])
def telegram_api_view(request):
    """Settings > Telegram: a one-time code to link a chat, or unlink this person's chats."""
    from .services import native_web, telegram_bot
    code = None
    if request.method == "POST":
        try:
            data = json.loads(request.body or b"{}")
            action = data.get("action")
        except (ValueError, AttributeError):
            data, action = {}, None
        if action == "push":
            try:
                telegram_bot.set_push(request.user, data.get("on"), data.get("hour", 7))
            except ValueError as exc:
                return JsonResponse({"detail": str(exc)}, status=400)
            except OSError:
                return JsonResponse({"detail": telegram_bot.BUSY}, status=503)
        elif action == "code":
            if native_web.elsewhere(request):
                return JsonResponse({"detail": native_web.PC_ONLY}, status=403)
            code = telegram_bot.new_code(request.user) if telegram_bot.configured() else None
        elif action == "unlink":
            try:
                telegram_bot.unlink(request.user)
            except OSError:
                return JsonResponse({"detail": telegram_bot.BUSY}, status=503)
        else:
            return JsonResponse({"detail": "Choose to get a code or unlink."}, status=400)
    response = JsonResponse({"configured": telegram_bot.configured(), "linked": len(telegram_bot.links_for(request.user)),
                             "code": code, "code_minutes": telegram_bot.CODE_SECONDS // 60, "push": telegram_bot.push_setting(request.user)})
    response["Cache-Control"] = "no-store, private"
    return response


@login_required
@require_http_methods(["GET", "POST"])
def whatsapp_api_view(request):
    """Settings > WhatsApp (ASSIST2-018): switch it on or off, get a link code, or unlink. Chat only: no pushes."""
    from .services import native_web, whatsapp_bot
    code = None
    if request.method == "POST":
        try:
            data = json.loads(request.body or b"{}")
            action = data.get("action") if isinstance(data, dict) else None
            if (action == "code" or action == "switch" and data.get("on") is not False) and native_web.elsewhere(request):
                return JsonResponse({"detail": native_web.PC_ONLY}, status=403)
            if action == "switch":
                whatsapp_bot.update(request.user, on=data.get("on"))
            elif action == "code":
                if not whatsapp_bot.status(request.user)["on"]:
                    raise ValueError("Turn WhatsApp on first.")
                code = whatsapp_bot.new_code(request.user)
            elif action == "unlink":
                whatsapp_bot.update(request.user, unlink=True)
            else:
                raise ValueError("Choose switch, code or unlink.")
        except ValueError as exc:
            return JsonResponse({"detail": str(exc)}, status=400)
    response = JsonResponse({**whatsapp_bot.status(request.user), "code": code, "code_minutes": whatsapp_bot.CODE_SECONDS // 60})
    response["Cache-Control"] = "no-store, private"
    return response


@csrf_exempt
@require_http_methods(["GET", "POST"])
def whatsapp_webhook_view(request):
    """Meta's webhook (ASSIST2-018). GET: the one-time verify-token check. POST: signed messages, acknowledged at once and
    answered in the background. Unsigned or unknown deliveries are ignored. Unreachable from the internet unless the
    owner sets up a public address or tunnel."""
    from .services import whatsapp_bot
    if request.method == "GET":
        challenge = whatsapp_bot.verify_subscription(request.GET.get("hub.mode"), request.GET.get("hub.verify_token"),
                                                     request.GET.get("hub.challenge"))
        return HttpResponse(challenge, content_type="text/plain") if challenge else HttpResponse(status=403)
    if len(request.body) > 256 * 1024:
        return HttpResponse(status=413)
    if not whatsapp_bot.signers(request.body, request.headers.get("X-Hub-Signature-256")):
        return HttpResponse(status=403)  # a forged or unknown delivery is refused before its body is read
    work = whatsapp_bot.receive(request.body, request.headers.get("X-Hub-Signature-256"))
    if work:
        import threading
        from django.db import close_old_connections

        def answer():
            try:
                for item in work:
                    whatsapp_bot.handle(*item)
            finally:
                close_old_connections()
        threading.Thread(target=answer, name="alfred-whatsapp-reply", daemon=True).start()
    return HttpResponse(status=200)


@login_required
@require_http_methods(["GET", "POST"])
def skills_api_view(request):
    """Settings > Skills: review an imported skill, save (approve) exactly what is shown, or delete one."""
    from apps.ml_engine.services import skills
    draft = None
    if request.method == "POST":
        try:
            data = json.loads(request.body or b"{}")
            action = data.get("action")
            if action == "import":
                draft = skills.import_draft(data.get("url"))
            elif action == "save":
                skills.save(request.user, data, source=str(data.get("source") or ""))
            elif action == "delete":
                skills.delete(request.user, data.get("id"))
            else:
                raise skills.SkillError("Choose to import, save or delete a skill.")
        except skills.SkillError as exc:
            return JsonResponse({"detail": str(exc)}, status=400)
        except (ValueError, AttributeError):
            return JsonResponse({"detail": "Send the skill as JSON."}, status=400)
    response = JsonResponse({"skills": [{key: skill[key] for key in ("id", "name", "description", "scope", "text", "source", "approved_at")}
                                        for skill in skills.listed(request.user)], "draft": draft})
    response["Cache-Control"] = "no-store, private"
    return response


def _nearby_only(request):
    from .services import agent_link
    return None if agent_link.nearby(request.META.get("REMOTE_ADDR", "")) else JsonResponse({"detail": "Only this PC and the home network."}, status=403)


@require_http_methods(["GET"])
def agent_card_view(request):
    """A2A discovery card; it names what ALFRED answers, nothing about the person."""
    from .services import agent_link
    return _nearby_only(request) or JsonResponse(agent_link.card(request.build_absolute_uri("/")))


@csrf_exempt  # bearer token only; no cookie is read, so a web page cannot use the browser's sign-in
@require_http_methods(["POST"])
def agent_tasks_view(request):
    from .services import agent_link
    refused = _nearby_only(request)
    if refused:
        return refused
    scheme, _, token = request.META.get("HTTP_AUTHORIZATION", "").partition(" ")
    user = agent_link.user_for(token.strip()) if scheme.lower() == "bearer" else None
    if user is None:
        return JsonResponse({"jsonrpc": "2.0", "id": None, "error": {"code": -32001, "message": "Unauthorized"}}, status=401)
    try:
        body = json.loads(request.body or b"{}")
    except ValueError:
        return JsonResponse({"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": "Send JSON."}}, status=400)
    return JsonResponse(agent_link.handle(user, body))


@login_required
@require_http_methods(["GET", "POST"])
def agent_tokens_api_view(request):
    """Settings > Agent links: make a token (shown once) or remove all of this person's tokens."""
    from .services import agent_link, native_web
    token = None
    if request.method == "POST":
        try:
            action = json.loads(request.body or b"{}").get("action")
        except (ValueError, AttributeError):
            action = None
        try:
            if action == "create":
                if native_web.elsewhere(request):
                    return JsonResponse({"detail": native_web.PC_ONLY}, status=403)
                token = agent_link.new_token(request.user)
            elif action == "revoke":
                agent_link.revoke(request.user)
            else:
                raise ValueError("Choose to make a token or remove them.")
        except ValueError as exc:
            return JsonResponse({"detail": str(exc)}, status=400)
    response = JsonResponse({"tokens": agent_link.count(request.user), "token": token,
                             "card": request.build_absolute_uri("/.well-known/agent.json")})
    response["Cache-Control"] = "no-store, private"
    return response


@login_required
@require_http_methods(["GET", "POST"])
def backup_key_api_view(request):
    """Settings > Backup key: make the key and its locked copy, or open a fetched copy with the passphrase.
    Saving to or fetching from Google Drive goes through /auth/google/start/?purpose=backupkey&mode=save|fetch."""
    from .services import backup_key, native_web
    from .services.online_services import can_manage
    if not can_manage(request.user):
        return JsonResponse({"detail": "Only the person who manages ALFRED keeps its backup key."}, status=403)
    if request.method == "POST":
        if native_web.elsewhere(request):
            return JsonResponse({"detail": native_web.PC_ONLY}, status=403)
        try:
            data = json.loads(request.body or b"{}")
            if data.get("action") == "make":
                backup_key.make(data.get("passphrase"), data.get("repeat"))
            elif data.get("action") == "restore":
                backup_key.restore(data.get("passphrase"))
            elif data.get("action") == "save_r2":
                backup_key.save_to_r2()
            elif data.get("action") == "fetch_r2":
                backup_key.fetch_from_r2()
            elif data.get("action") == "connect_r2":
                from .services.auto_backup import connect
                connect(data.get("r2"))
            elif data.get("action") == "turn_off":
                from .services.auto_backup import turn_off
                turn_off()
            elif data.get("action") == "backup_now":
                from .services.auto_backup import backup_now
                backup_now.delay()
            else:
                raise ValueError("Choose to make the key or open the copy.")
        except backup_key.BackupKeyError as exc:
            return JsonResponse({"detail": str(exc), **backup_key.status()}, status=400)
        except (ValueError, AttributeError) as exc:
            return JsonResponse({"detail": str(exc) if type(exc) is ValueError else "Send the choice as JSON."}, status=400)
    response = JsonResponse({**backup_key.status(), "error": request.session.pop("alfred_backup_key_error", "")})
    response["Cache-Control"] = "no-store, private"
    return response


@login_required
@require_http_methods(["GET", "POST"])
def windows_startup_api_view(request):
    """Settings > Start with Windows: ALFRED's own entry in the current Windows user's startup list, read back from Windows."""
    import subprocess
    from alfred_private_storage import PrivateStorageUnavailable
    from .services import native_web, windows_startup
    from .services.online_services import can_manage
    manager = can_manage(request.user)
    if request.method == "POST":
        if not manager:
            return JsonResponse({"detail": "Only the person who manages ALFRED on this PC can change how it starts."}, status=403)
        if native_web.elsewhere(request):
            return JsonResponse({"detail": native_web.PC_ONLY}, status=403)
        try:
            data = json.loads(request.body or b"{}")
            if not isinstance(data, dict) or not isinstance(data.get("on"), bool) or not isinstance(data.get("open_browser"), bool):
                raise ValueError("Send on and open_browser as true or false.")
            result = windows_startup.save(data["on"], data["open_browser"])
        except ValueError as exc:
            return JsonResponse({"detail": str(exc) if not isinstance(exc, json.JSONDecodeError) else "Send the choice as JSON."}, status=400)
        except (OSError, PrivateStorageUnavailable, subprocess.SubprocessError) as exc:
            logging.getLogger(__name__).warning("Windows startup could not be changed: %s", exc)
            return JsonResponse({"detail": str(exc) or "Windows did not answer. Nothing was changed.", **windows_startup.status(), "can_manage": manager}, status=500)
    else:
        result = windows_startup.status()
    response = JsonResponse({**result, "can_manage": manager})
    response["Cache-Control"] = "no-store, private"
    return response


# Phone sign-in with a code (owner decision 2026-11-19): Google and Microsoft never send a sign-in back to a home-network
# address, so a phone on the Wi-Fi shows a short code and a signed-in person approves it on this PC, like a TV sign-in.
PHONE_CODE_SECONDS = 300
PHONE_ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"  # no 0/O or 1/I to misread


def _phone_key(code):
    return "phone-sign-in:" + "".join(ch for ch in str(code).upper() if ch in PHONE_ALPHABET)[:8]


@require_http_methods(["GET"])
def phone_sign_in_view(request):
    """The phone's page: a fresh code, then a check every few seconds until this PC approves it or it expires."""
    import secrets
    if request.user.is_authenticated and request.GET.get("check") != "1":
        return redirect("/")
    if request.GET.get("check") == "1":
        code = request.session.get("alfred_phone_code", "")
        entry = cache.get(_phone_key(code)) if code else None
        if not entry or entry.get("session") != request.session.session_key:
            return JsonResponse({"state": "expired"})
        if entry.get("user"):
            from django.contrib.auth import get_user_model
            user = get_user_model().objects.filter(pk=entry["user"], is_active=True).first()
            cache.delete(_phone_key(code))
            if not user:
                return JsonResponse({"state": "expired"})
            request.session.pop("alfred_phone_code", None)
            login(request, user, backend="django.contrib.auth.backends.ModelBackend")
            return JsonResponse({"state": "approved", "next": "/"})
        return JsonResponse({"state": "waiting"})
    request.session.save()  # the code is bound to this phone's session
    for _ in range(5):
        code = "".join(secrets.choice(PHONE_ALPHABET) for _ in range(8))
        if cache.add(_phone_key(code), {"session": request.session.session_key, "user": None}, PHONE_CODE_SECONDS):
            break
    request.session["alfred_phone_code"] = code
    return render(request, "registration/phone.html", {"hide_sidebar": True, "hide_nav_auth_actions": True,
                                                        "code": f"{code[:4]}-{code[4:]}", "minutes": PHONE_CODE_SECONDS // 60})


@require_http_methods(["POST"])
def phone_approve_view(request):
    """This PC's signed-in person approves the code a phone shows; the phone then signs in as them."""
    from .services import native_web, social_login
    user = request.user
    if not user.is_authenticated or (social_login.configured() and not user.email_identities.exists()):
        return JsonResponse({"detail": "Sign in on this PC first."}, status=401)
    if not native_web.is_this_pc(request.META.get("REMOTE_ADDR", "")):  # a signed-in phone must not let another device in
        return JsonResponse({"detail": "Approve the code on the PC that runs ALFRED."}, status=403)
    try:
        code = json.loads(request.body or b"{}").get("code", "")
    except (ValueError, AttributeError):
        code = ""
    key = _phone_key(code)
    entry = cache.get(key)
    if len(key) != len("phone-sign-in:") + 8 or not entry or entry.get("user"):
        return JsonResponse({"detail": "That code is wrong or expired. Open the sign-in page on the phone again for a new one."}, status=400)
    cache.set(key, {**entry, "user": user.pk}, 60)
    return JsonResponse({"detail": "Approved. The phone signs in within a few seconds."})


@login_required
@require_http_methods(["GET", "POST"])
def mailbox_api_view(request):
    """Settings > Mailbox (ASSIST2-019, ASSIST2-020): inbox summary, Outlook calendar, rules, batches, undo, disconnect."""
    from .services import mailbox
    result = {}
    if request.method == "POST":
        try:
            data = json_object(request)
            action, provider = data.get("action"), data.get("provider")
            if action == "inbox":
                result = {"inbox": mailbox.inbox(request.user, provider)}
            elif action == "draft":
                result = {"draft": mailbox.draft(request.user, provider, data.get("id"), data.get("wish") or "")}
            elif action == "calendar":
                result = {"calendar": mailbox.calendar(request.user)}
            elif action == "add_rule":
                mailbox.add_rule(request.user, provider, data.get("rule") if isinstance(data.get("rule"), dict) else {})
            elif action in ("pause_rule", "resume_rule", "delete_rule"):
                mailbox.change_rule(request.user, provider, str(data.get("id") or ""), on=action == "resume_rule", delete=action == "delete_rule")
            elif action == "run_rules":
                mailbox.propose(request.user, provider)
            elif action == "propose":
                ids = data.get("ids") if isinstance(data.get("ids"), list) else []
                mailbox.propose(request.user, provider, ids=ids[:mailbox.BATCH_SIZE], action=data.get("change"), label=data.get("label"))
            elif action == "apply":
                mailbox.apply(request.user, provider, data.get("ticked") if isinstance(data.get("ticked"), list) else [])
            elif action == "undo":
                mailbox.undo_last(request.user, provider)
            elif action == "disconnect":
                if provider not in mailbox.LABEL:
                    raise mailbox.MailboxError("Choose Gmail or Outlook.")
                mailbox.disconnect(request.user, provider)
            else:
                raise mailbox.MailboxError("That action is not available.")
        except mailbox.MailboxError as exc:
            return JsonResponse({"detail": str(exc)}, status=400)
    response = JsonResponse({"boxes": mailbox.status(request.user), "error": request.session.pop("alfred_mailbox_error", ""),
                             "microsoft_permissions": mailbox.REVOKE_MICROSOFT, **result})
    response["Cache-Control"] = "no-store, private"
    return response


@login_required
@require_http_methods(["GET", "POST"])
def library_api_view(request):
    """Settings > Google Contacts and Drive (ASSIST2-021), read-only."""
    from .services import google_library
    result = {}
    try:
        if request.method == "POST":
            if json_object(request).get("action") != "disconnect":
                raise google_library.LibraryError("That action is not available.")
            google_library.disconnect(request.user)
        elif request.GET.get("contacts") is not None:
            result = {"contacts": google_library.contacts(request.user, request.GET.get("contacts", ""))}
        elif request.GET.get("drive") is not None:
            result = {"files": google_library.drive_files(request.user, request.GET.get("drive", ""))}
    except google_library.LibraryError as exc:
        return JsonResponse({"detail": str(exc)}, status=400)
    response = JsonResponse({**google_library.status(request.user), "error": request.session.pop("alfred_library_error", ""), **result})
    response["Cache-Control"] = "no-store, private"
    return response


@login_required
@require_http_methods(["GET"])
def drive_file_view(request, file_id):
    """One Drive file the person chose, downloaded to this PC and handed to their browser for the usual upload and review."""
    from .services import google_library
    try:
        name, kind, content = google_library.download(request.user, file_id)
    except google_library.LibraryError as exc:
        return JsonResponse({"detail": str(exc)}, status=400)
    response = HttpResponse(content, content_type=kind)
    response["Content-Disposition"] = f'attachment; filename="{name}"'
    response["X-Content-Type-Options"] = "nosniff"
    response["Cache-Control"] = "no-store, private"
    return response


@login_required
@require_http_methods(["GET", "POST"])
def web_push_api_view(request):
    """Settings > Phone notifications (Web Push): this device on or off, the briefing hour, a test notification."""
    from .services import native_web, web_push
    extra = {}
    if request.method == "POST":
        try:
            data = json_object(request)
            action = data.get("action")
            if action == "subscribe":
                if native_web.elsewhere(request) and "_session_expiry" in request.session:  # a sign-in others on the Wi-Fi can copy
                    raise web_push.PushError("This device signed in without https. Open ALFRED's https address, sign out and in "
                                             "again, then turn notifications on.")
                web_push.subscribe(request.user, data.get("subscription"), str(data.get("name") or ""))
            elif action == "remove":
                web_push.remove(request.user, device_id=str(data.get("id") or "") or None, endpoint=str(data.get("endpoint") or "") or None)
            elif action == "hour":
                web_push.set_hour(request.user, data.get("hour"))
            elif action == "alerts":
                web_push.set_alerts(request.user, data.get("alerts"), data.get("sunday"), data.get("quiet"))
            elif action == "test":
                extra = {"delivered": web_push.send(request.user, "ALFRED", "Notifications work on this device.", "/settings/#settingsWebPush", urgent=True)}
            else:
                raise web_push.PushError("That action is not available.")
        except web_push.PushError as exc:
            return JsonResponse({"detail": str(exc)}, status=400)
    try:
        response = JsonResponse({**web_push.status(request.user), **extra})
    except web_push.PushError as exc:
        return JsonResponse({"detail": str(exc)}, status=503)
    response["Cache-Control"] = "no-store, private"
    return response


@require_http_methods(["GET", "HEAD"])
def mobile_shell_view(request):
    """ALFRED Link (LINK2-001/002): the phone web app's start page; private data only after a passkey-paired sign-in."""
    response = render(request, "mobile/app.html", {})
    response["Cache-Control"] = "no-store"
    return response


@require_http_methods(["GET", "HEAD"])
def pair_page_view(request):
    """LINK2-002: the page the pairing QR code opens on the phone; the one-time secret stays in the URL fragment."""
    response = render(request, "mobile/pair.html", {})
    response["Cache-Control"] = "no-store"
    response["Referrer-Policy"] = "no-referrer"
    return response


MOBILE_ASSETS = {"link.js": "js/mobile_link.js", "sw.js": "js/mobile_sw.js", "manifest.webmanifest": "mobile/manifest.webmanifest",
                 "icon-192.png": "icons/alfred-192.png", "icon-512.png": "icons/alfred-512.png"}


@require_http_methods(["GET", "HEAD"])
def mobile_asset_view(request, name):
    """Phone pages are served only under /m/ through ALFRED Link, so their script is too."""
    if name not in MOBILE_ASSETS:
        raise Http404("Not found.")
    kind = {"js": "text/javascript; charset=utf-8", "webmanifest": "application/manifest+json", "png": "image/png"}[name.rsplit(".", 1)[1]]
    response = HttpResponse((getattr(settings, "ASSET_DIR", settings.BASE_DIR) / "static" / MOBILE_ASSETS[name]).read_bytes(), content_type=kind)
    response["Cache-Control"] = "no-cache"
    if name == "sw.js":
        response["Service-Worker-Allowed"] = "/m/"
    return response


@csrf_exempt  # the phone's service worker answers shares itself; this only runs before it is installed
@require_http_methods(["POST"])
def mobile_share_view(request):
    return redirect("/m/?shared=none")


def _phone_json(request) -> dict:
    try:
        data = json.loads(request.body or b"{}")
    except ValueError:
        data = None
    return data if isinstance(data, dict) else {}


def _phone_reply(request, work, *, action, device=None, user=None):
    """Run one phone action: refusals count towards the failure alert, and every action is audited."""
    from .services import mobile_devices
    from .services.passkeys import PasskeyError
    if not getattr(request, "alfred_edge", False):
        return JsonResponse({"detail": "Phones use ALFRED Link's address."}, status=403)
    try:
        result = work()
    except PasskeyError as exc:
        mobile_devices.failed(user, device, request.META.get("REMOTE_ADDR", ""), action)
        return JsonResponse({"detail": str(exc)}, status=400)
    except mobile_devices.MobileError as exc:
        if exc.status == 401 and not exc.extra.get("passkey"):
            mobile_devices.failed(user, device, request.META.get("REMOTE_ADDR", ""), action)
        else:
            mobile_devices.audit(device, getattr(user, "pk", None), action, exc.status)
        return JsonResponse({"detail": str(exc), **exc.extra}, status=exc.status)
    mobile_devices.audit(device, getattr(user, "pk", None), action, 200)
    return JsonResponse(result)


@csrf_exempt  # no cookie ever reaches these: phones prove themselves with the one-time pairing secret
@require_http_methods(["POST"])
def pair_api_view(request):
    from .services import mobile_devices
    data = _phone_json(request)
    action, secret = data.get("action"), data.get("ticket")
    work = {"options": lambda: mobile_devices.options(secret),
            "register": lambda: mobile_devices.register(secret, name=data.get("name"), credential=data.get("credential"),
                                                        device_key=data.get("device_key")),
            "status": lambda: mobile_devices.phone_status(secret)}.get(str(action))
    if work is None:
        return JsonResponse({"detail": "Choose options, register or status."}, status=400)
    return _phone_reply(request, work, action=f"pairing {action}")


@csrf_exempt  # bearer tokens and passkeys only; no cookie is read
@require_http_methods(["POST"])
def mobile_token_api_view(request):
    from .services import mobile_devices
    data = _phone_json(request)
    action, device = data.get("action"), data.get("device")
    work = {"refresh": lambda: mobile_devices.refresh(device, data.get("refresh"), data.get("stamp"), data.get("signature")),
            "challenge": lambda: mobile_devices.passkey_challenge(device),
            "passkey": lambda: mobile_devices.passkey_sign_in(device, data.get("assertion"))}.get(str(action))
    if work is None:
        return JsonResponse({"detail": "Choose refresh, challenge or passkey."}, status=400)
    return _phone_reply(request, work, action=f"sign-in {action}", device=device if isinstance(device, str) else None)


def _phone_signed_in(request, action, work, *, sensitive=False):
    """Run work(user, device) for a phone with a valid access token; sensitive work also needs a passkey in the last 5 minutes."""
    from .services import mobile_devices
    user = device = None
    try:
        user, device = mobile_devices.authenticate(request)
        if sensitive and not mobile_devices.passkey_fresh(device):
            raise mobile_devices.MobileError("Confirm with your passkey first.", 403, passkey=True)
    except mobile_devices.MobileError as exc:
        def refuse():
            raise exc
        return _phone_reply(request, refuse, action=action, device=device["id"] if device else None, user=user)
    return _phone_reply(request, lambda: work(user, device), action=action, device=device["id"], user=user)


@csrf_exempt  # bearer token only
@require_http_methods(["GET"])
def mobile_me_api_view(request):
    """Who this phone is signed in as."""
    from .services import mobile_devices
    return _phone_signed_in(request, "me", lambda user, device: {
        "name": user.get_full_name() or user.get_username(), "device": device["name"], "passkey_fresh": mobile_devices.passkey_fresh(device)})


@csrf_exempt  # bearer token only
@require_http_methods(["GET"])
def mobile_home_api_view(request):
    """The phone's home: today's briefing and the money drafts waiting for approval (counts and confidence, no amounts)."""
    from apps.ml_engine.services import speech
    from .services import briefing, mobile_devices, mobile_drafts
    def home(user, device):
        return {"name": user.get_full_name() or user.get_username(), "device": device["name"], "push": bool(device.get("push")),
                "passkey_fresh": mobile_devices.passkey_fresh(device), "listen": speech.status()["listen"],
                "briefing": [{"section": line["section"], "text": line["text"]} for line in briefing.build(user)],
                "drafts": mobile_drafts.pending(user)}
    return _phone_signed_in(request, "home", home)


@csrf_exempt  # bearer token and a fresh passkey
@require_http_methods(["POST"])
def mobile_drafts_api_view(request):
    """Approve money drafts from the phone: never silent, always after a passkey in the last 5 minutes."""
    from .services import mobile_drafts
    ids = _phone_json(request).get("approve")
    def approve(user, _device):
        try:
            return mobile_drafts.approve(user, ids)
        except ValueError as exc:
            from .services.mobile_devices import MobileError
            raise MobileError(str(exc), 400) from None
    return _phone_signed_in(request, "approve drafts", approve, sensitive=True)


@csrf_exempt  # bearer token only
@require_http_methods(["POST"])
def mobile_chat_api_view(request):
    """LINK2-006: Ask ALFRED from the phone app through the PC's own Ask ALFRED; the answer is never stored on the phone."""
    from .services import mobile_chat, mobile_devices
    data = _phone_json(request)
    response = _phone_signed_in(request, "chat", lambda user, device: mobile_chat.ask(
        user, device, data, still_signed_in=lambda: mobile_devices.authenticate(request)))
    response["Cache-Control"] = "no-store"
    return response


@csrf_exempt  # bearer token; a document needs a passkey in the last 5 minutes
@require_http_methods(["POST"])
def mobile_document_view_api_view(request):
    """APP2-011: one of the person's own documents as page images, view only; audited, and the person's devices are told."""
    from .services import pocket_documents
    data = _phone_json(request)
    response = _phone_signed_in(request, "document view", lambda user, device: pocket_documents.view(user, device, data), sensitive=True)
    response["Cache-Control"] = "no-store"
    return response


@csrf_exempt  # bearer token only
@require_http_methods(["POST"])
def mobile_voice_api_view(request):
    """APP2-002: a hold-to-talk recording (16 kHz mono WAV, ?language=hi and so on) answered by this PC, spoken back."""
    from apps.ml_engine.services.speech import MAX_AUDIO_BYTES
    from .services import mobile_chat, mobile_devices
    response = _phone_signed_in(request, "voice", lambda user, device: mobile_chat.voice(
        user, device, request.read(MAX_AUDIO_BYTES + 1), request.GET.get("language", "en"),
        still_signed_in=lambda: mobile_devices.authenticate(request)))
    response["Cache-Control"] = "no-store"
    return response


@csrf_exempt  # bearer token only
@require_http_methods(["POST"])
def mobile_trip_api_view(request):
    """APP2-010: trip mode; the phone's latest position stays in this process's memory only, never stored or logged."""
    from .services import trip_mode
    data = _phone_json(request)
    response = _phone_signed_in(request, "trip mode", lambda user, device: trip_mode.act(user, device, data))
    response["Cache-Control"] = "no-store"
    return response


@csrf_exempt  # bearer token only
@require_http_methods(["POST"])
def mobile_receipt_api_view(request):
    """APP2-003: a receipt photo from the phone chat becomes a spend card on the PC."""
    from apps.ml_engine.services.image_questions import MAX_BYTES
    from .services import mobile_chat
    # Read as a stream after the token checks out: the 256 KB form limit is for forms.
    response = _phone_signed_in(request, "receipt photo", lambda user, device: mobile_chat.receipt(user, device, request.read(MAX_BYTES + 1)))
    response["Cache-Control"] = "no-store"
    return response


@csrf_exempt  # bearer token; money (a savings goal or an added spend) also needs a passkey in the last 5 minutes
@require_http_methods(["POST"])
def mobile_chat_confirm_api_view(request):
    """LINK2-006: the confirm tap for a reminder or watch asked for in phone chat; money changes need a fresh passkey."""
    from .services import mobile_chat
    data = _phone_json(request)
    from apps.ml_engine.services.assistant_actions import MONEY_ACTIONS
    money = data.get("action") in MONEY_ACTIONS  # APP2-007: an added spend is money too
    response = _phone_signed_in(request, "chat action", lambda user, device: mobile_chat.confirm(user, device, data), sensitive=money)
    response["Cache-Control"] = "no-store"
    return response



@csrf_exempt  # bearer token only
@require_http_methods(["POST"])
def mobile_memory_api_view(request):
    """APP2-006: the phone lists what ALFRED remembers, with sources, and can pause learning; never cached."""
    from .services import mobile_chat
    data = _phone_json(request)
    response = _phone_signed_in(request, "memory", lambda user, device: mobile_chat.memory(user, device, data))
    response["Cache-Control"] = "no-store"
    return response


@csrf_exempt  # bearer token only
@require_http_methods(["POST"])
def mobile_feedback_api_view(request):
    """APP2-015: thumbs up/down or "that's wrong, it's X" from the phone; undo stays on the PC (deleting is PC-only)."""
    from apps.ml_engine.api.memory import memory_store
    from apps.ml_engine.services import brain
    from .services.mobile_devices import MobileError
    data = _phone_json(request)

    def give(user, device):
        try:
            return brain.give_feedback(user, data, store=memory_store())
        except ValueError as exc:
            raise MobileError(str(exc), 400) from None
    response = _phone_signed_in(request, "feedback", give)
    response["Cache-Control"] = "no-store"
    return response


def _upload_errors(work):
    from .services import mobile_uploads
    from .services.mobile_devices import MobileError
    def run(*args):
        try:
            return work(*args)
        except mobile_uploads.UploadError as exc:
            raise MobileError(str(exc), exc.status) from None
    return run


@csrf_exempt  # bearer token only
@require_http_methods(["POST"])
def mobile_push_api_view(request):
    """Notifications on the phone app (LINK2-005): the subscription is made on ALFRED Link's https address."""
    from .services import mobile_devices, web_push
    data = _phone_json(request)
    def push(user, device):
        try:
            if data.get("action") == "key":
                return {"public_key": web_push.public_key()}
            if data.get("action") == "subscribe":
                web_push.subscribe(user, data.get("subscription"), name=device["name"], phone=True)
                mobile_devices.set_push(device["id"], data["subscription"]["endpoint"])
                return {"on": True}
            if data.get("action") == "off":
                if device.get("push"):
                    web_push.remove(user, endpoint=device["push"])
                    mobile_devices.set_push(device["id"], "")
                return {"on": False}
        except web_push.PushError as exc:
            raise mobile_devices.MobileError(str(exc), 400) from None
        raise mobile_devices.MobileError("Choose key, subscribe or off.", 400)
    return _phone_signed_in(request, f"notifications {data.get('action')}"[:40], push)


@csrf_exempt  # bearer token only
@require_http_methods(["POST"])
def mobile_uploads_api_view(request):
    """Files from the phone: begin (name, size, SHA-256, kind) and finish (the receipt the phone matches before deleting)."""
    from .services import mobile_uploads
    data = _phone_json(request)
    action = data.get("action")
    work = {"begin": lambda user, device: mobile_uploads.begin(user, device, name=data.get("name"), size=data.get("size"),
                                                             sha256=data.get("sha256"), kind=data.get("kind")),
            "finish": lambda user, device: mobile_uploads.finish(user, data.get("upload"))}.get(str(action))
    if work is None:
        return JsonResponse({"detail": "Choose begin or finish."}, status=400)
    return _phone_signed_in(request, f"upload {action}", _upload_errors(work))


@csrf_exempt  # bearer token only
@require_http_methods(["POST"])
def mobile_upload_chunk_api_view(request, upload, index):
    """One chunk (at most 4 MB, read as a stream: the 256 KB form limit is for forms)."""
    from .services import mobile_uploads
    return _phone_signed_in(request, "upload chunk", _upload_errors(  # the body is read only after the token checks out
        lambda user, _device: mobile_uploads.chunk(user, upload, index, request.read(mobile_uploads.CHUNK + 1))))


@login_required
@require_http_methods(["GET", "POST"])
def phone_files_api_view(request):
    """Settings > Remote access > Files from phones: list, open and remove the PC's copies; the standing rule and its undo."""
    from .services import mobile_uploads
    if getattr(request, "alfred_edge", False):
        return JsonResponse({"detail": "Phone files are opened on the PC."}, status=403)
    try:
        if request.method == "GET" and request.GET.get("open"):
            name, raw = mobile_uploads.read(request.user, request.GET["open"])
            response = HttpResponse(raw, content_type="application/octet-stream")
            response["Content-Disposition"] = f'attachment; filename="{name}"'
            response["Cache-Control"] = "no-store, private"
            return response
        if request.method == "POST":
            data = _phone_json(request)
            if data.get("action") == "remove":
                mobile_uploads.remove(request.user, data.get("id"))
            elif data.get("action") == "rule":  # LINK2-003 standing rule, set on the PC only
                mobile_uploads.set_rule(request.user, data.get("library"))
            elif data.get("action") == "undo":
                mobile_uploads.undo(request.user, data.get("id"))
            else:
                return JsonResponse({"detail": "Choose remove, rule or undo."}, status=400)
    except mobile_uploads.UploadError as exc:
        return JsonResponse({"detail": str(exc)}, status=exc.status)
    response = JsonResponse({"files": mobile_uploads.inbox(request.user), "rules": mobile_uploads.rules(request.user)})
    response["Cache-Control"] = "no-store, private"
    return response


@login_required
@require_http_methods(["GET", "POST"])
def mobile_devices_api_view(request):
    """Settings > Remote access > Phones: pair (QR code, then approve the matching code), list and revoke, on this PC."""
    from .services import mobile_devices, native_web
    if getattr(request, "alfred_edge", False):
        return JsonResponse({"detail": "Phones are paired and removed on the PC."}, status=403)
    result = {}
    if request.method == "POST":
        data = _phone_json(request)
        action = data.get("action")
        if action in ("pair", "approve") and native_web.elsewhere(request):  # removing a lost phone stays possible anywhere
            return JsonResponse({"detail": native_web.PC_ONLY}, status=403)
        try:
            if action == "pair":
                result = mobile_devices.start(request.user)
            elif action == "status":
                result = mobile_devices.pc_status(request.user, data.get("ticket"))
            elif action in ("approve", "reject"):
                result = mobile_devices.decide(request.user, data.get("ticket"), action == "approve")
            elif action == "revoke":
                mobile_devices.revoke(request.user, data.get("device"))
            else:
                return JsonResponse({"detail": "Choose pair, status, approve, reject or revoke."}, status=400)
        except mobile_devices.MobileError as exc:
            return JsonResponse({"detail": str(exc)}, status=exc.status)
    try:
        return JsonResponse({**result, "devices": mobile_devices.devices(request.user)})
    except mobile_devices.MobileError as exc:
        return JsonResponse({"detail": str(exc)}, status=exc.status)


@login_required
@require_http_methods(["GET", "POST"])
def remote_access_api_view(request):
    """Settings > Remote access (ALFRED Link): on or off and the helper's status. The owner signs in to Tailscale there."""
    from .services import alfred_link, native_web
    from .services.online_services import can_manage
    if request.method == "POST":
        if native_web.elsewhere(request):
            return JsonResponse({"detail": native_web.PC_ONLY}, status=403)
        if not can_manage(request.user):
            return JsonResponse({"detail": "Only the PC owner can change remote access, on this PC."}, status=403)
        try:
            data = json.loads(request.body or b"{}")
            alfred_link.set_on((data if isinstance(data, dict) else {}).get("on"), int(request.get_port() or 0) or None)
        except (alfred_link.LinkError, OSError) as exc:
            return JsonResponse({"detail": str(exc)}, status=400)
    response = JsonResponse(alfred_link.status())
    response["Cache-Control"] = "no-store, private"
    return response


@require_http_methods(["GET"])
def lan_certificate_view(request):
    """ALFRED's home-network root certificate for a phone to install (public by nature; home network only)."""
    from .services import local_tls
    root = local_tls.root_certificate() if getattr(settings, "ALFRED_LAN_ACCESS", False) else None
    if root is None:
        raise Http404("Home-network HTTPS is off.")
    response = HttpResponse(root, content_type="application/x-x509-ca-cert")
    response["Content-Disposition"] = 'attachment; filename="ALFRED-home-network.crt"'
    response["Cache-Control"] = "no-store"
    return response


@require_http_methods(["GET"])
def service_worker_view(request):
    """The service worker served from the site root, so it covers every page (push, notification clicks)."""
    response = HttpResponse((getattr(settings, "ASSET_DIR", settings.BASE_DIR) / "static" / "service-worker.js").read_bytes(), content_type="text/javascript")
    response["Service-Worker-Allowed"] = "/"
    response["Cache-Control"] = "no-cache"
    return response


@login_required
@require_http_methods(["GET", "POST"])
def whatsapp_chats_api_view(request):
    """Documents > WhatsApp chats: import an export, list, summarise on this PC, delete, confirm a shared export."""
    from .services import whatsapp_import as chats
    extra = {}
    try:
        if request.method == "POST" and request.FILES.get("chat"):
            upload = request.FILES["chat"]
            extra = {"imported": chats.import_chat(request.user, upload.name, upload.read(chats.MAX_BYTES + 1))}
        elif request.method == "POST":
            data = json_object(request)
            action = data.get("action")
            if action == "summarise":
                extra = {"summary": chats.summarise(request.user, data.get("id"))}
            elif action == "delete":
                chats.delete(request.user, data.get("id"))
            elif action == "remind":
                extra = {"reminder": chats.remind(request.user, data.get("text"), data.get("due"))}
            elif action == "spend":
                extra = {"spend": chats.spend(request.user, data.get("description"), data.get("amount"), data.get("day"))}
            elif action == "import_shared":
                name, content = chats.take_shared(request.user)
                extra = {"imported": chats.import_chat(request.user, name, content)}
            elif action == "discard_shared":
                chats.take_shared(request.user)
            else:
                raise chats.ChatImportError("That action is not available.")
    except chats.ChatImportError as exc:
        return JsonResponse({"detail": str(exc)}, status=400)
    response = JsonResponse({"chats": chats.chats(request.user), "shared": chats.shared_name(request.user),
                             "error": request.session.pop("alfred_whatsapp_share_error", ""), **extra})
    response["Cache-Control"] = "no-store, private"
    return response


@csrf_exempt  # the Android share sheet posts without a CSRF token; the file only waits for the person to confirm
@login_required
@require_http_methods(["POST"])
def whatsapp_share_view(request):
    """Web Share Target: a chat export shared from WhatsApp to the installed ALFRED app waits here for confirmation."""
    from .services import whatsapp_import as chats
    if request.headers.get("Sec-Fetch-Site") == "same-site":  # a page on another port of this PC, never the phone's share sheet
        return HttpResponse("Forbidden.", status=403, content_type="text/plain")
    upload = request.FILES.get("chat")
    if upload is not None:
        try:
            chats.hold_shared(request.user, upload.name, upload.read(chats.MAX_BYTES + 1))
        except chats.ChatImportError as exc:
            request.session["alfred_whatsapp_share_error"] = str(exc)
    return redirect("/documents/#whatsappChats")
