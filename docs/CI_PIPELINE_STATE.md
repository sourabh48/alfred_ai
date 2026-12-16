# Development CI and integration pipeline

## Travel tracker — 2026-12-16 night, COMMITTED_PUSHED → CI_PENDING (master `a04ec85f` → `a0b7a836`)

Docs only (PROJECT_STATUS, EXECUTION_STATE, CI_PIPELINE_STATE): TRAVEL-01/05/06/21/22 accepted, TRAVEL-16/17 kept pending.
Pushed with the owner's OK ("Yes, push"), fast-forward, 2 commits, while run #320 on `a04ec85f` was still in progress.

## AI-06/07 fixes — 2026-12-16 evening, COMMITTED_PUSHED → CI_PENDING (master `0b478518` → `a04ec85f`)

`d73ba530` (a line citing a correction must use its figures; a question about your own fact with nothing saved says so),
rechecked in the isolated app with the engine; tracker: AI-06/07 accepted. No migrations. Local: 554 AI, memory and chat
backend tests OK (15 Chrome-only skips). Pushed with the owner's OK ("Yes, push"), fast-forward, 4 commits.

## AI rows and two chat fixes — 2026-12-16, CI_PASSED (master `f6da3f6b` → `0b478518`, run #319)

`5010fdc8` (an answer line citing a memory it was not given is dropped), `57586f01` (a 429 leaves no partial card; new
Chrome test with a measured duration in `tests/browser_durations.json`), tracker updates. No migrations. Receipts in
EXECUTION_STATE. Pushed with the owner's OK ("Yes, push"), fast-forward, 4 commits; CI #319 on `0b478518`: success, all
jobs; the #318 shard-1 failure did not repeat (per-test logs not read: they need a GitHub sign-in).

## Upload fixes and tracker — 2026-12-13 evening, CI_FAILED (master `48ba6c48` → `f6da3f6b`, run #318)

CI #318 (49131029387): only backend shard 1 (job 151133922182) failed, and the native-windows gate with it; its test step ran 14.5 min and
exited 1; shard 0 took the same time, so not the 40-min timeout. Logs, artifacts and job annotations beyond "exit code 1"
need a GitHub sign-in. Locally the same 84 shard-1 modules ran 886 tests, OK, no skips (the gate also fails a shard on
any skip). Cause not identified; recovery: read the shard-1 log signed in, or see whether the next push's run repeats it.

Pushed with the owner's OK ("Yes, push"), fast-forward, 5 commits: Career CV upload and recruiter-match attachment refuse file
types the page would not offer (`4f93b00b`, `169052dd`), the tracker corrections and acceptances, pipeline notes. No migrations.
Local: Career + upload backend suites 320 OK.

## Score sprint day 2 — 2026-12-13, CI_PASSED (master `9a80bd82` → `48ba6c48`, run #317)

Branch `work/sprint-2026-12-10` on top of master `d3d3d92`: in-app acceptance fixes (loans, statements, documents, chat,
answer guard, family, Career CV reading) and the CI fix for #315 (`03b39eb1`: the socket-refusal Chrome test asserted
port 11434 after the class moved the engine to port 9). No migrations. Local receipts in EXECUTION_STATE. Master moved
to `9a80bd82` meanwhile (another session: 4B nightly training, instant date answers, Decimal re-check of written sums);
merged into the branch without conflicts (`c44cc19b`); on the merged head the AI/chat/training backend suites 285 OK
(24 Chrome-only skips) and the chat/assistant Chrome tests 16/16 OK. Pushed with
the owner's OK ("Yes, push"), fast-forward `9a80bd82` → `48ba6c48`; CI #317 (49089185693) on `48ba6c48`: Success, 23 min 52 s, all 11 jobs (5 Windows backend shards, 3 Chrome shards, linux-secure and both gates), 10 artifacts; per-test skip counts not read (logs need GitHub sign-in). #316 on `9a80bd82` failed, as expected without the port fix.

## Push of `d3d3d92` (score sprint) — 2026-12-12, CI_FAILED (#315: Chrome shard 1 only)

