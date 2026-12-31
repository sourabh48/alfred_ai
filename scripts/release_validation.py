"""Adapters for existing ALFRED test runners; child environments contain no operator secrets."""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import time
import uuid

from scripts import release_gate as release

# This is the established M15 combined scope, plus the release engine's own tests.
BACKEND = tuple("tests." + name for name in (
    "test_l3_assist", "test_l3_card_rewards", "test_l3_care", "test_l3_career", "test_l3_city_warnings", "test_l3_commute", "test_l3_electricity", "test_l3_family_calendar", "test_l3_food", "test_l3_frame", "test_l3_insurance", "test_l3_know", "test_l3_law", "test_l3_leave", "test_l3_life", "test_l3_outages", "test_l3_publish", "test_l3_rights", "test_l3_shared_debts", "test_l3_shopping", "test_l3_tax_filing", "test_l3_weekly",
    "test_home_lists", "test_tls_roots", "test_design", "test_decisions", "test_wall_display", "test_sentences", "test_restart", "test_five_years", "test_broken_files", "test_page_speed", "test_voice_notes", "test_kitchen", "test_bills", "test_household", "test_household_items", "test_record_check", "test_deposits_and_advance_tax", "test_alfred_mcp", "test_api_session_security", "test_assistant_actions", "test_assistant_tools", "test_career_assistant", "test_career_history_review", "test_auth_pages", "test_bank_statement_grounding", "test_balance_roll_forward", "test_bike_document_parser",
    "test_budget_money", "test_budget_money_migration", "test_savings_goals", "test_goal_required_return", "test_canonical_evidence", "test_canonical_grounding", "test_closure_citations",
    "test_career_api_errors", "test_career_job_http", "test_career_location_acceptance", "test_career_matching_acceptance", "test_career_recruiter_and_evidence", "test_career_discovery_acceptance", "test_career_interview_prep", "test_career_applications",
    "test_career_resume_upload", "test_career_money", "test_conversation_history", "test_local_chat_stream", "test_data_sources", "test_local_diagnostics", "test_document_center_and_statement_import",
    "test_document_corpus", "test_document_extraction", "test_document_full_context", "test_document_grounding_acceptance", "test_document_knowledge", "test_document_questions", "test_document_retry_integrity",
    "test_document_review_and_retry", "test_expense_corrections", "test_expense_export", "test_expense_money_identity", "test_expense_money_runtime", "test_experimental_retirement",
    "test_family_account_links", "test_family_api_errors", "test_family_consent_migration",
    "test_family_invitation_atomic", "test_family_invitation_throttling", "test_file_uploader_persistence",
    "test_financial_baseline_alignment", "test_income_basis", "test_salary_evidence", "test_scanned_statements", "test_functional_defects_20261101", "test_model_loading_safety", "test_safe_cache", "test_career_income_signals", "test_global_abuse_limits", "test_hybrid_intelligence", "test_connected_accounts",
    "test_inr_currency_tokens", "test_intelligence_currency", "test_intelligence_ui", "test_investment_and_relationship_advisory",
    "test_investment_evidence", "test_investment_evidence_migration", "test_investment_grounding", "test_financial_source_selection",
    "test_investment_money", "test_investment_review", "test_investment_import_acceptance", "test_investment_layout_acceptance", "test_investment_market_acceptance", "test_yahoo_market_acceptance", "test_loan_diagnostics", "test_loan_evidence", "test_loan_evidence_migration", "test_loan_grounding", "test_loan_payment_sources", "test_loan_foreclosure_money",
    "test_loan_lifecycle_and_reports", "test_loan_import_review", "test_loan_money_field", "test_loan_money_runtime",
    "test_loan_related_money_runtime", "test_loan_transfer", "test_loan_posting", "test_this_pc_only", "test_loan_verification", "test_loan_verification_api",
    "test_project_execution", "test_memory_checkpoint", "test_memory_cloud", "test_memory_learning", "test_knowledge_hub", "test_memory_privacy", "test_memory_platform",
    "test_memory_reasoning", "test_gemini_development", "test_investment_review_alerts", "test_investment_value_alerts", "test_research_journal", "test_research_packet", "test_research_searches", "test_research_desk", "test_share_measures", "test_yearly_return", "test_net_worth_history", "test_investment_audit_regressions", "test_affordability_answer", "test_instant_answers", "test_answer_trace", "test_corrections", "test_money_alerts", "test_action_cards", "test_receipt_cards", "test_pocket_documents", "test_pdf_reader", "test_trip_mode", "test_proof_scorecard", "test_phone_voice", "test_travel_photos", "test_online_services", "test_travel_google_maps", "test_offline_maps", "test_social_login", "test_google_sync", "test_fund_prices", "test_crypto_prices", "test_beginner_guide", "test_design_system", "test_navigation", "test_money_format", "test_debt_strategies", "test_foreclosure_planner", "test_loan_scenarios", "test_financial_profile", "test_loan_contract_terms", "test_credit_cards", "test_loan_dummy_lenders", "test_local_models", "test_data_boundary", "test_briefing", "test_cross_research", "test_research_evidence", "test_research_pages", "test_research_runs", "test_research_benchmarks", "test_research_own_search", "test_model_test_set", "test_chat_reminders", "test_everyday", "test_document_meaning", "test_standing_questions", "test_noticed_facts", "test_assistant_rules", "test_image_questions", "test_whatsapp_import", "test_web_push", "test_local_tls", "test_alfred_link", "test_ai_speed", "test_ai_lane", "test_decide", "test_mobile_devices", "test_mobile_chat", "test_google_library", "test_mailbox", "test_whatsapp_bot", "test_local_translation", "test_update_check", "test_daily_digest", "test_mcp_client", "test_investment_dummy_brokers", "test_exchange_rates", "test_loan_prepayment", "test_serving_readiness", "test_speech", "test_speech_models", "test_trip_videos", "test_investment_currency", "test_loan_currency", "test_banking_currency", "test_income_currency", "test_budget_currency", "test_mobility_currency", "test_native_daily_catch_up", "test_memory_evaluation", "test_memory_sync", "test_memory_sync_runtime", "test_memory_r2", "test_cloud_backup", "test_native_launcher", "test_windows_startup", "test_retrieval_quality", "test_ollama_keeper", "test_travel_understanding", "test_brain", "test_travel_answers", "test_brain_finetune", "test_brain_practice", "test_step_check", "test_smart_actions", "test_home_control",
    "test_mobility_money", "test_native_observation", "test_native_runtime", "test_native_probe_runner", "test_native_tray", "test_operational_hardening",
    "test_password_security", "test_persistent_memory", "test_profile_money_boundary",
    "test_private_storage", "test_source_storage", "test_private_media_profiles", "test_local_config", "test_time_zone_boundaries",
    "test_remaining_public_http",
    "test_retention_release_boundary", "test_statement_columns", "test_statement_evidence", "test_statement_review", "test_statement_metadata_security", "test_statement_evidence_migration", "test_token_rotation",
    "test_travel_http", "test_travel_world", "test_travel_smarter", "test_travel_sachet", "test_travel_tolls", "test_travel_skyscanner_link", "test_travel_retention", "test_travel_google_keep", "test_travel_short_keep", "test_travel_refresh", "test_travel_candidate_pool", "test_travel_multistop", "test_travel_itinerary_editor", "test_travel_documents", "test_travel_packing", "test_travel_reminders", "test_travel_pdf_export", "test_travel_gpx_export", "test_travel_ics_export", "test_travel_export_integration", "test_travel_affordability", "test_travel_affordability_ui", "test_travel_savings", "test_travel_financial_reconciliation", "test_travel_end_to_end", "test_travel_security", "test_travel_restrictions", "test_travel_route_choices", "test_travel_route_optimiser", "test_trip_tools", "test_upload_limits", "test_upload_privacy_retention", "test_user_data_reset", "test_user_data_reset_complete", "test_every_page_is_owner_only", "test_user_money",
    "test_local_stack_ops", "test_production_readiness_contracts",
    "test_release_gate", "test_release_validation", "test_release_recovery", "test_private_recovery_verifier",
    "test_release_promotion", "test_release_acceptance", "test_browser_regression_runner", "test_browser_test_runner", "test_browser_test_plan", "test_live_ui_contracts", "test_windows_build_provenance",
    # Added 2026-11-13: these files existed but were never in CI. Files that need a live Ollama,
    # a signing tool or a browser stay outside this list (see BACKEND_NOT_IN_CI).
    "test_advisory_evidence_freshness", "test_ai_emotion_api", "test_application_smoke", "test_audit_project", "test_behavioral_linkage", "test_bike_profile_and_invoice_review",
    "test_budget_acceptance", "test_calculation_risk_snapshot", "test_career_adaptive_intelligence", "test_career_application_kit", "test_career_bullet_rewrite", "test_career_evaluation", "test_career_tools", "test_career_job_sources",
    "test_career_interview_notes", "test_career_ops_parity", "test_career_layout_pilot", "test_career_outcome_workflow", "test_career_projection_confidence", "test_career_projection_simulation", "test_career_salary_evidence",
    "test_career_send", "test_career_mail", "test_backup_key", "test_auto_backup", "test_cashflow_forecast_acceptance", "test_celery_startup", "test_chatgpt_imports", "test_credit_score_drop_migration", "test_development_council",
    "test_document_layouts", "test_durable_queue", "test_expense_chart_granularity", "test_expense_money_migration", "test_expense_money_rehearsal", "test_expense_timeline_window",
    "test_financial_health_acceptance", "test_financial_relationships", "test_financial_scenario_reconciliation", "test_fund_look_through", "test_investment_projection", "test_large_data_materialization",
    "test_live_data_version", "test_loan_balance_basis", "test_loan_money_migration", "test_loan_money_retention", "test_local_ai_limits", "test_local_thinking", "test_ml_readiness",
    "test_ml_role_routing", "test_ml_training_orchestrator", "test_mobility_endpoint_contracts", "test_mobility_record_acceptance", "test_mobility_vehicle_dashboard", "test_model_registry_recovery",
    "test_net_worth_overdraft", "test_observation_supervisor", "test_parser_adaptive_learning", "test_pdf_recovery", "test_platform_hardening", "test_project_details_career_outcomes",
    "test_project_details_live", "test_related_loan_money_migration", "test_relationship_alignment_coverage", "test_remaining_task_closures", "test_risk_evidence_coverage", "test_service_import_receipts",
    "test_statement_layouts", "test_statement_upload_cleanup", "test_tax_policy", "test_capital_gains","test_travel_continuation", "test_travel_discovery_acceptance", "test_travel_media_acceptance",
    "test_travel_places_acceptance", "test_travel_planner", "test_travel_providers", "test_untrusted_link_rendering",
    "test_user_data_acceptance", "test_user_profile_api", "test_vehicle_accounting", "test_windows_setup", "test_windows_signing_rules",
    # Added 2026-12-31: the complete audit.
    "test_audit_ai_actions", "test_audit_ai_answer_checks", "test_audit_ai_damaged_memory", "test_audit_ai_estimated_income", "test_audit_ai_evidence_refresh", "test_audit_ai_finance_chat", "test_audit_ai_honest_pages",
    "test_audit_ai_memory_reading", "test_audit_ai_model_callers", "test_audit_ai_models", "test_audit_ai_outages", "test_audit_ai_remote_chat", "test_audit_ai_sources", "test_audit_ai_training_data", "test_audit_ai_wake_word",
    "test_audit_life_career", "test_audit_life_salary", "test_audit_life_travel_budget", "test_audit_life_travel_plans", "test_audit_life_vehicles", "test_audit_money_flow", "test_audit_money_income", "test_audit_money_months",
    "test_audit_money_records", "test_audit_money_review", "test_audit_money_statements", "test_audit_money_transfer_pairs", "test_audit_release_archive", "test_audit_release_backup", "test_audit_release_copy_guide",
    "test_audit_release_health_score", "test_audit_release_home_sign_in", "test_audit_release_installer", "test_audit_release_native", "test_audit_release_phone_files", "test_audit_release_phones", "test_audit_release_review",
    "test_audit_release_shared_files", "test_audit_wealth_holdings", "test_audit_wealth_loans", "test_audit_wealth_planners", "test_audit_wealth_projections", "test_audit_wealth_research", "test_audit_wealth_review",
    "test_home_page", "test_ml_artifact_trust", "test_assistant_web_lookup", "test_task_bots", "test_usage_analytics", "test_telegram_bot", "test_skills", "test_agent_link", "test_static_versions"))

