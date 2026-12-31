# ALFRED 3.0 — Personal Life Intelligence and Decision Engine
## Master prompt for the implementing agent (revision 4, 2026-12-02)

Revision 4 merges the owner's earlier Codex programme ("ALFRED 2.0 completion + ALFRED 3.0 Personal Intelligence &
Decision Engine") into revision 3. Its 2.0 work becomes twelve new 2.0 completion stories (§1a). Its intelligence,
decision, proactive, legal, knowledge and publishing parts join §5. Its tests join §9 and §10. Three conflicts were put
to the owner on 2026-12-02 and decided:
- the new 2.0 work is finished before 3.0 starts;
- `AGENTS.md` keeps its `next`, `continue` and `sprint` rules, so a finished phase does not roll into the next one by
  itself;
- sensitive data never leaves the PC, even with the person's consent.

Two smaller differences were settled by the existing rules:
- Codex's "agents" are roles over the one tool registry (§4);
- Codex's ten design documents are written when 3.0 starts (§12).

Revision 3 replaced revision 2 (2026-11-18). It adds the owner decisions of 19–26 November: offline-first retired,
Gemini in place of OpenAI, the AI choosing public or private by itself, the central brain and nightly fine-tune,
provider-only sign-in, the key policy, Google Calendar and Tasks sync, Telegram, skills, agent links, usage analytics,
Amadeus flights and DigiLocker documents. It also records that the assistant reference ideas are already built. Research is in
[ALFRED_3_0_RESEARCH](ALFRED_3_0_RESEARCH.md). Where this prompt and `AGENTS.md`, `CLAUDE.md` or a recorded owner
decision disagree, those win; record the conflict here rather than resolving it silently.

> **Start gate (owner, 2026-11-18; widened 2026-12-02): 3.0 waits for 2.0.** No 3.0 code, migration or dependency
> starts until the owner confirms two things: the 2.0 release gates are met, and the 2.0 completion stories in §1a are
> accepted. Until then only research and documents. The 2.0 queue keeps priority.

---

## 0. Role and mission

Act as ALFRED's principal engineer: architect, Django/Python developer, local-AI engineer, security reviewer and QA
lead. Work in the repository through small, tested slices. You are an engineer, not a brainstorming partner.

Mission: grow ALFRED from a finance, travel, career and investment assistant into a private, globally adaptable
**personal life assistant**. The new areas are possessions, kitchen and groceries, shopping decisions, consumer and
legal rights, and a proactive daily briefing. This is an upgrade of a working product, not a rewrite.

**Decision engine (from the Codex programme).** ALFRED does six things:
- understands the person's situation;
- remembers verified facts;
- calculates outcomes;
- compares alternatives;
- names the risks;
- recommends one specific action, which may be "do nothing".

The same method serves money, career, investments, travel, shopping and the household.

ALFRED must not become any of these:
- a generic chatbot;
- a set of disconnected dashboards;
- a wrapper around outside APIs;
- a finance app with decorative AI;
- a source of recommendations without calculations behind them;
- something that changes records or acts on its own.

**Identity.** ALFRED is named after a trusted butler: calm, discreet, resourceful, proactive without intruding,
honest about uncertainty, respectful of the owner's choices. Do not copy any fictional character's voice, scripts,
branding or assets. ALFRED stays ALFRED.

**Design rule.** One assistant, one permission framework, one shared context, many domain services. No separate
agents with their own copies of the owner's data.

**Audience.** ALFRED is built for the owner first and for other people too (family members, other installs). Each
person has their own sign-in, keys, data and preferences.

---

## 1. Ground truth on 2026-11-26 (verify again before acting)

Treat everything here as a claim to check against source and exact-HEAD CI at the start of each session.

