# Architecture

**Integrated M15 boundary — 2026-10-15:** The deployed Django/templates/JavaScript monolith includes the unified UI, Ollama-first hybrid assistant, encrypted owner MemoryStore/index/journal, learning/review/tombstones and trusted encrypted sync protocol. General assistant chat history is not persisted; TravelMessage is a separate domain. Current grounded tools cover six canonical financial metrics, owner Travel preferences and verified loan-closure projections, not arbitrary document Q&A. Core Loan/Expense/BankAccount/Investment money uses Decimal; User/Budget/Career/Mobility money tail remains float. Currency generally is not persisted; source cards explicitly identify that limitation. Real OpenAI/cloud stays OFF. Post-audit development removes AWS runtime paths by user decision; neutral encryption/sync is retained and R2 is an unimplemented candidate. See [matrix](PROJECT_STATUS.md).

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

Every canonical metric is tagged as `observed`, `user-reported`, `derived`, or `unavailable` so missing data is not silently treated as verified financial health. The current database schema still stores several monetary fields as floats; the resolver normalizes them with `Decimal` internally before returning rounded API values.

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

The detailed lifecycle is documented in [DATA_COLLECTION_AND_PROCESSING.md](DATA_PRIVACY_AND_STORAGE.md#data-collection-and-processing).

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

_Moved from `docs/ALFRED_2_0_INTEGRATION_ARCHITECTURE.md` on 2026-12-03._

This is the integration contract, not another roadmap. The canonical queue and
143-capability tracker select work; 13 extension stories remain separate.
Pinned sources, dispositions and inspection limits: [reference matrix](UPSTREAM_REFERENCE_MATRIX.md).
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

Aurelio source/tests inform independently authored improvements to existing finance
services. Snapshot reconciliation must count only supported post-anchor events,
preserve transfer/dividend identity, explain unknown cost/price and retain opaque
look-through portions. Source cash flows are required for XIRR/CAGR; estimates and
missing historical prices cannot become actual performance. Reconcile Decimal
totals before recommendations. No Aurelio FastAPI/SQLAlchemy app or EUR/FX defaults.

### TradingAgents research-engine boundary

`Django Investment API → owner/consent/evidence adapter → compatible pinned
TradingAgents graph → approved data/local-model adapters → reviewed research packet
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

### Career Ops native conversion boundary

The exact MIT upstream is resolved in the matrix. Port approved business behavior
incrementally into existing CareerProfile/resume/job/opportunity services and
owned documents, background jobs, Django APIs and templates. Preserve current
accepted intake/skill-gap/outcome flows. No permanent Node service, Go dashboard,
CLI installer/updater conversion or upstream files-as-canonical database switch.

Source-backed requirement matching, configurable Bengaluru/Java/Spring/AWS interests,
fresh job links, ATS PDF/version comparisons, company research, STAR practice,
draft messages and outcomes share ALFRED evidence/identity. Upstream holistic
scores are not calibrated probabilities; transparent requirement weighting must
be independently validated. Never invent CV credentials/achievements or submit an
application/send attachments without explicit user review/action. Advertised or
scenario salary feeds finance scenarios only, never actual income registers.

### TREK independent Travel boundary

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

### Delivery and conditional integration

AGENTS.md owns the current flow (owner decision 2026-11-12): one work/* branch in a
worktree from master per scope, local commits, and a push to master only after a
whole phase or a CI fix, with the owner's OK. PR #16/#18/#19 are closed; the earlier
single-development-branch flow in [pipeline state](CI_PIPELINE_STATE.md) is history.
One active coding scope per worktree. Explicit stacks pin dependencies and must
be retargeted/revalidated against master before merge.

Owner now conditionally authorizes automatic section merges. Exact-head checks,
independent/project reviews, protections/rulesets, source/privacy/rollback and
dependencies must all pass. Pages source and consequences require verified,
explicit public-publishing authorization; application deployment is separate.
Verify merge SHA/source containment and post-merge CI, then synchronize safely.
403/unavailable governance or publishing gates block only integration, not safe
coding. No polling daemon or CI coverage reduction is introduced.

## Local assistant tools

_Moved from `docs/LOCAL_TOOL_REGISTRY.md` on 2026-12-03._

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

## M15 hybrid intelligence

_Moved from `docs/M15_HYBRID_INTELLIGENCE.md` on 2026-12-03._

**Current scope — 2026-10-15:** Ollama-first conversation/evidence UI and controlled finance source cards are deployed at 3932f391. General chat history is not persisted; owned memories, six canonical finance metrics, Travel preferences and verified closure projections are the grounding scope. Missing currency is labelled unrecorded; unsupported numeric/currency prose is suppressed. Broader document/cross-module tools need a scoped follow-up. OpenAI remains disabled. [Matrix](PROJECT_STATUS.md).

Development only, synthetic acceptance; no live M14 deployment or private uploads.

The existing Insights endpoint now accepts POST questions alongside its unchanged
financial GET contract. Session/CSRF, owner, no-store, safe errors and the existing
expensive-action limits apply. Ollama generates first on the fixed local listener
using an installed model checked before/after inference. Cloud-model metadata,
redirects, tool calls, changed models and malformed/oversized replies are refused.
Generation shares a 30-second deadline, 4096-byte context and 256-output-token cap;
the response is always an AI hypothesis, never an authoritative balance or write.
The stateless bounded request follows the [Ollama chat contract](https://docs.ollama.com/api/chat).

Read-only sources are selected explicitly, never dispatched from generated text:
canonical Finance through resolve_canonical_financial_baseline (with evidence
states preserved), owned Travel preferences, or owned verified Loan closure
evidence. Document OCR/raw payloads/diagnostics are not included. Other document
types are not automatically ingested into memory. Sources appear independently of
model claims. Families never gain memory/tool access through a connected account.
Selected memories are owner-verified statements, with provenance and similarity,
not factual certainty. Oversized memory context is omitted as whole records.
Revocation or changed canonical evidence during inference invalidates the answer.

Optional fallback requires per-request explicit public-query consent, general
scope, local model failure, and the existing approved provider/owner policy. Domain
context stays local. Public payload filters, durable owner token/spending limits,
bounded transport and default-disabled real OpenAI authorization remain in force.
No automatic paid retry or tool execution exists. Withdrawn cloud context is also
rechecked before returning a result; already authorized in-flight calls cannot be
recalled. Queries/answers are not automatically persisted. Owners must explicitly
verify a memory before saving it through the existing encrypted store.

When local embedding inference is unavailable, local reasoning may proceed without
saved-memory context; the response and UI explicitly disclose missing grounding.
Only an approved public general query may fall back without any memories when
both local inference paths fail. Existing payload filters, provider authorization,
owner policy and budgets still apply. Classification/reference-only diagnostics
preserve observability; corrupt storage and unexpected failures still fail closed.
No unauthenticated call, private domain context or automatic paid retry is added.

Settings/environment select ALFRED_MEMORY_OLLAMA_MODEL (default qwen3.5:4b) and
ALFRED_MEMORY_RELEVANCE_MIN_SCORE (default 0.20). Legacy retrieval remains unchanged.
All-minilm synthetic calibration: 6 positive/6 negative questions, recall@3 and
negative abstention both 1.0 at 0.20; positive top scores 0.229-0.619, negatives
-0.048-0.117. A 0.30 cutoff missed a held-out positive. This small fixture does not
establish universal relevance; repeat evaluation when changing the embedding model
or memory domain. Cosine scores are not confidence probabilities.

Existing Insights now presents questions, source records and separate hypothesis
answers. No generated answer is automatically verified or stored. Explicit owner
verification saves through the encrypted memory API. Settings retains correction,
deletion and retention controls and adds local-only sync status, explicit sync
consent and owner reasoning budgets. Status GETs never connect to a provider or
return credentials. Cloud fallback is cleared after each question and disabled
for domain questions. Page exit clears rendered conversations/drafts; bfcache
entry reloads the current owner's controls. Source data and model text use text
nodes, including hostile synthetic HTML. Travel numeric preferences are not money.
Privacy labels distinguish local-only reasoning from separately enabled encrypted
storage synchronization. Configured owner policy/caps also apply to mock reasoning.

Focused application gate: 77 PASS in 33.265s, including 15 hybrid regressions and
an exact-dedup JSON type regression. Six actual Chrome workflows PASS in 50.160s,
zero failures/skips. An initial older retention-test click was outside the viewport;
the test now uses its existing scroll-and-click helper. Initial evidence is retained.
Real local all-minilm + qwen3.5:4b save/reopen/journal restore/retrieval/256-token-cap
reasoning PASS in 11.109s, with an owned source and zero cloud calls. Combined and
native integration results follow in the continuation checkpoint.

Existing S3/CAS/queue/lifecycle/tombstone/checkpoint implementation is reused.
Real connection still needs separate provider selection, least-privilege IAM/cost
acceptance and separately recoverable owner keys/checkpoints. Off-device recovery
and independent keys remain PENDING. The passphrase workflow stays cancelled.

### Frozen candidate review and bounded document hardening

The original review branch/archive at 03ab0aecdecda72dcb4db7866c46821e7c4264bf
remains immutable. Source corrections are on codex/m15-release-hardening-20261012,
F:/ALFRED_DEV/m15-hardening. A focused regression reproduced competing verified
closure documents yielding an answer without conflict review. The assistant now
refuses contradictory verified amount/date evidence before inference and rechecks
it after inference. Identical independent evidence retains the selected source.
No loan balances, evidence rows, verification workflows or migrations are changed.
Missing personal/document facts must be explicitly described as unavailable;
actual local-model abstention remains an acceptance observation, not a universal
model-behavior guarantee. Raw OCR/diagnostics and document instructions never
enter this bounded tool context. Broader document ingestion remains a later feature.

Focused hardening gate: 34 PASS in 13.208s, zero failures/skips, including six new
document acceptance regressions. Initial failing conflict evidence is retained in
F:/ALFRED_DEV/isolated-tests/m15-package-grounding-reproduction.log.

## M15 first local memory slice

_Moved from `docs/M15_LOCAL_MEMORY.md` on 2026-12-03._

**Integrated status — 2026-10-15:** This guide's original slice below is historical scope. Its encrypted local engine/index/journal, APIs and UI are incorporated in deployed 3932f391 alongside later learning/hybrid/sync adapters. The original statements that no background learning/sync/reasoning was added apply only to that first slice. Real providers stay disabled; current-profile DPAPI is not portable recovery. [Current feature matrix](PROJECT_STATUS.md).

This document records the local baseline. The subsequent opt-in synthetic
encrypted synchronization milestone is documented in
[M15_ENCRYPTED_MEMORY_SYNC.md](ARCHITECTURE.md#m15-encrypted-synchronization-synthetic-provider-slice).

Branch: codex/m15-persistent-memory-20261011 in F:/ALFRED_DEV/m15.
Frozen M14 release: 6050234e6da66d38d558be1976371e9d541f0319 on
release/m14-20261011. M15 files do not belong to that release candidate.

This slice now includes the engine, authenticated memory lifecycle APIs,
Account Settings delete/reset/retention controls and a synthetic operator proof. Existing
parser learning memory records represent training feedback, not confirmed facts;
the financial brain is unchanged. No automatic document ingestion,
background learning, cloud synchronization or cloud deployment wiring is added.

MemoryStore takes an absolute private directory and an authenticated persisted
application user. Save requires explicit verified=True, a structured non-empty
JSON memory, provenance with a source, and public/personal/sensitive classification
(sensitive by default). Content/provenance are snapshotted before embedding.
Callers must obtain the owner from the authenticated session, never a client-
supplied owner ID. Owner identity includes stable creation time and is hashed;
only that owner's rows/events participate in retrieval and restore.

Local inference uses the fixed 127.0.0.1:11434 Ollama listener and the installed
all-minilm:latest embedding model. Calls carry no proxy/cookie/credential headers,
follow no redirects, limit input to 8192 bytes and response to 256 KiB, and use a
30-second socket timeout. Inputs exceeding the model context fail (truncate=false).
Vectors must be finite/nonzero and bounded to 4096 dimensions. Model digest is
checked before/after inference and persisted; changed/incompatible models fail
instead of mixing vector spaces. Remote-model metadata is refused. The API follows
[Ollama's embedding contract](https://docs.ollama.com/api/embed); the small model is
listed in [Ollama's model library](https://ollama.com/library/all-minilm).

SQLite stores encrypted derived records AND an encrypted append-only event table.
Content, provenance and embeddings use a per-record Fernet key, stored only as
an encrypted wrapping. The master key in journal.key is current-user DPAPI
protected, with UI forbidden and no LOCAL_MACHINE flag. Directory ACLs exclude
inheritance and grant the current Windows user and SYSTEM. The default new vault
is ALFRED_DATA_DIR/artifacts/private-memory-v2; legacy plaintext schemas/keys are
refused and preserved. No private data is automatically migrated or purged.
Each confirmed memory, key wrapping and event commit in one transaction, with
FULL synchronous durability, secure_delete and DELETE rollback journaling;
temporary SQLite rollback data contains ciphertext. SQL triggers reject event
UPDATE/DELETE. No plaintext vector cache or temporary memory text file is created.
Protected journal keys are generated once, fsynced and retained;
missing/unreadable recovery keys never get replaced when encrypted events exist.
Backup verified.sqlite3 consistently plus journal.key in a protected recovery set.
DPAPI is Windows-profile bound, not zero-knowledge or a portable reinstall backup;
it does not protect against a compromised application/Windows user. See
[Microsoft's DPAPI contract](https://learn.microsoft.com/en-us/windows/win32/api/dpapi/nf-dpapi-cryptprotectdata).

Restore verifies/decrypts every matching event before replacing only the owner's
derived index. Corrupt/incomplete journals roll back without losing the current
index; repeated restore is idempotent. Restore preserves original memory IDs,
provenance, sensitivity, embedding version and verification timestamp. Cosine
retrieval scans at most 512 memories per owner and returns at most 20 results;
larger memory volumes/vector indexing belong to a later slice.

Cloud-context selection defaults OFF. Even explicit consent permits only public
classified results; personal/sensitive memories are refused. The engine calls no
OpenAI/cloud reasoning endpoint and creates no cloud sync client. Classification
covers content AND provenance. Optional reasoning integration must retain this
gate before transmitting anything; it is not implemented in this slice.

Private-memory storage and lifecycle now pass the Windows synthetic gate below.
No real private-account acceptance or whole-M15 completion is claimed. These APIs
do not accept cloud/owner fields; authenticated session ownership is mandatory and
family financial-sharing consent never grants memory access. Responses use
Cache-Control: no-store, private. No browser storage is used; UI textContent avoids
HTML injection, pagehide clears memory DOM and fresh/restored pages re-fetch current
session data. The existing service worker has no response-caching handler.

Deletion removes the index row and wrapped record key, appending an encrypted
revocation. Current-journal recovery cannot restore deleted/expired data. Reset
revokes all owner keys and increments a generation to reject in-flight old saves;
retrieval re-checks live keys after inference. Other owners remain untouched.
Retention is encrypted per owner, defaults to 30 days, accepts 1-365 days and
expires immediately when shortened. Expiry considers journal records even if the
derived index is missing, runs on access/native startup/daily 03:00 UTC, and can
be invoked with manage.py prune_private_memory. Cleanup is idempotent. Account
data reset and User pre_delete revoke memory first; vault failure stops financial
mutation. Separate SQLite/Django transactions mean an eventual finance failure
keeps memory revoked. Memory retention removes no canonical financial records.
Old backups retain original keys/data and must be separately retired/reconciled
with current revocations before restoring; no global backup/cloud-replica revocation
is implemented. History is bounded at 4096 events before accepting another save;
tested compaction must precede increasing this cap.

| Endpoint under /api/ai/memories/ | Method | Behavior |
| --- | --- | --- |
| root | GET / POST | Owner listing / explicit verified save |
| <id>/ | DELETE | Owner-only revocation; foreign/unknown IDs 404 |
| reset/ | POST | Requires confirm=true; owner reset |
| retention/ | PUT | Validated days; immediate expiry |
| restore/ | POST | Restore only current live owner keys |
| retrieve/ | POST | Local semantic query and optional limit |

Shared session-only auth/CSRF and account/global/expensive limits remain active.
Safe referenced errors return 503 for operational failures, 400 validation,
403 auth/CSRF and 429/Retry-After before mutation. Memory/provenance/paths/keys and
raw exceptions are never logged. Settings provides Delete Memory, confirmed Reset
My Memories and retention controls; existing Remove Account Data includes memories.

### Synthetic two-process proof

With the configured Python interpreter, first use a new empty proof directory:

```powershell
& 'F:/ALFRED/alfred_ai/.venv/Scripts/python.exe' scripts/verify_local_memory_slice.py --phase save --proof-dir F:/ALFRED_DEV/isolated-tests/m15-memory-new-proof
& 'F:/ALFRED/alfred_ai/.venv/Scripts/python.exe' scripts/verify_local_memory_slice.py --phase restore --proof-dir F:/ALFRED_DEV/isolated-tests/m15-memory-new-proof
```

Save refuses to overwrite an existing non-empty directory. Restore requires the
synthetic proof marker, refuses any additional records, and removes only the
matching disposable derived memory row to
prove encrypted event recovery. It prints counts/status only, never memory text
or key material. Production callers use the service, not this synthetic harness.

Initial engine checkpoint 2026-10-11: 26 backend tests passed, 0 failures/skips, 12.544 s,
including 17 new memory/embedding cases and existing brain/authentication tests.
System checks pass. Two actual Python processes using local Ollama generated
384-dimensional vectors, retrieved the same memory after restart, rebuilt its
index from the encrypted event and preserved provenance/sensitivity/ownership;
semantic score 0.518286 for the synthetic paraphrased travel query. Cloud calls 0.
Installed local model digest:
1b226e2802dbb772b5fc32a58f103ca1804ef7501331012de126ab22f67475ef (45,960,996 bytes).
AST-only graph update passed: 7946 nodes / 20834 edges. No new Django migration,
dependency, live source/database/config/key/token change or private input.
Initial Windows fixture handles were explicitly closed; corrected tests pass.
Initial proofs/logs remain under F:/ALFRED_DEV/isolated-tests (m15-memory-guarded-final.log,
m15-memory-final-save.log, m15-memory-guarded-restore.log, m15-memory-guard-graph.log).

Current protected-vault gate: 33 focused privacy/embedding tests PASS; one related
backend gate 91 passed, 149.649 s, 0 failures/skips; Chrome combined 3 passed,
40.208 s, 0 failures/skips (memory lifecycle/XSS and existing family workflows).
Native source/Chrome verification 19 checks PASS, including worker recovery,
imports, restart and backup restore. Native config/system/migration drift PASS;
no Django migration/dependency added. Two real Ollama/Python processes on a new
protected synthetic vault: 384 dimensions, same memory ID after encrypted recovery,
score 0.518286, ownership/provenance/sensitivity PASS, cloud calls 0. Graph AST
update 8026 nodes/20640 edges PASS. CLI-array/scroll/config fixture issues corrected.
Logs: m15-private-focused-final.log, m15-private-combined.log,
m15-private-browser-combined.log, m15-private-native-runtime.log,
m15-private-config-proof-final.log, m15-protected-memory-save.log / restore.log,
m15-private-graph.log. M15 private-account/cloud acceptance remains unperformed.
Only the M14 native compatibility correction is cherry-picked here (80a5d3c);
no M15 memory source is included in the stable master integration.

## M15 local memory review pipeline

_Moved from `docs/M15_MEMORY_LEARNING.md` on 2026-12-03._

**Integrated status — 2026-10-15:** Candidate/review/provenance/conflict/feedback/evaluation code is included in deployed M15. Synthetic quality evaluation does not certify genuine model accuracy or broad autonomous learning. Hypotheses never become canonical financial facts; corrections/deletion retain owner boundaries. [Matrix](PROJECT_STATUS.md) and [acceptance](ACCEPTANCE.md#alfred-end-to-end-product-acceptance).

2026-10-11, isolated M15 source only. No deployment or financial-record change.

`/api/ai/memories/learning/` uses the existing session, CSRF, owner, abuse and
no-store controls. GET returns the owner's encrypted local candidates. POST
supports extract, verify, correct, consolidate, reembed and evaluate. Unknown
fields, including owner overrides, are rejected.

Extraction selects up to eight supplied statements, records source references,
sensitivity, confidence 0.5 and `unverified_candidate`. It makes no model call
and never asserts that extracted text is true. Exact repeated candidates are
deduplicated. Candidates have per-record encryption keys and never enter
retrieval or cloud snapshots. Explicit `verified: true` is required to promote
a candidate; provenance retains its source, candidate ID and verification.

Correction/consolidation creates one newly embedded verified memory and revokes
the superseded keys in the same SQLite transaction. Sensitivity cannot be
lowered through consolidation. Failed embeddings preserve the originals;
concurrent reset prevents late resurrection. Re-embedding changes one memory.
Sync applies only changed encrypted index records. Evaluation accepts owned,
verified expected IDs and reports recall@3 and mean reciprocal rank without
persisting queries. Generated hypotheses are never verified ground truth.

Discarded candidates never enter the sync journal, including tombstone metadata.
Candidate expiry, delete/reset, account revocation and journal recovery share
the existing retention/key-revocation controls. Current-replica revocation does
not erase historical backups. Cloud reasoning cannot make memories authoritative
financial facts; finance remains in canonical Django models and authorized
application workflows.

Initial focused gate: 79 tests PASS, 23.567 seconds, zero failures/skips, including 11
new learning regressions and existing sync/runtime/privacy/memory suites.
Evidence: F:/ALFRED_DEV/isolated-tests/m15-learning-focused.log.
The candidate-discard follow-up passed 45 memory/privacy/learning regressions,
9.159 seconds. Final combined gate: 169 backend/3 Chrome PASS, zero failures/skips,
including verification/correction refreshing the real Settings page and escaping
synthetic markup. Synthetic data and embedding fixtures only. Full M15 remains in development.

### Owner corrections and retrieval quality (2026-10-12)

Exact verified saves now deduplicate atomically by owner, content, provenance and
sensitivity. Concurrent identical saves share one ID/event; different evidence,
sensitivity or owners remain separate. This never merges contradictory memories
or resurrects deleted keys. Explicit correction/re-embedding bypass deduplication.
Retrieval and evaluation accept an optional finite cosine `min_score` in [-1,1].
Existing retrieval is unchanged when it is omitted; scores are not confidence
probabilities. Hybrid reasoning uses a separately configured relevance cutoff.

Settings now offers a correction form for each owned memory. The owner writes a
replacement statement and explicitly confirms it. This replaces the whole memory
body; original source history and sensitivity are preserved. The existing atomic
replacement/re-embedding/revocation pipeline handles the save. No automatic edits,
financial writes, cloud calls, new storage tables or dependencies were added.

Stale corrections, competing promotions and changed-content verification retries
return safe HTTP 409 with a reference and exception classification in redacted logs.
The committed winner remains intact. Identical verification retries keep the same
ID without adding an event or embedding again. Browser conflicts preserve the draft
and require the owner to refresh and review; they never automatically retry an edit.

Evaluation keeps the existing `cases` contract (1-20 bounded queries) and now
accepts `expected_id: null` when the owner expects no memory to match. A non-null
ID must still be an active verified memory of the requesting owner. Reports contain
aggregate counts, recall@3, reciprocal rank and top-1 accuracy for positive cases;
false-positive and abstention rates measure negative cases. Metrics with no applicable
cases are null. Positive-only recall/MRR remain compatible. No queries, returned
memory bodies, individual-case results or evaluation history are persisted or echoed.

The current nearest-memory retriever has no calibrated relevance cutoff. Returning
any memory on a no-match case counts as a false positive, even at a low similarity
score. These metrics measure retrieval against owner labels, not factual truth or
model confidence. AI hypotheses remain unverified. Corrections/additions/deletions
during evaluation invalidate the report with 409 rather than mixing memory versions.

Settings supports one transient quality check at a time, with an owned expected-match
selector. Successful mutations/refresh clear the check; page exit clears memories,
drafts, the question and report. Late evaluation responses cannot repopulate them.
Encrypted memory retention, family exclusion and historical-backup limitations remain
unchanged. Use synthetic fixtures until separately approved private acceptance.

### Recovery verifier boundary

The existing Desktop `ALFRED_OFFDEVICE_TRANSFER_20261011/VERIFY_TRANSFER.ps1`
counts files below `archive/` and compares every manifest-listed non-key file's
existence, size and SHA-256. Key records are skipped without `-KeyPath`; supplying
it only checks a listed key's size/hash. The current manifest has no key records,
so it verifies no decryption key, even with that option. It does not authenticate
the manifest, reject unlisted files outside `archive/`, decrypt or restore archives,
check SQLite, establish Windows-profile independence or confirm external placement
and secure archive/key separation. The public Desktop README documents this boundary.

Off-device archives and a separately recoverable key remain PENDING. Existing local
restore receipts do not establish either requirement. All archives and original keys
remain preserved; the passphrase workflow stays cancelled. No new passphrase is needed
for this development milestone, and encryption was not changed.

## M15 optional public-context cloud reasoning

_Moved from `docs/M15_OPTIONAL_REASONING.md` on 2026-12-03._

**Owner decision 2026-11-07 (supersedes the operator gate below):** "if user have one then he can enable it from settings by adding the keys". Settings › Online services › OpenAI (moved from the AI Memory card on 2026-11-19) has a password field for the owner's own OpenAI key (POST/DELETE `/api/ai/memories/reason/key/`, session + CSRF, owner-scoped). The key is encrypted in the private vault and never returned; only its last four characters are shown. Saving a key is the authorization: `ALFRED_MEMORY_OPENAI_AUTHORIZED` and the daily price-review date no longer gate calls. The owner opt-in, per-question public consent, the privacy filter and the daily token and USD caps still apply; removing the key also turns the opt-in off. The pinned model is still gpt-4.1-mini-2025-04-14 (OpenAI lists removal on 2027-01-14).

**Current adapter/lifecycle — 2026-10-15:** Public-query-only adapter source is deployed, but real paid access remains OFF and has no live acceptance. Official docs list pinned gpt-4.1-mini-2025-04-14 as deprecated with 2027-01-14 removal; pricing currently still matches code ($0.40/$1.60 per million). A model/rate decision and explicit bounded approval are required before enabling. store:false is not zero retention. Dated slice tests below are historical. [Current provider register](INTEGRATIONS.md#alfred-external-integration-register).

2026-10-11, isolated source/synthetic HTTP fixtures only. Real paid OpenAI calls:
ZERO. Default `ALFRED_MEMORY_OPENAI_AUTHORIZED=false`. Ollama embeddings and
private-data processing remain local. That dated slice made no deployment or credential change; the adapter was later incorporated in the deployed M15 release without enabling paid access.

The adapter uses only `https://api.openai.com/v1/responses` through the existing
safe HTTPS transport. A restricted owner project key is encrypted in the private
vault. `configure_memory_reasoning --user <id>` requires a masked interactive
terminal and refuses echo fallback; it neither enables contact nor owner consent.
Keys are never browser fields, command arguments, Git values, diagnostic content
or cloud-sync objects. Each account provisions its own restricted project key.

Real dispatch requires operator authorization, a current UTC-date operator
price review (`ALFRED_MEMORY_OPENAI_PRICING_DATE`), an enabled owner policy and
explicit public-query consent for every request. GET/PUT
`/api/ai/memories/reason/` reads/configures only owner policy and bounded daily
limits; it never returns credentials. Mock reasoning remains explicitly
configured for synthetic development and keeps its existing consent contract.

Only user-verified public retrieval context is permitted. Provenance, owner IDs,
private source references and sensitivity metadata are stripped. Conservative
checks reject financial/sensitive field names, likely account/phone numbers,
tokens, email, paths, monetary amounts and medical context, even when incorrectly
classified public. This filter is an additional guard, not a guarantee of perfect
PII recognition: users must confirm truly public data. Personal/sensitive context
stays local. There is no automatic background export, tool call, file upload,
conversation ID, arbitrary endpoint, cloud embedding or financial mutation.

Requests pin `gpt-4.1-mini-2025-04-14`, standard service tier, `store:false`, no background processing,
no tools and at most 512 output tokens, 64 KiB response, five seconds total.
Typed output, pinned model, status and bounded input/output/total usage are
verified. Replies are labeled `ai_generated_hypothesis`, grounded in
`user_verified_public_context`, with `financial_authority:false`; suggestions
never become verified memories or canonical balances automatically.

Before dispatch, one SQLite transaction rechecks record revocation and reserves
the full conservative JSON-byte input bound plus output allowance and estimated
maximum cost in integer micro-USD. Owner limits cannot exceed operator limits
(default 4096 tokens and 10000 micro-USD/$0.01 daily). Failed calls retain
reservations; reset/restart, changed policies and concurrent requests cannot
erase the day's ledger. The next UTC day resets usage, but real contact stops
until pricing is reviewed again. No billable retry is automatic. Diagnostics
retain only safe classification/reference IDs, never prompts, keys or upstream
error bodies.

As checked against the [official model pricing](https://developers.openai.com/api/docs/models/gpt-4.1-mini),
the reservation uses $0.40/million uncached input tokens and $1.60/million output
tokens, rounding upward and taking no caching discount. Recheck these rates,
project ownership/permissions, provider billing controls and the intended public
task before authorizing paid access. Local estimates limit this adapter's calls;
they do not control unrelated account usage or changed provider pricing.

The [Responses API contract](https://developers.openai.com/api/reference/python/resources/responses/methods/create)
supports the chosen bounded stateless text request. `store:false` does not
promise zero retention: [OpenAI data controls](https://developers.openai.com/api/docs/guides/your-data)
describe abuse-monitoring retention and account-specific exceptions. This
milestone makes no zero-data-retention or irreversible-erasure claim.

Focused reasoning/runtime gate: 25 PASS, 8.778 seconds, zero failures/skips.
Eleven new reasoning regressions cover disabled/stale-price contact, public-data
filters, owner consent, atomic concurrent quotas, retained failure reservations,
usage/schema/tool/size rejection, revoked context, encrypted masked provisioning
and session/CSRF/no-store API compatibility. The first malformed-response fixture
hit its deliberately low daily quota; its isolated budget was increased without
weakening production limits. Failed evidence is retained separately.
Final combined: 169 backend and three Chrome PASS, zero failures/skips; system/
migration drift checks PASS. No new Django migration or dependency. The final
standard-tier reservation includes the complete exact request body. Already
authorized in-flight requests cannot be recalled by subsequent memory deletion;
historic/provider copies remain subject to their respective retention controls.
Final combined results and commits are recorded in the continuation checkpoint
and F:/ALFRED_DEV/isolated-tests/m15-cloud-manifest.json.

## M15 encrypted synchronization: synthetic provider slice

_Moved from `docs/M15_ENCRYPTED_MEMORY_SYNC.md` on 2026-12-03._

**Post-audit override, 2026-10-15:** AWS is decommissioned. Its adapter is removed
from development runtime and quarantined in network-free tests; historical
activation flags cannot enable it. Neutral encrypted synchronization remains.
R2 is an unimplemented candidate; no account/contact is approved. Results below
are historical synthetic evidence. See [current status](PROJECT_STATUS.md).

**Integrated status — 2026-10-15:** The synthetic protocol and later AWS wire adapter are incorporated in deployed M15, not proof of real provider activation. Lifecycle/retry/tombstone/checkpoint behavior remains locally/synthetically accepted. Owner key/checkpoint/device-loss acceptance is separate and unverified. Memory sync is not full financial database backup. [Current register](INTEGRATIONS.md#alfred-external-integration-register).

Worktree F:/ALFRED_DEV/m15, branch codex/m15-persistent-memory-20261011.
M14 remains installed at 30e0b3f75e785f639897ad36c19090c6a4e8675f.
This implementation never synchronizes the live SQLite database, WAL or SHM.
No real cloud adapter, cloud credential, private upload or OpenAI request is enabled.

### Protocol

MemorySynchronizer accepts the existing encrypted MemoryStore and a provider with
head, download and publish methods. The supplied MockCloudProvider is a local,
ACL-private ciphertext-only SQLite mock, using atomic compare-and-swap publishing
and immutable SHA-256-addressed snapshot objects. A real provider must enforce
authenticated owner authorization independently, bounded reads/deadlines, atomic
CAS and immutable objects. A remote object namespace is not authorization.

Synchronization is OFF until explicit authenticated owner consent. Each owner has
a separate Fernet synchronization key, protected locally with current-user DPAPI.
Missing keys are refused; encrypted metadata alone prevents replacing a missing
local master key. Synthetic fresh-vault proofs explicitly provision the protected
owner key. Keys are never downloaded from the provider or printed. Cross-device
key recovery is a separate prerequisite; DPAPI files alone are not portable.

Snapshots contain already-encrypted immutable memory records, owner/reset generation,
retention and revocations, then receive authenticated outer encryption. Per-record
decryption keys are held only in the encrypted mutable current-head manifest,
never in immutable snapshot objects. The mock replaces this manifest with SQLite
secure_delete, and removes revoked record keys from it on the next successful tick.
Content, provenance, vectors and retry state remain encrypted on disk.

Save/delete/reset/retention queue synchronization atomically with local changes.
The encrypted owner state retains pending status, revision/hash acknowledgement,
bounded exponential retry/backoff and conflict status across restart. No query,
memory text, raw exception, key or sensitive path is logged. Failed requests use
existing safe class/reference logging; offline errors preserve pending local data.
A lost successful publish response acknowledges the existing version without
publishing another identical logical snapshot. Consent/budget changes made during
network operations are preserved; consent withdrawal prevents importing a download.

Downloads authenticate owner, schema, revision, object hash, key manifest, each
record, provenance, sensitivity and finite embedding before replacing local state.
Remembered high-water revisions reject rollback; parent chains detect forks.
Verification is bounded to 128 ancestors/64 MiB, a 32 MiB snapshot, a 128 KiB head,
512 live memories and 4096 retained events/revocations. Larger gaps fail closed
and need a trusted newer checkpoint. Recovered events also obey the local cap.

Conflicts preserve local edits and require explicit confirmed recovery. Deterministic
merge retains disjoint immutable memories, unions revocations, uses the newer reset
generation and the shorter retention policy. Authenticated remote revocations apply
even during an edit conflict. Reset prevents an offline older generation from
restoring old memories; retention expiry queues removal of remote record keys.
Family grants never grant memory or synchronization access.

### Limits of deletion and recovery

Revocation covers current local keys/indexes and the next verified current replica.
Immutable objects retain ciphertext. A provider retaining old head versions or a
previous recipient/backup retaining old keys can retain prior content. No global
erasure or ability to make recipients forget is claimed. A real adapter must avoid
versioned key manifests and supply tested retention/revocation reconciliation.
Restore old backups only after reconciling current revocations and reset generations.
An entirely fresh device without a trusted high-water checkpoint cannot detect an
unseen historical provider rollback. Preserve a separately protected recovery key
and checkpoint before using a real provider or private memories.

### Synthetic two-process Ollama proof

Run with the configured project interpreter and a new empty proof directory:

```powershell
& 'F:/ALFRED/alfred_ai/.venv/Scripts/python.exe' scripts/verify_memory_sync_slice.py --phase save --proof-dir F:/ALFRED_DEV/isolated-tests/m15-sync-new-proof
& 'F:/ALFRED/alfred_ai/.venv/Scripts/python.exe' scripts/verify_memory_sync_slice.py --phase restore --proof-dir F:/ALFRED_DEV/isolated-tests/m15-sync-new-proof
```

The save process refuses existing data. The restore process downloads encrypted
objects into a fresh vault with an explicitly provisioned synthetic protected key,
authenticates them, restores its encrypted journal and queries real local Ollama.
It copies no SQLite files and outputs only safe synthetic status/counts.
Final proof F:/ALFRED_DEV/isolated-tests/m15-sync-ollama-proof-final-20261011 passed in
two independent processes: same memory ID, 384 dimensions, score 0.518286,
provenance/sensitivity/ownership preserved, external cloud calls zero.

Protocol regression cases include encrypted disks/queue, offline restart/backoff,
consent, deletion/reset/retention, immutable versions, CAS races, conflict recovery,
tampering/forks/rollback, missing keys, download bounds, lost responses, concurrent
budget updates and consent withdrawal. Protocol commit:
f29d6d0c49d384c49d99559a85d2dfe959710ae3. No unfinished M15 source belongs in master.

### Runtime and API integration

Both provider settings default OFF: ALFRED_MEMORY_SYNC_MOCK_DIR is empty and
ALFRED_MEMORY_MOCK_REASONING is false. An operator may configure an absolute
isolated mock directory for synthetic development only. There is no selectable
real provider, remote URL or credential in this slice. Mock configuration never
grants owner consent; authenticated POST configure additionally requires enabled
and consent=true. GET returns safe owner status, never paths or encrypted payloads.

| Endpoint under /api/ai/memories/ | Method | Behavior |
| --- | --- | --- |
| sync/ | GET | Configured mock provider; owner status only |
| sync/ | POST | action=configure, sync or recover; confirmed recovery only |
| reason/ | POST | Optional mock reasoning; explicit consent and public query |

Existing session-only auth, CSRF, no-store responses and shared expensive/account/
global limits apply. Clients cannot choose owner, provider, destination, budget or
cloud retrieval through a local endpoint. Invalid requests return 400, auth/CSRF
403, conflicts 409, budgets/throttles 429 with Retry-After and operational failures
503. Logs retain safe class/error reference only.

sync_private_memory performs a bounded rotating batch of at most 16 active users,
checking stored opt-in independently per owner. Startup verifies/downloads before
serving; the native worker ticks every minute with a two-second synchronization
budget. Shutdown drains writers first, then gives synchronization a shared five-
second deadline. The mock observes this deadline for SQLite locks and operations;
directory ACL subprocesses also observe the remaining deadline. Pending work is
durable, so bounded shutdown need not flush every owner. There are no orphaned
background network threads. Inactive/deleted accounts are never uploaded. Missing
provider/vault returns without creating storage or making provider calls.

Optional reasoning is request-driven, using only explicitly public query/context.
The existing retrieval classification gate rejects any personal/sensitive result;
provenance/IDs/owner and vectors are omitted from the provider payload. The mock
returns a fixed synthetic answer and makes no network request. There is no real
OpenAI adapter, API key, paid call or automatic AI memory export.

The encrypted per-owner UTC-day ledger reserves a conservative byte-token bound,
512 output tokens and 256 adapter-overhead tokens before dispatch. Default quota
4096, server-configurable 1-65536. Failures retain reservations; restart/reset
cannot reset a same-day quota. Concurrent sync metadata updates preserve it.
The next day resets the ledger, and rejection occurs before provider dispatch.
A real OpenAI adapter must separately enforce the same token/deadline contract,
validate actual usage/pricing and obtain authorization before being connected.

### Current gate and follow-up

Final combined backend: 108 PASS, 52.439 seconds, no failures/skips, including 35
new protocol/runtime/reasoning regressions and existing memory/privacy/reset/
session/abuse/brain/native/launcher/tray tests. Chrome: two synthetic workflows
cover session/CSRF/consent/encrypted mock sync/reasoning and existing delete/reset/
retention/owner isolation. Native source/Chrome drill: 19 checks PASS, including
actual startup, HTTP, separate worker, retries, crash recovery, restart, queue and
backup restoration. Isolated migration drift: No changes detected. No new Django
migration or dependency, live database/token mutation, backup deletion or Git push.
AST graph refresh: 8146 nodes/21087 edges, no semantic API call.

Evidence stays outside Git: F:/ALFRED_DEV/isolated-tests/m15-sync-combined-release.log,
m15-sync-browser-final.log (two workflows, 16.429 s), m15-sync-native-runtime.log, m15-sync-config.log,
m15-sync-graphify-final.log and m15-sync-manifest.json. The first native test fixture
used an incorrect stop-directory path; correction and explicit closure of the
startup SQLite handle passed the supervisor and actual native drill. Failed
fixture evidence remains in m15-sync-focused-v3.log.
The additional merge-expiry regression confirms that expiry after applying a
merged snapshot remains pending until the remote current manifest loses the key.
Its initial fixture omitted the newly expired remote record; corrected fixture
and final combined gate pass, with the failed attempt retained separately.

MOCK CLOUD VERTICAL SLICE COMPLETE; whole M15 INCOMPLETE. Next is an explicitly
approved real provider adapter with owner credentials, safe transport, key recovery,
trusted checkpoints and manifest-retention tests. Do not enable private cloud
memories or real OpenAI reasoning based only on these synthetic proofs.

## M15 encrypted cloud adapter pre-connection record

_Moved from `docs/M15_CLOUD_ADAPTER.md` on 2026-12-03._

**2026-10-15 architecture decision: AWS IS DECOMMISSIONED.** Do not execute the
historical provisioning/IAM/activation steps below. Post-audit development removes
the AWS provider from application runtime, disables its provisioning command
before any credential prompt, and ignores historical AWS activation flags/profile
data. Existing encrypted profiles and recovery assets are preserved. The legacy
wire adapter exists only in tests with a transport that refuses network access.
The neutral encrypted journal, snapshots, tombstones, queues and checkpoints remain.
Production M15 code is unchanged and real cloud remains OFF.

Cloudflare R2 is the selected **implementation candidate**, not an approved
account or active adapter. See the [non-AWS contract evaluation](INTEGRATIONS.md#alfred-external-integration-register).
Private provider/account activation, permissions and portable recovery need
separate acceptance and authorization.

### Historical M15 evidence — superseded activation instructions

**Current pre-connection status — 2026-10-15:** Adapter source is deployed within 3932f391; no real AWS account/region/bucket acceptance is recorded and cloud stays OFF. Endpoint validation is AWS-specific, not arbitrary S3-compatible/Drive/Azure support. Initial synthetic results below are dated evidence. Portable key/checkpoint recovery remains pending; the historical M15 HDD waiver does not authorize private cloud use. [Provider register](INTEGRATIONS.md#alfred-external-integration-register).

2026-10-11. Initial development provider: Amazon S3, configurable through the
existing provider-neutral synchronization protocol. No real account is connected,
no credentials have been supplied and no private/paid request has been made.
Mock remains supported; Azure/other providers are not implemented.

### Authorization and authentication

Real contact defaults OFF: `ALFRED_MEMORY_SYNC_PROVIDER` is empty and
`ALFRED_MEMORY_CLOUD_AUTHORIZED` is false. The legacy explicitly configured mock
directory still selects mock. An operator may provision one restricted profile
with `configure_memory_cloud --user <id> --bucket <bucket> --region <region>
--account <12-digit-owner>`, using an interactive terminal with masked prompts.
Credentials are stored in the existing encrypted owner vault, never arguments,
browser APIs, Git, provider logs or ambient AWS profiles/instance metadata.
Provisioning does not enable cloud contact or owner consent. Destination changes
after publication are refused; credential updates require synchronization OFF.
Temporary session credentials are supported and fail closed when expired.

Before enabling contact, obtain explicit user approval for the provider/account,
review restricted credentials and bucket policy, export the owner's sync key to
a separately approved portable recovery location, retain a trusted high-water
checkpoint, and verify restoration. Windows DPAPI alone is not device-loss
recovery. Existing M14 backups are preserved and their missing off-device export
is still PENDING. Do not enable private use merely because synthetic tests pass.

#### Trusted fresh-vault recovery checkpoint

Fresh-vault downloads now require an independently retained, latest trusted
checkpoint as well as the recovered owner sync key. This closes authenticated
old-head replay after loss of the local revision history. Established vaults
continue using their existing high-water revision; lost upload responses may
acknowledge an exactly identical authenticated local snapshot.

Export is local, password-free and contains encrypted owner/revision/head metadata
only, never an encryption key, memory, embedding or credential. Pending edits,
deletions, expiration or conflicts must synchronize before export. From the
isolated M15 configuration, use:

```powershell
python manage.py memory_sync_checkpoint export --user <id> --file <absolute-checkpoint-file> --confirm
```

After restoring the SAME canonical account identity and its separately protected
owner key into an unused vault, import the latest independently trusted file:

```powershell
python manage.py memory_sync_checkpoint import --user <id> --file <absolute-checkpoint-file> --confirm
```

Neither command prompts for a password or contacts a provider. Export refuses
existing destination files. Import validates authenticity, schema, owner and
bounded size; it preserves existing data/keys/checkpoints and leaves sync consent
OFF. Explicit consent is still required before any subsequent download. Remote
revisions below the checkpoint and same-revision forks fail closed, including
explicit conflict recovery. Newer revisions must prove their bounded linked
history; deleted memories cannot return from an older cloud head. No API contract,
Django migration or financial model changes.

This checkpoint is NOT a backup of the owner key. Windows DPAPI-only keys still
need an approved, separately recoverable storage mechanism before device-loss
recovery/private cloud use. The latest trusted checkpoint must be retained outside
the provider's control. An older checkpoint cannot establish deletions made after
its export; old backups and offline recipients can still retain historical data.
M14 Desktop archive staging and current SQLite restoration are verified locally,
but separate-key/off-device recovery remains PENDING. The operator cancelled the
new passphrase workflow; do not prompt for it or claim sealing is complete.

### Encryption, ownership and permission review

TLS uses ALFRED's centralized public HTTPS transport: pinned validated public
DNS, original-host TLS verification, no proxies/cookies/redirects/ambient keys,
bounded DNS/socket reads and a shared five-second deadline. Signature V4 follows
the [AWS signing specification](https://docs.aws.amazon.com/AmazonS3/latest/developerguide/sig-v4-header-based-auth.html)
and is checked against its public example. Only ordinary regional AWS S3 HTTPS
endpoints are constructed; custom URLs, access-point aliases and bucket dots are
refused. Every request requires the expected bucket-owner account.

ALFRED encrypts/authenticates records, snapshots and the current key manifest
before the network boundary; SSE-S3 AES256 additionally protects remote storage.
Paths contain only a hashed immutable owner, schema and ciphertext hash. The
adapter refuses another owner's prefix. Before access it requires all four S3
Public Access Block controls, BucketOwnerEnforced ownership and a bucket that
has NEVER enabled versioning. Suspended versioning is refused: old key manifests
could retain revoked record keys. Object-lock/head retention and external bucket
replication/backup policies must also be reviewed before authorization.

Restrict IAM Get/Put/DeleteObject to `alfred-memory-v1/<owner>/`, ListBucket to
that owner's snapshots prefix, and allow read-only GetBucketVersioning,
GetBucketPublicAccessBlock and GetBucketOwnershipControls. Deny non-TLS/public
access and configuration changes. Independently test that the credentials cannot
read/write sibling prefixes; client owner checks do not replace IAM. Verify no
other principals have unintended access. No bucket or cloud deployment wiring is
created by this source milestone.

### Costs, limits, conflicts and cancellation

Review [regional S3 pricing](https://aws.amazon.com/s3/pricing/) and a user-approved
storage/request/egress budget before connection; no universal price is assumed.
Each opted-in minute tick normally performs three bucket-control reads plus one
head read per processed owner; changes add object/head PUTs and history reads.
Maximum 16 rotating accounts/tick, five seconds shared (two seconds periodic),
32 MiB/object, 128 KiB encrypted manifest, 512 memories, 4096 journal events,
128 ancestors/64 MiB history and 4096 listing entries apply. Configure AWS billing
alarms/account limits separately; local request bounds cannot cap unrelated AWS
usage or provider price changes. This release makes no chargeable test call.

Local writes commit first. Existing encrypted retries/backoff survive startup,
offline operation, interruption and bounded shutdown after draining writers.
Startup/minute/shutdown use the same selected factory and opt-in protocol.
Immutable objects use If-None-Match; the current manifest uses ETag If-Match CAS,
following [AWS conditional writes](https://docs.aws.amazon.com/AmazonS3/latest/userguide/conditional-writes.html).
Lost acknowledgements are recognized; orphan objects from an interrupted upload
contain no record keys. Races/conflicting edits require explicit verified merge.
Downloads must pass SHA-256, authenticated encryption, owner/schema/version/
embedding validation and trusted history checks before index changes. Only changed
encrypted index entries are rewritten. No SQLite/WAL/SHM file is synchronized.

### Deletion and retention

Deletes/resets/expiry propagate authenticated tombstones and remove record keys
from the current non-versioned manifest; older snapshots contain ciphertext only.
Current replicas invalidate keys/indexes and cannot restore a revoked memory.
An offline replica with previously received keys is not instantly erased.

Explicit confirmed `sync` action `prune` first authenticates current ownership/
checkpoint and up to 128 ancestors. It retains the current plus 128 ancestors,
refuses dirty/conflicting/changing state, and removes at most 16 older, unreferenced
objects per five-second pass. Objects must predate owner retention AND the oldest
retained ancestor by at least one day. Missing legacy mock timestamps are treated
as current. A deadline/history/listing failure before removal preserves objects;
a later interruption leaves an idempotently resumable pass. No recovery backup
file is removed. Slow real-provider history may require a trusted newer checkpoint
or another maintenance pass; it never gets an unlimited shutdown deadline.

Historic backups, exported keys, recipient devices and provider copies may retain
deleted data until retention expires or relevant keys are securely retired. No
irreversible erasure is promised. Memory is supplementary knowledge, never the
authority for financial balances, loans or deterministic Django calculations.

### Synthetic verification

Signed S3 wire fixtures validate authentication, expected-owner header, encrypted
objects, conditional writes and SSE headers without any real AWS call. Tests cover
offline startup, interrupted/lost-ack uploads, duplicates, CAS/edit conflicts,
partial/corrupt downloads, unauthorized scope, tombstones/non-resurrection,
129-version retention, mock deletion guards and encrypted masked provisioning.
Focused gate: 73 PASS, 27.313 seconds. Final combined: 169 backend/3 Chrome PASS,
zero failures/skips. Real two-process Ollama through signed S3 fixtures restores
the same verified memory: 384 dimensions, score 0.518286, zero external calls.
Focused results and the final combined result are recorded in the continuation
checkpoint and F:/ALFRED_DEV/isolated-tests/m15-cloud-manifest.json after commit.
Real-provider permissions/costs/device-loss recovery remain awaiting authorization.

### Proposed AWS acceptance after explicit provider approval

2026-10-12 preparation only. AWS S3 is the existing adapter's supported real
provider, not a selected or authorized destination. No bucket, credentials, IAM
policy, cloud object or real request has been created by this preparation.
Use a dedicated private general-purpose bucket with no past versioning, all
four Public Access Block settings and BucketOwnerEnforced ownership. Review
Object Lock, replication, external backups and retention separately. Reject
those that can preserve old current key manifests without an accepted deletion
policy. Expected bucket-owner account, region, budget and destination must be
approved before provisioning. Do not reuse the private financial/recovery bucket.

The following IAM example is an uninstalled review template. Replace placeholders
only after selection; give each synthetic owner separate restricted credentials.
The action/resource split follows [AWS's S3 permission mapping](https://docs.aws.amazon.com/AmazonS3/latest/userguide/using-with-s3-policy-actions.html).

```json
{
  "Version": "2012-10-17",
  "Statement": [
    {"Effect":"Allow","Action":["s3:GetBucketVersioning","s3:GetBucketPublicAccessBlock","s3:GetBucketOwnershipControls"],"Resource":"arn:aws:s3:::APPROVED_BUCKET"},
    {"Effect":"Allow","Action":"s3:ListBucket","Resource":"arn:aws:s3:::APPROVED_BUCKET","Condition":{"StringLike":{"s3:prefix":["alfred-memory-v1/OWNER_SHA256/snapshots/*"]}}},
    {"Effect":"Allow","Action":["s3:GetObject","s3:PutObject"],"Resource":["arn:aws:s3:::APPROVED_BUCKET/alfred-memory-v1/OWNER_SHA256/head","arn:aws:s3:::APPROVED_BUCKET/alfred-memory-v1/OWNER_SHA256/snapshots/*"]},
    {"Effect":"Allow","Action":"s3:DeleteObject","Resource":"arn:aws:s3:::APPROVED_BUCKET/alfred-memory-v1/OWNER_SHA256/snapshots/*"},
    {"Effect":"Deny","Action":"s3:*","Resource":["arn:aws:s3:::APPROVED_BUCKET","arn:aws:s3:::APPROVED_BUCKET/*"],"Condition":{"Bool":{"aws:SecureTransport":"false"}}}
  ]
}
```

An operator must independently check effective permissions, including other
attached policies and bucket principals; this template is not proof of isolation.
With two pre-created synthetic namespaces, require owner A's credential to get,
put and delete A's test objects but receive authorization denial on B's known test
object/list/write/delete and on bucket configuration changes. Use an independent
AWS permission test; the adapter's client-side owner refusal is not an IAM test.
Do not treat missing-object 404 as evidence of authorization denial. Keep test
object names/content synthetic; never use real account or recovery identifiers.

Connection diagnostics use existing gates: masked local configure_memory_cloud
provisioning remains source-CLI only, encrypted owner profile, operator real-contact
authorization, explicit owner consent, and MemorySyncAPI status/result. Status GET
is local only; configured availability does not prove authentication or IAM.
After approval, the first bounded sync checks bucket controls/expected ownership
and authenticated head/schema/history. Record result/category/reference/revision/
pending/conflict only; no credentials, payloads, upstream bodies or HTTP wire logs.
An expired credential, wrong owner, invalid bucket control or failed signature
must preserve local state and fail closed. A credential failure must not trigger
provisioning/recovery/key rotation automatically. Packaged provisioning currently
requires the operator's source management CLI; no browser credential field exists.

Synthetic-only live acceptance, AFTER authorization and independent key recovery:

1. Create two isolated canonical synthetic accounts and separate owner profiles.
   Export/retain their approved recovery material and trusted checkpoint separately
   from the provider. Keep OpenAI disabled and all real financial data excluded.
2. Save one verified synthetic memory locally; consent to encrypted sync; run a
   bounded upload. Independently inspect that objects are ciphertext with AES256
   SSE and owned prefixes, never SQLite/WAL/SHM or document files.
3. Restart a second synthetic vault with the same account identity and independently
   recovered owner key/latest checkpoint. Enable download explicitly; authenticate
   and retrieve the same memory using local Ollama. Require owner B rejection.
4. Make an incremental local update and observe the next minute worker tick.
   Stop with a pending edit and verify bounded final upload or durable pending state.
5. Disconnect network, update/correct locally, restart offline and prove retention
   of encrypted pending changes. Reconnect and verify acknowledged publication.
6. Force two stale-head concurrent edits. Require conflict preservation and explicit
   confirmed recovery; no silent overwrite. Inject a truncated download/corrupt
   object and an interrupted/lost-ack upload; require no partial index mutation,
   correct retry/acknowledgement and unchanged local verified data.
7. Delete/reset/expire a memory and propagate tombstones. Reconcile a stale replica
   and old authenticated snapshot against the trusted checkpoint; require no
   resurrection. Test bounded explicit pruning only on synthetic objects.
8. Record exact lifecycle/ownership/recovery results, object/request counts and cost
   within the approved limit. Keep evidence and existing backups. Removing the
   synthetic test bucket/objects is a separate approved action, not automatic cleanup.

Current record: real provider AWAITING APPROVAL; synthetic wire/mock tests only.
Private cloud use and a production readiness claim remain blocked by real IAM/
cost/retention acceptance and separately recoverable keys/checkpoints.

## Local/LAN request protection

_Moved from `docs/ABUSE_PROTECTION.md` on 2026-12-03._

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

_Moved from `docs/UPLOAD_RESOURCE_LIMITS.md` on 2026-12-03._

**Integrated status — 2026-10-15:** M14E streamed-byte and parser CPU/time/memory/document limits are in deployed M15 3932f391 and covered by the frozen regression gate. Preserve actual stream enforcement/fingerprints; safe 413/parser responses remain mandatory. Current runtime availability and individual OCR prerequisites are separate acceptance items. [Matrix](PROJECT_STATUS.md).

Post-audit private temporary-storage hardening is development source only; the
M14E limits themselves are deployed as stated above. Uploads and OCR protect a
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
| `ALFRED_UPLOAD_CONNECTIONS` | 16 | Native Waitress connection limit; four task threads |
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

_Moved from `docs/FAMILY_INVITATION_THROTTLING.md` on 2026-12-03._

**Promotion reconciliation — 2026-10-15:** M14 invitation/session/CSRF/consent protections are incorporated in deployed M15 3932f391. The development-only slice note below is historical. family.0004 was applied during M14 deployment, resetting historical financial sharing OFF while preserving relationships. Normal-account invite/revoke/visibility acceptance is still pending. [Matrix](PROJECT_STATUS.md).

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
The original slice was development-only. It is now incorporated in deployed M15; future source promotions remain separately controlled operations.

## Loan diagnostic privacy (M14F)

_Moved from `docs/LOAN_DIAGNOSTIC_PRIVACY.md` on 2026-12-03._

**Integrated status — 2026-10-15:** M14F safe current errors, logging/persistence and historical response filtering are in deployed 3932f391. Do not restart M14F because a dated development note reports no live promotion. Preserve safe categories/reference IDs and parser budgets; real document acceptance remains separate. [Matrix](PROJECT_STATUS.md).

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

Validation uses synthetic data and isolated SQLite/media only. Focused M14F:
19 tests passed. Final focused cleanup/retry gate: 36 passed, 0 failures/skips,
19.551 seconds. Affected backend gate: 192 passed, 0 failures/skips, 112.330
seconds (before the final cleanup-metadata producer filter; covered by the final
36 and subsequent combined gate). Chrome: 4 passed, 0 skipped, 51.461 seconds;
driver-backed success confirmed. System checks and migration-drift checks pass.
Final combined M14: 297 backend tests passed, 0 failures/skips, 243.888 seconds,
including all 19 M14F and 31 M14E cases plus family migration rehearsal. Final
Chrome: 10 passed, 0 failures/skips, 113.447 seconds; driver-backed success true.
Combined evidence and remaining release scope are in the security readiness report.

Evidence: `F:\ALFRED_DEV\isolated-tests\m14f-*`. Earlier failed test runs are
retained: the initial focused test expected pagination incorrectly; the first
Chrome run used the wrong in-memory harness and an off-screen click; the next
run relied on a filename in the now-filtered diagnostic display. Corrected
checks verify the actual saved closure on the Loans page. No unresolved failure
from these checks remains. No private/live document was used.