BACKEND_DURATIONS = Path(__file__).resolve().parents[1] / "tests" / "backend_durations.json"
# Test files this job cannot run without skips, and why. Every other tests/test_*.py file must be in BACKEND or
# run by the Chrome job (tests/test_release_validation.py checks this).
BACKEND_NOT_IN_CI = {
    "tests.test_answer_format_acceptance": "needs Chrome and a real local Ollama model (ALFRED_RUN_LOCAL_AI_ACCEPTANCE=true)",
    "tests.test_canonical_ollama": "needs a real local Ollama model (ALFRED_RUN_OLLAMA_GROUNDING=true)",
    "tests.test_document_questions_ollama": "needs a real local Ollama model (ALFRED_RUN_DOCUMENT_QUESTIONS=true)",
    "tests.test_local_conversation_acceptance": "needs a real local Ollama model (ALFRED_RUN_LOCAL_AI_ACCEPTANCE=true)",
    "tests.test_local_stream_acceptance": "needs a real local Ollama model (ALFRED_RUN_LOCAL_AI_ACCEPTANCE=true)",
    "tests.test_memory_evaluation_ollama": "needs a real local Ollama model (ALFRED_RUN_OLLAMA_GROUNDING=true)",
    "tests.test_ml_artifact_symlink": "skips when the Windows account may not create file symlinks",
    "tests.test_retrieval_quality_ollama": "needs a real local Ollama model (ALFRED_RUN_OLLAMA_GROUNDING=true)",
    "tests.test_windows_signing": "real signatures: needs ALFRED_SIGNING_E2E=1, signtool and Inno Setup",
}