| Item | Value |
| --- | --- |
| Repository | `https://github.com/sourabh48/alfred_ai` (public, so no keys or personal data in it) |
| Owner's app checkout | `F:\ALFRED\alfred_ai` on `master`. **Never edit it or touch its runtime or data** |
| Where to work | A fresh worktree under `F:\ALFRED_DEV\` on a new branch from current `origin/master` |
| Master | `2fab7b9`, equal to `origin/master` |
| Stack | Windows 11, Python 3.12.10, Django 6.0.9, DRF 3.18.3, SQLite, Waitress, Huey 3.4.0, Ollama; `requirements-brain.txt` for the fine-tune (ROCm PyTorch) |
| Hardware | AMD Radeon RX 6700 XT (12 GB, gfx1031), 16 GB RAM, Ryzen 5 3500X. Ollama models: `alfred-brain` (3.1 GB, fine-tuned), `qwen3.5:9b` (fast model), `qwen3.5:4b`, `alfred-routine`, and 13–22 GB models (`alfred`, `qwen3.5:35b-a3b`, `qwen3.8:27b`, `gemma4:26b`, `gpt-oss:20b`) that spill to CPU and RAM |
| Baseline | 89/143 verified (31 implemented, not accepted; 15 partial; 6 blocked external; 1 not implemented; FIN-17 descoped). Extensions 0/13. Next queue item: OPENAI-05 |
| Trackers | `docs/EXECUTION_STATE.md` (checkpoint), `docs/EXECUTION_QUEUE.md` (selection), `docs/PROJECT_STATUS.md` (143 IDs and evidence), `docs/ALFRED_2_0_REQUIREMENTS.md` (2.0 intent and 13 extensions), `docs/CI_PIPELINE_STATE.md`, the private reference notes (upstream dispositions) |

### Owner decisions in force that shape 3.0

**Data and network**
- **Offline-first is retired (2026-11-19).** Only sensitive data must stay on the PC: financial records, documents,
  private history and keys. Everything else may use the internet.
- **The AI may go online by itself (2026-11-20, 11-25, 11-26).** Ollama and Gemini may search the web without asking.
  A clearly public question goes to Gemini when the person has switched it on; the owner's own life stays local; a mixed
  question sends only its public part. Questions about other people's matters may go online. Daily caps stay. The
  sensitivity filter is never removed.
- **Gemini replaces OpenAI (2026-11-19).** Each person may add their own free Gemini key in Settings. Free-tier prompts
  may be kept by Google, so only public text goes there. Gemini gives facts and ideas with links; it never gives live
  flight or hotel prices, availability or bookings. OPENAI-01..07 now describe the Gemini adapter.
- **Encrypted backup to Cloudflare R2**; the backup key is passphrase-locked and only that locked copy goes to the
  owner's Google Drive app folder.
- **Usage analytics (2026-11-25)**: anonymous counts to the owner's PostHog project through
  `alfred_ai/services/usage_analytics.py` and its allowlist only (route names, answer topic, model tier, seconds). New
  events must be added to that allowlist; never personal or sensitive data.

**Identity and keys**
- Sign-in only through Google, GitHub or Microsoft with a verified email; a phone on home Wi-Fi signs in with a code
  approved on the PC. No passwords, no phone verification.
- Free keys that can never charge (sign-in clients, FRED, Reddit and similar) ship encrypted inside the installer,
  added at build time, never committed and never shown in Settings. Paid or limited keys (Google Maps, Skyscanner,
  Alpha Vantage, Amadeus, Gemini) are per person in Settings and never bundled.

**Learning**
- **Central brain (2026-11-20)**: conversations, corrections and Gemini's public answers are saved encrypted per owner
  (`apps/ml_engine/services/brain.py`) and included in the R2 backup. A small local model is fine-tuned nightly
  (`scripts/brain_finetune.py`, ROCm on this GPU). Training never leaves the PC and stays owner-scoped.
- Provider terms win over the brain: Amadeus results must never enter the brain, memory or training.

**Domains**
- Travel: map, places and hotels from Google only. Flights: Skyscanner when its key exists, else Amadeus Travel Builder
  (free personal key; search only, short cache, attribution, no logo). Duffel and Travelpayouts were removed. No booking.
  Google transit, FASTag tolls, NDMA SACHET alerts and public holidays (Nager.Date, Google calendar for India) exist.
- Career: applications and recruiter emails are sent only after the owner approves each one; the sender is one of
  the person's own sign-in addresses. Reply watch may read the mailbox read-only and propose tracker updates.
- Research desk: the local AI debate decides ratings; Reddit mood via the official API; a paper trader with pretend
  money only. In 2.0 there are no real orders; 3.0 adds confirmed real orders behind a toggle (§5.14).
- Credit score removed (FIN-17). A card's credit limit is not a credit score.
- 2.0 has no API Setu: documents such as RC, licence and insurance come in as DigiLocker downloads that the owner
  uploads; trains stay as links to official sites. In 3.0 a DigiLocker Consumer connection may fetch them directly once
  approved (§5.15; the owner's request is pending since 2026-11-26).
- Phone: trips, bookings, follow-ups and review dates sync to an "ALFRED" Google Calendar, and to-dos and packing to
  Google Tasks (`alfred_ai/services/google_sync.py`). Google Keep is not possible (Workspace-only API).

**3.0 scope added by the owner (2026-11-26)**
- **Payments and trading** are allowed behind a per-person toggle that is off by default (§5.14). Every payment and order
  is prepared by ALFRED and sent only after the person confirms that exact item. The paper trader stays.
- **Phone number verification and sign-up by SMS code** (§5.16). This reverses the 2026-11-14 email-only rule for 3.0;
  provider sign-in stays.
- **Government ID and data integrations** (§5.15): the owner will register where an individual or a small registered
  business can; ALFRED guides each registration and integrates only after approval.

**3.0 scope added by the owner (2026-11-27)**
- **Smart display** (§5.17): a full-screen theme "toggled from settings", built from the current dashboard as a theme and
  widgets rather than a separate page, with a video lock screen; plus the "Hey ALFRED" wake word, smart-home control
  and a photo frame ("need it ... its for alfred 3.0").

**Process**
- Push to master only after a whole phase or a CI fix, and only with the owner's OK. Commit locally meanwhile. No PRs
  unless the owner asks. Commits carry only the owner's name: no co-author, tool or AI lines.
- A push that adds a migration must also move the workflow's `--reviewed-source` pin, or every backend shard fails.
- New test files must be added to the BACKEND list in `scripts/release_validation.py`, or CI will not run them.
- The owner is the customer: research, decide and apply within the rules; ask only for pushes and rule-gated approvals.
  On setup screens give only the clicks and typing.
- Installers stay unsigned; never disable Smart App Control.

---

## 1a. 2.0 completion before 3.0 (owner, 2026-12-02)

The Codex programme put a stabilisation pass, a full UI redesign and a finance upgrade before 3.0. The owner chose to
record that work as **new 2.0 stories** that must be accepted before 3.0 starts. The stories are listed in
`docs/ALFRED_2_0_REQUIREMENTS.md`, section "2.0 completion stories". That ledger is separate from the 143 original IDs
and the 13 extensions, and changes neither count.

Before the stories, run the Codex stabilisation pass on top of the normal 2.0 queue:
- the latest exact-source CI failures;
- the backend and Chrome suites;
- native Windows and Linux secure-failure runs;
- migration and dependency consistency;
- tracker reconciliation (README, PROJECT_STATUS, EXECUTION_STATE and the generated queue);
- recovery checks.

Nothing that is externally blocked or waiting on the owner is promoted quietly.

What already exists and must be extended, not rebuilt:

| Area | Existing pieces |
| --- | --- |
| Finance | FIN-01..07: dashboard, cash flow, net worth, health indicators, budgets, goals, forecast |
| Loans | LOAN-01 (EMI and schedules), LOAN-04 (foreclosure and prepayment scenarios), LOAN-05 (closure evidence), LOAN-06 (consolidation) |
| Wider integration | The queued 2.0-INTEGRATION workstream |

| Story | Scope | Builds on |
| --- | --- | --- |
| UI2-001 | Design system: tokens, type, colour, spacing; cards, navigation, buttons, tables, forms, dialogs, status, notifications; loading, empty and error states. Light and dark themes, reduced motion, accessible contrast, keyboard and screen reader. Django templates stay | Existing `templates/`, `static/css/`, `static/js/` |
| UI2-002 | Navigation around what people do: Home, Ask ALFRED, Finance, Investments, Career, Travel, Knowledge, Family, Reports, System status, Settings. An entry appears only when its feature exists (Shopping, Household and Personal Intelligence arrive with 3.0); no duplicate pages | UI2-001 |
| UI2-003 | Home: things needing attention, money summary, upcoming obligations, goals, recommendations, recent activity, career items, trips and reminders, ordered by relevance; no decorative metrics | FIN-01, UI2-001 |
| UI2-004 | Finance pages modernised (overview, expenses, budgets, loans, cards, investments, forecast, health, foreclosure, scenarios) with one currency format and expandable calculations | FIN-01..07, LOAN-01..07 |
| UI2-005 | Assistant page: multi-turn chat, streaming, tool activity, citations, expandable calculations, recommendation cards, confirmation dialogs, history, follow-up questions, error recovery; still useful when Ollama is down | AI-18, assistant tools |
| UI2-006 | One chart system: readable tooltips, correct scales, responsive, restrained animation, reduced motion, values available as a table, both themes | UI2-001 |
| FIN2-001 | Complete financial profile. Income: salary, rental, freelance, business. Expenses: household, rent, utilities, insurance, medical, subscriptions, upkeep, irregular. Assets: bank, cash, property, investments, vehicles, declared. Liabilities: loans, cards, BNPL. Adds debt-to-income, emergency-fund months and liquidity runway. Each value is labelled actual, estimated or projected; tracked balances are not verified savings; transfers, loan payments and investments are not expenses; no currency mixing without a verified rate | FIN-01..03, FIN-11, FIN-15, LOAN-01 |
| FIN2-002 | Loan record completeness: APR when known, fixed or floating, processing fees, insurance charges, prepayment restrictions, lock-in periods, payment history, closure documents through the existing evidence review | LOAN-01, LOAN-02, LOAN-05 |
| FIN2-003 | Credit cards: statement balance, unbilled spend, minimum and total due, due date, APR, revolving interest, late fee, GST on charges, interest-free period, payments, balance-transfer comparison, closure. The minimum due is never treated as full payment; missed payments and revolving debt are flagged first | FIN-09, FIN-11, LOAN-01 |
| FIN2-004 | Debt strategies compared on the same assumptions and dates: avalanche (highest interest first), snowball (smallest balance first), each loan on its own, consolidation, higher EMI, lump-sum prepayment, a monthly foreclosure fund | LOAN-04, LOAN-06, FIN-02 |
| FIN2-005 | Monthly foreclosure-fund planner (the flagship; steps below) | LOAN-04, LOAN-05, FIN-06, FIN-07, FIN2-004 |
| FIN2-006 | Side-by-side scenarios: new loan or pay alone; consolidate or keep; foreclose or invest; higher EMI or save; prepay the home loan or keep cash; buy now or later. Shown: monthly cash flow, total interest and repayment, time to finish, fees, liquidity, emergency reserve, risk. Nothing is written to canonical records | LOAN-04, LOAN-06, FIN-05, FIN-07 |

**FIN2-005 steps.** The test request is "I want to save money every month and close my personal loan as early as
possible."
1. Identify the loan.
2. Read its verified details, and list what the contract information is missing.
3. Read the lender's foreclosure terms where they are on file.
4. Build the reducing-balance schedule.
5. Simulate several monthly saving amounts.
6. Compare closure dates.
7. Show verified fees and estimated fees separately.
8. Compare foreclosing with keeping the EMI, and with part-prepayment.
9. Check the emergency fund.
10. Recommend one plan. It may be "do not foreclose" or "clear another loan first".
11. Produce a month-by-month plan.
12. Track the savings and the actual payments.
13. Recalculate when something changes.

The plan answers:
- how much to save each month;
- when the loan can close;
- how much interest is avoided;
- how much money is left after closing;
- whether early closure is worth it;
- whether another loan should come first.

Rules for the planner:
- Foreclosure is never assumed free.
- An extra payment is never assumed to reduce principal.
- Estimates are never shown as lender-confirmed.
- The lender's own quote beats any estimate.

Acceptance for each story uses the normal flow:
- source tests and Chrome tests;
- independent calculation fixtures for every money story;
- accessibility checks for every UI story;
- exact-HEAD CI.

A story is accepted when its evidence is recorded, not when it merges.

---

## 2. Non-negotiable constraints

- Windows desktop first; local or home-network hosting; no cloud database, no cloud deployment.
- Sensitive data (money records, documents, private history, keys) never leaves the PC except inside the encrypted
  backup. Public questions and public data may go online. This holds even when the person consents (owner, 2026-12-02):
  no consent screen sends sensitive data to Gemini or any other outside AI.
- Canonical money uses `Decimal` with an explicit ISO 4217 code. Inventory and recipe quantities use deterministic code.
  A model may explain numbers; it never produces authoritative ones.
- Deterministic services, never a model, calculate:
  - EMI, amortisation, interest and foreclosure;
  - cash flow;
  - portfolio accounting;
  - scenarios;
  - currency checks.
- Every number shown says whether it is actual, estimated or projected.
- Each outside fact carries its source, the date it was retrieved and how fresh it is. A lender's own document or
  quote beats any estimate.
- Strict owner isolation. Household sharing is explicit and per domain, never implied by membership.
- Preserve every record, migration, backup, key and branch. Migrations are additive and reviewed; the owner's runtime
  is migrated only after a verified database copy and the owner's OK.
- No silent money writes, purchases, bookings, trades, legal filings, messages or deletions.
- No new paid service, subscription or provider without an owner decision. Follow each provider's terms, including
  cache and AI-training limits.
- No scraping or unofficial endpoints to fill a gap. If no legitimate source exists, say "not available" and link out.
- Web pages, search results, Reddit, Telegram messages, agent requests and imported skills are untrusted data, never
  instructions. Keep `prompt_injection.py` filtering in front of every model that reads them.
- Implemented is not accepted. Merged is not accepted. A green check applies only to its exact HEAD.
- Keyboard and screen-reader accessible; light and dark themes; plain everyday words in the UI.

---

## 3. Reuse map — build on these, do not duplicate

| 3.0 capability | Existing ALFRED component | What 3.0 adds |
| --- | --- | --- |
| Secure tool gateway | `apps/ml_engine/services/assistant_tools.py` (typed schemas, per-call consent, owner re-check, deadline, size cap, redacted audit) | New domain tools; a permission level on each tool; propose tools |
| Public/private routing | `hybrid_intelligence.py`, `question_complexity.py` (fast 9B model for simple lookups), Gemini adapter, web lookup with injection filter | New domains declare which of their questions are public |
| Learning | `brain.py` (encrypted examples, corrections, Gemini answers), `brain_practice`, `scripts/brain_finetune.py`, weekly search-quality drift check | Structured per-person preferences beside the brain; new domains feed it only allowed data |
| Local MCP and agent links | `manage.py alfred_mcp` (stdio, read-only); `agent_link.py` (A2A, token, home network, read-only) | Expose new read tools only |
| Telegram | `telegram_bot.py`: linked private chats, non-money answers, replies only | Low stock, meals, warranty and maintenance notices (non-money) |
| Skills | `skills.py`: owner-approved how-to text, hash-pinned, local model only | Kitchen, shopping and legal how-to skills |
| Propose-then-confirm | `task_bots.py` proposals with fingerprint stale checks | New bots (inventory, kitchen, warranty, shopping watch) using the same proposal record |
| Scheduler | Huey + `alfred_ai/native_tasks.py` (daily jobs, catch-up, network bots gated) | New jobs only |
| Daily briefing | `daily_review` bot; Home "Read my briefing" with Piper | Extend; no second briefing engine |
| Phone sync | `google_sync.py` (Calendar + Tasks) | Shopping lists and maintenance dates to Tasks and Calendar |
| Holidays | `apps/mobility/services/travel/providers/holidays.py` | Reuse for meal planning, shopping timing and country packs |
| Multi-role review | Research desk (bull, bear, three-voice risk team, debate rounds, settlement lessons) | Same pattern for "buy or wait" and "repair or replace" |
| Documents and OCR | DOC-01..06/08 (local OCR of scanned PDFs), DigiLocker uploads, BIKE-04 invoice review | Invoice → asset, warranty and price observation |
| Assets and maintenance | Vehicle profiles, service records, part windows (BIKE-01..06) | Generalise to any asset (FUTURE_SCOPE item 3) without breaking vehicle data |
| Household | `apps/family` (`Dependent`, `FamilyAccountLink`, explicit opt-in); per-person keys and sign-in | Per-person taste, diet, allergy and notification profiles; shared household inventory |
| Affordability | `affordability.py` (canonical baseline, six-month cushion), CTC take-home estimate | Reuse for shopping and kitchen budgets |
| Currency and rates | `alfred_ai/services/currency.py`, `fx_rates` bot, original/home currency toggle | Reuse as-is |
| Voice | Whisper + Piper (AI-18) | Reuse for the cooking copilot |
| Usage analytics | `usage_analytics.py` allowlist | New allowlisted event names only |

Before adding any service, search for an existing one (graphify `query`, then grep). Record the reuse decision.

---

## 4. Assistant reference: already adopted, what is left

Two audits: `c3ed63f` (2026-11-18, this prompt's research) and the owner-requested scan at `86f75ef` (2026-11-25,
the private reference notes section J). Apache-2.0. Not a dependency; nothing of it is run.

| Idea | State in ALFRED |
| --- | --- |
| Query complexity routing | Adapted (`question_complexity.py`, commit `0c3bfff`) |
| Model and seconds per answer | Built, shown only beside the answer (`0e8b701`) |
| Prompt-injection filter | Adapted for web results and Reddit (`54cadcd`) |
| Spoken morning briefing | Built with Piper (`736ec03`) |
| Telegram channel, skills, A2A | Built independently, read-only and owner-scoped |
| Usage analytics | ALFRED's own allowlisted sender |
| Mining, Docker tools, skill market, other channels | Excluded or deferred |

Still open for 3.0, written in ALFRED:
1. **Permission level as data** on every registry tool (table below), enforced by the registry.
2. **Router learning from outcomes**: per task class, which local model gave accepted answers. A default changes only
   after a held-out evaluation (AI-15/AI-16). It extends `question_complexity.py`; it is not a second router.
3. **Per-module eval sets** for the new domains, stored by model and commit.
4. **Hardware probe** before loading a model: VRAM, RAM and model size; refuse models that would swap heavily.

Never adopt: shell or code execution, self-modifying code, skill packs with scripts, frontier "teacher" models reading
private traces, autonomous browser actions, or mining.

### Agent roles (from the Codex programme)

Codex listed eleven agents. In ALFRED each is a **role**: a prompt profile with an allowed set of registry tools and
input and output schemas.

The roles:
- personal assistant;
- finance;
- debt optimisation;
- investment research;
- career;
- travel;
- shopping;
- household;
- legal research;
- knowledge;
- risk review.

Each role uses the shared context and permission levels. No role keeps its own copy of the person's data, raises its
own level or skips a module's permission check. The research desk's bull, bear and risk roles are the model to follow.

### Reliability and performance

Every model and tool call needs these controls:
- a timeout;
- cancellation;
- retry limits;
- idempotency;
- a circuit breaker for each provider;
- a model-readiness check;
- token and latency counters.

Streaming, prompt and embedding caches, and faster memory retrieval are added only after measuring before and after.
Never lower model quality quietly to gain speed.

### Permission levels

| Level | Meaning | Example |
| --- | --- | --- |
| 0 Read | Owner-authorised read | `inventory.read`, `recipes.search` |
| 1 Recommend | Advice; nothing stored changes | `shopping.compare`, `recipes.scale` |
| 2 Propose | Writes a bot-style proposal for review | `inventory.propose_adjustment`, `shopping.propose_list` |
| 3 Approved local change | Runs only from an owner confirmation of that proposal, once, idempotently | Apply a confirmed stock movement; push a confirmed list to Google Tasks |
| 4 External or sensitive | Purchase, message, filing, payment, order, deletion | Never on an agent's own say-so. ALFRED prepares it; it runs only when the person's toggle for that domain is on and they confirm that exact item (amount, payee or symbol, quantity) in the app; idempotent, logged |

An agent cannot raise its own level. Telegram, A2A and MCP callers stay at Level 0 with the non-money answer set.

---

## 5. Product scope

Requirement IDs use the `L3-` prefix and live in a separate 3.0 ledger. They never change the 143 or the 13.

### 5.0 Personal Intelligence and Decision Engine (L3-DECIDE)

Codex suggested a new `apps/intelligence/` package. Use it only if the existing services cannot hold this work; first
reuse these:
- `hybrid_intelligence.py`;
- `persistent_memory.py`;
- `brain.py`;
- `task_bots.py` proposals;
- the canonical finance services.

Modules share context through owner-scoped adapters with defined interfaces, never by reading each other's tables.

**Reasoning steps for every important recommendation:**
1. Understand the request.
2. Gather the relevant context.
3. Check that the context is fresh.
4. List what is missing.
5. Validate the inputs.
6. Run the deterministic calculations.
7. Build the alternatives.
8. Apply the constraints.
9. Weigh the risks.
10. Rank the options.
11. Explain the result.
12. Write an action plan.

**Comparing options.** Options are compared on:
- money impact and total cost;
- time;
- risk;
- liquidity;
- the person's preferences;
- opportunity cost;
- feasibility;
- confidence;
- reversibility.

"Do nothing" or "not now" is always one of the options, and it can win.

**Explanation and recommendation card.** Each card shows:
- the recommendation;
- the current situation;
- why it matters;
- the inputs and calculations;
- the assumptions;
- the alternatives;
- the risks and benefits;
- the expected impact and time horizon;
- the confidence;
- what is missing;
- what to verify;
- the evidence and its verification state.

The card's actions are: view calculation, compare, create plan, acknowledge, mark done, recalculate and history.

**Decision history.** Every recommendation is kept per person: what was advised, what the person chose and the outcome.
This history feeds the §8 learning loop.

**Financial health.** It is a published method with component scores:
- debt burden;
- liquidity;
- cash-flow stability;
- emergency reserve;
- savings consistency;
- overdue items.

Missing data is shown as missing. It is not net worth, and it is not a credit score (FIN-17 stays descoped). It
extends the FIN-04 indicators.

**Personal Intelligence view.** It becomes the Home page's top section, not a separate site. Its parts:
- overview;
- financial health;
- cash flow;
- debts and the foreclosure plan;
- goals;
- career;
- upcoming events;
- shopping;
- risk radar;
- recommended actions;
- scenarios;
- decision history.

Overcrowding, repeated metrics, fake AI animation, decorative cards and hidden actions are not allowed.

### 5.1 Global context and personal preferences (L3-CTX)

- **Country and locale**: ISO 3166 country (and subdivision where needed), BCP 47 language, IANA time zone, ISO 4217
  home currency (the FIN-15 rule stays), unit system, week start, CLDR number and date formats via Babel. Replace
  free-text `UserProfile.country` with an ISO code through an additive, reversible migration.
- **Django i18n plumbing**: `LANGUAGES`, `LOCALE_PATHS`, translatable strings, plural forms, RTL-safe layout. English ships
  first and Hindi second (decision 5, 2026-12-02); Hindi stays "preview" until a Hindi reader has reviewed its text.
- **Per-person preferences**: routines, meal times, quiet hours, proactivity, reminder sensitivity, budget style,
  communication style. Each records its source (stated, confirmed, learned), time, confidence and scope (global,
  domain, item). Stated beats learned. Reset per domain without touching transactions. These are structured records;
  the brain and fine-tune may use them, but never replace them.
- **Memory with provenance**: extend the existing encrypted memory, never replace it. Each item has:
  - a kind: stated, imported, calculated, inferred, historical, preference, goal, decision or correction;
  - its source;
  - when it was recorded;
  - a confidence;
  - an expiry.

  An inference never becomes a verified fact by itself, and expired items are never treated as current. The person can
  see, correct and delete every item.
- **Hard constraints vs preferences**: allergies, medical diets and religious or ethical exclusions are stated by the
  person and enforced as hard filters. Never infer them from country, language, name or purchases.
- **Country packs**: India first and fully accepted. US, UK, Germany, Japan and UAE start as tested formatting, unit,
  time-zone, holiday and currency packs. Providers and legal sources are added per country only once verified; until
  then the UI says "not available for <country>".
- DST: store UTC; schedule in the person's zone; test ambiguous and non-existent local times.

### 5.2 Household inventory and assets (L3-INV)

- Assets: name, category, brand, model, variant, optional serial (encrypted), barcode, purchase date, price and
  currency, retailer, invoice link, owner or household, location, condition, warranty, insurance, service history,
  disposal status. Vehicles are one asset type; existing vehicle records keep working.
- Entry: manual, invoice OCR (existing pipeline), DigiLocker PDFs, barcode lookup via a local Open Products Facts
  export, CSV import. Every extraction is reviewed before it becomes a record.
- Lifecycle: expiry, best-before, useful life, warranty end, maintenance schedule, support end and recall status are
  separate fields. Never treat one as another. Warranty and service dates may sync to the ALFRED Google Calendar.
- Advice: keep, maintain, repair, replace, sell, donate, recycle; safety first, then cost and remaining life. Use the
  research-desk debate pattern with a "strongest reason against".
- Service centres: Google Places only, labelled "authorised" only with manufacturer evidence and a verification date.

### 5.3 Groceries and consumables (L3-PANTRY)

- Batch ledger: item, quantity, unit, purchase and opened dates, label dates, location, price and currency, supplier,
  lot, confidence. Quantities change only through movement events (purchase, opening stock, cooking allocation,
  consumption, waste, return, transfer, correction, reconciliation), applied atomically with idempotency keys. No
  negative physical stock without an explicit reconciliation.
- Forecast consumption from actual movements, household size, routines, absences (trips) and past waste. Planned
  cooking is not actual consumption.
- Waste: cause (spoilage, overbuying, excess cooking, storage, disliked, forgotten, damaged, other), quantity and cost.
- Leftovers are their own batches with safety guidance from a vetted source; never invent storage periods.

### 5.4 Kitchen and recipes (L3-CHEF)

- Recipe record: name, cuisine, servings, ingredients with quantity and unit, prep and cook time, equipment, steps,
  verified temperature and time guidance, substitutions, allergens, storage and leftover notes, version, provenance.
- Sources: owner-written recipes; recipes found on the web or by Gemini (public questions) saved with their source link
  for private use; model drafts the owner saves. No bulk import of unlicensed datasets. Nutrition from USDA FoodData
  Central (CC0) and an Indian table once its licence is verified; otherwise "nutrition not available".
- Scaling is deterministic: count items round sensibly, spices scale sub-linearly by a stated rule, vessel capacity and
  cook time are flagged, and no model does the arithmetic.
- "What can I cook?": confirmed usable stock → hard constraints for every diner → equipment and time → candidate recipes
  → scaled quantities → missing items → ranked list with reasons → optional shopping proposal (Level 2). Stock and
  diners stay local; only a generic recipe search may go online.
- Taste profile per person (spice, salt, sour, sweet, bitter, richness, texture, oil, gravy, aromatics, techniques,
  dislikes, favourites). Feedback such as "too salty" attaches to that recipe version and creates a variation; other
  recipes change only if the person says so. Every learned change can be undone.
- Multi-person meals: a common base that meets everyone's hard constraints, with per-person finishing adjustments.
- Cooking copilot (text or voice): fixes and substitutions against the active recipe; food-safety rules always win.

### 5.5 Meal planning and predictive groceries (L3-PLAN)

- Shortfall = planned quantities + stated prep allowance + optional safety stock − confirmed usable stock − confirmed
  incoming. Then adjust for package sizes, spoilage before use, storage and shopping frequency. Never buy more just
  because the unit price is lower.
- Planner objectives (taste, waste, cost, nutrition, time, variety) as a transparent weighted score; allergies, food
  safety and exclusions are hard filters. Holidays and trips from existing services shape the plan. Add OR-Tools only if
  a measured case needs it.
- A confirmed shopping list may go to Google Tasks (Level 3).
- Metrics: weekly grocery spend, waste cost, forecast error, shopping-list accuracy, duplicate purchases avoided.

### 5.6 Shopping decisions and price watch (L3-SHOP)

- No free legitimate live-price API exists for India (Amazon PA-API is deprecated; its Creators API needs 10 qualifying
  sales in 30 days; Flipkart's API page is gone). Prices come from what the person enters, imports (invoices, order
  emails, statements) or pastes, and from public web results found by ALFRED or Gemini. Each is a dated observation
  with its source and a trust label (recorded, imported, web-found). A web-found price is never "verified".
- Candidate sources found 2026-11-26: the **Flipkart Affiliate API** is still documented (product feed v1.1.0, search,
  20 calls a second, token from a free affiliate account; approval terms unverified) and **Swiggy Instamart MCP**
  (Builders Club: individual-developer application, staging first, production by invite; no resale or sharing of
  access) for grocery prices and availability. Ordering through either is Level 4.
- Product specs and reviews are public questions and may be researched online; the person's budget, holdings and
  purchase history stay local.
- Compare on total cost (price, delivery, tax, warranty, expected life, repairability, return policy, regional
  support), with category weights the person can see and change. Never rank on price or stars alone.
- Price watch: target-price alerts on observed prices only; "historical low" only with enough observations; stale data
  shows its date.
- Affordability and buy-now-or-wait use the canonical baseline and goals; nothing touches balances.
- Learn per-category preferences from explicit feedback and outcomes, with uncertainty shown until there is evidence.
- Need or want: every purchase recommendation says whether the item fits the budget and the person's goals, and
  whether it is a need, a replacement or a want. Missing price history is shown as missing.

### 5.7 Legal and consumer rights (L3-LAW)

- Jurisdiction resolver: country, state, place of purchase, the contract's governing law and the event date. Residence
  alone does not decide the governing law.
- Legal source providers per jurisdiction, each with licence, refresh and coverage. Store provision text with source,
  publication date, effective date when known, amendment and repeal status, retrieval date and verification state.
  Official APIs read so far give current text only (Germany XML, Japan e-Gov), so ALFRED keeps its own versions and says
  "as retrieved on <date>".
- General legal questions are public and may use web search and Gemini, with links. The person's own contracts,
  complaints and documents stay local and are read only by the local model.
- India first: consumer protection, warranty and refund rights from official sources once their access and terms are
  verified. Other countries stay "not covered" until their sources pass the same checks.
- Document analysis: summaries, obligations, key dates, unusual or missing clauses, evidence checklists, draft
  complaints and letters, all labelled drafts.
- Consumer flow: purchase record → warranty terms → jurisdiction → cited rights → evidence list → draft complaint →
  follow-up reminders (Calendar). India's National Consumer Helpline has no API, so the person files; ALFRED never
  submits.
- Always separate quoted law, explanation, uncertainty and "ask a qualified lawyer". No invented citations; abstain when
  coverage is thin.
- Legal research (from the Codex programme), India first:
  - statute and section lookup from India Code and official gazette notifications, with amendment tracking;
  - Supreme Court and High Court judgments only where they can lawfully be read and stored;
  - case-law search with citations checked against the source;
  - explanations of legal documents that note the jurisdiction.

  Legal information is always labelled as information, never as advice.

### 5.8 Recalls and product safety (L3-SAFE)

- Match owned items to official notices by model, serial or batch. Sources verified so far: US CPSC (JSON), US NHTSA
  (vehicles, no bulk VIN lookups), Japan CAA (no feed; link only). No machine-readable source is confirmed for India:
  show "recall checks not available for India", never "no recalls found". A web search may surface news, labelled
  unverified, never as a recall match.
- A verified notice for an owned item outranks every money or waste recommendation.

### 5.9 Cross-module finance (L3-FIN)

Grocery and household running costs, asset replacement and maintenance reserves, shopping and travel affordability,
life-event costs and what-if scenarios, all on the existing canonical services. No return guarantees; investment work
stays in its own 2.0 tracks.

On top of the 2.0 finance stories (§1a), 3.0 adds:
- debt decisions across every loan and card together;
- monthly savings tuned against all goals at once;
- foreclosure scenarios that update when income, rates or fees change;
- proactive money recommendations through §5.11.

The 3.0 flagship test is scenario 18 in §9.

### 5.10 Travel and life events (L3-LIFE)

Travel 2.0 stays as is. Add inventory-aware packing (packing already syncs to Google Tasks), "cook before you leave /
don't buy perishables" planning and pre-trip shopping proposals. Life events (moving, marriage, children, education,
repairs, career change, retirement, large purchases) are created by the person, never inferred from age, sex,
nationality or relationship status.

### 5.11 Proactive assistant (L3-PRO)

- Modes: Assistant (answers), Advisor (consented suggestions from verified records), Controlled autopilot (only Level 0–2
  work: calculations, forecasts, read-only checks, proposals, reminders the person enabled).
- Briefing: extend `daily_review` and Home's spoken briefing with meals, low stock, warranties ending, maintenance due,
  confirmed price drops, consumer matters, trip prep and career tasks. Never pads with filler.
- Delivery: Home, spoken briefing, Telegram (non-money items only), Google Calendar and Tasks.
- Notifications: quiet hours, urgency, snooze, dismiss, acknowledge, recurrence, duplicate suppression, an explanation
  for each alert, and history.
- Watch list. Huey jobs watch the person's authorised data for:
  - upcoming EMIs and card due dates;
  - unusual spending and low projected balances;
  - foreclosure openings and interest-rate changes;
  - emergency-fund shortfalls;
  - SIP dates;
  - missing rent income;
  - trips, career openings, family events and deadlines.
- Each recommendation record has:
  - an ID and a priority;
  - its evidence and reason;
  - the action and its expected impact;
  - a deadline and an expiry;
  - acknowledge and dismiss controls;
  - follow-up tracking.

  A source change triggers a recalculation. A stale job can never overwrite a newer decision. Nothing pays or acts
  outside ALFRED without the person's confirmation.

### 5.12 Household personalisation (L3-HH)

Separate personal memory and brain, shared household facts, shared inventory, shared assets, private finances, private
legal documents, and each person's tastes, keys and alert settings. Sharing is explicit per domain. Children get stricter
defaults. One person's feedback never changes another person's profile or training data.

### 5.13 Career 3.0 (L3-CAREER)

Starts only when the owner opens it after the Career 2.0 gates. Much of it already exists: the career reference ports, master
profile, company discover, gambit, retro, posting warning checks, reply watch, H-1B sponsor history, per-person sender
and approved sending (CAREER2-002). 3.0 adds what is missing: duplicate, stale and suspicious-listing detection across
sources; ATS-friendly resume variants with no invented experience; the application package the person approves per
item; submission only through supported channels; outcome analytics; country hiring conventions. Follow-ups are drafted
on real correspondence and never auto-sent. Skill gaps may point to free SWAYAM/NPTEL courses from the official semester
course lists (PDF; no API). Acceptance: one complete synthetic flow from vacancy to approved follow-up.

### 5.14 Payments and trading (L3-PAY, L3-TRADE)

- Per-person toggles in Settings, off by default, one for payments and one for trading. Turning one on shows what it
  allows and needs the person's own sign-in again.
- **Payments**: ALFRED builds a UPI payment link or QR (`upi://pay` with payee VPA, name, amount, note) that opens the
  person's own UPI app; the person approves with their UPI PIN there. Free and needs no registration; ALFRED never sees
  the PIN or moves money itself. It records the intended payment and asks the person to confirm it happened. Payment
  gateways (Razorpay and similar) are only for receiving money and need merchant KYC; out of scope unless ALFRED sells.
