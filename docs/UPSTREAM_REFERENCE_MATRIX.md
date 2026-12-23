# Pinned upstream reference and adoption matrix

Researched 2026-10-26. This is a source/feature comparison, **not integration or
upstream test execution evidence**. The existing execution queue alone selects
work; original 143 capabilities and 13 extensions are unchanged. Grouped rows
cover related workflows without inventing additional roadmap IDs.

## Immutable repositories and inspection level

| Key | Authoritative repository / default branch | Immutable source | Declared license / runtime | Decision boundary |
| --- | --- | --- | --- | --- |
| A | [LosaLosSantos/aurelio-finance](https://github.com/losalossantos/aurelio-finance), main | [821049126efc6c0993f2ee1dcd8879eb7d7ed917](https://github.com/losalossantos/aurelio-finance/tree/821049126efc6c0993f2ee1dcd8879eb7d7ed917) | MIT; Python >=3.12, FastAPI/SQLAlchemy | Algorithm reference only; no application/runtime transplant |
| T | [TauricResearch/TradingAgents](https://github.com/TauricResearch/TradingAgents), main | [e8f5503e9b86d5c2710b0c76b1f686703968c9df](https://github.com/TauricResearch/TradingAgents/tree/e8f5503e9b86d5c2710b0c76b1f686703968c9df) | Apache-2.0; Python >=3.11, LangGraph/LangChain | Compatible Python engine reuse first through thin adapters |
| R | [liketrek/TREK](https://github.com/liketrek/TREK), main | [d4da05bbc93bcfa9668e7a8f4e5384b788452418](https://github.com/liketrek/TREK/tree/d4da05bbc93bcfa9668e7a8f4e5384b788452418) | AGPL-3.0; Node/React/Nest ecosystem | Product inspiration; independent Django implementation only |
| C | [career-ops-hq/career-ops](https://github.com/career-ops-hq/career-ops), main | [4df3d0525a0a466f6b08928a7c3bd23946cb410f](https://github.com/career-ops-hq/career-ops/tree/4df3d0525a0a466f6b08928a7c3bd23946cb410f) | MIT; Node ^22.13 or >=23.4, optional Go dashboard | Incremental native Python/Django business-workflow port |
| S | [D4Vinci/Scrapling](https://github.com/D4Vinci/Scrapling), main | [v0.5.1 = 3a4bb5b0a008233c85269a0a38a6d08edd4ce329](https://github.com/D4Vinci/Scrapling/tree/3a4bb5b0a008233c85269a0a38a6d08edd4ce329) | BSD-3-Clause; Python >=3.10; PyPI "4 - Beta" | Core HTML parser only, on bytes ALFRED already fetched; fetcher/stealth/AI extras rejected |
| J | [open-jarvis/OpenJarvis](https://github.com/open-jarvis/OpenJarvis), main | [86f75ef7faeeb2b022a6621716d88c57ba105db0](https://github.com/open-jarvis/OpenJarvis/tree/86f75ef7faeeb2b022a6621716d88c57ba105db0) | Apache-2.0 (no NOTICE file); Python + Rust, FastAPI, Tauri desktop | Ideas and small pattern sets only; its runtime, mining, analytics, Docker sandboxes and marketplace are excluded |
| L | [tailscale/tailscale](https://github.com/tailscale/tailscale) `tsnet`, main | [v1.106.3 = cd47bbd2753de0214ed996f360b2fc0891d3825c](https://github.com/tailscale/tailscale/tree/cd47bbd2753de0214ed996f360b2fc0891d3825c) (go.sum `h1:Ydzx8TPZvA/par1YoVDXDYYvmjb+zHCwDgYcX4Dt0M8=`), pinned 2026-12-03 for LINK2-001 | BSD-3-Clause (LICENSE read at the pin); Go 1.27.4 | Library inside ALFRED's own `alfred-link.exe` only (LINK2-001): `ListenFunnel` with `FunnelOnly`, client address from `ipn.FunnelConn.Src`, built with `ts_omit_logtail` (removes the log uploader, `buildfeatures.HasLogTail`, read in the pinned source) and run with `TS_NO_LOGS_NO_SUPPORT=true`; no Tailscale app, no bundled keys, each household's own free account |
| K | [JustVugg/colibri](https://github.com/JustVugg/colibri), main | [v2.2.0 = e479104ae01bdc40ce81e675299b1d230891b321](https://github.com/JustVugg/colibri/tree/e479104ae01bdc40ce81e675299b1d230891b321) | Apache-2.0 (owner-relayed 2026-12-03); Python | REFERENCE ONLY (owner 2026-12-03: "no integrate it but make something better"): the model-fit and System One ideas behind ALFRED's AI speed plan (SPEED2) are written independently; no code, binary or engine is copied, downloaded or run |

Repository API/default refs, LICENSE text, README and recursive path inventories
were inspected at these pins. Component/dependency licenses must be rechecked
when code is selected for reuse. No upstream code/assets were copied or installed.
MIT adaptations retain copyright/license; Apache adaptations retain license,
applicable NOTICE/attribution and modification notices. TREK copying remains gated.

Inspection levels: **S** = relevant source/test bodies inspected; **C** = catalog
or path inventory only, implementation details UNVERIFIED. No upstream suites were
executed. A test path demonstrates a contract to inspect, not a test we passed.
All dispositions below are selected strategy, not newly accepted functionality.
Unselected rows remain deferred behind their existing queue/dependencies.

## Wealth / Finance — A

ALFRED targets existing `apps/expenses/services/financial_intelligence.py`,
`apps/investments/services/portfolio_intelligence.py`, budget/loan services,
owned documents and current Django APIs/UI; canonical records stay authoritative.

| Feature / upstream source and tests at A pin | ALFRED equivalent / target IDs | Gap / intended refinement | Disposition | Status, dependencies and validation |
| --- | --- | --- | --- | --- |
| Net worth and allocation; README, `backend/app/positions.py`; `backend/tests/test_wealth.py` (S) | Accepted finance/portfolio totals FIN-01, INV-01, INV-08 | Preserve accepted totals; do not substitute another register | ALREADY_VERIFIED | Existing ALFRED receipts only; no new real-account claim |
| Dated institution snapshots + strictly later ledger events; `positions.py`, `routers/snapshots.py`; `test_wealth.py` (S source; deeper event tests C) | Financial baseline/import reconciliation FIN-09/10/14, WEALTH2-001 | Explain cutoffs and incomplete anchors; prevent transfers/dividends counted twice | ADAPT_ALFRED | Deferred; compare event identity/cutoffs with Decimal tests before any approved schema/mutation |
| Return/performance analytics; `backend/app/analytics.py` and prices paths (C) | INV-03/05/06 | XIRR/CAGR only with dated actual cash flows; no synthetic historical prices | ADAPT_ALFRED | Algorithm details UNVERIFIED; inspect source/tests on selection; currency/outcome gates remain |
| Look-through/overlap, issuer identity; `composition.py`; `test_composition.py` (S) | INV-04, WEALTH2-002 | Retain opaque/unpriced portions, dated source coverage and overlap depth | ADAPT_ALFRED | Deferred; tests must reconcile weights, unknown portions and duplicate fund holdings; no EUR/FX assumptions |
| Goals/reserves/savings capacity; `planning.py`, `sizing.py` (C) | FIN-05/07, INV-06, WEALTH2-003 | Reuse canonical obligations and reserves; uncertainty and goal dependencies explicit | ADAPT_ALFRED | Deferred; inspect algorithm/tests first; goals/currency/valuation approval as applicable |
| Analyst/private-context separation and reviewable proposals; `advisor.py`, `analyst_tools.py`; `test_advisor.py` (C) | DOC-07, AI-12, WEALTH2-004 | Evidence/date/fingerprint checks and explicit user confirmation; no AI financial writes | ADAPT_ALFRED | Deferred; inspect source/tests and owner/stale/malicious proposal acceptance before adoption |

## Investment engine — T

Inspected `tradingagents/graph/setup.py`, `graph/checkpointer.py`,
`llm_clients/factory.py`, `dataflows/vendors/yahoo/ohlcv.py`,
`tests/test_checkpoint_resume.py`, `test_backtest.py`, `test_instrument_identity.py`,
`test_ohlcv_latest_bar.py`, README and pyproject. Other component paths below are
inventory, not a claim of detailed review.

| Feature / upstream source and tests at T pin | ALFRED equivalent / target IDs | Gap / intended refinement | Disposition | Status, dependencies and validation |
| --- | --- | --- | --- | --- |
| Owned portfolio, account-safe import and deterministic projections | INV-01/02/03/08; existing Investment/models/money/import services | Preserve accepted core and bounded INV-02 scopes; research never becomes holdings | ALREADY_VERIFIED | Only accepted scopes; full INV-02 remains unaccepted |
| Yahoo daily bars, stale cache/point-in-time handling; `dataflows/vendors/yahoo/ohlcv.py`; `tests/test_ohlcv_latest_bar.py` (S), `test_ohlcv_cache_freshness.py` (C) | Existing public-HTTP `VerifiedIntelligenceService`; INV-05/SCOPE-02 | Symbol/date/close alignment, dated baseline, persisted source expiry and safe owner-cache fallback; no new engine for this fetcher | ADAPT_ALFRED | Local synthetic implementation: 80 backend PASS; final Chrome/contrast/Axe and exact-head CI in EXECUTION_STATE. `tests/test_yahoo_market_acceptance.py`; receipts `artifacts/ci-repair-ac05515/inv05-yahoo-*.json`. No upstream code/engine adopted or conflicting yfinance installed; live/real-account/exchange-close acceptance remains absent |
| Fundamental/market/news/sentiment analysts; `agents/analysts/`; `test_analyst_execution.py`, `test_news_lookahead.py`, `test_fundamentals_lookahead.py` (C) | INV-04, INVEST2-001/002; ALFRED evidence/router/portfolio/UI | Retain compatible upstream analysts via thin adapter, Indian identities and missing-source packet | REUSE_UPSTREAM | Deferred; component licenses, dependency isolation, point-in-time tests and approved data/model providers required |
| Bull/bear debate, research/portfolio/risk managers and graph; `graph/setup.py`, `agents/researchers/`, `agents/risk_mgmt/`; `test_graph_end_to_end.py` (S graph; agents/tests C) | INV-04, COUNCIL-02/05, INVEST2-001 | Bounded research graph; no brokerage execution, arbitrary tools or private-context leakage | REUSE_UPSTREAM | Deferred; canonical portfolio/consent adapter, cancellation/quality gates; do not rebuild equivalent engine |
| Role sequence (analysts → bull/bear → research manager → trader → risk debators → portfolio manager), five-tier rating Buy/Overweight/Hold/Underweight/Sell, market-analyst indicators (SMA50/200, MACD, RSI), daily run and settlement with reflection; `graph/setup.py`, `agents/`, `graph/reflection.py` read at main [9fa1196fffbcfd9de5146d2dd2869df84ab99838](https://github.com/TauricResearch/TradingAgents/tree/9fa1196fffbcfd9de5146d2dd2869df84ab99838) (S graph/roles; tests C) | INV-04, INVEST2-001; `apps/investments/services/research_desk.py`, existing research packet, journal and scheduler | Deterministic roles over the dated Yahoo packet; stale/thin data not rated; owner only accepts or rejects; accepted call becomes a journal view settled after 91 days against NIFTY; holdings and orders never touched; local Ollama challenge stays on demand | IMPLEMENT_INDEPENDENTLY | Owner approval 2026-11-12 (independent role-based copy). No upstream code or dependency. Local synthetic: `tests.test_research_desk` 12 PASS, browser `test_research_desk_suggests_with_charts_and_the_owner_only_accepts` PASS with axe light/dark; 2026-11-18 adds `research_backtest.py` (monthly replay, 90-day statement lag, 91-day score vs NIFTY; after `backtest.py`), ATR stop and support/resistance levels, World Bank macro context, quarterly revenue, opt-in weekly NIFTY 50 ideas from NSE's public CSV, resumable daily runs and a printable report; `tests.test_research_desk` 22 PASS and the browser test PASS locally; 2026-11-18 (later): the local model debates each call and decides the rating (`research_debate.py`, numbers not in the evidence dropped), Reddit mood with the owner's keys, a pretend-money paper trader on accept, Yahoo/Alpha Vantage price switch with fallback, FRED/Alpha Vantage/SEC EDGAR context (owner-approved; keys in Settings); `tests.test_research_desk` 33 PASS; Trading-R1 has no public weights, so lessons from settled calls are used instead; NSE/BSE filings not built; `cc26e14` CI passed, the later work has no hosted CI yet; real-world accuracy unverified |
| Checkpoints, memory/decision logs, settlement/backtests; `graph/checkpointer.py`, `memory/`, `backtest.py`; `test_checkpoint_resume.py`, `test_backtest.py` (S tests/checkpointer) | AI-16, COUNCIL-04, INVEST2-001/002 | Owner-scoped encrypted persistence, run fingerprints, isolated paper history and no look-ahead | REUSE_UPSTREAM | Deferred; plain upstream SQLite/memory is not automatic private-vault acceptance; crash/race/retention/backtest evidence needed |
| Model/provider tier routing; `llm_clients/factory.py`; `test_ollama_base_url.py`, `test_llm_max_retries.py` (S factory; tests C) | Existing ALFRED local provider/registry, AI-15, COUNCIL-01 | Preserve Ollama default and authorized cloud controls; bound retries/deadlines | REUSE_UPSTREAM | Deferred; explicit runtime/model/provider compatibility; no cloud fallback or ChatGPT-plan credential assumption |
| Automatic orders, paid feeds/remote credentials | No approved automatic trading scope | Outside this adoption; watchlists/research remain distinct from owned positions | EXCLUDE | No broker activation, orders, paid or private-data disclosure |

**Exact compatibility boundary:** T pyproject requires `pandas>=3.0.6`,
`yfinance>=1.7.0`, `langchain-core>=1.6.5`, `langgraph>=1.2.12` and
`langgraph-checkpoint-sqlite>=3.1.1`. ALFRED requirements pin `yfinance==0.2.36`
and declare pandas without that upstream minimum. This metadata comparison proves
a yfinance constraint conflict, not an executable compatibility result. Do not
bulk-install. When engine adoption is selected, test a compatible pinned component
or isolated environment with a bounded data contract; document remaining conflict
instead of replacing the whole framework. Engine compatibility remains UNVERIFIED.

## Native Travel — R

Inspected README/product workflows, LICENSE, `client/src/components/Planner/DayReorderPopup.tsx`
and `client/e2e/reorder-arrows.spec.ts` (S). Other paths/features below are C unless
noted. No AGPL source/assets are copied; future algorithms/UI are independently authored.
Targets existing `apps/mobility/services/travel/`, owned trip models, APIs and desktop UI.

| Feature / upstream evidence at R pin | ALFRED equivalent / target IDs | Gap / intended refinement | Disposition | Status, dependencies and validation |
| --- | --- | --- | --- | --- |
| Destination discovery and comparisons (README) | Accepted TRAVEL-03 candidate pool; other discovery TRAVEL-02 | Preserve accepted pool/show-more behavior and explicit origins/default override | ALREADY_VERIFIED | Accepted TRAVEL-03 only; provider freshness/novelty beyond it unaccepted |
| Day/stop editor, reorder arrows, route sorting and locked stops; DayReorderPopup + e2e (S) | TRAVEL-04/07, TRAVEL2-001 | Desktop pointer/keyboard edits, undo/revision/save/reopen, user locks | IMPLEMENT_INDEPENDENTLY | Deferred; current itinerary/restriction scopes preserved; actual Chrome/keyboard/owner/concurrency acceptance required |
| Routed stops/maps/scenic detours; README (C implementation) | TRAVEL-07/08/09/15/17 | Route identity, measured detours, independent motorcycle/permit evidence, stale/offline states | IMPLEMENT_INDEPENDENTLY | Deferred TRAVEL-09 patch preserved; authorized providers only; no car-legality or geometric-road-distance claims |
| Booking/document organizer and reviewed confirmation extraction; README, `server/src/nest/booking-import/kitinerary-extractor.service.ts` (C) | DOC-06, TRAVEL2-002 | Owned originals/review, source expiry, no inferred availability or booking writes | IMPLEMENT_INDEPENDENTLY | Deferred; no booking/provider/attachment disclosure without confirmation |
| Packing/reminders, budgets/affordability, trip cost/photo history, PDF/GPX/ICS; README (C implementation/tests) | TRAVEL-19, TRAVEL2-003/004/005 | Durable owner opt-in, canonical reserve-aware budget, private evidence-preserving exports | IMPLEMENT_INDEPENDENTLY | Deferred; finance/currency/export approval and source/UI/offline validation as applicable |
| Saved-plan offline access/location-aware search and selective refresh; README (C) | TRAVEL-02/16/17/23, existing caching | Distinguish cached/static from fresh results, quotas and expiry; preserve approved map fallback | IMPLEMENT_INDEPENDENTLY | Deferred; inspect relevant source/tests at selection; no new credentials implicitly activated |
| Collaboration/invites/polling/public share/group settlements/mobile PWA/nav/sync, separate backend | Explicit exclusions | Do not port infrastructure or social/mobile-specific product scope | EXCLUDE | No silent removal of required desktop behavior; exclusions are owner's scope decisions |

## Native Career — C

Identity blocker **resolved**. Inspected README, ARCHITECTURE, DATA_CONTRACT,
`modes/README.md`, scoring in `modes/_shared.md`, `lib/story-bank.mjs`,
`tests/story-bank-contract.test.mjs`, `providers/greenhouse.mjs`,
`tests/providers/greenhouse.test.mjs` and package runtime requirements (S).
The mode catalog covers all root business modes; C rows retain uninspected details
for later source/test review. Upstream canonical files/derived SQLite are NOT a
reason to replace ALFRED's Django-owned canonical database.

| Feature / C source or mode family | ALFRED equivalent / target IDs | Gap / intended refinement | Disposition | Status, dependencies and validation |
| --- | --- | --- | --- | --- |
| Core owned resume intake/review and source-grounded JD skill gaps; DATA_CONTRACT, `_shared.md` (S) | Accepted CAREER-01/02, resume/job services | Preserve accepted evidence/ownership; do not duplicate ingestion | ALREADY_VERIFIED | Existing ALFRED acceptance, not upstream accuracy proof |
| Scan/discover/portal registry, liveness, pagination/dedup/fresh links; Greenhouse source/tests (S), other providers C | CAREER-03/SCOPE-01, native job_intelligence and Career API/UI | Fix fabricated fresh metadata, stale verified labels, unsafe URLs, duplicate source ordering and owner-cache expiry; retain explicit cached leads | ADAPT_ALFRED | Pin4df3d052 Greenhouse provider/test re-inspected for identity/HTTPS/date boundaries; no copied code or new board integration. Synthetic normalized-feed backend66 PASS; Chrome/Axe/checkpoint/CI evidence in EXECUTION_STATE. Live provider/terms/geography/listing availability and full capability remain unaccepted |

| Remote work versus geographic eligibility; Greenhouse work-model-only enrichment/source and provider tests (S) | CAREER-03/SCOPE-02, existing job_intelligence location parser/filter and owner dashboard/UI | Preserve explicit region restrictions, missing/ambiguous locations and state filters; do not infer worldwide eligibility from remote | ADAPT_ALFRED | MIT pin4df3d052 re-inspected; independent native correction, no upstream code or new provider. Backend56 PASS; browser/checkpoint evidence in EXECUTION_STATE. Both Career scopes reconciled on a local preparation candidate; review/new exact-head CI still gate canonical integration; arbitrary/live geography and full parent unaccepted |
| Oferta/ofertas/triage/pipeline/batch, titles/upskill/training/project; `_shared.md`, catalog (S/C) | CAREER-02/03/07 | Real role evidence, configurable interests, requirement weights and confidence explanations | PORT_PYTHON | Partly ported: triage ported 2026-11-12 (pin 775861b): triage.md formula on an owner brief, `application_kit.triage`; A-G evaluation (`evaluation.evaluation_report`, posting-only importance tiers, 12-row budget) and batch triage ported 2026-11-12; titles and upskill ported 2026-11-12 (pin 775861b): `application_kit.skill_gaps` (upskill.mjs weighting 5 minus triage score, low-fit under 4.0, Critical/High/Medium/Low tiers, 5 scored jobs minimum, CV skills never gaps; no web-searched learning plan) and `title_suggestions` (posted titles from saved jobs not covered by target roles, verbatim CV lines required, nothing written to the brief; no Lateral/Stretch/Pivot axis). Each gap now links to Coursera, edX and Microsoft Learn search pages for the skill name only (ALFRED fetches nothing). training/project ported 2026-11-12 as `application_kit.plan_check`: training.md's six dimensions scored 1-5 from saved postings, skill gaps and owner inputs (DO 4-12 week plan, DO WITH TIMEBOX capped at 6 weeks, DON'T DO naming a more pressing gap); project.md's weighted matrix (signal and time computed, uniqueness/demo/metrics/story rated by the owner; BUILD 3.5+, PIVOT 2.5+, else SKIP; interview pack and 80/20 plan). Thresholds are ALFRED's; upstream gives none. Nothing stored. Remaining: upstream Global score is holistic 1–5, NOT an arithmetic probability. No invented weighted formula/experience; golden JD/CV and uncertainty tests required  |
| ATS/pdf/text/latex/latex-tex, tailoring/writing guardrails; catalog (C) | CAREER-01/02, owned resumes/templates | ATS-compatible PDF, exact resume revisions, no invented achievements | PORT_PYTHON | Partly ported: text/ats/cover ported 2026-11-12: ATS plain-text CV from verbatim CV lines with a printable page (browser PDF); styled HTML and escaped LaTeX layouts plus local-Ollama bullet rewording with deterministic invention checks ported 2026-11-12. Remaining: inspect actual generation/scoring/tests first; no permanent Node runtime  |
| Resume versions/master-profile/intake/interview/add/expand; DATA_CONTRACT/catalog (S/C) | CAREER2-001, CAREER-01 | Review deltas, source evidence and stale-decision invalidation | PORT_PYTHON | Deferred; private originals/owner review/contradiction tests; AI output cannot invent credentials |
| Cover/email/contacto/apply and reviewed attachment/form proposals; catalog and reply contract (S/C) | CAREER-04, CAREER2-002 | Grounded drafts and user-visible form preparation; explicit send/submit/disclosure | PORT_PYTHON | Partly ported: cover letter and six email drafts ported 2026-11-12, read-only, never sent; CAREER2-002 slice 2026-11-12: attachment manifest and signed send confirmation for owner-reviewed email (owner approval 2026-11-12); job-board form submission not done (employer API key, CAPTCHA); CAREER2-002 UNACCEPTED. Remaining: no automatic application or recruiter messaging; malicious JD/attachment/correction tests  |
| Tracker/outcome/archive, status/follow-up/reply receipts; DATA_CONTRACT (S), mode internals C | CAREER-05, CAREER-04, existing outcomes | Preserve accepted outcome tracking; port missing reminders/reply review only | PORT_PYTHON | Deferred; idempotent correction/replay/owner/timezone tests; accepted CAREER-05 not rebuilt |
| Deep/company research/interview-prep/redflags/practice/debrief/STAR; story-bank source/test (S), other modes C | CAREER-07 | Real candidate examples, role-specific rehearsal and sourced company evidence | PORT_PYTHON | Partly ported 2026-11-12 (pin 775861b): owner-written STAR+reflection stories and post-interview debriefs per saved job, story bank across jobs; story figures missing from the current CV listed as not in your CV (story-provenance rule); nothing generated. Ported 2026-11-12 (same pin): deep.md research checklist naming only company and role, owner research notes with a source link per axis; interview/practice question order (real questions first, then round defaults) with saved answers checked for length, reflection and figures not in the CV, plus optional comments from the owner's local Ollama model only (withheld when they bring in figures not in the answer or CV; nothing stored); sessions README transcript import (front matter, speaker turns, competency tags, stated priorities; practice/mock carry no signals); interview-redflag four-signal score and levels from signals the owner marks on real rounds. Step 2c ported: protected-grounds.yml's three verified rows (Ontario, Japan, Germany) with ALFRED's own topic hints; jurisdiction chosen by the owner (no profile location field; no row for India, so not checked); one question is an observation, two counted questions in a round add the signal to the score; grounds with legitimate contexts are named and never counted; never a legal verdict. Step 2b ported: entry-level label plus a stated pay figure in the saved posting plus a catalogue skill the posting never names, reported apart from the score. Not ported: owner below-market notes for 2b, blacklist suggestion, retracted-claims file |
| Offer-prep/negotiation/salary observations and progression; DATA_CONTRACT (S), salary-gap internals C | CAREER-06/08, FIN-07 scenarios | Source/date/currency, desired/advertised/actual distinction; never projected salary as cash | PORT_PYTHON | Partly ported: offer-prep clause walk and same-currency pay gaps ported 2026-11-12; no verdicts, no stored offer text; statutory notes stay lawyer questions. Remaining: inspect salary/outcome tests, no predictive claims absent held-out outcomes; currency policy gated  |
| Patterns/calibrate/retro and advisory learning; catalog (C) | CAREER-08, AI-14/16, existing reviewed learning | Outcome-supported calibration and reviewed proposals only | PORT_PYTHON | Partly ported: patterns report ported 2026-11-12 (5-sent floor, no recommended threshold); calibrate ported 2026-11-12 (calibrate.mjs bands, per-band floor 5, separating/flat/inverted/insufficient, advisory only); retro EXCLUDED: it turns agent-session corrections into rule files, which has no ALFRED equivalent. Remaining: no automatic scoring/model/code changes; genuine outcomes/consent prerequisites  |
| Agent-inbox/session continuation | Existing EXECUTION_STATE/queue and bounded job recovery | Preserve ALFRED continuation contract rather than duplicate a CLI inbox | EXCLUDE | Infrastructure-only upstream workflow; no user feature discarded |
| CLI installers/updater/system-layer tooling, separate Node/Go dashboards, wholesale translations/layout ecosystem | Existing Django desktop architecture | No unrelated platform conversion | EXCLUDE | Infrastructure-only; user data and useful business modes stay mapped above |

## Web Intelligence (AWIE) — S

Reviewed 2026-11-11 for the owner's ALFRED 2.0 brief (section 11). Inspection level **S** for
`scrapling/__init__.py` and `scrapling/parser.py` imports/storage at the pin; other modules **C**.
PyPI and GitHub list no security advisories for 0.5.1 (released 2026-11-04). Nothing installed or copied.

| Feature / upstream source at S pin | ALFRED equivalent / target | Gap / intended refinement | Disposition | Status, dependencies and validation |
| --- | --- | --- | --- | --- |
| `Selector` CSS/XPath/text parsing on lxml; `scrapling/parser.py` (S) | BeautifulSoup + JSON-LD extraction in `apps/career/services/job_intelligence.py` | Faster lxml parsing; same selectors. Core deps lxml (already pinned 6.1.3), cssselect, orjson, tld, w3lib, typing_extensions | ADAPT_ALFRED | Deferred pilot. Feed only bytes returned by `alfred_ai/services/public_http.py` (HTTPS, no redirects, cookies, proxy or credentials). Owner approved the core `scrapling==0.5.1` dependency (no extras) for this Career pilot on 2026-11-11; add it no earlier than 2026-11-18 (14 days after release), with the CI reviewed-source pin move |
| Adaptive element relocation after layout change; `parser.py` `adaptive`, `core/storage.py` `SQLiteStorageSystem` (S/C) | Layout-change detection required by brief 11.7 | Default store is `elements_storage.db` inside the installed package: outside private storage, read-only when packaged. Use only with an ALFRED-owned store under the private data dir, or keep disabled. A relocated match is a candidate, never a silent replacement of verified data | ADAPT_ALFRED | Deferred; acceptance needs saved synthetic before/after layout fixtures showing correct relocation and fail-closed mismatch, compared with the BeautifulSoup baseline |
| `Fetcher`, `AsyncFetcher`, `StealthyFetcher`, `[fetchers]` extra: curl_cffi impersonation, playwright/patchright, browserforge, apify-fingerprint-datapoints (C) | `public_http.py` secure boundary | Browser/TLS fingerprint spoofing and stealth automation conflict with brief 11.4 (no stealth, identity rotation or bot-detection evasion) and bypass the SSRF/redirect/size boundary | REJECT | Never installed. Any later JavaScript rendering needs its own reviewed, policy-enforced isolated adapter (brief 11.14) |
| `[ai]` MCP server, `[shell]`, spiders/crawl engine (C) | Read-only tools USE-04; queue/Huey | Arbitrary model-driven fetching and unbounded crawling are outside the permission model | REJECT | Use ALFRED's own allowlisted tools, quotas and Huey jobs instead |

Pilot order once approved: one permitted public source, Career job-page parsing behind a side-by-side
comparison with the current parser on synthetic fixtures; adopt only on measured improvement with no regression.

## Validation and adoption rule

For the selected row, pin/recheck component source and tests, trace ALFRED callers,
record one disposition and smallest gap, then run focused backend, relevant actual
Chrome/Axe, privacy/ownership, financial reconciliation and failure/offline tests.
Separate synthetic/local/provider/packaged/real-account results. All unselected
implementations remain deferred; this matrix adds no acceptance counts or queue jumps.
Source inspection receipts/pins are cached under ignored `artifacts/sprint-8f505a3/`.

## Upstream gap build — 2026-11-18

Pins inspected at code level: TradingAgents main `9fa1196f`, career-ops main `fe9cb888`, TREK main `2bcfc1bf`.
Local synthetic tests only; no hosted CI on these commits yet; live accuracy unverified.

| Feature / upstream source at pin | ALFRED equivalent / target IDs | Gap / intended refinement | Disposition | Status, dependencies and validation |
| --- | --- | --- | --- | --- |
| Aggressive/conservative/neutral risk debators, debate rounds, reflection; `agents/risk_mgmt/`, `graph/reflection.py` (T) | INV-04, INVEST2-001; `research_debate.py` | Grounded sentences only; reflection appended to settled accepted calls | IMPLEMENT_INDEPENDENTLY | `tests.test_research_desk` PASS; desk browser test PASS |
| Prediction-market context (T dataflows) | INV-04; `research_sources.prediction_markets` | Polymarket public search, context only, "not a forecast" | IMPLEMENT_INDEPENDENTLY | Owner approval 2026-11-18; live check returned markets |
| master-profile, expand, discover, gambit, retro modes (C) | CAREER2-001, CAREER-08; `career_tools.py` | Owner ticks each fact; public board JSON only; local model; rules re-validated | PORT_PYTHON | MIT attribution in source; `tests.test_career_tools` PASS; browser test PASS |
| reply-watch mode (C) | CAREER-05; `reply_watch.py` | Read-only inbox through the person's own Gmail (gmail.readonly) or Outlook (Mail.Read) since 2026-11-19 (IMAP removed); plain rules, no model, Apply only by owner | PORT_PYTHON | Owner approval 2026-11-18 (mailbox read); synthetic Gmail/Graph tests PASS; live NOT_RUN |
| Posting signals 13, 15, 16, 19, 20 (C) | CAREER-02; `evaluation.posting_notes` | Jurisdiction signals 08-12, 14, 17, 22 not ported (no verified law tables) | PORT_PYTHON | `tests.test_career_evaluation` PASS |
| H-1B sponsor signal (C) | CAREER-02; `h1b_sponsor.py` | Owner-downloaded DOL LCA file read locally; no PERM evidence | PORT_PYTHON | DOL blocks automated access; synthetic xlsx tests PASS |
| Reservations, GPX tracks, places import (R) | TRAVEL; `trip_tools.py` | Records only, never books; AI fields must appear in the confirmation | IMPLEMENT_INDEPENDENTLY | No AGPL code copied; `tests.test_trip_tools` PASS; browser test PASS |
| Transit and holiday/vacation planner (R) | TRAVEL; `GoogleTransit`, `NagerHolidays` | Google only for transit; Nager.Date for holidays (no India coverage) | IMPLEMENT_INDEPENDENTLY | Owner approval 2026-11-18; Nager live check PASS; Google transit faked in tests |
| Collaboration, cost splitting, public share, photo book (R) | none | Out of scope | EXCLUDE | Not approved |

## Career Ops gap review — 2026-12-18

Owner: "lots of company names seem to be missing". Inspected career-ops main `fc4f62aa` (code MIT; `employers/` data CC BY 4.0,
with third-party notices) and https://career-ops.org/map. Local synthetic tests only; live boards not read.
Second pass the same day (owner: "find a better way of doing it if not adopt"): every DEFER and SKIP row below was redone or
replaced. Each reader was also checked once against two or three real public boards on 2026-12-18 (public job lists only,
nothing about the owner sent).

| Feature / upstream source at pin | ALFRED equivalent / target IDs | Gap / intended refinement | Disposition | Status, dependencies and validation |
| --- | --- | --- | --- | --- |
| Employer registry, Greenhouse/Lever/Ashby rows; `employers/boards/` (C, CC BY 4.0) | CAREER-03; `employer_registry.py`, `apps/career/data/career_ops_employers.tsv` | ALFRED only guessed a board id from the name, so companies such as Razorpay (`razorpaysoftwareprivatelimited`) were never found. 12,746 boards, retired rows dropped; credit line and upstream notices shipped with the data and the installer | ADOPT | `scripts/import_career_ops_employers.py`; `tests.test_career_tools` PASS |
| Registry rows on 23 other systems (about 46,800); `providers/*.mjs` | CAREER-03; `job_sources.py` | A reader per system. Free JSON APIs: SmartRecruiters, Workable, Recruitee, Breezy, Pinpoint, Rippling, Taleez, ClearCompany, Oracle Recruiting, ADP, Phenom, JOIN (GraphQL), Cornerstone (anonymous token). Feeds: Teamtailor RSS, Homerun Atom, Personio XML (no DTDs). Page reads, robots.txt first, listed in `PUBLIC_PAGE_READS`: Paylocity, JazzHR, SuccessFactors, Avature, PageUp, and the first step of JOIN, ApplicantPro and Cornerstone. Workday's Cloudflare check refuses automated readers; ALFRED does not get around bot checks, so Workday companies are watched as a careers link | ADOPT (Workday: link) | 59,528 boards; 25 of 26 systems read live boards in the 2026-12-18 check; `tests.test_career_job_sources` PASS |
| Search companies, follow a company (map `/map/companies`, Save/Saved) | `career_tools.search_companies`, Companies to watch | Search the known list and watch with one click; resolve tries known boards first, then guesses | ADAPT | Chrome `test_career_company_registry_search_watch_and_map_filters` PASS, axe and contrast both themes |
| Employer's own name on a posting (registry `name`) | `job_intelligence._public_board_posting` | Ashby and Lever postings showed the title-cased board id ("Deepl") | ADAPT | `tests.test_career_job_http` PASS |
| EU Lever boards (`api.eu.lever.co`; `providers/lever.mjs`) | `career_tools._board_jobs` | Watched EU Lever boards were read from the US API | ADOPT | `tests.test_career_tools` PASS |
| Map filters Remote and Posted 7d; workplace type over the remote flag (`providers/ashby.mjs`) | `career_tools.open_roles` | Open roles had no remote or date filter and no posting date | ADAPT | Undated jobs are left out when the date filter is on; newest first |
| Map globe, cities, countries, compare cities, job counts per company | `job_sources.places` | The map needs the hosted index of 2.44 million postings. Instead, open roles and job-site results show "Where they are": remote, else the country, with counts | ADAPT | Chrome registry test PASS |
| Map MCP server and "search from your AI agent" | ALFRED's local MCP (`alfred_mcp`, `assistant_tools.TOOLS`) | That registry holds reviewed, cited reads of the owner's private data; adding public job search to it would change a reviewed AI safeguard. Company and job-site search stay in Career tools | SKIP | Needs its own reviewed decision |
| Fit score 1-5 with evidence and verdict | `application_kit.triage`, `evaluation.evaluation_report` | Already ported (PASS/MARGINAL/FAIL wording) | ALREADY_PORTED | M-C3 |
| Tracker states (`templates/states.yml`) | `application_tracker.STAGES` | Already ported | ALREADY_PORTED | M-C1 |
| Block H draft form answers at score 4.5+ (`modes/oferta.md`, `modes/auto-pipeline.md` step 4) | CAREER2-002; `bullet_rewrite.form_answers`, `/api/career/job-analyses/<id>/form-answers/` | The local model drafts an answer per pasted form question, or the four generic ones; an answer with a number, name, tool or scope the CV, job and question do not state is withheld. Gated at triage 4.5. Nothing is saved or sent | ADAPT | Model faked in tests; `tests.test_career_bullet_rewrite` PASS; Chrome `test_career_form_answers_drafted_only_for_a_strong_match_and_never_sent` PASS |
| Other scanners (`providers/hackernews.mjs`, himalayas, jobicy, workingnomads, weworkremotely, 4dayweek, mycareersfuture, pythonorg, jobstreet, instahyre) | `job_scanners.py`, Career "Search job sites" | Read through free APIs and feeds, only the role words sent: HN "Who is hiring" (Algolia), Himalayas, Jobicy, Working Nomads, We Work Remotely, 4 Day Week, MyCareersFuture, Python.org. SEEK, Jobstreet and The Muse refused automated readers and Instahyre's API answered 404 (2026-12-18), so they and Naukri are search links | ADOPT | 7 of 8 read live; HN's Algolia timed out after one good reply (retried); `tests.test_career_job_sources` PASS |
| Contributing a company back to the registry (`employers/inbox/`) | `career_tools.resolve` `in_registry` | ALFRED never publishes. When a board is found by guessing, Career says it is not in the Career Ops list yet and links the registry, so the owner can suggest it themselves | ADAPT | `tests.test_career_tools` PASS |
| Go dashboard | Career page | Owner rule: no Go backend. The Career page already shows the pipeline, open roles and job-site results | SKIP | Nothing to build |

## Career Ops full parity review — 2026-12-22

Owner: "compare and add whats left until all functionality is 100%". career-ops main `7e3cf45b813541a64d15e983a37fbce767be85eb`
(code MIT, `employers/` data CC BY 4.0), read as untrusted data and never run. Every root tool (204), mode (60), job
provider (208) and plugin (4) at that pin has one line below. No upstream code is copied; attribution is in each source file.
Tests use synthetic data: `tests.test_career_ops_parity`, `tests.test_career_job_sources`, `tests.test_career_tools` and the Chrome
test `test_career_ops_extras_leads_and_bulk_discard`.

### Tools and modes

| Upstream tools (`*.mjs`) | Upstream modes | ALFRED | Disposition |
| --- | --- | --- | --- |
| closing-soon, role-clarity, detect-reposts, precheck-duplicate, company-history | - | `posting_checks.py`, evaluation block G: closing date, no-sponsorship words, six role-clarity points, reposts, already applied, your record with the company | PORT_PYTHON |
| check-liveness, liveness-api, liveness-browser, liveness-core, role-change-radar, himalayas-posting | - | `job_sources.still_open`, "Still open?": closed, open or unsure, and saved lines that have gone | PORT_PYTHON |
| verify-ats, ats-payload, negotiation-roi, all-in-comp | ats, contacto | `application_extras.py`: ATS check of the CV's text (layout is not judged), LinkedIn note, negotiation points, all-in pay (Decimal, one currency) | PORT_PYTHON |
| plan-ics, ics-interview, panelist-roles | interview/plan | `application_extras.py`: prep plan, .ics export and invite reading, what each named interviewer usually asks. Nothing stored | PORT_PYTHON |
| match-star, weekly-digest | - | `interview_notes.py`: stories matched to a question, weekly digest | PORT_PYTHON |
| funnel-velocity, rejection-latency, close-stale, skip-blockers | - | `application_tracker.pace`: median days per step, silence after interviews, stale list with owner-ticked bulk discard, skills missing in discarded jobs | PORT_PYTHON |
| linkedin-import, linkedin-watch, linkedin-join, company-funded | ideas | `career_leads.py`: pasted LinkedIn alert, Connections.csv match (uploaded, never kept), funding headlines, project ideas from the local model | PORT_PYTHON |
| application-answers | proposal, apply | `bullet_rewrite.form_answers`: the posting's own questions; an ungrounded answer is withheld; never sent | PORT_PYTHON |
| discover-ats, ats-vendor, branded-successfactors, url-key, provider-id-cache, scan, scan-ats-full, scan-hn, role-matcher, title-keywords | scan | `job_sources.from_url`: a pasted careers link names its job system; `job_scanners.py` areas; registry refreshed at this pin (59,668 boards) | PORT_PYTHON |
| classify-tier, prescore, keyword-match, jd-years, jd-skill-gap, skill-extract, skill-proof, skill-proof-core, calibrate, analyze-patterns, upskill, salary-gap, stats, funnel-stages, interview-jd-terms, rank-pipeline, batch-tailor, evaluation-cache, evidence-freshness, reeval-candidates | _shared, oferta, ofertas, triage, calibrate, patterns, upskill, training, project, titles, batch, auto-pipeline, deep | Triage, A-G evaluation, calibration, patterns, upskilling, title and plan checks (`application_kit.py`, `evaluation.py`) | ALREADY_PORTED |
| build-cv-html, build-cv-latex, generate-cover-letter, generate-latex, generate-pdf, extract-latex-content, patch-latex-content, cv-experience-order, cv-title-check, cv-sections-core, cv-lexicons, cv-templates, cv-sync-check, verify-cv-facts, verify-cv-structure, story-provenance-check, theme-style | pdf, latex, text, cover, email, _writing | Tailored CV, cover letter, email drafts, printable and LaTeX CV; every number and skill must be in the CV | ALREADY_PORTED |
| tracker, tracker-links, tracker-parse, tracker-utils, set-status, outcome, followup-cadence, followup-seed, assessment-log, add-entry, dedup-tracker, merge-tracker, normalize-statuses, find, debrief-sync, process-quality, invite-match | tracker, followup, outcome, offer-prep, interview, interview-prep, interview-redflag, interview/debrief, interview/practice, add, pipeline, _offer-verification, _tracker-tsv | Tracker stages, follow-ups, outcomes, interview notes, practice, offer reading, red flags | ALREADY_PORTED |
| career-profile, intake, github-evidence, discover-new-companies, reply-watch, reply-matcher, paste-reply, dead-boards, empty-boards | master-profile, intake, expand, discover, gambit, retro, reply-watch | Master profile, GitHub facts the owner ticks, company discovery, unposted-role pitch, retro rules, employer replies (read-only Gmail or Outlook, or a pasted email) | ALREADY_PORTED |
| sponsor-check | - | US visa sponsor history from an owner-downloaded Department of Labor file | ALREADY_PORTED |
| contacts, contact-extract, contact-lookup | - | Contacts: the owner's Google Contacts search (read-only) plus the Connections.csv match. ALFRED keeps no second list of other people's details | ALREADY_PORTED |
| fetch-jd, capture-jd, jd-capture, read-known-jd, archive-posting, check-jd-archive, posting-guard, robots-check, user-agent, privacy-status, pii-workspace, validate-untrusted-content-coverage | - | Reading a posting and keeping its text with the job; injection guard; robots.txt; privacy | ALREADY_PORTED |
| scan-dayforce, scan-topdev, scan-seek, scan-interamt | - | No reader: a cookie-bound session (Dayforce), a Cloudflare check (TopDev), refused readers (SEEK), no public API (Interamt) | LINK |
| prepare-application, browser-extract, capture-server, playwright.cv.config, apply-scope, confirm-at-employer, attach-pdf | capture | Fills the employer's form in a browser. ALFRED drafts, the owner submits; sending needs approval per item | NOT_APPLICABLE |
| filter-audit, discard-analytics, coverage-check, audit-portals, validate-portals, verify-portals, portal-health-lock, inbox-skip, fingerprint-core, jd-similarity, employers-gap, employers-pick, harvest-buildlist, history-ats-seeds | - | Tuning reports for upstream's keyword filter files and board list. ALFRED has a target-role list and lists every failed site instead | NOT_APPLICABLE |
| writing-profile, cv-voice | - | Writing-style measuring. Covered in another way: retro rules the owner ticks | NOT_APPLICABLE |
| hired-wall-build, hired-share, manifesto, community-asks | _community-asks | Public Hired Wall, manifesto, community asks and registry sharing. ALFRED publishes nothing | NOT_APPLICABLE |
| agent-inbox, application-artifacts, backup, batch-evaluate-gemini, build-dashboard, check-output-names, check-table-freshness, clean-markers, doctor, eval-golden, fix-report-links, fix-slugs, gemini-eval, i18n-drift, img-to-pdf, import-tracker, install-latex-engine, jsonc-parse, learn, listing-fingerprint, mark-pdf-ready, migrate-scan-runs, ollama-eval, onboard-write, openai-eval, openai-tailor, openrouter-runner, path-resolver, persist-evaluation-report, pipeline-lock, plugin-audit, plugin-install, plugins, profile-language, reconcile-pipeline, remember-cli, reserve-report-num, scan-local-lib, seed-fixture, session-activity, sync-batch-input, sync-pdf-flags, test-all, tracker-sync-check, update-system, updater-migration-tests, upgrade-tests, validate-plugin-registry, validate-profile, validate-system-paths-coverage, validate-template-pack, validate-template-registry, verify-all, verify-pipeline, verify-tracker-url-match | README, _brief.template, _custom.template, _files, _headless, _markets, _onboarding, _profile.template, agent-inbox, update, latex-tex, interview/README | Command-line plumbing, file formats, other AI providers, installers, updaters, checks of upstream's own files. ALFRED has its own database, local model, installer and tests | NOT_APPLICABLE |

Translated modes, market notes and the A-G signal files under `modes/` are upstream's own language and region packs. ALFRED is in
English, and the jurisdiction signals stay out because there are no verified law tables (see 2026-11-18).

### Job providers

Checked once on 2026-12-22 against public job lists or upstream's own sample links; only role words were sent.

| Providers | How ALFRED treats them |
| --- | --- |
| 4dayweek, a16z-speedrun-talent, adp-myjobs, amazon, applicantpro, arbeitsagentur, ashby, avature, bamboohr, breezy, careerpuck, clearcompany, cryptocurrencyjobs, csod, eightfold, epam, gem, getonbrd, google, greenhouse, hackernews, harri, hibob, higheredjobs, himalayas, hirehive, homerun, ibm, internshala, itjobs, jazzhr, jobicy, jobspresso, join, justjoin, kalibrr, keka, landingjobs, lever, manatal, mycareersfuture, nodesk, nofluffjobs, oraclecloud, pageup, paylocity, personio, phenom, pinpoint, platsbanken, polymer, pythonorg, recruitee, remote-com, remotli, ripplehire, rippling, smartrecruiters, startup-jobs, successfactors, taleez, teamtailor, thehub, tiktok, traffit, trakstar, turbohire, ukg-ready, ultipro, weworkremotely, workable, workingnomads, yourator, zoho-recruit | Read by name (74): registry boards, a pasted careers link, or "Search job sites". In the live check Working Nomads and Platsbanken timed out, and RippleHire, TurboHire and Polymer had no public sample to try, so those three rest on synthetic tests |
| arbeitnow, remotive, remoteok | Already read as job-market evidence |
| atlassian, builtin, bulldogjob, ethz, hrlab, odoo, wellfound | Read by the general careers-page reader from a pasted link: published job data (JSON-LD) first, else links to single postings |
| workday, darwinbox, apple, instahyre, jobstreet, themuse, jobbankca | A link the owner opens: the site refuses automated readers, sends its robots.txt elsewhere, or did not answer. Darwinbox answered HTTP 403 |
| bite, candidateportal, computrabajo, glints, goldman, hireclick, itviec, jobscz, kariyer, occ, softgarden, talentlink, techinasia, tenstreet, vdab | Refused ALFRED's reader (HTTP 401 or 403, or robots.txt). ALFRED does not get around this |
| comeet, cvwarehouse, deel, dvinci, flatchr, higherme, hiringroom, inrecruiting, jobvite, kula, lucca, onlyfy, prevueaps, prospective, radancy, redrover, refline, talentsoft, umantis, varbi, velorahr, werecruit, workstream | PORTED (23), re-read 2026-12-23 at `3669d390`: each has its own reader, written for ALFRED, and answered with a real public board on 2026-12-23 (Comeet's board had no open job that day). Umantis, Talentsoft and Varbi give no place |
| adp-workforcenow, applicantstack, appone, careerplug, collage, dover, easycruit, emply, factorial, hiringthing, hrmanager, icims, inhire, jibeapply, jobylon, reachmee, talentech, taleo, verismo | PORTED, synthetic only (19): reader written from upstream's endpoint and fields and tested on made-up replies; no real board was read (none known, or, for iCIMS, its address does not resolve on this network) |
| gupy, manfred, solidjobs | PORTED (3) as job sites in "Search job sites"; each feed was read on 2026-12-23 |
| aldi-nord, alibaba, bolt, bwi, dassault, deutschebahn, garena, hecklerkoch, meituan, rheinmetall, tencent, tkms | NOT_NEEDED (12): one employer's own site; the general reader tries a pasted link |
| agentic-jobs, careerviet, empfehlungsbund, flowxtra, generalist-world, itjobbank, jobindex, joinup, level, magneto, netempregos, pracecz, senjob, talents-connect, telegram-channel, tes, wttj | NOT_READ (17): a job portal or community list outside the owner's search; a pasted link gets a plain "could not read" answer |
| beesite, bizneo, concludis, consider, eploy, feishu-jobs, getro, peoplesoft, rexx, successfactors-classic, viterbit, wp-job-manager | NOT_READ (12): mostly runs on the employer's own address, so a link does not name the system; the general reader tries it |
| applitrack, echojobs, germantechjobs, larajobs, mokahr, neogov, paycom, recman, schoolspring, taleobe, torre, yobber | NOT_READ (12): EchoJobs and Torre closed; LaraJobs' feed is gone and GermanTechJobs moved behind a sign-up (2026-12-23); Recman refuses readers; MokaHR scrambles its list; Yobber and Paycom need a key taken from their page; Taleo Business listed nothing; NEOGOV's robots file is unreadable; AppliTrack and SchoolSpring were not built |
| notion, local-parser, career-ops-index, sitemap | Not a job site: a Notion page, a local file parser, upstream's hosted index and a sitemap helper |

### Plugins and other parts

| Upstream | ALFRED | Disposition |
| --- | --- | --- |
| `plugins/gmail` | Employer replies through the person's own Gmail or Outlook | ALREADY_PORTED |
| `plugins/h1b-sponsor` | US visa sponsor history | ALREADY_PORTED |
| `plugins/notion`, `plugins/apify` | None. They send career data to an outside account | NOT_APPLICABLE |
| `web/`, `dashboard/` (Go), `batch/`, `scaffolder/`, editor packs | The Career page. Owner rule: no Node or Go backend | NOT_APPLICABLE |

Fixed on the way: ALFRED's robots.txt check now follows RFC 9309 (the longest matching rule decides, `*` and `$` work). Before, a
file that said "Disallow: /" and then "Allow: /careers" was read as a refusal, and a wildcard refusal was missed.

Rechecked 2026-12-23 at main `1712521498554d4a3ce9e306e8435dc5f3538930` (19 commits later). Four fixes applied to work ALFRED also does
and were written independently: pay "pcm" is monthly (`17125214`), a closing date after a weekday or "extended to" (`2aea918c`), Avature
`Job-Description` and `FolderDetail` links (`fc9e4de4`), and a refused or conditional interview is not an interview (`3ea8ed0c`). The other 15 change upstream's own tracker
files, LaTeX build, web page, CI and an optional link on CV awards: NOT_APPLICABLE.

Rechecked 2026-12-23 at main `3669d390dabba8011548b9cdf31608776ca711dc` (42 commits later; no new tool, mode or job source). Its cases were
tried on ALFRED's own functions. Written independently: a refusal holds to the end of its sentence (`d82567ab`), "401k" alone is the pension
plan while a 401k bound is pay (`4322e635`), "45 000 €" and "45.000 €" (`df24de65`), a country code at the end of a place (`8165193e`), and
instructions to an AI in more wordings, fullwidth letters or Markdown (`69454986`). Reading pay from text with very long blank runs is now fast. Not needed:
the stray `gh_jid` link, "or equivalent" years and borrowed-tool fixes (`ee7c83c1`, `2b1441c7`, `3359446d`). The rest change upstream's own
tracker files, batch runner, dashboard, web page and privacy filter: NOT_APPLICABLE.

## Local assistant — J (OpenJarvis) — 2026-11-25

Owner request (session of 2026-11-25): scan OpenJarvis in depth and add what helps, keeping security in mind; no crypto mining;
Docker not required. Shallow clone at the pin read in a scratch folder, never run. Inspection **S** for
`learning/routing/complexity.py`, `security/injection_scanner.py`, `mining/`, `analytics/client.py`, `learning/`,
`traces/` and `memory/` imports; other modules **C**.

Ledger check: the learning, trace and memory code does not import or call the mining code. Mining (Pearl) is off unless
a `[mining]` config section exists and submits only proofs to its gateway. The only other outbound path is opt-in
PostHog analytics (ALFRED now has its own, allow-listed sender). Learning data is therefore not shared as a ledger at this pin; ALFRED adopts neither part.

| Feature / upstream source at J pin | ALFRED equivalent / target IDs | Gap / intended refinement | Disposition | Status, dependencies and validation |
| --- | --- | --- | --- | --- |
| Query complexity score and tiers; `learning/routing/complexity.py` (S) | AI-15; `question_complexity.py`, `hybrid_intelligence.easy_question` | Same signals and weights, money words added to the arithmetic signal; simple Finance, Travel and Career lookups use the fast local model, anything with arithmetic, comparison or advice keeps the main one | ADAPT_ALFRED | Apache attribution and change note in source; `tests.test_local_thinking` PASS (commit `0c3bfff`); answer quality on the owner's PC not measured |
| Per-request timing and model in traces; `traces/` (C) | AI-15; `local_model` and `answer_seconds` on a local answer | Shown beside the answer only; nothing stored or sent, no analytics | IMPLEMENT_INDEPENDENTLY | `tests.test_local_thinking` PASS (commit `0e8b701`) |
| Prompt-injection patterns; `security/injection_scanner.py` (S) | AI-12, INV-04; `prompt_injection.py` in `web_lookup.search` and `research_social` | Web results and Reddit titles that match are left out before any model reads them; prompts still treat all text as data | ADAPT_ALFRED | `tests.test_assistant_web_lookup`, `tests.test_research_desk` PASS (commit `54cadcd`); patterns are not a complete defence |
| Morning digest agent and spoken output (C) | AI-18; Home "Read my briefing" with the existing Piper voice | Reads Home's own figures, attention items and next trip; no news feed, no model call | IMPLEMENT_INDEPENDENTLY | `tests.test_home_page` PASS and three Home Chrome tests PASS (commit `736ec03`); not heard on the owner's PC |
| Pearl crypto mining; `mining/` (S) | none | Owner: no mining on this PC | EXCLUDE | Not copied or installed |
| PostHog analytics; `analytics/client.py` (S) | `alfred_ai/services/usage_analytics.py`, page and local-answer events | Owner 2026-11-25: use it, never sensitive data, ALFRED decides. Sends whenever `ALFRED_POSTHOG_PROJECT_KEY` is set (EU or US PostHog Cloud only); allowlist: page route name, answer topic, fast/main model, rounded seconds, thinking, web used. One random ID per PC, no person profile, no GeoIP. `ALFRED_USAGE_ANALYTICS=false` stops it | IMPLEMENT_INDEPENDENTLY | No upstream code; `tests.test_usage_analytics` 5 PASS; no live PostHog project checked |
| Docker code interpreter, shell and sandbox tools (C) | none | Owner: Docker not required | EXCLUDE | Not copied |
| Telegram channel; `channels/telegram.py` (S) | `alfred_ai/services/telegram_bot.py`, Settings > Telegram | Owner 2026-11-25: bots outside sensitive finance. Upstream answers any chat when its allow-list is empty; ALFRED answers only private chats linked by a one-time 8-digit code from Settings (5 wrong codes an hour per chat), each chat sees only its own person. Next trip, due career follow-ups, non-money Home notices and public questions from web results only; never money, documents, memories or chats; replies only | IMPLEMENT_INDEPENDENTLY | No upstream code or python-telegram-bot dependency; `tests.test_telegram_bot` 7 PASS; no real bot checked |
| Skills and GitHub skill sources; `skills/`, `skills/sources/github.py` (S/C) | `apps/ml_engine/services/skills.py`, Settings > Skills | Upstream skills are tool-step pipelines and imported packs may carry scripts; ALFRED keeps text only, imported from one GitHub .md/.txt file for review, saved on the person's approval (SHA-256 of the approved text), rejected when the injection patterns match. Owner 2026-11-25: may guide Money and Documents questions too, local model only, never cloud, Telegram or agents | IMPLEMENT_INDEPENDENTLY | `tests.test_skills` 5 PASS; Settings Chrome test with axe light/dark PASS |
| A2A server; `a2a/server.py`, `a2a/protocol.py` (S) | `alfred_ai/services/agent_link.py`, `/.well-known/agent.json`, `/a2a/tasks` | Upstream runs without auth when no token is set; ALFRED always needs a Settings token (hash stored, shown once), serves only loopback and home ranges (10/8, 172.16/12, 192.168/16, fc00::/7), `tasks/send` and `message/send` only, answers are the Telegram read-only set | IMPLEMENT_INDEPENDENTLY | `tests.test_agent_link` 3 PASS; no real agent checked |
| Other messaging channels (Slack, Discord, WhatsApp and others) (C) | none | Not asked for; Telegram covers the need | DEFERRED | Not built |

## Assistant gaps — J (OpenJarvis) — 2026-12-02

Re-read at main `9acb08edb8cf6bf20e24682e384f3fb2cfc5e065` (Apache-2.0) from the owner's local copy, read only; nothing
was run, installed or copied. Each adopted idea is an independent implementation on existing ALFRED services, tracked
as an ASSIST2 story in its own ledger (not the 143, the 13 or the 12).

| Feature / upstream source at pin | ALFRED equivalent / target IDs | Gap / intended refinement | Disposition | Status, dependencies and validation |
| --- | --- | --- | --- | --- |
| User's local time and zone in the prompt; `prompt/time_context.py` | ASSIST2-001; `hybrid_intelligence.now_line` | Local prompt (and Telegram answers) get date, weekday, time and this PC's zone; Gemini gets the date only, as the zone names the country | IMPLEMENT_INDEPENDENTLY | Prompt tests in `tests.test_hybrid_intelligence`; MCP returns records, not model answers, so it needs no clock |
| Session compression; `sessions/compression.py` | ASSIST2-002; `hybrid_intelligence.earlier_summary` | Upstream clips old messages; ALFRED's local model summarises dropped turns as unverified dialogue, never sent to Gemini | IMPLEMENT_INDEPENDENTLY | Test in `tests.test_hybrid_intelligence` PASS |
| Morning digest agent; `agents/morning_digest.py` | ASSIST2-003; `alfred_ai/services/briefing.py`, Home | One linked Home briefing from existing parts, read aloud offline; no model-written figures | IMPLEMENT_INDEPENDENTLY | Partial: tests and Chrome PASS; trip weather and outside calendar events not included |
| Channel pushes | ASSIST2-004; `telegram_bot.push_due`, Settings > Telegram | Off by default; full text after owner opt-in; own linked chats only | IMPLEMENT_INDEPENDENTLY | Tests and Chrome PASS; no live send |
| Deep research and loop guard; `agents/deep_research.py`, `agents/loop_guard.py` | ASSIST2-005; `assistant_tools.execute_tool` | Read-only, cited, local, step limit and repeated-call stop | IMPLEMENT_INDEPENDENTLY | Done 2026-12-02: `cross_research.py`, no OpenJarvis code copied; scripted-model tests only |
| Model catalog and picker | ASSIST2-006; `alfred_ai/services/local_models.py`, Settings | Installed names only; env stays the default | IMPLEMENT_INDEPENDENTLY | `tests.test_local_models` and a Chrome test PASS |
| Data-boundary audit; `security/data_boundary_audit.py` | ASSIST2-007; `alfred_ai/services/data_boundary.py`, Diagnostics | Built from settings only, never private records | IMPLEMENT_INDEPENDENTLY | `tests.test_data_boundary` and a Chrome test PASS |
| Voice output (TTS); Named in the 2026-12-02 audit inventory; upstream source not inspected (UNVERIFIED) | ASSIST2-008; `speech.py`, installer | Piper as a separate shipped program (GPL kept out of ALFRED.exe); Kokoro only if fast enough | IMPLEMENT_INDEPENDENTLY | Planned (owner approved 2026-12-02) |
| Model evaluation sets; Named in the 2026-12-02 audit inventory; upstream source not inspected (UNVERIFIED) | ASSIST2-009; `local_models.py` | About 50 synthetic ALFRED questions scored automatically; no owner data | IMPLEMENT_INDEPENDENTLY | Planned (owner approved 2026-12-02) |
| Scheduled reminders and watches from chat; Named in the 2026-12-02 audit inventory; upstream source not inspected (UNVERIFIED) | ASSIST2-010; action proposals, task bots | Owner confirms each; runs on existing Huey bots | IMPLEMENT_INDEPENDENTLY | Planned (owner approved 2026-12-02) |
| Vision questions; Named in the 2026-12-02 audit inventory; upstream source not inspected (UNVERIFIED) | ASSIST2-011; local Ollama vision model | Receipts, bills, tickets; never sent to Gemini | IMPLEMENT_INDEPENDENTLY | Planned (owner approved 2026-12-02) |
| MCP client tools; Named in the 2026-12-02 audit inventory; upstream source not inspected (UNVERIFIED) | ASSIST2-012; `assistant_tools` | Owner-added local servers as read-only tools under existing consent | IMPLEMENT_INDEPENDENTLY | Planned (owner approved 2026-12-02) |
| Starter skill templates; Named in the 2026-12-02 audit inventory; upstream source not inspected (UNVERIFIED) | ASSIST2-013; answer styles | Six skills written independently; no template text copied | IMPLEMENT_INDEPENDENTLY | Planned (owner approved 2026-12-02) |
| Wake phrase voice mode; Named in the 2026-12-02 audit inventory; upstream source not inspected (UNVERIFIED) | ASSIST2-014; hands-free chat, briefing | "Good morning" reads the briefing; local Whisper | IMPLEMENT_INDEPENDENTLY | Planned (owner approved 2026-12-02) |
| sherpa-onnx keyword spotting (k2-fsa; PyPI `sherpa-onnx==2.0.4` and `sherpa-onnx-core==2.0.4`, Apache-2.0; model `sherpa-onnx-kws-zipformer-gigaspeech-3.3M-2024-01-01` from the `kws-models` GitHub release, archive SHA-256 `f170013b4716e41b62b9bfd809687c207cef798ef9bc6534d524e17af9b6561a`, Apache-2.0 per its README) | ASSIST2-024 (L3-WAKE); `speech.heard_wake`, `speech_models.install_wake`, `static/js/wake_word.js` | Used as a library and a pinned model only; the keyword is the model's own BPE pieces for "HEY ALFRED"; no upstream code copied; owner approved the package and model download 2026-12-22 | REUSE_UPSTREAM | `tests.test_speech.WakeWordTests`, `tests.test_speech_models` and the Chrome wake test PASS; measured on synthetic voices only (see PROJECT_STATUS ASSIST2-024) |
| Weather and news digest; Named in the 2026-12-02 audit inventory; upstream source not inspected (UNVERIFIED) | ASSIST2-015; Home | Already-approved providers only | IMPLEMENT_INDEPENDENTLY | Planned (owner approved 2026-12-02) |
| Self-update notice; Named in the 2026-12-02 audit inventory; upstream source not inspected (UNVERIFIED) | ASSIST2-016 | Tells the owner; installs nothing | IMPLEMENT_INDEPENDENTLY | Planned (owner approved 2026-12-02) |
| Translation; Named in the 2026-12-02 audit inventory; upstream source not inspected (UNVERIFIED) | ASSIST2-017; local model | Local only | IMPLEMENT_INDEPENDENTLY | Planned (owner approved 2026-12-02) |
| WhatsApp channel; Named in the 2026-12-02 audit inventory; upstream source not inspected (UNVERIFIED) | ASSIST2-018; like `telegram_bot.py` | Official Cloud API only; own keys; free 24-hour replies; tunnel is an owner decision | IMPLEMENT_INDEPENDENTLY | Built, then OWNER_DESCOPED 2026-12-03 (no WhatsApp Business account); dormant, no route |
| Email triage; Named in the 2026-12-02 audit inventory; upstream source not inspected (UNVERIFIED) | ASSIST2-019; Google sign-in | gmail.readonly on first use; local processing | IMPLEMENT_INDEPENDENTLY | Planned (owner approved 2026-12-02) |
| Outlook mail and calendar; Named in the 2026-12-02 audit inventory; upstream source not inspected (UNVERIFIED) | ASSIST2-020; Microsoft sign-in | Mail.Read, Calendars.Read on first use; local processing | IMPLEMENT_INDEPENDENTLY | Planned (owner approved 2026-12-02) |
| Contacts and Drive import; Named in the 2026-12-02 audit inventory; upstream source not inspected (UNVERIFIED) | ASSIST2-021; Google sign-in, documents | contacts.readonly and a Drive read scope on first use | IMPLEMENT_INDEPENDENTLY | Planned (owner approved 2026-12-02) |
| Hash-chained audit log, hybrid keyword and vector search | none | Optional; owner's pick | DEFERRED | Not built |
| Health and fitness data | none in 2.0 | Moved to 3.0 with the Android companion app (owner 2026-12-02) | DEFERRED | Not built |
| Mining, code/shell agents, ~30 channels, cloud engines, community skill imports, energy telemetry, analytics, remembered auto-approval | none | Conflict with ALFRED's rules or add no value | EXCLUDE | Not copied |

## ALFRED reference migration matrix


Owner request 2026-11-07 ("Build a better ALFRED 2.0"). This file records **how** each useful reference
feature reaches ALFRED (method, phase, state). Inspection depth, test paths and detailed gaps are in the
sections above; slice evidence is in [2.0 execution](ALFRED_2_0_REQUIREMENTS.md#alfred-20-execution) and
[EXECUTION_STATE](EXECUTION_STATE.md).
The 143 original IDs and 13 extensions are unchanged by this file. Implemented is not accepted.

### Pinned references

| Key | Repository / branch | Commit | License | Stack | Dependency boundary |
| --- | --- | --- | --- | --- | --- |
| A | [LosaLosSantos/aurelio-finance](https://github.com/LosaLosSantos/aurelio-finance) main | 821049126efc6c0993f2ee1dcd8879eb7d7ed917 | MIT | Python 3.12, FastAPI, SQLAlchemy, React | No second server or database; calculations re-written in Django/Decimal |
| T | [TauricResearch/TradingAgents](https://github.com/TauricResearch/TradingAgents) main | e8f5503e9b86d5c2710b0c76b1f686703968c9df | Apache-2.0 | Python 3.11, LangGraph, LangChain | Needs yfinance>=1.7 and pandas>=3.0.6; ALFRED pins yfinance 0.2.36, so no install |
| R | [liketrek/TREK](https://github.com/liketrek/TREK) main | d4da05bbc93bcfa9668e7a8f4e5384b788452418 | AGPL-3.0 | TypeScript, NestJS, React | Ideas only; no source, bundle or asset copied |
| C | [career-ops-hq/career-ops](https://github.com/career-ops-hq/career-ops) main | 4df3d0525a0a466f6b08928a7c3bd23946cb410f | MIT | Node 22+, optional Go dashboard | Workflows ported to Python; no Node runtime |

Methods: DIRECT_REUSE (install or vendor the upstream component), PYTHON_PORT (TS/JS logic rewritten in
Python), DJANGO_ADAPT (Python logic re-homed onto Django models), JS_UI_ADAPT (browser interaction),
REBUILD (useful idea, source unsuitable or copyleft, written independently), REJECT.
States: PLANNED, IMPLEMENTING, TESTED (local synthetic tests pass, not accepted), ACCEPTED, BLOCKED.

### 2.0 features

| ID | Ref | Feature | ALFRED equivalent | Gap | Method and why | Target and tests | Pri | State |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| M-W1 | A `planning.py` | Required return for a goal | `apps/budgets/money.py` `required_annual_return`, `GET /api/budgets/goals/<id>/plan/` | Owner saw only months left and no-growth monthly need | DJANGO_ADAPT: small Python bisection, rewritten in Decimal | Known answers, bands, bad input, owner 404, no writes; `tests/test_goal_required_return.py` 3 PASS | P1 | TESTED |
| M-W2 | A `sizing.py` idea | Loan prepayment and loan-vs-invest what-if | `apps/loans` (no simulator before this slice) | No interest-saved, tenure-cut or opportunity-cost view | REBUILD: amortization is standard maths; Aurelio has no loan module to adapt | `apps/loans/services/prepayment.py`, `GET /api/loans/<id>/prepayment/`, Prepayment what-if on the Loans page. Known answers (1,00,000 at 12% for 12 months: EMI 8,884.88), EMI-below-interest, closing prepayment, invest-at-loan-rate equals prepay, canonical liquid-cash runway, missing balance refused, owner 404, no writes; `tests/test_loan_prepayment.py` 6 PASS | P1 | TESTED |
| M-W3 | A positions/snapshots | Dated snapshot reconciliation, net-worth history | `financial_intelligence.resolve_canonical_financial_baseline` | Anchors and post-anchor events | DJANGO_ADAPT | WEALTH2-003; needs schema and owner approval | P2 | PLANNED |
| M-W4 | A `composition.py` | Fund look-through and overlap | `portfolio_intelligence` | Owner-uploaded monthly fund portfolio file (owner decision 2026-11-12) | DJANGO_ADAPT | WEALTH2-001 | P2 | PARTIAL (slice 1: in-memory look-through; slice 2: saved parsed portfolios, investments 0008; slice 3: multi-fund workbooks by owner choice) |
| M-W5 | A advisor | AI explanation of results | Local Ollama grounding services | LLM must explain only computed values | REBUILD | WEALTH2-004 | P2 | PLANNED |
| M-I1 | T memory/settlement/reflection | Dated rating, settlement vs benchmark, lessons recalled before the next call | `ResearchDecision`, `apps/investments/research_views.py`, Research journal UI | Watchlist had no decision history | DJANGO_ADAPT: logic is small; upstream store is plain SQLite outside owner isolation | Outcome/alpha maths, validation, settle-once, lesson-only edit, recall 5+3, owner isolation, data reset, guarded migration; `tests/test_research_journal.py` 6 PASS | P1 | TESTED; migration investments 0007 owner-approved and applied 2026-11-06 |
| M-I2 | T analysts/researchers/risk | Bull/bear/valuation/risk packet | `portfolio_intelligence` watchlist, review alerts | No structured case for and against | REBUILD deterministic first; DIRECT_REUSE blocked by the yfinance/pandas conflict and remote LLM defaults. Unblock found: T `dataflows/vendors/yahoo/fundamentals.py` reads free annual statements through yfinance, which ALFRED already ships (0.2.36); its point-in-time rule withholds undated present-day snapshots for past dates | INVEST2-001: evidence-only packet from dated statements and price history, missing-evidence list, no price targets, no orders | P1 | TESTED, not accepted (2026-11-07 slice: `apps/investments/services/research_packet.py` and `/api/investments/research/packet/` build the dated bull/bear screens, P/E only when statement and price currencies match and profit is positive, owner-scoped portfolio weight, missing evidence and options, with no writes. Independent challenge also TESTED, not accepted: `research_challenge.py` and `/api/investments/research/packet/challenge/` send only the server-rebuilt packet's dated points to the fixed local Ollama model, keep objections that cite a real point and state no number, and label them as hypotheses; only this owner-started call waits up to 120 s, because the CPU-only model writes about 3 tokens a second on this PC. 14 backend tests, 1 Chrome test and a real local-model run with synthetic data (54 s, 3 objections, none dropped) pass) (data source available: 2026-11-07 probe of Yahoo's dated annual fundamentals-timeseries endpoint for a public symbol returned period-end dated values with their own currency (INFY.NS reports USD), without a session token, so it can use ALFRED's pinned HTTPS boundary instead of yfinance's own network stack) |
| M-I3 | T backtest | Time-respecting evaluation | None | Needs dated owner decisions or point-in-time data | REBUILD | Journal settlements (M-I1) are the first honest outcome record | P2 | PLANNED |
| M-I4 | T orders | Broker execution | None | Not wanted | REJECT | No trading | — | REJECT |
| M-C1 | C `templates/states.yml`, `modes/followup.md` | Application stages and follow-up cadence | `apps/career/services/application_tracker.py`, `/api/career/job-analyses/<id>/application/`, `/api/career/follow-ups/` | Outcomes existed; no dated stage history or due follow-ups | PYTHON_PORT | Cadence, cold leads, date rules, CAS 409, owner isolation; `tests/test_career_applications.py` | P1 | TESTED |
| M-C2 | C `modes/oferta.md` reuse rule | Stale match after resume change, resume version diff | `match_freshness`, `/api/career/resumes/compare/` | Old matches looked current after a new resume | PYTHON_PORT | Exact skill/role/experience delta; same test module, 7 PASS total | P1 | TESTED |
| M-C3 | C `modes/triage.md` | First-pass 1-5 score and PASS/MARGINAL/FAIL | `apps/career/services/application_kit.py` `triage`, `/api/career/job-analyses/<id>/triage/`, Career page Application kit | No triage | PYTHON_PORT (pin 775861b, MIT): role 35 %, pay 25 %, location 25 %, CV match 15 %; unknown terms drop out and rescale; -0.5 per red flag; hard disqualifier caps 2.5; priority company passes; pay compared only in the brief's currency (Decimal, no FX) | `tests/test_career_application_kit.py`; Chrome + axe light/dark | P1 | TESTED |
| M-C4 | C `modes/text.md`, `ats.md`, `cover.md`, `email.md` | ATS plain-text CV, cover letter, six email drafts | `apps/career/services/application_kit.py` `tailored_cv`, `cover_letter`, `email_draft`; `/api/career/job-analyses/<id>/kit/`; printable page `/career/job-analyses/<id>/tailored-cv/` (browser Save as PDF) | No generation | PYTHON_PORT: deterministic; only verbatim CV lines (achievements ranked by job terms, sections copied unchanged), JD terms missing from the CV listed separately, gaps stay bracketed; nothing sent or stored; no PDF dependency | Same module and Chrome test | P1 | TESTED |
| M-C5 | C apply/scan automation | Mass apply, CLI, Node dashboard | — | Not wanted | REJECT | No submissions or recruiter messages | — | REJECT |
| M-C6 | C `modes/offer-prep.md` | Offer clause walk, lawyer questions, items to raise, pay gaps | `apps/career/services/application_kit.py` `offer_prep`, `/api/career/job-analyses/<id>/offer-prep/` | No offer reading | PYTHON_PORT: quotes clauses by the upstream ten-part taxonomy, never a verdict; text addressed to an AI is flagged; offer text not stored; pay gaps in Decimal, same currency only | Same module and Chrome test | P2 | TESTED |
| M-C7 | C `modes/patterns.md` | Funnel, score versus outcome, recurring gaps | `apps/career/services/application_kit.py` `patterns`, `/api/career/patterns/` | No outcome analysis | PYTHON_PORT: needs 5 sent applications; awaiting replies are not rejections; no recommended threshold or automatic change | Same module and Chrome test | P2 | TESTED |
| M-R1 | R planner | Itinerary edit/undo, packing/reminders, PDF/GPX/ICS, affordability | TRAVEL2-001..005 in `apps/mobility/services/travel/` | Already implemented | REBUILD (AGPL) | Waiting for owner checks and exact-head CI | P1 | TESTED |
| M-R2 | R routing | Motorcycle restrictions, measured detours | `restrictions.py`, `providers/routing.py` | ORS routes cars only, so motorcycle legality stayed UNKNOWN | REBUILD: TREK's default is the free FOSSGIS Valhalla server, whose `motorcycle` profile follows OpenStreetMap motorcycle access tags and avoids motorways on request | `ValhallaRouting` (opt-in `TRAVEL_VALHALLA_URL`), chosen for motorcycle trips; reports which avoidances were actually met; `tests/test_travel_valhalla.py` 5 PASS. Owner's ORS key added 2026-11-07 to the private runtime config; one synthetic check (Bengaluru to Mysuru, 142.9 km road) returned 200 | P1 | TESTED; real trips in the owner's app not yet checked |
| M-R3 | R collaboration, public share, PWA | — | — | Not wanted | REJECT | Owner exclusion | — | REJECT |

### 3.0 features (wait for 2.0; plan in [ALFRED 3.0 prompt](ALFRED_3_0_PROMPT.md))

| ID | Ref | Feature | Method | State |
| --- | --- | --- | --- | --- |
| M-J1 | J | Model routing, hardware detection, local inference tuning | DIRECT_REUSE only if it beats ALFRED's Ollama routing on Windows with no telemetry | PLANNED (3.0) |
| M-J2 | J | Tool registry, permissions, persistent tasks, orchestration | DIRECT_REUSE or REBUILD after source and licence review | PLANNED (3.0) |
| M-J3 | J | Evaluation and resource monitoring | DIRECT_REUSE candidate | PLANNED (3.0) |

### Benchmarks

No before/after benchmark was run for M-W1, M-W2, M-I1, M-C1, M-C2 or M-R2: they add views that did not exist, so the
baseline is "not available". Their evidence is the known-answer tests named above. Ranking, forecasting and
recommendation changes (M-C3, M-I2, M-I3) must record thresholds here before evaluation.

### Provider order

Superseded on 2026-11-14: Google is the only Travel source for maps, places, routes and weather. Current caps and
providers are in [Travel](TRAVEL.md) and [Integrations](INTEGRATIONS.md#alfred-external-integration-register).

### Blocked items rechecked against the references (2026-11-07)

| Earlier blocker | What the references offer | Result |
| --- | --- | --- |
| Verified road routing needed a key | TREK uses the free FOSSGIS Valhalla server; the owner also supplied an ORS key | Unblocked in source (M-R2); needs a restart and the owner's own trip check |
| Motorcycle legality unknown | Valhalla motorcycle profile honours OSM access tags | Improved to "OpenStreetMap access tags", still not signage or closures |
| Stock fundamentals had no free source | TradingAgents reads yfinance statements | Source available for INVEST2-001 |
| Live hotel, flight, train and bus availability | None of the four has free live inventory; TREK only stores bookings | Still blocked (paid or partner APIs) |
| Fund look-through holdings | Aurelio's composition needs a holdings provider it does not ship for Indian funds | Still blocked |
| Cloud model choice | TradingAgents defaults to paid remote models | Not adopted; local Ollama stays the default (OpenAI was later dropped for Gemini) |