def backend_shard(index, count):
    """Deterministic measured split of BACKEND; a module without a recorded duration fails closed."""
    from scripts.browser_test_plan import plan_tests
    durations = json.loads(BACKEND_DURATIONS.read_text(encoding="utf-8"))
    return plan_tests(BACKEND, durations, count, max_count=4)["shards"][index]


def aggregate_backend(manifests, count, candidate):
    """Every shard passed on the exact candidate and the shards cover BACKEND exactly once."""
    indexes, executed = set(), []
    for manifest in manifests:
        backend = manifest["gates"]["backend"]
        evidence = backend["evidence"]
        index = evidence.get("shard_index")
        if (manifest.get("candidate_sha") != candidate or backend["status"] != "PASS"
                or evidence.get("shard_count") != count or type(index) is not int or index in indexes
                or evidence.get("labels") != backend_shard(index, count) or not evidence.get("tests")):
            raise ValueError("backend_shard_evidence_mismatch")
        indexes.add(index)
        executed += evidence["labels"]
    if len(manifests) != count or sorted(executed) != sorted(BACKEND):
        raise ValueError("backend_shards_incomplete")
    return {"shards": count, "labels": len(executed), "candidate_sha": candidate}


SECRET = re.compile(rb"sk-(?:proj-|svcacct-|ant-api[0-9]-)?[A-Za-z0-9_-]{30,}|"
                    rb"github_pat_[A-Za-z0-9_]{35,}|gh[pousr]_[A-Za-z0-9]{30,}|"
                    rb"AKIA[0-9A-Z]{16}|AIza[0-9A-Za-z_-]{35}|"
                    rb"-----BEGIN (?:RSA |EC |OPENSSH )?PRIVATE KEY-----|"
                    rb"['\"]?(?:SECRET_KEY|AWS_SECRET_ACCESS_KEY|OPENAI_API_KEY|api_key|password|"
                    rb"access_token|refresh_token|client_secret|secret_key|token)['\"]?"
                    rb"\s*[:=]\s*['\"][A-Za-z0-9_+/=-]{24,}['\"]", re.IGNORECASE)