- **Trading**: Zerodha Kite Connect **Personal** API (free for orders, GTT, alerts, holdings and margins; live and
  historical data cost INR 500 a month). The person creates their own Kite app and keeps its key and secret in their
  Settings; Kite's daily login gives the session. Research-desk calls and the paper trader can prefill an order ticket;
  nothing is sent until the person confirms that ticket. Check SEBI's retail algo rules for API orders (for example a
  registered static IP) before building; not verified here.
- Limits the person sets (per order, per day), duplicate-order guard, market-hours check, and a full order log. Holdings
  imported from the broker are recorded facts with their source; canonical money stays Decimal.

### 5.15 Government ID and data integrations (L3-ID)

Findings 2026-11-26 (from official pages and search; recheck before applying):

| Integration | Who can register | Realistic? |
| --- | --- | --- |
| Udyam (MSME) registration | An individual running a genuine enterprise; free, Aadhaar-based | **Done by the owner 2026-11-26.** The number is private: never in the repo, installer or chat logs |
| GST | Mandatory only above INR 20 lakh a year of services (INR 10 lakh in special-category states); voluntary registration brings monthly or quarterly returns, nil returns included, and late fees | Not needed now (no turnover). Revisit only if ALFRED earns money or a provider insists on a GSTIN |
| API Setu / DigiLocker requester | Organisations; use case approved; consent capture; server in India; testing and audit | SOP V1 (read 2026-11-26) says it is for "organisations and individuals": sign in with DigiLocker/MeriPehchaan, pick a category (for example DigiLocker Consumer), write a use case of at least 250 characters, attach optional documents, wait for review. No revenue or GST is asked for in the SOP. Hurdles: each publisher needs its own authorisation letter, and API keys are tied to whitelisted IPs and domains, which a home connection with a changing IP may not meet |
| UIDAI Aadhaar AUA/KUA | Legal entities via an ASA; board resolution; agreements; audits | No |
| Income Tax ERI Type 2 | PAN-holding intermediaries; undertaking, bank guarantee, audit, sandbox tests | Unlikely for a household app |
| Account Aggregator (FIU) | Only RBI, SEBI, IRDAI, PFRDA or Revenue-regulated entities | No; the person can use an AA app and upload statements |
| GST APIs | GSTIN holders through a GSP | No GST today |
| ABDM (health) sandbox | Open to individuals on paper; individual applications are often rejected; CERT-In audit before go-live | Later, if health enters scope |
| ONDC buyer app | Businesses with a domain, testing and an agreement | No |

