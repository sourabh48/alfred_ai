# ALFRED execution queue

Generated from canonical status rows and the requirements dependency matrix. Regenerate with
`python scripts/project_execution.py --write`; check without changes using `--check`.
Use the configured SDK. No network, provider activation or feature execution occurs.

**Selection:** `next` selects one task; explicit `sprint` continuously selects eligible scopes.
`continue` resumes EXECUTION_STATE; `status` is read-only. Finish or explicitly defer
local work first; CI_PENDING may coexist with independent IMPLEMENTING work.
Phase A → B → C → D; module-by-module inside each phase. Skip an actually blocked
item with its exact reason; do not call its acceptance complete. Later-phase
prerequisite exceptions need a recorded reason. Accepted baseline rows are never requeued.
Owner decision 2026-11-05: COUNCIL tasks are queued after all other modules.

Effort bands are preliminary scope estimates, not measured durations: S = bounded existing path;
M = multi-path acceptance; L = broader integration, outcomes or external environment.
Value P0/P1/P2/P3 is the recorded tracker priority, not an invented confidence score.
B = backend/API; U = actual affected Chrome/accessibility; P = privacy/ownership/CSRF;
MONEY = Decimal/reconciliation if monetary behavior changes. Add native/package/live
gates where the canonical scope requires them. Full criteria/limitations/evidence remain
in [PROJECT_STATUS](PROJECT_STATUS.md); product intent is in [requirements](ALFRED_2_0_REQUIREMENTS.md).