PRIVATE = re.compile(r"(?i)(^|/)(?:\.env(?:\..+)?|native\.env|local\.env|"
                     r"[^/]+\.(?:sqlite3?|db|key|pem|p12|pfx|wal|shm|zip|7z|enc)|"
                     r"media|uploads|statement_uploads|career_resumes|credit_reports|"
                     r"backups|restored-runtime|embeddings_store|private-memory-v2)(?:/|$)")
PUBLIC_TEST_IDENTIFIERS = {
    # AWS documentation example and a mocked OpenAI key, reviewed at the M15 baseline (the OpenAI one stays for history scans).
    ("tests/memory_s3_fixture.py", "1a5d44a2dca19669d72edf4c4f1c27c4c1ca4b4408fbb17f6ce4ad452d78ddb3"),
    ("tests/memory_s3_fixture.py", "099ffd0e4ccd9ca5a43a7ff4255d0ce24231fa1776f934dd60361dfa0499c431"),
    ("tests/test_memory_reasoning.py", "3de18efc58026cb49080132b1b2c2a55776401162062b9d6c060951ddb93e626"),
    # Made-up Cloudflare R2 token secrets for the SYNC-02 signed-wire fixture, never a real account.
    ("tests/test_memory_r2.py", "fb1557fb0173a09921c2df23cc2fbbe16e6110bdecf86fb67e841ec5396fd904"),
    ("tests/test_memory_r2.py", "831f8fbe360c7ead40a79216d19852cc11b2791397107e7dc3dac5791452baf8"),
    # Explicit synthetic signing keys in local generated-data drills, never runtime credentials.
    ("scripts/benchmark_local_cache.py", "5dbfc784c7dd91de820790aecc08e0a09248acf4aceb858175544c73b6e270b7"),
    ("scripts/rehearse_money_migrations.py", "8c55aea836191192e8d863229227c32585de62f669d245e5383490ed6d125431"),
    ("tests/test_global_abuse_limits.py", "c3e1e29fc822d0b9a3e12bb120c19b9aeccdc5ea47169a4f4ff6b123e3a6ec22"),
    # The made-up Google key "synthetic-google-key-9876" the dashboard key-entry browser test saves, 2026-11-14.
    ("tests/test_user_data_browser.py", "b75fcfd2204f98345c4d2cc1af4b255109d6e368d93e1a81bfc765ba919d22e4"),
    # Made-up per-person keys and a made-up Microsoft secret (GUID shape) in the key and sign-in tests, 2026-11-19.
    ("tests/test_online_services.py", "3b10a0c6ee8556890d87044b879bac760887e7b5413c6d7db76996b888513ed8"),
    ("tests/test_online_services.py", "3afa16d706581c127becfb57fed6514f48fa8652cf45aaa335e50b6c7baf2e57"),
    ("tests/test_social_login.py", "f83dcc7784d3fca6972cdfc50b1b0975ccc5b834900c5d6b398024f5cf1a70b1"),
    # The constant holding the setting name ALFRED_TELEGRAM_BOT_TOKEN (not a token) in 917eccb..7c7aa39; renamed TOKEN_ENV 2026-11-25.
    ("alfred_ai/services/telegram_bot.py", "9772d9174d132c8ef352cae3c5b534783c151ed72cac4388663f07b369a687b0"),
}
SOURCE_SCAN_BATCH_BYTES = 64 * 1024 * 1024
SOURCE_SCAN_TOTAL_BYTES = 128 * 1024 * 1024