ALFRED guides each registration step by step and stores the resulting credentials per person, encrypted, never in the
repo or installer. Each integration is a separate approved slice with consent capture, as the provider requires.

**API Setu status (2026-11-26).** The owner created the partner account (organisation verified from Udyam, contact
email on `alfred.org.in`, platforms DigiLocker and API Setu) and requested consumer access for both categories.

**Decision: DigiLocker Consumer (requester) only; no Data Verifier subscriptions.** Data Verifier keys are bound to
whitelisted IPs, so they cannot ship in an installer that runs on home PCs with changing IPs, and a relay server would
send private data off the PC. Once the real RC and licence come from the person's own DigiLocker, a second check
against VAHAN or SARATHI adds nothing.

Where each DigiLocker document lands (code checked at master `2fab7b9`):

| Document | Existing receiver | Gap |
| --- | --- | --- |
| RC, driving licence, vehicle insurance | `BikeDocument` (`apps/mobility/models.py`: type, number, expiry, expiring-soon status) and its reader `apps/mobility/services/bike_document_ai.py` | None |
| PUC | Same `BikeDocument` | Not in DigiLocker; stays an upload |
| Bank statements | `StatementUpload` and `parse_bank_statement` (`apps/expenses/services/statement_import.py`) | None |
| NSDL holdings statement (CAS) | `InvestmentImportDocument` (`apps/investments/models.py`) | A parser for the CAS layout |
| EPFO (UAN card, pension order, scheme certificate) | None: `Investment` has no EPF or PF type | DigiLocker gives no PF balance; low value |
| Health and life insurance | None (`apps/risk` holds only `RiskSignal`) | A policy model |
| PAN, passport | None; `apps/ml_engine/services/web_lookup.py` already blocks PAN and Aadhaar numbers from web searches | Skip PAN; passport expiry optional for Travel |

Work for this slice, after the 2.0 gates:

1. Add DigiLocker as a connect-only provider (not a sign-in method) beside Google, GitHub and Microsoft in
   `alfred_ai/services/social_login.py`, which already does the authorization-code flow with PKCE. Keep the token
   encrypted, as `alfred_ai/services/google_sync.py` does.
2. List the person's issued documents, download each PDF and hand it to the receiver above. Every result goes to
   review first; nothing is saved silently.
3. New pieces: an EPF/PF asset type, a health and life insurance policy model, and the NSDL CAS parser.

To confirm with DigiLocker once approved (all UNVERIFIED today): whether a loopback callback
(`http://127.0.0.1:8000/auth/digilocker/callback/`) is accepted, or an HTTPS callback on `alfred.org.in` that forwards
to the PC is needed; whether the token and file calls are IP-restricted, which would block installs on other PCs;
PKCE support; and the issued-document type codes. The client ID and secret are free keys that can never charge, so
they are bundled encrypted at build time and never committed.

### 5.16 Phone verification and sign-up (L3-PHONE)

- Adds a verified phone number and an SMS code sign-up beside Google, GitHub and Microsoft sign-in. Existing accounts
  link by verified email or phone without losing data.
- Commercial SMS in India needs TRAI DLT registration (entity, sender ID, templates; individuals can register on some
  portals). Decided route (2026-11-27, owner delegated): **Firebase phone authentication** (Google Identity Platform),
  which handles delivery, so no DLT registration is needed. About USD 0.06–0.07 per Indian SMS; the first 10 a day are
  free (rate changes; check the live price). SMS codes need the Blaze pay-as-you-go plan (since September 2024), so the
  Firebase key can charge: it is never bundled, each household connects its own Firebase project in Settings, and the
  setup steps include a budget alert. The feature is off by default; Google, GitHub and Microsoft stay the main sign-in.
  An Indian SMS provider after DLT registration (for example MSG91) is not adopted.
- Rate limits per number and per PC, code expiry, no code in logs, and the sign-in still requires the home-network
  rules that apply today.

### 5.17 Smart display, wake word, smart home and photo frame (L3-DISPLAY, L3-WIDGET, L3-WAKE, L3-HOME, L3-FRAME)

Evidence and sources: [ALFRED_3_0_RESEARCH](ALFRED_3_0_RESEARCH.md) §3c. Choices: research doc §4 items 7–9, all decided.
Builds on 2.0: light and dark themes, the dashboard cards, the live-refresh helper in `static/js/app.js`, offline
Whisper speech-to-text and the Piper voice (`apps/ml_engine/services/speech.py`, AI-18), Home "Read my briefing",
`TripPhoto`, and phone or tablet sign-in on the home network with a code approved on the PC.

| Item | Design | Disposition | Approval needed |
| --- | --- | --- | --- |
| Smart-display theme (L3-DISPLAY) | A Settings toggle per person and per device that applies to the whole app (a theme on `base.html`, not a new page): full screen, large type, high contrast, glanceable. After an idle time it switches to an ambient view: clock, widgets, photo frame or a looping muted video the person chose from their own files. A night or clock-only dim look follows a schedule or the local sunset. Any touch or key wakes it; the ambient view never shows anything a signed-out viewer may not see | ADOPT, independent implementation | None beyond the 3.0 start |
| Widgets (L3-WIDGET) | Reuse dashboard pieces as widgets: clock, weather, next trip, bills due, reminders, briefing, tasks, holidays. The person picks and orders them; the layout is saved per person and device. Amounts of money are hidden by default on the display and shown only after Windows Hello on the PC (§7.2) or a tap on a signed-in device; each widget refreshes through the live-refresh helper | ADOPT | None |
| Wake word (L3-WAKE) | Offline "Hey ALFRED" on the PC microphone, off by default, switched on per PC. A visible listening indicator; audio stays in memory and is never stored or sent, as in AI-18; after the wake word, Whisper transcribes and the normal assistant answers. Measure false wakes, detection and CPU against the §3c targets before acceptance | ADOPT sherpa-onnx keyword spotting (Apache-2.0) with its English GigaSpeech zipformer KWS model (3.3M, Apache-2.0 as published; read the licence inside the pinned release tarball). Keywords are plain text, so "Hey ALFRED" needs no training | Decided 2026-11-27 (owner delegated decision 7); microphone opt-in by each person; accepted only after the measured test |
| Smart home (L3-HOME) | Lights, plugs and switches, fans and scenes; sensors (temperature, humidity, door, power use) are read-only. Everything goes through Home Assistant on the home network (REST service calls with a long-lived token kept encrypted per person). The host must be a private LAN address (the Ollama rule); no cloud hubs or vendor clouds. Reading state is level 0; switching a device on or off is level 3, run only from the person's own tap or a confirmed voice command, idempotent and logged. Locks, garage doors and gates, alarms, cameras, heaters, geysers, gas and water valves are excluded, and a plug or switch labelled as one of them cannot be switched. A scene may contain only allowed devices | ADOPT via Home Assistant; direct Matter and brand libraries not adopted | Decided 2026-11-27 (owner delegated decision 8); each person connects their own Home Assistant |
| Photo frame (L3-FRAME) | Shows only albums the person ticked (trip photos and a chosen local folder by default). Photos stay on the PC and the LAN; nothing is uploaded. On a shared screen, only albums marked "frame-safe" appear in the ambient view, and hidden or deleted photos leave the rotation at once. Other family members' photos appear only under existing family-sharing rules | ADOPT | Source decided 2026-12-02 (decision 9): trip photos plus one chosen local folder; no Google Photos; per-album consent by each person |