| Order | Phase | Task / module | Status | Value / effort | Prerequisites | Required acceptance | Readiness / blocker |
| ---: | --- | --- | --- | --- | --- | --- | --- |
| 1 | A | LOAN-08 — Broad real-document/lender acceptance | IMPLEMENTED_NOT_ACCEPTED | P2 / L | DOC-02 | B/P; U if affected; MONEY if changed | BLOCKED_EVIDENCE: six dummy lender layouts read field by field after label fixes 2026-11-14 (synthetic); real lender documents remain |
| 2 | A | INV-02 — Investment PDF imports and corrections | IMPLEMENTED_NOT_ACCEPTED | P2 / L | DOC-02, DOC-04, FIN-14 | B/P; U if affected; MONEY if changed | BLOCKED_EVIDENCE: dummy Groww, CAMS and Kite tables with lakh grouping read and reconciled 2026-11-14 (synthetic); OCR and real-account corpus remain |
| 3 | A | AI-14 — Background learning pipeline | IMPLEMENTED_NOT_ACCEPTED | P2 / L | Scoped source/evidence inspection | B/P; U if affected; MONEY if changed | BLOCKED_EVIDENCE: eligible consented training and reviewed outcomes |
| 4 | A | AI-15 — Model registry and serving readiness | IMPLEMENTED_NOT_ACCEPTED | P2 / L | Scoped source/evidence inspection | B/P; U if affected; MONEY if changed | BLOCKED_EVIDENCE: genuine per-model held-out outcomes |
| 5 | A | OPENAI-05 — Daily token and monetary spending caps | IMPLEMENTED_NOT_ACCEPTED | P2 / L | Scoped source/evidence inspection | B/P; U if affected; MONEY if changed | BLOCKED_APPROVAL: live token-cap refusal checked 2026-11-26; the USD cap applies only with billing on, and paid use is not approved |
| 6 | A | RUNTIME-14 — M21 rehearsal, failure injection and rollback acceptance | IMPLEMENTED_NOT_ACCEPTED | P1 / L | Scoped source/evidence inspection | B/P; U if affected; MONEY if changed | BLOCKED_EXTERNAL: same-host synthetic M21 rehearsal PASS at 10203a3 on G:; owner chose the encrypted R2 cloud backup (SYNC-11) as the off-device copy on 2026-11-14, not yet configured (owner R2 bucket, keys, portable key); separate PC, normal account and device-loss acceptance open |
| 7 | A | RUNTIME-03 — Windows sign-in and sustained scheduled observation | IMPLEMENTED_NOT_ACCEPTED | P2 / L | Scoped source/evidence inspection | B/P; U if affected; MONEY if changed | BLOCKED_EVIDENCE: startup never registered on the owner PC (source checkout had no packaged exe); script now falls back to the checkout pythonw 2026-11-14; real sign-in observation remains |
| 8 | B | FIN-07 — Cash-flow forecasting | PARTIALLY_IMPLEMENTED | P2 / L | Scoped source/evidence inspection | B/P; U if affected; MONEY if changed | BLOCKED_EVIDENCE: on the owner's data the prior range held in 6 of 9 walk-forward months and income evidence is missing; no accuracy claim |
| 9 | B | FIN-16 — Tax calculations and source-backed eligibility | PARTIALLY_IMPLEMENTED | P2 / L | Scoped source/evidence inspection | B/P; U if affected; MONEY if changed | BLOCKED_EVIDENCE: tax year 2026-27 rules and the notice-only Budget check implemented; page check on the owner app PASS 2026-11-06; CI PASS at e8ef8f4; reviewed actual tax cases (income unverified) remain |
| 10 | B | DOC-07 — AI Q&A over arbitrary financial documents | PARTIALLY_IMPLEMENTED | P2 / L | DOC-06 | B/P; U if affected; MONEY if changed | BLOCKED_EVIDENCE: bounded whole-extraction Q&A accepted; 111 document tests re-run PASS 2026-11-06; OCR, longer originals and an independent quality corpus remain |
| 11 | B | AI-12 — Cross-module personal reasoning | PARTIALLY_IMPLEMENTED | P2 / L | AI-15, AI-16 | B/P; U if affected; MONEY if changed | BLOCKED_DEPENDENCY: AI-15, AI-16 |
| 12 | B | AI-16 — Retrieval/model quality and drift monitoring | PARTIALLY_IMPLEMENTED | P2 / L | AI-15 | B/P; U if affected; MONEY if changed | BLOCKED_DEPENDENCY: AI-15 |
| 13 | B | CAREER-08 — Predictive career forecasting and timing | PARTIALLY_IMPLEMENTED | P2 / L | CAREER-07, AI-15, AI-16 | B/P; U if affected; MONEY if changed | BLOCKED_DEPENDENCY: AI-15, AI-16 |
| 14 | B | TRAVEL-07 — Scenic and truly alternative routes | PARTIALLY_IMPLEMENTED | P2 / L | Scoped source/evidence inspection | B/P; U if affected; MONEY if changed | BLOCKED_EVIDENCE: bounded alternative-route choice accepted; independently reviewed scenic/legal route evidence absent |
| 15 | B | TRAVEL-08 — Expressway avoidance and motorcycle road restrictions | PARTIALLY_IMPLEMENTED | P2 / L | Scoped source/evidence inspection | B/P; U if affected; MONEY if changed | BLOCKED_EVIDENCE: owner-reviewed restriction references accepted; independently authenticated route-applicable restrictions absent |
| 16 | B | TRAVEL-15 — Live permits and road closure confirmation | PARTIALLY_IMPLEMENTED | P2 / L | Scoped source/evidence inspection | B/P; U if affected; MONEY if changed | BLOCKED_EXTERNAL: no verified live permit or closure service; dated references shown stale with UNKNOWN confidence |
| 17 | B | BIKE-03 — Maintenance prediction and condition tracking | PARTIALLY_IMPLEMENTED | P2 / L | Scoped source/evidence inspection | B/P; U if affected; MONEY if changed | BLOCKED_EVIDENCE: part windows and evidence score labelled 2026-11-06; prediction quality needs real logged service outcomes |
| 18 | B | BIKE-05 — Spare parts and service recommendations | PARTIALLY_IMPLEMENTED | P2 / L | Scoped source/evidence inspection | B/P; U if affected; MONEY if changed | BLOCKED_EXTERNAL: cost figures labelled estimates 2026-11-06; authoritative part compatibility and live prices need a manufacturer or dealer source |
| 19 | B | RUNTIME-12 — GitHub CI and branch/source protection | PARTIALLY_IMPLEMENTED | P1 / L | Scoped source/evidence inspection | B/P; U if affected; MONEY if changed | BLOCKED_APPROVAL: CI runs on each master push; owner-approved ruleset 27070437 (2026-11-12) blocks master deletion and force push; required status checks are unset because finished work is pushed straight to master and need an owner decision |
| 20 | C | TRAVEL-11 — Hotel live availability | BLOCKED_EXTERNAL | P2 / L | Scoped source/evidence inspection | B/P; U if affected; MONEY if changed | BLOCKED_EXTERNAL: see canonical decision |
| 21 | C | TRAVEL-13 — Train live seat/fare/waitlist inventory | BLOCKED_EXTERNAL | P2 / L | Scoped source/evidence inspection | B/P; U if affected; MONEY if changed | BLOCKED_EXTERNAL: see canonical decision |
| 22 | D | TRAVEL-14 — Bus live inventory | NOT_IMPLEMENTED | P2 / L | Scoped source/evidence inspection | B/P; U if affected; MONEY if changed | BLOCKED_APPROVAL: owner left the choice to Claude 2026-11-06; kept deferred because no free official bus inventory source exists and live booking stays off; links to verified bus websites remain |
| 23 | A | COUNCIL-03 — Experimental self-improvement engine | IMPLEMENTED_NOT_ACCEPTED | P1 / L | COUNCIL-05 | B/P; U if affected; MONEY if changed | BLOCKED_DEPENDENCY: COUNCIL-05 |
| 24 | A | COUNCIL-01 — Multiple ML inference roles and registry routing | IMPLEMENTED_NOT_ACCEPTED | P2 / L | Scoped source/evidence inspection | B/P; U if affected; MONEY if changed | BLOCKED_APPROVAL: owner agreed to local auto-training 2026-11-06; it takes effect when the owner presses Approve Auto-Training in their app, then held-out outcomes follow |
| 25 | B | COUNCIL-02 — Planning/coding/review/security multi-agent application | PARTIALLY_IMPLEMENTED | P2 / L | COUNCIL-01 | B/P; U if affected; MONEY if changed | BLOCKED_DEPENDENCY: COUNCIL-01 |
| 26 | B | COUNCIL-04 — Persistent tasks, conflicts and usage-limit recovery | PARTIALLY_IMPLEMENTED | P2 / L | COUNCIL-02 | B/P; U if affected; MONEY if changed | BLOCKED_DEPENDENCY: COUNCIL-02 |
| 27 | B | COUNCIL-05 — AI development budget and human Git approval | PARTIALLY_IMPLEMENTED | P2 / L | COUNCIL-04 | B/P; U if affected; MONEY if changed | BLOCKED_DEPENDENCY: COUNCIL-04 |

**Next eligible for `next` or active `sprint`: None.**

## Accepted baseline — excluded from execution

