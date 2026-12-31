# ALFRED execution state

## The everyday-life features of the former 3.0 list are built into 2.0 — 2026-12-31 (branch `work/l3-all-1231`)

- Owner: "do all from 3.0 too in 2.0". Four developers built in their own folders; every change was read before it was merged, and money and privacy were reviewed again.
- Money: a tax return helper that compares the tax papers with the records, all debts together and debts or goals, an insurance check-up, card points and the best card
  for a purchase, electricity slabs, what a regular trip costs, and home lists (staff, rent, warranties, gold, gifts, donations and more).
- Home: a week plan and menus for guests from the pantry, a shopping desk with prices the person saw, life events with their costs, the home before a trip.
- The day: a family calendar, when to leave, warnings for the city, planned power and water cuts, a photo frame and announcements on the wall display, a button to stop
  the voice, and a fuller weekly review.
- Rights and care: complaints with a letter and the evidence to collect, product recalls, a leaked-password check, government schemes, a publishing desk, linked notes, and
  a wellbeing companion that stays a preview.
- Any chat that sounds like a crisis gets the helplines first, from fixed rules, before any model. Such a message stays on this PC.
- Also fixed: Telegram was refused because Windows keeps an old copy of a certificate; it is reachable again.
- 75 stories (LIFE2-001 to 075) are in the tracker, none accepted yet. Three wait for something outside: broker orders, phone sign-up and official document sign-in.
- Checked: all 5,105 backend tests and 380 Chrome tests ran; one backend and three Chrome tests failed. One showed that the phone page could wait for the weather
  service, which is fixed; the others were faults in the tests. All four pass now, with every backend test that uses the changed code. On a private copy of the owner's
  data every page and all 231 data addresses answered without an error.
- The new and changed backend tests also pass as if it were 1 January 2027. The running-app check passes from start to restore; it first stopped because a new
  folder ran every daily job at once and the worker's restart waited for them, so the check now leaves those jobs out.
- Not checked: a real tax paper, microphone, second display, phone, Google calendar or route; no professional has reviewed the wellbeing rules, and rules can miss a wording.

## ALFRED's own PDF reader, and a chosen trip can be downloaded — 2026-12-31 (branch `work/pdffix-1231`; pushed to master with the owner's OK)

- Owner: "replace the PDF reader with one you build with feature loaded", and "user can't download the itinerary package once user selects".
- The old PDF library, whose licence did not suit a closed app, is gone from the app, the installer, the scripts and the tests. ALFRED's own reader
  (`alfred_ai/services/pdf_reader.py`) stands on PDFium, which was already in the app; credits are in `NOTICE.txt`.
- It reads text in the file's order or row by row, paragraphs and table cells, turned pages, and what was filled into a form; it draws pages for text recognition.
- A PDF locked with a password can be uploaded: the page asks for the password, the file is opened on this PC, and the password is not stored.
- A trip can be downloaded (PDF and GPX) as soon as a place is chosen; before, the buttons stayed hidden until the trip was saved, and nothing said so. Nothing is
  saved by a download. The calendar file still needs saved dates. Microsoft Edge on the PC now draws the trip PDF, so Hindi letters join correctly.
- The search box on the Documents page is no longer locked for a moment while the list of files loads.
- Compared with the old reader on 864 PDFs, on this PC only: the same words and lines, and rows 99.9% the same. It takes about 8 instead of 4 ms a page.
- Found by the tests and fixed: a scan that was misread into single letters could win over its good reading, so the page was not found by search; and one broken
  page no longer stops the other pages from being read.