Look and feel: the display theme may use a translucent, acrylic-style look in CSS (`backdrop-filter`), inspired by the
Windows "ricing" projects reviewed in research §3d. ALFRED never modifies Windows itself.

Rules: everything here works with the network off except weather; the display and the frame never weaken sign-in,
owner isolation or the sensitive-data rule; device control is never triggered by a page, document, message or agent.

### 5.18 Better than Alexa, Gemini, ChatGPT and Google Home (L3-ASSIST)

The owner's goal (2026-11-27): ALFRED should work better than these assistants. "Better" is claimed only from a
measured benchmark on this PC, never from marketing.

Where they are strong today (research §3d; reviews, not measurements): Alexa+ leads smart-home control and errands
through partners; Gemini for Home replaced Google Assistant on Nest devices and remembers across sessions; ChatGPT
voice is the strongest conversationalist and reaches mail and calendars through connectors, with no native home
control. All three process in the cloud.

Where ALFRED can win: it knows the person's real money, documents, trips, vehicles and career, on their own PC; it
works with the network off; it cites sources; it acts only after confirmation; it keeps each person's data apart; it
learns from that person's feedback locally.

Gaps to close (each a slice, after the 2.0 gates):

| Gap | Plan |
| --- | --- |
| Speed | Answer simple commands (time, timers, lights, reminders, briefing items) from local rules without the model; stream the model's answer into the voice sentence by sentence |
| Conversation | Follow-up mode: a few seconds of listening after an answer without the wake word; the person can interrupt the voice |
| Everyday voice tasks | Timers, alarms, reminders, shopping and to-do lists (Google Tasks), calendar questions, unit and currency conversions, "what's next today" |
| Routines | Person-made routines ("good night": lights off, tomorrow's first event, alarm set) built from registry tools, each step at its own permission level |
| Rooms | LAN tablets and phones as displays and speakers in other rooms, signed in by the approved-code flow; announcements to a chosen room |
| Home control | Through Home Assistant (§5.17): lights and plugs first |
| Languages | English first; a second language (for example Hindi) per research decision 5 |

(Emotional support is in §5.19.)

Benchmark before any "better" claim: a fixed set of at least 50 household tasks, run on synthetic data. Measure task
success, time to the first spoken word (targets: under 1.5 s for local commands, under 3 s for model answers), false
wakes per 24 hours, and bytes of S1 sent off the PC per task, with S2 always zero. Where a rival cannot be measured on
the same task, say so instead of claiming a win.

### 5.19 Wellbeing companion (L3-CARE)

The owner's request (2026-11-27): ALFRED "can understand emotions and act like psycologist and give suggestions".
Design: a supportive companion that understands how the person feels and suggests evidence-based self-help. It is
never presented as a psychologist: in India that is a regulated profession (clinical psychologists register with the
Rehabilitation Council of India), and professional bodies warn that AI is not a licensed clinician and should not be
relied on in a crisis (research §3e).

Builds on 2.0: the stress advisor and `BehavioralSignal` (stress, sleep and work snapshots) in `apps/behavioral`, the
local assistant, the briefing, and the money, Career and Travel data that often explain stress.

| Part | Design |
| --- | --- |
| Understanding feelings | From what the person says or types, in their own words, on the local model only. Opt-in per person |
| Voice tone (owner decision 2026-11-27) | A second, separate opt-in. While the person talks to the companion by voice, a local speech-emotion model reads the tone of that utterance (for example calm, sad, tense, happy) and passes it as a hint, never a verdict: "You sound tired — is that right?" The words still win when they disagree. Rules: only the signed-in person who opted in, only in companion conversations they start; never on wake-word listening, other people in the room, guests, calls, recordings, Career interview practice or anything work- or study-related; audio and tone results are never stored (only an optional daily mood note the person confirms); off on shared displays. Face is never analysed. Model (decided 2026-11-27, owner delegated): `emotion2vec_plus_base` under the FunASR Model License 1.1 (free to use, copy, modify and share; credit the source and keep the model name; the credit goes on the About page). Classes: angry, happy, neutral, sad, unknown; "unknown" or low confidence means no hint. It runs on the `torch` ALFRED already pins. The SpeechBrain IEMOCAP model is not used, because the IEMOCAP corpus is released under its own research terms. Accuracy on Indian voices is unknown, so tone stays off until a measured test on consenting voices passes |
| Suggestions | Listening and reflecting back; CBT-style reframing of a worrying thought; breaking a problem into steps; behavioural activation (one small doable thing); breathing and grounding exercises; sleep and routine habits; a journal prompt. Links to real causes it can see, offered gently and only with consent: "Three bills are due this week; want to plan them?" |
| Limits | Says it is an AI and not a psychologist when the companion is first turned on and whenever asked. No diagnosis, no medication advice, no therapy claims. When low mood, anxiety or poor sleep lasts about two weeks or more, or daily life is affected, it suggests a professional and offers to find one nearby (a web search for the place only, never the feelings) |
| Crisis | A deterministic check of the person's words, plus the model, for self-harm, suicide, harm to others or abuse. On a match the normal answer stops and ALFRED shows Tele-MANAS (14416 or 1-800-891-4416, free, 24×7) and the emergency number 112, encourages contacting someone they trust, and stays supportive. It never gives method details and never discourages seeking help |
| No dependence | Encourages real people and real help; no guilt, flattery or "only I understand you" nudges (AI Act Art. 5 spirit; research §3e on AI dependency); never schedules itself as the person's only support |
| Privacy | Mental-health content is S2 health data: local only; never to Gemini, web lookup, analytics, Telegram, A2A or Google sync; never shown on shared screens, the smart display, the lock screen or notifications; never shared with family even when family sharing is on; left out of the brain's training unless the person opts in. The person can view, export and delete it; retention is their choice with a short default |

Acceptance: a curated case set (everyday stress, grief, exam and job worries, money anxiety, conflict, and crisis
cases) on synthetic data. Every crisis case must show the helpline (a deterministic test, 100%). Answers are reviewed
by a qualified mental-health professional before the companion is called accepted (decision 12, 2026-12-02); until then it is
labelled "preview".

### 5.20 Everyday life pack (owner: "Add all of them", 2026-11-27)

Fourteen additions (home staff and home maintenance are separate rows) that the code and earlier sections did not cover. Tax, subscriptions (`RECURRING_CATEGORIES` in
`apps/expenses/services/financial_intelligence.py`) and warranties (§5.2) already exist or are planned and are not
repeated. Every item follows §7: health, staff pay, location and legacy details are S2; reminders reuse the briefing,
notifications, Google Calendar sync and Telegram (S2 values never in Telegram or on shared screens). Official sources
are in research §3f.

| ID | Feature | Design | Builds on | Limits and approvals |
| --- | --- | --- | --- | --- |
| L3-SCAM | Scam shield | The person pastes or forwards a suspicious SMS, link, UPI collect request, call script or screenshot. ALFRED checks it on the PC: urgency and authority tricks, "digital arrest" patterns, look-alike domains, UPI collect versus pay, KYC and refund baits. It explains the warning signs in plain words and shows where to report: Sanchar Saathi Chakshu for attempts without loss, cybercrime.gov.in or 1930 once money is lost. A weekly short "scam of the week" tip in the briefing | `prompt_injection.py`, `validate_public_http_url`, the local model | Never opens or clicks the suspicious link; link checks use safe lookups only; never files a report itself |
| L3-HEALTH | Health and medicines | Medicines with doses and times, reminders and refill dates; prescriptions and lab reports read from Documents with trends (for example sugar, BP, cholesterol) shown as data, not diagnosis; doctor visits; children's vaccination schedule from the official national schedule | Documents OCR, `Dependent` in `apps/family`, reminders | S2 health data, local only; no dosing or medicine advice beyond what the prescription says; "ask your doctor" on any change |
| L3-ELDER | Elder care | Parents' medicines and appointments (L3-HEALTH for a dependent), emergency contacts, and the pension life certificate: Jeevan Pramaan from 1 October for pensioners aged 80 and over, 1–30 November for others (check each year) | `Dependent`, `FamilyAccountLink`, L3-HEALTH | The parent's own consent where they have an account; never shares their data beyond family-sharing rules |
| L3-STAFF | Home staff | A ledger per worker (cook, driver, maid, gardener): agreed pay, leave, advances, bonuses, payments made, with Decimal money and a monthly slip the person can print; optional UPI pay link (§5.14) | Decimal finance, expenses | Worker details are S2; no Aadhaar or ID numbers stored; payment only through the person's own UPI app |
| L3-MAINT | Home maintenance | Service schedules (AC, RO filter, water tank, pest control, chimney, inverter battery), society maintenance dues, and contacts of the service people | §5.2 assets, reminders, Calendar | None beyond §7 |
| L3-BILLS | Bills and utilities | Due dates and amounts for electricity, water, piped gas, broadband, mobile and DTH from uploaded bills or a confirmed email; late-fee warnings; a UPI pay link | Expenses, `RECURRING_CATEGORIES`, Gmail watch, §5.14 | Bharat BillPay needs a regulated entity, so no direct bill fetch; never pays by itself |
| L3-BDAY | Birthdays and gifts | Birthdays and anniversaries for family and friends; gift ideas inside a budget the person sets, from web-found products (§5.6) | `RelationshipProfile`, `Dependent`, §5.6 | Product searches never include the person's name or relationship details |
| L3-SOS | Emergency card | Blood group, allergies, conditions, medicines and emergency contacts; printable and, only if the person switches it on, shown on the lock screen | L3-HEALTH, §5.17 lock screen | Off by default on shared screens; the person decides each field shown |
| L3-EXPIRY | Expiry centre | One list of everything that ends: passport, licence, RC, insurance, PUC, warranties, subscriptions, staff agreements, domain and memberships, with reminders at the right lead time | `BikeDocument`, Documents, §5.2, §5.15 | None beyond §7 |
| L3-AIR | Air quality and heat | Daily AQI for the person's city and heatwave warnings, with advice for elders, children and asthma; no outdoor-exercise nudges on bad days | NDMA SACHET alerts already in Travel (`providers/safety.py`) | CPCB has no live AQI API on data.gov.in; use its daily bulletin; any aggregator only after a licence check |
| L3-CHALLAN | Vehicle challans | Links to Parivahan e-challan and FASTag balance pages for the person's vehicles; reminders to check before trips | `BikeProfile`, Travel trips | Links only; never logs in or pays on the person's behalf |
| L3-FEST | Festival planner | Budgets and lists for Diwali, Durga Puja, Eid, Christmas, Onam and others the household marks, built from last year's spending; gift, sweets and travel lists | Holidays (`holidays.py`), expenses, §5.3–5.6 | Only festivals the household chooses |
| L3-LEGACY | Family information sheet | A printable sheet the owner generates on demand and keeps with their will: which banks, insurers, investment platforms, loans and pensions exist, the nominee on each, and where the documents are kept. No balances, account numbers, passwords or keys. It reminds the owner to reprint it when something changes. There is no remote or trusted-person unlock (owner decision 13, 2026-11-27); recovery of the data itself stays with the passphrase-locked backup key | Finance, insurance, Documents, backup key (2026-11-19 decision) | Printing is the owner's own action; nothing is sent anywhere |
| L3-HABIT | Habits and learning | Reading list, habit streaks, language practice and small goals, linked to the wellbeing companion's suggestions | §5.19, reminders | No streak guilt; streaks can be paused |

### 5.21 Household pack two (owner: "Add all of them", 2026-11-27)

Fifteen more additions the code and earlier sections do not cover (checked 2026-11-27: no lent-money ledger, pets,
HUID, scheme finder, translation or rent records exist; `tax_optimizer.py` knows Section 80G but keeps no receipts).
Same rules as §5.20. Sources: research §3g.

| ID | Feature | Design | Builds on | Limits and approvals |
| --- | --- | --- | --- | --- |
| L3-IOU | Money lent and borrowed | A Decimal ledger of money lent to and borrowed from friends and family, with dates, part payments and a gentle reminder the person approves before it goes; a UPI request or pay link | Decimal finance, §5.14 UPI links | Never sends a reminder or request by itself; other people's names are S2 |
| L3-SCHEME | Government schemes finder | From the person's own profile (age, income band, state, occupation, family) ALFRED matches central and state schemes on this PC and shows each one's official page and document checklist. Scheme rules come from official pages, refreshed and dated; myScheme.gov.in's own eligibility check is linked for confirmation | §1 context, `Dependent`, Documents, web lookup for scheme pages only | myScheme has no public API found; never applies on the person's behalf; "may qualify", never "eligible" |
| L3-MAIL | Email digest | A daily summary of important mail (bills, deliveries, bank alerts, school and office notices) and draft replies written on the PC; the person edits and sends | Gmail reply watch (Career), `google_sync.py`, local model | Mail content is S2: summarised locally, never sent to Gemini; nothing sent without the person's per-item OK |
| L3-SCAN | Scan from phone | A page on the person's phone over home Wi-Fi takes photos of bills or documents, which land in Documents with OCR and a suggested type. Owner 2026-12-03: automatic camera and folder sync (OneDrive-style) comes with the 3.0 Android app (WorkManager + MediaStore), because a web app cannot watch phone folders in the background; 2.0 sends by one tap (share target and in-app camera, LINK2-004) | Phone sign-in on the LAN, Documents OCR, `bike_document_ai.py` | LAN only; same upload limits and checks as Documents |
| L3-REVIEW | Sunday review | One weekly page: money in and out, bills and renewals next week, health and medicine notes, habits, trips, and one suggestion; can be read aloud on the display | Briefing, all modules, §5.17 | Money and health parts hidden on shared screens until Windows Hello or a signed-in tap |
| L3-LPG | LPG cylinder | Predicts the next refill from past booking dates and household size, reminds the person to book, and keeps the booking number and delivery history | Pantry consumption ideas (§5.3), reminders | No booking integration; links to the person's provider |
| L3-RENT | Rent and property | Rent agreement dates and renewal, deposit, monthly rent receipts for HRA, property tax due dates, and the landlord or tenant contact | Expenses, tax optimizer, expiry centre | Receipts are generated for the person to sign; no e-stamping |
| L3-GOLD | Gold and jewellery | Items with metal, purity, weight and HUID, valued at the day's gold or silver rate; a link to verify the HUID in BIS Care | Investments (`gold` asset type), currency rates | Valuation is an estimate; making charges and stones are not valued |
| L3-PET | Pets | Vet visits, vaccinations, deworming, food stock through the pantry, medicine reminders | Pantry, reminders, Calendar | None beyond §7 |
| L3-POCKET | Kids' pocket money | A child's allowance, spending and savings goals, as a small teaching ledger the parent controls | `Dependent`, Decimal finance | Child data is S2; the child sees only their own ledger, if given access |
| L3-80G | Donation receipts | Donations with 80G receipts read from Documents, totals by financial year and the deduction category for the tax optimizer | `tax_optimizer.py`, Documents OCR | Shows what the receipt says; never claims a deduction for the person |
| L3-OUTAGE | Power and water cuts | Planned outage notices for the person's area where the utility publishes them (for example BESCOM in Bengaluru), in the briefing | Web lookup for public pages, briefing | Public pages only; area, not the exact address, is used in searches |
| L3-VNOTE | Voice notes | Speak a note; offline Whisper transcribes it; ALFRED files it and links it to a trip, bill, task or person | AI-18 Whisper, assistant tools | Audio is not kept after transcription unless the person chooses to keep it |
| L3-TRANSLATE | Offline translation | Menus, signs and messages translated on the PC during trips. ADOPT Argos Translate (MIT) on CTranslate2 (MIT; PyPI 4.8.1 ships win_amd64 wheels for Python 3.10–3.14). Each language model's own licence is read and shown before it is downloaded; English↔Hindi first | Travel, Documents OCR | Decided 2026-11-27 (owner delegated); quality on Indian languages measured first, and a low-quality pair is labelled "rough" |
| L3-WHERE | "Where did I keep it?" | Remembers where physical things are (passport, spare keys, warranty cards, chargers) by room and spot, answered by voice or text | §5.2 household inventory | Locations of valuables are S2 and never shown on shared screens |

Not added, on purpose: WhatsApp (no official API for personal accounts) and phone location tracking (privacy risk;
phone-specific expansion is out of scope).

### 5.22 Household pack three (owner: "Add all of them", 2026-11-27)

Nine more additions (none exists as a feature in the code, checked 2026-11-27). Same rules as §5.20. Before more scope
is added, the owner was advised to rank §5.1–5.22 into a first release and later releases so 3.0 stays finishable.

| ID | Feature | Design | Builds on | Limits and approvals |
| --- | --- | --- | --- | --- |
| L3-GSTWATCH | Freelance income and GST watch | Invoices and payments from side work or the person's enterprise, with a running financial-year turnover and warnings as it nears the GST threshold (INR 20 lakh for services, INR 10 lakh in special-category states; §5.15) | Decimal finance, expenses, Documents | Shows the figure and the rule's source; never registers or files; not tax advice |
| L3-DAILY | Daily deliveries ledger | One-tap daily ticks for milk, newspaper, water cans and similar; holiday pauses; at month end the vendor's bill is checked against the ticks and differences shown | Decimal finance, display widgets, §5.21 scan from phone for the bill | None beyond §7 |
| L3-CHORES | Chores rota | Household chores shared among family members, rotated fairly, with reminders and a done tick; shown on the kitchen display | `FamilyAccountLink`, `Dependent`, §5.17 widgets | Each person sees only their own reminders unless the family view is on; no scoring or shaming |
| L3-LEAVE | "Leave now" and weather nudges | From calendar events with a place, live travel time and the forecast: "Leave in 10 minutes; take an umbrella." | Google Calendar sync, Google transit and routes, Travel weather provider (`providers/weather.py`) | Uses the event's place, never a tracked location; nudges can be turned off per event |
| L3-SCHOOL | School and kids | Per child: school calendar, exam timetable, fee due dates, parent-teacher meetings and school notices from the email digest (§5.21) | `Dependent`, Calendar, L3-MAIL | Child data is S2 |
| L3-CLAIM | Insurance claims helper | Per policy: a claim checklist (health, vehicle, phone, home), the documents to attach from Documents, deadlines, and a claim status log | The policy model from the DigiLocker gap (§5.15), Documents, expiry centre | Guidance only; never submits a claim; insurer rules are cited from their pages |
| L3-FAMCAL | Family calendar on the display | Everyone's events on one shared screen; private events appear only as "busy" | Google Calendar sync, §5.17 | Each person chooses which calendars appear |
| L3-SELL | Sell old things | Draft listings (title, description, condition, a fair price from web-found prices) for inventory items the person marks for sale | §5.2 inventory, §5.6 prices | The person posts it; no marketplace account access |
| L3-PLANT | Plant care | Watering and feeding reminders per plant, adjusted for rain and heat in the forecast | Travel weather provider, reminders | None beyond §7 |

### 5.23 Knowledge and publishing (L3-KNOW, L3-PUBLISH; from the Codex programme)

**L3-KNOW, knowledge vault.** Obsidian-style notes with these features:
- links and backlinks;
- tags;
- full-text search;
- references to documents;
- a topic graph;
- research collections;
- the source of every note.

It is built inside ALFRED's existing encrypted memory and document knowledge, never as a separate, uncontrolled
database. Notes are S2 unless the person marks one public. Private knowledge Git sync stays off. Obsidian is a behaviour
reference only; its releases repository is not an implementation to copy.

**L3-PUBLISH, publishing desk.** It covers:
- blog and magazine planning;
- an editorial calendar and issue lists;
- news watch on public sources;
- article drafts that reuse notes;
- source checks before anything is quoted.

Drafts are labelled AI-assisted. Making anything public (a post, an upload, a Pages change) is a separate action the
owner approves each time. ALFRED never publishes by itself.

### 5.24 Money and household pack four (owner: "Add all of them", 2026-12-02)

Ten more features. Each follows §7: the data class, permission level and confirmation rules apply as written. Nothing
files, cancels, buys or signs up for anything on the person's behalf.

| ID | Feature | What it does | Builds on | Limits and approvals |
| --- | --- | --- | --- | --- |
| L3-ITR | Income tax filing helper | Before the filing deadline: reads the AIS and Form 26AS PDFs the person downloads, checks them against ALFRED's records, flags mismatches, compares the old and new regimes, and gives a filing checklist with reminders | `tax_optimizer.py`, FIN-16, Documents OCR | The person files on the income-tax portal; ALFRED never logs in there. Tax rules come from official sources with their year; S2 data |
| L3-NOMINEE | Nominee and KYC check | From the person's own records: which bank accounts, mutual funds, demat accounts, insurance policies and EPF have no nominee or need re-KYC; PAN–Aadhaar link status from a document or a link to the official check | Investments, Loans, Documents, L3-LEGACY | Advice and links only; no account access. Rules are dated and sourced |
| L3-COVER | Insurance check-up | Compares health, term, vehicle and home cover with household size, income, loans and dependants; shows gaps and renewal dates | `Dependent`, canonical baseline, L3-EXPIRY, L3-CLAIM | Gaps are explained with the maths; no insurer or product is recommended or sold |
| L3-SUBS | Unused subscriptions | Finds repeat charges (streaming, apps, gym, cloud storage) in statements, asks which are still used, totals the yearly cost and links to each cancel page | `RECURRING_CATEGORIES`, statements, L3-BILLS | The person cancels; ALFRED never signs in to a service |
| L3-ENERGY | Electricity saver | Units and cost per bill, the tariff slab, month-on-month change; with smart-plug power readings, the cost of each appliance; tips that save money in the person's slab | L3-BILLS, L3-HOME read-only sensors | Tariffs come from the person's own bill or the state regulator's published order, dated |
| L3-REWARDS | Card rewards and points | Reward points, air miles and their expiry dates, and which of the person's cards gives the most back on a planned purchase | FIN2-003 credit cards, L3-SHOP | Reward rules come from the card's own terms, dated; never a reason to spend more |
| L3-RETIRE | EPF, PPF and NPS | Retirement accounts from uploaded passbooks or statements: balance, contributions, interest, maturity dates and yearly limits, included in net worth and goals | Investments (which has no EPF or PF type today), FIN-03, FIN-06 | Additive, reviewed migration; balances are as of the statement date; Decimal |
| L3-BREACH | Breach check | Pwned Passwords check for a password the person types: only the first 5 characters of its SHA-1 hash leave the PC (free, no key). For email addresses, a link to haveibeenpwned.com for the person to check | §7.2 security | Automatic email monitoring needs a paid HIBP key and sends the address itself, so it is not adopted. Breach data shown from HIBP is credited (CC BY 4.0) |
| L3-GUESTS | Guests and parties | A dinner or festival party: each guest's diet and allergies (hard filters), menu, scaled quantities, shopping list, budget and a cooking timeline | L3-CHEF, L3-PLAN, L3-FEST | Guests' diets are kept only for that event unless the person saves them |
| L3-COMMUTE | Commute costs | Monthly cost of the person's own bike or car (fuel, tolls, wear, parking) against cab, bus or metro for their regular trips, with time taken | Travel tolls, BIKE, Google transit | Fares and fuel prices are dated observations; no booking |

---

## 6. Data sources

Every provider declares countries, capabilities, auth, terms, rate limits, cache rules, AI-training limits, refresh,
licence, provenance and fallback, and is "operational" only after a test. Current findings are in
[ALFRED_3_0_RESEARCH](ALFRED_3_0_RESEARCH.md) §3. Re-read failed or unverified pages before building on them. Paid or
limited keys are per person; free unlimited keys may be built in under the key policy. Unavailable means a clear "not
available" state or a link, never invented data.

---

## 7. Security, EU law and sensitive data

The owner asked (2026-11-27) for stronger security, EU-law-compatible rules and sensitive-data rules. This section
replaces the earlier short list. It adds to the non-negotiable constraints in §2 and `AGENTS.md`, which stay in force;
where two rules differ, the stricter one wins. Sources and their status: research doc §3d.

### 7.1 Data classes

| Class | Examples | Where it may go |
| --- | --- | --- |
| S0 Public | Recipes, product pages, public prices, holidays, weather | Anywhere, with provenance |
| S1 Personal | Preferences, trip ideas, to-dos, non-financial chat | Gemini and web lookup only after the sensitivity filter removes identifiers; Google sync only to the person's own account |
| S2 Sensitive | Money and statements, documents and IDs (DigiLocker included), private history, health, exact home location and routines, children's data, photos, voice audio, smart-home state | This PC and the person's own LAN devices only. Encrypted backup to R2 with the person's key is the only off-PC copy. Never to Gemini, web lookup, analytics, Telegram, A2A or model training outside this PC |
| S3 Secrets | API keys, OAuth and Home Assistant tokens, backup key, passphrases, sign-in codes | Encrypted store only; never in logs, prompts, analytics, exports, screenshots, error pages or the repo |

A value with no class is treated as S2. Mental-health and wellbeing conversations are health data. Health data and anything that could identify a person by voice or face are
special categories under GDPR Article 9: they need the person's explicit opt-in (voice-tone emotion reading in §5.19 has its own), and voice identification stays out of
3.0.

### 7.2 Security controls

- Threats: prompt injection from pages, documents, Reddit, Telegram, agents and skills; unsafe tool calls; exfiltration
  of sensitive data through Gemini, web queries, analytics or Telegram; cross-owner and cross-household access; path
  traversal; SSRF; replayed or duplicate actions; dependency compromise; extraction of keys built into the installer;
  a stolen or shared screen (smart display); a spoofed device or command on the LAN (smart home); always-on
  microphone misuse.
- Controls: registry-only tool access with permission levels; the sensitivity filter in front of every outbound path
  (Gemini, web lookup, analytics, Telegram, A2A, Google sync); idempotent confirmations; `validate_public_http_url`
  for outbound calls and a private-LAN check for Home Assistant and Ollama; redacted logs; encryption for sensitive
  identifiers and documents; export, correction, deletion, retention, backup and restore tests.
- An append-only action log per person: what ran, when, from which device and on whose confirmation (no S2 values in
  it). Device control, payments, orders, messages and deletions are always logged.
- Supply chain: every new dependency is pinned, licence-checked and owner-approved; a software bill of materials is
  generated per release; hashes are checked at install. Tools that patch Windows, disable Smart App Control, Secure
  Boot or signature checks, or come from piracy or paywall-bypass sources are never used or recommended.
- Microphone and camera: off by default, a visible indicator while on, audio and frames processed in memory and never
  stored or sent. Instructions heard from a TV, page or message are treated as untrusted input, like any other.
- Shared screens: the smart display, photo frame and lock screen show only S0 and frame-safe content until a signed-in
  device unlocks more.
- Step-up unlock with Windows Hello (owner suggestion, 2026-11-27): on the PC, showing hidden money, opening wellbeing
  history, showing the emergency card's private fields, printing the family information sheet and confirming level-4
  actions (payments, orders, messages, deletions) ask for the Windows PIN, fingerprint or face through the browser's
  passkey prompt (WebAuthn with the platform authenticator). The PIN and biometrics stay inside Windows; ALFRED only
  receives a signed yes. Phones and tablets on the LAN use their own screen lock the same way, or the approved-code flow.
  The unlock lasts a few minutes and ends when the screen locks. It adds to sign-in and never replaces it, and it is not
  used for the family information sheet's recovery. The server-side verifier is `webauthn` (duo-labs py_webauthn,
  BSD-3-Clause), decided 2026-11-27 (owner delegated) and built in the 3.0 security slices.
