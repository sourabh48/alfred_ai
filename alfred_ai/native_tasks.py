"""Schedules used by the single native Huey consumer (times are UTC)."""
from huey import crontab
import logging
import os
import time
from huey.contrib.djhuey import db_periodic_task, db_task
from django.core.cache import cache
from django.utils import timezone

from alfred_ai.tasks import production_probe_task  # register the end-to-end probe
from apps.expenses.tasks import retry_low_confidence_statement_uploads, retry_statement_upload_task
from apps.investments.tasks import download_amfi_history, read_investment_document  # noqa: F401  register the Investments page's background work
from apps.integrations.tasks import (
    cleanup_verified_external_intelligence, refresh_verified_external_intelligence,
)
from alfred_ai.services.job_lock import take_job
from alfred_ai.services.auto_backup import backup_now  # noqa: F401  register Settings' Back up now
from apps.ml_engine.continual.tasks import run_global_training_cycle
from apps.mobility.tasks import research_travel, resume_travel_research, cleanup_travel_request_history
from apps.ml_engine.tasks import read_research_sites, research_run, resume_research_runs  # noqa: F401  register the research worker

logger = logging.getLogger(__name__)


@db_periodic_task(crontab(minute="*"))
def native_travel_reminders():
    from apps.mobility.services.travel.reminders import sweep_due
    return sweep_due()


@db_periodic_task(crontab(minute="*"))
def native_leave_now():
    # L3-LEAVE: asks Google only for events with a place, and only for people who turned it on.
    from apps.ml_engine.services.leave_now import sweep
    return sweep()


@db_periodic_task(crontab(minute="20", hour="*/2"))
def native_city_warnings():
    from alfred_ai.services.daily_digest import refresh_warnings
    return refresh_warnings()


@db_periodic_task(crontab(minute="*/5"))
def native_telegram_briefing():
    # Each person's own hour in this PC's zone; the push itself checks the hour and sends at most once a day.
    from alfred_ai.services import web_push
    from alfred_ai.services.telegram_bot import push_due
    sent = push_due() + web_push.push_due()  # Telegram and Web Push; WhatsApp is chat only (owner decision 2026-12-03)
    if sent:  # AI speed S7: the owner often asks something right after reading the briefing
        from alfred_ai.services.ollama_keeper import warm_chat_model
        try:
            warm_chat_model()
        except Exception as exc:
            logger.info("Chat model not warmed after the briefing: %s", type(exc).__name__)
    return sent


@db_periodic_task(crontab(minute="*/5"))
def native_net_worth_refresh():
    # Today's saved net worth follows a changed record; the hourly task bots save it on every other day.
    from apps.expenses.services.net_worth_history import refresh_changed
    return refresh_changed()


@db_periodic_task(crontab(minute="*/2"))
def native_standing_questions():
    from apps.ml_engine.services.standing_questions import run_due
    return run_due()


@db_periodic_task(crontab(minute="*/15"))
def native_travel_request_cleanup():
    return cleanup_travel_request_history()


@db_periodic_task(crontab(minute="*/2"))
def native_travel_research_recovery():
    return resume_travel_research()


@db_periodic_task(crontab(minute="*/2"))
def native_research_recovery():
    return resume_research_runs()


@db_periodic_task(crontab(minute="1-59/2"))
def native_research_sites():
    return read_research_sites()


@db_periodic_task(crontab(hour="2", minute="30"))
def native_brain_finetune():
    """Owner approval 2026-11-20: fine-tune a small local model overnight from the central brain, on this PC only."""
    return _run_daily("brain-finetune")


@db_periodic_task(crontab(minute="15,45"))
def native_brain_promote():
    """After the nightly run: the new model answers ALFRED's chats only if it scores at least as well (owner 2026-12-13)."""
    from alfred_ai.services.ollama_keeper import brain_training_running, clear_stopped_examples, promote_brain
    clear_stopped_examples()
    return "training" if brain_training_running() else promote_brain()


@db_periodic_task(crontab(minute="*/2"))
def native_ollama_keeper():
    """Ollama stopped on the owner PC on 2026-11-20 and local answers failed until it was started again."""
    from alfred_ai.services.ollama_keeper import ensure_running
    from alfred_ai.services.ollama_keeper import warm_reading_model
    from alfred_ai.services.local_models import refresh
    refresh()  # warm the model the app answers with now
    state = ensure_running()
    if state == "started":
        logger.warning("Local Ollama was not answering; started it again.")
    elif state == "not_answering":
        logger.warning("A program holds the local model port but does not answer as the model engine.")
    elif state == "running":
        from alfred_ai.services.ollama_keeper import brain_training_running, free_card_for_training, smart_warm
        try:
            if brain_training_running():
                return state, free_card_for_training()  # no warming while the nightly training uses the card
            from alfred_ai.services.local_models import replace_missing
            if replaced := replace_missing():
                logger.warning("The chosen chat model is not on this PC; %s answers instead.", replaced)
            reader, warmed = warm_reading_model(), smart_warm()
            if warmed:
                logger.info("Chat model warmed: %s", warmed)  # SPEED2-007: shows the wake and start-hour warms live
            return state, reader, warmed
        except Exception as exc:  # a busy or slow Ollama is retried two minutes later
            logger.info("Local models not warmed: %s", type(exc).__name__)
    return state


