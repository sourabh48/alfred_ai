# Architecture

How ALFRED is built: one Django application with templates and JavaScript, run by Waitress with Huey background jobs, SQLite storage and a local Ollama model. Sensitive data stays on this PC. Which capabilities are accepted is tracked in [PROJECT_STATUS](PROJECT_STATUS.md).

## Core Shape

ALFRED is a Django monolith with module-oriented apps and template-driven dashboards.

- UI pages are served from `alfred_ai/views.py` and `templates/`
- module APIs live inside each app under `views.py` and `urls.py`
- intelligence logic is mostly kept in `services/`
- user-facing scripts live in `static/js/`
- cross-module operational timestamps are generated through `alfred_ai/internal_clock.py`
- superuser-only operational state is centralized through `alfred_ai/project_details.py`
- cache-aware heavy-read materialization is centralized through `alfred_ai/services/materialized_cache.py`

## Main Domains

### Finance

- expenses
- budgets
- loans
- investments
- reports
- integrations for credit/tax/recommendations

Core money metrics are resolved through one canonical baseline service:

- implementation: `apps/expenses/services/financial_intelligence.py::resolve_canonical_financial_baseline`
- cache namespace: `financial-baseline`
- consumers include budget intelligence, loan metrics, risk, relationship, family growth, career timing, integrations/tax defaults, and the Alfred financial brain

The baseline keeps backward-compatible numeric fields while also returning `baseline_formulas`, `metric_states`, and `metric_provenance`.

Canonical formulas:

- `annual_income = monthly_income * 12`
- `fixed_obligations = rent_burden + recurring_emi_burden`
- `disposable_cash_flow = monthly_income - fixed_obligations`
- `savings_capacity = monthly_income - fixed_obligations - observed_average_monthly_variable_spend`
- `debt_burden_ratio = fixed_obligations / monthly_income * 100`
- `essential_monthly_outflow = fixed_obligations + observed_average_monthly_variable_spend`
- `liquid_runway_months = liquid_cash / essential_monthly_outflow`
- `net_worth = total_assets - total_liabilities`

Every canonical metric is tagged as `observed`, `user-reported`, `derived`, or `unavailable` so missing data is not silently treated as verified financial health. Money fields are stored as `DecimalField`; the resolver works in `Decimal` and rounds only the values it returns.

Flexible living spend is shared by the baseline and budget paths through
`cashflow_treatment.variable_spend_rows`. Housing already reserved in fixed
obligations is removed once per calendar month; excess rent still counts.
Transfers, investments, debt settlements and debits awaiting review remain
separate. Recorded cash outflow continues to include investments and debt
payments, so it intentionally differs from flexible living spend.

### Life Intelligence

- career
- behavioral
- relationship
- family
- risk

Career now includes:

- resume ingestion and parsing
- job-link parsing and fit scoring
- recruiter-mail and JD ingestion into the same fit pipeline
- public job parsing adapters for generic JSON-LD pages plus Greenhouse and Lever style openings
- compensation benchmark summaries when salary-bearing evidence exists
- market/news/openings enrichment through verified external intelligence

### Mobility

- `BikeProfile` currently acts as the generic saved vehicle profile model
- vehicle maintenance records are stored in service, document, issue, and condition tables
- travel plans, trip logs, and trip photos are kept separately from maintenance data

## Verified External Intelligence

`apps/integrations/models.py`

- `VerifiedExternalInsight` stores source-backed cached records
- records carry source URL, summary, checksum, freshness window, and status
- stale records are downgraded and old failed/inactive records are cleaned up
- circuit-breaker state is kept in the cache layer so repeated source failures do not keep hammering the same upstream dependency

Current consumers:

- `apps/mobility/services/travel_advisor.py`
- `apps/career/views.py`
- `apps/risk/views.py`
- `apps/integrations/views.py`

Operational hardening now also includes:

- scheduled refresh and cleanup tasks in `apps/integrations/tasks.py`
- batch-limited refresh of due/stale evidence records
- circuit-breaker-backed stale fallback inside `apps/integrations/services/verified_intelligence.py`
- severity-based support routing inside `apps/reports/services.py`