| ID | Capability | Status |
| --- | --- | --- |
| FIN-14 | Money storage across every domain | COMPLETE_VERIFIED |
| FIN-15 | Canonical currency persistence and multi-currency aggregation | COMPLETE_VERIFIED |
| FIN-01 | Dashboard, income, expenses and fixed obligations | COMPLETE_VERIFIED |
| FIN-02 | Disposable cash flow and savings capacity | COMPLETE_VERIFIED |
| FIN-03 | Net worth, liquid cash and account snapshots | COMPLETE_VERIFIED |
| FIN-04 | Financial health and historical spending indicators | COMPLETE_VERIFIED |
| FIN-05 | Budget management, utilization and affordability | COMPLETE_VERIFIED |
| FIN-06 | Persisted savings goals and progress workflow | COMPLETE_VERIFIED |
| FIN-08 | Expense categorization and merchant correction learning | COMPLETE_VERIFIED |
| FIN-09 | Bank accounts and statement imports | COMPLETE_VERIFIED |
| FIN-10 | Account-scoped duplicate detection and fingerprints | COMPLETE_VERIFIED |
| FIN-11 | Transfer legs and cross-account financial relationships | COMPLETE_VERIFIED |
| FIN-12 | Financial reconciliation | COMPLETE_VERIFIED |
| FIN-13 | Financial export and correction | COMPLETE_VERIFIED |
| LOAN-01 | EMI, schedules, outstanding and repayment metrics | COMPLETE_VERIFIED |
| LOAN-02 | Loan PDF import and repayment statement parsing | COMPLETE_VERIFIED |
| LOAN-03 | Loan payment detection and review | COMPLETE_VERIFIED |
| LOAN-04 | Foreclosure and prepayment scenarios | COMPLETE_VERIFIED |
| LOAN-05 | Closure extraction, verification and evidence status | COMPLETE_VERIFIED |
| LOAN-06 | Multi-loan aggregation and consolidation | COMPLETE_VERIFIED |
| LOAN-07 | Loan forecasting and cross-module liabilities | COMPLETE_VERIFIED |
| INV-01 | Portfolio register, valuation and allocation | COMPLETE_VERIFIED |
| INV-03 | Returns and planning projections | COMPLETE_VERIFIED |
| INV-04 | Risk classification and recommendations | COMPLETE_VERIFIED |
| INV-05 | AMFI/Yahoo market evidence and historical performance | COMPLETE_VERIFIED |
| INV-06 | Long-term investment planning | COMPLETE_VERIFIED |
| INV-07 | Persistent portfolio alerts | COMPLETE_VERIFIED |
| INV-08 | Investment contribution to net worth | COMPLETE_VERIFIED |
| DOC-01 | Bounded PDF/image upload and OCR | COMPLETE_VERIFIED |
| DOC-02 | Bank/loan/investment extraction and classification | COMPLETE_VERIFIED |
| DOC-03 | Confidence, metadata and provenance | COMPLETE_VERIFIED |
| DOC-04 | Field corrections, visual review and retry | COMPLETE_VERIFIED |
| DOC-05 | Document deduplication and source lineage | COMPLETE_VERIFIED |
| DOC-06 | General searchable document knowledge | COMPLETE_VERIFIED |
| DOC-08 | Loan closure document Q&A and abstention | COMPLETE_VERIFIED |
| DOC-09 | Document deletion and retention | COMPLETE_VERIFIED |
| AI-01 | Ollama local inference | COMPLETE_VERIFIED |
| AI-02 | Ollama embeddings and similarity retrieval | COMPLETE_VERIFIED |
| AI-03 | Persistent encrypted memory/index/journal | COMPLETE_VERIFIED |
| AI-04 | Owner isolation and memory access | COMPLETE_VERIFIED |
| AI-05 | Verification, confidence and provenance separation | COMPLETE_VERIFIED |
| AI-06 | Deduplication, relevance and insufficient-evidence abstention | COMPLETE_VERIFIED |
| AI-07 | Memory corrections, feedback and conflict safety | COMPLETE_VERIFIED |
| AI-08 | Delete/reset/retention and resurrection protection | COMPLETE_VERIFIED |
| AI-09 | Conversation UI, provider status and evidence cards | COMPLETE_VERIFIED |
| AI-10 | Persistent general conversation history | COMPLETE_VERIFIED |
| AI-11 | Financial grounding and numeric/currency suppression | COMPLETE_VERIFIED |
| AI-13 | Offline/model-outage behavior and consent fallback | COMPLETE_VERIFIED |
| AI-17 | Autonomous user task execution | COMPLETE_VERIFIED |
| AI-18 | Voice assistant | COMPLETE_VERIFIED |
| CAREER-01 | Resume upload, extraction and review | COMPLETE_VERIFIED |
| CAREER-02 | Skill-gap and recruiter/JD matching | COMPLETE_VERIFIED |
| CAREER-03 | Job discovery and recommendations | COMPLETE_VERIFIED |
| CAREER-04 | Recruiter email/attachment processing | COMPLETE_VERIFIED |
| CAREER-05 | Application and opportunity outcome tracking | COMPLETE_VERIFIED |
| CAREER-06 | Salary/location evidence and progression | COMPLETE_VERIFIED |
| CAREER-07 | Interview preparation | COMPLETE_VERIFIED |
| TRAVEL-22 | Provider telemetry retention and selective invalidation | COMPLETE_VERIFIED |
| TRAVEL-01 | Conversational discovery and saved preferences | COMPLETE_VERIFIED |
| TRAVEL-02 | Source-backed new destinations and novelty | COMPLETE_VERIFIED |
| TRAVEL-03 | Large candidate pools, show-more batches and comparison | COMPLETE_VERIFIED |
| TRAVEL-04 | Multiple destinations and day-wise itineraries | COMPLETE_VERIFIED |
| TRAVEL-05 | Budget summaries and estimates | COMPLETE_VERIFIED |
| TRAVEL-06 | Motorbike/pillion and vehicle-aware planning | COMPLETE_VERIFIED |
| TRAVEL-09 | Route corridor stops and real detour distance | COMPLETE_VERIFIED |
| TRAVEL-10 | Camping and attraction discovery | COMPLETE_VERIFIED |
| TRAVEL-12 | Flight live availability | COMPLETE_VERIFIED |
| TRAVEL-16 | Weather, horizons and replanning | COMPLETE_VERIFIED |
| TRAVEL-17 | GeoJSON mapping and optional tiles | COMPLETE_VERIFIED |
| TRAVEL-18 | Google Maps API integration and offline map packages | COMPLETE_VERIFIED |
| TRAVEL-19 | Photos, GPS/date inference and trip galleries | COMPLETE_VERIFIED |
| TRAVEL-20 | Video management and social Travel profile | COMPLETE_VERIFIED |
| TRAVEL-21 | Freshness, cache, quotas and safe external HTTP | COMPLETE_VERIFIED |
| TRAVEL-23 | API budgets and provider terms compliance | COMPLETE_VERIFIED |
| FAMILY-01 | Family relationships and invitation lifecycle | COMPLETE_VERIFIED |
| FAMILY-02 | Explicit financial opt-in and revocation | COMPLETE_VERIFIED |
| FAMILY-03 | Invitation throttling and concurrent acceptance | COMPLETE_VERIFIED |
| FAMILY-04 | Cross-account isolation | COMPLETE_VERIFIED |
| FAMILY-05 | Relationship alignment and family growth | COMPLETE_VERIFIED |
| FAMILY-06 | Behavioral signals and personalization | COMPLETE_VERIFIED |
| FAMILY-07 | Financial/health/relocation risk intelligence | COMPLETE_VERIFIED |
| BIKE-01 | Vehicle profiles and Hunter 350 catalog support | COMPLETE_VERIFIED |
| BIKE-02 | Service records, fuel and costs | COMPLETE_VERIFIED |
| BIKE-04 | Insurance/service documents and invoice review | COMPLETE_VERIFIED |
| BIKE-06 | Travel integration and vehicle net-worth relationship | COMPLETE_VERIFIED |
| OPENAI-02 | Model compatibility and current price review | COMPLETE_VERIFIED |
| OPENAI-01 | Gemini generateContent request/response adapter | COMPLETE_VERIFIED |
| OPENAI-03 | Encrypted key provisioning and owner consent | COMPLETE_VERIFIED |
| OPENAI-04 | Privacy classification and sensitive-data filtering | COMPLETE_VERIFIED |
| OPENAI-06 | Fallback, timeout, redacted diagnostics and UI | COMPLETE_VERIFIED |
| OPENAI-07 | Real provider acceptance with the owner's free Gemini key | COMPLETE_VERIFIED |
| SYNC-09 | Portable keys and independent multi-device/device-loss recovery | COMPLETE_VERIFIED |
| SYNC-01 | Provider-neutral mock sync protocol | COMPLETE_VERIFIED |
| SYNC-02 | Non-AWS encrypted object adapter (AWS withdrawn) | COMPLETE_VERIFIED |
| SYNC-03 | Startup/periodic/bounded shutdown sync | COMPLETE_VERIFIED |
| SYNC-04 | Offline durable retry and interrupted upload recovery | COMPLETE_VERIFIED |
| SYNC-05 | Authenticated versioned encrypted snapshots | COMPLETE_VERIFIED |
| SYNC-06 | Concurrent conflict detection and ownership | COMPLETE_VERIFIED |
| SYNC-07 | Tombstones, revocation and remote pruning | COMPLETE_VERIFIED |
| SYNC-08 | Trusted high-water checkpoint | COMPLETE_VERIFIED |
| SYNC-10 | Real provider activation, costs and IAM acceptance | COMPLETE_VERIFIED |
| SYNC-11 | Full application/cloud backup | COMPLETE_VERIFIED |
| RUNTIME-01 | Native launcher, tray, worker and scheduler | COMPLETE_VERIFIED |
| RUNTIME-08 | Off-device/device-loss disaster recovery | COMPLETE_VERIFIED |
| RUNTIME-09 | Filesystem protection of private DB/config | COMPLETE_VERIFIED |
| RUNTIME-11 | Dependency security and reproducible builds | COMPLETE_VERIFIED |
| RUNTIME-13 | M20 automated source/finance/privacy/backup gates | COMPLETE_VERIFIED |
| RUNTIME-16 | Real-account and manual accessibility acceptance | COMPLETE_VERIFIED |
| RUNTIME-02 | Restart persistence and local data isolation | COMPLETE_VERIFIED |
| RUNTIME-04 | Portable package and static assets | COMPLETE_VERIFIED |
| RUNTIME-05 | Install/upgrade/uninstall on separate PC | COMPLETE_VERIFIED |
| RUNTIME-06 | Offline startup and local model prerequisites | COMPLETE_VERIFIED |
| RUNTIME-07 | Local backup, encrypted restore and rollback | COMPLETE_VERIFIED |
| RUNTIME-10 | Session/CSRF/auth/upload/HTTP/diagnostic safeguards | COMPLETE_VERIFIED |
| RUNTIME-15 | Local/LAN hosting and optional Docker stack | COMPLETE_VERIFIED |

