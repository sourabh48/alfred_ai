# Acceptance

How ALFRED features are accepted, and the checklists for the human, Windows and release checks.
Older dated reports are listed under [History](#history).

## How acceptance is recorded

- Each of the 143 capabilities in [PROJECT_STATUS](PROJECT_STATUS.md) has an "Acceptance" line with its basis.
  The 2.0 story ledgers record acceptance per story with linked evidence.
- Implemented is not accepted. A green CI run covers only its exact commit and is not product acceptance.
- The owner accepts rows, or delegates a check. Since 2026-12-09 Claude may validate pending rows on isolated
  synthetic data and record the evidence per row.
- A second Windows PC is not required (owner, 2026-11-14): an installation behaves the same on any PC.
- Record each result as PASS, FAIL, PENDING or NOT_RUN with the date, exact source or package SHA, environment
  and what was observed. Keep synthetic and real results apart.

## ALFRED end-to-end product acceptance

### Environments and approvals

| Environment | Allowed data and actions | Evidence needed |
| --- | --- | --- |
| Isolated automated tests | Synthetic users, disposable SQLite, media and queues, mocked providers | Exact test labels, counts, failures and skips |
| Packaged synthetic runtime | A fresh package from the exact SHA, isolated config and keys, loopback only | Static files, screenshots, native lifecycle and restart |
| Normal live user | The owner's own account and normal sign-in; read-only unless an action is explicitly approved | What was actually seen on screen |
| Real provider | An approved account with least privilege and capped synthetic requests | Account scope, costs, retries and retention |
| Disaster recovery | An approved off-PC backup plus a separately recoverable key | Decrypt and restore elsewhere, then check integrity and totals |

Never ask for a password in chat. If sign-in fails, diagnose it and offer the supported recovery flow.
Never create a replacement user to hide missing records.

### Normal-account checklist

| Area | What to do | Accepted when |
| --- | --- | --- |
| Sign-in and session | Sign in, sign out, close the browser, revoke a session | Right account; no private page after sign-out |
| Dashboard | Compare income, outflow, obligations, cash, savings and net worth with trusted records | Canonical values, each marked measured, estimated or unavailable |
| Expenses and banking | Accounts, filters, statement history, transfers and corrections | No duplicates or unexplained balance changes |
| Loans | EMI, principal, payment review, closure evidence | Verified and inferred states are distinct; no phantom EMI or double posting |
| Investments | Portfolio values, projection assumptions, sources | No stale quote shown as live; no guaranteed returns |
| Family | Relationships, sharing off until opted in, revoke | Nothing visible without consent |
| Travel | Saved plans, preferences, map, freshness labels | No invented availability |
| Documents | Own files, corrections, retry, delete, another user's ID refused | No paths or raw errors shown |
| Assistant | Model status, a grounded question with sources, outage and retry | No unsupported money figures; no silent paid fallback |
| Memory | Save, review, correct, delete, reset, restart | Owner-only encrypted store; deleted memories stay deleted |
| Look and access | Light and dark, keyboard, 360 px width, screen-reader announcements | Nothing clipped; no colour-only meaning |
| Online services | Each key's status, consent and limits | No key reaches the browser; synthetic success never shown as real |

Deleting, resetting or correcting real financial data needs specific owner approval. Show destructive controls on
synthetic data instead.

### Deterministic finance gate

- Seed an independent synthetic ledger through the authenticated APIs: rent, income, investment contributions,
  card and debt payments, transfer pairs, unclassified debits, several accounts and loans.
- Compare independently calculated `Decimal` results with the baseline, loan and investment outputs.
- Check zero, large, rounding, negative, invalid and non-finite values. NaN, Infinity and overflow must be refused.
- Check record fingerprints and ownership, partial imports, closure settlements and duplicate liabilities.
- Currency: each record keeps its own code, unknown stays unknown, totals group by currency and are never converted.
  Converted figures are display-only approximations.
- Migrations: rehearse forward, replay and supported reverse on a protected disposable copy, never the live database.

### AI, document and model gate

- Check the local model and its digest, vectors, limits, an engine outage and offline startup.
- Save owner-checked synthetic facts with their source and sensitivity. Retrieve them in a fresh session and after
  a restart. Check relevance, abstaining, duplicates, corrections, conflicts, expiry, reset and deletion.
- Prove that other owners and family members cannot retrieve personal memory or source documents.
- Finance tool results stay canonical. Model text that contradicts them is suppressed.
- Test stale, deleted and conflicting evidence, citations, prompt injection and abstaining when evidence is missing.
- Trained predictions need enough genuine consenting labels, a chronological holdout, leakage checks, baselines,
  calibrated confidence and freshness. A registry flag or fallback score does not prove accuracy.

### Provider acceptance

- Each online provider is listed in the [integration register](INTEGRATIONS.md#alfred-external-integration-register).
- A provider is accepted only with an approved account and key, measured limits and costs, redacted errors and
  no automatic paid retry. Private records are never sent to it.
- Gemini (each person's own key) stays off until the person opts in, and then answers public questions only.
- The nightly off-PC backup goes to the owner's Cloudflare R2 bucket, encrypted on the PC first and hash-checked
  after upload. Accept device-loss recovery only after an independent restore.
- Travel needs approved keys, real freshness and expiry, and live, cached and estimated labels. A car route or a
  research result does not prove motorcycle legality, availability or permits.

### Native and release gate

- Build a fresh package from the pinned SHA with the existing tooling. Check the manifest and hashes, and scan the
  package for private databases, keys, media and operator config.
- Test the launcher, tray, server, worker, scheduler, offline fonts, sign-in, pages, themes, narrow widths, a model
  outage and persistence across restart.
- Install, upgrade (keeping private state), uninstall (keeping documented data), repair and reinstall.
  Never reuse old build evidence for changed source.
- The release gates are described in [Development](DEVELOPMENT.md#local-release-gates-m20m21).

### Recovery gate

Four results stay separate:

1. LOCAL_BACKUP_VERIFIED: a consistent backup, authenticated decryption, a disposable restore, a file manifest,
   SQLite integrity and foreign keys, and reconciled totals.
2. OFF_DEVICE_COPY_VERIFIED: the copied files and hashes checked at the real destination.
3. PORTABLE_KEY_VERIFIED: the key works without the old Windows profile and is kept apart and protected.
4. INDEPENDENT_DEVICE_LOSS_RESTORE_VERIFIED: a full decrypt and restore from off-PC material elsewhere.

A copied DPAPI blob does not prove step 3. Hashes alone do not prove steps 1 or 4. Never export plaintext keys,
delete old backups or invent storage destinations.

### Evidence receipts

Each receipt has the release ID or SHA, environment, data class, exact check, result with counts and skips, safe
artifact hashes or paths, limits seen, and who approved what. Never include credentials, private financial
figures or raw document or error text in a public report.

## Human acceptance checks

Record the ALFRED executable's SHA-256, the Windows and browser versions, the date and what you saw. Use
disposable test accounts and synthetic or anonymized documents. Automated browser and accessibility results do
not replace these checks.

### Windows sign-in

1. Turn on Settings > Start with Windows, save other work, sign out of Windows and sign back in.
2. Do not start ALFRED by hand. Check that it is already running.
3. Open its address, sign in and confirm the expected data.
4. Record any prompt, failure or manual step. Registering the startup entry is not a sign-in test.

### Screen reader and keyboard

Use Windows Narrator (or your usual screen reader) with Chrome or Edge.

1. Reach sign-in, the main navigation and the skip link with Tab. Each control must announce a clear name and state.
2. Read the dashboard totals and review notices. It must be clear which transactions are excluded and which
   amounts are outflow.
3. Open Documents and expand a correction form. Move through every field, enter a correction and wait for a live
   refresh. Focus and input must survive.
4. Save a CV, loan and credit-report correction. Success and errors must be announced, and the value must
   survive a reload.
5. Try invalid input and an empty document queue without a mouse.
6. Repeat at 200% zoom and a narrow width. Everything must stay readable and reachable.

Record pass or fail and the exact steps for each, with the screen reader's version.

### Real documents and models

- For each real document, record the provider and layout, the checked fields, expected and actual values, and
  accepted corrections. Keep files and personal results in ignored local storage. Publish only counts and
  synthetic examples.
- Model validation needs consenting users, independently observed targets, and evaluation split by user and time.
  Duplicated samples, synthetic fits or labels computed from the inputs do not count.

## Clean-PC and reboot acceptance

The owner does not require this check (2026-11-14), but the kit is kept for anyone who wants it. The kit refuses
the development PC and any executable whose hash differs from the release. The Reboot phase must run on the same
PC as the Fresh phase, after a real Windows restart.

1. Extract `ALFRED-Windows-x64.zip` or install `ALFRED-Setup.exe` from the release folder. Copy the whole folder:
   it holds the installer, both phase scripts, instructions and an acceptance manifest.
2. Run the first phase in PowerShell, adjusting the path:

   ```powershell
   .\verify_windows_acceptance.ps1 -Executable 'C:\ALFRED\ALFRED.exe' -Phase Fresh
   ```

   It creates a separate synthetic account, adds income of 42,000 and an expense of 1,200, checks that 40,800
   remains, and checks Settings. Its data stays in `%LOCALAPPDATA%\ALFRED-acceptance`. Use a new
   `-EvidenceDirectory` for a repeat run.
3. Restart Windows normally, start ALFRED after signing in, then run:

   ```powershell
   .\verify_windows_acceptance.ps1 -Executable 'C:\ALFRED\ALFRED.exe' -Phase Reboot
   ```

   It needs a changed boot time and the same executable hash, signs back in and checks the same totals. Run both
   phases in the same calendar month.
4. Keep `fresh-proof.json` and `reboot-proof.json`. Record the Windows version, whether Python and Docker were
   absent, installer or portable use, and any prompts.

The synthetic account uses a test password only. Never run this script against a real account or data folder.
For a signed build, also follow [Windows code signing](NATIVE_WINDOWS.md#windows-code-signing).

### Offline and local AI check

Use the same synthetic data folder and record each result.

1. While online, run `.\ollama pull all-minilm:latest` and `.\ollama pull qwen3.5:4b` from ALFRED's
   `engine\ollama` folder. `.\ollama list` must show both.
2. Disconnect from every network and start ALFRED. It must open, sign in and answer an assistant question locally.
3. Stop the engine (`ollama.exe` in Task Manager) and ask again. ALFRED must keep working, say the local model is
   unavailable and keep the draft. Within two minutes it starts the engine again; retry the draft.
4. Reconnect the network only after recording the results.

## Release-specific operator acceptance

Record the release ID, exact SHA, date, browser and Windows version, and PASS, FAIL or PENDING for each line.
Sign in normally; never put a password in chat or evidence. Synthetic checks do not fill this list.

| Check | What to observe |
| --- | --- |
| Existing-account sign-in and sign-out | Expected records; the session ends |
| Dashboard | Canonical totals, currency labels and review notices |
| Expenses and banking | Own transactions and accounts, unchanged fingerprints |
| Loans and investments | EMIs, positions and canonical amounts |
| Family | Relationships kept; money visible only after opt-in |
| Travel | Saved plans and preferences; cached and estimated labels |
| Documents | Own evidence opens; other users are refused |
| Assistant | Local status, grounded references, outage draft and retry |
| Encrypted memories | Owner-only review, correction, deletion and restart persistence |
| Interface | Light and dark, narrow width, keyboard and screen reader |

Off-PC recovery has four separate observations: archive integrity after copying, recovering the portable key,
authenticated decryption, and reconciling restored data without this Windows profile. Attach safe evidence with
`release_gate.py record`. A recorded human statement is labelled as such, not as automatic verification.

## History

Removed dated reports stay in Git. Open them at their last version:

- Removed on 2026-12-17 (documentation tidy), last version at
  [`ef25bdcd`](https://github.com/sourabh48/alfred_ai/tree/ef25bdcd26f231b9719b4daa7538d4073b543cdb):
  [M14 live deployment 2026-10-11](https://github.com/sourabh48/alfred_ai/blob/ef25bdcd26f231b9719b4daa7538d4073b543cdb/docs/M14_LIVE_DEPLOYMENT_20261011.md),
  [M15 live deployment 2026-10-15](https://github.com/sourabh48/alfred_ai/blob/ef25bdcd26f231b9719b4daa7538d4073b543cdb/docs/M15_LIVE_DEPLOYMENT_20261015.md),
  [post-migration UI acceptance 2026-10-07](https://github.com/sourabh48/alfred_ai/blob/ef25bdcd26f231b9719b4daa7538d4073b543cdb/docs/POST_MIGRATION_UI_ACCEPTANCE_20261007.md),
  [Windows restoration 2026-10-06](https://github.com/sourabh48/alfred_ai/blob/ef25bdcd26f231b9719b4daa7538d4073b543cdb/docs/WINDOWS_RESTORATION_VERIFIED_20261006.md),
  [Codex continuation state](https://github.com/sourabh48/alfred_ai/blob/ef25bdcd26f231b9719b4daa7538d4073b543cdb/artifacts/audit/CODEX_CONTINUATION_STATE.md),
  [Codex master completion prompt](https://github.com/sourabh48/alfred_ai/blob/ef25bdcd26f231b9719b4daa7538d4073b543cdb/artifacts/audit/ALFRED_MASTER_COMPLETION_CODEX_PROMPT.md),
  [master audit continuation](https://github.com/sourabh48/alfred_ai/blob/ef25bdcd26f231b9719b4daa7538d4073b543cdb/artifacts/audit/ALFRED_MASTER_AUDIT_CONTINUATION.md),
  [M14 controlled promotion plan](https://github.com/sourabh48/alfred_ai/blob/ef25bdcd26f231b9719b4daa7538d4073b543cdb/artifacts/audit/M14_CONTROLLED_PROMOTION_PLAN.md).
  The same version holds this file's September 2026
  [local/LAN completion audit](https://github.com/sourabh48/alfred_ai/blob/ef25bdcd26f231b9719b4daa7538d4073b543cdb/docs/ACCEPTANCE.md#locallan-completion-audit),
  the 2026-11-11 [usability checkpoints](https://github.com/sourabh48/alfred_ai/blob/ef25bdcd26f231b9719b4daa7538d4073b543cdb/docs/USER_GUIDE.md#assistant-and-career-features-2026-11-11),
  the old tracker checkpoints in [PROJECT_STATUS](https://github.com/sourabh48/alfred_ai/blob/ef25bdcd26f231b9719b4daa7538d4073b543cdb/docs/PROJECT_STATUS.md)
  and the older [execution](https://github.com/sourabh48/alfred_ai/blob/ef25bdcd26f231b9719b4daa7538d4073b543cdb/docs/EXECUTION_STATE.md)
  and [CI](https://github.com/sourabh48/alfred_ai/blob/ef25bdcd26f231b9719b4daa7538d4073b543cdb/docs/CI_PIPELINE_STATE.md) checkpoints.
- Removed on 2026-12-03 (DOCS-CLEAN), last version at
  [`5cfb84d`](https://github.com/sourabh48/alfred_ai/tree/5cfb84d5f77d68ed1988fc01281c3304501d988a): the dated
  verification, acceptance and release reports in
  [docs/](https://github.com/sourabh48/alfred_ai/tree/5cfb84d5f77d68ed1988fc01281c3304501d988a/docs)
  (including `releases/` and `ai_progress/`), the audit reports in
  [artifacts/audit/](https://github.com/sourabh48/alfred_ai/tree/5cfb84d5f77d68ed1988fc01281c3304501d988a/artifacts/audit)
  and the reinstall notes in
  [artifacts/reinstall/](https://github.com/sourabh48/alfred_ai/tree/5cfb84d5f77d68ed1988fc01281c3304501d988a/artifacts/reinstall).