Branch `work/sprint-2026-12-10`, 18 commits ahead of master `ec6a5ed` (fast-forward; includes the merged
`work/finish-2-0-2026-12-04` keeper and nightly-training commits). No migrations; `manage.py check` and
`makemigrations --check` clean. Product changes: WhatsApp export shared from the phone, phone upload lock, fine-tune
uses ALFRED's engine, Spending behaviour totals in Decimal, chat outage card, loan PDF lender label. CI changes: the
backend job prints failing tests; held-request Chrome tests keep one request at a time on the shared test database (the
flaky model-comparison test went from 3 fails in 5 to 13 of 13); travel Chrome waits retry a stale card. Local
receipts: 378 backend tests for the changed files PASS at the head; acceptance backend 1017 PASS at `b463852`;
acceptance Chrome 32/32 after the travel wait fix. A first push was refused by the session's permission check; pushed
with the owner's OK ("Yes, push"): master `ec6a5ed` → `d3d3d92`, fast-forward. CI #315: every backend shard, linux-secure and Chrome shards 0 and 2 passed; Chrome shard 1 failed ("Run Selenium browser regressions", exit 1). The failing test is not read yet (logs need GitHub sign-in in the pane). Recovery: run shard 1 locally at `d3d3d92` with the CI shard plan; fix in a CI-fix commit; the 2026-12-13 local commits (11, not pushed) ride with it only with the owner's OK. #314's family/travel Chrome timeouts: root cause still UNKNOWN (untested idea:
the family test reads the database while Settings requests run; the test passes 3 of 3 locally).

## Push of `ec6a5ed` — 2026-12-10

Pushed with the owner's OK ("Yes, push"): master `9e60dce` → `ec6a5ed` (fast-forward, 2 commits: the step-checked Career
profile Chrome test and the state notes; no migrations, no product code). Local: that test 4 of 4 under CI conditions.
CI on `ec6a5ed`: CI_FAILED, run #314 (48533359826, 24 min 20 s). Chrome shard 0 (95 tests, 1078 s): two Selenium
timeouts, in `test_family_financial_sharing_requires_owner_opt_in_and_can_be_revoked` (line 7033, net worth 0 after the
revoke) and `test_travel_estimated_order_preview_requires_confirmation_and_keeps_saved_trip` (line 8050, planner stops);
the Career test passed. Backend shard 1 failed (`validate` reports only "backend"; the failing test is in the
native-windows-proof-1 artifact, not read). Local at `ec6a5ed` under CI conditions: both Chrome tests 3 of 3 PASS;
backend shard 1 (87 files, 917 tests) PASS apart from one test that expects the default model port while the local run
set it to 9. Three runs failed shard 0 in different tests (#312 Chrome did not start, #313 Career, #314 family and
travel), none reproduced locally: treated as unexplained CI timing, root cause UNKNOWN; no test loosened.

## Push of `9e60dce` — 2026-12-10

Pushed with the owner's OK ("Yes, push"): master `94e9a88` → `9e60dce` (fast-forward, 5 commits: audit V1/V2 Spending
money-out and statement account suggestion, the EMIs-left answer reading the Loans table rows, LOAN-03 review buttons
and review-aware cache keys on Loans, and two state notes; 15 files, no migrations, no browser test added). Local: 63
loan tests, 641 wider backend tests (7 skipped) and Chrome shard 0 (95 tests, no engine) PASS. CI on `9e60dce`:
CI_FAILED, run #313 (48521594638, 25 min 8 s): 10 of 11 jobs passed; Chrome shard 0 failed in `test_career_tools_profile_companies_and_retro_need_the_owners_ok` (line 6256, saved profile facts 0 != 1), a Career test this push did not touch. The `94e9a88` shard-0 failure (log read after the owner signed in again) was different: Chrome did not start in `test_document_review_browser` setUpClass (driver ReadTimeoutError, 120 s). Locally under CI conditions the Career test passes 4 of 4 and the whole shard 95 of 95, so the root cause is UNKNOWN (CI is about 30% slower). Recovery: the test now also waits for the ticked box and checks "Kept (1)" before reading the database, so a repeat names the failing step; nothing was loosened.

## Push of `94e9a88` — 2026-12-10

