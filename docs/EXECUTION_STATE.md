# ALFRED execution state

## UI overhaul — 2026-12-16 (owner brief with three sample screens; branch `work/ui-overhaul-2026-12-16` from master `f6da3f6b`, worktree `F:/ALFRED_DEV/ui-1216`; local commits, not pushed)

- UI2-007 calmer shell: one token set for light and dark (no leftover navy cards), flat compact cards, a search and
  command palette (Ctrl+K or /) over pages, page sections and common actions. UI2-008: long pages show one part at a
  time with keyboard tabs (Vehicles, Career, Settings, Loans, Investments, Documents, Risk, Spending, Travel); links, palette, search and
  form errors open the right tab. UI2-009: Home's top cards in a two-column grid, test order kept. All three PARTIAL
  until the owner reviews the look.
- First-view height at 1440x900 on synthetic data, before → after: Vehicles 11,599 → 1,447; Career 13,139 → 1,817;
  Settings 9,441 → 1,981; Investments 6,565 → 1,475; Loans 5,834 → 1,289; Documents 6,289 → 2,308; Risk 6,463 → 2,133;
  Home 4,728 → 3,622. Screens in `F:/ALFRED_DEV/e/shots/before` and `after` (outside the repo).
- Defects found on the way: dark mode faded text colour during a theme switch, so axe read light text on dark cards;
  Bootstrap red on soft panels 3.96:1; the search button had no name on small screens. All fixed.
- Not done in this pass: Ask ALFRED chat-list layout (sample 3), Budgets, Taxes and the "more"
  pages, packaged-installer check, Narrator pass.

## Score sprint, day 3 — 2026-12-16 (owner "continue till finish"; local commits, not pushed)

- Evening (owner "complete all" again): Travel rows checked in the isolated app with no Google key: TRAVEL-01, 05, 06,
  21 and 22 ACCEPTED; TRAVEL-16 (live forecast) and TRAVEL-17 (tiles) stay PENDING because both need the owner's Google key.
  Then TRAVEL-17 ACCEPTED with a downloaded offline map (Bhutan, owner OK); TRAVEL-16 still needs the owner's Google key.
  PENDING 38, ACCEPTED 71. The other pending rows need real documents, outside accounts, the installed app or time.
- Later the same day (owner "complete all"): AI-06 and AI-07 fixed (`d73ba530`: a line citing a correction must use its
  figures; a question about your own fact with nothing saved says so) and rechecked in the app, now ACCEPTED: PENDING 44,
  ACCEPTED 65. The owner checkout was fast-forwarded to `0b478518`; the audit session restarted the app on it at 20:27.