def privacy(repo, manifest):
    """Inspect pinned blobs, including intermediate history, without printing content."""
    release.gate(manifest, "privacy", "NOT_RUN", "source_scan_pending")
    candidate, baseline = manifest["candidate_sha"], manifest["production_baseline_sha"]
    release.exact_commit(repo, candidate)
    release.exact_commit(repo, baseline)
    commits = release.git(repo, "rev-list", baseline + ".." + candidate).splitlines()
    if len(commits) > 1000:
        raise release.GateError("source_scan_object_budget")
    objects = {}
    sizes = {}
    total_bytes = 0
    findings = []
    paths = set()
    for commit in sorted(set(commits + [candidate])):
        for entry in release.git(repo, "ls-tree", "-r", "-l", "-z", commit).split("\0"):
            if not entry:
                continue
            fields, path = entry.split("\t", 1)
            mode, kind, oid, size = fields.split()
            paths.add(path)
            ref = hashlib.sha256(path.encode()).hexdigest()[:16]
            if (kind != "blob" or mode == "120000" or "\n" in path or "\r" in path
                    or (PRIVATE.search(path) and not path.endswith((".env.example", ".example.env")))):
                findings.append({"code": "private_or_unsafe_tracked_path", "path_reference": ref})
            elif int(size) > 16 * 1024 * 1024:
                findings.append({"code": "source_blob_exceeds_scan_budget", "path_reference": ref})
            else:
                if oid not in objects:
                    total_bytes += int(size)
                    sizes[oid] = int(size)
                objects.setdefault(oid, set()).add(path)
                if len(objects) > 10000 or total_bytes > SOURCE_SCAN_TOTAL_BYTES:
                    raise release.GateError("source_scan_object_budget")
    # Bound each captured response, including framing, while retaining all history.
    batches, batch, batch_bytes = [], [], 0
    for oid in sorted(objects):
        cost = len(f"{oid} blob {sizes[oid]}\n".encode()) + sizes[oid] + 1
        if cost > SOURCE_SCAN_BATCH_BYTES:
            raise release.GateError("source_scan_object_budget")
        if batch and batch_bytes + cost > SOURCE_SCAN_BATCH_BYTES:
            batches.append(batch)
            batch, batch_bytes = [], 0
        batch.append(oid)
        batch_bytes += cost
    if batch:
        batches.append(batch)
    reviewed = 0
    deadline = time.monotonic() + 120
    for batch in batches:
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise release.GateError("source_blob_scan_failed")
        try:
            result = subprocess.run(["git", "-C", str(repo), "cat-file", "--batch"],
                                    input="".join(oid + "\n" for oid in batch).encode(),
                                    capture_output=True, timeout=remaining)
        except (OSError, subprocess.TimeoutExpired):
            raise release.GateError("source_blob_scan_failed") from None
        if result.returncode:
            raise release.GateError("source_blob_scan_failed")
        if len(result.stdout) > SOURCE_SCAN_BATCH_BYTES:
            raise release.GateError("source_blob_identity_mismatch")
        position = 0
        for oid in batch:
            if time.monotonic() >= deadline:
                raise release.GateError("source_blob_scan_failed")
            names = objects[oid]
            end = result.stdout.find(b"\n", position)
            header = result.stdout[position:end].split() if end >= 0 else []
            if header != [oid.encode(), b"blob", str(sizes[oid]).encode()]:
                raise release.GateError("source_blob_identity_mismatch")
            stop = end + 1 + sizes[oid]
            if stop >= len(result.stdout) or result.stdout[stop:stop + 1] != b"\n":
                raise release.GateError("source_blob_identity_mismatch")
            content = result.stdout[end + 1:stop]
            position = stop + 1
            for match in SECRET.finditer(content):
                value = match.group()
                known_fixture = (len(names) == 1 and (next(iter(names)), hashlib.sha256(value).hexdigest())
                                 in PUBLIC_TEST_IDENTIFIERS)
                known_rehearsal = (names == {"scripts/rehearse_money_migrations.py"}
                                   and b"disposable-rehearsal-key-only" in value
                                   and b"Django DB is not disposable" in content)
                if known_fixture or known_rehearsal:
                    reviewed += 1
                else:
                    findings.append({"code": "credential_pattern", "blob_reference": oid[:16]})
        if position != len(result.stdout):
            raise release.GateError("source_blob_identity_mismatch")
        del result
    if time.monotonic() >= deadline:
        raise release.GateError("source_blob_scan_failed")
    release.gate(manifest, "privacy", "FAIL" if findings else "PASS",
                 "source_privacy_findings" if findings else "pinned_source_privacy_verified",
                 paths=len(paths), blobs=len(objects), history_commits=len(commits),
                 reviewed_synthetic_identifiers=reviewed, findings=findings,
                 scanned_bytes=total_bytes, batches=len(batches))
    source = manifest["gates"]["source"].get("evidence", {})
    source["changed_paths"] = ["redacted-path-" + hashlib.sha256(path.encode()).hexdigest()[:16]
                               if PRIVATE.search(path) else path for path in source.get("changed_paths", [])]
    return manifest["gates"]["privacy"]


