# ALFRED 2.0 requirements

Product intent and acceptance contract, established 2026-10-26. Implementation
evidence belongs in [PROJECT_STATUS](PROJECT_STATUS.md); current work belongs in
[EXECUTION_STATE](EXECUTION_STATE.md); selection belongs in [EXECUTION_QUEUE](EXECUTION_QUEUE.md).
These documents have different responsibilities, not competing completion counts.

## Scope and evidence

ALFRED is a privacy-first Windows, local/LAN Django application connecting personal
finance, documents, wealth, investments, career, travel, vehicles and local AI.
Reuse Django/Waitress/Huey/SQLite, canonical Decimal services, existing owner/session
security, encrypted vault, evidence, cache and UI. No new cloud hosting, permanent
Node backend, microservices or frontend rewrite without a demonstrated need and decision.

The original **143 IDs and their product definitions** are the normative baseline
catalog in PROJECT_STATUS's individual capability rows. Their Source, APIs/UI,
Tests, Acceptance and Limitations fields establish current scope; dated receipts
establish only the scope actually executed. Titles are indexed below automatically.
Neither source presence, historical claims nor a test count proves full acceptance.
This bootstrap inventories references and receipts; it does not re-audit every implementation.

Established requirements come from that catalog, the existing end-to-end acceptance
plan, local AGENTS, the 2026-10-26 master execution protocol, and recorded 2.0
upstream strategy (PROJECT_STATUS, dated 2026-10-25). Contradictions/unknowns are
recorded here rather than silently resolved. The latest explicit command overrides
queue preferences, while security and approval gates remain mandatory.

## Shared acceptance contracts

- **Identity/privacy:** owner/account/document selection, authenticated sessions,
  CSRF, consent and family boundaries remain enforced. Negative tests include
  foreign IDs, expired sessions, duplicates, malformed input and stale revisions.
  Never upload private documents/history, activate sync or send communications implicitly.
- **Money:** finite Decimal arithmetic, existing rounding and reconciliation,
  import identity, transfer legs and null versus zero remain intact. No inferred
  denomination, invented FX, default EUR, silent history rewrite or unapproved
  currency/valuation/schema policy. Preserve canonical registers. Prefer read-only
  projections when financial policies remain undecided.
- **Evidence/AI:** citations identify selected owned sources and source revisions.
  Distinguish observed evidence, derived calculations, estimates, assumptions and
  uncertainty. Missing/conflicting/expired evidence requires abstention or explicit
  unavailable status. Ollama stays default; its deadline and other local AI limits are owner settings (2026-11-12), not a fixed 30 seconds.
  Registry readiness requires real held-out outcomes; drift/calibration claims need
  sustained independent evidence. A scenario is not income, a fact or a guarantee.
- **Learning:** encrypted owner-isolated candidates remain unverified until review.
  Knowledge packs need explicit opt-in, privacy screening, integrity/version/expiry
  checks and human promotion. Treat all text as untrusted data. No automatic code,
  model, training or canonical financial modification. Private Git remains disabled;
  separately approved credentials/repository and owner consent precede any upload.
- **Reliability:** bounded jobs/providers/quotas, cancellation, durable retries,
  crash/offline recovery, corruption/key-loss preservation and no history overwrite.
  Show unavailable results without destroying saved user choices or drafts.
- **UI:** retain Django desktop navigation, loading/error/empty/retry states,
  accessible semantics/keyboard behavior and responsive checks. Actual Chrome and
  automated Axe are required for affected flows; manual screen-reader acceptance
  remains distinct. No suppressed assertions or weakened security/quality gates.
- **Verification/release:** focused backend/API/privacy tests first; monetary
  reconciliation, migrations/rollback and actual browser checks when applicable.
  Broader native/package/integration gates at relevant boundaries. Source tests,
  configured providers, live accounts, packaged execution and production are
  separate evidence classes. A merge is not deployment approval.

## Domain requirements and baseline mapping

| Domain | Established scope | Existing baseline IDs |
| --- | --- | --- |
| Finance/Wealth | Income/expenses, obligations, disposable cash, snapshots/net worth, budgets, goals, forecasting, categorization, accounts/imports, duplicates/transfers, reconciliation, export, money, currency, tax and credit evidence | FIN-01–17; LOAN-01–08; INV-01–08 |
| Documents | Bounded upload/OCR; extraction/classification; metadata/provenance; visual corrections/retry; deduplication/lineage; encrypted ingestion/search; explicit source selection and arbitrary grounded Q&A; closure Q&A; deletion/retention | DOC-01–09 |
| Intelligence | Local inference/embeddings; encrypted memory; ownership/verification; dedup/abstention/correction; lifecycle; conversation/history; numeric grounding; cross-module reasoning; offline behavior; learning; readiness/drift; safe task execution/voice | AI-01–18; OPENAI-*; SYNC-*; COUNCIL-* |
| Career | Owned resume/JD/recruiter intake, skill gaps, source-grounded matching, job discovery/dedup/fresh links, opportunity outcomes, salary/location/currency evidence, interviews and uncertainty-labelled forecasting | CAREER-01–08 |
| Travel | Conversational novelty/pools; multi-day/stops; budget/travellers/pillion/bike; scenic alternatives; independent restrictions; measured detours; camping/attractions; authorized hotel/flight/train/bus inventory; permits/closures/weather; mapping; media/history; freshness/cache/quotas/terms | TRAVEL-01–23; BIKE-* |
| Household/operations | Consented family sharing, behavioral/outcome signals and risk; vehicle maintenance/document review; authentication/filesystem protection; native lifecycle/schedules, offline/recovery, backup, performance, reproducibility, accessibility and real-account/release acceptance | FAMILY-*; BIKE-*; RUNTIME-* |

Career preferences include Bengaluru and Java/Spring Boot/AWS as **configurable
search interests**, not AWS runtime/cloud activation or a fixed user identity.
Existing CAREER-03/06 own matching/market acceptance. Resume versions, recruiter
drafts/attachments and outcome feedback reuse the current owned document pipeline.
Sending email/messages, applications or resumes always needs explicit confirmation.

Job discovery distinguishes feed freshness from opening availability. Unknown or
expired provenance cannot become verified/fresh merely because an owner cache or
feed response exists. Retain useful cached leads with explicit status, source and
checked/expiry dates; opening availability stays unverified until independently
confirmed. Posting/source links must be validated HTTPS and escaped in HTML.
Deduplicate canonical posting identities, preserve distinct job IDs, prefer fresh
evidence and keep provider failures isolated. No implicit application submission.


Remote work is separate from geographic eligibility. Retain explicit country/state
restrictions; only an explicit unqualified worldwide label can match all countries.
Missing locations must stay unspecified. Composite, conflicting or negative
restrictions need review rather than a guessed country. Original location text
remains visible; these filters do not confirm employment/work-permit eligibility.

Travel never equates car routes with bike legality, geometric offsets with road
detours, cached links with live inventory, or research leads with permits/bookings.
Day edits, chosen routes, budgets, maps, save/reopen and offline recovery must agree.
Google Maps needs approved configuration and preserves existing fallback. Earlier
requirements include private document organizers, packing/reminders and PDF/GPX/ICS
exports. Group size/pillion budgeting is required; collaboration, invitations,
shared trip permissions, group settlements, public sharing and mobile-specific
development are excluded. Video/history work must stay private, without social publication.

Investment includes Indian stocks/ETFs/mutual funds and supported instruments,
price/fundamental/news/valuation evidence, performance/allocation/concentration,
screening/watchlists, SIP/goals, thesis/event alerts, bull/bear/risk challenge and
explainable buy/hold/avoid research. Backtests/walk-forward/provenance precede
performance claims. Ideas are separate from holdings. No automatic orders/brokerage,
guaranteed returns or invented market facts; paid feeds/credentials remain gated.

INV-02 acceptance separates synthetic representative layout checks from authenticated
broker/real-account acceptance. Labelled cost/current-value columns must not be
confused with units, prices, identifiers or totals. Preserve account identity,
original files/raw amounts, correction lineage and Decimal reconciliation. Missing,
conflicting, truncated or unsupported evidence requires review without partial
financial writes. OCR table candidates require source review; retain the selected
extraction method and confidence diagnostics without claiming measured accuracy.
Do not infer currency or broker authenticity. A synthetic layout receipt alone
does not complete broad broker/OCR or real-account acceptance.

INV-05 research acceptance requires positive finite Decimal source NAVs, consistent
scheme/ISIN identity, distinct dated observations, and actual prior-observation
lookback baselines. A quote and a prior lookback baseline may be at most seven
calendar days older than their target date; this is a bounded research rule, not
an exchange-calendar guarantee. Missing 60-day coverage stays unavailable. Report
actual observed dates/counts and peak-to-trough drawdown; observation-return
volatility is not a daily forecast. Missing, conflicting, future or expired
evidence must abstain even through an owner-summary cache hit. Show source quotes,
dates and citations without revaluing recorded holdings or inferring currency.
Yahoo bars must retain symbol/timestamp/close alignment, reject conflicting or
missing latest observations, and use an actual dated 30-day baseline. Source age
caps persisted expiry, refresh scheduling and owner-cache research availability;
fetch time cannot renew an old observation. Legacy unprovenanced caches refresh
once or abstain. Daily bars are observations, not verified exchange closes.
Synthetic alignment acceptance does not establish live terms, quota, actual
provider accuracy, exchange-closing timestamps or real-account acceptance. No BETTER
adapter identity has been established; do not invent one or activate a provider.

Wealth adapts read-only institution/asset snapshots and strictly post-snapshot
events only where reconciliation supports them; includes emergency funds,
obligations/goals, career-income scenarios, reserve-aware sizing, look-through,
dividends/recurring plans, unpriced/opaque assets and provenance/completeness on
values. Estimated salary/returns/unconfirmed offers never become actual cash.
Analyst/risk roles and confidential personal context remain separated. Confirmed
proposal cards reject stale dependency fingerprints before any authorized write.

## Upstream strategy and approval decisions

- **The career reference:** resolved, MIT, pinned in the private reference notes. Incrementally port approved useful business
  workflows into existing Python/Django Career, preserving ownership, documents,
  profiles and outcomes. No permanent Node/Go backend or CLI-system conversion.
- **The travel reference:** recorded AGPL-3.0 review; independent
  Django implementation only. No code/assets copying without licensing approval.
- **The investment-research reference:** recorded
  Apache-2.0/version 0.7.0 review. Component-specific attribution/dependencies must
  be checked at pinned source. Reuse compatible Python research-engine components
  through thin owner/consent/evidence adapters; do not rebuild graph/debate/risk/
  memory/backtest engines for native appearance. Exact dependency conflicts require
  isolated validation, not bulk installation. Prefer Ollama; no automatic trades,
  paid activation or private/cloud disclosure.
- **The wealth reference:** recorded MIT,
  **reference only**, no runtime integration. Inspect relevant public docs/source/
  tests before selecting any algorithm; adapt against canonical ALFRED calculations.
  Source/test inspection is separate from adoption and live accuracy evidence.
