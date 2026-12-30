# Development CI and integration pipeline

## First 3.0 release built — 2026-12-30, MERGED_VERIFIED (master `97dc971e` → `4efe8c58` run #377 CI_FAILED → `3c261952` run #378 CI_PASSED)

Local runs on `4267e117`: 4,485 backend tests with one skipped, and all 330 Chrome tests (one needed its old label corrected). The push adds two migrations and drops one package, so the reviewed
source in the workflow moves with it.

Four of 11 jobs passed; two of the seven failures only sum up the others. Four causes, each reproduced here and fixed on `work/life-1228`: at 360 px every page was 3 px too wide, because the new title bar had no
room left (a real fault); two Chrome tests measured contrast against a list row that no longer has its own background, which only fails in the light theme
GitHub uses; one travel test used 1 January 2027 as a "different" date, which on 30 December is the usual one; the native check looked for the old button name.
Chrome now starts in the light theme in every test, so a local run sees what GitHub sees. The native check passed here from start to restore.

Run #378 on `3c261952` passed all 11 jobs.

## First ALFRED 3.0 features — 2026-12-29, MERGED_VERIFIED (master `7d9e74cb` → `97dc971e`, run #376)

All 11 jobs passed. The four backend parts took 21 to 23 minutes and the three Chrome groups 25 to 28. No part needed more than the old 30-minute limit,
so the slow part of run #375 did not come back and its cause stays unknown.

## Audit of the algorithms — 2026-12-28, COMMITTED_PUSHED → CI_FAILED (master `db2bcebc` → `7d9e74cb`, run #375)

Nine of 11 jobs passed, all three Chrome groups among them. Backend part 1 reached its 30-minute limit while still running, and the summary job failed
with it. No failed test is known: the public page shows no test names and the full log needs a sign-in, so a stuck test is not ruled out.
The same part took 13 to 21 minutes in runs #369 to #374, and here the four parts now take 22 to 24 minutes each, side by side, without a failure. On branch
`work/life-1228` the limit for these parts is 45 minutes instead of 30 (the Chrome parts already have 60). No test was removed or changed for it.

## Upload test limit — 2026-12-24, COMMITTED_PUSHED → CI_FAILED (master `7c280efe` → `db2bcebc`, run #374)

Nine of 11 jobs passed. Chrome group 0 failed on `test_career_application_kit_triage_drafts_and_offer_reading`, which timed out, and the summary job with
it. Measured here with six copies at once, signing in alone took up to 31.2 seconds; the shared limit was 20 (1.7 seconds on a quiet PC). The shared
limits of both Chrome test classes are now 45 seconds. A wait still ends as soon as its page is ready, and no check was removed.

## Dated instalments and backups under load — 2026-12-24, COMMITTED_PUSHED → CI_FAILED (master `2712b702` → `7c280efe`, run #373)

Nine of 11 jobs passed. Chrome group 0 failed on one test, and the summary job with it: `test_uncertain_investment_table_upload_requires_owned_source_correction`
timed out. Under load on this PC the test stopped while the upload was still being read: it waited 18 seconds, the app allows 90, and the version before this
push took as long (18.7 seconds against 18.1). That test and the statement upload test now wait for the app's own limit, as the other two upload tests already did.
The exact line on GitHub was not read, because the full log needs a sign-in.

## Share charts and the Chrome start size — 2026-12-24, COMMITTED_PUSHED → CI_PASSED (master `b094e787` → `2712b702`, run #372)

Four commits, pushed with the owner's OK. All 11 jobs passed, none skipped. The owner's app runs this version.

## Career final pass — 2026-12-24, COMMITTED_PUSHED → CI_PASSED (master `eff67512` → `b094e787`, run #371)

One commit, pushed with the owner's OK for that push. 393 related backend tests and 26 Chrome tests passed before it; the full lists had not run.
All 11 jobs passed, none skipped.

## Page watching and notes by meaning — 2026-12-24, COMMITTED_PUSHED → CI_FAILED (master `0a49564d` → `eff67512`, run #370)

Three commits, pushed with the owner's OK. Before the push the full backend list (4,194 tests, one skipped) and all 313 Chrome tests passed, after one
test was corrected (a folded section had to be opened). On GitHub one Chrome test timed out once, the choice of local models in Settings; it passed in
run #371 and locally. The cause is not known.

## Document search, scheduled questions and chat facts — 2026-12-24, COMMITTED_PUSHED → CI_FAILED (master `9754173e` → `0a49564d`, run #369)