Pushed with the owner's OK ("Yes, push"): master `aa7dec6` → `94e9a88` (fast-forward; the instant "EMIs left" answer,
its tests and the state notes; no migrations, no browser test added). Local: 10 instant-answer and 99 related tests
PASS. CI on `94e9a88`: CI_FAILED, run #312 (48498227457, 30 min 28 s). 10 of 11 jobs passed (four native Windows
backend parts, native Windows, both Linux jobs, Chrome shards 1 and 2); Chrome shard 0 failed ("Process completed with exit
code 1", the aggregate `selenium` failed with it). The log needs a GitHub sign-in, which the browser pane lost in the
power outage, so the failing test is UNKNOWN. Local reproduction under CI conditions (no engine, `ALFRED_OLLAMA_PORT=9`,
synthetic data) on `5f2c3e50`, which contains `94e9a88`: shard 0, 95 tests, PASS in 925 s. Not reproduced; a CI-only
flake is likely but not proven. Recovery: the next push reruns CI; read the shard-0 log if it fails again.

## CI on master `d51363d` — 2026-12-10

Browser Regression run 48432174066 (#310, 25 min): CI_FAILED on Chrome shard 1 only (96 run, 1 error); Chrome shards
0 and 2, the native Windows shards and Linux PASS, so the phone sign-in fix and the "Nearly paid" test passed on CI.
The error was the new calendar-answer test, waiting for "Ollama available": CI has no model engine ("Ollama
unavailable"), and the test, unlike the chat test it copied, did not fake the model; it passed here only because this
PC's engine was running. Reproduced with the engine address pointed at an unused port (old test fails). Fix (test
only): fake the model, as that chat test does, with one that fails the test if asked, so the calendar answer is shown
to need no model; then PASS 2/2 with no engine. Pushed with the owner's OK ("Yes, push"): master `d51363d` →
`aa7dec6` (fast-forward; the test and this note). CI on `aa7dec6`: CI_PASSED — Browser Regression run 48436752485
(#311, 31 min): all 11 jobs green, none skipped (Chrome shards 0-2, native Windows shards 0-3 and native, Linux secure
failure, and the three summary jobs). The owner's app checkout was fast-forwarded `4b89e52` → `aa7dec6` (no
migrations; the local `materialized_cache.py` change kept) and restarted; the engine on 11434 is ALFRED's own. CI green
is not product acceptance: the sprint's stories keep their ledger states.

## CI on master `14c4924` — 2026-12-10

Browser Regression run 48427809125 (#309, 24 min): CI_FAILED on all three Chrome shards before any test ran: "Missing
or invalid measured duration" — the two new Chrome tests in `c32638a` (Nearly paid, calendar answer) had no entry in
`tests/browser_durations.json`, which every browser test needs for the shard plan. Native Windows shards and Linux
PASS. Fix: both tests' measured times added (9.768 s and 11.236 s, each run alone on this PC); 286 durations for the 286
collected tests; all three shard plans collect locally; 21 shard-plan and runner tests PASS. The full Chrome suite on
these changes has still not run anywhere; the next CI run is its first. Pushed with the owner's OK ("Yes, push"):
master `14c4924` → `d51363d` (fast-forward; only the duration file and this note). CI on `d51363d`: CI_PENDING.

## CI on master `e1d489b` — 2026-12-10

Browser Regression run 48416353005 (#308, 26 min): CI_FAILED on Chrome shard 2 only ("Process completed with exit
code 1"); the five native Windows shards, the native job and Linux PASS. The log needs a GitHub sign-in. Chrome shard 2
of `e1d489b` run locally in CI's order (detached checkout `F:\ALFRED_DEV\ci-e1d489b`): 95 tests, 93 PASS and the two
Travel calendar tests skipped only because the checkout lacked the untracked `artifacts/tools/ical`; with it copied in
both PASS. So the failure did not reproduce. Shard 2 also failed once on `4b89e52` (a bank-date test timing out) and
passed on re-run. The owner signed in and the log was read: the one error was
`test_provider_only_sign_in_page_and_phone_code_approved_on_the_pc`, timing out at its last step waiting for the phone
code on `/phone/` (95 run, 1 error). Cause (reasoned from the code, not reproduced): sessions are saved on every request
(`SESSION_SAVE_EVERY_REQUEST`), and the test cleared the browser's cookies while Settings still had requests in flight;
one finishing late re-sent the session cookie, so `/phone/` redirected a signed-in browser to Home. Fix (test only, same
checks): open a same-site page with no scripts before clearing the cookies. The test then PASS 3/3 locally. The owner's
app stays on `4b89e52` until master is green. Pushed with the owner's OK ("Yes, push", 2026-12-10): master
`e1d489b` → `14c4924` (fast-forward; `c32638a` sprint follow-ups, `420c3ae` state, `14c4924` this CI fix; no
migrations, no workflow change). Local evidence before the push: the related backend (315 + 229 + 209 + 18) and Chrome
tests, not the full backend list. CI on `14c4924`: CI_PENDING.

## CI fix on `work/sprint-2026-12-10` — 2026-12-10

CI on `109fe21` (Browser Regression run 48353785558, 30 min): CI_FAILED on Chrome shard 1 only; the Windows backend
shards, native, Linux and Chrome shards 0 and 2 PASS. The log needs a GitHub sign-in, so shard 1 was run locally on
`109fe21` (95 tests, CI's order): 1 error, `test_loan_upload_review_correction_confirmation_and_reopen`, a timeout
waiting for the uploaded loan PDF to be saved. Cause: the short synthetic text PDF scores under the extraction
confidence bar, so the parser also runs OCR (30-50 s on a busy machine), and the test waited only the generic 20 s while
the parser is allowed `ALFRED_UPLOAD_PARSER_SECONDS` (90 s); the file's other upload tests already wait that limit plus
10 s. Fix `05de0fe`: the same wait. The test then PASS alone on the branch. Not shown: that CI's shard 1 failed on this
same test (log not read). Push needs the owner's OK.

## AI speed stories on `work/finish-2-0-2026-12-04` — 2026-12-09

`a64aeb0` on master `8430b84` (fast-forward): a job's model call gives way to a chat (SPEED2-006), ledger lane, Decide
for receipt categories with the chat's num_ctx (SPEED2-005), keeper warm log (SPEED2-007). Local evidence: CI's full
backend list in four shards, 3,714 tests PASS (920/909/970/915); the lane, Decide and receipt tests again after the last
edit, 17 PASS. No migrations, no workflow change. Pushed with the owner's OK ("Yes, push"). CI green is not product
acceptance.

CI on `4b89e52` (Browser Regression run 48278090867, 26 min): CI_FAILED on Chrome shard 2 only:
`test_bank_transaction_date_questions_use_current_reviewed_sources` timed out waiting for the reloaded page to select
the statement (line 3823, the second pass after confirming the evidence). All four Windows backend shards, the native
job, Linux and Pages PASS. The same commit's Chrome shard 2 locally (CI's order, 95 tests): PASS, including that test.
That page runs at the chat level with its models faked, so the lane change does not reach it. Recovery: re-run the
failed job on GitHub (needs the owner's sign-in); a repeat failure is investigated, not waived.
Re-run (attempt 2, started 2026-12-09 20:55 after the owner signed in): Chrome shard 2 PASS; run 48278090867 SUCCESS
on all jobs: CI_PASSED on `4b89e52`. The owner's checkout fast-forwarded to `4b89e52` (no migrations,
`materialized_cache.py` kept); the app was not running and was started (`/health/` 200).

## Reader unload and action-card date fix on `work/finish-2-0-2026-12-04` — 2026-12-04

CI on `eef7a73` (run 47236108207): CI_FAILED on Windows backend shard 0 only; all 3 Chrome shards (the drag fix), the
other backend shards, native and Linux PASS. Cause: `test_add_250_lunch_is_a_draft_until_approved_then_saved_once`
expected 3 Dec, the day it was written: its clock patch targeted a `date` the API never reads (the API passes its own
`timezone.localdate()`), so it failed once the real day moved on. The test now pins the API's clock; the other cards
(weekend from a Thursday) stay pinned too. Backend shard 0 locally (CI's 84 modules): 917 run, only that failure;
after the fix action cards and assistant actions: 29 PASS. With it: `34fb77f` (the keeper unloads a separate Travel
reader while the chat model is loaded; owner PC 17 vs 47 tokens/s; 25 keeper tests PASS). No migrations. Push needs
the owner's OK. CI green is not product acceptance.

## Shard 0 drag fix on `work/finish-2-0-2026-12-04` — 2026-12-04

CI on `d56e44a` failed Chrome shard 0 again on the same travel editor drag test, so it got a real fix. Cause: the
combined travel export test set a 390 px device-metrics override and an `https://*` block on the shared Chrome and never
cleared them, so the next test dragged in a phone layout. Here the export test had skipped (calendar test parser absent),
which hid it; with the parser it reproduced 1 of 1, and the two tests now clear both in a cleanup (the editor test is
unchanged). Export, D1 and editor in CI order: 3 PASS. Full Chrome shard 0 locally (CI plan, 3 shards): 94 of 94 PASS,
0 skipped. Owner's OK ("Yes, push after the fix"): push `df4a4dd`, `a41ba69`, `efe1470`, `0551c6c`, `488dc9a` and this
note; base rechecked equal to `origin/master` `d56e44a`; no migrations. CI pending on the pushed SHA. CI green is not
product acceptance.

## Model keeper fix on `work/finish-2-0-2026-12-04` — 2026-12-04

CI on `7ddce9b` (run 47210045196): CI_PASSED, all 11 jobs; `78a9f56` ("Set up this phone") then pushed with the owner's
OK ("Yes, after CI"). CI on `78a9f56` (run 47215343412): CI_FAILED on Chrome shard 0 only (10 of 11 jobs PASS):
`test_travel_editor_desktop_pointer_keyboard_undo_save_and_reopen` timed out waiting for a pointer drag to move an item
(shard took 1338 s). The push touched no travel code; the test passed 3 of 3 here, twice right after the new phone test.
Treated as a load flake to watch, not waived: if it fails again on the next SHA it gets a real fix.

Owner's OK ("Yes, push it", after the speed test): push `8c89d18` (LINK2-005 live push ledger) and `8919049` (the model
keeper warms with the num_ctx real calls use and loads a missing reader only on an idle card; seen in the owner's engine
log as "runner options changed" reloads of qwen3.5:9b, 15-25 s each). No migrations. Tests: Ollama keeper, brain
fine-tune, AI speed: 23 PASS. CI green is not product acceptance.

## Web push reply type on `work/finish-2-0-2026-12-04` — 2026-12-04

CI on `18717ef` (Browser Regression run 47198286436): CI_FAILED on Chrome shard 2 only (all 5 Windows backend shards, the native shard, Chrome shards 0-1, Linux and Pages PASS). `test_link2_phone_chat_...` found localStorage.length 2, not 0: settings that earlier tests in the reshuffled shard leave on the same live-server origin (the new DOC-07 duration moved tests between shards). The test now clears that origin's localStorage before pairing; it and the DOC-07 Chrome test pass together locally. The cause was not reproduced locally with CI's exact shard. Push needs the owner's OK.

Owner's OK ("Yes, after CI"): push `18717ef..` once CI on `18717ef` passes. After the certifi fix went live, a real test
push from the owner's app reached the push service but was refused locally with `unexpected_content_type`; web push now
judges only the status (reply body never read, still size-capped; the Accept header becomes */* for such calls). Tests:
public HTTP (new status-only test), web push, career/travel HTTP, mobile devices: 64 PASS. Real delivery to the owner's
phone to be checked after the restart. CI green is not product acceptance.

## Finish-2.0 pass on `work/finish-2-0-2026-12-04` — 2026-12-04

COMMITTED_PUSHED 2026-12-04 with the owner's OK ("Yes, after the run"): fast-forwards master from `cfc5a1b` (13 commits,
no migrations, base rechecked equal to `origin/master` before the push). Scope: AI-12 bike-service source, ASSIST2-023
spend from a chat, LINK2-003 standing rule, DOC-07 longer scans (background local OCR), outbound HTTPS trusting certifi's
roots (Apple push), LINK2-001..006 live evidence (the owner's Tailscale sign-in, HTTPS and Funnel on), ledger/state.
Full serial BACKEND run (3699 tests, 15 skipped) started before the DOC-07 edits: 1 failure and 2 errors, all from work
done during the run (tracker views edited mid-run; a chat-stream heartbeat under load; an ALFRED Link stand-in whose
Windows venv launcher child kept its log open); rerun green twice, and the two tests made load-independent. Affected
modules rerun after each later change (document corpus/knowledge, upload limits, mobile devices, public HTTP, web push,
ALFRED Link, project execution, env examples): all PASS; the changed Chrome test passes singly (axe both themes). CI
pending on the pushed SHA. CI green is not product acceptance.

## APP2 phone stories on `work/app2-2026-12-03` — 2026-12-03

COMMITTED_PUSHED 2026-12-04 with the owner's OK ("Yes, push"): fast-forwards master `d93f0cb..cfc5a1b` (14 commits,
no migrations, base rechecked equal to `origin/master` before the push; containment confirmed). CI_PASSED on
`cfc5a1b`: Browser Regression run 47175401200, all 11 jobs, and Pages build green. The owner's checkout
fast-forwarded to `cfc5a1b` with `materialized_cache.py` kept and the app restarted (no migrations), `/health/` ok. Worktree `F:/ALFRED_DEV/whatsapp-descope-1203`, branch `work/app2-2026-12-03` (kept), for APP2-001..015. Full serial BACKEND run
(3695 tests, 15 skipped): 1 failure and 1 error, both bookkeeping (stale EXECUTION_QUEUE view; two new Chrome tests
without duration entries), fixed and their tests green (24 tests). New Chrome tests run singly at 390 px in both
themes with axe and contrast; the full Chrome suite was not run locally. Every APP2 row stays UNACCEPTED or PARTIAL:
real-phone checks wait for the owner's Tailscale sign-in. CI green is not product acceptance.

## `d93f0cb` — 2026-12-03

COMMITTED_PUSHED with the owner's OK ("Yes, push"): fast-forwards master `11feb3a..d93f0cb` (the guide wording and the
7-key count). CI_PASSED: Browser Regression run 47097386670 (31 min, all jobs) and Pages build green on `d93f0cb`. The
owner's checkout fast-forwarded to `d93f0cb` with `materialized_cache.py` kept; no restart (docs and tests only).
CI green is not product acceptance.

## `11feb3a` — 2026-12-03

COMMITTED_PUSHED with the owner's OK. CI_FAILED (run 47085655424, 32 min): backend shard 2 now passes; shard 3 failed on
the guide test (the Windows guide said `ollama.exe pull`, the test looks for `ollama pull <model>`) and Chrome shard 0 on
the online-services check (Settings now lists 7 own keys, not 10, after the WhatsApp keys were removed). Both reproduced
locally with CI's commands and fixed (the guide wording; the expected count); both tests green. Push needs the owner's OK.

## Backend shard 2 on `e1f8c6f` — 2026-12-03

CI_FAILED cause found by running CI's own preflight and shard 2 locally (927 tests, 1 failure): the real Defender scan
test. CI's sandbox has no `SystemDrive`, so `MpCmdRun` cannot start and exits 2, which the scan read as a threat. Fix
(local, not pushed): the scan passes `SystemDrive`, and a scanner that could not start is unscanned, not a threat; 19
phone tests green. Pushing it needs the owner's OK.

## ALFRED Link L2-L5, FIN2 cards and DOCS-CLEAN — 2026-12-03

COMMITTED_PUSHED with the owner's OK (2026-12-03): `work/assistant-extras-2026-12-02` fast-forwards master from `5cfb84d`
(48 commits plus the pin commit). New migrations budgets 0005, loans 0018 and 0019 are additive; the workflow
`--reviewed-source` pin moves to `851b2f1`, which holds them. Local evidence: full BACKEND list green before DOCS-CLEAN;
178 targeted tests green after it; targeted Chrome tests green; the full Chrome suite was not run locally. CI_PENDING
until the Browser Regression run for the pushed SHA finishes. The owner's runtime is not migrated or restarted.

CI_FAILED on `a60ffb2` (run 47052154953); Pages deployed. `linux-secure-failure`: Home opened the private vault for chat
reminders and Linux refuses it, so sign-in never reached the dashboard (reproduced locally with the vault refusing; fixed:
Home says the reminders could not be read). Backend shard 2: the whole shard (927 tests) passes locally; the job log needs
a GitHub sign-in, so the cause is not confirmed. The likeliest is the new real Defender scan test on a runner whose
Defender service is off; it now runs only where Defender is running. Chrome shard 2 rerun locally (94 tests): one
failure, the ASSIST2-023 WhatsApp contrast check, which read colours before the theme switch finished (reduced motion
keeps 0.01 ms transitions; failed 3 of 4 alone). It and five other ASSIST2 theme checks now wait until no CSS transition
runs; 6 of 6 alone and the six together pass. The checks themselves are unchanged.

COMMITTED_PUSHED with the owner's OK ("Yes, push", 2026-12-03): the two CI-fix commits `ecb2d2f` and `e1f8c6f`
fast-forward master `a60ffb2..e1f8c6f`; preflight PASS on `e1f8c6f` with baseline `a60ffb2`; backend shard 2 (927) and
the changed Chrome tests pass locally. CI_PENDING: Browser Regression run 47074184230.

## Ask ALFRED decides public or private — 2026-11-25/26

`9fca200` run 45699164397: backend shard 2 CI_FAILED on `test_usage_analytics`
`test_pages_are_counted_by_route_name_and_the_batch_carries_no_person`, its second failure (also `b0ddef0`). Cause found in
the test: it searched the sent JSON for the account ID followed by a quote, which a random uuid4 or timestamp ending in the
same digit also matches (about 1 run in 16). Fixed locally to compare whole values; the check is not weakened.

CI_PASSED on `d2e3fd7` (tick removed, mixed-question lookup) and on `f650fcb` (Gemini answers kept in the local chat;
stand-alone public questions in a chat go to Gemini): Browser Regression all jobs success, each for its own SHA only.
`b0ddef0` (Travel session push) CI_FAILED: backend shard 2 had one failure, `test_usage_analytics`
`test_pages_are_counted_by_route_name_and_the_batch_carries_no_person`, which passed on the next head. `87a2450` (badge fix
`d7048f8` merged with that Travel work) attempt 1 CI_FAILED: Selenium shard 0 had one error,
`test_private_trip_photo_exif_review_and_gallery` (`#plannerMedia img` not shown before the wait ended); the test passed
locally 2 of 2 on synthetic data. The owner approved re-running the failed jobs: attempt 2 of run 45682087433 passed all 11
jobs, so CI_PASSED on `87a2450`. Both single failures look intermittent; neither is waived and neither cause is known.

`dc4cb23` (tracker documents only; code identical to `87a2450`) CI_FAILED (run 45693442146): backend shard 0 failed
`test_document_corpus` `test_general_pdf_uses_its_text_layer_and_scans_are_read_by_local_ocr`, and backend shard 3 had
two errors in `test_windows_setup` `test_retained_database_and_key_are_never_replaced` (60 s, the timing error seen on
`b2d98dd`). CI keeps no traceback for them; both pass locally 2 of 2 on synthetic data, and both shards ran over 12
minutes. Not waived; cause unknown; the next push reruns them.

## OpenJarvis ideas, Telegram and agent links — 2026-11-25

CI_FAILED on `917eccb` (Browser Regression 45592092610): the four backend shards failed in preflight with
`source_privacy_findings`, because the source scan's token pattern matched the line naming the Telegram bot setting
(a setting name, not a token); `native-windows` failed with them. `selenium-shards (0)` also failed; the job log needs a
GitHub sign-in, and the same 81-test shard ran OK locally on synthetic data, so its cause is unknown. Fix: `955f079`
renames the constant and `e97bfe7` records the old line (exact path and match hash) as a reviewed non-secret for history
scans; the scanner is unchanged. Preflight PASS locally on `e97bfe7` against baseline `917eccb`; release validation
tests 30 PASS; Telegram and agent link tests PASS. Pushed with the owner's OK with `9384d99`, `7c7aa39` and `466194f`.
CI_PENDING on the new head until its run finishes; CI_PENDING is not acceptance.

CI_FAILED on `24b6169` (Browser Regression 45598213992): preflight, every Selenium shard and backend shards 0, 1 and 3
passed; backend shard 2 failed and `native-windows` with it. The same 72-file shard run locally: 839 tests, 1 failure,
`test_data_sources` page-read policy, which flagged the usage-analytics middleware for checking ALFRED's own `text/html`
reply type (it fetches no website). Fixed in `4b24596` with a named exemption beside the existing one. Also `3e02001`:
the Telegram listener asked for 15-second reads while the web helper stops reading after 5 seconds, so every read timed
out in the owner's app; it now waits 4 seconds (live check with the owner's bot: a 4-second read returns). Pushed with the owner's
OK. CI_PASSED on `07c06ef` (Browser Regression 45606139279: all 11 jobs success); applies to `07c06ef` only.

CI_FAILED on `b2d98dd` (Browser Regression 45623692483, the UI round `1bc4094` + `b2d98dd`): the native mobile WCAG
audit found `scrollable-region-focusable` on `#documentDiagnosticsList` at 390 px, light and dark; backend shard 1 had
one error, `test_windows_setup` retained-database test, at its 30-second subprocess limit twice; Selenium shard 0 had one
error, `test_travel_d1`, the reminder checkbox not interactable. Fix: scrolling `.stack-scroll` lists get `tabindex=0`
like `.table-responsive` (documents page at 390 px: axe 0 violations, all seven lists focusable). The setup and Travel
tests touch no changed code and pass locally (3 tests OK); recorded as CI timing failures, not waived.

## Partial-ID completion, Gemini and backup key — 2026-11-19

CI_PENDING on `84a2afd` (Browser Regression 44538439074 and pages build and deployment 44538436196 started 13:56 UTC), pushed as a fast-forward from `5766899` with the owner's OK ("Yes, push") after the local gates passed on `84a2afd`: backend 3,233 PASS in 4 shards and full Chrome 243 PASS, 0 skipped. 22 commits from `work/completion-sprint-2026-11-19`: sign-in fixes, per-person keys, Career email through each person's Gmail or Outlook, phone QR code, OpenAI removed for Gemini, backup key with Google + passphrase, multi-stop Google road legs, value alerts, fund-category risk, goal projection, recruiter email intake, tracker and walkthrough rows 11-19. The first gate run on `6031134` failed one backend duration-manifest test and two Chrome Career send tests (still importing the removed shared mailbox); fixed in `6031134` and `84a2afd`. The docs delta publishes to Pages. The owner's running app (`F:\ALFRED\alfred_ai`, master `0dbc4c3`) is not updated; that needs its own OK. CI_PENDING is not acceptance.

## Sign-in, built-in keys and UI polish — 2026-11-19

CI_PASSED on `5766899` (Browser Regression 44472348277 success, Pages 44472347012 success; applies to `5766899` only), pushed
with the owner's OK after the local gates passed. LOCAL_TESTING after it: Local, not pushed, after it: `3c784cd` light-theme sign-in contrast, `9db3a82` the home address shows every provider and refuses passwords, `c198cc5` and `b8b7f39` a Microsoft Secret ID (GUID) is named on the sign-in page, `453d201` keys per person (owner decision 2026-11-19: paid and limited services take each person's own key, encrypted per person; free keys built in and no longer listed in Settings), and the Career email change below. Full backend and Chrome gates run on the
final local commit before asking for the next push. Was LOCAL_TESTING. Same branch after `397b5e2`: `a8400ae` built-in keys and rule change, `81eca4e` provider-only sign-in and phone
code, `a54e0b0` Font Awesome UI, memory card moved, OpenAI key with the other keys, sessions without countdown or expiry.
Backend on `81eca4e`: 3,217 PASS in 4 shards. Then `fa4a978` Ask ALFRED chat and automatic public lookup, `d7542bd`
navigation names; backend on `fa4a978`: 3,215 PASS, and 55 tests rerun alone on `d7542bd` PASS; full Chrome gate on `d7542bd`: 240 PASS, 0 skipped. Final gates run on the last
local commit before asking. Not pushed; push needs
the owner's OK for that push. The docs delta publishes to Pages.

CI_PASSED on `397b5e2` (Browser Regression 44427069114 success; pages build and deployment 44427068050 success), pushed with
the owner's OK after the local gates passed. A green result applies to `397b5e2` only.

## Completion sprint — 2026-11-19

MERGED and pushed through `397b5e2`. Was LOCAL_TESTING. Branch `work/completion-sprint-2026-11-19` from `e6fa006`: `c3a20cd` Career practice races, `2b9e5af` paper trader prices and account guard, `f153a39` Council improvement flow, then tracker/state docs. Not pushed; the owner approved merge and push for this sprint if the full backend and Chrome suites pass.

CI_FAILED on `e6fa006` (Browser Regression 44388204965, started 20:10 UTC 2026-11-18): `native-windows-shards (native)` failed in its native verification step after about 4 minutes and `selenium-shards (1)` in its test step after about 19 minutes, both well under their timeouts; the two aggregate jobs failed with them; every other shard and Pages 44388200887 passed. Not reproduced locally: the extended native verification passed every check on `e6fa006` in India time and again with the clock in UTC (date 18 Nov, as in CI), and the exact 78-test CI shard 1 ran OK with 0 skips. The public API shows no failure detail and the job logs need a GitHub sign-in, so the cause is unknown; no fix is claimed. The next push gives a fresh run; if it fails again the logs are needed.

## Upstream gap build — 2026-11-18

MERGED as `e6fa006` (see the completion sprint above for its CI). Was LOCAL_TESTING. Same worktree after `665816c`: `dd8b28e`, `25daa3c`, `223beea`, `4b87483`, `208c2da`, `a4fc288`,
`850bf86` (TradingAgents, Career Ops and TREK gaps, Google phone sync, Google button, travel route/duplicate/photo
fixes, Google holidays; see EXECUTION_STATE). Local gate on `850bf86` (docs-only commit after): backend four shards 3,203 run, OK
with 14 skips, all "Calendar test parser is not installed"; after installing the CI-pinned ICAL.js 2.2.1 (hash checked)
the three modules using it (16 tests) pass with 0 skips. Chrome 234 run: 230 OK and 4 calendar skips, which then pass
(4/4). No single full run with zero skips was made. New backend labels `tests.test_career_tools`,
`tests.test_trip_tools`, `tests.test_google_sync` are in BACKEND with durations; three new browser tests have
durations. Not pushed, no hosted CI, no PR. Push needs the owner's OK; the docs delta publishes to Pages.

CI_PASSED on `665816c` (Browser Regression 44334753925 success; pages build and deployment 44334752112 success). Owner:
"Merge, restart, push" (2026-11-18); origin/master `cc26e14` → `665816c` (fast-forward, owner name only, no secrets in the
diff). A green result applies to `665816c` only.

## Research desk agents branch — 2026-11-18

MERGED as `665816c`. Was LOCAL_TESTING. Branch `work/tracker-items-2026-11-18` after `cc26e14`: AI debate, Reddit mood, paper trader, price
providers and FRED/Alpha Vantage/SEC sources. Full local backend shards on the working tree: 3,173 tests OK (14
skipped); the Settings and desk browser tests pass. Not pushed, no hosted CI, no PR. Push needs the owner's OK; the
docs delta publishes to Pages.

CI_PASSED on `cc26e14` (Browser Regression 44317493103 success; pages build and deployment 44317492539 success). A
green result applies to `cc26e14` only.

## Older checkpoints

Earlier sections are in [CI_PIPELINE_STATE.md at 5cfb84d](https://github.com/sourabh48/alfred_ai/blob/5cfb84d5f77d68ed1988fc01281c3304501d988a/docs/CI_PIPELINE_STATE.md).