def environment(sandbox):
    sandbox = Path(sandbox).resolve()
    sandbox.mkdir(parents=True, exist_ok=False)
    allowed = {"PATH", "PATHEXT", "SYSTEMROOT", "WINDIR", "COMSPEC", "TEMP", "TMP", "USERPROFILE",
               "LOCALAPPDATA", "APPDATA", "PROGRAMFILES", "PROGRAMFILES(X86)", "PROGRAMDATA",
               "NUMBER_OF_PROCESSORS", "PROCESSOR_ARCHITECTURE", "HOME", "LANG", "LC_ALL",
               "CHROME_BINARY", "CHROMEDRIVER", "GITHUB_ACTIONS", "GITHUB_WORKFLOW", "GITHUB_RUN_ID",
               "GITHUB_REPOSITORY", "GITHUB_SHA", "GITHUB_EVENT_NAME", "GITHUB_REF", "GITHUB_HEAD_REF",
               "GITHUB_REF_NAME"}
    env = {key: value for key, value in os.environ.items() if key.upper() in allowed}
    env.update(ALFRED_LOCAL_RUNTIME="true", ALFRED_AUTO_TRAIN_ON_STARTUP="false",
               ALFRED_DATA_DIR=str(sandbox), ALFRED_LOCAL_ENV_FILE=str(sandbox / "absent.env"),
               ALFRED_MEDIA_ROOT=str(sandbox / "media"),
               ALFRED_REGISTRY_PATH=str(sandbox / "registry"),
               ALFRED_MEMORY_CLOUD_AUTHORIZED="false", ALFRED_MEMORY_SYNC_PROVIDER="",
               ALFRED_MEMORY_SYNC_MOCK_DIR="",
               ALFRED_RUN_BROWSER_TESTS="false", DJANGO_SECRET_KEY=uuid.uuid4().hex,
               DATABASE_URL="sqlite:///" + (sandbox / "db.sqlite3").as_posix(),
               CACHE_BACKEND="django.core.cache.backends.locmem.LocMemCache", CACHE_LOCATION="release-synthetic",
               PYTHONIOENCODING="utf-8", PYTHONDONTWRITEBYTECODE="1")
    return env