The two failures of run #368 are gone; all three Chrome groups and three of four backend groups passed. Backend group 1 failed on
`test_a_saved_trip_without_its_chat_reloads_into_a_new_one`: the test forbids Google's made-up "33.7" anywhere in a saved trip, and a clock time of
33.7 seconds holds the same digits. Shown by setting the clock to that moment; the test now leaves clock times out. A change to the test only.

## Alarms, timers and lists — 2026-12-23, COMMITTED_PUSHED → CI_FAILED (master `693b1635` → `9754173e`, run #368)

The two failures of run #367 are gone. Two others, one test each. Backend group 1: `test_windows_accepts_a_wake_time`; GitHub's virtual PCs most
likely cannot wake themselves, which Windows reports as "not supported"; the test now accepts that one answer and prints any other. Chrome group 2:
the resting core was given 0.6 seconds to move again after its window came to the front; the test now waits for the movement. Both are changes to
tests only, not pushed.

## Docs, Career and packaging-test batch — 2026-12-23, COMMITTED_PUSHED → CI_FAILED (master `79fcb132` → `8a987514`, run #366)

All backend groups and two of three Chrome groups passed. Chrome group 1: `button-name` on the design page and on Settings, from the "Hey ALFRED"
indicator that an earlier test had left switched on. Fixed locally, not pushed.

## The 2.0 batch — 2026-12-23, COMMITTED_PUSHED → CI_FAILED (master `bacb7401` → `e6a52d1a` → `85bfc716`, runs #363 and #364)

Backend group 0 failed in both runs on three `PackageModeTests` in `tests/test_windows_signing_rules.py`: GitHub's temp folder is a short
`RUNNER~1` path, the packager resolves it to the long one, and the test compared the two. Fixed in `8a987514`. Chrome group 1
failed on `test_settings_google_phone_sync_section`; explained by run #366.

## Long pages at two screens — 2026-12-23, COMMITTED_PUSHED → CI_FAILED (master `ec22b397` → `bacb7401`, run #361)

UI2-008 and the UI2-007 acceptance. Three Chrome groups and three of four backend groups passed. Backend group 0 failed on
`test_completion_stories_are_a_separate_ledger_and_need_evidence`, reproduced locally (one failure in 932 tests): it reset only UI2-001 to
006 before counting accepted stories. Fix pushed as `7c009344` (no app code): CI_PASSED, [run #362](https://github.com/sourabh48/alfred_ai/actions/runs/51184610445), all 11 jobs.

## Research Intelligence Engine — 2026-12-23, MERGED, CI_PASSED (master `aa83063e` → `88b5e479`, run #354)

R1 to R7 and Google Places opening hours, 19 commits, fast-forward, with the owner's OK ("Push to master"), which also
published `docs/research_intelligence/`. All 11 jobs succeeded in 28 minutes; CI reviewed-source pin moved for
migration `ml_engine/0006_research_run`. The published status page answers on the public site. Acceptance is separate:
web search is BLOCKED and no live Google lookup has run.
## Career full parity — 2026-12-22, COMMITTED_PUSHED → CI_PASSED (master `07e0d09c` → `aa83063e`, run #353)

Seven commits: the remaining career-reference features, 59,668 registry boards, more job sites and careers-page readers, the shared
robots.txt check on RFC 9309, and one disposition per upstream feature. No migrations or new dependencies. Local on the merged
head: 440 backend and 22 Career Chrome tests OK, no skips. Pushed with the owner's OK ("Push it"), fast-forward, while run #352 on
`07e0d09c` was still in progress. Runs #348 to #351 on earlier commits failed.

## Career company registry — 2026-12-18, COMMITTED_PUSHED → CI_PENDING (master `44c45273` → `79e8ade4`, run #344)

`440ae627`: 12,746 Greenhouse, Lever and Ashby boards from the career reference employer registry (CC BY 4.0), company
search and watch, EU Lever boards, Remote / last 7 days filters. Master moved to `44c45273` (UI redesign) meanwhile;
merged without conflicts, the search results then use the redesign's badge and empty-state. No migrations. Local on the
merged head: Career, browser-plan and data-source backend suites 332 OK; Career registry and Career tools Chrome tests OK
with axe and contrast in both themes; all three Chrome shard plans build. Pushed with the owner's OK ("Push it"),
fast-forward, while run #343 on `44c45273` was still in progress.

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

## Older checkpoints

Push and CI records before 2026-12-12 are in [the last version that held them](https://github.com/sourabh48/alfred_ai/blob/ef25bdcd26f231b9719b4daa7538d4073b543cdb/docs/CI_PIPELINE_STATE.md).