## Owner-descoped — excluded from execution

| ID | Capability | Status |
| --- | --- | --- |
| FIN-17 | Credit bureau reports and official score access | OWNER_DESCOPED |

## 2.0 completion stories — all accepted before ALFRED 3.0 (owner 2026-12-02)

UI and finance work from the merged Codex programme. "Builds on" names existing code to extend; it is
not an acceptance prerequisite. A story waits only for the stories it names. Selected by `next` when no
baseline task is ready, or when the owner names one.

| ID | Scope | Builds on | Acceptance | Status | Evidence | Readiness |
| --- | --- | --- | --- | --- | --- | --- |
| UI2-001 | Design system: tokens, components, states, light and dark, reduced motion, contrast | Existing templates and static files | Component page, keyboard, screen-reader and contrast checks, Chrome tests | ACCEPTED | 2026-12-02: component page [/design-system/](../templates/design_system.html) (linked from Settings) shows every token, button, field, status, alert, card, table and empty/loading/error state. [Chrome test](../tests/test_user_data_browser.py) `test_ui2_design_system_page_accessible_in_both_themes_keyboard_and_reduced_motion` PASS: axe WCAG 2.1 AA 0 violations and the text/field-edge contrast audit 0 failures at 1440 and 390 px in light and dark, no sideways scroll, a visible focus ring on every control, reduced motion stops all transitions; [token test](../tests/test_design_system.py) checks ink/muted >= 4.5:1 in both themes. The audit found and fixed app-wide: field edges 1.3:1 (now 3:1+), invalid fields losing their red edge inside cards, Stable/Guarded/High pills 2.8-4.1:1 light and ~1.9:1 dark, dark code/secondary/error text, and no focus ring on soft buttons. Screen-reader check is axe's name/role/label rules, not a live Narrator session. | ACCEPTED |
| UI2-002 | Activity-based navigation; entries only for features that exist | UI2-001 | Every page reachable; no duplicates; keyboard tests | ACCEPTED | 2026-12-02: the sidebar groups pages by activity (Home, Ask ALFRED, Add your data; Money; Life; Files and settings; a folded Taxes, risk and more; System for the superuser). [Navigation test](../tests/test_navigation.py) PASS: every one of the 24 signed-in pages in the URL table is reached within two clicks of the sidebar, each sidebar entry is listed once and opens a page (no entry for a missing feature), and no page link in them is broken. [Chrome test](../tests/test_user_data_browser.py) `test_ui2_navigation_works_from_the_keyboard_on_desktop_and_phone` PASS: Tab visits every visible entry in order, Enter opens the folded group and follows a link (marked active), and at 390 px the Menu button opens the sidebar from the keyboard. | ACCEPTED |
| UI2-003 | Home ordered by relevance: attention items, money summary, obligations, goals, reminders | FIN-01, UI2-001 | Chrome journey on synthetic data; no decorative metrics | ACCEPTED | 2026-12-02: Home now reads top to bottom: Needs your attention (always shown; "Nothing needs you right now." when clear), At a glance (the four canonical-baseline figures), Coming up (loan instalments in the next 30 days, from the same `bills_due` ALFRED's checks use), Goals (each savings goal's saved/target and percent from `goal_progress`), Reminders (vehicle papers, trip steps, job follow-ups from the existing bots), then ALFRED's checks, Get started and Details. The estimated health score moved from the greeting into Details, so no score leads the page; empty sections say what is missing instead of showing zeros. [Home tests](../tests/test_home_page.py) PASS (order, figures, empty states, reading writes nothing); [Chrome journey](../tests/test_user_data_browser.py) `test_ui2_home_reads_attention_money_due_goals_reminders_in_order` PASS on the synthetic account: on-screen order, a goal at 25.0%, axe 0 violations and contrast 0 failures on the new sections in light and dark. | ACCEPTED |
| UI2-004 | Finance pages modernised with one currency format and expandable calculations | FIN-01..07, LOAN-01..07 | Values match canonical services; accessibility checks | ACCEPTED | 2026-12-02: one money format everywhere: `alfred_ai.services.currency.money_text` on the server and `Alfred.formatCurrency` in the browser write the same text (₹12,34,567.89 with Indian grouping, sign first, paise rounded half up; $, €, £ for the other recorded currencies), and the Home briefing, goal lines, ALFRED's checks and assistant proposals now use it instead of Western grouping (the duplicate Expenses formatter and the Investments value-alert format were removed). Expenses (net worth, owned per ₹1 owed), Loans (recorded balance, planned EMI, per loan), Budgets (living spend share, daily budget guide) and Investments (unrealised gain) each show a keyboard-openable "How this is worked out" with the real inputs. [Format tests](../tests/test_money_format.py) PASS; [Chrome journey](../tests/test_user_data_browser.py) `test_ui2_finance_pages_share_one_money_format_show_their_working_and_pass_accessibility` PASS on the synthetic account: browser and server text identical for 7 cases, card values equal `resolve_canonical_financial_baseline` (net worth, EMI burden, fixed obligations) and the recorded investment, every working opened, axe and the contrast audit clean on all four card regions in both themes (dark `.text-primary`/`.text-warning` raised to AA). Limits: only the headline cards carry a working; deeper tables and charts are unchanged (charts are UI2-006); the loan PDF upload Chrome test fails on the unchanged HEAD too and is not covered here. | ACCEPTED |
| UI2-005 | Assistant page: streaming, tool activity, citations, calculations, confirmations, history, recovery | AI-18, assistant tools | Works with Ollama down; confirmation and recovery tests | ACCEPTED | 2026-12-02: the assistant page streams local answers with progress, Stop and an inactivity limit; it now also names the read-only tool at work while an answer is buffered ("Using Financial record (read only, your records only)"), from the registered tool list. Figures and sources stay buffered until validated; record answers cite the reviewed record with a link; money-changing requests become confirm cards that save nothing until Confirm and survive a lost response without a duplicate; history is opt-in, local and reopenable. With Ollama refused on a real socket the page says Local AI is unavailable, shows the recorded values with their citation, keeps the draft and offers Retry. Evidence on this HEAD: 10 [Chrome journeys](../tests/test_user_data_browser.py) PASS (`test_domain_stream_stop_buffered_figures_retry_citation_and_accessibility`, `test_domain_stream_rejects_premature_preview_then_recovers_offline_cards`, `test_canonical_record_overview_during_real_socket_refusal_and_reopen`, `test_assistant_action_proposal_saves_only_after_confirm`, `test_assistant_action_stale_review_and_lost_response_retry_keyboard_accessibility`, `test_assistant_responsive_keyboard_retry_and_new_conversation`, `test_saved_stream_progress_stop_retry_context_reopen_and_accessibility`, `test_saved_stream_lost_final_response_retries_without_duplicate_turn`, `test_local_stream_progress_keyboard_stop_partial_retry_and_accessibility`, `test_intelligence_hub_pack_consent_review_citations_versions_and_invalidation`) and 120 backend tests ([tools](../tests/test_assistant_tools.py), [stream](../tests/test_local_chat_stream.py), [history](../tests/test_conversation_history.py), [actions](../tests/test_assistant_actions.py), [grounding](../tests/test_canonical_grounding.py)) PASS. Limits: the assistant shows recorded figures and confirm-card values; it does not run new free-form calculations in chat; real Ollama answer quality is not part of this story. | ACCEPTED |
| UI2-006 | One accessible chart system for both themes | UI2-001 | Table view of values, reduced motion, scale tests | ACCEPTED | 2026-12-02: one chart system: every Chart.js chart goes through the shared `alfredLook` plugin in `static/js/workspace.js` (per-theme colour-blind-safe series tokens from UI2-001, colour follows the entity, ₹ axes and tooltips in the one money format, animation off under reduced motion), and the plugin now puts a "Show these values as a table" panel under each chart with the same labels, series and values (money charts in ₹, missing values written "Not recorded"); the chart's screen-reader name points to it. [Chrome journey](../tests/test_user_data_browser.py) `test_ui2_charts_give_a_table_of_their_values_respect_reduced_motion_and_scale` PASS on the synthetic account: every chart on Expenses, Loans, Budgets and Investments has a table whose rows, columns and first value match the chart data; the tables pass axe and the contrast audit in both themes; with reduced motion emulated every chart has animation off; a made-up 600-point chart with 10^9, 0.004 and missing values builds its table (600 rows, 7 "Not recorded") with compact axis labels, no page overflow and under 3 s. The shared contrast audit now skips content inside closed `<details>` (Chrome reports stale boxes there); tests open the panels they audit. Limits: charts on other pages share the plugin but were not each journeyed here; the full Chrome suite on this HEAD is being rerun. | ACCEPTED |
| FIN2-001 | Complete financial profile with actual, estimated and projected labels, debt-to-income, emergency months, runway | FIN-01..03, FIN-11, FIN-15, LOAN-01 | Independent fixtures; no double counting or currency mixing | BLOCKED_APPROVAL | 2026-12-02: implemented and tested; waits only for the owner's review of migration `budgets 0005_declared_items` (one new table, expand-only, no existing row touched) before CI's reviewed-source pin can move. `apps/budgets/services/financial_profile.py` and read-only `GET /api/budgets/profile/` build one profile: income (salary or main income from the canonical baseline, plus declared rental, freelance, business and other income), spending in eight groups (household, rent, utilities, insurance, medical, subscriptions, upkeep, irregular) averaged over the last three full months, assets and debts from the existing balance sheet (bank, investments, home, vehicles, loans, card dues) with declared property, vehicles, cash, BNPL and other debts kept apart, net worth recorded and with declared, and debt-to-income, emergency-fund months and cash runway. Every figure is labelled actual, estimated or projected; missing figures are "not known", never zero; tracked balances are labelled as not verified savings; transfers, loan and card payments and investments are not expenses; other-currency items are listed and never added; declared income is not added when income is read from all bank credits, and a declared property or vehicle that may repeat the home loan or a vehicle profile is flagged. `DeclaredItem` rows are written only when the owner submits one (`/api/budgets/declared/`). [Fixture tests](../tests/test_financial_profile.py) PASS (income kinds and labels, the three ratios, declared apart, currency not mixed, no double counting, expense exclusions, unknowns, owner isolation, read-only profile, bad input); [Chrome journey](../tests/test_user_data_browser.py) `test_fin2_financial_profile_labels_every_figure_keeps_declared_apart_and_writes_only_on_submit` PASS (page equals the service, a rental written only on submit and removed on request, axe and contrast in both themes). Limits: insurance premiums are not their own expense category yet; declared values are the owner's. | BLOCKED_APPROVAL: see ledger |
| FIN2-002 | Loan record completeness: APR, rate type, fees, insurance, prepayment limits, lock-in | LOAN-01, LOAN-02, LOAN-05 | Evidence-reviewed fields; migration review | BLOCKED_APPROVAL | 2026-12-02: implemented and tested; waits only for the owner's review of migration `loans 0018_loan_contract_terms` (seven nullable or blank columns, expand-only, no backfill, reverse refuses to drop recorded terms) before CI's reviewed-source pin can move. Loans now record APR when known, fixed or floating rate, processing fee, insurance charges, prepayment restrictions and lock-in months; blank stays "not recorded" and is never guessed, and `terms_source` says who recorded them (the loan form sets "entered by you"; only a reviewed document import may set "from a document", and the API refuses to let a client claim it). The loan list shows the terms with their source, the loan form edits them, and the FIN2-005 foreclosure planner now drops them from its missing list once recorded, marks closings inside the lock-in and never recommends one. Payment history and closure documents keep using the accepted LOAN-03/LOAN-05 evidence review. In passing, the planner, the FIN2-006 scenarios and the FIN2-001 profile now treat "no bank account recorded" as unknown cash, not an empty emergency fund. [Fixture and API tests](../tests/test_loan_contract_terms.py) PASS (blank not recorded, owner source, document source not claimable, summary row, bad APR, fees, lock-in and rate type refused, lock-in flags and the wait-for-lock-in recommendation); [Chrome journey](../tests/test_user_data_browser.py) `test_fin2_loan_contract_terms_are_recorded_shown_with_their_source_and_used_by_the_planner` PASS (form saves the terms, row shows them as entered by you, plan marks closings inside the lock-in, axe and contrast in both themes). Limits: the loan PDF import does not read these terms yet, so "from a document" is not produced; APR is recorded, not computed from fees. | BLOCKED_APPROVAL: see ledger |
| FIN2-003 | Credit cards: dues, interest, fees, GST, interest-free period, payments, balance transfer | FIN-09, FIN-11, LOAN-01 | Minimum due never counted as full payment; fixture tests | BLOCKED_APPROVAL | 2026-12-02: implemented and tested; waits only for the owner's review of migration `loans 0019_credit_card_statements` (one new table, expand-only, reverse refuses to drop recorded statements) before CI's reviewed-source pin can move. A card is the existing Credit Card bank account; `CreditCardStatement` records its statement date, due date, total due (statement balance), minimum due, unbilled spend, APR, late fee, interest-free days and what was paid, only when the owner submits it. `apps/loans/services/credit_cards.py` gives each latest statement one status: paid in full, minimum paid (not in full), due soon, upcoming, carrying a balance (revolving) or missed. The minimum due is never treated as full payment; missed and revolving cards are flagged first and sorted first. The cost of not paying in full is an estimate of one month of interest on the whole statement plus 18% GST, and for a missed payment the recorded late fee plus GST; an unrecorded APR or fee stays "not known". A balance-transfer comparison clears the same balance with the same monthly payment on the card or moved with a fee (plus GST), an offer rate and offer months, and names the cheaper. Card payments seen in the bank between statement and due date are shown as evidence. Closed cards are shown as closed (the account is inactive). Statements never join canonical totals, because the card's account balance already counts as a liability. Read-only `GET /api/loans/cards/` and `/api/loans/cards/statements/<id>/balance-transfer/`; the Loans page shows a Credit cards section. [Fixture and API tests](../tests/test_credit_cards.py) PASS (paid in full, the minimum is not full, revolving 1,750 + 315 GST, missed 3,245 with the late fee, unknowns, statuses, transfer fixtures, owner-only cards, validation, missed first, read-only overview, isolation); [migration rehearsal](../tests/test_loan_contract_terms.py) PASS; [Chrome journey](../tests/test_user_data_browser.py) `test_fin2_credit_cards_flag_a_missed_payment_first_compare_a_transfer_and_never_treat_the_minimum_as_full` PASS (missed flag first with the service's cost, transfer equals the service, paying the minimum still shows a balance, paying in full clears the flag, axe and contrast in both themes). Limits: interest is an estimate, not the issuer's daily calculation; statements are entered by hand (no card-statement PDF import); bank card payments are not matched to a specific card. | BLOCKED_APPROVAL: see ledger |
| FIN2-004 | Debt strategies on identical assumptions and dates | LOAN-04, LOAN-06, FIN-02 | Avalanche, snowball and consolidation fixtures | ACCEPTED | 2026-12-02: `apps/loans/services/debt_strategies.py` compares seven ways to clear debt on one set of assumptions: each loan on its own EMI, avalanche (highest rate first), snowball (smallest balance first), higher EMI on every loan, a lump-sum prepayment, consolidation at a new lender's rate and fee, and a monthly foreclosure fund (with an optional foreclosure fee). All use the same loans, first month and interest rule as the existing prepayment schedule (monthly interest on the opening balance, half up to the paisa, Decimal throughout); the budget-spending ways share one monthly budget. A loan missing its balance, rate or EMI is left out and named, never zero; a plan whose EMI does not cover interest says "never repaid"; consolidation without a rate says it needs one. Read-only `GET /api/loans/strategies/` uses only the owner's active, confirmed rupee loans (other currencies counted, not converted) and the Loans page shows the comparison as a table. [Fixture tests](../tests/test_debt_strategies.py) PASS (zero-interest arithmetic for every way, interest equal to `prepayment.schedule` per loan, avalanche never dearer than snowball and clearing the dearest loan first, foreclosure fee 12,100 case, unknowns, owner isolation, bad input, rows unchanged); [Chrome journey](../tests/test_user_data_browser.py) `test_fin2_debt_strategies_compare_on_one_set_of_assumptions_and_write_nothing` PASS (page equals the service, nothing written, axe and contrast in both themes). Limits: lenders' real daily accrual, prepayment penalties beyond the one fee entered, and tax effects are not modelled; the foreclosure-fund planner with verified and estimated fees apart is FIN2-005. | ACCEPTED |
| FIN2-005 | Monthly foreclosure-fund planner with verified and estimated fees apart | LOAN-04, LOAN-05, FIN-06, FIN-07, FIN2-004 | The 3.0 prompt §1a steps, including a "do not foreclose" case | ACCEPTED | 2026-12-02: `apps/loans/services/foreclosure_planner.py` and read-only `GET /api/loans/<id>/foreclosure-plan/` follow the 3.0 prompt §1a steps for "save every month and close my personal loan early": (1) the chosen loan; (2) its recorded balance, EMI and rate, never guessed, with the missing contract details listed (unconfirmed terms, no verified foreclosure statement, lock-in, prepayment restrictions); (3) the lender's verified foreclosure statement when one is on file; (4) the reducing-balance schedule from `prepayment.schedule`; (5) half, the entered and double monthly savings; (6) their closing months; (7) the charge labelled verified (lender statement) or estimated (entered rate, else an assumed 4% + 18% GST, never free); (8) keeping the EMI and part-prepaying compared; (9) emergency fund months from the canonical baseline against the 6-month target and savings capacity; (10) one recommendation: build the emergency fund first, clear a dearer loan first, do not foreclose, or save X and close in a month; (11) a month-by-month plan; (12) tracking through a savings goal named "Foreclose <lender>" and this year's recorded payments; (13) recalculated from current records on every request. The Loans page shows it. [Fixture tests](../tests/test_foreclosure_planner.py) PASS (zero-interest arithmetic, the 1,888 assumed-charge case that recommends not foreclosing, verified quote beats an entered estimate, net saving = interest avoided − charge, savings never paid to the lender early, dearer loan, thin emergency fund, affordability, unpayable EMI, owner isolation, read-only, bad input); [Chrome journey](../tests/test_user_data_browser.py) `test_fin2_foreclosure_plan_matches_the_service_labels_estimates_and_writes_nothing` PASS (page equals the service, estimate labelled, nothing written, axe and contrast in both themes). Limits: savings tracking needs the owner to create the goal; lock-in and prepayment restrictions are not recorded fields yet (FIN2-002); lenders' daily accrual is not modelled. | ACCEPTED |
| FIN2-006 | Side-by-side financial scenarios with no canonical writes | LOAN-04, LOAN-06, FIN-05, FIN-07 | Identical-assumption comparisons; read-only proof | ACCEPTED | 2026-12-02: `apps/loans/services/scenarios.py` and read-only `GET /api/loans/scenarios/` put two choices side by side for the six named scenarios: new loan or pay from savings, consolidate or keep, prepay or invest, higher EMI or save, prepay the home loan or keep the cash, and buy now with a loan or save and buy later. Both options carry the same fields on the same canonical baseline (`resolve_canonical_financial_baseline`): monthly cash flow, total interest, total repaid, months to finish, fees, cash left in the bank, emergency months of essential spending, loan payments as a share of income, value at the same horizon where it applies, and risk flags (balances do not cover it, under 6 months of reserve, over 40% of income). Interest reuses `prepayment.schedule`, `level_emi` and `simulate` (Decimal, half up to the paisa). Missing balances, spending or income stay "Not known", never zero. Only the owner's active, confirmed rupee loans can be chosen. The Loans page shows the comparison as a table and only the chosen scenario's fields. [Fixture tests](../tests/test_loan_scenarios.py) PASS (hand-checked zero-interest cases for all six, interest equal to the shared schedule, fees counted, same-horizon wealth, unknowns stay unknown, bad input, owner isolation, estimated loans refused, rows unchanged); [Chrome journey](../tests/test_user_data_browser.py) `test_fin2_scenarios_show_two_choices_side_by_side_from_the_service_and_write_nothing` PASS (cells equal the service, fields follow the scenario, nothing written, axe and contrast in both themes). Limits: returns and price rises are steady assumptions the person enters; tax effects, lenders' daily accrual and prepayment charges beyond the fee entered are not modelled. | ACCEPTED |