@db_periodic_task(crontab(minute="*"))
def native_scheduler_heartbeat():
    cache.set("native:scheduler-heartbeat", {
        "time": timezone.now().timestamp(), "instance": os.environ.get("ALFRED_NATIVE_INSTANCE"),
    }, timeout=180)


@db_task(retries=2, retry_delay=1)
def native_runtime_probe(probe_id, fail_once=False, hold_seconds=0):
    """A harmless queue/retry diagnostic, also used by the verification script."""
    key = f"native:probe:{probe_id}"
    cache.add(key, 0, timeout=300)
    attempts = cache.incr(key)
    if hold_seconds:
        # Bounded pause lets the isolated recovery drill kill an executing job.
        time.sleep(min(max(float(hold_seconds), 0), 30))
    if fail_once and attempts == 1:
        raise RuntimeError("Intentional transient failure for the native retry diagnostic")
    return {"probe_id": probe_id, "attempts": attempts, "worker_pid": os.getpid()}


@db_periodic_task(crontab(minute="*/20"))
def native_document_retry():
    return retry_low_confidence_statement_uploads(batch_size=3)


@db_periodic_task(crontab(minute="0", hour="*/6"))
def native_intelligence_refresh():
    return _run_daily("intelligence-refresh")


@db_periodic_task(crontab(minute="0", hour="2,18"))  # UTC like the others: 23:30 and 07:30 in India (was 05:00 and 13:00)
def native_fund_value_refresh():
    # AMFI publishes the day's NAVs late in the evening; the morning run catches a late file.
    return _run_daily("fund-values")


@db_periodic_task(crontab(minute="45", hour="*/4"))
def native_crypto_value_refresh():
    # One CoinGecko request for every held coin; the public API needs no key at this rate.
    return _run_daily("crypto-values")


@db_periodic_task(crontab(minute="*"))
def native_private_memory_sync():
    from django.core.management import call_command
    call_command('sync_private_memory', seconds=2, verbosity=0)
    call_command('checkpoint_knowledge_hub', seconds=2, verbosity=0)


def _budget_publication_check():
    # Daily, notice-only: reads which Budget the official site lists; never changes tax rules.
    from apps.integrations.services import verified_intelligence
    return verified_intelligence.budget_publication_check().payload


def _private_memory_cleanup():
    from django.core.management import call_command
    call_command('prune_private_memory', verbosity=0)


def _task_bots():
    # Proposals only; nothing changes until the owner confirms in the app (AI-17).
    from apps.ml_engine.services.task_bots import run_scheduled
    return run_scheduled()


def _research_desk():
    # Suggestions only; the owner accepts or rejects each one, and nothing is ever bought or sold.
    from apps.investments.services.research_desk import run_scheduled
    return run_scheduled()


def _retrieval_quality():
    from django.conf import settings
    from apps.ml_engine.services.retrieval_quality import weekly_check, weekly_due
    # Daily slot, weekly work: catch-up still runs it when the PC was off on the day.
    return weekly_check() if settings.ALFRED_WEEKLY_QUALITY_CHECK and weekly_due() else {"status": "not_due"}


def _cloud_backup():
    from alfred_ai.services.auto_backup import run
    return run()


def _brain_finetune():
    # Starts the trainer in its own process; Home reads how that run ended from the trainer's status file.
    from alfred_ai.services.ollama_keeper import start_brain_finetune
    return {"status": start_brain_finetune()}


def _priced(result):
    # Every price missing usually means the source did not answer: not a success, so catch-up asks again.
    return {**result, "status": "no_fresh_price"} if result["checked"] and result["without_fresh_price"] == result["checked"] else result


def _fund_values():
    from apps.investments.services.fund_prices import refresh_fund_values
    from apps.investments.services.portfolio_intelligence import WATCHLIST_HISTORY_DAYS, portfolio_intelligence_service
    result = _priced(refresh_fund_values())
    if result.get("status") == "no_fresh_price" and cache.get(f"investments:amfi:history:{WATCHLIST_HISTORY_DAYS}:v4"):
        return result  # no new day in it: the kept file (about 50 MB) still serves
    portfolio_intelligence_service.download_amfi_history_report(days=WATCHLIST_HISTORY_DAYS, background=True)  # a failure is kept as evidence
    return result


def _crypto_values():
    from apps.investments.services.crypto_prices import refresh_crypto_values
    return _priced(refresh_crypto_values())


