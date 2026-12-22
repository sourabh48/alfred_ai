# Research Intelligence Engine — repository audit

Phase 1, read-only. Source: `origin/master` at `c794d6a8` (2026-12-22). No code was changed for this audit.
Every claim below names the file it was read from. Anything not opened is marked UNVERIFIED.

The goal: ALFRED researches a hard question the way an analyst would. It plans, reads primary sources, checks claims
against each other, and says what it could not verify. It does not answer from what the model memorised.

## 1. What already exists

ALFRED already has about two thirds of the parts. They live in four separate places and do not share one framework.

### 1.1 Research loops

| Component | File | What it does | Limits |
| --- | --- | --- | --- |
| Cross-record research (ASSIST2-005) | `apps/ml_engine/services/cross_research.py` (76 lines) | The local model picks one owner-record read tool at a time; it stops on `done`, a repeat, an unknown choice or the step cap | Reads only the five tools that need no ID (`PLANNABLE`); at most 5 steps; local only; no web; no claim model |
| Reviewed read tools | `apps/ml_engine/services/assistant_tools.py` | Nine tools with strict DRF inputs, a 5 s timeout, a 128 KB result cap, owner check and a redacted audit log line | Owner records only; result URLs must match `SOURCE_URL` (internal paths) |
| Investment research desk (INVEST2-001/002) | `apps/investments/services/research_desk.py`, `research_packet.py`, `research_debate.py`, `research_challenge.py`, `research_sources.py`, `research_backtest.py`, `research_journal.py` (about 2,500 lines) | TradingAgents-order roles (analysts, bull, bear, manager, risk, portfolio manager) as fixed rules over dated numbers; the local model debates, and any sentence with a number not in the evidence is dropped; thin or stale evidence gives no rating | Stock-only; ratings stored in `OperationalLog` |
| Travel research worker | `apps/mobility/services/travel_research.py`, `travel/research.py`, models `TravelResearchSession`, `TravelResearchEvidence` | Durable, leased, resumable job with named stages, `sources_checked`, cancel-by-supersede and a Huey recovery task every 2 minutes (`alfred_ai/native_tasks.py: native_travel_research_recovery`) | Destination research only; evidence rows are per destination, not per claim |

### 1.2 Providers and network