By default the circuit breaker uses Django's configured cache backend. In local development this is a local-memory cache; in production it should be moved to a shared backend so breaker state is consistent across processes.

## Data Collection And Processing

ALFRED currently handles data through four broad paths:

1. Manual user input through module forms.
2. File uploads that are parsed into extracted payloads plus confidence/status metadata.
3. External allowlisted fetches that become `VerifiedExternalInsight` cache records.
4. Derived summaries that blend stored records across modules for dashboard use.

The detailed lifecycle is documented in [Data privacy and storage](DATA_PRIVACY_AND_STORAGE.md#data-collection-and-processing).

## Operations Console

- `alfred_ai/project_details.py` builds the superuser-only project-details payload
- the page is rendered from `templates/project_details.html`
- it combines live ticket-routing counts, report-library rollups, evidence-watchlist counts, loan-review queues, and adaptive learning-progress summaries
- the main user dashboard intentionally does not render this operational data

Project-details now also documents the difference between:

- ML-backed paths
- adaptive but heuristic/evidence-blended paths
- not-yet-fully-learned paths

## Career Risk Timing

Career timing is now a first-class derived output in the career dashboard. It blends:

- market risk from verified external signals
- resume and job-fit signals where available
- liquid runway from active bank balances
- fixed monthly load from rent and active loan EMI

This produces a dated window for when a larger career move is more reasonable, plus blockers and safer move types.

## Vehicle Data Flow

1. User creates or selects a vehicle profile.
2. ALFRED matches it against the internal catalog and applies defaults.
3. User uploads a document or service bill.
4. `bike_document_ai` extracts structured fields.
5. Relevance is checked against the selected vehicle profile.
6. Accepted records are saved and fed into service intelligence.
7. The vehicle-service dashboard renders compliance, pending work, cost trends, part-impact guidance, and service-history summaries.

## Query and Growth Strategy

Recent schema changes added indexes on high-growth paths such as:

- user + vehicle profile + service date
- user + vehicle profile + document type + expiry date
- user + risk/status/timestamp combinations
- user + travel plan + log/photo dates
- user + bank account + transaction fingerprint
- user + bank account + external reference + transaction date

The current approach is now a hybrid: request/response dashboard reads plus scheduled refresh/cleanup for verified external intelligence. Broader async orchestration across more modules remains future work.

## Materialized Dashboard Reads

To keep dashboard cost stable as history grows, the heavier read paths now use revision-keyed materialized payloads.

Current materialized paths include:

- financial intelligence in `apps/expenses/services/financial_intelligence.py`
- investment summary, allocation, and growth reads in `apps/investments/views.py`
- mobility dashboard reads in `apps/mobility/views.py`
- bike-service dashboard reads in `apps/mobility/services/bike_service_intelligence.py`
- career dashboard reads in `apps/career/views.py`
- relationship alignment reads in `apps/relationship/views.py`

These payloads expose `_materialized` metadata for debugging and regression tests.

Successful authenticated API writes invalidate the user's derived views and
views shared through accepted family consent. A per-user cache generation
prevents stale in-flight responses from becoming current after an edit.
Background and admin changes still need suitable revision or explicit
invalidation handling; cached payloads retain their bounded TTLs.

## Parser Learning

Cross-document parser adaptation now lives in `alfred_ai/services/parser_learning.py` and `apps/ml_engine/models/parser_memory.py`.

Current learning inputs include:

- repeated upload outcomes
- accepted correction fields from the document-review queue
- retry success and retry failure outcomes
- trained parser-confidence calibration when enough parser-memory history exists

## ALFRED 2.0 integration boundaries


This is the integration contract, not another roadmap. The canonical queue and
143-capability tracker select work; 13 extension stories remain separate.
Pinned sources, dispositions and inspection limits: reference matrix (private notes).
No upstream application/engine has been integrated merely by creating these docs.

### Shared canonical services

Django identity/session/CSRF and owner-scoped SQLite records remain authoritative.
Finance consumers use `resolve_canonical_financial_baseline` in
`apps/expenses/services/financial_intelligence.py`, existing domain Decimal money
helpers, transaction fingerprints/transfer legs, obligations and reconciliation.
Observed, reported, estimated, proposed, unknown and stale values stay distinct.
No implicit FX, locale-derived denomination, historical rewrite or synthetic cash.
Schema/valuation/currency approvals remain required where applicable.

Existing document/corpus/knowledge services retain encrypted originals, consent,
owner/account identity, citations/revisions, expiry, correction/deletion invalidation
and fail-closed corruption/key-loss behavior. Reuse `verified_intelligence` and
bounded public HTTP for source/date/cache provenance, quotas and safe failures.
Use current Django apps/templates/JavaScript; no replacement UI platform.

### Wealth reference boundary

The wealth reference source/tests inform independently authored improvements to existing finance
services. Snapshot reconciliation must count only supported post-anchor events,
preserve transfer/dividend identity, explain unknown cost/price and retain opaque
look-through portions. Source cash flows are required for XIRR/CAGR; estimates and
missing historical prices cannot become actual performance. Reconcile Decimal
totals before recommendations. No wealth-reference FastAPI/SQLAlchemy app or EUR/FX defaults.

### Investment research engine boundary

`Django Investment API → owner/consent/evidence adapter → compatible pinned
The investment-research reference graph → approved data/local-model adapters → reviewed research packet
→ existing ALFRED persistence/UI`.

Prefer existing accepted ALFRED equivalents; otherwise reuse compatible upstream
analysts, debate/risk managers, memory, checkpoint and backtest engine through thin
adapters. Do not reimplement the engine for native appearance. Component/dependency
conflicts need a bounded isolated compatibility experiment when selected; the
current yfinance constraints conflict, so bulk install is prohibited. No engine
dependency enters the main SDK until validated and license obligations retained.

The adapter allows bounded structured tools, scoped dates/instrument identities,
point-in-time data, source fingerprints and cancellation/deadlines. A research
packet carries dated citations, missing/stale evidence, assumptions, bull/bear/risk
arguments and uncalibrated uncertainty explicitly. Watchlists are separate from
holdings. No brokerage orders, autonomous allocation writes, price fabrication,
paid provider activation or leaking confidential owner context to public analysts.
Upstream plain SQLite/checkpoints require ALFRED's private-storage review; the
engine cannot become an alternative canonical portfolio or private-history store.

### Native Career boundary

The exact MIT upstream is resolved in the matrix. Port approved business behavior
incrementally into existing CareerProfile/resume/job/opportunity services and
owned documents, background jobs, Django APIs and templates. Preserve current
accepted intake/skill-gap/outcome flows. No permanent Node service, Go dashboard,
CLI installer/updater conversion or upstream files-as-canonical database switch.

Source-backed requirement matching, configurable location and skill interests,
fresh job links, ATS PDF/version comparisons, company research, STAR practice,
draft messages and outcomes share ALFRED evidence/identity. Upstream holistic
scores are not calibrated probabilities; transparent requirement weighting must
be independently validated. Never invent CV credentials/achievements or submit an
application/send attachments without explicit user review/action. Advertised or
scenario salary feeds finance scenarios only, never actual income registers.

### Independent Travel boundary

Study AGPL product contracts; independently author approved desktop itinerary/day
editor, keyboard/pointer reordering, undo/locks/revisions, map/route interactions,
private organizers/checklists/reminders and exports in current Travel services/UI.
No upstream source, bundles, assets or separate backend is imported. Collaboration,
sharing, invitations, group settlements and mobile-specific expansion are excluded.

Explicit origin/destination wins over saved defaults. Show More advances candidates;
fresh external, cached and static fallback are labelled. Route geometry/identity,
measured road detours, independently supported motorcycle restrictions and source
expiry survive save/reopen. Car routes are not motorcycle-law evidence; geometric
distance is not routed distance. Booking/permit/closure/weather availability is
never inferred. Approved map fallback and financial affordability stay shared.

### Models, confirmation, failures and recovery

Ollama/local routing remains default. Its host, deadline, context and output limits are owner settings in
`config/local.env` (owner decision 2026-11-12; `apps/ml_engine/services/local_ai_limits.py`), not a fixed 30 seconds.
Cloud routes need explicit consent/cost/disclosure controls; no automatic fallback,
new credentials or assumed ChatGPT-plan API billing. Source material/model outputs
are untrusted; citations, structured validation and deterministic financial tools
bound advice. Reviewed proposals reject stale dependency fingerprints before an
authorized write. Private knowledge Git uploads stay disabled.

Bounded jobs/cache retries distinguish unavailable, stale and cached observations;
offline fallback never fabricates fresh evidence. Revisions, idempotency and owner
keys survive concurrent writers/crashes; source corrections invalidate derived
proposals. Existing migration/backup/rollback safeguards are reused, not replaced.

### Delivery

[AGENTS.md](../AGENTS.md#branch-commit-and-push-owner-decision-2026-11-12) owns the delivery flow: one
`work/*` branch per scope in a worktree from `master`, local commits, and a push to
`master` only after a whole phase or a CI fix, with the owner's OK. Pages and
application deployment each need their own approval.

## Local assistant tools


The registry in `apps/ml_engine/services/assistant_tools.py` wraps the existing
`hybrid_intelligence` source adapters. It neither calculates new financial values
nor replaces domain services. The assistant's source selection and its post-inference
revalidation both pass through the registry. The existing memory path remains separate.

| Tool | Existing source scope |
| --- | --- |
| finance.baseline | finance |
| finance.record | financial_records; expense, budget, loan, investment or baseline |
| finance.statement | bank_statements |
| documents.financial_records | financial_document; up to three reviewed records |
| documents.loan_closure | documents; verified owned closure evidence |
| travel.preferences | travel; saved owned preferences |
| career.applications | career; recorded application progress, page-only |

Authenticated `GET /api/ai/tools/` returns input/output JSON schemas and each tool's
owner, authentication/authorization, consent, sensitivity, network, timeout, cache,
side-effect and audit declarations. It accepts no query parameters and cannot
register or execute tools. Responses are private/no-store and contain no owner data.
Input schemas come from the same strict DRF fields used for validation. Existing
domain services still verify ownership, selections, source signatures and revisions.

The server's source-selection facade asserts consent only for the source requested
by the authenticated question or owned citation. Models and document text cannot
select new tools, pass a different owner, register code or enable remote providers.
Tool outputs remain untrusted evidence under the existing inference/citation policy.

The five-second deadline is cooperative: the registry checks before the adapter and
rejects late results after validation. It does not forcibly stop SQLite or file reads.
The JSON result cap is 128 KiB; the existing model-context budget remains smaller.
Audit logs contain the fixed tool name, outcome and elapsed time, without owner IDs,
arguments, results, document names or exception text. No additional result cache,
canonical writes, worker, dependency, database schema or credentials were introduced.

This is a bounded local registry, not an autonomous planner. Its only MCP transport is the
local stdio server below.
Career progress reuses the existing application tracker for follow-up dates. Counts
cover up to 300 most recently updated owned opportunities, with the omitted count
and at most three recent details shown explicitly. Stages are recorded reports,
not verified submissions or employer replies. Missing/malformed dates remain
unresolved. The source is re-read before acceptance and is never sent to a model,
provider or transcript store. No profile is created by this tool; salary, contacts,
resume/JD text and private job URLs are excluded.

Career job discovery/matching, broader Travel/research operations and any networked or public
MCP server remain outside this implementation. Server configuration/disclosure approvals are unchanged.

### Local stdio MCP server

`manage.py alfred_mcp --user <username>` serves the same seven tools to a local MCP
client, such as Claude Desktop or Claude Code on the owner's own PC, over stdin/stdout.
It is a small JSON-RPC loop with no added dependency. It binds no port, opens no HTTP
listener and has no write tools. Each `tools/call` goes through `execute_tool`, so owner
re-validation, strict inputs, the 128 KiB result cap, the deadline and the redacted
audit log all still apply. The client's explicit call names one source, and the server
passes that as the registry's per-request consent. The `--user` owner must exist and be
active. If the owner is deactivated while the server runs, the next call is refused.

The server reads and writes one JSON object per line. Only protocol messages go to
stdout; logs go to stderr. It supports `initialize`, `ping`, `tools/list` and
`tools/call`, and it never answers notifications. Tool names use `_` instead of `.`
(`finance_record`), because MCP clients reject dots. An unknown method returns -32601.
An unknown tool or non-object arguments return -32602. A refused or failed read returns
`isError: true` with a fixed message and no exception details.

Anyone who can run this command already has the local database and environment, so
stdio adds no new trust boundary. Tool results still reach the client's model as
private data under that client's own policy. Give the server the same environment that
your ALFRED runtime uses (`ALFRED_DATA_DIR`, database and secret settings), or it opens a
different database. Sample Claude Desktop entry for `claude_desktop_config.json`
(replace the paths and username with your own):

```json
{
  "mcpServers": {
    "alfred": {
      "command": "F:/ALFRED/alfred_ai/.venv/Scripts/python.exe",
      "args": ["-B", "F:/ALFRED/alfred_ai/manage.py", "alfred_mcp", "--user", "<your-username>"],
      "env": {
        "ALFRED_LOCAL_RUNTIME": "true",
        "ALFRED_AUTO_TRAIN_ON_STARTUP": "false",
        "ALFRED_DATA_DIR": "<your ALFRED data folder>"
      }
    }
  }
}
```

Claude Code: `claude mcp add alfred -- <python> -B <repo>/manage.py alfred_mcp --user <username>`.

## Assistant memory, reasoning and sync

The modules below are the source of truth; this section only names them.

| Piece | Module | What it does |
| --- | --- | --- |
| Insights reasoning | `apps/ml_engine/services/hybrid_intelligence.py` | Answers questions with the local Ollama model first. Sources are picked by code, never by model text, and are shown apart from the answer. |
| Public cloud fallback | `apps/ml_engine/services/memory_reasoning.py` | Optional. Only public, general questions may go to a cloud model, and only when the person has allowed it. Private finance, documents and history stay local. |
| Saved memories | `apps/ml_engine/services/persistent_memory.py` | Owner-scoped memories the person verified, with an encrypted append-only restore journal. |
| Memory keys | `apps/ml_engine/services/memory_key.py` | Vault keys bound to the Windows user. There is no plain-text key fallback. |
| Learning | `apps/ml_engine/services/memory_learning.py` | Proposes memories; the person confirms them. It never writes financial records. |
| Encrypted sync | `apps/ml_engine/services/memory_sync.py`, `memory_cloud.py`, `memory_r2.py` | Encrypts snapshots on this PC, then stores them in the owner's Cloudflare R2 bucket. Off unless `ALFRED_MEMORY_SYNC_PROVIDER=r2` and `ALFRED_MEMORY_CLOUD_AUTHORIZED=true` are set with a valid R2 profile. AWS is decommissioned. |
| Nightly backup | `alfred_ai/services/auto_backup.py` | See [Backup and restore](BACKUP_AND_RESTORE.md). |

Rules that hold across these pieces:

- A generated answer is a hypothesis, never an authoritative balance or a write.
- Family links never give another account access to memories or tools.
- Raw OCR text, document payloads and diagnostics never enter model context.
- If evidence changes or is revoked during inference, the answer is dropped.
- Missing grounding is said plainly in the answer and the page.

The step-by-step M15 design and test evidence (October 2026) is in the
[pinned earlier version](https://github.com/sourabh48/alfred_ai/blob/ef25bdcd26f231b9719b4daa7538d4073b543cdb/docs/ARCHITECTURE.md#m15-hybrid-intelligence).

## Local/LAN request protection


The existing Family invitation rolling-window reservation now lives in the
shared throttling service. Its scopes, limits, persistent store and semantics
are unchanged. Runtime guards use a separate non-evicting persistent store;
ordinary cache clearing and process restart do not clear quotas. All applicable
buckets are checked/reserved in one transaction, without partial reservations
after rejection. Expired histories are removed deterministically.

| Scope | Default limit/window |
| --- | --- |
| Login username | 10 / 600 seconds |
| Login peer IP | 30 / 600 seconds |
| All logins | 100 / 600 seconds |
| Signup peer IP | 20 / 3600 seconds |
| All signups | 50 / 3600 seconds |
| Authenticated API account | 120 / 60 seconds |
| All authenticated API requests | 600 / 60 seconds |
| Expensive account operations | 30 / 3600 seconds |
| All expensive operations | 120 / 3600 seconds |

Login includes `/`, `/login/` and `/admin/login/`. Expensive operations include
actual file uploads, import/payoff/retry, provider refresh/research/discovery,
Career matching, AI explanations and runtime-control endpoints. General API
quotas also cover reads and prevent alternate paths from bypassing a bound.
Native listener/task caps and M14E streamed/parser budgets remain independent.
This is a rolling quota, not an account lock flag; successful and failed attempts
both count and a successful login does not reset protection.

Each scope has `ALFRED_<SCOPE>_LIMIT` and `ALFRED_<SCOPE>_WINDOW_SECONDS` settings,
using the names LOGIN_ACCOUNT, LOGIN_IP, LOGIN_GLOBAL, SIGNUP_IP, SIGNUP_GLOBAL,
API_ACCOUNT, API_GLOBAL, EXPENSIVE_ACCOUNT and EXPENSIVE_GLOBAL.
`ALFRED_ABUSE_THROTTLE_DIR` must be an absolute persistent directory; it defaults
under the owner's ALFRED_DATA_DIR/artifacts/security/runtime-limits. Values must
be positive. Invalid configuration or unavailable storage fails closed with a
safe 503 reference/class log. Quota rejection returns 429 with Retry-After,
no-store and safe browser/API feedback before the view can mutate data.

Username/IP/account keys are keyed hashes; passwords, usernames, document text,
URLs and financial values are not stored or logged. Peer IP comes from
REMOTE_ADDR; untrusted forwarding headers do not create new budgets. Account
identity includes immutable account creation time so recreated local/test
databases do not inherit another account's quota. A shared global quota contains
attempts spread across accounts or peer addresses.

Authentication, ownership and CSRF still run independently. The guard does not
grant access. File framing may be rejected first with the existing 400/413, and
bounded multipart parsing precedes the guard; rejected files do not reach the
parser/import view. No migration or new dependency is required.

## Shared upload and parser limits (M14E)



Uploads and OCR protect a
private parent before creating document files. Streamed uploads retain Django's
Windows-safe reopening/move semantics; their private scratch directory closes
with the uploaded file. Existing live permissions are not repaired by these tests.
Use untracked local environment configuration to adjust them for supported
documents; never commit documents or runtime secrets with configuration changes.

| Setting | Default | Meaning |
| --- | --- | --- |
| `ALFRED_UPLOAD_FILE_BYTES` | 26,214,400 (25 MiB) | Actual decoded bytes per file |
| `ALFRED_UPLOAD_REQUEST_BYTES` | 33,554,432 (32 MiB) | Multipart stream, including fields, headers and boundaries |
| `ALFRED_UPLOAD_FILES` | 4 | Files per request, including repeated field names |
| `ALFRED_UPLOAD_FIELDS` | 1,000 | Form fields per request |
| `ALFRED_UPLOAD_FORM_BYTES` | 262,144 | Non-file form data |
| `ALFRED_UPLOAD_PARSER_SECONDS` | 90 | Shared extraction deadline per upload or retry |
| `ALFRED_UPLOAD_PARSER_MEMORY_BYTES` | 1,073,741,824 | Windows worker and child-process commit memory |
| `ALFRED_UPLOAD_PDF_PAGES` | 500 | PDF pages |
| `ALFRED_UPLOAD_PDF_OBJECTS` | 50,000 | PDF objects, including sparse recovery object IDs |
| `ALFRED_UPLOAD_EXPANDED_BYTES` | 67,108,864 | Aggregate PDF streams / actual archive expansion |
| `ALFRED_UPLOAD_ARCHIVE_MEMBERS` | 256 | DOCX/ODT members |
| `ALFRED_UPLOAD_TEXT_BYTES` | 2,097,152 | Text input / recovered statement text |
| `ALFRED_UPLOAD_TEXT_ROWS` | 50,000 | Physical text/CSV lines and recovered statement lines |
| `ALFRED_UPLOAD_IMAGE_PIXELS` | 20,000,000 | Input image or PDF page rendered at 2x |
| `ALFRED_UPLOAD_PARSER_OUTPUT_BYTES` | 4,194,304 | Worker result JSON |
| `ALFRED_UPLOAD_CONNECTIONS` | 64 | Native Waitress connection limit (a browser window keeps up to 6 open while idle); four task threads |
| `ALFRED_UPLOAD_MIN_FREE_BYTES` | 134,217,728 | Free temporary disk reserve, plus request budget |

All limits must be positive integers; file size cannot exceed request size.
Invalid configuration fails closed with a safe 503. Missing temporary storage
or insufficient free space also returns 503. A resource/size breach returns
413; malformed multipart or invalid DOCX/ODT returns a safe 400.

The shared handler counts decoded file chunks before Django writes them. The
multipart stream independently counts actual bytes. Content-Length is only an
early rejection hint; the application never reads past the server's HTTP framing.
Waitress buffers and de-chunks before WSGI, with a matching transport cap.
Its chunked transport count includes framing and can reject sooner than the
application's decoded-body count. An unframed WSGI request without a valid length
is not imported. Tests also exercise framed unknown/understated-length streams.

Files always spool to disk in 64 KiB chunks (`FILE_UPLOAD_MAX_MEMORY_SIZE=0`).
That setting is a storage choice, not the size gate. Upload and retry extraction
stream inputs to the local worker; whole files are not copied into parent RAM.
Installed extraction libraries receive bounded bytes inside the child process.
Windows Job Objects bound memory and terminate OCR children when a timed-out
worker dies. The parent removes the worker directory and its OCR temporary files.
Completed and interrupted Django upload files close after successful/rejected
requests. Cleanup failures emit class/reference-only ERROR diagnostics.

Limits cover statement import, loan import/payoff evidence, investment import,
resume/recruiter attachments, credit reports, and vehicle documents/service files,
including multipart uploads through model serializers. Existing authentication,
CSRF, ownership and file-format validation still apply. Write transactions open
after successful extraction, preserving SQLite writer availability during OCR;
failed multipart processing then rolls back those model writes. Recruiter
profile creation follows parsing. Existing review-only successful imports and source-file
retention policy remain intact; retained source documents are not temporary files.

DOCX/ODT members are streamed and counted without extracting paths. PDF streams
are checked before extraction; an individual decompression can allocate memory
before its size is known, so the worker memory/time boundary remains essential.
OCR fallbacks run inside that boundary. CSV remains a supported text-document
format; bank statements remain PDF-only. There is no existing Excel workbook
statement parser or general archive extraction workflow to extend in this task.

Native transport bounds limit simultaneous buffered bodies; free-space checks
cannot reserve disk against other applications. Other servers/proxies need their
own equivalent request and connection limits. POSIX address-space limiting is
implemented, but the Windows-native behavior is the verified platform. Frozen
worker dispatch is wired through the existing launcher; a new packaged executable
has not been built or promoted as part of this development milestone.

Framework references: [Django upload handlers](https://docs.djangoproject.com/en/5.2/topics/http/file-uploads/),
[Waitress arguments](https://docs.pylonsproject.org/projects/waitress/en/stable/arguments.html),
[Windows Job Objects](https://learn.microsoft.com/en-us/windows/win32/procthread/job-objects).

## Family invitation abuse protection



Only authenticated POSTs to `/api/family/account-links/` and
`/api/family/account-links/accept/` consume independent account quotas.
Authentication and CSRF run first. Invalid, malformed and failed attempts count.
Creation has no target field; payload targets and client headers cannot change
the authenticated account's quota. Users sharing an IP keep separate quotas.

Set these environment variables in untracked local configuration:

| Variable | Default | Meaning |
|---|---:|---|
| `ALFRED_FAMILY_INVITE_CREATE_LIMIT` | 5 | Creation attempts per rolling window |
| `ALFRED_FAMILY_INVITE_CREATE_WINDOW_SECONDS` | 3600 | Creation window in seconds |
| `ALFRED_FAMILY_INVITE_ACCEPT_LIMIT` | 10 | Acceptance attempts per rolling window |
| `ALFRED_FAMILY_INVITE_ACCEPT_WINDOW_SECONDS` | 600 | Acceptance window in seconds |

Limits and windows must be positive. `ALFRED_FAMILY_INVITE_THROTTLE_DIR` defaults
to `ALFRED_DATA_DIR/artifacts/security/family-invites` (checkout root when the data
directory is unset). Use an absolute, separate directory on local disk, shared by all app
processes on this one host; do not reuse the ordinary cache or clear active
protection state. This store uses the already installed diskcache dependency.

Reservation uses one `Cache.transact()` transaction for checking and updating
bounded timestamp histories. No default Django/DRF cache atomicity is assumed.
Active quotas survive default-cache clearing and process restarts; expired
histories are removed on subsequent attempts. Eviction is disabled. Stored
values contain only account IDs, scopes and timestamps, never invitation codes,
family names or financial information. Keep the system clock accurate.

Exhaustion returns HTTP 429 with `Retry-After` before invitation service writes.
Storage/configuration failures fail closed with safe HTTP 503 and class/reference
logs. Complete unusable codes receive one generic HTTP 400 message; incomplete
codes retain format guidance. Reads, consent/revocation and other APIs keep their
existing behavior. This is per-account abuse protection, not a general network
DoS or cross-account brute-force defense. No Django migration is required.

Verification: isolated API tests plus simultaneous thread/process reservations;
real Chrome checks throttling feedback, retry acceptance and financial opt-in.

## Loan diagnostic privacy (M14F)



Loan import and payoff APIs use the existing class/reference-only error logger.
Exception messages, causes, tracebacks, document bytes and OCR text are never
formatted into their errors. Each failure has a random error reference that can
be matched to local logs; logs record the exception class and processing stage,
without exception text or financial amounts.

An unexpected import parser failure still saves a reviewable document and
returns HTTP 201 with `success=false`, failed parser status, a stable error code,
safe message and reference. A failure saving that record returns a logged 500.
Payoff operational failures return 500; validation remains 400, missing loans
404, pending reconciliation 202 and confirmed closure 200. Shared resource
errors retain their 400/413/503 statuses and fixed public messages.

Public import/closure serializers allowlist diagnostic metadata and regenerate
summary, verification, linkage and reconciliation messages from status. Arbitrary
historical payload keys, raw parser output, extraction notes, OCR previews,
review artifacts and nested settlement diagnostics are omitted. The same policy
covers loan review/resolve/retry responses, operational-log serialization and
the foreclosure watchlist. Cache revisions prevent older summaries being reused.
Normal owned loan fields, structured settlement amounts/components, document
links, statuses and reviewed business fields remain available. Diagnostic payload
contents are deliberately narrower; clients must not use them as raw evidence.

New loan parsers keep source evidence in the existing private extracted-text
field and structured business fields, without copying source text into diagnostic
payloads. New failure records contain only safe error metadata. Loan cleanup
metadata is filtered before persistence and response; it excludes storage paths
and filenames. Source-file retention/deletion policy is unchanged.

Historical records are filtered when read, never rewritten by M14F. Existing
private forensic evidence, files, corrections and recovery backups are preserved.
No schema or data migration is created. Raw evidence is intentionally unavailable
in the public loan extraction-review UI; manual business-field corrections and
the retained local document remain usable under existing ownership controls.

Tests use synthetic data and isolated SQLite and media only.