- AI rows with the engine (isolated app, alfred-4b and its embeddings, synthetic accounts): AI-02, AI-03, AI-04, AI-05 and
  AI-08 ACCEPTED; AI-06 and AI-07 stay PENDING with what was missing (a fresh personal question with nothing saved gets a
  general explanation instead of "not saved"; an answer cited a feedback correction for the old memory's date). PENDING
  51 → 46, ACCEPTED 58 → 63.
- Fixed: a follow-up copied the previous turn's memory citation onto an invented passport number (`5010fdc8`); a
  rate-limited question left an empty "Partial, unverified preview" card (`57586f01`). Each has a test that fails without
  it; AI backend suites 78 OK, the new and neighbouring Chrome tests OK, browser-runner and UI-contract suites 22 OK.
- Kept PENDING, not testable here: AI-12 (the row itself says arbitrary cross-module Q&A is partial), AI-14 and COUNCIL-01
  (need real outcomes), DOC-07 (partial; real long documents unseen), COUNCIL-03 (needs an owner-approved real cycle).
- CI #318 on `f6da3f6b` failed in backend shard 1 (step ran 14.5 min, no timeout); the same 886 shard-1 tests pass
  locally with no skips. Logs and artifacts need a GitHub sign-in, so the cause is not identified.

## Score sprint, day 2 — 2026-12-13 (owner "Yes, keep going"; local commits, not pushed)

- Evening (owner "finish everything"; master `48ba6c48` CI #317 passed; the owner app was updated to it): 10 rows whose
  owner acceptance note (2026-11-27 / 12-02) already covered them but whose Acceptance line still said PENDING are now
  ACCEPTED (AI-17, OPENAI-02, SYNC-09/10, TRAVEL-04/09/18/20, CAREER-07, RUNTIME-08); AI-18 and SYNC-11 stay PENDING on
  the gaps their notes name. FAMILY-03 and RUNTIME-10 accepted after checks on the isolated app. PENDING 63 → 51,
  ACCEPTED 46 → 58. Found and fixed: the Career CV upload and the recruiter-match attachment stored an .exe
  (`4f93b00b`, `169052dd`). Career + upload backend suites 320 OK.
- Waiting for the AI engine (the audit session's training holds the card until about 1 am): AI-02..08/12/14, DOC-07,
  COUNCIL-01/03 — saving a memory needs the engine to index it. Needs the owner or outside access: AI-18 (a real
  microphone), SYNC-01..08/11, OPENAI-05/06, TRAVEL live rows, RUNTIME native rows, FIN-16, LOAN-08, INV-02 (real
  documents), BIKE-03/05 and CAREER-08 (real outcomes or a parts/price source).

- Acceptance: 12 more rows ACCEPTED with per-row evidence (LOAN-03/05, BIKE-06, DOC-01/04/08, AI-01/10, FAMILY-01/02/04,
  CAREER-01). Rows marked "Acceptance: PENDING" 75 → 63, ACCEPTED 34 → 46 (per-row lines in PROJECT_STATUS). FAMILY-03
  stays PENDING (throttling and two accounts racing one code not exercised). 115/143 COMPLETE_VERIFIED unchanged.
- Family was checked with two synthetic accounts in separate sessions; Career with a text PDF, a scanned PDF (local OCR)
  and thin TXT CVs.
- The AI rows were checked against this PC's alfred-4b engine (read-only use of the running engine; synthetic questions,
  isolated app and database). Setting the model to bare `alfred-4b` fails as "unavailable": the engine reports
  `alfred-4b:latest` and the name must match.
- Defects found in the app and fixed, each with a test that fails without the fix: loan review click sent 2-3 decisions
  (`be94570b`); custom vehicle told "verified" (`98382b98`); empty chat left by a record answer (`52cb41cc`) and by a
  failed first question (`cc754f1b`); FORECLOSURE payoff filed as spending (`7dbc2012`); a payoff arriving after the
  closure letter never closed the loan (`38d352da`); retry without its file showed no reason (`fd2c5b74`); numbered
  tips hidden whole (`cd38adf8`); a chat follow-up searched the web, and an invented repo rate was shown (`d613ee2d`);
  Family showed an account with nothing added as net worth 0.00 (`cd301554`, Chrome test updated in `b56c18ab`); a CV's
  contact line became the employer (`07679d14`) and OCR text fell through to the college (`34b6cd70`); a CV without
  years showed "0 years" (`75cf0fdf`).
- Receipts: Career backend 281 OK; family + baseline backend 64 OK; career Chrome 25 OK; family Chrome 4 OK;
  statement and loan backend suites 308 and 251 OK; AI suites 468 OK (15 Chrome-only skips); chat Chrome
  tests 33 OK; loan Chrome 15 OK; document Chrome 75 run, 72 OK, 3 timeouts while backend suites shared the PC, 2/2 OK alone.
- CI #315 on master `d3d3d92` FAILED only in Chrome shard 1. Reproduced locally in a clean checkout of `d3d3d92` under
  shard conditions: 94 OK, 1 skipped, and `test_canonical_record_overview_during_real_socket_refusal_and_reopen` failing
  in both runs. `3124398` moved the Chrome class's engine to port 9 and the test still asserted 11434. Fixed in the test
  (`03b39eb1`), 2/2 OK. (A clean checkout also needs `artifacts/tools/package/axe.min.js`, which CI downloads.)
- Still PENDING: AI-02..08/12/14/17/18, DOC-07, SYNC-*, TRAVEL-*, CAREER-07/08, FAMILY-03, BIKE-03/05, RUNTIME-*, OPENAI-*.
- Next: push the branch to master with the owner's OK, then read CI on the new head.

## Score sprint 2026-12-12 — acceptance, money, CI stability (owner: "complete all task", relayed "improve the score in dev")

- Acceptance (owner decision 2026-12-09, Claude validates on isolated synthetic data): 26 COMPLETE_VERIFIED rows now
  ACCEPTED with per-row evidence in PROJECT_STATUS (FIN-01/02/03/06/08/09/10/11/12/14/15, LOAN-01/02/04/06/07,
  INV-01/04/06/08, DOC-03/05/09, AI-09/11/13). Rows marked "Acceptance: PENDING" 81 → 55; accepted 9 → 35 of 115.
  Counts unchanged: 115/143 COMPLETE_VERIFIED, extensions 0/13, assistant 20/51.
- Receipts: backend tests for all 81 pending rows (74 modules) 1017 PASS, 28 skips = Chrome-flag tests, at `b463852`;
  those 28 plus the rows' 4 named Chrome tests: 31/32 PASS at `a272a8b`, the 32nd a stale-element race fixed in the
  test's wait (`travel` module then 18/18). In-app walk-through on a runserver copy (port 8765, fresh synthetic DB).
- Defects found in the app and fixed: chat left an empty "may already be saved" card when the model was down before
  any text (`d6eb10b`); loan PDF lender on a "Lender:" line read as Unknown (`a272a8b`).
- Still PENDING with reason recorded: LOAN-03 (payment-to-loan review not run), DOC-01 (OCR path), DOC-04 (retry),
  AI-10 (reopen). Not attempted: AI-01..08/17/18 and OPENAI-02/06 (need the model engine, busy with Sunday's training,
  or the owner's Gemini key), SYNC-*, TRAVEL-*, CAREER-01/07, FAMILY-*, BIKE-06, RUNTIME-* (native launcher or real
  provider/second device).
- Money: Spending's behaviour windows now Decimal (`b463852`); no other float sum of money is shown outside Loans
  (the rest round paise inputs back to paise). Cross-page golden test added.
- CI stability: the flaky model-comparison Chrome test (3 fails in 5) was two requests on the shared in-memory SQLite
  connection; held requests now hand back their turn while they wait (`3124398`); Chrome tests run with no engine, as
  CI does. Backend CI job prints its failing tests (`b6ffe5b`).
- Release checks left (item 5):
  - Owner by hand: NVDA screen-reader pass and visual contrast sheet (all manual rows PENDING); a second PC or
    device-loss restore (RUNTIME-08/12, SYNC-09/10 real R2).
  - Automated already: source rollback, worker-crash and restore drills (M21 rehearsal, `test_release_promotion`,
    `test_release_recovery`, in CI); installer upgrade and uninstall (`scripts/verify_windows_installer.py`, needs a
    built installer and no registered install, so not run on this PC or in CI yet).
- Next: push this branch to master (CI), then the model-dependent AI rows after the training run.

## Sprint 2026-12-10 — the rest of the audit fixes and a CI fix (branch `work/sprint-2026-12-10`, from master `109fe21`)

- Local commits, not pushed: V5 `0cb1fbd` (a sanction letter written in Rs. with no currency label is a rupee loan;
  a letter naming another currency is not guessed), V3 `b93669c` (projected end date is the last EMI on the loan's EMI
  day, not today's day shifted), V4 `2c47316` (editing a transaction's category offers, opt-in, the same category for
  the owner's other transactions from that merchant), V6 follow-up `82ef2e3` (a lender named only in the letterhead),
  V12 `0e54ab9` (recruiter message: seniority kept, "for our client X" read, dbt known, "5+yrs" read, the gap names the
  owner's years), CI fix `05de0fe` (see the pipeline state).
- Tests: V5/V6 60 + 39 loan and currency tests PASS; V3 new test PASS; V4 12 expense-correction tests PASS; 280 Career
  tests PASS; the fixed Chrome test PASS alone. The audit's own V12 message was not saved, so its test uses a
  reconstructed message with the same parts. No Chrome run of the new expense checkbox beyond the expense-page tests.
- Those commits were pushed with the owner's OK (master `e1d489b`). Follow-up local commit `c32638a`, not pushed:
  B4 (Career income in Decimal paise, half-up; the old float rounding gave 50,000.12 for a 50,000.125 median), B7 (the
  Career simulation field is "Monthly housing cost", as in Settings, and says EMIs under Loans are left out), the loans
  table's "Nearly paid" note (its rows never carried the flag), a calendar answer says "Answered from the calendar"
  instead of "Insufficient evidence", and V10 on the real model: "how many months/EMIs are left" no longer gets the
  EMI-total instant answer; the finance snapshot adds each open loan's reviewed source; the model now sees tenure and
  months left; a cited answer may repeat those counts and the source's date written out.
- Tests: 315 Career/income/baseline, 229 loan/finance, 209 AI grounding and instant-answer tests PASS; new Chrome tests
  for "Nearly paid" and the calendar answer PASS (the calendar one failed on the old script), plus 6 Chrome chat tests
  that expect "Insufficient evidence" still PASS. Real model qwen3.5:9b, synthetic loan, two runs: "How many EMIs are
  left on my loan?" (finance scope) gave "17 EMIs remaining [canonical-loan-N]" both times. Limits: the two-part
  question got the right figures without the bracketed citation, so it stays withheld (correct); the default "Verified
  memories" scope gives the model no records, so it says the loan details are unavailable.
- Pushed with the owner's OK, with two CI fixes (durations; the calendar Chrome test fakes the model): master `aa7dec6`,
  CI run 48436752485 all 11 jobs PASS; the owner's app updated to `aa7dec6` and restarted. The PC crashed at 08:03
  (bugcheck 0xA0; the third crash in 24 h) while the audit session's GPU training ran; nothing in either checkout was lost.
- Follow-up, local commit, not pushed: the phone app always asks in the general scope, so "How many EMIs are left on my
  loan?" there got "details unavailable". Now an instant answer (no model, any scope): each active reviewed loan's EMIs
  left by schedule (start date and tenure, as the loan source gives the model), of its tenure, and its EMI; loans
  waiting for review are counted, not shown; other people's loans never. Also answers the two-part question. 10 instant
  and 99 related tests (hybrid, loan grounding, phone chat and voice, affordability, chat UI) PASS. The model scorecard
  asks the model directly, so it is unaffected. Not checked on a real phone. Pushed with the owner's OK: master `94e9a88`.
- The audit's last two findings, local commit, not pushed. V1: Spending's "Other money out" card and the filtered
  cashflow line now show investments and card bill payments, which were in the money-out total but in no part (the
  scenario's 5,000 and 2,000); the five parts add up to the total (test). V2: a statement with no account number, for an
  owner with exactly one bank account, has that account filled in with a note; the person still saves (duplicates are
  re-checked) and confirms; with none or two accounts nothing is filled in. 95 statement/Spending tests and 6 Chrome
  tests (Spending page, statement upload/review/correction/reimport) PASS with the engine unreachable, as on CI.
- All 13 audit findings (V1-V13) now have fixes. The audit's 2026-12-09 receipts (about 50 rows checked in the app, 39
  PASS) were taken on 4b89e52.
- In-app re-check 2026-12-10 of the fixed rows (isolated copy on 127.0.0.1:8765, fresh SQLite, the browser tests'
  synthetic `acceptance_demo`, engine address pointed at an unused port so no model or GPU was used; expected values
  worked out separately): V1 PASS (money-out parts 86,000 + 30,000 + 0 + 5,000 + 2,000 = the 1,23,000 total; "Other money
  out" 7,000 = investments 5,000 + card bills 2,000); V8 PASS (chat net worth 1,60,000 = Home); V7 PASS ("Answered from
  your records", no "Insufficient evidence"); V9 PASS (groceries in the last 3 months 16,000 = 5,000 + 5,000 + 6,000);
  V13 PASS (action card, nothing saved before Confirm); V3 PASS (projected end 01 Nov 2027). V10 FOUND A DEFECT in my
  instant answer: it said "9 of 12 EMIs left" (start date and tenure) and "Personal Loan loan", while Loans shows 11
  (balance, rate and EMI). Fixed: the answer reads the same rows as the Loans table; now "Personal Loan from Demo
  Lender: 11 EMIs left" = the page. Not re-checked in the app: V2, V4, V5, V6, V11 (native settings only), V12 (their
  tests pass). The receipts' "CAN'T HERE" rows (SYNC, RUNTIME, keys, voice) still need real accounts or hardware.
- Same isolated copy, loan rows 2026-12-10 (expected values worked out separately with Decimal):
  - LOAN-07 PASS: a second loan (car, 1,80,000 at 9%, EMI 6,000) → Loans shows 35 and 11 months left, balance
    2,80,000 and EMI 16,000; Home "What you owe" 2,80,000; chat net worth -20,000 and "You owe 2,80,000" = Home; chat
    EMIs left lists both loans with the page's 35 and 11.
  - LOAN-03 FOUND A GAP: uploading a synthetic CSV (car EMI 6,000 + Swiggy 620) and confirming it classed the EMI as a
    loan payment and Swiggy as food. "Detect from Expenses" matched all four EMIs to the right loan, put them in review
    (they predate the confirmed balances) and changed no balance (correct). But the Loans page hid review matches and
    had no way to accept or reject them (the review API had no caller), and its cache key ignored review status.
    Fixed: Detected repayments now name each payment's loan, show "waiting for your review" with Accept and Reject,
    and both cache keys (financial revision, loan dashboard revision) count matched and review rows. In the app:
    Accept and Reject worked and balances stayed 1,00,000 / 1,80,000. LOAN-06 (consolidation) not checked in the app.

## Audit step 3 fixes — 2026-12-09 (defects found by the audit session's in-app validation on isolated data)

- Local commits on `work/finish-2-0-2026-12-04`, not pushed: V11 `4c4c103` (world dataset and fine-tune script read
  from the code folder; the owner's own runtime, with its separate data folder, had both paths missing), B6b `756a6a0`
  (identity questions and saved people's names are not sent to Gemini by themselves and never join the shared public
  answers), V9 `e5295d5` (category or shop spend over a period from the records, no model), V6 `709b9ce` (closure letter
  for a selected loan with no account number; lender and amount-received read; real reason shown; still owner-asked),
  V8 `2fbe687` (chat net worth and debt equal Home's), V13 `cf6d57c` ("add an expense of 250 rupees for coffee" is the
  spend card), V7 and V10 `57ed3ff` (record answers no longer labelled "Insufficient evidence"; loan source gives tenure
  and months left by schedule).
- RUNTIME-05/06/11/15: their "Acceptance: PENDING" lines now say ACCEPTED by the owner 2026-11-14 (their own
  owner-acceptance lines); statuses and counts unchanged.
- Tests: 1,989 related backend tests PASS (15 skipped).
- Not done: V3 (loan end from the EMI day), V4 (apply a category to a whole merchant), V5 ("Rs." in sanction letters),
  V12 (recruiter text), a lender name only in a letter's header; no Chrome run for the banner and Nearly paid text;
  V10 depends on the model citing the new figure (not run with a real model).

## Audit steps 1 and 2 — 2026-12-09 (owner "Yes, start", relayed by the audit session)

- Report: the 2026-12-09 master audit (audit session scratchpad, `ALFRED_MASTER_AUDIT_2026-12-09.md`). Step 1: tracker
  text corrected from recorded evidence. Step 2: loan ask-before-close, loan DTI vs obligation ratio in the brain, memory
  deletion also removing its brain examples, and a golden fixture test with rent. Step 3 (in-app validation of the 86
  acceptance-pending rows) is the audit session's.
- 2a (B1): a payment never closes or zeroes a loan any more (the three `<= 100` rules removed); a loan at or under
  100 shows "Nearly paid" on the loans page (`Loan.nearly_paid`, API field `nearly_paid`) and the owner closes it with
  the closure letter, as before; a rejected payment now restores the whole principal (test: 4,940 back, 5,000 balance).
- 2b (B2): the baseline has `loan_dti` (EMIs / income, as the loans page); the financial brain's debt bands and its
  High Debt Burden action use it. `debt_burden_ratio` keeps its value and is described as the obligation ratio.
- 2c (B6): no change. Deleting a memory leaves nothing behind in `brain_examples`: memories are never copied there
  (it holds travel readings, practice messages, public answers and corrections with their own Undo), and the nightly
  fine-tune reads only those examples.
- Tests: 1,250 related backend tests PASS (6 skipped); loans.js syntax checked; no Chrome run.
- 2d: golden fixture with rent PASS on the baseline, loans API, budget suggestion, recommendation profile and brain
  (35,000 / 15% / 35% / 65,000 / 35,000 / 35%), with variable income kept out of monthly income (owner question open).
- Not done here: CLAUDE.md, AGENTS.md, `.codex/hooks.json` and the skills' dead links (instruction files: the owner's
  own edit or explicit OK); Career income float, the "Rent / EMI" label, unknown vs 0 (migration review), CI scanners.
- Settled since the sections below were written: the main model is qwen3.5:9b (owner-delegated 2026-12-04, reconfirmed
  2026-12-09; both Nemotron models lost on the scorecard and were removed with the owner's OK); the phone link works from
  outside home (LINK2 live evidence 2026-12-04); every branch section below has since reached master.

## AI speed stories — 2026-12-09 (owner: "AI speed stories")

- Branch `work/finish-2-0-2026-12-04`, from master `8430b84`; `a64aeb0` pushed with the owner's OK as master `4b89e52`.
  CI run 48278090867: CI_FAILED on Chrome shard 2 only (a wait that passes locally on the same commit; re-run pending);
  the owner's app is held on `8430b84` until CI is green.
- The owner's app and Ollama had both stopped at about 00:03 on 9 Dec (no error in either log); restarted at 14:33
  (Ollama tray app, then the app through WMI, `/health/` 200, no migrations).
- SPEED2-006: a job's model call already running when a chat starts is now stopped and retried after it (ten times at
  most per call, then unwatched). Real two-process measurement on qwen3.5:9b: chat during a bulk job 2.21 s against 2.06 s
  idle (+7%), down from 6.51 s. Ledger rows record their lane. ACCEPTED.
- SPEED2-005: Decide picks a receipt card's category when the rules do not know the shop, used only when sure; it now
  reads the model's window first (its guessed 8192 reloaded the 9B live). ACCEPTED, with SPEED2-001 and SPEED2-002 on the
  owner's live ledger and speed test.
- SPEED2-007 stays PARTIAL: a warm after a real wake was not seen; the keeper now logs "Chat model warmed: <reason>".
- Next: after a green CI, update and restart the owner's app and look for "Chat model warmed: woke" after a sleep.

## Finish 2.0 pass — 2026-12-04 (owner: finish the 15 partial, 9 unaccepted and 1 missing; then UI2/FIN2 and the assistant stories together)

- Branch `work/finish-2-0-2026-12-04` (same worktree, from `e975480`, master `cfc5a1b` + the push record), local, not pushed:
  `39f7b7c` AI-12 bike service in the assistant and APP2-006 PC pause switch; `e0e5f6e` ASSIST2-023 Add as a spend;
  `45a0aa1` LINK2-003 standing rule with log and undo; ledger commits `7533da0`, `b24405b`.
- Owner's app: CI passed on `cfc5a1b` (run 47175401200, 11 jobs); the owner's checkout fast-forwarded to `cfc5a1b` with
  `materialized_cache.py` kept, restarted (`--data-dir F:/ALFRED/restored-runtime`, no migrations), `/health/` ok.
- Ledger: UI2/FIN2 12/12 (FIN2-001..003 ACCEPTED on the owner's migration review); assistant stories 16/51 (ASSIST2-009,
  SPEED2-003, SPEED2-004 ACCEPTED on real measurements); originals 115 verified, AI-12 now built-not-accepted.
- Real measurements on this PC's engine (synthetic, isolated, outside hosts blocked): a num_ctx change reloads (188-222 s);
  an unchanged system text reads 26x faster; log-probabilities returned; 4b scored 29/50 on ASSIST2-009's set; 9b too slow
  as the quick model; real WhatsApp summary correct. The owner's main model was then qwen3.5:35b-a3b (owner's local.env): about
  20 GB on the 12 GB card, 95-120 s loads, part on the processor, swapping with the 9b every few minutes. Later that day
  the owner delegated the choice and qwen3.5:9b became the main model (settled).
- DOC-07 longer scans (owner OK 2026-12-04): JPEG pages count at stored size (pixel cap kept, deflate still decoded);
  scans are read by local OCR in the worker (60 pages / 900 s, set in config/local.env); a real 30-page scan stored in
  209-239 s with 30/30 facts. Still PARTIALLY_IMPLEMENTED: independent quality corpus and real-account acceptance.
- Needs the owner (not built here): Tailscale sign-in for every phone story; a main-model
  choice (Settings > AI speed); real-record checks for FIN-07/16, LOAN-08, INV-02, AI-14/15, COUNCIL-01..05, CAREER-08,
  BIKE-03; provider decisions for TRAVEL-07/08/14/15, BIKE-05; OPENAI-05's billed key; RUNTIME-03/12/14.
- Next: full serial backend run (running), graphify, owner OK to push this branch.

## All APP2 phone stories built — 2026-12-03 (owner: "complete all 2.0 requirement on one go")

- Branch `work/app2-2026-12-03` (worktree `F:/ALFRED_DEV/whatsapp-descope-1203`, from master `d93f0cb`), local commits only,
  not pushed: APP2-012 `0913f2f`, phone push `a6d2937`, APP2-008 `5af5c13`, APP2-005 `1b5c694`, APP2-007 `767f17c`,
  APP2-003 `aa4057b`, APP2-011 `cf3505c`, APP2-010 `596aff6`, APP2-009 `afc8603`, APP2-002/014 `6ffdf9a`.
- Every APP2 story is now PARTIAL (built, synthetic tests and 390 px Chrome checks in both themes pass); what each lacks
  is in its PROJECT_STATUS row, mostly a real phone run that waits for the owner's Tailscale sign-in.
- Real local runs (synthetic data, isolated folders, outside hosts blocked): qwen3.5:4b scorecard 67/100; Piper and
  Whisper round trip exact in English, one word off in Hindi; qwen3.5:4b Hindi translation with numbers unchanged.
- Approved downloads (Whisper small, nine Indian Piper voices) are pinned in `scripts/download_speech_models.py` and were
  fetched only into a scratch folder; the owner's `ml_models/speech` is unchanged. Install them there after the push.
- Next: owner OK to push this branch; owner decisions still open: qwen3.5:9b as the chat model (settled 2026-12-04: it is
  the main model), engine bundling.

## Restart, own model engine, phone chat and APP2 ledger — 2026-12-03 (owner answers in the dev session)

- Owner's app restarted on master `e1f8c6f` after a backup (`F:\ALFRED\backups\restored-runtime-before-migrate-2026-12-03`,
  integrity ok); the owner's uncommitted `materialized_cache.py` kept. Migrations budgets 0005, loans 0018 and 0019 applied
  to the real database ("Yes, after a backup", which is also the owner's OK for the FIN2-001..003 migration review);
  `alfred_native.py status` running with its worker, `/health/` ok.
- Own model engine (owner: no separate Ollama app): the official Ollama Windows engine 0.40.19 (zip SHA-256
  `0114b9f1…cca308`) unpacked into `F:\ALFRED\engine\ollama`; it finds the RX 6700 XT through Vulkan and runs
  qwen3.5:4b fully on it. The Ollama app is stopped and its Startup shortcut moved to
  `F:\ALFRED\backups\ollama-app-shortcuts-2026-12-03` (not uninstalled: its uninstaller deletes the 77 GB of models).
  Until this branch reaches the owner's checkout, the engine was started by hand and nothing restarts it after a reboot.
- Branch `work/whatsapp-descope-2026-12-03` (worktree `F:/ALFRED_DEV/whatsapp-descope-1203`, on `58002f8`), pushed to
  master `11feb3a` (owner "Yes, push") and run in the owner's checkout: ASSIST2-018 descope; LINK2-006 phone chat (6 backend tests and its 390 px Chrome test in both themes green);
  the keeper starts the engine with cloud models off; the shard 2 Defender fix (cherry-picked from `084af00`); APP2-001..015
  added to the assistant ledger (UNACCEPTED, 13/50 accepted, 1 descoped). Go edge changes are untested locally (no Go).
- CI fix `d93f0cb` pushed (owner "Yes, push"); CI_PASSED on run 47097386670. Owner's checkout on `d93f0cb`.
- APP2-001 instant answers built on `work/app2-2026-12-03` (PARTIAL: real phone waits for Tailscale); 27 Ask ALFRED suites green.
- Next (owner 2026-12-03: "complete all 2.0 requirement on one go"): APP2-004 onward, SPEED2 measurements, ASSIST2-009 and the approved
  Piper, Whisper and Indian-voice downloads. No 3.0 work until all of 2.0 is accepted (owner 2026-12-03).

## Pushed to master — 2026-12-03 (owner "Yes, push")

- `a60ffb2` fast-forwarded master from `5cfb84d`: the completion-sprint commits (UI2, FIN2), the ASSIST2, LINK2 and
  SPEED2 work and DOCS-CLEAN, with the workflow `--reviewed-source` pin moved to `851b2f1` for budgets 0005 and loans
  0018 and 0019. FIN2-001..003 stay BLOCKED_APPROVAL until the owner confirms the migration review itself; the owner's
  runtime is not migrated or restarted.
- CI on `a60ffb2` (run 47052154953): `linux-secure-failure` failed because Home's chat reminders opened the private
  vault, which Linux refuses; Home now opens and says the reminders could not be read (fix in the next commit).
  Backend shard 2 also failed; see CI_PIPELINE_STATE.
- WhatsApp channel descoped (owner 2026-12-03, relayed by the audit session: no WhatsApp Business account): ASSIST2-018
  OWNER_DESCOPED (assistant stories 13/34, 1 descoped); routes, Settings card, key fields and the ALFRED Link
  /webhooks/whatsapp path removed; `whatsapp_bot.py` and its tests kept, dormant; LINK2-005 is Web Push only.
  ASSIST2-023 chat-export import unchanged. Branch `work/whatsapp-descope-2026-12-03`, local, not pushed.
- CI fixes `ecb2d2f` and `e1f8c6f` pushed (owner "Yes, push"), master now `e1f8c6f`; CI_PENDING on run 47074184230.

## DOCS-CLEAN — 2026-12-03 (owner "clean the unwanted and obsolete ones", "Approve and send") — pushed in `851b2f1`

- 139 Markdown documents became 28: README, AGENTS, CLAUDE, 21 under docs/, the 2 protected audit files and the 2 audit files they link to. Text was moved
  as it was into ARCHITECTURE, DATA_PRIVACY_AND_STORAGE, NATIVE_WINDOWS, BACKUP_AND_RESTORE, DEVELOPMENT, the requirements,
  the upstream matrix and the new ACCEPTANCE, USER_GUIDE, TRAVEL and INTEGRATIONS; dated reports were removed and are listed
  under History in ACCEPTANCE.md at their last version (commit 5cfb84d). This file and CI_PIPELINE_STATE keep only their
  newest sections. Every relative link in the kept Markdown and the two site pages resolves (local check, 0 broken).
- CLAUDE.md still names `docs/CLAUDE_TOOLING_MIGRATION.md` (now a section of DEVELOPMENT.md); left for the owner to change.

## 2.0 assistant stories (ASSIST2) — 2026-12-02/03 — pushed in `a60ffb2`
- Branch `work/assistant-extras-2026-12-02`, worktree `F:/ALFRED_DEV/assistant-extras-1202`, on `origin/master` `5cfb84d`;
  HEAD after `9cee4f4`. Separate from the completion-sprint worktree (`work/completion-sprint-2026-11-19`); the two are
  not merged with each other.
- 13/35 accepted (23 assistant stories, ALFRED Link LINK2-001..005 and AI speed SPEED2-001..007, added 2026-12-03 from
  owner-approved plans relayed by the audit session; the owner-approved design
  relayed by the audit session; LINK2-001 built 2026-12-03 after the owner's OK to download Go and tsnet v1.106.3): 001, 002, 004, 005, 006, 007, 010, 011, 012, 013, 015, 016, 017. PARTIAL (built, synthetic tests pass,
  a live part missing): 003, 008 (Piper download waits for the owner), 009, 014 (installed-app voice needs 008), 018
  (WhatsApp: no real Meta account; public webhook address is an owner decision), 019 and 021 (Gmail and Drive are
  restricted Google scopes: verification or the owner's acceptance of the unverified-app warning), 020 (Microsoft has no
  revoke call for personal accounts), 022 (Web Push: home-network HTTPS with a local certificate built 2026-12-03, not tried on a real phone), 023 (WhatsApp export
  import: Ollama on this PC is broken so summaries were scripted). LINK2-001 PARTIAL: built and tested with stand-ins; Funnel itself waits for the owner's
  Tailscale sign-in (HTTPS and the Funnel attribute turned on in the Tailscale admin). LINK2-002 PARTIAL: passkey pairing, tokens, revoke and wipe built; tested with a simulated authenticator and Chrome's virtual authenticator, no real phone. LINK2-003 PARTIAL: installable phone page with briefing and statement drafts, Approve all behind a fresh passkey, privacy lines. LINK2-004 PARTIAL: phone files (choose, camera, share target) through an encrypted queue, chunked upload with SHA-256 receipt, Defender scan; statements become drafts. LINK2-005 PARTIAL: phone Web Push from the /m/ service worker, WhatsApp webhook at the edge path with the signature checked first. All five wait for the owner's Tailscale sign-in and a real phone. SPEED2-001..007 PARTIAL: built
  and tested with a fake Ollama; nothing measured on a real model because Ollama on this PC is not answering.
- Owner decisions 2026-12-03 (relayed by the audit session): notifications are Telegram plus Web Push; WhatsApp is chat
  only within the free 1,000 a month and sends no template or push; WhatsApp chat-export import added; reading incoming
  WhatsApp through Android notification access belongs to the 3.0 mobile app. 022 and 023 are new rows (21 to 23).
- Tests: the 63 Chrome tests that open Settings or Documents PASS at `9cee4f4`. Full backend (322 modules, 4 shards,
  3,576 tests) at `9cee4f4`: 2 failures, both from this work (two row buttons without a name saying which item; Web Push
  accepting text/html replies); fixed in the next commit and their suites (37 tests) and the two Chrome tests rerun PASS.
  Whole Chrome suite 2026-12-03 (before LINK2-001): 272/279 in 4 parallel shards; 6 of the 7 failures pass alone (load);
  `test_memory_evaluation_pending_pagehide...` also fails 1 in 3 on origin/master (existing flake).
- 2026-12-03, owner chose a local certificate for phones: `alfred_ai/services/local_tls.py` serves HTTPS on 8443 when
  home Wi-Fi access is on (own name-constrained root, encrypted keys, auto-renewed server certificate); Settings shows the
  download, phone steps and fingerprint. Also fixed: the service worker was read from the data folder in the installed app.
- 2026-12-03 (owner "also complete whats left"): briefing shows the next trip's saved forecast and permit reference (003);
  WhatsApp chat items can be saved as reminders after the person confirms (023). Both stay PARTIAL (Calendar reading;
  scripted local model and no real phone). Remaining 2.0 gaps need the owner, real accounts or real-world evidence.
- Open owner decisions: Google verification, WhatsApp
  webhook address, Piper download, Ollama repair, the push and merge of this branch and the completion sprint.

## 2.0 completion stories — 2026-12-02 (owner "continue and finish off whats left") — pushed in `a60ffb2`
- Branch `work/completion-sprint-2026-11-19`, worktree `F:/ALFRED_DEV/completion-sprint-1119`, on `origin/master` `5cfb84d`;
  HEAD `cab9b17` (17 commits ahead). Order taken: UI2-001..006, then FIN2-004, 005, 006, then FIN2-001, 002, 003, because
  the last three need migrations.
- ACCEPTED (9/12): UI2-001..006, FIN2-004 (debt strategies), FIN2-005 (foreclosure-fund planner), FIN2-006 (side-by-side
  scenarios). BLOCKED_APPROVAL (3/12), implemented and tested, waiting only for the owner's migration review:
  FIN2-001 (financial profile, `budgets 0005_declared_items`), FIN2-002 (loan contract terms, `loans 0018_loan_contract_terms`),
  FIN2-003 (credit cards, `loans 0019_credit_card_statements`). All three are expand-only with reverse guards; a synthetic
  rehearsal (`tests.test_loan_contract_terms.ContractTermsMigrationTests`) proves forward keeps every value and reverse refuses
  to drop recorded data. On approval: move the workflow `--reviewed-source` pin, flip the three rows to ACCEPTED, push.
- Fixed in passing: no recorded bank account now counts as unknown cash, not an empty emergency fund (planner, scenarios,
  profile); the tracker test helper now resets BLOCKED_APPROVAL rows; the loans 0017 rehearsal targets 0017 itself.
- 143 baseline unchanged at 115 COMPLETE_VERIFIED; 0/13 extensions. Still open outside these stories: 28 original IDs not
  verified (most need real documents, outcomes, a real sign-in or owner approval), TRAVEL-11/13 BLOCKED_EXTERNAL, TRAVEL-14
  deferred. Known failing tests also failing on master `5cfb84d`: the loan PDF upload test and two memory-evaluation
  Chrome tests; the vault catalog Chrome test is intermittent.

## ALFRED 3.0 prompt revision 3 — 2026-11-26
- Documentation only; not pushed. Branch `work/alfred3-prompt-2026-11-26`, worktree `F:/ALFRED_DEV/alfred3-prompt-1126`,
  on `origin/master` `2fab7b9`. Brings `ALFRED_3_0_PROMPT.md` and `ALFRED_3_0_RESEARCH.md` over from
  `work/alfred3-research-2026-11-18` (`6ff9720`, kept) and updates them for the 2026-11-19..26 owner decisions:
  offline-first retired, Gemini, the brain and fine-tune, sign-in and keys, Telegram, skills, A2A, analytics, Google
  sync, Amadeus, DigiLocker, and OpenJarvis ideas already adopted at `86f75ef`.
- 3.0 still waits for the 2.0 gates (owner 2026-11-18). No code; baseline and extension counts unchanged by this work.
- 2026-11-26/27 additions: DigiLocker Consumer only, with where each document lands (prompt §5.15); smart display,
  widgets, wake word, Home Assistant lights and plugs, and photo frame (prompt §5.17, phase 6c, scenarios 12–13;
  research §3c; open decisions 7–9 need the owner).
- 2026-12-02 revision 4: merged the owner's earlier Codex programme. Its 2.0 work is now twelve completion stories:
  UI2-001..006 and FIN2-001..006, in `ALFRED_2_0_REQUIREMENTS.md` (a third ledger, outside the 143 and the 13). The
  owner chose that these are accepted before 3.0 starts. 3.0 gains L3-DECIDE, L3-KNOW and L3-PUBLISH, making 65
  features, and scenarios 18–20. The owner kept the `AGENTS.md` auto-run rules and kept sensitive data on the PC even
  with consent. Counts unchanged by this work.

## Backup and Gemini (owner 2026-11-27, "Finish this too")
- OPENAI-02 live on d4f61fb: Gemini (your key) answered a public question with `gemini-3.5-flash-lite` (default; enforced by the modelVersion check); AI Studio free tier 15 RPM / 250K TPM / 500 RPD, 28-day peaks 13 / 12.03K / 84. COMPLETE_VERIFIED, 101/143.
- RUNTIME-08 / SYNC-09 wait on the owner: no backup key yet and R2 not connected (Settings > Backup key). R2 needs a Cloudflare R2 subscription checkout (free monthly allowance, then usage billing); the data folder is 3.37 GB (artifacts 2.98), and the nightly job keeps only as many archives as fit the free 10 GB. After the owner connects R2 and makes the key: Back up now, save the locked copy to R2, then restore into a new empty folder with scripts/cloud_backup.py download and scripts/release_recovery.py.
- Owner "keep under limit always": uploads now never take the bucket past 9 GiB (unfinished parts cleared, oldest nightly copies pruned first, newest verified kept, 60 tries a month); see RUNTIME-08. 113 backup/recovery tests PASS. Pushed 32d1ec6 with the owner's OK and restarted.
- Live R2: the owner connected bucket alfred-backup (Settings checked it with Cloudflare; a read-only listing from this PC answered) and made the backup key. "Save the locked copy to Cloudflare R2" failed with "Could not reach Cloudflare R2": R2 answers a PUT with Content-Type text/plain, which the R2 client refused (unexpected_content_type) though the object was stored. The same refusal would have failed every nightly part upload and memory sync; the fake wires never sent text/plain. Fixed locally (text/plain allowed; a test through the real HTTP checks fails without it); help text now says fewer than 7 are kept to stay inside the free 10 GB. 102 R2/sync/backup tests PASS. Pushed 1c39fa0 with the owner's OK and restarted; the locked copy then saved to R2.
- RUNTIME-08 and SYNC-09 COMPLETE_VERIFIED (103/143): first backup in R2 (129 MB, after one worker timeout), restored into F:/ALFRED_DEV/restore-drill-20261127 with every check passing; the owner's passphrase opened the R2 key copy in an empty folder and it matched this PC's key. The restored folder (a plain copy of the owner's data) was deleted with the owner's OK; the backup in R2 and the live data are untouched.
- Owner "also add indigo" / "Yes, add SerpApi" (2026-12-02): Google Flights via SerpApi added as the first flight source (IndiGo, Akasa, SpiceJet, Air India Express), Amadeus as fallback, 200 searches a month; tests pass. Live on 5cfb84d with the owner's key: BLR-BOM 16-18 Dec, all 9 fares equal Google Flights for 1 and 2 people (price covers everyone; label now says so) and IndiGo's site agrees; TRAVEL-12 COMPLETE_VERIFIED (115/143).
- Owner "check all" (2026-11-27): SYNC-02 (R2 adapter and full encrypted sync live with synthetic data, cleaned up), OPENAI-06 (live Gemini timeout and Google refusal both fell back to the local model, redacted log) and INV-05 (Yahoo closes equal Google Finance) COMPLETE_VERIFIED (113/143). OPENAI-05 needs a billed key (not approved). 2026-12-02: TRAVEL-09 COMPLETE_VERIFIED (114/143; after Recheck Trip the three road detours matched Google Maps within its km rounding). TRAVEL-12: Amadeus live fare INR 20,244 vs Google Flights INR 20,252 for the same Air India flight; stays BLOCKED_EXTERNAL for the missing low-cost airlines unless the owner accepts Air India-only. TEST chats 29 (Mysuru) and 31 (Delhi) deleted on the owner's OK ("Yes, both"; 204, then 404).
- Owner "Yes, accept them": LOAN-07, INV-06, TRAVEL-04, CAREER-04 and TRAVEL-18 COMPLETE_VERIFIED (110/143) from the live checks below; TRAVEL-18 also got a live Google tile (200 PNG) today.
- SYNC-11 COMPLETE_VERIFIED (104/143) from the live backup and restore. SYNC-10 no longer blocked: R2 live, $0 plan with the free-limit guard, the token refused ListBuckets (bucket-only); COMPLETE_VERIFIED (105/143): Cloudflare lists only the "alfred-backup only" token (bucket alfred-backup, Object Read & Write); the all-buckets token is deleted; a live backup with the new key uploaded and read back (2 archives kept). Memory sync to R2 stays off.

## Owner checks 2026-11-27 ("complete these", "check with dummy") — local, not pushed
- Live in the owner's app on c78677a (TEST records): FIN-15, FIN-06, DOC-09, AI-10, AI-18, CAREER-07 and TRAVEL-20 passed and are COMPLETE_VERIFIED by the owner's delegation; INV-07 too (owner: "changing their status is your call"). INV-05 stays: its Yahoo stock half was not checked. 0/13 extensions.
- Failed live and fixed locally (f7fd53f): AI-17 "update TEST chat goal saved to 10000" (the word "goal" ate the name); INV-04's pick card called volatility "risk". Pushed 1ea2d05 with the owner's OK (preflight PASS) and restarted the owner's app; both rechecked live and PASS, so AI-17 and INV-04 are COMPLETE_VERIFIED too: 100/143. CI for 1ea2d05 not yet read.
- Dummy checks (synthetic, isolated runtime; statuses unchanged): LOAN-08 72/72 fields over 8 lender layouts, INV-02 8/8 holdings over 7 broker layouts, DOC-07 13/13 on a 40-page policy, AI-14/15 a shuffled-cost model had passed every gate, FIN-07 and BIKE-03 walk-forward error about the same as or slightly better than "same as last time". Fixes: 6f97ee3 (PDF text layer vs OCR, soft-hyphen dash, broker detection and fallback), bb89629 (excerpt overlap tail), f8ca424 (models must beat the training average by 5%).
- Tests: 63 extraction/loan, 416 document/statement, 42 investment, 74 knowledge/corpus, 85 ML PASS. Not run: the full backend and browser suites.
- Owner "Yes, delete them": expense 5201, savings goals 3 and 4 and investment 4 deleted through the app's API (204, then 404). Career job analysis 6 (Okta posting) stays: Career has no per-item delete, only the whole-account wipe. Owner "Yes, add it": Career > Opportunity now has "Delete this opportunity" (confirm first; `DELETE /api/career/job-analyses/<id>/`, owner-only, CSRF-checked; the match, notes, outcome and application history go with it); tests.test_career_adaptive_intelligence 1 new, 279 Career/UI tests PASS. Pushed d4f61fb with the owner's OK after preflight PASS and restarted; live, the button asked first, removed the TEST Okta job analysis 6 (its URLs now 404) and reloaded the list. All TEST records are gone.

## Travel government sources — 2026-11-25/26
- Research and plan: `docs/TRAVEL_INTELLIGENCE_RESEARCH.md`, `TRAVEL_API_ACCESS_MATRIX.md`, `TRAVEL_DATA_LICENSING.md`, `TRAVEL_IMPLEMENTATION_ROADMAP.md` (P0–P7), `TRAVEL_ACCEPTANCE_CRITERIA.md`. Owner approved P0, P1, P3 and P4 (2026-11-25) and chose Google tolls for P3 (2026-11-26).
- Built, implemented not accepted: P0 provider doc fixes; P1 NDMA SACHET official alerts in a trip's next steps (`tests.test_travel_sachet`); P3 Google FASTag toll estimates on car routes and in the car budget (`tests.test_travel_tolls`; Enterprise billing; plazas, road safety and monuments not built); P4 Aranya Vihaara treks and a Ladakh LAHDC reference.
- Tests: affected Travel suites 195 and 100 PASS. Not checked: a live Google toll answer for India, the new steps in Chrome, the full backend suite. Tracker unchanged (85/143, 0/13).

## Older checkpoints

Earlier sections are in [EXECUTION_STATE.md at 5cfb84d](https://github.com/sourabh48/alfred_ai/blob/5cfb84d5f77d68ed1988fc01281c3304501d988a/docs/EXECUTION_STATE.md).