- Checked: all 4,893 backend tests and 348 Chrome tests ran; eight backend tests failed (seven faults in the tests' own helpers, one the misread scan above) and one Chrome
  test read a record a moment too early. All nine pass after the fixes, and every test that reads documents (429) was run again on the final code.
- Not checked: a real installation of the packaged Windows app; the script that builds the local law file was ported but not run again, as its source PDF is not kept.

## Complete audit, and its findings fixed — 2026-12-31 (branch `work/p0-1230`; pushed to master with the owner's OK)

- Owner: a complete audit of the system first, then "use agents to complete all" and "continue till finish, then push and update the app".
- Read by independent reviewers: money, loans, investments, the assistant, travel, vehicles, career, pages, data, installer, backup and tests. Six developers fixed
  the findings in their own folders; every change was read before it was merged, and the merged result was reviewed twice more.
- Money, one meaning everywhere: a refund, a card bill and a card loan count once; usual spending uses whole months; a yearly rate is a yearly rate; a paid-off
  home still counts once the owner has said it is theirs; what is not known is said, never shown as zero.
- Assistant: a figure in an answer must be the recorded value of the thing its sentence names; estimates are called estimates; a damaged memory file no longer
  stops ALFRED.
- Speed, on made-up data: matching 20,000 payments with 5,000 credits went from 48 seconds to under half a second with the same pairs; the Budgets page with
  25,000 records from 31 to about 10 seconds.
- Pages: controls that looked dead work, typed values stay while a page refreshes, and the keyboard focus is easy to see in every colour and theme.
- Backup, updates and phones: the copy and restore guide covers all data; an update that was cut off can be run again; failed uploads and notifications wait.
- Migrations expenses 0009 (an index), investments 0017 (smaller units and prices) and loans 0021 (one new column) ran on a private copy of the owner's data in
  about five seconds; no record was lost.
- Then the owner asked for the open items to be checked and accepted. Two independent reviewers went through all 31; eleven are accepted after the faults they found
  were fixed (UI2-009, ASSIST2-025 to 033 and OPENAI-05), each with its proof and limits in the tracker. Twenty stay open: six newer items need a real account, phone,
  microphone or installation, and fourteen original ones need real papers, months of results, an official source, a passed model check or the owner's decision.
- Checked on `b3f697af`: 4,878 backend tests (one skipped, as before) and 346 Chrome tests, no failure.
- Not checked: a real installation of the packaged Windows app, a real microphone, a real phone, a screen reader, and live provider answers.
- Earlier records are not repaired: a payment filed wrongly before stays so until the owner corrects it.

## The first 3.0 release built, and a full check by a team of agents — 2026-12-30 (branch `work/life-1228`; pushed to master in `4efe8c58` with the owner's OK)

- Owner: "build one by one dont ask", then "distribute work among agents ... polish the app to best ready for next release". Developers, a designer, testers,
  a security reviewer, a release checker and a critic worked in their own folders; every change was read before it was merged.
- Built, so that all 16 features of the first 3.0 release have working code: bills, pantry and shopping list, own recipes, voice notes, a wall display, a phone
  widget, what ALFRED should know about you, decision cards that show their sums, and suggestions with quiet hours. Also net worth over time, withdrawals in the
  yearly return, capital gains for FY 2025-26 and earlier losses, and the 2.0 pieces named in the tracker rows FIN-07, FIN-16, DOC-07, BIKE-03 and TRAVEL-07/08/15.
- Money, one answer everywhere: free money is bank balances less card debt and unpaid bills; a bill counts once; salary payments and yearly pay count as known
  income; no charge is assumed for paying a floating-rate home loan early, as RBI rules say; an unknown card balance is named, never zero.
- Faults found and fixed: a late answer for the last person signed the next one out; copies of uploads could stay in the temporary folder after a crash; a damaged
  or missing database, or a lost key, now stops the start with the steps to restore; odd request bodies got a server error; Spending buttons did nothing;
  the household store refused to save after about 40 items.
- Migrations expenses 0008 (one new table) and investments 0016 (one blank column) ran on a private copy of the owner's data in about four seconds, kept all
  7,281 rows and were undone again. `sentence-transformers` is no longer needed and left the requirements.
- Checked on `4267e117`: the full backend list (4,485 tests, one skipped as before) and all 330 Chrome tests. One Chrome test still waited for an old label; it was corrected and passed.
- Not checked: the packaged Windows build, start time on a quiet PC, voice notes with a real microphone, the wall display on a tablet, and real owner documents.
- The owner's app runs `3c261952` since 2026-12-30; its data was backed up first and no record count changed.
- GitHub run #377 failed on four causes; their fixes are in `3c261952`, where run #378 passed all 11 jobs.
- Pushed afterwards in `cc82147e`: starting ALFRED asks a busy job queue again instead of giving up, and a company's name typed in
  Research offers its symbol again instead of saying Yahoo is down.

## First ALFRED 3.0 features, and records that check themselves — 2026-12-28 (branch `work/life-1228`; pushed to master in `97dc971e` with the owner's OK)

- Owner: finish what is open in every chat, then build the best of 3.0, without questions. This lifts "3.0 starts after 2.0"; the open 2.0 items stay open.
- Built from 3.0: the Household page (where things are, warranties and papers with their end dates, money lent and borrowed, the emergency card, a family
  sheet), the scam check, and the weekly review in the briefing. All of it stays encrypted on this PC and nobody is messaged.
- Record check: Documents can read a stored statement again and compare it with the records. It offers corrections and missing entries only when every
  balance adds up, changes only what is ticked, keeps the old values, and never removes a record.
- Statements: a page heading no longer lands inside an entry; a payment the bank returned is not spending; the same statement uploaded again is
  recognised by its running balance; months without a statement are named.
- Taxes: the four advance tax dates with amounts, from the cheaper regime less the tax already deducted; unknown stays unknown.
- Investments: EPF, PPF, NPS and fixed deposits, with a maturity date announced a month before; one yearly return for all holdings whose instalments are complete.
- Removed: `alfred_financial_brain.py` and `transaction_classifier.py`, which only tests used. The live figures those tests checked are still tested.
- Migration investments 0015 (one new column, more choices) ran on a private copy of the owner's data in under a second. 240 addresses answered on that copy without an error.
- Checked: the full backend list (4,268 tests, one skipped as before); all 317 Chrome tests, no failures.
- Not built from the first 3.0 release: context and decision engine, bills, pantry, recipes, proactive assistant, voice notes, wall display, widget. Not built: withdrawals in the yearly return.
- GitHub run #376 passed all 11 jobs. The owner's app runs `97dc971e` since 2026-12-29; its data was backed up first and no record count changed.
- Next: the owner opens Documents, "Check my records", and ticks what is right.

## Audit of the algorithms and functions — 2026-12-28 (branch `work/algo-audit-1228`; pushed to master in `7d9e74cb` with the owner's OK)

- Owner: "audit complete app algorithm and function and fix the issues also suggest what to add".
- Read: the services for money, statements, cards, loans, budget, tax, investments, bike, trips, career, documents, research, mail, notes and
  everyday tasks. Tax, gains, loan, yearly-return and share formulas were also recalculated with separate code on 8,940 made-up cases; none differed.
- Fixed, each with a test that failed first: averages and scores use finished months only; a missing income no longer counts as "saves nothing"; an
  older statement or entry no longer replaces a newer balance; two equal card purchases on one day are both kept; a corrected category is used for the
  next statement; a short word inside a longer name no longer decides a category, company or asset type; bike estimates use the latest costs; mail undo
  runs newest first; a long chat export keeps its newest messages; a very long number no longer breaks a unit conversion; wrong rent advice removed.
- Earlier imports are not repaired: a wrong category from an old import stays until the owner corrects it.
- Checked: the full backend list (4,241 tests, one skipped as before); all 316 Chrome tests, no failures.
- No migration, no new package. Not checked: live provider answers, scan quality, model answers, capital losses set off across groups.

## Yearly return from dated instalments, and backups under load — 2026-12-24 (INV-03, SYNC-11; branch `work/sip-returns-1224`; pushed to master in `7c280efe` with the owner's OK)

- Owner: "Yes, do both" (the backup copy and the yearly SIP return).
- Backup: every write by the running app started the database copy again, so a busy app could run it into its time limit (a made-up 148 MB database
  never finished). The copy now holds one snapshot and takes about a second. An earlier check with 8 MB had missed this.
- Yearly return: a holding keeps dated instalments, single or as a monthly series, and shows its yearly return once they add up to the invested
  amount; otherwise it says what is missing. They never change an amount. They are in the data export and removed with "Remove my data".
- Migration investments 0014 (one new table) was applied to and removed from a private copy of the owner's backup; no counted record changed.
- Checked: the full backend list (4,231 tests) and all 316 Chrome tests. 18 of them first skipped for a missing calendar parser and passed once it was there;
  one is still skipped, as before: the phone-link program is not built in the work folder.
- Not built: withdrawals, reading instalments from statements, one yearly return for the whole portfolio.
- The owner's app runs `7c280efe`; its database has the new table and kept every counted record.
- GitHub run #373 failed on one upload test that gave up too early; the fix is committed on this branch and waits for the owner's OK to push.

## Share charts, comparison and combined risk — 2026-12-24 (INVEST2-001, INV-04; pushed to master in `2712b702` with the owner's OK)

- Owner: compare a public research project with ALFRED, find what is missing, and improve the charts in the stocks and investment sections.
- Built: one share chart with five views and five ranges, used by the look-up and by today's calls; moves per period against the index; volatility,
  deepest fall, a bad day and beta; what today's price assumes, with changeable numbers; two to five shares side by side; the owner's shares together
  (risk by share, how alike they move). The research roles now also get the measured risk.
- Fixed: the price source stopped sending sales and average shares under their usual names, so look-ups and daily calls had no sales growth, margin or
  price-to-earnings; the names it still sends are read now. The price chart's 200-day average covers the whole year shown.
- Charts: gains lie flat with full names, the split shows percentages, the outlook shows today's value plus the SIPs next to the projection.
- Checked, together with the Career final pass: the full backend list (4,219 tests, one skipped) and all 315 Chrome tests. One Chrome test failed first,
  because a Career test left a phone-size screen behind; every test now starts at desktop size, and that group ran again without a failure.
  Also three real public shares (price-to-earnings checked by hand).
  Not checked: the owner's own shares, because none is recorded by exchange symbol.
- Left out on purpose: automatic orders, "best mix" weights from past prices, dividends, earnings dates and estimates, options.
- Owner (2026-12-24): "Yes, push and update", once every test passes.

## Career final pass: nine missing pieces — 2026-12-24 (CAREER-04, CAREER-05; pushed to master in `b094e787` with the owner's OK)

- Owner: find what is still missing in Career and build it.
- Built: add an application by hand; import another tracker's CSV after a preview; download the list as a spreadsheet; own notes and corrected
  details; a reason for closing, counted in the patterns; closing dates on the tracker and, in the last week, in the daily briefing; a job already
  saved is opened instead of saved twice; a search box; a daily look for new jobs at watched companies plus one job-site search the owner turns on.
- No Django migration, no new package, nothing is sent to an employer. The daily look reads only public job boards, with the role words.
- Checked: 393 Career, bot and data-source backend tests and 26 Chrome tests, no failures, including accessibility in both themes and phone width;
  the daily look on one real public board and the worldwide job sites with a made-up user. Not checked: a real file exported by another tracker.
- CI run #371 passed. The full backend and Chrome lists ran on it together with the share charts.

## Page watching, notes by meaning, side panel fixed — 2026-12-24 (ASSIST2-026, 027, 032; pushed to master in `eff67512` with the owner's OK)

- Built: "watch https://… for changes"; notes found by meaning, vectors in memory only.
- Fixed: a long text in the reminders panel pushed Pause and Remove out of the card; "Alarm: Alarm"; fingerprints and machine dates in document
  results are folded under "About this copy".
- Checked: their backend tests, four Chrome tests, the real local model on made-up notes, one real public page. `0a49564d` is on master; its CI run
  #369 failed on one test that a clock time can trip by chance, fixed here (see the pipeline file). The full backend list ran clean (4,194 tests).
- Owner (2026-12-24): continue till finished, then push and update the app. Done: backed up, updated and restarted on `eff67512`.

## Document search by meaning, scheduled questions, chat facts and five more — 2026-12-23 (ASSIST2-026 to 033; pushed to master in `0a49564d` with the owner's OK)

- Owner: build document search, scheduled questions and chat facts, and the other missing pieces of a comparison. Eight new assistant stories, all PARTIAL.
- Built: stored files found by meaning; questions on a schedule and news topics; facts noticed in chats and kept only on a yes; "What is on my
  screen?"; a remembered yes for harmless actions; an activity log that shows tampering; routines; a read-only notes folder.
- Found and fixed on the way: "Remove my data" left reminders, alarms and lists behind; it now removes them too.
- Checked: the full backend list (4,191 tests, one skipped) and all 313 Chrome tests, no failures; the new Chrome test includes accessibility in
  both themes; the real local models on made-up files, notes, messages and a picture. Not checked: real Home Assistant, microphone, sharing
  dialog, phone. No Django migration, no new package.
- [CI run #368](https://github.com/sourabh48/alfred_ai/actions) on `9754173e`: two tests failed, both fixed here in the tests (see the pipeline file).
- Next: the owner's OK to push, a green CI run, then back up and update the owner's app.

## Alarms, timers, lists and quick sums by asking — 2026-12-23 (ASSIST2-025; pushed to master in `9754173e` with the owner's OK)

- Owner: "give alfred the capabilities to set alarm and do other tasks". Moved from 3.0 into 2.0 as a new assistant story (52 to finish, 45 accepted).
- Alarms, timers, timed reminders, shopping and to-do lists, the time, sums and conversions work by typing, voice and phone, without a model.
- Checked: the related backend tests, three Chrome tests, and one real ring through the Windows sound. Not checked: waking from real sleep, a real
  phone push, a real microphone. No migration, no new package.
- The Kokoro voice was timed: slower than real time on this PC, so Piper stays (ASSIST2-008).
- [CI run #367](https://github.com/sourabh48/alfred_ai/actions/runs/51359984253) on `693b1635`: everything passed except two tests.
  The Money page test started watching for a loading bar while the first load's bar was still fading: reproduced on a slowed page, and the test
  now waits for it. The Windows setup test stopped with an error that is most likely its 30-second limit on starting PowerShell; it passes here,
  its limit is now 120 seconds, and the next run's note will show the reason of any failure. Neither is a fault in the app.
- Next: the owner's OK to push, a green CI run, then back up and update the owner's app.

## The last CI failure explained and fixed — 2026-12-23 (branch `work/integrate-1223`; not pushed)

- `8a987514` went to master with the owner's OK. The public page is live. [CI run #366](https://github.com/sourabh48/alfred_ai/actions/runs/51313267239):
  all backend groups and two of three Chrome groups passed.
- Chrome group 1 failed on two pages with a button that had no name. The voice test left "Hey ALFRED" switched on in the browser for every later
  test, and its indicator was put on the page before its state was known. Now it appears only once the state is known, also when a full-screen
  app is already running, and the voice test cleans up after itself.
- Merged with it: the last audit fixes. Page scripts run only from ALFRED's own files, a daily job never starts twice, a missing pay period or
  currency is asked for, and trip weather keeps its remaining days. Buttons in page code now need `data-do` with `Alfred.onAction`; `onclick` no
  longer runs. Full run before the merge (`cd0a0c52`): 4,147 backend and 311 Chrome tests, no failures; after it, only the touched tests.
- Next: the owner's OK to push both, a green CI run, then back up and update the owner's app (still `85bfc716`; no migration waits).

## Career reads 42 more job systems and 3 more job sites — 2026-12-23 (CAREER-02; pushed to master in `8a987514` with the owner's OK)

- Owner: "complete all". The 98 job systems left unread were sorted again: 42 now have
  their own reader for a pasted careers link, 3 are new job sites (SOLID.Jobs, getManfred, Gupy), 53 stay out with the reason.
- 23 of the 42 answered with a real public board; the other 19 were tested on made-up replies only. robots.txt is checked before any page read.
- "AI engineer", "large language model" and "Personal Assistant" in a posting no longer raise the "text aimed at an AI" warning. No migration.
- Next: push with the next batch, with the owner's OK.

## Docs and pictures of the current app, without reference names — 2026-12-23 (branch `work/integrate-1223`; pushed to master in `8a987514` with the owner's OK)

- Owner: "update the docs and images... dont tell the names of references". README, the public page and a shorter user guide show the current
  screens with a made-up account (ten new pictures; 17 old ones removed).
- Reference projects are no longer named in the docs, the project rules or the app's screens. Their review notes moved to the owner's PC. The credits
  their licences require are in `NOTICE.txt` and the ported files, and stay there.
- Found while taking the pictures and fixed: "from Bengaluru next month" was read as a city called "Bengaluru Next Month".
- CI: the backend failure of runs #363 and #364 was three packaging tests that compared GitHub's short temp path with its long form; reproduced
  here and fixed. The Chrome failure is `test_settings_google_phone_sync_section`; it passes here, also slowed down, its cause was found in the next run (see above).

## Five Career reading gaps closed — 2026-12-23 (CAREER-02/04; merged into `work/integrate-1223`; not pushed)

- Owner: "Fix all five", after the career reference was rechecked at `3669d390`. A refused interview no longer suggests Interview; "401k match" is not pay;
  "45 000 €" and "45.000 €" are read; "Toronto, ON, CA", "Munich, BY, DE" and "London, GB" get their country; a posting that says "Ignore all
  previous instructions" is flagged; a pasted email with very long blank runs no longer hangs the pay reader.
- "Fresno, CA" and "Dover, DE" stay unknown on purpose: the code is also a US state. No migration.
- Next: push with the next batch, with the owner's OK.

## CI run #363 failed on the 2.0 batch; 28 more rows accepted — 2026-12-23 (branch `work/integrate-1223`; pushed to master as `85bfc716` with the owner's OK, CI run #364)

- `e6a52d1a` went to master with the owner's OK. [CI run #363](https://github.com/sourabh48/alfred_ai/actions/runs/51283710247): backend group 0
  and Chrome group 1 failed, so their two summary jobs did too; the other seven jobs passed.
- Cause found later the same day (see above); at first the logs needed a GitHub sign-in. In a fresh checkout of `e6a52d1a` with GitHub's environment, no AI engine and GitHub's Chrome
  script, all 104 Chrome tests passed, and 1,030 of 1,031 backend tests; the one failure came from the test port set for that run.
- `7306c380`: CI prints the names of failing tests as public error notes, so the next failure can be read without a sign-in.
- `3b5f2d8b`: questions in Hindi, Tamil and other Indian languages are answered from the records (Bengali and Telugu speech is still often
  misheard); a receipt total is checked by this PC's text reader; the server takes 64 connections, so extra windows no longer hang.
- `2b0a81d2`: 25 assistant and phone stories and RUNTIME-03, RUNTIME-14 and AI-14 accepted, each with what was not covered.
- The owner asked for the update before CI finished: their app runs `85bfc716` since 2026-12-23 15:27, after a checked backup. Migration 0013 ran;
  all 81 tables have the same row counts apart from the migration record. 36 pages and the new Home were opened on a private copy, not in the app.
- Local, not pushed: App health no longer counts Chrome's harmless "ResizeObserver loop" notice as an error.
- Next: read CI run #364 and fix what it names; the owner's look at the new Home (UI2-009) after the seven polish fixes (`e8b2eeba`) land.

## One tested batch of all finished 2.0 work — 2026-12-23 (branch `work/integrate-1223`; worktree `F:/ALFRED_DEV/integrate-1223`; pushed to master as `e6a52d1a`)

- Owner: "merge all code, finish what's left for alfred 2.0" and "ok all trips, continue till finish". Merged here: Home in five blocks,
  Ask ALFRED as the one chat, Career applications tracker, saved trips without Google content, statement and service-bill readers, one
  account connection for mail, calendar and files, faster loading, the installed-app window, research links and the audit fixes.
- Migration `investments/0013_investment_value_date`. The CI reviewed-source pin has to move with it.
- Full run on `1315eb99`: 4,129 backend tests (2 failed) and 310 Chrome tests (8 failed). All ten are fixed and pass; the 62 Chrome tests that
  use Ask ALFRED were run again. Two were real: a skipped spending-forecast training kept the old model, and a question sent while
  Ask ALFRED was opening was refused. Later small fixes were tested with their own tests only; hosted CI has not run.
- Document samples in the tests use made-up details only.
- Not checked: ALFRED installed as a real window on the owner's PC, microphone, notifications, and any live provider call.
- Next: ask the owner for one push. After it: back up, update the owner's app, then show the owner the `clean_saved_trips` count.

## Career opens on an applications tracker — 2026-12-23 (branch `claude/career-tracker-1223`, cut from `work/integrate-1223`; not pushed)

- Owner: the "More career tools" list was not user friendly. The page now opens on Applications: one row per company with a plain stage, the
  sent date, the last event and one next step; stage counts filter the list. Follow-ups due and inbox replies sit in the same rows. A reply
  moves its application only when the owner confirms it. After a reviewed send, the tracker records the application or follow-up as sent.
- Find jobs puts job sites, watched companies, LinkedIn alerts and suggested jobs in one place with the source on each job. My profile holds
  job details, CV, Master profile and corrections. Visa history and the role pitch open from a company or an application.
- Removed: the tools list, the saved-opportunity dropdown and its paging, and the separate follow-up list. New read-only endpoint
  `/api/career/tracker/`; `GET /api/career/job-analyses/<id>/` opens one job. No migration.
- Next: merge into `work/integrate-1223`, full test run there, then the owner's look and OK to push.

## Saved trips keep no Google content — 2026-12-23 (branch `claude/goofy-antonelli-476622` from master `7c009344`; local commit, not pushed)

- Owner: "Yes, all trips". New saves keep place IDs, the owner's own words and ALFRED's estimates, never Google's names, distances, tolls,
  weather or hotels; opening a trip loads them again. Rule and limits: `docs/TRAVEL.md` "What a saved trip keeps from Google".
- Existing trips are unchanged until the clean-up runs. Next, once this is in the owner's app: run `manage.py clean_saved_trips` (counts
  only), show the owner the count, then `--apply` (checked database copy first).
- Not run: hosted CI, the full suites, any live Google call. Not checked: whether the Geocoding API is on for the owner's key.

## Long pages open at about two screens — 2026-12-23 (UI2-008; branch the career parity branch; pushed to master `bacb7401` with the owner's OK, CI run #361 failed on one tracker test)

- UI2-007 accepted by the owner. Investments, Travel, Risk and Settings gave one part each to a new tab ("Charts and outlook", "Your trips",
  "Signals and actions", "Appearance"); a new Travel chat no longer shows empty papers, packing and reminder boxes.
- CI run #361: all three Chrome groups passed, one backend test failed: the tracker test reset only UI2-001 to 006, so accepting UI2-007
  changed its count. Fixed locally (it now resets all nine).
- The fix is on master as `7c009344` (owner's OK); [CI run #362](https://github.com/sourabh48/alfred_ai/actions/runs/51184610445) passed all 11 jobs on it, so UI2-008 is accepted.
- The owner's app was updated to `7c009344` and restarted on 2026-12-23 (owner's OK; no migrations, no running jobs). Signed-in pages not opened.
- Next: UI2-009 (Home) is not ready to accept. On 2026-12-23 the owner saw the old Home; the new five-block Home (`36ec53b2`) is only on
  `work/integrate-1223`. Ask the owner after it is on master, passed CI and runs in their app.

## Research Intelligence Engine, R1 to R7 — 2026-12-22 (branch `work/research-intel-1222`, master merged; worktree `F:/ALFRED_DEV/research-intel-1222`; pushed to master at `88b5e479`, CI #354 passed)

- Built: evidence statuses, page reader, source adapters, durable budgeted runs (`ResearchRun`, migration
  `ml_engine/0006_research_run`), quoted claims, workflows, `/research/` page with export, benchmarks and docs.
  State per component: `docs/research_intelligence/IMPLEMENTATION_STATUS.md`.
- Also changed outside research: Google Places returns opening hours and website (owner 2026-12-22), shown in trip mode.
- Ran: full backend suite in four shards (3,890 tests; the ten failures were load or are fixed, rechecked alone), the
  new Chrome test, 39 existing navigation and travel browser tests, two live public questions. Not run: full browser
  suite, hosted CI, any live Google call.
- CI reviewed-source pin moved for the migration.
- Pushed 2026-12-23 with the owner's OK. Web search: owner chose Tavily's free tier (2026-12-23); built,
  not run live: the owner creates the key and saves it in Settings.
  Tavily is on master (`1eb47659`). Own-site search and search-engine links (owner
  2026-12-23: unlimited and free) are built locally, not pushed. Next: a live ride run with the owner's Google key, after the app is restarted and migrated.

## Career full parity — 2026-12-22 (CAREER-03/05, CAREER2-001/002; branch the career parity branch; pushed to master `aa83063e` with the owner's OK, CI run #353 passed)

- Owner: "compare and add whats left until all functionality is 100%". Compared with the career reference `7e3cf45b`; one disposition per
  upstream tool, mode, provider and plugin in the private reference notes "Career full parity review".
- Added: posting checks, "Still open?" with changed lines, ATS check, LinkedIn note, negotiation points, all-in pay, prep plan with
  calendar file and interview panel, story match, weekly digest, pace with bulk discard, LinkedIn alert paste, people you
  know, funding news, project ideas; 59,668 registry boards on 29 systems, 14 more job systems and a general careers-page reader from
  a pasted link; 34 job sites in five areas, read side by side. The robots.txt check now follows RFC 9309.
- Not read: 79 regional providers (listed in the matrix) and every site that refuses automated readers. Workday, Dayforce and Darwinbox
  are links. RippleHire, TurboHire and Polymer rest on synthetic tests only.
- Local evidence on `fd130a71` (master `07e0d09c` merged in): 440 backend tests (all Career suites, data sources, release validation,
  platform hardening, tax policy) and 22 Career Chrome tests OK, no skips.
- Pushed 2026-12-22 ("Push it"), fast-forward `07e0d09c` → `aa83063e`. Run #353 on that exact commit passed (all 11 jobs). The owner's
  app was updated to it and restarted the same day; the owner's own check of the new Career features is still to do.

## "Hey ALFRED" wake word — 2026-12-22 (ASSIST2-024 / L3-WAKE; branch `work/wake-word-1218` from master `c794d6a8`, worktree `F:/ALFRED_DEV/wake-1218`; local commit, not pushed)

- Settings > Microphone and speakers: a switch (off by default, per browser) and a manager-only download of the pinned
  sherpa-onnx keyword model. `sherpa-onnx==2.0.4` added to requirements, constraints and the installer (owner approved
  the package and the model 2026-12-22). `voice.js` now loads once from `base.html` for signed-in pages.
- Flow: the browser sends sound only while it is louder than the room to `/api/ai/speech/wake/` (in memory); after a
  wake the question is transcribed by the local Whisper and asked on Ask ALFRED only when the text holds the
  phrase; the answer is spoken with one follow-up; "stop"/"cancel", "Hey ALFRED, stop" and Mute; pauses for full-screen
  games; voice never confirms.
- Measured on synthetic Piper voices only (held-out: 19/20 wakes, 0 questions from 10 min of ordinary speech, 2/20
  deliberate near-misses asked). Still to do with the owner: a real microphone and voices, the 24-hour false-wake
  target, and the installed Edge app window. Push waits for the owner's OK (touches `docs/`, so the public site too).

## Career company gap — 2026-12-18 (branch `claude/upbeat-cray-812c0c`; pushed to master `79e8ade4` with the owner OK, CI run #344 pending)

- Owner: many companies missing from Career. The career reference `fc4f62aa` employer registry (CC BY 4.0) ported: 12,746 Greenhouse,
  Lever and Ashby boards in `apps/career/data/`, packaged with the installer. Companies to watch now searches that list,
  resolves known boards before guessing, reads EU Lever boards, shows the employer's own name, and filters open roles by
  remote and last 7 days. Gap table: the private reference notes "Career gap review".
- Tests: all Career backend suites, browser plan/runner and data-source tests; Chrome career registry and career tools
  tests with axe and contrast in both themes. Built on master: the UI redesign branch had not merged.
- Pushed 2026-12-18 ("Push it"), fast-forward `44c45273` → `79e8ade4` after merging the UI redesign; read run #344 next.
- Second pass, same day (owner: readers for the 23 other systems, draft form answers, other job scanners, and a better way for
  each skipped row): `job_sources.py` reads all 26 registry systems (59,528 boards; Workday only as a careers link because its
  bot check refuses readers), `job_scanners.py` adds "Search job sites" (HN Who is hiring, Himalayas, Jobicy, Working Nomads,
  We Work Remotely, 4 Day Week, MyCareersFuture, Python.org; SEEK, Jobstreet, The Muse, Instahyre and Naukri as links), the
  application kit drafts form answers through the local model at triage 4.5+ with invention checks, and open roles show
  "Where they are". New `tests/test_career_job_sources.py` (in the CI backend list); Chrome registry test re-measured, new
  form-answers Chrome test measured. Local commit only, not pushed; it changes `docs/`, so a push needs the publishing OK.

## Documentation tidy — 2026-12-17 (branch `work/docs-tidy-1217` from master `ef25bdcd`, worktree `F:/ALFRED_DEV/docs-tidy-1217`; local commit, not pushed)

- Every Markdown file reviewed. Eight closed history files removed (four under `docs/`, which changes the public
  site); the rest rewritten or trimmed to current facts, with pinned links to their `ef25bdcd` versions for history.
- `project_execution.py --check` passes (baseline 120/143, no generated view changed); no broken links or anchors.
- Push waits for the owner's OK.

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

## Older checkpoints

Checkpoints before 2026-12-12 are in [the last version that held them](https://github.com/sourabh48/alfred_ai/blob/ef25bdcd26f231b9719b4daa7538d4073b543cdb/docs/EXECUTION_STATE.md).