DAILY_JOBS = {  # catch-up takes them in this order: the quick price jobs do not wait for a long backup or training
    "fund-values": _fund_values,
    "crypto-values": _crypto_values,
    "intelligence-refresh": lambda: refresh_verified_external_intelligence(batch_size=75),
    "brain-finetune": _brain_finetune,
    "cloud-backup": _cloud_backup,
    "budget-publication-check": _budget_publication_check,
    "intelligence-cleanup": lambda: cleanup_verified_external_intelligence(retention_days=90),
    "private-memory-cleanup": _private_memory_cleanup,
    "nightly-training": lambda: run_global_training_cycle(),
    "task-bots": _task_bots,
    "research-desk": _research_desk,
    "retrieval-quality": _retrieval_quality,
}
MISSED_AFTER = 25 * 3600  # A daily job with no success for this long missed its slot, usually because the PC was off.
RETRY_AFTER = 3600
NOT_DONE = {"not_set_up", "monthly_limit", "off", "python_missing", "base_model_missing", "converter_missing", "no_such_user",
            "too_few_examples", "ollama_address_refused", "no_fresh_price", "trainer_missing"}  # the job ran but did nothing: never a success, and Home says why


def _run_daily(name):
    """Run one daily job at a time and record when it last succeeded, or why it last did not (audit 2026-12-22: a backup
    that saved nothing was shown as active)."""
    lock = f"native:daily:{name}:running"
    # Held as long as the worker that took it lives, however long the job is; a crashed worker's lock is taken over.
    if not take_job(lock, 24 * 3600):
        return {"status": "busy"}
    try:
        # timeout=None keeps these across restarts; if the cache evicts one, the job just runs again.
        cache.set(f"native:daily:{name}:attempt", time.time(), timeout=None)
        try:
            result = DAILY_JOBS[name]()
        except Exception:
            cache.set(f"native:daily:{name}:problem", "failed", timeout=None)
            raise
        status = result.get("status") if isinstance(result, dict) else None
        if status == "no_fresh_price":
            cache.set(f"native:daily:{name}:tries", (cache.get(f"native:daily:{name}:tries") or 0) + 1, timeout=None)
        elif status != "busy":
            cache.delete(f"native:daily:{name}:tries")
        if status in NOT_DONE:
            cache.set(f"native:daily:{name}:problem", status, timeout=None)
        elif status != "busy":  # the same work already running elsewhere (Back up now) decides nothing here
            cache.set(f"native:daily:{name}:success", time.time(), timeout=None)
            cache.delete(f"native:daily:{name}:problem")
        return result
    finally:
        cache.delete(lock)


@db_periodic_task(crontab(minute="15", hour="20"))  # about 01:45 in India; catch-up covers nights the PC was off
def native_cloud_backup():
    return _run_daily("cloud-backup")


@db_periodic_task(crontab(minute="45", hour="1"))
def native_budget_publication_check():
    return _run_daily("budget-publication-check")


@db_periodic_task(crontab(minute="15", hour="2"))
def native_intelligence_cleanup():
    return _run_daily("intelligence-cleanup")


@db_periodic_task(crontab(minute="0", hour="3"))
def native_private_memory_cleanup():
    return _run_daily("private-memory-cleanup")


@db_periodic_task(crontab(minute="0", hour="3"))
def native_nightly_training():
    return _run_daily("nightly-training")


@db_periodic_task(crontab(minute="*/15"))
def native_daily_catch_up():
    """Run daily jobs whose scheduled time passed while ALFRED was not running."""
    now, ran = time.time(), []
    for name in DAILY_JOBS:
        success = cache.get(f"native:daily:{name}:success") or 0
        attempt = cache.get(f"native:daily:{name}:attempt") or 0
        # No price again: 1, 2, 4, 8, 16 hours, then a day; a fund that is no longer priced would otherwise be asked for ever.
        wait = min(RETRY_AFTER * 2 ** max((cache.get(f"native:daily:{name}:tries") or 0) - 1, 0), 24 * 3600)
        if now - success < MISSED_AFTER or now - attempt < wait:
            continue
        try:
            if _run_daily(name) != {"status": "busy"}:
                ran.append(name)
        except Exception as error:  # One failing job must not stop the others; it is retried after RETRY_AFTER.
            logger.warning("Daily job %s failed during catch-up (%s)", name, type(error).__name__)
    return {"status": "completed", "processed": len(ran)}


@db_periodic_task(crontab(minute="0", hour="13"))  # after Indian markets close (UTC)
def native_research_desk():
    return _run_daily("research-desk")


@db_periodic_task(crontab(minute="30", hour="4"))
def native_retrieval_quality():
    return _run_daily("retrieval-quality")


@db_periodic_task(crontab(minute="*/5"))
def native_research_debate():
    """The local AI debates new research calls in the background, a few minutes at a time (owner request 2026-11-18)."""
    from apps.investments.services.research_debate import debate_due
    return debate_due()


@db_periodic_task(crontab(minute="30"))  # every hour; see task_bots.NETWORK_BOTS for what stays daily
def native_task_bots():
    return _run_daily("task-bots")


@db_periodic_task(crontab(minute="*/30"))
def native_google_sync():
    """Phone sync to Google Calendar and Tasks for owners who connected it (owner decision 2026-11-18)."""
    from alfred_ai.services.google_sync import sync_everyone
    try:
        sync_everyone()
    except Exception:  # never let one bad run stop the scheduler; each owner's error is kept for Settings
        logging.getLogger(__name__).warning("Google phone sync run failed.", exc_info=True)