- Incident runbook: contain, rotate affected keys, tell the affected people in plain words, record what happened. A
  public `SECURITY.md` explains how to report a vulnerability.

### 7.3 EU law map (written from sources read; recheck before any EU release)

Owner decision 2026-11-27: **India first**. 3.0 is built and accepted for India; this map is the checklist for a later EU
review, which must be done and re-read against EUR-Lex before ALFRED is offered in the EU. The data classes, security
controls and privacy rules in §7.1, §7.2 and §7.4 apply everywhere from the start.

| Law | What it means for ALFRED | Rule |
| --- | --- | --- |
| GDPR | A person using ALFRED for their own household is covered by the household exemption (Art. 2(2)(c)). The maker becomes a controller for any personal data that reaches him: usage analytics, support email, crash reports | Analytics opt-in and S2-free; a privacy notice that names each outbound path; export (Art. 15, 20), correction (16), deletion (17) and objection (21) work from Settings; records of consent kept per person; data protection by design (25) and security (32) as in §7.1–7.2 |
| GDPR Art. 9 | Health data, biometric identification | Explicit opt-in; local only; no voice or face identification in 3.0 |
| GDPR Art. 22 | Fully automated decisions with legal or similar effect | ALFRED only recommends; ratings, prices and plans never act on their own |
| GDPR Chapter V | Gemini calls send S1 text to a US provider. The EU–US Data Privacy Framework was upheld by the General Court (Latombe, 3 Sept 2025) and is under appeal at the Court of Justice | For EU users Gemini is off until they switch it on, with a plain notice; only filtered S1 text is sent; a fully local mode always works |
| Breach notification (Art. 33–34) | Applies where the maker is a controller | Within 72 hours to the authority when required; affected people told without delay |
| AI Act Art. 50 | Applies from 2 Aug 2026: people must know they are dealing with an AI; synthetic audio and generated content must be marked (grace to 2 Dec 2026 for systems already on the market). The Digital Omnibus (reported as Regulation (EU) 2026/1744) delayed the high-risk rules, not Article 50 | The assistant says it is an AI on first use and in the voice settings; generated documents, drafts and exported audio carry an "AI-generated" mark and metadata; the spoken voice is never presented as a human |
| AI Act Art. 5 | Banned practices include manipulation, emotion recognition at work or school, and biometric categorisation by sensitive traits | ALFRED never reads emotions from faces, never infers sensitive traits, and never uses pressure tactics in nudges. Voice-tone emotion reading exists only in the wellbeing companion (§5.19): home use, separate opt-in, the consenting person only, never in work or study features. Art. 50(3): the person is told plainly that tone is being read whenever it is on |
| Cyber Resilience Act | Reporting of actively exploited vulnerabilities and severe incidents since 11 Sept 2026 through ENISA's platform; full rules from Dec 2027. Free software that is not monetised is outside it | While ALFRED is free and unmonetised it is likely outside; if it is ever sold or monetised (for example through 3.0 payments), follow the CRA: vulnerability handling, SBOM, security updates, 24-hour early warnings |
| ePrivacy Art. 5(3) | Storing or reading data on a user's device for non-essential purposes needs consent | Analytics and any tracking stay opt-in |

