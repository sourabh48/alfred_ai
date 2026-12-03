# Acceptance

How ALFRED is accepted: the end-to-end, manual, Windows and release checks. Older dated reports are listed under History with a link to their last version.

## ALFRED end-to-end product acceptance

_Moved from `docs/ALFRED_END_TO_END_ACCEPTANCE.md` on 2026-12-03._

Baseline: 3932f391aa4eed7b3200ad3b034f7991435e01e4, audited 2026-10-15. Current normal-account acceptance is PENDING.

Status note 2026-11-13: master is now 3dc51ff (CI run 43307042381 PASS on that commit); the checklist below was still not re-run. Automated CI covers the 179 backend modules listed in scripts/release_validation.py plus the browser shards; it is not product acceptance.

Status note 2026-11-12: master was e548d42; the checklist below was not re-run against it. Normal-account, clean second PC, real provider and disaster recovery lines stay PENDING. The only new real-world receipt is the owner's reviewed-send check (2026-11-12, synthetic data); see the provider register. This plan does not authorize production actions, password changes, provider calls, data corrections or deployment.

Use the [feature matrix](PROJECT_STATUS.md), [provider register](INTEGRATIONS.md#alfred-external-integration-register) and [roadmap](PROJECT_STATUS.md). Record PASS/FAIL/PENDING/NOT_RUN with date, exact source/package SHA, environment and observed evidence for each line. Synthetic and real results remain separate.

### Environments and approvals

| Environment | Allowed data/actions | Required evidence |
| --- | --- | --- |
| Isolated automated tests | Synthetic users, disposable SQLite/media/queues, mock providers | Exact labels/counts/failures/skips and redacted receipts |
| Packaged synthetic runtime | New package from exact SHA; isolated config/keys; loopback | Static/assets, browser screenshots, native lifecycle and restart |
| Clean second PC | Synthetic data, separate installed runtime | Install/upgrade/uninstall/sign-in/offline and preserved state |
| Normal live user | Existing account, normal sign-in; read-only UI unless action explicitly authorized | Actual observed screens, session/family visibility and canonical summaries |
| Real provider | Approved account, least privilege, capped synthetic requests | Actual contract/account scope, costs, authenticity/conflicts/retry/retention |
| Disaster recovery | Approved off-device archive plus separately recoverable protected key | Decrypt-and-restore on independent context, manifest, DB integrity/reconciliation |

Do not request a password in chat. If login fails, diagnose safe hash/backend behavior and offer the supported recovery workflow; credentials can change only after explicit authorization. Never create a replacement user to hide missing records.

### Normal-account checklist

All items are currently **PENDING**, regardless of historical HTTP 200 or synthetic Chrome success.

| Area | Operator action | Acceptance |
| --- | --- | --- |
| Login/logout/session | Sign in normally, idle warning, logout, browser-close behavior and revoked session | Correct account; no password disclosure or residual private page access |
| Dashboard | Compare income/outflow/obligations/cash/savings/net worth to trusted records | Canonical source values, clear measured/estimated/unavailable status |
| Expenses/Banking | Accounts, filters, statement history, transfer legs and corrections | Expected history; no duplicates or unexplained balance/fingerprint changes |
| Loans | EMI, principal, payment review, closure evidence and liabilities | Verified/inferred states distinguished; no phantom active EMI or double posting |
| Investments | Portfolio/current source values, projection assumptions and provenance | No stale quote displayed live or guaranteed return claim |
| Family | Relationships, directional sharing OFF unless explicitly opted in, revoke | No visibility without consent; relationships preserved |
| Travel | Saved plans, preferences, itinerary/map, provider unavailable/freshness labels | No invented availability; expected user history |
| Documents/media | Owned file access, correction/retry/delete state, foreign-ID rejection | No paths/raw diagnostic disclosure; correct permissions |
| Assistant/Ollama | Installed model status, grounded question, source cards, outage/retry/draft | No unsupported monetary prose or silent paid fallback |
| Memory | Save/review/correct/delete/reset/retention, restart retrieval | Encrypted owner-only store; no deleted-memory resurrection |
| Themes/mobile/accessibility | Light/dark, keyboard/focus/forms, 360px viewport, screen-reader statuses | Usable without clipped controls or color-only meaning |
| Provider settings | OpenAI and real sync OFF, clear consent/budget/config status | No keys in browser, synthetic success not presented as real provider |

Live delete/reset or financial corrections are not implied by an acceptance checklist. Demonstrate destructive controls in synthetic environments or obtain specific owner authorization.

### Deterministic finance gate

Seed an independent synthetic ledger through authenticated APIs, including rent, income, investment contributions, card/debt payments, transfer pairs, unclassified debits, multiple accounts and loans. Compare independently calculated Decimal expected values with baseline/loan/investment outputs.

Check zero/large/rounding/negative/invalid/nonfinite values; no accepted NaN/Infinity or overflow. Verify financial identities/fingerprints and ownership, partial-import account snapshot semantics, closure settlement components and no duplicate liability. For future currency schema, verify recorded codes, unknown history, same-currency totals and explicit FX date/rate/provenance; never reinterpret legacy data silently.

For migrations: snapshot/rehearse forward, replay/idempotence and supported reverse; schema rollback is blocked where writes make it unsafe. Use protected disposable copies, never destructive test migrations on the live DB.

### AI/document/model gate

- Verify local model/digest, vectors, limits, inference outage, no cloud model metadata and offline startup.
- Save owner-verified synthetic facts with provenance/sensitivity; retrieve in a fresh session/restart; validate relevance, abstention, dedupe, corrections, conflicts, expiry/reset/tombstones/checkpoints.
- Prove other owner/family accounts cannot retrieve personal memory or source documents.
- Verify direct media access in source/debug as well as native profiles. Baseline
  source DEBUG routing served a synthetic file anonymously; native owner handling
  must be reused before attaching private files to that profile.
- Finance tool results remain canonical, with structurally controlled values/currency; contradictory model prose is suppressed.
- Current document scope is verified closure fields and owned memories. Test stale/deleted/conflicting evidence, citations, injection and missing-evidence abstention. Broader Q&A requires a separate ingestion/evidence acceptance corpus.
- Persistent chat history is NOT_IMPLEMENTED at baseline; do not infer it from TravelMessage or a screenshot.
- For trained predictions, require sufficient genuine consenting labels, chronological holdout, leakage checks, baselines, confidence calibration, freshness and drift. A registry flag or fallback score does not prove accuracy.

### Provider acceptance

OpenAI/S3 real activation is currently **BLOCKED_APPROVAL**. Rail/bureau/live inventory can also require contracts. Use the register to distinguish each.

OpenAI tests require current approved model/prices, public synthetic query, exact request/response validation, measured tokens/reservations/caps, timeout/error redaction and no automatic paid retry. Private memory/financial uploads remain forbidden.

S3 tests require dedicated private account/bucket/prefix, owner headers/IAM/private ownership/SSE and authenticated ciphertext, startup/periodic/shutdown/offline retry, lost acknowledgements/partial download, corruption/version/owner mismatch, concurrent updates, tombstones/pruning and trusted checkpoint restoration. No raw DB/WAL/SHM sync.

Travel acceptance requires approved endpoints/keys/contracts, actual freshness/expiry, live-vs-cached-vs-estimated labels, provider budgets and rights. Validate bike restrictions separately; a car route or research result is not verified road legality, booking availability or permits.

### Native and release gate

Build a fresh package from pinned candidate SHA using existing package tooling; verify manifest/artifact hashes and scan contents for private DBs, keys, media and operator config. Test launcher/tray/server/worker/scheduler, static/offline fonts, login/CSRF, UI routes/themes/mobile, model-outage and restart persistence.

On a clean PC: install, launch, restart/sign-in, approved upgrade preserving private state, uninstall preserving documented data, repair/reinstall and offline prerequisites. No reuse of old build evidence for a changed source.

M20 must reject candidate substitution, dirty/diverged sources, ignored operator collisions, unexpected migrations/dependencies, credential exposure, missing/failed backup, financial changes and absent/scoped/stale approval. Historical M15 recovery waiver cannot silently apply.

M21 must execute a disposable end-to-end promotion, interruption/fault recovery and authorized rollback. Source-only rollback never blindly restores a stale DB over later writes; preserve evidence and schema compatibility.

### Recovery gate

Four statuses must remain distinct:

1. LOCAL_BACKUP_VERIFIED: consistent approved backup, authenticated decryption and independent disposable restore, file manifest/inventory, SQLite integrity/FK and canonical reconciliation.
2. OFF_DEVICE_COPY_VERIFIED: verified copied volumes/files/hashes from the actual destination.
3. PORTABLE_KEY_VERIFIED: genuinely usable without the old Windows profile; key retained separately and protected.
4. INDEPENDENT_DEVICE_LOSS_RESTORE_VERIFIED: complete decryption/restoration with off-device material in independent context.

A DPAPI blob copy does not establish stage 3. Hashes alone do not establish stage 1 or 4. Current HDD copy is user reported and stage 3/4 remain unverified under the release-specific M15 waiver. Do not restart cancelled sealing dialogs, export plaintext keys, delete old backups or invent storage destinations.

### Evidence receipt and completion

Each receipt contains release identifier/SHA, environment, data classification, exact test/check, result/count/skips, safe artifact hashes/paths, observed limitation and operator/approval scope. Never include credentials, private financial figures or raw exception/document text in a public report.

FULL ALFRED PRODUCT COMPLETE requires every confirmed in-scope feature's technical and applicable real acceptance, no unexplained financial/privacy issue, accepted recovery/package/release process and explicit decisions for optional/unknown requirements. Open providers/AI hypotheses/heuristics remain labelled honestly.

Current completion decision: **NOT COMPLETE**. No new real-account, real-provider, clean-PC, installer or device-loss PASS is claimed by this audit.

## Human acceptance checks

_Moved from `docs/MANUAL_ACCEPTANCE.md` on 2026-12-03._

**Current checklist — 2026-10-15:** Use [end-to-end acceptance](ACCEPTANCE.md#alfred-end-to-end-product-acceptance) for the integrated M15 baseline and all modules. Normal existing-account sign-in and visual acceptance remain PENDING. Historical HTTP/synthetic Chrome PASS does not close them. Credentials are entered normally, never in chat; account recovery/reset needs explicit authorization. Live delete/reset and financial corrections need specific approval.

Record the ALFRED executable SHA-256, Windows version, browser/version, date and
the tester's observations. Use disposable test accounts and checked synthetic or
anonymized documents. Automated browser/accessibility results do not replace
these observations.

### Windows sign-in

After saving other work, sign out and sign back into Windows normally. Do not
manually launch ALFRED first. Check that the startup entry is enabled in Windows
Startup apps and that ALFRED is already running. Open its local address, sign in
and confirm the expected data. Record any prompt, failure or manual intervention.
Registration alone is not a successful sign-in test.

### Screen reader and keyboard

Use Windows Narrator or the tester's normal screen reader with Chrome or Edge.

1. Reach sign-in, the main navigation and the main-content skip link using Tab.
   Check that each control announces an understandable name and its state.
2. Read dashboard totals and review notices. Check that the descriptions make
   clear which transactions are excluded and which amounts represent outflow.
3. Open Documents and expand a correction form. Navigate every field, enter a
   correction and wait through a live refresh. Confirm focus and input survive.
4. Save a resume, loan and credit-report correction. Confirm success/error
   feedback is announced and the saved value survives a page reload.
5. Test invalid input and an empty document queue. Check announcements, focus
   order and recovery without using a pointer.
6. Repeat the key tasks at 200% zoom and a narrow viewport. Confirm controls and
   values remain readable and reachable, including any scrolling table regions.

Record pass/fail and exact steps for each case, along with the screen reader
version. An automated absence of serious findings does not mean these passed.

### Real-document and model evidence

For each additional document, record the family/provider/layout, checked fields,
expected values, actual values and accepted corrections. Keep source files and
personal results in ignored local storage. Published evidence should contain
aggregate counts and synthetic examples only.

Model validation needs consenting users, independently observed targets and
evaluation separated by user and time. The local model audit reports sample,
quality, confidence and artifact blockers. Do not clear these gates using
duplicated samples, synthetic fits or labels computed from the input features.

### Separate PC

Follow [Windows acceptance](ACCEPTANCE.md#clean-pc-and-reboot-acceptance) for Fresh and Reboot phases,
then try a checked document, Settings and uninstall retention. Keep both proof
files and these manual observations. The transfer kit rejects its development
machine and mismatched executables; neither a temporary folder nor a process
restart substitutes for a separate PC and a Windows reboot.

## Clean-PC and reboot acceptance

_Moved from `docs/WINDOWS_ACCEPTANCE.md` on 2026-12-03._

**Current acceptance boundary — 2026-10-15:** M15 exact-source portable/native/synthetic browser results passed historically. A separate clean PC, actual installer install/upgrade/uninstall, real sign-in/reboot and normal-account acceptance remain PENDING. Do not reuse a process restart or an HTTP 200 as those results. [Authoritative acceptance plan](ACCEPTANCE.md#alfred-end-to-end-product-acceptance).

Use a separate Windows x64 computer with no project checkout, Python or Docker.
Extract `ALFRED-Windows-x64.zip` or install `ALFRED-Setup.exe` from the
release folder first.
An isolated folder on the development PC does not establish clean-PC acceptance.
For Smart App Control evidence on a signed release, also follow
[Windows code signing](NATIVE_WINDOWS.md#windows-code-signing).

The release folder contains the installer, both phase launchers, instructions
and an acceptance manifest. Copy the complete folder. Its manifest rejects
the development PC and an executable
whose hash differs from the supplied release. Reboot proof also records the
machine fingerprint and rejects a different PC from the Fresh phase.

Run in PowerShell, adjusting the executable path:

```powershell
.\verify_windows_acceptance.ps1 -Executable 'C:\ALFRED\ALFRED.exe' -Phase Fresh
```

This creates a separate synthetic account, inserts income of 42,000 and an
expense of 1,200, verifies 40,800 remaining through HTTP, and checks Settings.
It stops the test app and retains its data in `%LOCALAPPDATA%\ALFRED-acceptance`.
Choose `-EvidenceDirectory` with a new path for a repeat run.

Restart Windows normally after saving your other work. Then run:

```powershell
.\verify_windows_acceptance.ps1 -Executable 'C:\ALFRED\ALFRED.exe' -Phase Reboot
```

The second phase requires a changed Windows boot time and the same executable
hash. It signs back into the synthetic account and checks the same stored totals.
Perform both phases in the same calendar month. Neither phase restarts Windows
automatically. The app must be started after login; automatic startup is not
configured by this test.

Retain `fresh-proof.json` and `reboot-proof.json`, and record the Windows version,
whether Python/Docker were absent, installer versus portable use, and any prompts.
Also open the app with its test data folder and review the dashboard, upload an
anonymized checked document, use Settings, and test uninstall retention. Those
manual observations and a genuinely separate PC are needed to complete acceptance.
Use [Human acceptance checks](ACCEPTANCE.md#human-acceptance-checks) to record Windows sign-in,
screen-reader, keyboard and document observations.

### Offline and local AI check

Use the same synthetic test data folder. Record each result.

1. While online, run `ollama.exe pull all-minilm:latest` and
   `ollama.exe pull qwen3.5:4b` from ALFRED's `engine\ollama` folder.
   `ollama.exe list` must show both.
2. Disconnect the PC from every network, then start ALFRED. It must open and sign
   in, and an assistant question must get a local answer.
3. Stop the engine (`ollama.exe` in Task Manager) and ask again. ALFRED must keep working, report that the local model
   is unavailable, and keep the draft. Within two minutes ALFRED starts the engine again; retry the draft.
4. Reconnect the network only after recording these results.

The local synthetic baseline contains a test password only. Do not use this
script against an existing account or production data folder.

## Release-specific operator acceptance

_Moved from `docs/RELEASE_HUMAN_ACCEPTANCE.md` on 2026-12-03._

Record the release ID, exact candidate SHA, date, browser/Windows version and
PASS/FAIL/PENDING for each item. Sign in normally; never enter a password in
agent chat or evidence files. Synthetic HTTP/browser checks do not fill this list.

| Check | Observation | Status |
| --- | --- | --- |
| Existing-account login and logout | Expected historical records; session ends | PENDING |
| Dashboard | Canonical totals, INR convention and review notices | PENDING |
| Expenses and Banking | Owned transactions/accounts, unchanged fingerprints | PENDING |
| Loans and Investments | EMI/positions and canonical source amounts | PENDING |
| Family | Relationships preserved; financial visibility follows explicit opt-in | PENDING |
| Travel | Saved plans/preferences; cached/estimated availability labeled | PENDING |
| Documents | Owned evidence accessible; other users denied | PENDING |
| Ollama conversation | Local status, grounded references, outage draft/retry | PENDING |
| Encrypted memories | Owner-only review/correction/delete and restart persistence | PENDING |
| Interface | Light/dark, narrow viewport, keyboard and screen-reader behavior | PENDING |

For clean-PC/reboot/install/upgrade/uninstall evidence, use the existing
[Windows acceptance procedure](ACCEPTANCE.md#clean-pc-and-reboot-acceptance) and
[manual accessibility checks](ACCEPTANCE.md#human-acceptance-checks). A disposable directory on
this development PC does not prove separate-PC or installer lifecycle acceptance.

External recovery has four separate observations: copied archive integrity,
separate portable key recovery, authenticated decryption and independent restored
data reconciliation without this Windows profile. Hashes alone cannot prove these.
The previous M15 waiver remains specific to M15 and is not future authorization.

Attach safe evidence to a release-specific `record` input. Keep credentials,
financial values, documents and decrypted keys out of evidence and reports. A
recorded human attestation is labeled as such, rather than automatically verified.

## Local/LAN completion audit

_Moved from `docs/COMPLETION_AUDIT.md` on 2026-12-03 (the current parts; the rest is under [History](ACCEPTANCE.md#history))._

**Superseded current-state assessment — 2026-10-15:** The [whole-project audit](https://github.com/sourabh48/alfred_ai/blob/5cfb84d5f77d68ed1988fc01281c3304501d988a/artifacts/audit/ALFRED_WHOLE_PROJECT_AUDIT_20261015.md) and [master matrix](PROJECT_STATUS.md) replace the old current-status interpretation below. M15 was deployed and source-synchronized at 3932f391. Full product acceptance remains incomplete: normal real-account, current service health, clean-PC/installer, model quality and device-loss recovery are distinct. The dated September evidence below is preserved and must not be treated as fresh runtime proof.

Audit started: 15 September 2026. Continued: 18 September 2026 (Asia/Kolkata).
Initial baseline commit: `c31de65`. Sample-user continuation baseline: `a20435e`;
results cover the local working tree.

The [28 September continuation](https://github.com/sourabh48/alfred_ai/blob/5cfb84d5f77d68ed1988fc01281c3304501d988a/docs/WINDOWS_TRAY_VERIFICATION_20260928.md) records
tray controls, branded launcher, illustrated website, attribution and cleanup.

The [27 September release continuation](https://github.com/sourabh48/alfred_ai/blob/5cfb84d5f77d68ed1988fc01281c3304501d988a/docs/WINDOWS_PACKAGE_VERIFICATION_20260927.md)
records the previous installer/uninstaller, 407 passing backend tests and nine
passing Chrome workflows, plus six passing installer lifecycle checks. The
previous native executables retain the
[26 September runtime proof](https://github.com/sourabh48/alfred_ai/blob/5cfb84d5f77d68ed1988fc01281c3304501d988a/docs/WINDOWS_PACKAGE_VERIFICATION_20260926.md), including
23 packaged checks and 24 concurrent users. Observations interrupted by host
restarts are retained. The verification supervisor begins a fresh full window;
interrupted windows never combine into a pass. Use the verification startup
control's Status action for the current attempt and expected finish.
All 16 focused observation/supervisor tests passed.
Separate-PC and completed overnight acceptance remain open.

The [18 September hardening report](https://github.com/sourabh48/alfred_ai/blob/5cfb84d5f77d68ed1988fc01281c3304501d988a/docs/NATIVE_HARDENING_VERIFICATION.md) records
acknowledged queue recovery, the observed host reboot, 12-user concurrency,
mobile/accessibility fixes, document-layout regressions and project cleanup.
Clean-PC acceptance, elapsed scheduled outcomes and checked real-data accuracy
remain open; consult that report for current CI/package verification status.

**Result:** requirements are **not all accepted**. The 16 September tree
passed **373 non-browser tests and all six Edge workflows**. The sample-user
continuation fixed additional arithmetic, cache, ownership and presentation
defects. The active runtime is now native Windows with Waitress, Huey and SQLite;
Docker engine readiness is no longer a prerequisite. Real-data model validation
and broader real-user/document coverage remain. Fresh Windows/Chrome CI and the
bounded concurrency/mobile/accessibility checks passed on 18 September.

The 16 September operational continuation passed native SQLite runtime checks,
an isolated database/file restore, and persistence after restarting Django.
See [Native runtime and recovery proof](https://github.com/sourabh48/alfred_ai/blob/5cfb84d5f77d68ed1988fc01281c3304501d988a/docs/NATIVE_RECOVERY_PROOF.md).
On 17 September, Docker Desktop/Compose and WSL installation were confirmed,
but the Linux engine remains unverified because BIOS hardware virtualization
is disabled. Docker is optional for native operation; see
[Docker setup status](NATIVE_WINDOWS.md#docker-setup-status).

The native implementation and controls are documented in
[Native Windows](NATIVE_WINDOWS.md). Its verification script uses fresh data
folders to test real sign-up/API totals, private downloads, background jobs,
retries, a scheduled heartbeat, queued-job persistence, and a restored account.
The [17 September native verification](https://github.com/sourabh48/alfred_ai/blob/5cfb84d5f77d68ed1988fc01281c3304501d988a/docs/NATIVE_WINDOWS_VERIFICATION.md) records
378 passing backend tests, all six Chrome workflows, packaged OCR, native
background operation and backup/restore proof. Existing-account adoption left
all 55 table contents and 8,284 existing file hashes unchanged.

This checklist compares the README, project tracker, architecture and status notes
with implementation and recorded verification. Implementation, test results,
runtime operation and real-data maturity are separate checks. Synthetic fixtures
are regression evidence only. Public deployment and the planned RL learner are
outside this audit.

### Requirements checklist

| Requirement | Implementation at audit start | Verification / remaining work |
| --- | --- | --- |
| Accounts, family sharing and operational access | Implemented | Included in backend suite; browser login covered |
| Statement intake and financial consistency | Implemented | Deduplication/calculation regressions in backend suite; real-page statement correction passes |
| Budgets, daily guidance and financial baseline | Corrected in sample audit | Housing counted once, eligible spending aligned, current-month plan selected, forecast calendar corrected; independent arithmetic and edit tests |
| Sample-user values and readable output | Verified for core finance scenario | Signup plus 20 transactions through APIs; dashboard, budgets, loans, investments, empty and older-history browser checks; see [sample audit](https://github.com/sourabh48/alfred_ai/blob/5cfb84d5f77d68ed1988fc01281c3304501d988a/docs/USER_DATA_ACCEPTANCE.md) |
| Account ownership and derived-data refresh | Corrected in sample audit | Foreign account/loan links rejected; edits/deletes refresh cached user and consent-linked family views; in-flight invalidation regression |
| Loan consolidation and foreclosure reconciliation | Implemented | Lifecycle, cross-module calculations and linked retry records covered by regressions |
| Uploaded credit reports and loan synchronization | Implemented | Extraction/synchronization and retry regressions present; live bureau API remains absent |
| Investment PDF and email intake | Implemented | Partial/reordered holding retries preserve values and links; live mailbox requires configured access |
| OCR candidates, overlays and accepted corrections | Implemented | All correction families have backend coverage; statement and vehicle forms have local Edge proof; broader real layouts remain |
| Raw-upload retention and retry behavior | Implemented | Missing/purged original-file cases tested across all seven file scopes; retained corrections remain usable |
| Career, vehicle and advisory evidence | Implemented with heuristic/data limits | Outcome, freshness and failure-recovery contracts covered by regressions; fresh real outcomes still required |
| Supervised ML quality and freshness | Training implemented | Readiness gates enforced and regressions pass; poor expense quality, tiny datasets and proxy targets remain blockers |
| Browser interactions and CI | Runner/workflow implemented | Six local and six fresh CI Chrome workflows passed; Windows CI passed 394 backend tests and 21 native checks; broader manual accessibility/interaction coverage remains |
| Local stack and background jobs | Native Waitress/Huey/SQLite runtime implemented | Real HTTP, asynchronous execution, retry, scheduled heartbeat and queued-job restart verified in isolated data; optional PostgreSQL/Redis/Celery remains separate |
| Backup, restore and restart recovery | Native instructions and verification script exist | Native restore/process restart passed; observed host reboot retained 13 checked financial tables and 8,273 uploads; clean-PC acceptance remains |
| Cache performance | All 21 groups have staging proof | Native cache increments and 12 concurrent users with isolated correct totals passed; higher-volume real usage and tuning remain |
| Documentation and completion tracking | Reconciled | README shortened to current Windows usage, data/recovery and remaining acceptance; development commands moved to a dedicated guide; stale percentage estimates removed from README |

### Remaining requirements and their acceptance conditions

| Priority / area | What is left | Evidence needed to close it |
| --- | --- | --- |
| Local runtime | Native Windows selected; separate-PC acceptance remains | Install and run the packaged app on a clean Windows x64 computer |
| Recovery | Native restore, process restart and observed host reboot retention passed; interrupted jobs retained | Clean-PC reboot acceptance remains; reviewed retries apply to interrupted imports/training; physical power-cut testing is separate |
| LAN operation | A second device has not been tested | Trusted second-device login and API access, with the intended local firewall/bind configuration |
| Scheduled work | Actual Huey worker and heartbeat verified; sustained business outcomes remain | Observe evidence refresh, cleanup and permitted training across their full scheduled cycles |
| Browser breadth | Fresh Windows/Chrome CI, 12 concurrent users, five pages at four widths and automated accessibility passed | Extend document-family/forms and manual assistive-technology coverage beyond the recorded test scope |
| Cache/load | All 21 namespaces and native shared-cache increments covered; 12 users/60 writes with correct isolated totals passed | Higher-volume real workloads, longer capacity/latency measurements and TTL tuning |
| ML serving maturity | Expense validation failed its quality gate; other sample counts are tiny and some targets are proxies | Sufficient consenting real data, actual outcomes, chronological holdouts and passing quality/freshness gates for each model |
| Document maturity | Arbitrary or severely degraded layouts cannot be guaranteed | More reviewed real documents per family, accepted corrections, false-match and retry evidence |
| Career/vehicle/advisory maturity | Source/geography/catalog gaps and heuristic assumptions remain | More real salary, service-cost, condition and outcome records; healthy sources and calibrated predictions |
| Live integrations | Email/intake adapters tested with fixtures; approved official bureau pulls absent | Configured live account evidence for email, and a separately approved consented bureau integration if required |
| Usability | Developer readability review completed for core finance pages | Task-based testing with actual users and assistive technology; no claim of comprehensive human validation |

Future enhancements are tracked separately in [Future scope](ALFRED_2_0_REQUIREMENTS.md#future-scope):
generic vehicle naming, more source/catalog coverage, portfolio/job alerts and a
formal release acceptance registry. Public/cloud hosting and the planned RL
learner remain outside the active local/LAN requirement. No independent signed
requirements specification was present; this audit uses the README, architecture,
status/future-scope documents and live project-tracker definitions.

## History

Reports and notes removed on 2026-12-03, each at its last version:

| Document | Last version |
|---|---|
| `docs/ACCEPTANCE_20260925.md` | [ACCEPTANCE_20260925.md](https://github.com/sourabh48/alfred_ai/blob/5cfb84d5f77d68ed1988fc01281c3304501d988a/docs/ACCEPTANCE_20260925.md) |
| `docs/ALFRED_2_0_EXECUTION.md` | [ALFRED_2_0_EXECUTION.md](https://github.com/sourabh48/alfred_ai/blob/5cfb84d5f77d68ed1988fc01281c3304501d988a/docs/ALFRED_2_0_EXECUTION.md) |
| `docs/ALFRED_USABILITY_INTEGRATION.md` | [ALFRED_USABILITY_INTEGRATION.md](https://github.com/sourabh48/alfred_ai/blob/5cfb84d5f77d68ed1988fc01281c3304501d988a/docs/ALFRED_USABILITY_INTEGRATION.md) |
| `docs/CLAUDE_HANDOFF.md` | [CLAUDE_HANDOFF.md](https://github.com/sourabh48/alfred_ai/blob/5cfb84d5f77d68ed1988fc01281c3304501d988a/docs/CLAUDE_HANDOFF.md) |
| `docs/COMPLETION_AUDIT.md` | [COMPLETION_AUDIT.md](https://github.com/sourabh48/alfred_ai/blob/5cfb84d5f77d68ed1988fc01281c3304501d988a/docs/COMPLETION_AUDIT.md) |
| `docs/CONSOLIDATION_STATE.md` | [CONSOLIDATION_STATE.md](https://github.com/sourabh48/alfred_ai/blob/5cfb84d5f77d68ed1988fc01281c3304501d988a/docs/CONSOLIDATION_STATE.md) |
| `docs/D4_OWNER_ACCEPTANCE.md` | [D4_OWNER_ACCEPTANCE.md](https://github.com/sourabh48/alfred_ai/blob/5cfb84d5f77d68ed1988fc01281c3304501d988a/docs/D4_OWNER_ACCEPTANCE.md) |
| `docs/D4_PR20_CHANGE_MANIFEST.md` | [D4_PR20_CHANGE_MANIFEST.md](https://github.com/sourabh48/alfred_ai/blob/5cfb84d5f77d68ed1988fc01281c3304501d988a/docs/D4_PR20_CHANGE_MANIFEST.md) |
| `docs/D4_PR20_REVIEW.md` | [D4_PR20_REVIEW.md](https://github.com/sourabh48/alfred_ai/blob/5cfb84d5f77d68ed1988fc01281c3304501d988a/docs/D4_PR20_REVIEW.md) |
| `docs/M15_RECOVERY_ACCEPTANCE.md` | [M15_RECOVERY_ACCEPTANCE.md](https://github.com/sourabh48/alfred_ai/blob/5cfb84d5f77d68ed1988fc01281c3304501d988a/docs/M15_RECOVERY_ACCEPTANCE.md) |
| `docs/MASTER_M12A_VERIFICATION_20261001.md` | [MASTER_M12A_VERIFICATION_20261001.md](https://github.com/sourabh48/alfred_ai/blob/5cfb84d5f77d68ed1988fc01281c3304501d988a/docs/MASTER_M12A_VERIFICATION_20261001.md) |
| `docs/MASTER_M12B_VERIFICATION_20261001.md` | [MASTER_M12B_VERIFICATION_20261001.md](https://github.com/sourabh48/alfred_ai/blob/5cfb84d5f77d68ed1988fc01281c3304501d988a/docs/MASTER_M12B_VERIFICATION_20261001.md) |
| `docs/MASTER_M12C_VERIFICATION_20261001.md` | [MASTER_M12C_VERIFICATION_20261001.md](https://github.com/sourabh48/alfred_ai/blob/5cfb84d5f77d68ed1988fc01281c3304501d988a/docs/MASTER_M12C_VERIFICATION_20261001.md) |
| `docs/MASTER_M13A_VERIFICATION_20261005.md` | [MASTER_M13A_VERIFICATION_20261005.md](https://github.com/sourabh48/alfred_ai/blob/5cfb84d5f77d68ed1988fc01281c3304501d988a/docs/MASTER_M13A_VERIFICATION_20261005.md) |
| `docs/MASTER_M13B_PLAN_20261005.md` | [MASTER_M13B_PLAN_20261005.md](https://github.com/sourabh48/alfred_ai/blob/5cfb84d5f77d68ed1988fc01281c3304501d988a/docs/MASTER_M13B_PLAN_20261005.md) |
| `docs/MASTER_M13B_VERIFICATION_20261005.md` | [MASTER_M13B_VERIFICATION_20261005.md](https://github.com/sourabh48/alfred_ai/blob/5cfb84d5f77d68ed1988fc01281c3304501d988a/docs/MASTER_M13B_VERIFICATION_20261005.md) |
| `docs/MASTER_M13C_VERIFICATION_20261006.md` | [MASTER_M13C_VERIFICATION_20261006.md](https://github.com/sourabh48/alfred_ai/blob/5cfb84d5f77d68ed1988fc01281c3304501d988a/docs/MASTER_M13C_VERIFICATION_20261006.md) |
| `docs/MASTER_M13D_VERIFICATION_20261006.md` | [MASTER_M13D_VERIFICATION_20261006.md](https://github.com/sourabh48/alfred_ai/blob/5cfb84d5f77d68ed1988fc01281c3304501d988a/docs/MASTER_M13D_VERIFICATION_20261006.md) |
| `docs/MASTER_M14A_VERIFICATION_20261007.md` | [MASTER_M14A_VERIFICATION_20261007.md](https://github.com/sourabh48/alfred_ai/blob/5cfb84d5f77d68ed1988fc01281c3304501d988a/docs/MASTER_M14A_VERIFICATION_20261007.md) |
| `docs/MASTER_PHASE01_VERIFICATION_20261001.md` | [MASTER_PHASE01_VERIFICATION_20261001.md](https://github.com/sourabh48/alfred_ai/blob/5cfb84d5f77d68ed1988fc01281c3304501d988a/docs/MASTER_PHASE01_VERIFICATION_20261001.md) |
| `docs/NATIVE_HARDENING_VERIFICATION.md` | [NATIVE_HARDENING_VERIFICATION.md](https://github.com/sourabh48/alfred_ai/blob/5cfb84d5f77d68ed1988fc01281c3304501d988a/docs/NATIVE_HARDENING_VERIFICATION.md) |
| `docs/NATIVE_RECOVERY_PROOF.md` | [NATIVE_RECOVERY_PROOF.md](https://github.com/sourabh48/alfred_ai/blob/5cfb84d5f77d68ed1988fc01281c3304501d988a/docs/NATIVE_RECOVERY_PROOF.md) |
| `docs/NATIVE_WINDOWS_VERIFICATION.md` | [NATIVE_WINDOWS_VERIFICATION.md](https://github.com/sourabh48/alfred_ai/blob/5cfb84d5f77d68ed1988fc01281c3304501d988a/docs/NATIVE_WINDOWS_VERIFICATION.md) |
| `docs/OWNER_ACCEPTANCE_2026-11-19.md` | [OWNER_ACCEPTANCE_2026-11-19.md](https://github.com/sourabh48/alfred_ai/blob/5cfb84d5f77d68ed1988fc01281c3304501d988a/docs/OWNER_ACCEPTANCE_2026-11-19.md) |
| `docs/OWNER_CHECKS_2026-11-18.md` | [OWNER_CHECKS_2026-11-18.md](https://github.com/sourabh48/alfred_ai/blob/5cfb84d5f77d68ed1988fc01281c3304501d988a/docs/OWNER_CHECKS_2026-11-18.md) |
| `docs/RUNTIME_06_09_15_EVIDENCE.md` | [RUNTIME_06_09_15_EVIDENCE.md](https://github.com/sourabh48/alfred_ai/blob/5cfb84d5f77d68ed1988fc01281c3304501d988a/docs/RUNTIME_06_09_15_EVIDENCE.md) |
| `docs/RUNTIME_11_EVIDENCE.md` | [RUNTIME_11_EVIDENCE.md](https://github.com/sourabh48/alfred_ai/blob/5cfb84d5f77d68ed1988fc01281c3304501d988a/docs/RUNTIME_11_EVIDENCE.md) |
| `docs/TRAVEL_CONTINUATION_VERIFICATION_20260930.md` | [TRAVEL_CONTINUATION_VERIFICATION_20260930.md](https://github.com/sourabh48/alfred_ai/blob/5cfb84d5f77d68ed1988fc01281c3304501d988a/docs/TRAVEL_CONTINUATION_VERIFICATION_20260930.md) |
| `docs/TRAVEL_RELEASE_VERIFICATION_20260929.md` | [TRAVEL_RELEASE_VERIFICATION_20260929.md](https://github.com/sourabh48/alfred_ai/blob/5cfb84d5f77d68ed1988fc01281c3304501d988a/docs/TRAVEL_RELEASE_VERIFICATION_20260929.md) |
| `docs/TRAVEL_T07_VERIFICATION_20261001.md` | [TRAVEL_T07_VERIFICATION_20261001.md](https://github.com/sourabh48/alfred_ai/blob/5cfb84d5f77d68ed1988fc01281c3304501d988a/docs/TRAVEL_T07_VERIFICATION_20261001.md) |
| `docs/USER_DATA_ACCEPTANCE.md` | [USER_DATA_ACCEPTANCE.md](https://github.com/sourabh48/alfred_ai/blob/5cfb84d5f77d68ed1988fc01281c3304501d988a/docs/USER_DATA_ACCEPTANCE.md) |
| `docs/UX_AUTOMATION_BRIEF_20261116.md` | [UX_AUTOMATION_BRIEF_20261116.md](https://github.com/sourabh48/alfred_ai/blob/5cfb84d5f77d68ed1988fc01281c3304501d988a/docs/UX_AUTOMATION_BRIEF_20261116.md) |
| `docs/UX_AUTOMATION_VALIDATION_20261117.md` | [UX_AUTOMATION_VALIDATION_20261117.md](https://github.com/sourabh48/alfred_ai/blob/5cfb84d5f77d68ed1988fc01281c3304501d988a/docs/UX_AUTOMATION_VALIDATION_20261117.md) |
| `docs/WINDOWS_PACKAGE_VERIFICATION_20260926.md` | [WINDOWS_PACKAGE_VERIFICATION_20260926.md](https://github.com/sourabh48/alfred_ai/blob/5cfb84d5f77d68ed1988fc01281c3304501d988a/docs/WINDOWS_PACKAGE_VERIFICATION_20260926.md) |
| `docs/WINDOWS_PACKAGE_VERIFICATION_20260927.md` | [WINDOWS_PACKAGE_VERIFICATION_20260927.md](https://github.com/sourabh48/alfred_ai/blob/5cfb84d5f77d68ed1988fc01281c3304501d988a/docs/WINDOWS_PACKAGE_VERIFICATION_20260927.md) |
| `docs/WINDOWS_TRAY_VERIFICATION_20260928.md` | [WINDOWS_TRAY_VERIFICATION_20260928.md](https://github.com/sourabh48/alfred_ai/blob/5cfb84d5f77d68ed1988fc01281c3304501d988a/docs/WINDOWS_TRAY_VERIFICATION_20260928.md) |
| `docs/releases/v1.0.0-preview.1.md` | [v1.0.0-preview.1.md](https://github.com/sourabh48/alfred_ai/blob/5cfb84d5f77d68ed1988fc01281c3304501d988a/docs/releases/v1.0.0-preview.1.md) |
| `docs/releases/v1.0.1-preview.1.md` | [v1.0.1-preview.1.md](https://github.com/sourabh48/alfred_ai/blob/5cfb84d5f77d68ed1988fc01281c3304501d988a/docs/releases/v1.0.1-preview.1.md) |
| `docs/releases/v1.1.0-preview.1.md` | [v1.1.0-preview.1.md](https://github.com/sourabh48/alfred_ai/blob/5cfb84d5f77d68ed1988fc01281c3304501d988a/docs/releases/v1.1.0-preview.1.md) |
| `docs/ai_progress/DECISIONS.md` | [DECISIONS.md](https://github.com/sourabh48/alfred_ai/blob/5cfb84d5f77d68ed1988fc01281c3304501d988a/docs/ai_progress/DECISIONS.md) |
| `docs/ai_progress/EXECUTION_BOARD.md` | [EXECUTION_BOARD.md](https://github.com/sourabh48/alfred_ai/blob/5cfb84d5f77d68ed1988fc01281c3304501d988a/docs/ai_progress/EXECUTION_BOARD.md) |
| `docs/ai_progress/FINAL_REVIEW_CHECKLIST.md` | [FINAL_REVIEW_CHECKLIST.md](https://github.com/sourabh48/alfred_ai/blob/5cfb84d5f77d68ed1988fc01281c3304501d988a/docs/ai_progress/FINAL_REVIEW_CHECKLIST.md) |
| `docs/ai_progress/HANDOFF.md` | [HANDOFF.md](https://github.com/sourabh48/alfred_ai/blob/5cfb84d5f77d68ed1988fc01281c3304501d988a/docs/ai_progress/HANDOFF.md) |
| `docs/ai_progress/KNOWN_ISSUES.md` | [KNOWN_ISSUES.md](https://github.com/sourabh48/alfred_ai/blob/5cfb84d5f77d68ed1988fc01281c3304501d988a/docs/ai_progress/KNOWN_ISSUES.md) |
| `docs/ai_progress/MASTER_ROADMAP.md` | [MASTER_ROADMAP.md](https://github.com/sourabh48/alfred_ai/blob/5cfb84d5f77d68ed1988fc01281c3304501d988a/docs/ai_progress/MASTER_ROADMAP.md) |
| `docs/ai_progress/STATE.json` | [STATE.json](https://github.com/sourabh48/alfred_ai/blob/5cfb84d5f77d68ed1988fc01281c3304501d988a/docs/ai_progress/STATE.json) |
| `docs/ai_progress/TEST_EVIDENCE.md` | [TEST_EVIDENCE.md](https://github.com/sourabh48/alfred_ai/blob/5cfb84d5f77d68ed1988fc01281c3304501d988a/docs/ai_progress/TEST_EVIDENCE.md) |
| `artifacts/audit/ALFRED_DEEP_REVIEW_BACKLOG.md` | [ALFRED_DEEP_REVIEW_BACKLOG.md](https://github.com/sourabh48/alfred_ai/blob/5cfb84d5f77d68ed1988fc01281c3304501d988a/artifacts/audit/ALFRED_DEEP_REVIEW_BACKLOG.md) |
| `artifacts/audit/ALFRED_DOCUMENTATION_RECONCILIATION_20261015.md` | [ALFRED_DOCUMENTATION_RECONCILIATION_20261015.md](https://github.com/sourabh48/alfred_ai/blob/5cfb84d5f77d68ed1988fc01281c3304501d988a/artifacts/audit/ALFRED_DOCUMENTATION_RECONCILIATION_20261015.md) |
| `artifacts/audit/ALFRED_WHOLE_PROJECT_AUDIT_20261015.md` | [ALFRED_WHOLE_PROJECT_AUDIT_20261015.md](https://github.com/sourabh48/alfred_ai/blob/5cfb84d5f77d68ed1988fc01281c3304501d988a/artifacts/audit/ALFRED_WHOLE_PROJECT_AUDIT_20261015.md) |
| `artifacts/audit/M14_RETAINED_BLOCKER_DISPOSITIONS.md` | [M14_RETAINED_BLOCKER_DISPOSITIONS.md](https://github.com/sourabh48/alfred_ai/blob/5cfb84d5f77d68ed1988fc01281c3304501d988a/artifacts/audit/M14_RETAINED_BLOCKER_DISPOSITIONS.md) |
| `artifacts/audit/M14_SECURITY_RELEASE_READINESS.md` | [M14_SECURITY_RELEASE_READINESS.md](https://github.com/sourabh48/alfred_ai/blob/5cfb84d5f77d68ed1988fc01281c3304501d988a/artifacts/audit/M14_SECURITY_RELEASE_READINESS.md) |
| `artifacts/audit/M15_INTEGRATED_RELEASE_20261014.md` | [M15_INTEGRATED_RELEASE_20261014.md](https://github.com/sourabh48/alfred_ai/blob/5cfb84d5f77d68ed1988fc01281c3304501d988a/artifacts/audit/M15_INTEGRATED_RELEASE_20261014.md) |
| `artifacts/audit/M15_PACKAGED_ACCEPTANCE_20261012.md` | [M15_PACKAGED_ACCEPTANCE_20261012.md](https://github.com/sourabh48/alfred_ai/blob/5cfb84d5f77d68ed1988fc01281c3304501d988a/artifacts/audit/M15_PACKAGED_ACCEPTANCE_20261012.md) |
| `artifacts/audit/M15_RELEASE_READINESS.md` | [M15_RELEASE_READINESS.md](https://github.com/sourabh48/alfred_ai/blob/5cfb84d5f77d68ed1988fc01281c3304501d988a/artifacts/audit/M15_RELEASE_READINESS.md) |
| `artifacts/audit/M15_UI_IMPLEMENTATION_20261012.md` | [M15_UI_IMPLEMENTATION_20261012.md](https://github.com/sourabh48/alfred_ai/blob/5cfb84d5f77d68ed1988fc01281c3304501d988a/artifacts/audit/M15_UI_IMPLEMENTATION_20261012.md) |
| `artifacts/audit/M15_UI_RELEASE_CANDIDATE_20261014.md` | [M15_UI_RELEASE_CANDIDATE_20261014.md](https://github.com/sourabh48/alfred_ai/blob/5cfb84d5f77d68ed1988fc01281c3304501d988a/artifacts/audit/M15_UI_RELEASE_CANDIDATE_20261014.md) |
| `artifacts/audit/M20_M21_CONTINUATION.md` | [M20_M21_CONTINUATION.md](https://github.com/sourabh48/alfred_ai/blob/5cfb84d5f77d68ed1988fc01281c3304501d988a/artifacts/audit/M20_M21_CONTINUATION.md) |
| `artifacts/audit/TRAVEL_IMPROVEMENT_BACKLOG.md` | [TRAVEL_IMPROVEMENT_BACKLOG.md](https://github.com/sourabh48/alfred_ai/blob/5cfb84d5f77d68ed1988fc01281c3304501d988a/artifacts/audit/TRAVEL_IMPROVEMENT_BACKLOG.md) |
| `artifacts/audit/TRAVEL_PLANNER_AUDIT.md` | [TRAVEL_PLANNER_AUDIT.md](https://github.com/sourabh48/alfred_ai/blob/5cfb84d5f77d68ed1988fc01281c3304501d988a/artifacts/audit/TRAVEL_PLANNER_AUDIT.md) |
| `artifacts/audit/TRAVEL_PROVIDER_RESEARCH.md` | [TRAVEL_PROVIDER_RESEARCH.md](https://github.com/sourabh48/alfred_ai/blob/5cfb84d5f77d68ed1988fc01281c3304501d988a/artifacts/audit/TRAVEL_PROVIDER_RESEARCH.md) |
| `artifacts/reinstall/AGENT_TOOLS_REINSTALL.md` | [AGENT_TOOLS_REINSTALL.md](https://github.com/sourabh48/alfred_ai/blob/5cfb84d5f77d68ed1988fc01281c3304501d988a/artifacts/reinstall/AGENT_TOOLS_REINSTALL.md) |
| `artifacts/reinstall/HARDWARE_BASELINE.md` | [HARDWARE_BASELINE.md](https://github.com/sourabh48/alfred_ai/blob/5cfb84d5f77d68ed1988fc01281c3304501d988a/artifacts/reinstall/HARDWARE_BASELINE.md) |
| `artifacts/reinstall/OLLAMA_CODEX_HYBRID_PLAN.md` | [OLLAMA_CODEX_HYBRID_PLAN.md](https://github.com/sourabh48/alfred_ai/blob/5cfb84d5f77d68ed1988fc01281c3304501d988a/artifacts/reinstall/OLLAMA_CODEX_HYBRID_PLAN.md) |
| `artifacts/reinstall/PRE_REINSTALL_VALIDATION.md` | [PRE_REINSTALL_VALIDATION.md](https://github.com/sourabh48/alfred_ai/blob/5cfb84d5f77d68ed1988fc01281c3304501d988a/artifacts/reinstall/PRE_REINSTALL_VALIDATION.md) |
| `artifacts/reinstall/PRE_WINDOWS_REINSTALL_CHECKPOINT.md` | [PRE_WINDOWS_REINSTALL_CHECKPOINT.md](https://github.com/sourabh48/alfred_ai/blob/5cfb84d5f77d68ed1988fc01281c3304501d988a/artifacts/reinstall/PRE_WINDOWS_REINSTALL_CHECKPOINT.md) |
| `artifacts/reinstall/PRIVATE_BACKUP.md` | [PRIVATE_BACKUP.md](https://github.com/sourabh48/alfred_ai/blob/5cfb84d5f77d68ed1988fc01281c3304501d988a/artifacts/reinstall/PRIVATE_BACKUP.md) |
| `artifacts/reinstall/REPOSITORY_CLEANUP_CLASSIFICATION.md` | [REPOSITORY_CLEANUP_CLASSIFICATION.md](https://github.com/sourabh48/alfred_ai/blob/5cfb84d5f77d68ed1988fc01281c3304501d988a/artifacts/reinstall/REPOSITORY_CLEANUP_CLASSIFICATION.md) |