def safe_log(text):
    """Retain test identifiers/counts, never raw tracebacks, payloads or exception messages."""
    lines = []
    for line in text.splitlines():
        failure = re.fullmatch(r"(FAIL|ERROR): ([A-Za-z_][A-Za-z0-9_.]*) "
                               r"\(([A-Za-z_][A-Za-z0-9_.]*)\)(?: .*)?", line.strip())
        if failure:
            # Subtest parameters can contain document text; retain identifiers only.
            lines.append(f"{failure[1]}: {failure[2]} ({failure[3]})")
        elif re.fullmatch(r"(?:Ran \d+ tests? in [\d.]+s|OK(?: \(skipped=\d+\))?|"
                        r"FAILED \([\w=, ]+\)|[.sEFx!]+|Found \d+ test\(s\)\.)", line.strip()):
            lines.append(line.strip())
        elif re.match(r"PASS [a-zA-Z0-9_]+:", line):
            lines.append(line.split(":", 1)[0])
        elif line.strip() == 'Slowest test durations' or re.fullmatch(
                r"[0-9]+\.[0-9]{3}s\s+[A-Za-z_][A-Za-z0-9_]* "
                r"\((?:tests|apps)\.[A-Za-z_][A-Za-z0-9_.]*\)", line.strip()):
            lines.append(line.strip())
    return "\n".join(lines) + "\nOther output omitted to protect diagnostic privacy.\n"


def run(repo, command, env, output, name, timeout):
    try:
        process = subprocess.run(command, cwd=repo, env=env, capture_output=True,
                                 text=True, encoding="utf-8", errors="replace", timeout=timeout)
    except subprocess.TimeoutExpired as cut:
        result = {"status": "FAIL", "code": "suite_timeout", "tests": 0, "skips": 0}
        text = "\n".join(part.decode("utf-8", "replace") if isinstance(part, bytes) else part or "" for part in (cut.stdout, cut.stderr))
    else:
        text = process.stdout + "\n" + process.stderr
        counts = re.findall(r"Ran (\d+) tests? in", text)
        skips = re.findall(r"skipped=(\d+)", text)
        result = {"status": "PASS" if process.returncode == 0 else "FAIL", "code": "suite_exit",
                  "exit": process.returncode, "tests": int(counts[-1]) if counts else 0,
                  "skips": int(skips[-1]) if skips else 0}
    path = Path(output) / (name + ".log")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(safe_log(text), encoding="utf-8")
    result.update(log=path.name, log_sha256=release.sha256(path))
    return result