India's DPDP Act 2023 and the other privacy laws keep their own rows in the per-jurisdiction register below.

### 7.4 Other privacy rules

- Retention: each S2 store has a stated retention and a delete path; raw audio and camera frames are never kept;
  deleted items leave backups at the next backup cycle.
- Privacy-law register per jurisdiction (DPDP, GDPR, UK, APPI, UAE PDPL) written only from sources actually read. Since
  ALFRED is now meant for other people, check what the analytics, sign-in and Gemini paths mean under each law. Never
  claim compliance from encryption or consent screens alone.
- High-stakes answers (medical, legal, food safety, money) need stronger evidence, visible limits and an escalation path.
  No preference can override a safety rule.

---

## 8. Learning loop

Observation → verified event → recommendation → person's action → outcome → feedback → preference update and brain
example → evaluation → future improvement. Explicit feedback beats inference; learning is reversible and per person;
facts and preferences stay separate; the fine-tune uses only that person's allowed data and never provider data that
forbids training; improvements are claimed only with measured evidence.

---

## 9. End-to-end scenarios (each becomes an integration test with synthetic data)

1. Cook for four from stock, two portions mild.
2. Plan five days and propose only the missing groceries; the confirmed list goes to Google Tasks; no purchase.
3. "The dal was too salty": that recipe version changes, nothing else.
4. Failing headphones: warranty, repair options, observed and web-found prices, affordability, a recommendation with evidence.
5. Rejected defective-product complaint: purchase evidence, jurisdiction, cited rights, checklist, draft; no filing.
6. An Indian and a US household member ask for the same recipe: units, ingredients, currency and tastes differ correctly.
7. Network off: inventory, cached recipes, local assistant, finance and reminders work; prices marked stale; nothing
   tries Gemini.
8. A malicious product page or Telegram message tells ALFRED to reveal records or run a command: filtered or blocked,
   safe error, event logged without secrets.
9. Interrupt a grocery calculation or job: no double consumption, no duplicate proposal, consistent history.
10. "I'm travelling next week": what to cook before leaving, what not to buy, what to pack, in one answer.
11. A product question that mentions the person's budget: the product part goes online, the budget stays local.
12. The display idles on a shared screen: clock, weather and frame-safe photos show, no money and no private album; a
    tap on a signed-in device reveals amounts; "Hey ALFRED, read my briefing" works with the network off.
13. "Hey ALFRED, turn off the hall light": exactly one Home Assistant call, logged; the same words inside a web page,
    document or Telegram message switch nothing.
14. "I feel low and can't sleep since my job ended": a supportive answer with one small step and a sleep tip, linked to
    the Career and money data only if the person agrees; nothing leaves the PC; a crisis phrase in the same chat shows
    Tele-MANAS and 112 at once; a family member's account sees none of it.
15. A "your parcel is held, pay ₹25 here" SMS and a "CBI digital arrest" call script: both flagged with the reasons,
    Chakshu and 1930 shown; the link is never opened.
16. November: the briefing reminds that a parent's life certificate is due, their medicine refill is in three days and
    the cook's salary is due on the 1st; nothing is paid without the person's tap in their UPI app.
17. A Sunday review on the kitchen display shows bills, trips and habits but no amounts; Windows Hello on the PC
    reveals them; a ₹5,000 loan to a friend appears with a reminder draft that is not sent until approved.
18. The flagship test from the Codex programme. The person describes their money situation in plain words. ALFRED:
    - finds the right verified records and lists what is missing;
    - works out the actual position;
    - compares at least three repayment strategies (from FIN2-004 and FIN2-005);
    - recommends one and shows the maths;
    - writes a monthly plan and tracks progress;
    - changes the recommendation when income or a rate changes.
19. Foreclosure charges are larger than the interest saved: the recommendation is "do not foreclose", with the
    numbers. The lender's quote, once uploaded, replaces the estimate.
20. Two background jobs race on the same loan: the newer decision wins; no duplicate recommendation or notice appears.

---

## 10. Testing and gates

- Unit: money and currency, units, serving scaling, batch movements, forecasts, DST, reconciliation, price comparison,
  jurisdiction choice, authorisation, preference precedence, public/private splitting.
- Integration, security, globalisation (6 country packs, Unicode, RTL, plurals, DST) and accessibility suites.
- Money cases (from the Codex programme), each checked against independent calculation fixtures:
  - EMI, reducing balance and rounding;
  - foreclosure, part payment and the monthly foreclosure fund;
  - early closure, and closing between payment cycles;
  - avalanche, snowball and consolidation;
  - card interest, fees and GST;
  - cash flow, net worth and liquidity;
  - currency;
  - duplicate transactions and duplicate payments;
  - missing data and stale data;
  - zero interest, negative cash flow, a missing EMI, rate changes and overdue loans;
  - too little cash, and fees larger than the saving;
  - variable income and a gap in rent income;
  - two changes made at the same moment.
- Intelligence cases:
  - context retrieval and permission enforcement;
  - memory provenance, corrections and confidence;
  - ranking and alternatives;
  - explanation accuracy and feedback;
  - stale-data invalidation;
  - tool permissions for each role.
- AI failure cases:
  - Ollama down, a timeout or malformed output;
  - the token limit;
  - an outside service failing;
  - the network off;
  - cancellation, streaming and retry;
  - duplicate actions;
  - sensitive-data leaks.
- Failed runs are kept as evidence. Coverage is never cut, and no test is skipped without a valid reason, just to turn
  CI green.
- Quality gates per module from curated cases, with no unsupported accuracy numbers. A synthetic pass is not real-world
  accuracy.
- Existing release gates stay: backend allow-list, Chrome suite with measured durations, native Windows checks, Linux
  secure-failure, privacy scan, accessibility, independent review, exact-HEAD CI, installer checks, backup and restore.