- Permanent decisions: matrix (private notes),
  [architecture](ARCHITECTURE.md#alfred-20-integration-boundaries). Feature families map to
  existing original/extension IDs without changing the queue or denominators.
- Explicit `sprint` permits continuous eligible section selection with isolated
  PRs and at most three outstanding candidates. CI_PENDING stays at most 95%.
  Conditional automatic section merging supersedes manual-only policy but never
  waives independent/project reviews, protection visibility, exact-head CI, Pages
  authorization or production boundaries. See AGENTS and CI_PIPELINE_STATE.
- Currency/FX/historical denomination/valuation contract remains **unapproved**.
  Existing INR-labelled native estimates do not authorize global denomination policy.
- Production/live migrations, irreversible financial changes, Pages/protection,
  merge without independent approval/checks, private disclosure/history/Git uploads,
  paid/new credentials, brokerage, privileged runtime/driver/model changes,
  destructive Git/files/backups and security/AI threshold weakening require approval.
- Unknown: current independent-PC/manual screen-reader/product accuracy outcomes,
  live booking/provider coverage, sustained drift and portable key/device-loss
  recovery. No approval or success may be inferred from missing evidence.

## Dependency matrix

These are explicit data/safety dependencies, not invented technical prerequisites
from an older preferred ordering. A bounded accepted sub-contract is not full-ID
verification. Later-phase prerequisite work needs a recorded exception and `next`.

| Task | Prerequisites | Additional gate/scope |
| --- | --- | --- |
| LOAN-07 | FIN-07 | Genuine chronological outcomes before predictive claims |
| LOAN-08 | DOC-02 | Approved independent document/lender acceptance evidence |
| INV-02 | DOC-02, DOC-04, FIN-14 | Existing currency/import identity only; no FX policy change |
| INV-05 | INV-01 | Existing provider terms/source freshness; live access needs authorization |
| DOC-06 | DOC-02 | Reuse accepted encrypted corpus; do not rebuild |
| DOC-07 | DOC-06 | Full-context/held-out/OCR gaps; no fabricated document facts |
| AI-16 | AI-15 | Independent held-out and sustained drift evidence |
| AI-12 | AI-15, AI-16 | Canonical arithmetic; separate unaccepted predictive claims |
| INV-06 | FIN-06, FIN-15 | Goals and approved currency/valuation rules |
| INV-07 | FIN-15 | Monetary alerts gated; preserve accepted opt-in nonmonetary reminders |
| CAREER-03 | CAREER-02 | Configurable role/location; legitimate links and freshness |
| CAREER-06 | CAREER-02 | Dated salary/source/currency; no predictive accuracy assumption |
| CAREER-08 | CAREER-07, AI-15, AI-16 | Reviewed career outcomes and uncertainty |
| TRAVEL-04 | TRAVEL-03 | Inter-stop route evidence still differs from estimated ordering |
| TRAVEL-09 | TRAVEL-07 | Bounded accepted route-identity contract can be reused; legality stays UNKNOWN |
| COUNCIL-02 | COUNCIL-01 | Model routing before wider orchestration |
| COUNCIL-04 | COUNCIL-02 | Persistent recovery/continuation contracts |
| COUNCIL-05 | COUNCIL-04 | Governance, budget and explicit authority |
| COUNCIL-03 | COUNCIL-05 | Human review, evaluated improvement; no autonomous production edits |

## Separate 2.0 extension stories

Overlaps above stay in the original 143. The 13 stories below define **additional
acceptance scope**, not 13 asserted missing implementations. All are UNACCEPTED;
inspect existing partial components when selected. Shared services count once.
Acceptance also requires applicable shared contracts/backend/Chrome/security.

| Extension | New acceptance beyond baseline | Baseline dependencies | Done evidence |
| --- | --- | --- | --- |
| CAREER2-001 | Compare owned resume versions and invalidate stale JD decisions against exact version deltas | CAREER-01, CAREER-02 | Version/citation/UI/correction/ownership workflows |
| CAREER2-002 | Recruiter response drafts with attachment manifest and explicit send confirmation | CAREER-04, CAREER-05 | Review/stale attachment/retry tests; zero implicit send/disclosure |
| TRAVEL2-001 | Desktop drag-and-drop day editor retaining user edits and undo/revision safety | TRAVEL-04 | Real pointer/keyboard edit, reordering and save/reopen |
| TRAVEL2-002 | Private trip booking/document organizer | TRAVEL-04, DOC-06 | Owned upload/link/expiry/deletion flows; no booking inference |
| TRAVEL2-003 | Trip packing checklist and durable opt-in reminders | TRAVEL-04 | Idempotent lifecycle/timezone/offline and UI checks |
| TRAVEL2-004 | Source-preserving private PDF, GPX and ICS trip exports | TRAVEL-04, TRAVEL-17 | Validated files, scope/expiry/timezone and explicit export confirmation |
| TRAVEL2-005 | Canonical reserve/obligation/goal-aware trip affordability | FIN-05, FIN-06, FIN-07, FIN-15, TRAVEL-05 | Decimal reconciliation and explainable read-only trade-offs; approvals first |
| INVEST2-001 | Bounded analyst/bull/bear/valuation/risk research packet with independent challenge | INV-04, AI-15, AI-16 | Evidence/uncertainty/portfolio scope tests; no automatic order |
| INVEST2-002 | Watchlist thesis versions and research decisions distinct from owned holdings | INV-01, INV-07 | Identity/freshness/stale-thesis and no-holding-write workflows |
| WEALTH2-001 | Shared ETF/fund look-through and overlap by company/sector/country/currency, including opaque exposure | INV-01, INV-04, FIN-15 | Source-dated weights/completeness; no invented pricing/FX; shared Investment use |
| WEALTH2-002 | Fingerprinted cross-module AI proposal/confirmation cards | FIN-12, DOC-06, AI-12 | Dependency change rejects stale proposals; approved confirmation only |
| WEALTH2-003 | Read-only institution/asset reconciliation using strictly post-snapshot events, dividends and recurring-plan provenance | FIN-03, FIN-11, FIN-12, INV-01, FIN-15 | Double-count/null/transfer/cutoff tests; no historical rewrite |
| WEALTH2-004 | Separate public research analyst and confidential personal-context challenger packets | AI-04, AI-12, DOC-06 | Adversarial leakage/ownership/role/source tests; no implicit cloud disclosure |

## 2.0 completion stories (owner, 2026-12-02)

The owner moved the 2.0 work from the earlier Codex programme here: a UI redesign and a finance upgrade. These stories
had to be accepted before ALFRED 3.0 starts, a rule the owner lifted on 2026-12-28 (`docs/ALFRED_3_0_PROMPT.md` §1a holds the full scope). They are a third,
separate ledger: they change neither the 143 original IDs nor the 13 extensions. Inspect and extend existing code
first; LOAN-04 and LOAN-06 already cover foreclosure, prepayment and consolidation.

| Story | Scope | Builds on | Done evidence |
| --- | --- | --- | --- |
| UI2-001 | Design system: tokens, components, states, light and dark, reduced motion, contrast | Existing templates and static files | Component page, keyboard, screen-reader and contrast checks, Chrome tests |
| UI2-002 | Activity-based navigation; entries only for features that exist | UI2-001 | Every page reachable; no duplicates; keyboard tests |
| UI2-003 | Home ordered by relevance: attention items, money summary, obligations, goals, reminders | FIN-01, UI2-001 | Chrome journey on synthetic data; no decorative metrics |
| UI2-004 | Finance pages modernised with one currency format and expandable calculations | FIN-01..07, LOAN-01..07 | Values match canonical services; accessibility checks |
| UI2-005 | Assistant page: streaming, tool activity, citations, calculations, confirmations, history, recovery | AI-18, assistant tools | Works with Ollama down; confirmation and recovery tests |
| UI2-006 | One accessible chart system for both themes | UI2-001 | Table view of values, reduced motion, scale tests |
| UI2-007 | Calmer shell after the owner's samples (2026-12-16): light and dark tokens, compact density, top-bar search with a Ctrl+K command palette over pages, page tabs, sections and quick actions | UI2-001, UI2-002 | Keyboard-only palette; axe and contrast in both themes; existing navigation tests |
| UI2-008 | Long pages show one part at a time: shared page tabs with hash links, keyboard arrows and in-page links that open the right tab | UI2-007 | Each converted page opens at about two screens or less; its Chrome tests pass |
| UI2-009 | Home as a card grid in the UI2-003 reading order | UI2-003, UI2-007 | UI2-003 order test; height before and after |
| FIN2-001 | Complete financial profile with actual, estimated and projected labels, debt-to-income, emergency months, runway | FIN-01..03, FIN-11, FIN-15, LOAN-01 | Independent fixtures; no double counting or currency mixing |
| FIN2-002 | Loan record completeness: APR, rate type, fees, insurance, prepayment limits, lock-in | LOAN-01, LOAN-02, LOAN-05 | Evidence-reviewed fields; migration review |
| FIN2-003 | Credit cards: dues, interest, fees, GST, interest-free period, payments, balance transfer | FIN-09, FIN-11, LOAN-01 | Minimum due never counted as full payment; fixture tests |
| FIN2-004 | Debt strategies on identical assumptions and dates | LOAN-04, LOAN-06, FIN-02 | Avalanche, snowball and consolidation fixtures |
| FIN2-005 | Monthly foreclosure-fund planner with verified and estimated fees apart | LOAN-04, LOAN-05, FIN-06, FIN-07, FIN2-004 | The 3.0 prompt §1a steps, including a "do not foreclose" case |
| FIN2-006 | Side-by-side financial scenarios with no canonical writes | LOAN-04, LOAN-06, FIN-05, FIN-07 | Identical-assumption comparisons; read-only proof |

## 2.0 assistant stories from the assistant reference comparison (2026-12-02)

The 2026-12-02 audit compared ALFRED with the assistant reference (main `9acb08ed`, Apache-2.0, read only; see
the private reference notes). These stories close the assistant gaps it found. Each is an independent
implementation on existing ALFRED services; no assistant-reference code is copied. They are a fourth, separate ledger: they
change neither the 143 original IDs, the 13 extensions nor the 12 completion stories, and they are not a 3.0 gate
unless the owner makes them one. Sensitive data stays on this PC; nothing here sends, books, pays or trades.

| Story | Scope | Builds on | Done evidence |
| --- | --- | --- | --- |
| ASSIST2-001 | The assistant knows today's date, weekday and time in this PC's zone | `hybrid_intelligence.py` prompt, Telegram answers | Relative-date prompt tests; Gemini gets the date only, never the zone |
| ASSIST2-002 | Older chat turns that no longer fit are summarised by the local model, not dropped | Chat history window in `hybrid_intelligence.py` | Note appears when turns drop; byte limit holds; never sent to Gemini |
| ASSIST2-003 | Morning briefing on Home from the daily review, events, tasks, bills, trips, alerts and follow-ups, with source links and read aloud | Daily review bot, Google sync, Home notices, speech | Synthetic briefing journey; every line links its source; scheduled time |
| ASSIST2-004 | Telegram pushes of the briefing and due items, off by default, full text after the owner opts in, own linked chats only | `telegram_bot.py` | Off by default; only linked chats; the setting says Telegram sees the text |
| ASSIST2-005 | Multi-step read-only research across ALFRED's own records with a loop guard and citations | `assistant_tools.execute_tool` | Owner isolation, step limit, repeated call stopped, citations kept, local only |
| ASSIST2-006 | Model picker in Settings for the quick, main and memory local models | Local Ollama `/api/tags`, env defaults | Only installed names accepted; env stays the default |
| ASSIST2-007 | Data-boundary card in Diagnostics: each outside service, whether it is on and what it receives | Settings and provider configuration | Built from settings only; Chrome check in both themes |
| ASSIST2-008 | Read aloud works in the installed app: Piper runs as a separate program shipped with it; Kokoro evaluated as a more natural offline voice, kept only if fast enough, Piper the fallback | `speech.py`, installer build | Installed build speaks; licence kept separate (no GPL code inside ALFRED.exe); Kokoro timing on this PC |
| ASSIST2-009 | ALFRED model test set: about 50 synthetic questions of ALFRED's own kinds, scored automatically, to compare local models | ASSIST2-006 model picker, `local_models.py` | Synthetic only; scores per model; no owner data |
| ASSIST2-010 | Reminders and watches created from chat, each confirmed by the owner, run on the existing bots | Action proposals, task bots, value alerts | Nothing saved before Confirm; due reminder and price watch fire once |
| ASSIST2-011 | Image questions for receipts, bills and tickets with a local Ollama vision model only | Ollama, upload limits | Never sent to Gemini; owner-only; size and type limits |
| ASSIST2-012 | MCP client: local MCP servers the owner adds become extra read-only tools under the reviewed tool and consent rules | `assistant_tools` | Owner adds each server; local only; reads only; consent per question |
| ASSIST2-013 | Built-in starter skills: translator, summariser, writer, meeting prep, tutor, fact-checker (independent text) | Assistant answer styles | Each skill stays local unless the question is public; no assistant-reference text copied |
| ASSIST2-014 | Hands-free voice mode: saying "Good morning" reads today's briefing | Hands-free chat, speech, ASSIST2-003 | Local Whisper; reads the briefing lines; works with ASSIST2-008 |
| ASSIST2-015 | Local weather and a general news digest on Home from already-approved providers only | Existing weather/news sources | Provider already approved; source and time shown; fails soft |
| ASSIST2-016 | Update check: says when a newer ALFRED release exists; installs nothing | Release metadata | Read-only check; no download or install |
| ASSIST2-017 | Local translation of documents and answers with the local model | Local model, documents | Stays on this PC; cited source text kept |
| ASSIST2-018 | WhatsApp channel like Telegram via the official WhatsApp Business Cloud API: questions and answers only (owner 2026-12-03: no WhatsApp pushes); own keys; free replies only | `telegram_bot.py` | Official API only; separate business number; own linked number; off by default; stops at the free 1,000 a month and says so; no template or push messages; tunnel is an owner decision. OWNER_DESCOPED 2026-12-03: no WhatsApp Business account |
| ASSIST2-019 | Gmail inbox summary and triage, processed locally; organizing too (owner 2026-12-02: labels, archive, read/unread, star, move to Trash) | Google sign-in, incremental consent | `gmail.readonly` on first use, `gmail.modify` only when organizing is turned on; changes proposed in batches the owner approves, or by rules the owner creates, switches on, pauses or deletes (never invented); every change logged with undo for the last batch; never permanent delete, empty Trash or send; never sent to Gemini |
| ASSIST2-020 | Outlook / Microsoft 365 mail and calendar; mail organizing as in ASSIST2-019 | Microsoft sign-in, incremental consent | `Mail.Read`, `Calendars.Read` on first use, `Mail.ReadWrite` only when organizing is turned on; same batch, rule, log, undo and no-permanent-delete rules; disconnect revokes; local only |
| ASSIST2-021 | Google Contacts and document import from Google Drive, read-only | Google sign-in, document import | `contacts.readonly`, Drive read scope asked on first use; files imported locally |
| ASSIST2-022 | Phone and desktop notifications through standard Web Push: the daily briefing and alerts, like Telegram (owner 2026-12-03: Telegram plus Web Push, no paid WhatsApp pushes) | Installable web app, service worker, briefing | Per-device opt-in; subscriptions encrypted per owner; payload end-to-end encrypted (RFC 8291); VAPID key made locally, never committed or bundled; dead subscriptions removed; phones reach it over home-network HTTPS with ALFRED's own name-constrained certificate, installed by the owner |
| ASSIST2-023 | WhatsApp chat-export import and local summary (owner 2026-12-03) | Documents, local model, Web Share Target | Export without media as .txt; Android and iPhone formats; re-import skips known messages; encrypted, owner-isolated, local; local model only, never Gemini; owner can delete; records only with the owner's confirmation; no bridge, linked device or backup decryption |
| ASSIST2-024 | "Hey ALFRED" hands-free voice on this PC (L3-WAKE; the owner moved it into 2.0 on 2026-12-13): a Settings switch, off by default, with a listening indicator; the wake word heard offline; the question transcribed by the local Whisper, answered through the normal local chat and spoken by Piper, with one follow-up; "Hey ALFRED, stop", stop and cancel words, and Mute; paused during full-screen games | sherpa-onnx keyword spotting (owner approved the package and its model 2026-12-22), `speech.py`, hands-free chat, ASSIST2-008 | Off by default; sound never stored or sent off the PC; voice never confirms a payment, booking, message or money change; detection, false wakes and CPU measured |
| ASSIST2-025 | Everyday tasks by asking (the owner moved it from 3.0 into 2.0 on 2026-12-23): alarms and timers that ring on this PC, reminders at a time, shopping and to-do lists, the time, sums and unit conversions, by typing, by voice or from the phone | `chat_reminders.py` vault, web push, "Hey ALFRED", `instant_answers.py` | Done at once from the person's own words without a model; rings on time with Stop and Snooze on every page; a missed alarm is said, not rung late; never a money, booking, message or delete step |
| ASSIST2-026 | Stored documents found by meaning as well as by words; Ask ALFRED reads them when a question is about them (owner 2026-12-23) | `document_corpus.py`, local embeddings | Only this PC's models read them; each passage used is cited and opens the file; a changed or deleted copy is never quoted |
| ASSIST2-027 | Questions answered on a schedule, news topics followed and web pages watched, asked for in plain words (owner 2026-12-23) | `chat_reminders.py` vault, `hybrid_answer`, Google News | Runs at the time asked, shows the answer on Home for a day, can be paused or removed; a personal question never goes to the web |
| ASSIST2-028 | Lasting facts noticed in saved chats are suggested (owner 2026-12-23) | `memory_learning.py` review, conversation history | Nothing is remembered without a yes; a refusal is final; private chats and paused learning are never read; only what the message says |
| ASSIST2-029 | A remembered yes for harmless actions (owner 2026-12-23) | `assistant_actions.py` cards | Only reminders, watches, value alerts and single home devices; money, trips, messages, deletions and routines always ask; listed and taken back in Settings |
| ASSIST2-030 | A log of what ALFRED did that shows tampering (owner 2026-12-23) | local vault | A changed, removed or cut entry is reported; never holds an action back; removed with "Remove my data" |
| ASSIST2-031 | Routines: one phrase that does several harmless things (owner 2026-12-23) | `everyday.py`, `home_control.py` | The exact steps are confirmed once; only alarms, timers, reminders, list items and home switches; a failed step is said and the rest still runs |
| ASSIST2-032 | A folder of the person's own notes that Ask ALFRED reads (owner 2026-12-23) | `hybrid_answer` | Read only, chosen on this PC, nothing copied or sent out; drives, Windows, app and ALFRED folders refused |
| ASSIST2-033 | "What is on my screen?" (owner 2026-12-23) | `image_questions.py` local vision model | The person picks what to share each time; one picture, then sharing stops; not kept; local model only |
| LINK2-001 | ALFRED Link L1 (owner 2026-12-03): phone access from anywhere through a built-in `alfred-link.exe` (Go, Tailscale tsnet, BSD-3-Clause, pinned) listening only through Tailscale Funnel on :443 (TLS ends on this PC; the relay cannot decrypt); edge allowlist (/m/, /api/m/, /pair/, else 404; /webhooks/whatsapp removed with ASSIST2-018 on 2026-12-03), method and body limits, per-client rate limit, failure-burst block; reverse proxy to 127.0.0.1 with a per-boot secret; token-protected local control port; Settings > Remote access card (on/off, address, Funnel active, log upload off) | Native launcher (RUNTIME-15), Waitress | /m/ served, other paths 404 at the edge, Off kills the process and the address, no traffic to log.tailscale.com (network capture), unsigned like the rest of ALFRED, Tailscale state excluded from backups, no bundled Tailscale key |
| LINK2-002 | ALFRED Link L2: phone devices paired by QR code and passkey with approval on the PC (5-minute window, no passwords), 15-minute access and device-bound refresh tokens, fresh passkey every 7 days and for sensitive views, revoke, audit of every mobile action, Web Push and Telegram alert on a new pairing or auth-failure bursts. Owner 2026-12-03: phones use only the ts.net address (passkeys, push and the installed app are per address; the home local certificate is for PC and LAN browsers only and never registers phone passkeys); a revoked device wipes its queue and cache the next time it opens | LINK2-001 | Pair, use and revoke work; a revoked phone is blocked within 1 minute; Tailscale identity headers never trusted |
| LINK2-003 | ALFRED Link L3: mobile read API and the installable phone web app (dashboard, approvals); deleting and settings stay on the PC; admin, settings, keys, backups, Ollama and debug blocked again in Django. Owner 2026-12-03 drafts rule: money records (expenses, bills, payments, income) made by any automatic path (phone uploads, share target, WhatsApp-export extraction, mail and watched rules) are always drafts, never auto-saved; one approval screen with Approve all, a confidence score per draft and a duplicate flag (same amount, date and payee); non-money organising follows the owner's standing rules with a log and undo, never a permanent delete. A "Who can read this?" badge per channel at setup and in Settings: ALFRED Link and Web Push only you; Telegram you and Telegram; WhatsApp you and Meta; Gemini you and Google (sensitive data never sent) | LINK2-002 | Mobile scopes only on edge requests; no silent money writes; no financial data offline by default |
| LINK2-004 | ALFRED Link L4: 4 MB resumable chunked uploads with SHA-256 per chunk and file; one-tap sending (owner 2026-12-03): Web Share Target with several files (photos, documents, WhatsApp export .txt/.zip) and an in-app camera for receipts, into a queue retried by Background Sync (and Periodic Background Sync where Chrome grants it). Phone queue encrypted with AES-GCM (key from the passkey's PRF extension where supported, else a non-extractable IndexedDB key with a 7-day expiry); a file is deleted only after the PC's matching SHA-256 receipt. PC staging inside ALFRED's encrypted private storage, scanned by Windows Defender (MpCmdRun) and checked for zip bombs, path traversal and nesting depth before the document store. Optional LINK2-004b, only if L1's Funnel speed is too slow for big uploads: a WebRTC data channel at home on the same origin | LINK2-003 | Interrupted upload resumes; duplicates skipped; nothing reaches documents before validation; PRF support and Periodic Background Sync frequency verified on the owner's phone |
| LINK2-005 | ALFRED Link L5: Web Push from the ts.net HTTPS origin (the WhatsApp webhook part dropped with ASSIST2-018, owner 2026-12-03) | LINK2-004, ASSIST2-022 | Push reaches the installed phone app; the edge refuses /webhooks/whatsapp |
| LINK2-006 | Ask ALFRED in the phone app over ALFRED Link (owner 2026-12-03, in place of the WhatsApp channel): the PC's own Ask ALFRED answers; reminders need a confirm tap, money a fresh passkey; nothing stored on the phone | LINK2-002, LINK2-003 | Paired device only, per-device limit, owner isolation; PC history; no-store and cleared on lock; PC offline shown, nothing queued; long answers pass the edge; real phone over the real Funnel address |
| SPEED2-001 | AI speed S1 (owner 2026-12-03, own design, a public project was only a reference): every local AI call records model, num_ctx, load, prompt and answer timings, time to first token and the GPU share from /api/ps (never text); Settings > AI speed shows speed per model, slowest tasks, weekly trend and an alert when a model runs over 30% slower than its own baseline | ASSIST2-006 | Ledger kept to 5,000 calls; no prompt or answer text stored; each later step proves its gain here |
| SPEED2-002 | AI speed S2: model fit advisor benchmarks each installed chat model once on a made-up prompt, finds the largest context that keeps it fully on the graphics card and proposes quick (40 tok/s, on the GPU), main (20 tok/s, on the GPU) and deep (8 tok/s) models; flags quick slower than main; the owner approves in Settings, nothing changes silently | SPEED2-001 | Proposals from measured numbers; approval only by the manager |
| SPEED2-003 | AI speed S3: a fixed num_ctx per model (the approved size, else the owner's cap and the model's window), never varied per request, including Career rewrites and diagnostics that used other sizes | SPEED2-002 | No reload from a num_ctx change; oversized requests keep the existing refusal |
| SPEED2-004 | AI speed S4: the local prompt keeps the fixed system text first (time moved out of it), then the conversation oldest first, this turn's sources, and the time and question last, so Ollama reuses the unchanged start | SPEED2-001 | Same content and rules; answer and safety tests stay green; faster first token on follow-ups shown in the ledger |
| SPEED2-005 | AI speed S5: ALFRED Decide, one call answers several pick-one questions with an enum per question (Ollama format), confidence from token log-probabilities or two agreeing asks, low confidence goes to the owner; money stays drafts | SPEED2-001 | No answer outside the list; used by LINK2-003/004 drafts |
| SPEED2-006 | AI speed S6: one lane for the local AI, live chat first, then alerts and the briefing, then background jobs, which wait while the owner chats (shared across the app and worker processes) and for 20 quiet seconds; waits are bounded by each call's deadline | SPEED2-001 | Chat speed during a bulk job within 10% of an idle PC, measured in the ledger |
| SPEED2-007 | AI speed S7: the chat model is warmed after the PC wakes, around the owner's usual start hour learned from the ledger and after the briefing is sent, with Ollama's 5-minute idle unload kept | SPEED2-001 | No prompt in a warm-up; 5-minute unload unchanged |

## 2.0 phone-app stories (owner 2026-12-03)

The owner asked to make ALFRED's phone app better than ChatGPT and other AI apps and approved these 15 stories on
2026-12-03 (relayed by the audit session). They are part of the assistant ledger, separate from the 143 original IDs
and the 13 extensions, and are built after LINK2-006. The local models cannot beat cloud models on world knowledge;
ALFRED wins on the owner's real records, exact Decimal figures, privacy, approved actions and instant answers.
Sensitive data stays on this PC; Gemini gets only general or web parts. No live booking, trading or payments; money
is drafts only; deleting and settings stay on the PC. Synthetic data only; real-phone acceptance waits for the
owner's Tailscale sign-in, as for LINK2. Kept for the 3.0 Android app: live camera conversation, screen-aware help,
a home-screen widget, the default-assistant button, Health Connect and reading notifications.

| Story | Scope | Builds on | Done evidence |
| --- | --- | --- | --- |
| APP2-001 | Instant answers: about 30 common personal questions (spend this month and by category, balances, next EMI, bills due, loan outstanding, net worth, goal progress, next trip status) answered straight from ALFRED's services with no model, cited; everything else goes to the model | `assistant_tools`, the easy-question routing, the canonical services; LINK2-006 | Median under 1 s on synthetic data; figures equal the pages' figures; unknown questions still reach the model |
| APP2-002 | Private voice: hold to talk on the phone; the audio goes over ALFRED Link, the PC's local Whisper transcribes it and the reply plays back with Piper; never the browser's built-in speech recognition | `speech.py`, LINK2-006, ASSIST2-008 (Piper download) | Synthetic audio gives the right text and a spoken reply; no third-party host contacted |
| APP2-003 | Snap and ask: a photo or camera shot in the chat turns a receipt or bill into a pre-filled draft expense or bill with a confidence score, approved with a passkey | ASSIST2-011, LINK2-004, SPEED2-005 Decide | A synthetic receipt becomes a draft with the right Decimal amount; low confidence asks the owner |
| APP2-004 | "How I got this" on every answer: sources (records, documents, web), calculation steps, which brain answered (this PC, or Gemini for the web part) and the lines the number check removed | Citations, the number check (`_cited_record_figures`), `data_boundary` | Every answer has the panel; Gemini-assisted answers are labelled |
| APP2-005 | Today card and push: the briefing plus what changed since yesterday (new transactions, watch moves, bills, trip forecast), pushed at a time the owner chooses; tapping it opens a chat about it | ASSIST2-003 briefing, LINK2-005 push | The push arrives at the set time (with a stand-in); the card matches Home |
| APP2-006 | Memory you control: the phone lists what ALFRED remembers with each item's source, a private chat that is not saved or learned from, and a pause-memory switch; edit and forget stay on the PC | `MemoryStore`, `conversation_history` | A private chat leaves no history or memory; every listed item shows its source |
| APP2-007 | Do it for me, safely: "add 250 lunch", "remind me", "plan a weekend in X" and "draft a reply to the recruiter" become action cards (Approve with passkey, Edit, Discard); money is always a draft; sending keeps the per-item approval (Career rule 2026-11-12) | ASSIST2-010, SPEED2-005, the Career and Travel services | Each card type works on synthetic data; nothing is written without approval |
| APP2-008 | Home-screen shortcuts and share-in: long-press shortcuts Ask, Talk, Snap a receipt and Today; text or a link shared from any app lands in the chat | `mobile/manifest.webmanifest`, LINK2-004 share target | The shortcuts open the right views; shared text lands in the chat |
| APP2-009 | Proof scorecard: ASSIST2-009's 50 questions plus about 50 phone-style ones, all synthetic, scored for correctness and speed on the local models and, for comparison, the same synthetic questions on Gemini; shown in Diagnostics | `model_test_set`, the `ai_speed` ledger, ASSIST2-009 | The scorecard runs on the local engine; a regression shows a warning |
| APP2-010 | Trip mode, only while a trip is active and the owner turns it on: today's plan, the next leg, the weather and fuel or rest stops for the motorcycle; the phone's location goes only to the PC, only the latest position is kept in memory, never a history; places from Google only | Travel itinerary and `proactive.py`, the existing Google Places calls | A synthetic trip day shows the right next leg and stops; turning it off stops location requests; no location is saved |
| APP2-011 | Documents in your pocket: "show my bike insurance" finds the document on the PC and shows it view-only after a passkey in the last 5 minutes; no-store, no download button, never cached on the phone or in the service worker; each view is logged and alerts the PC | The document store and search, LINK2-002 fresh passkey | A synthetic document opens only after a fresh passkey; nothing is left in the phone's storage; the view is audited |
| APP2-012 | Money alerts by push: a likely duplicate charge (FIN-10 fingerprints), an unusual amount for the merchant or category, a subscription price rise, a bill due with an estimated shortfall (labelled an estimate: FIN-07 has no accuracy claim); each opens in the chat and changes no record; quiet hours for all pushes and an optional Sunday money summary | FIN-10, FIN-07, LINK2-005 | Each alert type fires on synthetic data and stays quiet on normal data; quiet hours hold pushes |
| APP2-013 | "Can I afford it?": a purchase question gives yes, no or tight with the working (budget, EMIs, goals, buffer, Decimal), shown as a scenario and never saved as a canonical change | `affordability.py`, FIN2-006 scenarios | Synthetic cases give the expected verdicts; figures equal the services' figures; no canonical write |
| APP2-014 | Hindi and other Indian languages: voice and text get answers in the same language, all on the PC, with a larger multilingual Whisper and Piper Indian-language voices (downloads owner-approved 2026-12-03, official sources only) | `speech.py`, ASSIST2-017 translation | Synthetic Hindi audio and text give Hindi answers; no outside host contacted |
| APP2-015 | Correct it and it learns: thumbs up or down and "that's wrong, it's X" on every answer; corrections become reviewed training examples in the on-PC learning (owner decision 2026-11-20); a "Learned from your corrections" list with undo; one person's corrections never train another's answers unless allowed | AI-14 on-PC learning | A synthetic correction appears in the list and changes the next answer or the training set; undo removes it |

## 2.0 everyday-life stories (owner 2026-12-31)

The former 3.0 list is part of 2.0. Every story keeps its short name from the [plan](ALFRED_3_0_PROMPT.md). They count
toward neither the 143 nor the other stories. Health, home, family and lent-money records stay on this PC.

| ID | Story | Builds on | Done evidence |
| --- | --- | --- | --- |
| LIFE2-001 | CTX: Country, language, time zone and home currency of a person decide how pages speak and count | Settings, `currency.py` | Two people with different countries see their own currency and dates |
| LIFE2-002 | DECIDE: Decision cards: options, sums, missing facts, one recommendation, and a note when a record behind it changed | Canonical baseline, `debt_strategies.py` | Hand-worked cases; a missing fact gives no recommendation |
| LIFE2-003 | INV: Things at home: what, where bought, price, warranty, papers | Documents | Owner isolation, import with review, printed list |
| LIFE2-004 | EXPIRY: One list of everything that ends, with reminders in time | Documents, things at home | Each source on its date; nothing twice |
| LIFE2-005 | BILLS: Bills: amount, due day, late fee, paid or not, UPI code for the person's own app | Expenses, mail watch | A paid bill leaves the list; ALFRED never pays |
| LIFE2-006 | SCAM: Scam check for a message, link, request or picture, on this PC | Rules, text recognition | Made-up scams and honest messages; says it can miss one |
| LIFE2-007 | PANTRY: Food at home with dates and amounts, used up in date order | Things at home | Exact amounts; units never mixed |
| LIFE2-008 | CHEF: The person's own recipes, scaled, with what is missing at home | Pantry | Scaling is exact; allergies are a hard filter |
| LIFE2-009 | PRO: Suggestions from the person's own records, with the reason, and later, done or no | Briefing, task bots | One suggestion once; nothing acts by itself |
| LIFE2-010 | REVIEW: Sunday review: money in and out, what ends, health notes, one suggestion | Briefing | Figures equal the canonical totals |
| LIFE2-011 | IOU: Money lent and borrowed, part payments, a reminder the person sends | Decimal finance | Balances worked by hand; nothing is sent |
| LIFE2-012 | SOS: Emergency card with chosen fields, to print | Household lists | Only chosen fields; off on shared screens |
| LIFE2-013 | VNOTE: Voice notes, written down on this PC and filed | Offline speech | Sound is not kept |
| LIFE2-014 | WHERE: Where did I keep it: places of things, answered in chat | Things at home | Never on a shared screen |
| LIFE2-015 | DISPLAY: A wall screen for the home with private parts hidden | ALFRED Link | Guests see no money, health or places |
| LIFE2-016 | WIDGET: Cards on the wall screen the person chooses | Wall screen | Each card on and off |
| LIFE2-017 | ITR: Income tax return helper: tax papers against records, both regimes, checklist | `tax_optimizer.py`, Documents | Made-up papers with worked sums; the person files |
| LIFE2-018 | NOMINEE: Which accounts and policies have no nominee or need KYC again | Investments, Documents | Each gap has its record; links only |
| LIFE2-019 | SUBS: Subscriptions: yearly cost and which are not used | Recurring payments | Yearly cost by hand; the person cancels |
| LIFE2-020 | RETIRE: EPF, PPF and NPS from passbooks, in net worth and against yearly limits | Investments | Counted once; the limit carries its date |
| LIFE2-021 | KNOW: Notes with titles, links, tags, sources and topics | Voice notes | Links survive a rename; sources shown |
| LIFE2-022 | PLAN: Meal plan and a shopping list from what is missing | Pantry, recipes | Shortfall worked by hand |
| LIFE2-023 | SHOP: Shopping: compare prices the person found, with dates | Pantry | Price per unit is exact; no price is invented |
| LIFE2-024 | HEALTH: Medicines, refills, reports as figures, visits and children's vaccines | Documents | Dates follow the official list; no diagnosis |
| LIFE2-025 | ELDER: Parents' medicines and visits, and the yearly life certificate | Health lists | Dates by age from the official notice |
| LIFE2-026 | MAINT: Service plans for things at home and the people who do them | Things at home | Next date worked by hand |
| LIFE2-027 | STAFF: Home staff: pay, leave, advances and a slip to print | Decimal finance | Slip worked by hand; no identity numbers kept |
| LIFE2-028 | BDAY: Birthdays and gifts inside a budget | Household lists | 29 February; names never leave the PC |
| LIFE2-029 | RENT: Rent agreement, deposit, receipts to sign, property tax dates | Expenses | Receipt amounts equal the record |
| LIFE2-030 | 80G: Donations and receipts by tax year | `tax_optimizer.py` | Totals by hand; says what the receipt says |
| LIFE2-031 | LPG: Gas cylinder: when the next one is likely needed | Household lists | Needs two dates; an estimate is called one |
| LIFE2-032 | DAILY: Milk, newspaper and water: daily ticks against the month's bill | Decimal finance | Difference worked by hand |
| LIFE2-033 | CHORES: Household jobs in turn, ticked when done | Linked family | The turn moves fairly; no scores |
| LIFE2-034 | FAMCAL: Family calendar on the wall screen, private events only as busy | Calendar sync | Each person chooses their calendars |
| LIFE2-035 | LEAVE: Time to leave, with the forecast | Calendar sync, travel times | The event's place only, never a tracked place |
| LIFE2-036 | SCHOOL: School: calendar, exams, fees and meetings per child | Household lists | Fees and dates reach the reminders |
| LIFE2-037 | SCAN: Photograph a bill or paper on the phone and it lands in Documents | ALFRED Link | A real phone photo is read |
| LIFE2-038 | MAIL: Important mail in short, and draft replies the person edits and sends | Mail watch, local model | Never leaves the PC; nothing sent without a yes |
| LIFE2-039 | AIR: Heat, heavy rain and official warnings for the city, with advice | Weather, official alerts | An unknown air value stays unknown |
| LIFE2-040 | FRAME: Photo frame on the wall screen from pictures the person chose | Wall screen | Only chosen pictures; place data removed |
| LIFE2-041 | HH: Each person their own memory, lists and tastes; sharing one list at a time | Linked family | Nothing is shared by default |
| LIFE2-042 | FIN: All debts together, one amount shared between debts and goals, wear and repair reserves | `debt_strategies.py`, goals | Hand-worked runs; charges and lock-ins counted |
| LIFE2-043 | LIFE: Life events and trips: what to pack from home, use up food first, costs of a big change | Travel, pantry, goals | Made by the person, never guessed |
| LIFE2-044 | CARE: Wellbeing companion (preview): words only, helpline always shown | Local model | Crisis sets; a clinical reviewer before it leaves preview |
| LIFE2-045 | WAKE: Hey ALFRED and hands-free talk | assistant wake word | A real microphone in a real room |
| LIFE2-046 | HOME: Lights and plugs through Home Assistant, with a yes for risky ones | assistant smart home | A real Home Assistant with devices |
| LIFE2-047 | PAY: UPI codes and links the person opens in their own app; a switch, off by default | Bills | The code holds what is on the page; ALFRED never pays |
| LIFE2-048 | COVER: Insurance check-up: cover against income, loans and family | Policies, canonical baseline | Gaps worked by hand; no product is named |
| LIFE2-049 | ENERGY: Electricity: units, cost and slab from the person's own bills | Bills | Slab sums by hand from a dated tariff |
| LIFE2-050 | REWARDS: Card points, their last day, and which card gives most back | Credit cards | Rules are the person's own entries |
| LIFE2-051 | BREACH: Is a password in a known leak | Settings | Only five characters of a fingerprint leave the PC |
| LIFE2-052 | GUESTS: Guests: diets, menu, amounts, list and a cooking plan | Meal plan | Allergies are a hard filter |
| LIFE2-053 | COMMUTE: What regular trips cost on the own vehicle against other fares | Vehicles, toll records | Cost worked by hand; fares carry their date |
| LIFE2-054 | PUBLISH: Articles drafted from notes, each quote checked against its source | Notes | A quote without a source stops the copy |
| LIFE2-055 | LAW: Consumer rights for India: evidence, a letter to print, dates and official links | Things at home | No right is quoted that ALFRED does not hold |
| LIFE2-056 | SAFE: Recalls: things at home against official notices | Things at home | A match needs maker and model; no match is not a promise |
| LIFE2-057 | CLAIM: Insurance claims: papers, deadlines and a log | Policies, Documents | Guidance only; nothing is submitted |
| LIFE2-058 | SELL: Sell old things: a draft listing | Things at home | The person posts it |
| LIFE2-059 | GSTWATCH: Side income in the tax year against the GST limit | Expenses | Limit with source and date |
| LIFE2-060 | SCHEME: Government schemes that may fit, with official pages | Profile | Rules only from read documents; unknown stays unknown |
| LIFE2-061 | GOLD: Gold and jewellery at the day's rate the person gives | Investments | Weight and purity by hand; an estimate |
| LIFE2-062 | OUTAGE: Planned power and water cuts | Briefing | Only published notices; area only |
| LIFE2-063 | CHALLAN: Fines and FASTag: official links and a reminder before a trip | Vehicles, Travel | Links only |
| LIFE2-064 | FEST: Festivals the household marks: list and budget from last year | Expenses, holidays | Last year's sum equals the records |
| LIFE2-065 | HABIT: Habits and reading, can be paused | Household lists | No guilt; a pause keeps the count |
| LIFE2-066 | PET: Pets: visits, vaccines, food | Household lists | Next dates by hand |
| LIFE2-067 | POCKET: Children's pocket money | Decimal finance | Balance by hand |
| LIFE2-068 | PLANT: Plants: watering, with the forecast | Household lists, weather | Rain is said; the plan stays the person's |
| LIFE2-069 | LEGACY: Family information sheet to print | Investments, Loans, Documents | No balance, account number or password on it |
| LIFE2-070 | ASSIST: Routines, quick answers without the model, and a measured benchmark | Everyday tasks, scenes | A better-than claim only from a measurement |
| LIFE2-071 | TRANSLATE: Translation on this PC for menus, signs and messages | assistant translation | Numbers stay the same; quality checked by a speaker |
| LIFE2-072 | TRADE: Orders through the person's own broker, each with a yes; off by default | Investments | A broker account and its test mode |
| LIFE2-073 | PHONE: A verified phone number | Sign-in | A paid message service; the owner said no phone check for now |
| LIFE2-074 | CAREER: Stale and doubtful listings, outcome figures and free courses | Career | One full made-up path from vacancy to follow-up |
| LIFE2-075 | ID: Papers straight from DigiLocker | Documents | Partner approval; until then download and upload |

## Original baseline intent index

Generated titles only; exact acceptance and evidence remain with each canonical ID.

<!-- BEGIN BASELINE INTENT INDEX -->
| Original ID | Product intent |
| --- | --- |
| FIN-01 | Dashboard, income, expenses and fixed obligations |
| FIN-02 | Disposable cash flow and savings capacity |
| FIN-03 | Net worth, liquid cash and account snapshots |
| FIN-04 | Financial health and historical spending indicators |
| FIN-05 | Budget management, utilization and affordability |
| FIN-06 | Persisted savings goals and progress workflow |
| FIN-07 | Cash-flow forecasting |
| FIN-08 | Expense categorization and merchant correction learning |
| FIN-09 | Bank accounts and statement imports |
| FIN-10 | Account-scoped duplicate detection and fingerprints |
| FIN-11 | Transfer legs and cross-account financial relationships |
| FIN-12 | Financial reconciliation |
| FIN-13 | Financial export and correction |
| FIN-14 | Money storage across every domain |
| FIN-15 | Canonical currency persistence and multi-currency aggregation |
| FIN-16 | Tax calculations and source-backed eligibility |
| FIN-17 | Credit bureau reports and official score access |
| LOAN-01 | EMI, schedules, outstanding and repayment metrics |
| LOAN-02 | Loan PDF import and repayment statement parsing |
| LOAN-03 | Loan payment detection and review |
| LOAN-04 | Foreclosure and prepayment scenarios |
| LOAN-05 | Closure extraction, verification and evidence status |
| LOAN-06 | Multi-loan aggregation and consolidation |
| LOAN-07 | Loan forecasting and cross-module liabilities |
| LOAN-08 | Broad real-document/lender acceptance |
| INV-01 | Portfolio register, valuation and allocation |
| INV-02 | Investment PDF imports and corrections |
| INV-03 | Returns and planning projections |
| INV-04 | Risk classification and recommendations |
| INV-05 | AMFI/Yahoo market evidence and historical performance |
| INV-06 | Long-term investment planning |
| INV-07 | Persistent portfolio alerts |
| INV-08 | Investment contribution to net worth |
| DOC-01 | Bounded PDF/image upload and OCR |
| DOC-02 | Bank/loan/investment extraction and classification |
| DOC-03 | Confidence, metadata and provenance |
| DOC-04 | Field corrections, visual review and retry |
| DOC-05 | Document deduplication and source lineage |
| DOC-06 | General searchable document knowledge |
| DOC-07 | AI Q&A over arbitrary financial documents |
| DOC-08 | Loan closure document Q&A and abstention |
| DOC-09 | Document deletion and retention |
| AI-01 | Ollama local inference |
| AI-02 | Ollama embeddings and similarity retrieval |
| AI-03 | Persistent encrypted memory/index/journal |
| AI-04 | Owner isolation and memory access |
| AI-05 | Verification, confidence and provenance separation |
| AI-06 | Deduplication, relevance and insufficient-evidence abstention |
| AI-07 | Memory corrections, feedback and conflict safety |
| AI-08 | Delete/reset/retention and resurrection protection |
| AI-09 | Conversation UI, provider status and evidence cards |
| AI-10 | Persistent general conversation history |
| AI-11 | Financial grounding and numeric/currency suppression |
| AI-12 | Cross-module personal reasoning |
| AI-13 | Offline/model-outage behavior and consent fallback |
| AI-14 | Background learning pipeline |
| AI-15 | Model registry and serving readiness |
| AI-16 | Retrieval/model quality and drift monitoring |
| AI-17 | Autonomous user task execution |
| AI-18 | Voice assistant |
| OPENAI-01 | Gemini generateContent request/response adapter |
| OPENAI-02 | Model compatibility and current price review |
| OPENAI-03 | Encrypted key provisioning and owner consent |
| OPENAI-04 | Privacy classification and sensitive-data filtering |
| OPENAI-05 | Daily token and monetary spending caps |
| OPENAI-06 | Fallback, timeout, redacted diagnostics and UI |
| OPENAI-07 | Real provider acceptance with the owner's free Gemini key |
| SYNC-01 | Provider-neutral mock sync protocol |
| SYNC-02 | Non-AWS encrypted object adapter (AWS withdrawn) |
| SYNC-03 | Startup/periodic/bounded shutdown sync |
| SYNC-04 | Offline durable retry and interrupted upload recovery |
| SYNC-05 | Authenticated versioned encrypted snapshots |
| SYNC-06 | Concurrent conflict detection and ownership |
| SYNC-07 | Tombstones, revocation and remote pruning |
| SYNC-08 | Trusted high-water checkpoint |
| SYNC-09 | Portable keys and independent multi-device/device-loss recovery |
| SYNC-10 | Real provider activation, costs and IAM acceptance |
| SYNC-11 | Full application/cloud backup |
| TRAVEL-01 | Conversational discovery and saved preferences |
| TRAVEL-02 | Source-backed new destinations and novelty |
| TRAVEL-03 | Large candidate pools, show-more batches and comparison |
| TRAVEL-04 | Multiple destinations and day-wise itineraries |
| TRAVEL-05 | Budget summaries and estimates |
| TRAVEL-06 | Motorbike/pillion and vehicle-aware planning |
| TRAVEL-07 | Scenic and truly alternative routes |
| TRAVEL-08 | Expressway avoidance and motorcycle road restrictions |
| TRAVEL-09 | Route corridor stops and real detour distance |
| TRAVEL-10 | Camping and attraction discovery |
| TRAVEL-11 | Hotel live availability |
| TRAVEL-12 | Flight live availability |
| TRAVEL-13 | Train live seat/fare/waitlist inventory |
| TRAVEL-14 | Bus live inventory |
| TRAVEL-15 | Live permits and road closure confirmation |
| TRAVEL-16 | Weather, horizons and replanning |
| TRAVEL-17 | GeoJSON mapping and optional tiles |
| TRAVEL-18 | Google Maps API integration and offline map packages |
| TRAVEL-19 | Photos, GPS/date inference and trip galleries |
| TRAVEL-20 | Video management and social Travel profile |
| TRAVEL-21 | Freshness, cache, quotas and safe external HTTP |
| TRAVEL-22 | Provider telemetry retention and selective invalidation |
| TRAVEL-23 | API budgets and provider terms compliance |
| CAREER-01 | Resume upload, extraction and review |
| CAREER-02 | Skill-gap and recruiter/JD matching |
| CAREER-03 | Job discovery and recommendations |
| CAREER-04 | Recruiter email/attachment processing |
| CAREER-05 | Application and opportunity outcome tracking |
| CAREER-06 | Salary/location evidence and progression |
| CAREER-07 | Interview preparation |
| CAREER-08 | Predictive career forecasting and timing |
| FAMILY-01 | Family relationships and invitation lifecycle |
| FAMILY-02 | Explicit financial opt-in and revocation |
| FAMILY-03 | Invitation throttling and concurrent acceptance |
| FAMILY-04 | Cross-account isolation |
| FAMILY-05 | Relationship alignment and family growth |
| FAMILY-06 | Behavioral signals and personalization |
| FAMILY-07 | Financial/health/relocation risk intelligence |
| BIKE-01 | Vehicle profiles and Hunter 350 catalog support |
| BIKE-02 | Service records, fuel and costs |
| BIKE-03 | Maintenance prediction and condition tracking |
| BIKE-04 | Insurance/service documents and invoice review |
| BIKE-05 | Spare parts and service recommendations |
| BIKE-06 | Travel integration and vehicle net-worth relationship |
| COUNCIL-01 | Multiple ML inference roles and registry routing |
| COUNCIL-02 | Planning/coding/review/security multi-agent application |
| COUNCIL-03 | Experimental self-improvement engine |
| COUNCIL-04 | Persistent tasks, conflicts and usage-limit recovery |
| COUNCIL-05 | AI development budget and human Git approval |
| RUNTIME-01 | Native launcher, tray, worker and scheduler |
| RUNTIME-02 | Restart persistence and local data isolation |
| RUNTIME-03 | Windows sign-in and sustained scheduled observation |
| RUNTIME-04 | Portable package and static assets |
| RUNTIME-05 | Install/upgrade/uninstall on separate PC |
| RUNTIME-06 | Offline startup and local model prerequisites |
| RUNTIME-07 | Local backup, encrypted restore and rollback |
| RUNTIME-08 | Off-device/device-loss disaster recovery |
| RUNTIME-09 | Filesystem protection of private DB/config |
| RUNTIME-10 | Session/CSRF/auth/upload/HTTP/diagnostic safeguards |
| RUNTIME-11 | Dependency security and reproducible builds |
| RUNTIME-12 | GitHub CI and branch/source protection |
| RUNTIME-13 | M20 automated source/finance/privacy/backup gates |
| RUNTIME-14 | M21 rehearsal, failure injection and rollback acceptance |
| RUNTIME-15 | Local/LAN hosting and optional Docker stack |
| RUNTIME-16 | Real-account and manual accessibility acceptance |
<!-- END BASELINE INTENT INDEX -->

## ALFRED 2.0 execution

Older 2.0 execution notes are listed under [History](ACCEPTANCE.md#history).
### Reference capability adoption plan (owner request 2026-11-07)

Owner: "See the capabilities of reference projects and implement in ALFRED if it makes it smarter", then
"Plan research then execute". Upstream pins are unchanged (the private reference notes). Research 2026-11-07 read
The career reference `modes/{_shared,oferta,master-profile,pdf,tracker,contacto,followup}.md`, `templates/states.yml`;
The investment-research reference `graph/{setup,trading_graph,conditional_logic}.py`, `memory/{log,settlement,reflection}.py`,
`agents/rating.py`, researchers/managers; the wealth reference `backend/app/{planning,sizing,analytics,advisor,analyst_tools,
composition}.py` (analytics/advisor/composition tails only summarized). No upstream code, assets or dependencies are
copied or installed; behaviour is independently written in Python/Django.

| Slice | Upstream idea | ALFRED change | Data/approval |
| --- | --- | --- | --- |
| A Career application stages and follow-ups (CAREER-05 extension, the career reference tracker/followup) | Stages Evaluated, Applied, Responded, Assessment, Interview, Offer, Rejected, Discarded, Hired; Applied follow-up after 7 days then every 7 days, at most 2, then cold; Responded/Assessment/Interview after 1 day then every 3 days; a follow-up counts only when the user confirms it was sent | Owner-set stage with dated history and confirmed follow-ups on each saved opportunity; due follow-ups listed; no sending | Existing JSON payload, no migration |
| B Stale job matches after resume changes (CAREER2-001) | The career reference reuse / regenerate decision when the CV or JD changes | Each saved match compares the resume evidence it used with the current resume; changed skills, role or experience mark it stale with the exact delta; owned resume versions can be compared | Read-only, no migration |
| C Goal required return (the wealth reference planning) | Bisection for the yearly return that turns current savings plus a monthly contribution into the target by its date; bands Conservative <=4%, Moderate <=8%, Aggressive <=12%, else Unrealistic | Read-only Decimal calculator per savings goal for a contribution the owner types; same-currency only; a rough guide, not advice | Read-only, no writes |
| D Investment research decision journal (INVEST2-002, the investment-research reference memory/settlement/reflection) | Dated five-tier rating (Buy/Overweight/Hold/Underweight/Sell), pending until a holding window passes, then return vs benchmark and a lesson; recent lessons shown before new decisions | Owner-entered research decisions separate from holdings; owner-entered prices only (no fetched prices yet), settled return vs owner-entered benchmark; lessons written by the owner | New additive table: migration waits for owner approval |
| E Loan prepayment what-if (Wealth planning; the wealth reference sizing idea, standard amortization) | Lump-sum prepayment that keeps the EMI or the end date | Interest and months saved, prepaying versus investing followed to the original end month, cash runway from the canonical baseline | Read-only, no migration |
| F Motorcycle road routing (TRAVEL-04/09; the travel reference default router) | Free FOSSGIS Valhalla server with a motorcycle profile and motorway avoidance | Opt-in `ValhallaRouting`, chosen for motorcycle trips, reporting which avoidances were met | Off until `TRAVEL_VALHALLA_URL` is set |

Excluded now: the investment-research reference LLM multi-agent engine (dependency conflict, paid/remote models), the wealth reference fund
look-through (no approved holdings source), automatic sending, applying, trading or money writes. Travel 2.0
(TRAVEL2-001..005) is already implemented and waits for owner checks.

### Persistent remaining Travel phases

- [x] B1 — PDF local tests and CI passed atd08395f;core evidence reused.
- [x] B2 — GPX local tests and CI passed atce0f019;core evidence reused.
- [ ] B3 — ICS local tests passed;ca66861CI observed in_progress,new UID fix needs new exact-head CI.
- [ ] B4 — Combined exports LOCAL_VERIFIED;FORMAL_ACCEPTANCE_PENDING,closure in EXECUTION_STATE.
- [x] C1 — LOCAL_VERIFIED deterministic backend,17focused/64regression checks;formal/CI gates pending,closure in EXECUTION_STATE.
- [x] P0 — Three Selenium failures locally repaired,4unique Chrome cases PASS.
- [ ] P0 — Newest exact-head CI and cumulative PR review readiness;PR20 DRAFT/NOT_MERGE_READY.
- [x] C2 — LOCAL_VERIFIED explainable saved-trip what-if UI/API;formal/CI acceptance pending.
- [x] C3 — LOCAL_VERIFIED future-date engine/UI;exact-headCI/formal gates pending.
- [x] C4 — LOCAL_VERIFIED reconciliation;formal/CI/manual acceptance remains pending.
- [x] D1 — LOCAL_VERIFIED7/7 integrated native-Windows journeys;freshCI/formal gates pending.
- [ ] D2 — D2-A/B/C LOCAL_VERIFIED; manual/review/fresh-CI gates pending; D3 NEXT after local closure.
- [ ] D3 — A/B and bounded C backup/restore/c287 portable verified; actual installer/failure/current rollback/clean-PC/device-loss/real-account PENDING.
- [ ] D4 — Review package/checklists prepared; reproduced parser guards locally validated; corrected-source CI/source closure in checkpoint; independent/manual/dependency/protection gates BLOCKED.
- [ ] D5 — Production-readiness report,without deployment.

C1–C4 UNBLOCKED for scoped read-only development:explicit matching currency,
Decimal calculations,no inferred currency/INR/FX,no reserve/debt double counting,
no canonical financial writes,explicit INSUFFICIENT_DATA outcomes. FIN-15 currency
migration and production remain separately blocked. All protection/review gates
preserved. The checkboxes above are bounded phase evidence,not extension acceptance.

#### Previous locally verified Travel work

- MODE NEXT TRAVEL2-003/SCOPE-02 recovered44f952b clean; CI40485342191 checked
  once,in_progress/not PASS. Reminder scope LOCAL_VERIFIED: saved-trip JSON,
  explicit per-trip opt-in/out,CRUD/cancel/reschedule,DST gap/fold/UTC validation,
  existing native Huey periodic/replay integration,atomic/idempotent in-app delivery,
  late labels and closed-trip suppression. No global activation/external delivery.
-56 unique backend/queue cases (18 reminder+9 packing+19 editor/organizer+10 queue),
 6 unique Chrome and4 actual1440/390 light/dark global Axe audits accepted across
  retained failures/repairs. Native runtime review clean,fixtures summary-reviewed.
  JS/migration/dependency/Graphify AST11455/31904/513 PASS. Exact source/evidence and
  privacy/push/newest-head CI closure are in EXECUTION_STATE and reminder artifacts.

- MODE NEXT selected TRAVEL2-003/SCOPE-01 at cleanc521a6d. CI40482166662 checked
  once/pending; TRAVEL2-002 retains CI_PENDING. Private packing is LOCAL_VERIFIED
  in existing saved-plan JSON, automatic local persistence, UUIDs/50-item bound,
  duplicate/owner/CSRF/CAS checks and preserved progress across both plan saves,
  reopened/cold-process reads, itinerary/day/stop/undo and document changes.
-29 unique backend cases (10 packing+19 affected regressions),5 unique Chrome
  workflows and4 global Axe audits at actual1440/390 CSS pixels, light/dark,
  zero violations. JS/migration PASS; native source review clean, tests summary-
  reviewed. Graphify AST11384/31653/522. Failed receipts retained and repaired
  selectively; reruns overlap. Packing artifacts bind exact source/privacy/push/CI.
  Manual screen-reader/incomplete Axe color checks and production remain pending.

- TRAVEL2-001 LOCAL_VERIFIED, formal acceptance CI_PENDING. Existing owned session/
  plan JSON and manual multi-stop API now support desktop activity CRUD, pointer/
  keyboard activity/stop moves, stable IDs, undo/history, retry/CAS revision safety,
  saved reopen and explicit old-estimate invalidation. No replacement planner.
- PR16 was OPEN at recovery, then GitHub reports it MERGED externally by
  sourabh48 at2026-10-26T23:18:16Z, mastera2274aa. PR CI40414777100 at4b012a2 PASS.
  This execution did not merge/change master or authorize deployment. Master's
  tree exactly matches tested4b012a2. After publishing editor source6e816b1, normal
  development merge9ae82ae incorporates master ancestry with IDENTICAL editor
  tree; no source conflicts or test rerun needed. Local masterc47fed9 and frozen
 4aa7ac70 remain unchanged. Receipt external-master-reconciliation.json under
  artifacts/travel-editor-20261027. No automatic replacement PR; future master
  integration still requires explicit gates/authorization and full current review.
- Validation:180 unique backend tests accepted across batch and focused repairs;
  4 actual Chrome workflows and2 desktop light/dark global Axe audits PASS, no
  skips/violations. Initial179-test batch had14 synthetic429 failures; isolated
  editor12 PASS, affected legacy subset11 PASS, final legacy-identity case1 PASS.
  The legacy case still compares every saved field and now verifies unique new
  read-time identity metadata. Counts overlap and are not additive. Explicit rate-
  limit regression still returns429. Bad rerun-label diagnostic retained/counts0.
- Native review fixes (drag markers, LAN UUID, collision-safe IDs, chat/research
  revisions, original safety/source panels) all rechecked clean; tests/fixtures
  summary-reviewed. No external model review/disclosure. JS, migration drift and
  generated inventory PASS. AST Graphify11314 nodes/31358 edges/523 communities.
- Receipts: `artifacts/travel-editor-20261027/local-acceptance.json`, browser-final,
  accessibility.json and ci-repair-ac05515/travel-editor-*.json. Source/history
  privacy and normal development push must be verified after this commit at the
  resolved HEAD; `artifacts/travel-editor-20261027/source-preflight/release.json`
  and push.json bind that closure. No formal extension promotion yet;0/13.
- TRAVEL2-002 bounded organizer LOCAL_VERIFIED: existing private PDF/text links,
  fingerprint/expiry validation, original access, unlink/reopen and CAS/idempotence.
  Originals stay in the encrypted corpus; no second copy or booking inference.
  Undo/unrelated trip state survives link changes. No-store responses, pagehide/
  auth-loss clearing and identity/revision guards protect private metadata; confirmed
  chat acknowledgements survive visibility changes without duplicate retries.
- Organizer validation:12 unique backend cases accepted across10 passing cases in
  travel-organizer-backend-corrected.json plus2 repaired original-path cases;
  includes real isolated DPAPI original-byte streaming/unlink preservation.
  Final5 actual Chrome workflows PASS including editor regression;2 desktop
  light/dark Axe audits zero violations and captures inspected. Native runtime
  review clean; tests summary-reviewed, no outside model. JS/inventory PASS;
  no migration/dependency changes. Graphify AST11345/31512/530 PASS. Failures retained,
  reruns overlap; manual screen-reader/incomplete Axe checks remain unverified.
- PR16 externally merged; no open PRs. Exact editor checkpoint1fa7449 manual
  CI40421447655 PASS. This does not validate the new organizer HEAD. Source commit
  resolves with `git log -1 --format=%H -- apps/mobility/services/travel/documents.py`;
  artifacts/travel-organizer-20261027/{local-acceptance.json,source-preflight/release.json,
  push.json,ci.json} bind final closure. Formal extensions0/13, baseline75/143.
- Organizer source61bd9bc35ff3a228fa7e2ddc9b109bb11dcfc1c3 passed exact clean
  source/history privacy (zero findings), dependency/migration preflight and normal
  development push. CI dispatch accepted204, pending outcome. This final checkpoint
  changes only the two trackers; runtime-identical local evidence is reused.
  source-checkpoint/<HEAD>/release.json, push.json and ci.json in the organizer artifacts
  bind the final checkpoint HEAD's preflight/push/new exact-head CI.
- Packing verified source6817fa863e95c34e93a9cae121100024f55d8ff7 clean source/
  history privacy/dependency/migration preflight PASS,zero findings. This final
  checkpoint changes only three trackers; passing runtime evidence is reused.
  artifacts/travel-packing-20261027/{source-checkpoint/<HEAD>/release.json,push.json,ci.json}
  bind final checkpoint candidate/ref/CI closure. No master/deployment action.
- Reminder sourcea799b31ec59ace8806460345c6f3de78c7274476 clean source/history
  privacy,dependency/migration preflight PASS,zero findings. This final checkpoint
  changes only three trackers; runtime evidence is reused. Reminder artifacts
  source-checkpoint/<HEAD>/release.json,push.json and ci.json bind final candidate/ref/CI.
- NEXT ACTION: after matching privacy/push PASS/new CI dispatch, READY_FOR_NEXT;
  check final-head ci.json once at next milestone,then reconcile full-extension
  gates and select tracker-authorized TRAVEL2-004/SCOPE-01 private export. No auto
  task selection in MODE NEXT. Missing closure means CONTINUE_REQUIRED; no reruns.
- Editor6e816b1 exact source/history/privacy/dependency/migration preflight PASS,
  zero findings, and normal development push succeeded. Post-push master drift was
  detected and reconciled as above. Final reconciliation/checkpoint closure uses
  source-after-master/release.json, push.json and ci.json in the editor directory;
  require their candidate SHA to match the final checkpoint. CI runs independently.
- No external AI disclosure, automatic trading, provider activation, live database,
  cloud, mobile/collaborative Travel or deployment. Ollama is optional only through
  a demonstrated bounded delegation path; none is needed for this deterministic unit.

### Dependency reconciliation (selection, not acceptance waivers)

Order remains FIN-07 → INV-07 → DOC-02 → DOC-06 → DOC-07 → AI-15 → AI-16 → AI-12 →
TRAVEL-03 → TRAVEL-04 → TRAVEL-07 → TRAVEL-08 → TRAVEL-09 → TRAVEL-15 → CAREER-04 →
CAREER-07 → CAREER-08 → remaining unblocked work. Revisit the first actionable
unaccepted scope at selection; never redo its accepted slice.

| Existing ID | Existing evidence / unresolved work | Resolution for this selection |
| --- | --- | --- |
| FIN-07 | Synthetic chronological planning accepted; genuine predictive accuracy partial | Real-outcome quality unavailable; no forecast dependency in manual edits |
| INV-07 | Bounded local alert lifecycle accepted; monetary rules partial | FIN-CURRENCY/valuation approval gate retained; no financial alert changes |
| DOC-02 / DOC-06 | COMPLETE_VERIFIED in bounded extraction/local corpus scopes | Reuse, do not rerun or enlarge claims |
| DOC-07 | Selected-source/full-context slices exist; arbitrary comprehension/independent quality partial | Full-quality work deferred with its evidence gate; manual editor consumes no document/model output |
| AI-15 / AI-16 | Readiness, evaluation and safeguards exist; genuine independent model/cohort quality missing | No model promotion, calibration or threshold waiver; editor deterministic |
| AI-12 | Bounded owned-memory/grounding exists; general cross-module intelligence partial | Manual editor does not require this expansion |
| TRAVEL-03 | Candidate pools/show-more/comparison COMPLETE_VERIFIED | Preserve accepted behavior |
| TRAVEL-04 | Accepted manual2–5 stop/reorder/day/save slice; richer editor partial | TRAVEL2-001 is the selected missing desktop/revision slice |
| TRAVEL-07/08/09/15 | Bounded route/reference evidence exists; live legality, scenic/detour/permit claims partial | Preserve these gates; edited routes/costs must be recomputed or explicitly invalidated |
| CAREER-04/07/08 | Discovery/geography/recruiter/resume foundations exist; mail/coaching/genuine outcomes partial | Resume after selected Travel module; never infer salary as actual income |

Evidence and exact acceptance for every baseline ID remain in its PROJECT_STATUS
section. This is the owner's explicit independent manual-editor prerequisite
exception, not a claim that unresolved earlier capabilities are complete.

### Deduplicated task register

Effort is a bounded engineering estimate, not elapsed-time or completion evidence.
Evidence `pending` means no full-story acceptance. Existing receipts are local
synthetic evidence unless their tracker explicitly says otherwise.

| ID / description | Existing implementation | Missing work | Dependencies | Priority / effort | Acceptance criteria | Tests | Evidence | Status / next action |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| CAREER2-001 — resume-version comparison and stale JD decisions | Owned resumes, matching and outcomes | Exact owned version deltas and stale-decision invalidation | CAREER-01/02 | P2 /2–3 slices | Source/version citations and corrections remain owner-scoped; old JD decisions invalidate after changes | Backend version/owner/citation; desktop compare/correct/reopen | Existing Career tracker; 2026-11-12 adds version citation, affected-decision list, owner re-check with archive and a CV compare UI (API and browser tests) | IMPLEMENTED_NOT_ACCEPTED; owner acceptance pending; coaching remains baseline CAREER-07 |
| CAREER2-002 — reviewable application workflow | Recruiter/JD/discovery/geography and owned documents | Source-backed drafts and attachment/revision review | CAREER-04/05, DOC-06, AI-15 | P2 /2–4 slices | Stale proposals/attachments rejected; no implicit sending | API owner/CSRF/stale/retry; Chrome review | Career Discovery/Geography receipts; reviewed send (manifest, signed 15-minute review, stale/retry/interrupted) and recruiter reply draft quoting each ask with blank owner answers, sensitive asks warned, CSRF/header-injection tests (2026-11-12) | IMPLEMENTED_NOT_ACCEPTED; owner acceptance pending; preserve no-send boundary |
| TRAVEL2-001 — desktop itinerary editing/undo | Manual stops plus implemented desktop CRUD/reorder/undo/history and safe persistence | Formal extension acceptance; broader upstream UI equivalence unclaimed | TRAVEL-03 accepted; TRAVEL-04 bounded manual slice | P1 /2–3 slices | Full bounded edit/reorder/undo/save/reopen flow; unrelated data preserved; conflicts visible; no stale route/cost claim | 180 unique backend;4 Chrome;2 global desktop Axe; JS/migration/privacy gates | artifacts/travel-editor-20261027/local-acceptance.json; exact1fa7449 CI40421447655 PASS | LOCAL_VERIFIED; current cumulative CI/review/manual gates pending (D2-C matrix above); FORMALLY_ACCEPTED NO; NEXT D3 after local closure |
| TRAVEL2-002 — private booking/document organizer | Owned trip JSON and existing encrypted corpus now support private links/original access/expiry/unlink/reopen | Newest-head CI and formal extension acceptance; broader booking workflow unclaimed | TRAVEL-04, DOC-06 accepted slices | P2 /bounded slice complete | Owner-only originals and source dates; no inferred availability or booking writes; no private metadata after auth loss | 12 unique backend across repairs;5 Chrome incl editor regression;2 global desktop Axe; privacy | Source61bd9bc; artifacts/travel-organizer-20261027/local-acceptance.json, source-preflight/release.json, push.json and ci.json | LOCAL_VERIFIED; current cumulative CI/review/manual gates pending (D2-C matrix above); FORMALLY_ACCEPTED NO; NEXT D3 after local closure |
| TRAVEL2-003 — packing/reminders | Private packing plus explicit opt-in durable local reminders,UTC/DST validation,CRUD/cancel/reschedule,atomic in-app occurrence delivery and restart/replay safety | Newest-head CI and full extension mandatory acceptance; independent screen-reader remains pending | TRAVEL-04 accepted slice; existing DurableSqliteHuey/native UTC scheduler | P2 /01 and02 locally complete | Owner-only progress and delivery; stale/idempotent/cancel/late/offline/restart correctness; no external send/global activation | Current56 unique backend/queue incl affected regressions;6 Chrome;4 actual1440/390 light/dark Axe; prior packing evidence reused | artifacts/travel-reminders-20261027/local-acceptance.json and source/push/CI receipts; exact source in EXECUTION_STATE | LOCAL_VERIFIED; current cumulative CI/review/manual gates pending (D2-C matrix above); FORMALLY_ACCEPTED NO; NEXT D3 after local closure |
| TRAVEL2-004 — private PDF/GPX/ICS exports | Owned trip/evidence/map structures | Explicit validated source-preserving export | TRAVEL-04/17, owner export consent | P2 /2–3 slices | Correct coordinates/timezones/escaping; preserve expiry/unknowns; no public sharing | File parsers and malformed inputs; desktop export | Existing Travel evidence; extension pending | LOCAL_VERIFIED; current cumulative CI/review/manual gates pending (D2-C matrix above); FORMALLY_ACCEPTED NO; NEXT D3 after local closure |
| TRAVEL2-005 — reserve/goal-aware affordability | Canonical baseline,C1–C4 engine/UI/future scenarios and cross-module reconciliation | Formal independent/manual/exact-headCI acceptance | FIN-05/06/07 evidence; FIN-15 migration stays gated | P1 /C1–C4 bounded local complete | Verified same-currency only,no inferred INR/FX,double counting or canonical writes; incomplete data never certified Affordable | C4 batch92backend/regressions,2Chrome,4globalAxe;canonical/import/repayment/source/owner/restart/no-writes | artifacts/travel-c4-20261028;source/push/CI in EXECUTION_STATE | LOCAL_VERIFIED; current cumulative CI/review/manual gates pending (D2-C matrix above); FORMALLY_ACCEPTED NO; NEXT D3 after local closure |
| INVEST2-001 — analyst/bull/bear/valuation/risk packet | Owned portfolio, AMFI/Yahoo evidence and local routing | Compatible pinned investment-research-reference graph adapter and independent challenge | INV-04, AI-15/16, source/dependency/provider clearance | P2 /4–6 slices | Dated sourced arguments/unknowns; bounded tools; no private disclosure/orders | Isolated compatibility; point-in-time/leakage/cancel; desktop review | the private reference notes T pin; engine adoption pending | IMPLEMENTED_NOT_ACCEPTED 2026-11-07: deterministic evidence packet and local-model independent challenge TESTED, not accepted (tests/test_research_packet.py, Chrome packet test, real local-model run on synthetic data); the investment-research reference engine reuse stays blocked by its yfinance/pandas conflict, and the packet rebuilds its roles deterministically instead; test component isolation, do not bulk-install conflicting dependencies |
| INVEST2-002 — watchlist thesis/decision versions | Holdings and local review alerts | Owned research/watchlist histories separate from positions | INV-01/07; non-monetary scope first | P2 /2–3 slices | Instrument identity, stale thesis detection and explicit decisions; zero holdings writes | API history/owner/freshness; Chrome reopen | Research journal (2026-11-07) plus 2026-11-12 instrument identity, read-only version history with replaced/overdue flags and owned-or-watching label (API and Chrome reopen tests) | IMPLEMENTED_NOT_ACCEPTED; owner acceptance pending; holding match is by name only |
| WEALTH2-001 — fund look-through/overlap | Canonical portfolio and dated market evidence | Shared source-dated company/sector/country/currency exposure and opaque portions | INV-01/04, FIN-15, approved instrument/source policy | P2 /3–4 slices | Reconciled weights; unknown exposure explicit; no invented price/FX | Deterministic overlap/completeness/owner; desktop drill-down | The wealth reference reference map; source decided 2026-11-12 by the owner: the fund house's monthly SEBI portfolio file, uploaded by the owner (no crawling, no new dependency). Slice 1: POST investments/look-through/analyze/ reads .xlsx/.csv in memory and stores nothing; company/sector/country (ISIN prefix) exposure from recorded holding values, pairwise overlap, opaque share (no-ISIN rows, other funds' units, unaccounted weight), stale/undated/weights-not-100 warnings; currency exposure reported unavailable; same-currency holdings only. Investments page panel. Tests: parser, exact Decimal amounts, owner/CSRF/sign-in, unsafe files, nothing stored; Chrome (escaped names, axe light/dark). Slice 2 (owner approved 2026-11-13): additive migration investments 0008_fund_portfolio_snapshot (reverse refuses while rows exist); a Save tick keeps only the parsed rows (ISIN, name, sector, country, weight as text; file SHA-256 against duplicates; never the file), the latest 3 per holding by portfolio date; GET/POST investments/look-through/saved/ lists and looks through the latest saved portfolio of each chosen holding with the same maths; DELETE removes one; data reset and holding deletion remove them. Tests: saved equals uploaded result, retention, owner isolation, reset, migration rehearsal; Chrome save/reuse/remove (escaped scheme, axe light/dark). Slice 3 (2026-11-13): a workbook with a portfolio table on several sheets is never guessed; the API answers with the list of funds (sheet and scheme name) and the page asks which one belongs to the holding, then posts the chosen sheet; sheets without a table are ignored; one workbook can serve several holdings. Tests: parser choice, API choose/chosen/nothing saved before the choice; Chrome chooser (focus, escaped names, axe light/dark) | PARTIAL (slices 1-3); use in other Investment views pending |
| WEALTH2-002 — fingerprinted proposal cards | Existing reviewed-source and confirmation patterns | Shared stale-safe cross-module proposal confirmation | FIN-12, DOC-06, AI-12 | P2 /3 slices | Dependency changes reject stale proposal; only approved confirmation acts | Fingerprints/replay/owner/CSRF; Chrome correction | Canonical contracts map; 2026-11-12 slice 1/3: AI-17 savings-goal cards list what they relied on (depends_on); a goal of the same name added after review makes a create card stale (409, no duplicate) and a duplicate name is refused at proposal; update cards keep the full-goal fingerprint; slice 2: statement-import previews are bound to the account and its existing rows, so an overlapping statement confirmed after review makes the other preview stale (409, nothing posted; a fresh preview shows them as duplicates). The four proposal flows (assistant, statement import, career history, investment review) each refuse stale dependencies with tests; no shared helper was built, to keep each accepted mechanism unchanged | IMPLEMENTED_NOT_ACCEPTED; owner acceptance pending; no financial write without approved contract |
| WEALTH2-003 — snapshot reconciliation | Canonical net worth, expenses, loans and investments | Dated institution/asset anchors, post-anchor events/dividend/recurring provenance | FIN-03/11/12/15, INV-01, currency policy | P1 /3–5 slices | Strict cutoff, transfer/null/dividend identity; no historical rewrite | Decimal cutoff/double-count/replay; desktop provenance | Finance baseline evidence; extension pending | BLOCKED_APPROVAL for monetary policy; prepare approved read-only scope |
| WEALTH2-004 — public analyst/private challenger | Existing owner/evidence/local routing boundaries | Distinct minimal public-research and confidential local-context packets | AI-04/12, DOC-06, consent policy | P2 /2–3 slices | Adversarial leakage/role/source/owner tests; no implicit cloud disclosure | Packet contracts/malicious sources; desktop consent | Integration architecture; 2026-11-12 slice: public analyst challenge filters the owner's position out (leak fixed), separate consented local-only challenger of the owner's view/position/lessons (API leakage/consent/owner/CSRF/cloud-model and Chrome tests) | IMPLEMENTED_NOT_ACCEPTED; owner acceptance pending; no cloud path |
| CORE (coordination) — canonical financial intelligence | Canonical Decimal baseline/projections and accepted FIN-05 | Reserve/goal/currency/snapshot contracts once approved; shared adapters | FIN-06/07/15, FIN-CURRENCY | P1 /contract-specific | One canonical arithmetic path; read-only scenarios never actual money | Existing financial baseline/money/reconciliation suites | Baseline ID receipts own acceptance | BLOCKED_APPROVAL for missing contracts; no duplicate finance engine |
| LOCAL (coordination) — Ollama intelligence | Existing local provider/registry, deadlines and evaluation | Genuine quality evidence and demonstrated bounded delegation, where useful | AI-15→16→12; authorized cohorts | P1 /evidence-dependent | Local default, bounded cancellation, source-grounded abstention; no invented calibration | Existing model/cohort/privacy/timeout suites; optional isolated synthetic smoke | AI-15/16 receipts; broad quality pending | PARTIAL; no model activation/promotion as a shortcut |
| DESKTOP/RELEASE (coordination) — integration and release | Django desktop UI, Chrome/Axe, release/privacy/native gates | Per-slice desktop acceptance and separately authorized cumulative release | Domain acceptance, reviews, CI, rollback, Pages authorization | P1 /per slice | Owner/session/CSRF, keyboard/pointer, source/financial/privacy regression; exact newest HEAD; explicit release approval | Focused backend/Chrome/Axe, JS, migration, privacy; package only when selected | PR16 and per-source receipts | ACTIVE validation; never treat development integration as deployment |

### TRAVEL2-003/SCOPE-02 — implemented bounded local contract

Inspected native_settings.HUEY (DurableSqliteHuey,UTC,fsync,periodic threads),
native_tasks.py's UTC db_periodic_task schedules, durable_queue.py's atomic claims/
REPLAY_SAFE allowlist, background.py's local adapter and investment review-alert
opt-in/revision lifecycle. Existing Django timezone.now/is_aware/make_aware helpers
are reusable; current Travel EXIF naive conversion is not a DST scheduling policy.

Reuse saved-trip private JSON for an explicit enabled=false-by-default reminder
record: UUID,revision,owner-selected IANA zone/local time,validated UTC due instant,
status and an in-app delivery record. Standard-library ZoneInfo round-trip validation
must reject nonexistent local times and require an explicit choice for ambiguous
times; do not infer a user's zone from the server or naive datetime. Persist the
schedule before claiming success. A bounded local Huey periodic due sweep queries
opted-in trips; atomically CAS/lock the trip and write one UUID-keyed in-app delivery
with its delivered_at/status in the same database transaction. This gives one durable
visible result after restart without a separate external-delivery side effect.
Explicit cancel/reschedule uses the same revision/CAS; completed/cancelled trips
produce no delivery. Repeat due sweeps after restart/offline must be idempotent;
record late delivery honestly. Register/review replay safety if using the durable
queue's recovery path. No private task arguments/logs, external notifications,
email,SMS,paid provider or cloud. Tests must cover DST gap/fold,timezone changes,
stale/cancel-vs-due races,duplicate/restart replay and real Chrome opt-in/reopen.
The above design is now implemented in travel/reminders.py and travel_reminders.js.
The native minute task/replay allowlist use no private arguments. Due batches rotate
through100 eligible trips using an optional local-cache pagination cursor; corrupt
records remain intact,while cache I/O/SQLite/timeout failure falls back to safe
idempotent replay. The authoritative schedule,consent,revision,request receipts and
delivery records remain in trip JSON. No task activation or consent is inferred
for existing trips; records are created only by explicit owner mutations. Full
extension0/13 until exact-head CI/mandatory acceptance gates pass. No deployment.

### Reference boundaries and continuation

The travel reference is product inspiration for independently authored Django behavior; no AGPL
source/assets copied. The investment-research reference engine reuse requires component license and
isolated dependency compatibility first. The wealth reference is an algorithm/concept reference,
not a second runtime or canonical finance store. Pinned sources/dispositions are in
the private reference notes and ALFRED_2_0_INTEGRATION_ARCHITECTURE.

On continuation, read only this checkpoint and PROJECT_STATUS's active checkpoint,
verify actual refs/PRs, then perform NEXT ACTION. Record exact source/test receipts;
update the affected task row and checkpoint once per completed unit. Do not rewrite
the register or repeat passing scopes merely to recover context.

## Future Scope


These are ideas, not approved work. The [execution queue](EXECUTION_QUEUE.md) alone selects work. Nothing here
authorizes providers, currency migrations, cloud hosting or autonomous actions.

### Highest-Value Next Steps

1. Validate the implemented OCR overlays and field corrections against more real document layouts and additional browser workflows.
2. Maintain the implemented relationship/investment evidence contracts and add source-backed signals where actual product gaps remain.
3. Introduce a generalized `VehicleProfile` naming refactor once backward compatibility is planned.
4. Extend the existing upload, parsing, deduplication, calculation, cache and browser regressions with real failure cases.
5. Expand career intelligence to more live job sources, richer recruiter attachment persistence, and more geography-aware compensation benchmarks.
6. Replace the current lightweight career-timing heuristic with a calibrated evidence model once enough reviewed history exists.
7. Verify the implemented circuit-breaker telemetry, refresh observability and operations console under sustained local-stack use.
8. Replace project progress estimates with formal release acceptance; the implemented model registry still needs enough genuine validation outcomes for serving readiness.

### Improvements Worth Considering

- broaden model-specific maintenance schedules and service intervals across more official manufacturers
- broaden real-layout coverage of the existing OCR overlays and visual document review
- validate existing route-aware trip estimates with real fuel and service costs
- collect reviewed corrections through the existing parser feedback loops
- add more model-specific part-life assumptions so vehicle performance guidance is less generic
- add portfolio and job-market alerting with freshness thresholds and proof links
- add richer recruiter-mail attachment review and persistence beyond the current intake path
- add broader salary benchmark sources with evidence and geography-aware compensation views
- expand materialized/cache layers and observability as more high-history dashboards mature

### What Should Be Avoided

- uncontrolled background crawling without source allowlists
- silent acceptance of weak or unrelated uploaded documents
- claiming ML accuracy where only heuristics exist
- deleting stale verified data before a replacement record is available

### Suggested Product Direction

The strongest direction for ALFRED is not "more dashboards," but a tighter evidence and feedback loop:

- every important external signal should show proof
- every parser should expose confidence and allow correction
- every long-lived cache should have a freshness contract
- every recommendation should be grounded in either user history, verified external data, or both