## Separate 2.0 extensions — after authorized baseline closure

Inspect existing reuse/gaps before implementing each of the 13 defined stories.
Dependencies refer to original IDs; shared look-through is counted once, not per consumer.

| ID | Scope | Prerequisites | Acceptance | Status | Evidence |
| --- | --- | --- | --- | --- | --- |
| CAREER2-001 | Compare owned resume versions and invalidate stale JD decisions against exact version deltas | CAREER-01, CAREER-02 | Version/citation/UI/correction/ownership workflows | UNACCEPTED | No full-story acceptance recorded. |
| CAREER2-002 | Recruiter response drafts with attachment manifest and explicit send confirmation | CAREER-04, CAREER-05 | Review/stale attachment/retry tests; zero implicit send/disclosure | UNACCEPTED | No full-story acceptance recorded. |
| TRAVEL2-001 | Desktop drag-and-drop day editor retaining user edits and undo/revision safety | TRAVEL-04 | Real pointer/keyboard edit, reordering and save/reopen | UNACCEPTED | No full-story acceptance recorded. |
| TRAVEL2-002 | Private trip booking/document organizer | TRAVEL-04, DOC-06 | Owned upload/link/expiry/deletion flows; no booking inference | UNACCEPTED | No full-story acceptance recorded. |
| TRAVEL2-003 | Trip packing checklist and durable opt-in reminders | TRAVEL-04 | Idempotent lifecycle/timezone/offline and UI checks | UNACCEPTED | No full-story acceptance recorded. |
| TRAVEL2-004 | Source-preserving private PDF, GPX and ICS trip exports | TRAVEL-04, TRAVEL-17 | Validated files, scope/expiry/timezone and explicit export confirmation | UNACCEPTED | No full-story acceptance recorded. |
| TRAVEL2-005 | Canonical reserve/obligation/goal-aware trip affordability | FIN-05, FIN-06, FIN-07, FIN-15, TRAVEL-05 | Decimal reconciliation and explainable read-only trade-offs; approvals first | UNACCEPTED | No full-story acceptance recorded. |
| INVEST2-001 | Bounded analyst/bull/bear/valuation/risk research packet with independent challenge | INV-04, AI-15, AI-16 | Evidence/uncertainty/portfolio scope tests; no automatic order | UNACCEPTED | No full-story acceptance recorded. |
| INVEST2-002 | Watchlist thesis versions and research decisions distinct from owned holdings | INV-01, INV-07 | Identity/freshness/stale-thesis and no-holding-write workflows | UNACCEPTED | No full-story acceptance recorded. |
| WEALTH2-001 | Shared ETF/fund look-through and overlap by company/sector/country/currency, including opaque exposure | INV-01, INV-04, FIN-15 | Source-dated weights/completeness; no invented pricing/FX; shared Investment use | UNACCEPTED | No full-story acceptance recorded. |
| WEALTH2-002 | Fingerprinted cross-module AI proposal/confirmation cards | FIN-12, DOC-06, AI-12 | Dependency change rejects stale proposals; approved confirmation only | UNACCEPTED | No full-story acceptance recorded. |
| WEALTH2-003 | Read-only institution/asset reconciliation using strictly post-snapshot events, dividends and recurring-plan provenance | FIN-03, FIN-11, FIN-12, INV-01, FIN-15 | Double-count/null/transfer/cutoff tests; no historical rewrite | UNACCEPTED | No full-story acceptance recorded. |
| WEALTH2-004 | Separate public research analyst and confidential personal-context challenger packets | AI-04, AI-12, DOC-06 | Adversarial leakage/ownership/role/source tests; no implicit cloud disclosure | UNACCEPTED | No full-story acceptance recorded. |