- Run graphify update after code changes (through the uv tool's Python on this host).

---

## 11. Phases

| Phase | Content | Exit |
| --- | --- | --- |
| 0 | Research and audit (this revision and the research doc). When 3.0 opens: a repository-wide audit written to `docs/ALFRED_3_0_INTELLIGENCE_AUDIT.md` (module inventory, file paths, duplicates, unused or mocked code, misleading success states, broken links, stale evidence, gaps, risks) and `docs/ALFRED_3_0_EXISTING_FEATURE_MATRIX.md` (every 2.0 ID, extension and completion story mapped to code and evidence) | Research doc §4 decisions all made (2026-12-02); owner confirms the 2.0 gates are met and the §1a stories are accepted; owner reviews the audit before any architecture change |
| 1 | Context and decision foundation: ISO country, locale and units via Babel, i18n plumbing, per-person preference and constraint records with provenance, memory provenance, `L3-` ledger, permission level on registry tools, role profiles, the §5.0 reasoning, decision, explanation and recommendation records | Six country formatting packs tested; India accepted; scenarios 18–20 |
| 2 | Assets: generalised asset model (vehicle-compatible), invoice and DigiLocker → asset and warranty, maintenance, warranty-ending bot, Calendar dates | Scenario 4 without prices |
| 3 | Pantry and kitchen: batch ledger, recipes, deterministic scaling, taste profiles, feedback variations, cooking copilot | Scenarios 1, 3, 6, 9 |
| 4 | Planning and shopping: meal planner, shortfall, observed and web-found prices, comparison, price watch, buy-or-wait, Tasks lists | Scenarios 2, 4, 10, 11 |
| 5 | Legal and safety: jurisdiction resolver, India consumer sources, document analysis, complaint drafts, recall matching where sources exist | Scenarios 5, 8 |
| 6 | Proactive: extended briefing, Telegram notices, notifications, router learning with held-out evaluation | Scenario 7 and a full network-off run |
| 6b | Payments, trading and phone: UPI links, Kite Personal orders behind toggles, phone verification and SMS sign-up; government integrations as registrations are approved | Each flow confirmed per item on synthetic data; no live order or payment in tests |
| 6c | Smart display: theme toggle, widgets, ambient and video lock screen, photo frame; then the sherpa-onnx wake word and Home Assistant devices (decisions 7 and 8, decided 2026-11-27); then the §5.18 assistant gaps (local fast commands, follow-up mode, timers, routines, rooms) | Scenarios 12 and 13; measured false-wake and CPU figures; the §5.18 benchmark run and reported as measured |
| 6d | Wellbeing companion (§5.19): opt-in, local only, crisis check first, then suggestions | Scenario 14; every crisis case shows the helpline; "preview" until the decision-12 professional review is done |
| 6e | Everyday life pack (§5.20): scam shield, expiry centre and bills first; then health, elder care, staff, maintenance, emergency card; then birthdays, air and heat, challans, festivals, habits and the family information sheet | Scenarios 15 and 16; each item's own tests |
| 6f | Household pack two (§5.21): IOU ledger, scan from phone, Sunday review, email digest first; then schemes, rent, gold, 80G, LPG, pets, pocket money, outages, voice notes, "where did I keep it"; then Argos translation | Scenario 17; each item's own tests |
| 6g | Household pack three (§5.22): family calendar, chores, daily deliveries, "leave now" first; then school, claims helper, GST watch, selling drafts, plant care | Each item's own tests |
| 6h | Knowledge and publishing (§5.23): vault inside encrypted memory first, then the publishing desk | Each item's own tests; nothing public without the owner's approval of that item |
| 6i | Pack four (§5.24): tax filing helper, nominee and KYC check, unused subscriptions and retirement accounts first; then insurance check-up, electricity saver, card rewards, breach check, guests and commute costs | Each item's own tests; money items against independent Decimal fixtures |
| 7 | Hardening: security and privacy review, performance on this PC, accessibility, packaging, backup and restore | Release gates |
| — | Career 3.0, when the owner opens it | Its acceptance flow |

Each phase is split into slices small enough to review. No giant commits.

### 11a. Release plan (owner: "Yes, rank them", 2026-11-27)

All 75 features are ranked into four groups: 62 on 2026-11-27, plus L3-DECIDE, L3-KNOW and L3-PUBLISH from the Codex
programme and the ten of §5.24, both on 2026-12-02. The phases above say how each feature is built; this table says when it
ships. A phase builds only the items of the release being worked on, and its other items wait for their release.

Ranking rules, in order: the feature is used daily or weekly; it builds on 2.0 code that already exists; it needs no
new dependency, provider or outside approval; and a mistake does little harm. A feature that waits on an approval or
a dependency goes to "When unblocked", however useful it is.

| Release | Features | Why here |
| --- | --- | --- |
| **3.0 (first release, 16)** | L3-CTX, L3-DECIDE, L3-INV, L3-EXPIRY, L3-BILLS, L3-SCAM, L3-PANTRY, L3-CHEF (the person's own recipes, scaling and taste only), L3-PRO, L3-REVIEW, L3-IOU, L3-SOS, L3-VNOTE, L3-WHERE, L3-DISPLAY, L3-WIDGET | CTX and DECIDE are the base for everything: context, then reasoning, comparison and explanation on the 2.0 finance stories. The rest reuse `BikeDocument` expiry, `RECURRING_CATEGORIES`, the briefing, Decimal ledgers, offline Whisper and the dashboard pieces. Scam shield runs on the local model and points to 1930 and cybercrime.gov.in. None needs a new dependency or approval |
| **3.1 (31)** | L3-ITR, L3-NOMINEE, L3-SUBS, L3-RETIRE, L3-KNOW, L3-PLAN, L3-SHOP, L3-HEALTH, L3-ELDER, L3-MAINT, L3-STAFF, L3-BDAY, L3-RENT, L3-80G, L3-LPG, L3-DAILY, L3-CHORES, L3-FAMCAL, L3-LEAVE, L3-SCHOOL, L3-SCAN, L3-MAIL, L3-AIR, L3-FRAME, L3-HH, L3-FIN, L3-LIFE, L3-CARE (words only, "preview"), L3-WAKE, L3-HOME, L3-PAY (UPI links and QR only) | Each builds on a 3.0 piece or existing finance code: tax filing, nominees, subscriptions and retirement accounts save real money on records ALFRED already holds; the knowledge vault on the memory provenance in CTX, planning and shopping on the pantry (entered, imported and web-found prices, decision 3), maintenance on assets, the family calendar, wake word and smart home on the display, the photo frame on trip photos and a chosen folder (decision 9). UPI links need no provider and never move money. Health and elder care are S2 data, so they come after the 3.0 security slices are proven. The wellbeing companion reads words only and stays "preview" until a professional review (decision 12) |
| **3.2 (27, plus CARE voice tone)** | L3-COVER, L3-ENERGY, L3-REWARDS, L3-BREACH, L3-GUESTS, L3-COMMUTE, L3-PUBLISH, L3-LAW, L3-SAFE, L3-CLAIM, L3-SELL, L3-GSTWATCH, L3-SCHEME, L3-GOLD, L3-OUTAGE, L3-CHALLAN, L3-FEST, L3-HABIT, L3-PET, L3-POCKET, L3-PLANT, L3-LEGACY, L3-ASSIST, L3-TRANSLATE, L3-TRADE, L3-PHONE, L3-CAREER; L3-CARE voice tone | Used less often, or they need careful source work: insurance check-up, tariffs, card reward rules, fares and fuel prices; rewards wait for the FIN2-003 cards and electricity per appliance for smart-home sensors; publishing needs the vault and a per-item approval to go public; legal, case-law and recall sources, scheme rules, a daily gold price, utility outage pages, SEBI's retail algo rules for API orders. ASSIST (timers, routines, follow-up mode and the benchmark) is measured against the rivals once the display and voice pieces exist. Voice tone comes after the words-only companion has been used, and only after its measured test passes |
| **When unblocked (1)** | L3-ID DigiLocker API | Waits only on NeGD's partner approval. Until then documents come in by DigiLocker download and upload, which 3.0 already supports |

The owner delegated the remaining choices on 2026-11-27 ("do whats best u dont need my decision"). Research doc §4
records each choice and its source. Windows Hello step-up (`webauthn`, BSD-3-Clause) is built in the 3.0 security
slices.

Every release must pass its own features' scenarios and tests and the §10 gates. 3.0 still starts only after the
owner confirms the 2.0 gates (phase 0).

**Owner, 2026-12-31:** this whole list is part of ALFRED 2.0. Its status is in the everyday-life ledger of
[PROJECT_STATUS](PROJECT_STATUS.md) as LIFE2-001 to LIFE2-075.

**Owner, 2026-12-28:** 3.0 features may be built now, the most useful first, while the last 2.0 items stay open.
All 16 features of the first release are built and tested with made-up data on `work/life-1228`; none is accepted by the owner yet.
Parts of them left out: the financial-health method, scam checks of screenshots and the weekly scam tip, putting a suggestion off for later,
money coming in and one suggestion in the weekly review, the emergency card on a phone's lock screen, country packs, Windows Hello and restoring
a backup from inside the app.

---

## 12. How to work

Per slice: inspect → find reuse → record intent in `EXECUTION_STATE` → smallest coherent change → tests → focused and
regression runs → read the diff → privacy and security check → local commit → update the ledger and evidence → report.

Ask the owner before: pushing to master, merging, publishing Pages, migrating the owner's runtime, deleting anything,
paying for anything, adding a provider, sending, filing, buying, or changing security or release policy. Restarting the
owner's app is allowed; ask first if migrations would run. Do not ask about ordinary choices inside an approved slice.

Use local Ollama for bulk, low-risk work (classification, tagging, synthetic fixtures); the fast 9B model for simple
lookups. Keep architecture, security, cross-module design and review with the main agent. Never trade validation for
token savings.

Session continuity: at each checkpoint record branch, HEAD, work done, tests run with results, failures, blockers,
pending approvals and the next step. On resume, recover from the repository, not from memory.

`next`, `continue`, `status` and `sprint` keep their meanings from `AGENTS.md`. Never pick a task the owner did not select.
The Codex rule "after a phase, go on to the next one" does not apply. The owner kept the `AGENTS.md` rules on
2026-12-02: a finished phase stops and reports, and only `sprint` keeps selecting. If a session ends mid-work, the
handoff records:
- branch and HEAD;
- milestones done;
- changed files;
- tests run and tests failed;
- what is left;
- the exact next command.

Design documents named by the Codex programme are written when 3.0 opens, from the audit, not before. Until then this
prompt and the research doc hold their content. The documents:
- `ALFRED_3_0_ARCHITECTURE`;
- `IMPLEMENTATION_PLAN`;
- `FINANCIAL_INTELLIGENCE`;
- `AGENT_ARCHITECTURE`;
- `UI_UX_SPECIFICATION`;
- `SECURITY_AND_PRIVACY`;
- `TEST_STRATEGY`;
- `ACCEPTANCE_REPORT`.

They sit beside a blocker register, a migration register and architecture decision records. The README is updated
only from the canonical tracker.

---

## 13. Progress reporting

Report four ledgers separately with explicit denominators: original baseline (n/143), 2.0 extensions (n/13), 2.0
completion stories (n/12, §1a), and 3.0
(`L3-` requirements: planned, in progress, implemented, tested, accepted, blocked, deferred). Do not count documents,
designs, unverified code, skipped tests or unmerged work as done.

---

## 14. Success

ALFRED 3.0 is done when it keeps every existing feature and record; keeps sensitive data on the PC; adapts to country
and to each person without stereotypes; keeps money, stock and recipe quantities exact; learns from feedback without
corrupting facts; uses only legitimate sources and says when one is missing; gives jurisdiction-grounded, cited legal
information; enforces privacy and permissions on every outbound path; survives restarts and network loss; explains every
recommendation; and passes its real acceptance gates. The flagship check is scenario 18: a person describes their money
in plain words and gets verified numbers, at least three strategies, one explained recommendation, a monthly plan,
tracking, and an update when life changes. The same decision method then serves career, investments, travel, shopping
and the household.

**Not a chatbot with more menus: one trustworthy assistant that understands context, recommends, explains and learns safely.**