| Component | File | Reuse value |
| --- | --- | --- |
| Pinned public HTTPS transport | `alfred_ai/services/public_http.py` | Resolves DNS once and connects to that IP with the original TLS name check (no DNS-rebinding gap); no proxy, cookies or redirects; byte caps; one deadline for DNS, connect and read; `robots_txt_allows()` | **Core.** Every research fetch must go through it |
| URL guard | `alfred_ai/services/url_safety.py` | Blocks non-HTTP(S), credentials in URLs, fragments, `localhost`, `.local`/`.internal` and any non-global IP | Core |
| Travel provider framework | `apps/mobility/services/travel/providers/base.py`, `travel/cache.py` | `Provider` (name, category, TTL, minute/hour/day/month budgets, allowed parameters, attribution) and `ProviderResult` (freshness, confidence, source URL, attribution, retrieved/verified/expires, response hash, stale, fallback); one cache and budget boundary over `VerifiedExternalInsight` with a shared lease and backoff table (`TravelProviderState`) and a parameters-only request log (`TravelProviderRequest`) | **The provider interface to generalise.** It already has config, rate limits, timeouts, normalised response and attribution |
| Google Places, Routes, Route Matrix, Transit, Weather, Geocoding | `travel/providers/places.py`, `routing.py`, `weather.py`, `geocoding.py` | Routes supports `TWO_WHEELER` (`MODES["motorcycle"]`); Places Nearby has fuel, restaurant, hospital, repair and rest-stop types | Places asks only for basic fields, and sets `opening_hours: None` on purpose (`places.py:57`) |
| Amadeus, SerpApi, Skyscanner, Indian rail, flight status | `travel/providers/transport.py`, `flight_status.py` | Flight prices (Amadeus per the owner's decision) | Travel-only |
| Public web lookup | `apps/ml_engine/services/web_lookup.py` | Wikipedia search, reads the two best articles in full, plus Google News RSS; strict privacy gate on what text leaves the PC (`check_public`, `PRIVATE_IN_QUESTION`, `about_someone`, `public_part`) | **The privacy gate is reusable as is.** The search itself is only Wikipedia and news |
| Investment sources | `apps/investments/services/research_sources.py`, `research_packet.py` | Yahoo fundamentals and prices, FRED, Alpha Vantage, Finnhub, SEC EDGAR, Polymarket; each skipped quietly without its key | Financial workflow providers |
| Career job sources | `apps/career/services/job_sources.py`, `job_scanners.py` | 26 board systems, 8 job-site feeds; HTML pages read only where robots.txt allows (`data_sources.PUBLIC_PAGE_READS`) | Job-market workflow providers |
| Statute corpus | `apps/ml_engine/services/law.py` | Bharatiya Nyaya Sanhita sections on this PC | Government and compliance workflow (law only, not registration rules) |
| Local MCP tools | `apps/ml_engine/services/mcp_client.py` | Read-only stdio MCP tools, per-question consent, minimal environment | Optional extra source; never contacts a network address itself |
| Personal keys | `alfred_ai/services/personal_keys.py`, `online_services.py` | Per-person encrypted keys; free keys built in | Key status for BLOCKED reporting |

### 1.3 Models, memory and evidence

| Component | File | Notes |
| --- | --- | --- |
| Ollama keeper | `alfred_ai/services/ollama_keeper.py` | Starts ALFRED's own engine, warms the chat model, frees the card for nightly training |
| One AI lane | `apps/ml_engine/services/ai_lane.py` | Chat first, then alerts, then background; background waits 20 s after the last chat. Research jobs must enter at `BACKGROUND` (or `CHAT` only while the owner watches) |
| Model limits | `apps/ml_engine/services/local_ai_limits.py`, `alfred_ai/services/local_models.py` | Context, output and thinking caps from `config/local.env`; installed-model list and choice |
| Hybrid answer path | `apps/ml_engine/services/hybrid_intelligence.py` | `OllamaReasoner`, payload trimming to the context window, `present_answer` with the cited-figure check (`_cited_record_figures`, `_cited_web_figures`, `_without_money_lines`) |
| Gemini | `apps/ml_engine/services/memory_reasoning.py`, `hybrid_intelligence._gemini_by_itself` | Public general questions only, never conversation context or records |
| Prompt-injection check | `apps/ml_engine/services/prompt_injection.py` | 11 regex patterns from OpenJarvis; drops matching web text |
| Embeddings and memory | `local_embeddings.py`, `persistent_memory.py`, `brain.py`, `memory_learning.py` | Encrypted, owner-scoped vault; cosine top-3 retrieval; brain examples (public answers shared, personal ones per owner) |
| Documents | `document_knowledge.py`, `document_corpus.py` | Bounded excerpt search over selected documents; consented encrypted text index |
| External-fact cache | `apps/integrations/models.VerifiedExternalInsight`, `services/verified_intelligence.py` | Source URL, checksum, `fetched_at`, `verified_at`, `stale_after`, refresh status. **The natural home for research-source freshness** |
| "How I got this" | `apps/ml_engine/services/answer_trace.py` | Describes who answered, sources read and lines removed; source kinds include `public_web_result` |
| Background jobs | `alfred_ai/native_tasks.py` | 25 Huey tasks with `_run_daily` catch-up; a pattern for a research recovery task |

### 1.4 Tests that already cover these parts

`tests/test_cross_research.py`, `test_assistant_web_lookup.py`, `test_remaining_public_http.py`, `test_travel_providers.py`,
`test_research_desk.py`, `test_research_packet.py`, `test_research_searches.py`, `test_research_journal.py`.
Their CI membership (the BACKEND list in `release_validation.py`) was not checked: UNVERIFIED.

## 2. What is missing, duplicated or weak

### Missing

1. **General web search.** The only open-web search is Wikipedia plus Google News RSS. Nothing can find a fuel
   station's own page, a government notice, the Spring Boot support matrix or a hospital's emergency line. A search
   provider is the main blocker (see section 6).
2. **Opening a source page.** `public_http` refuses every redirect (`redirect_blocked`). Most official sites redirect
   at least once (http to https, bare domain to `www`, a trailing slash). Research needs a bounded redirect follower
   that re-runs the URL guard and DNS pin on every hop (at most 3 hops).
3. **HTML to text.** There is no shared extractor. `beautifulsoup4` and `lxml` are installed; Career has ad-hoc parsing.
   One bounded extractor (drop script, style, iframe, forms, hidden elements; keep title, headings, text, `<time>` and
   `article:published_time`) is needed.
4. **A claim and evidence model.** No table stores a claim with its supporting and contradicting sources and one of the
   seven statuses. `TravelResearchEvidence` is per destination and data type; `VerifiedExternalInsight` is per source.
5. **A general planner.** `cross_research.plan_and_read` chooses among record tools only. Nothing breaks a question
   into sub-questions, picks providers per sub-question or enforces query, source, time, retry, spend and browser
   budgets together.
6. **Domain freshness rules.** TTLs live on each travel provider (`Provider.ttl`), not on the kind of claim. Opening
   hours, prices, laws and software versions need different "too old" limits.
7. **Opening hours.** Google Places Nearby is called without hours fields. Getting hours needs the
   `regularOpeningHours`/`currentOpeningHours` fields, which Google bills at a higher tier on the owner's personal key.
8. **Research UI, export and history.** The Ask page has a "research" scope for records only; no workspace shows
   progress, sub-tasks, sources, conflicts or a report.
9. **A benchmark set** with acceptance criteria for research answers. `model_test_set.py` and `retrieval_quality.py`
   test answers and retrieval, not research.

### Duplicated

- Three provider shapes: travel `Provider`/`ProviderResult`, investments `_cached()` plus `FETCH_ERRORS`, Career
  readers. Each has its own cache and error tuple. The engine should adopt the travel shape and wrap the other two
  through thin adapters, not copy them.
- Two freshness stores: `VerifiedExternalInsight` (`stale_after`) and the Django cache with fixed seconds
  (`research_sources._cached`, `research_packet.CACHE_SECONDS`).
- Two "number not in evidence" checks: `hybrid_intelligence._cited_web_figures` and `research_debate.grounded`. The
  engine should call the existing ones.

### Weak

- **Prompt-injection defence is pattern-only.** `prompt_injection.finding()` catches 11 plain phrasings. A paraphrase
  passes. It is a filter, not a boundary; the real boundary must be that fetched text can never call tools, change the
  plan or reach a prompt as instructions (see section 3).
- **Corroboration is not checked.** `web_lookup.search` returns up to 8 results with no check that two results are
  not the same syndicated story.
- **Confidence words differ.** Travel uses `confidence="UNKNOWN"`, freshness has seven values, the desk has five
  ratings. There is no shared, explainable confidence wording.
- **Small model, long reports.** The main model is a 4B model on a 12 GB card. It is fine for short steps (pick a
  tool, extract a claim from one excerpt) and weak at long synthesis; `research_debate` already drops its numeric
  sentences often. Synthesis of public research should prefer Gemini when the owner has it on, with the local model as
  the fallback.

## 3. Security risks

| Risk | Where | Needed control |
| --- | --- | --- |
| Indirect prompt injection from fetched pages | Any page text given to a model | Fetched text only ever enters a prompt inside a data field; the planner's next step is chosen from a fixed menu (as `cross_research` does), never from page text; extracted claims are re-checked against the excerpt as an exact quote; the injection check stays as a first filter; a test corpus of paraphrased attacks |
| SSRF through redirects or links found on pages | New redirect follower, links taken from search results | Re-validate each hop with `url_safety` and the DNS pin; HTTPS only; at most 3 hops; ports 443 only; no link from page text is fetched unless it passed the same guard |
| Private data in outgoing queries | Planner-generated sub-queries | Every outgoing query passes `web_lookup.check_public` and `about_someone`; a mixed question uses `public_part`; owner records never enter a query. Financial workflows send only public symbols, as today |
| Stored XSS through page titles or excerpts | Research UI | Store plain text only; render with escaping, never `innerHTML` of fetched text; links rendered only after `normalized_link` |
| Runaway spend on paid keys | Google Places hours fields, SerpApi, any new search key | Per-provider month caps already exist in `Provider.limits`; add a per-run spend budget and stop the run (PARTIAL) when it is reached |
| Huge or hostile responses | HTML pages | `max_bytes` (already), a parse step that runs in `bounded_parser` with a time limit, a cap on extracted characters |
| Audit gaps | New fetches | Reuse the `TravelProviderRequest` pattern: provider, status, latency, public parameters only; no owner IDs or page bodies in logs |
| Owner isolation | Research runs, memory | Every run, claim and source row has an owner foreign key; reads filter by owner; shared public cache rows hold no owner data |
| robots.txt and site terms | Page reads | `robots_txt_allows()` before any HTML read; official APIs first; sites that refuse readers become links, as Career does |

## 4. Performance risks

- **One GPU, one lane.** A research run makes many model calls. It must run as a Huey job at `ai_lane.BACKGROUND`,
  pause for chat, and never hold the card while nightly training runs (`ollama_keeper.brain_training_running`).
- **Context window.** `local_ai_limits.context_tokens` is capped; excerpts must be short (about 600 characters, the
  `document_knowledge.PASSAGE_CHARS` size) and selected before the model sees them.
- **Network time.** `public_http` uses 4 DNS slots and a 20 s default. A run needs its own wall-clock budget
  (for example 5 minutes), per-fetch deadlines and a parallel-fetch cap.
- **SQLite writes.** Claims and sources written per step; keep each write short and outside network calls, as
  `travel/cache.py` already does ("No network in transactions").
- **Cache reuse.** Public source rows (URL, hash, text, fetched time) are shared across owners through
  `VerifiedExternalInsight`, so the same page is not fetched twice within its freshness window.

## 5. Proposed architecture (reuse first)

```
Ask ALFRED / Research page
        │  question (privacy gate: web_lookup.check_public / public_part)
        ▼
research/planner.py ── fixed menu of workflows and providers; budgets (depth, queries, sources, time, retries, spend, page reads)
        │
        ▼
Huey job (durable, leased, resumable: the TravelResearchSession pattern) at ai_lane.BACKGROUND
        │
        ├─ providers: travel Provider/ProviderResult + travel/cache.py (generalised), adapters for web_lookup,
        │             research_sources, job_sources, law; new: web search provider, page reader
        ├─ page reader: public_http + bounded redirects + robots + HTML-to-text + injection filter
        ├─ claim extractor: local model (or Gemini for public text) quotes the excerpt; quote checked verbatim
        ├─ verifier: independent-source grouping, domain freshness rules, status, explainable confidence
        └─ memory: VerifiedExternalInsight for sources; claim rows with valid_until; revalidation job
        ▼
report: claims with inline citations, conflicts, gaps; export (Markdown, PDF via existing pdf_export), history
```

New pieces, each small:

- `apps/research/` (or `apps/ml_engine/services/research/`; decide with the owner): models `ResearchRun`,
  `ResearchTask`, `ResearchSource`, `ResearchClaim`, `ClaimEvidence`. One migration (needs the CI review pin move:
  memory "CI migration review pin").
- Statuses exactly: VERIFIED, PARTIALLY_VERIFIED, SINGLE_SOURCE, CONFLICTING, UNVERIFIED, OUTDATED, INFERRED.
- Independence: sources group by registrable domain and by owner organisation; near-duplicate text (shingle hash)
  counts once. Two copies of one wire story are one source.
- Confidence is a short reason list ("2 independent official sources, both from the last 30 days"), never a percentage.

Not built: a second orchestrator for records (`cross_research` becomes one workflow), a second provider base, a second
memory store, a second web privacy gate.

## 6. Missing keys and owner decisions

| Need | Status | Options to decide (not yet checked live: UNVERIFIED) |
| --- | --- | --- |
| General web search | **BLOCKED** until chosen | Gemini with Google Search grounding on the owner's existing Gemini key (no new key; free tier then billed), a self-hosted SearXNG on this PC (no key; needs a local install), or a search API with a free tier (Brave, Google Programmable Search). Wikipedia + News RSS stay as the free baseline |
| Opening hours for fuel, food, shop stops | **BLOCKED** on cost OK | Google Places `regularOpeningHours` on the owner's personal key (higher billing tier). Without it, stops are listed with hours "not checked" and flagged as gaps |
| Two-wheeler route | Available if the owner's Google key is set | Google Routes `TWO_WHEELER` |
| Product, Java/Spring, government, hospitals | No key | Official pages through the page reader, once a search provider exists |
| Stock data | Existing keys | Yahoo, Alpha Vantage, Finnhub, SEC EDGAR as today |
| New dependency | None proposed | `beautifulsoup4`, `lxml`, `feedparser` are already installed |

## 7. Recommended order

| Phase | Work | Done when |
| --- | --- | --- |
| R0 | This audit; owner picks the search provider and the Places hours cost | Owner answer recorded |
| R1 | Claim and evidence model, statuses, independence and freshness rules, explainable confidence (pure Python, no network) | Unit tests for every status, duplicate-source and freshness case |
| R2 | Page reader: bounded redirects, robots, HTML-to-text, injection filter; provider registry wrapping travel `Provider` and adapters for `web_lookup`, investments, Career, law | SSRF, redirect, oversize, injection and provider-mock tests |
| R3 | Planner and durable run (Huey, lease, stages, cancel, budgets, partial result), at `ai_lane.BACKGROUND` | Failure, retry, cancel, timeout and budget tests |
| R4 | Research memory: sources in `VerifiedExternalInsight`, claim `valid_until`, revalidation task; old claims shown as OUTDATED | Freshness and owner-isolation tests |
| R5 | Workflows on the shared core: travel route, product, technical, financial (wraps the desk), career, government | One benchmark case per workflow passes with mocks |
| R6 | Research workspace UI in the existing design system, export, history | Chrome test with a faked model and a measured duration |
| R7 | Benchmarks and docs (ARCHITECTURE, RESEARCH_WORKFLOW, PROVIDERS, EVIDENCE_VERIFICATION, MEMORY_AND_RAG, SECURITY, PERFORMANCE, BENCHMARKS, IMPLEMENTATION_STATUS) | Benchmark run recorded; live cases BLOCKED where a key is missing |

R1 and R2 need no owner decision and no key. R3 adds a migration. Live research waits for the search provider.

## 8. Benchmark notes

- **Night ride, Whitefield to Pondicherry** (Hunter 350, pillion, at most about 320 km, arrive by 07:00): route and
  distance from Google Routes `TWO_WHEELER`; stops from Places Nearby along the polyline; each stop's hours from a
  second, independent source (Places hours fields or the business's own page). A stop whose hours are not found by two
  sources is SINGLE_SOURCE or UNVERIFIED and is flagged as a gap; no stop or hour is ever invented. Without the Google
  key this case is BLOCKED.
- Product compatibility, government registration, Java and Spring Boot compatibility, job market, stock data, and
  hospitals and emergency services: each needs at least one official or primary source to reach VERIFIED. Exact
  criteria go in `BENCHMARKS.md` in R7.