def validate(repo, manifest, output, profile, labels=(), with_ollama=False, bundle=None, package_manifest=None, shard=None):
    repo, output = Path(repo).resolve(), Path(output).resolve()
    release.source_checks(repo, manifest)
    privacy(repo, manifest)
    if decision_failed(manifest):
        return
    run_id = uuid.uuid4().hex[:12]
    manifest.setdefault("validation_history", []).append({"run": run_id, "profile": profile,
        "previous": {name: manifest["gates"][name] for name in ("configuration", "backend", "browser", "native", "ollama", "packaged")}})
    env = environment(output / ("synthetic-" + uuid.uuid4().hex))
    configuration = []
    for index, args in enumerate((("check",), ("makemigrations", "--check", "--dry-run"))):
        configuration.append(run(repo, [sys.executable, "manage.py", *args], env, output,
                                 "configuration-" + run_id + "-" + str(index), 120))
    release.gate(manifest, "configuration", "PASS" if all(r["status"] == "PASS" for r in configuration) else "FAIL",
                 "isolated_configuration_checks", results=configuration, cloud_enabled=False, paid_openai_enabled=False)
    if manifest["gates"]["configuration"]["status"] != "PASS":
        return
    if profile in ("targeted", "backend", "full"):
        selected = tuple(labels) if profile == "targeted" else BACKEND
        if shard and profile == "backend":
            selected = tuple(backend_shard(*shard))
        if not selected or any(not re.fullmatch(r"(?:tests|apps)\.[A-Za-z0-9_.]+", label) for label in selected):
            raise release.GateError("invalid_targeted_test_labels")
        # The combined suite takes about 27-28 minutes on hosted Windows runners; 30 left no margin (two timeouts, Nov 2026).
        result = run(repo, [sys.executable, "manage.py", "test", *selected, "--noinput", "--durations", "20"], env, output, "backend-" + run_id, 2400)
        if result["status"] == "PASS" and (not result["tests"] or result["skips"]):
            result["status"] = "NOT_RUN"
            result["code"] = "tests_missing_or_skipped"
        if profile == "targeted":
            manifest.setdefault("targeted_runs", []).append(result)
            manifest["last_validation"] = {"profile": profile, "status": result["status"]}
        else:
            sharding = {"shard_index": shard[0], "shard_count": shard[1]} if shard and profile == "backend" else {}
            release.gate(manifest, "backend", result["status"], "combined_backend", **result_evidence(result),
                         labels=list(selected), **sharding)
        if result["status"] != "PASS":
            return
    if profile in ("browser", "full"):
        result = run(repo, [sys.executable, "scripts/run_browser_regressions.py", "--browser", "Chrome",
                           "--require-browser", "--artifact-dir", str(output / "browser"),
                           "--proof-label", "release"], env, output, "browser-" + run_id, 1800)
        if result["status"] == "PASS" and (not result["tests"] or result["skips"]):
            result["status"] = "NOT_RUN"
        release.gate(manifest, "browser", result["status"], "house_chrome_suite", **result_evidence(result))
        if result["status"] != "PASS":
            return
    if profile in ("native", "full"):
        args = [sys.executable, "scripts/verify_native_runtime.py", "--browser", "--port", "8140"]
        if with_ollama:
            args.append("--memory")
        native_path = repo / "artifacts/ops/native_huey_verification.json"
        previous = release.sha256(native_path) if native_path.is_file() else None
        result = run(repo, args, env, output, "native-" + run_id, 1800)
        # The house report provides per-check evidence; a zero exit alone is insufficient.
        native = {}
        if native_path.is_file():
            import json
            native = json.loads(native_path.read_text(encoding="utf-8"))
        passed = (result["status"] == "PASS" and native.get("passed") is True and bool(native.get("checks"))
                  and release.sha256(native_path) != previous)
        release.gate(manifest, "native", "PASS" if passed else "FAIL", "house_native_suite",
                     **result_evidence(result), checks=len(native.get("checks", {})),
                     report_sha256=release.sha256(native_path) if native_path.is_file() else None)
        manifest["native_run"] = native.get("run")
        if with_ollama:
            release.gate(manifest, "ollama", "PASS" if passed else "FAIL", "local_model_native_acceptance")
    if profile == "packaged":
        packaged(repo, manifest, output, env, bundle, package_manifest, with_ollama)
    # Tests must not silently change tracked source or advance the selected SHA.
    release.source_checks(repo, manifest)


def result_evidence(result):
    return {key: value for key, value in result.items() if key not in ("status", "code")}


def decision_failed(manifest):
    return any(manifest["gates"][name]["status"] == "FAIL" for name in ("source", "dependencies", "migrations", "privacy"))


def packaged(repo, manifest, output, env, bundle, package_manifest, with_ollama=False):
    import json
    if not bundle or not package_manifest:
        release.gate(manifest, "packaged", "NOT_RUN", "fresh_bundle_and_source_manifest_required")
        return
    from scripts.package_windows_release import inspect_bundle
    bundle, package_manifest = Path(bundle).resolve(), Path(package_manifest).resolve()
    receipt = json.loads(package_manifest.read_text(encoding="utf-8"))
    if receipt.get("source_commit") != manifest["candidate_sha"] or receipt.get("source_dirty") is not False:
        raise release.GateError("packaged_source_identity_mismatch")
    for name in ("ALFRED.exe", "ALFRED Launcher.exe"):
        if receipt.get("artifacts", {}).get(name, {}).get("sha256") != release.sha256(bundle / name):
            raise release.GateError("packaged_executable_hash_mismatch")
    files = inspect_bundle(bundle)
    report = Path(repo) / "artifacts/ops/native_exe_verification.json"
    previous = release.sha256(report) if report.is_file() else None
    args = [sys.executable, "scripts/verify_native_runtime.py", "--executable", str(bundle / "ALFRED.exe"),
            "--launcher", str(bundle / "ALFRED Launcher.exe"), "--browser", "--port", "8160"]
    if with_ollama:
        args.append("--memory")
    result = run(repo, args, env, output, "packaged-" + uuid.uuid4().hex[:12], 1800)
    record = json.loads(report.read_text()) if report.is_file() else {}
    passed = (result["status"] == "PASS" and record.get("passed") is True and bool(record.get("checks"))
              and release.sha256(report) != previous)
    release.gate(manifest, "packaged", "PASS" if passed else "FAIL", "house_packaged_native_and_chrome",
        **result_evidence(result), checks=len(record.get("checks", {})), inspected_files=len(files),
        source_manifest_sha256=release.sha256(package_manifest), scope="same_host_portable_package_only")
