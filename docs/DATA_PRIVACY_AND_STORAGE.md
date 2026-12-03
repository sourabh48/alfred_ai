# Data Privacy And Storage

Post-audit development now routes source/debug and native media through the same
authenticated, owner-filtered handler. Anonymous, invalid-session, foreign-owner,
traversal and deleted-file regressions pass. This fix is not yet deployed; the
original AUD-11 reproduction remains historical evidence in the
[audit](https://github.com/sourabh48/alfred_ai/blob/5cfb84d5f77d68ed1988fc01281c3304501d988a/artifacts/audit/ALFRED_WHOLE_PROJECT_AUDIT_20261015.md).

**Current privacy boundary — 2026-10-15:** Local canonical finance SQLite is plaintext; M15 MemoryStore/index/journal encryption protects AI memory only. Read-only audit found broad local read grants on the private DB and runtime config; no ACL/key change was performed. Raw-upload cleanup is configurable, not a universal native default: native local-vault retention was explicitly deferred under ownership/deletion controls. Owner consent protects family financial summaries; it does not grant memory/document sharing. Real OpenAI/private cloud remain OFF; independent device-loss key recovery is UNVERIFIED. [Acceptance and recovery stages](ACCEPTANCE.md#alfred-end-to-end-product-acceptance).

ALFRED handles bank statements, credit reports, loan documents, resumes, and vehicle documents. Treat every production deployment as sensitive financial-data infrastructure.

## Current Encryption Status

- Email OAuth access and refresh tokens are encrypted before database save.
- Raw retention is an explicit runtime policy. `ALFRED_DELETE_SOURCE_UPLOADS_AFTER_EXTRACTION=true` deletes the binary after extraction and records `raw_file_retention`; the native local vault may retain owned files when that switch is false. Historical copies require their own retention policy.
- Deleting a document from Documents removes its record, the rows imported from it where ALFRED tracks that link, its search-index entry and its stored file once no other record uses that file. Backups made before the delete keep their own copy.
- Parsed fields remain in the application database: SQLite for native Windows, or PostgreSQL for the optional Compose runtime. ALFRED uses these records for dashboards, review queues, learning memory, and calculations.
- Client-side operational diagnostics strip browser route URLs and route paths before storage.
- True "developers cannot ever see user data" requires operational controls and, for raw documents, client-side encryption or local-only extraction. Server-side OCR/parsing means the server sees the file briefly during extraction.

## Local Hosting Default

Local hosted deployments should keep:

```bash
ALFRED_DELETE_SOURCE_UPLOADS_AFTER_EXTRACTION=true
```

With this enabled, uploaded files for these extraction families are deleted after the row is saved and parsed metadata is retained:

- bank and card statements
- resumes
- credit reports
- investment portfolio imports
- loan import documents
- loan closure / foreclosure documents
- vehicle documents and service invoices

Trip photos are user media, not extraction-only documents, and are not automatically deleted by this policy.
Trip videos are the same kind of private media: stored locally, served only to their owner, never shared; deleting
a video or resetting account data removes its file.

## What The App Keeps

The development FIN-MONEY Budget migration retains owner-scoped original float
representations and normalized cents in `BudgetMoneySnapshot` for recovery.
UserMoneySnapshot similarly retains original profile money for the development
User migration; profile APIs exclude it, owner reset removes it, and account
deletion cascades it. Neither snapshot type adds historical currency metadata.
CareerProfileMoneySnapshot retains original salary under the same owner boundary;
profile deletion keeps its unlinked recovery evidence, while owner reset/account
deletion removes it. It is not exposed by Career APIs and does not encrypt the DB.
MobilityMoneySnapshot similarly retains the original nine money fields and typed
source/parent links for the development Mobility migration. Source deletion
unlinks its evidence without recreating deleted records; owner reset/account
deletion removes owned snapshots, including orphans. Mobility APIs exclude these
snapshots. They share canonical database storage protections, not memory-journal
encryption, and do not establish historical currency.
This evidence is not exposed by Budget APIs. Deleting a Budget does not destroy
its recovery evidence; owner reset/account deletion removes that owner's
snapshots, including orphan rows. It lives in the canonical financial database
and shares that database's storage protections, not M15 memory encryption.
Historical backups may retain deleted evidence. This migration is not deployed.

ALFRED keeps only the database records needed for product behavior:

- parsed transaction rows and statement metadata
- extracted credit score and tradeline fields
- loan, foreclosure, and repayment metadata
- investment holdings metadata
- resume/JD structured fields and learning memory
- vehicle document fields and service logs
- savings goals (name, target, saved amount and optional date), removed by the owner's data reset
- nothing from speech: Speak recordings and Read aloud audio are processed in memory on this PC and never stored or sent
- parser status, confidence, and `raw_file_retention` audit metadata

## Local Storage Controls

The post-audit native launcher verifies its selected data directory before reading
configuration or starting writers. Fresh data/configuration, memory and backup
directories receive a protected owner/SYSTEM DACL. Parser/OCR files and disposable
recovery copies receive private permissions before sensitive bytes are written.
Inherited owner/SYSTEM access is accepted only below a verified private parent.
An existing unsafe directory is refused; existing keys/data are not replaced.
Source/debug startup also checks SQLite and file-backed caches before use, and
configuration files before reads. Retained media and Django streamed upload files
are protected before payload writes; this applies without the native launcher.
Existing unsafe storage requires the same explicit repair. Static assets remain
publicly serveable. Canonical SQLite is still plaintext, protected by access controls.
See the [explicit Windows repair procedure](NATIVE_WINDOWS.md#private-storage-permission-repair).
These are development protections, not evidence that production ACLs were repaired.
Filesystem permissions protect against other ordinary Windows identities; they
do not make data inaccessible to an authorized system administrator or the owner.

Use these controls before entering real financial documents:

- Keep the ALFRED host machine on a trusted private network.
- Do not expose port `8000` to the public internet.
- Use Windows Firewall or router rules to allow only trusted LAN devices if another device needs access.
- Keep `config/local.env` private and out of Git.
- Use a strong `DJANGO_SECRET_KEY`.
- Use a strong Windows account password and disk encryption where possible.
- Back up PostgreSQL and the media/artifact volumes regularly.
- Keep raw document deletion enabled unless you intentionally need retained source files.
- Give each family member their own account and use the family-link code instead of sharing passwords.

## Developer Access Boundary

For local hosting, the safest operating model is:

1. The owner runs the local machine and controls the Docker volumes.
2. Developers do not receive `config/local.env`, database dumps, raw documents, or machine access unless explicitly approved.
3. Updates are pulled from Git, then migrations and checks are run locally.

This does not make ALFRED zero-knowledge or establish filesystem access isolation. Runtime keys/configuration, canonical databases and retained files require effective OS permissions; the 2026-10-15 audit found broad local read grants requiring approved remediation.

## If You Need Stronger Privacy Later

The next step beyond this policy is a local-first or client-side encrypted document flow:

- browser or desktop client extracts text locally
- cloud receives only approved structured fields
- user-held keys encrypt any retained document copy
- server cannot decrypt raw files

That is a larger architecture change and would reduce server-side OCR convenience.

## Data Collection And Processing

_Moved from `docs/DATA_COLLECTION_AND_PROCESSING.md` on 2026-12-03._

**Processing scope — 2026-10-15:** M15 encrypted memory is supplementary knowledge, never financial authority. Public-only OpenAI consent is not private-document export permission. Travel uses dedicated provider/research state in addition to VerifiedExternalInsight; Nominatim is not a universally enabled default. OCR/parser confidence and inferred metadata require review. See [provider register](INTEGRATIONS.md#alfred-external-integration-register) for actual implemented/disabled/contract-dependent services.

### Purpose

This document explains how ALFRED collects, validates, stores, and uses data across the application, with emphasis on proof-backed processing, server-side timestamps, and career-risk timing.

### Data Sources

#### User-Provided Data

- profile fields such as role, skills, salary, income, rent, and city
- uploaded files such as resumes, bank statements, vehicle documents, service bills, and foreclosure or no-due documents
- manual records such as expenses, loans, behavioral signals, family or dependent records, service logs, and risk snapshots
- savings goals on the Budgets page: a name, an INR target, the amount saved so far and an optional target date
- pasted links such as job postings
- recruiter mails or pasted JDs, with optional attachment extraction in the career intake flow
- support-ticket summaries from the reports page

#### Internet-Backed Data

- macro indicators via World Bank
- market snapshots via Yahoo Finance
- news via Google News RSS
- job openings via Remotive
- travel geocoding and place discovery via OpenStreetMap Nominatim
- travel weather via Open-Meteo
- a once-a-day check of the official Union Budget site (indiabudget.gov.in) for a newer Budget year; it only shows a notice and never changes tax rules

These are stored through `VerifiedExternalInsight` records so ALFRED can keep source URLs, freshness windows, timestamps, and summaries.

### Collection Flow

#### Manual Forms

1. User submits a form from a dashboard.
2. Django API validates field shape and required values.
3. The record is stamped with the server-side internal clock before or during storage.
4. The record is stored under the authenticated user.
5. Downstream dashboards re-read the latest stored data and recalculate summaries.

#### File Uploads

1. User uploads a file.
2. The file is parsed into extracted text and structured payload.
3. Parser status and confidence are stored with the original file.
4. Relevance checks run where applicable.
5. Accepted data is saved; weak or unrelated data is either marked for review or rejected.

Central upload note:

- `/documents/` acts as a unified intake surface for statements, loan PDFs, vehicle documents, service bills, and resumes
- multi-file selection is supported on the main document-oriented upload surfaces, but files are still processed one by one so parser status, confidence, and verification stay attached to the correct document record
- the same file can still be consumed by its domain dashboard later, but intake metadata is retained centrally
- statement uploads now keep metadata even when no clean transaction table can be extracted, so partial understanding is not discarded
- low-confidence documents now enter a central review queue where accepted corrections are stored back onto the source record and fed into parser-learning memory
- accepted correction fields and retry outcomes now feed the same parser-learning memory across statements, resumes, vehicle documents, loan documents, credit reports, and recruiter/JD intake
- statement uploads can now queue background retries so broken or weak PDFs can be reprocessed later with deeper OCR coverage
- career uploads now accept broader resume formats including html, rtf, odt, and image-style CV files; scanned/image CVs remain review-bound until OCR is available on the server
- resume parser learning memory is stored per user, so parser calibration does not borrow patterns from other users' uploads

Loan-specific note:

- foreclosure or no-due documents must match the selected loan before the loan can be closed
- rejected closure documents can raise a summarized support ticket for superuser review
- support tickets are severity-triaged at creation time so low and medium issues can be auto-handled while high severity is escalated to developers
- manual user ticket creation is no longer the default UX; issue routing is now primarily system-driven

#### External Intelligence

1. ALFRED requests data from an allowlisted source.
2. The payload is normalized into a smaller internal structure.
3. A checksum, summary, freshness window, and timestamps are stored.
4. Fresh records are reused until stale.
5. Repeated upstream failures can trip a circuit breaker so the app stops hammering the same source temporarily.
6. Failed or deactivated stale records are cleaned up after retention windows.

### Processing Stages

#### Normalize

- skill lists are normalized for comparison
- transaction references are normalized before fingerprinting
- vehicle identifiers are normalized before matching
- external payloads are reduced to the fields actually used in dashboards

#### Verify

- resume uploads carry parser status and confidence
- job links must parse into enough structure for scoring
- vehicle documents are checked against the selected vehicle profile
- foreclosure documents are checked against lender text, closure keywords, and loan account references
- statement uploads keep document kind, parser status, confidence, and extracted hints so users and developers can see what ALFRED actually understood
- statement uploads also keep background retry state and accepted corrections so the document lifecycle remains auditable after the first parse attempt
- loan PDFs now expose detected document type such as sanction letter, repayment schedule, loan statement, or loan book
- repeated bank-statement uploads are filtered using account-scoped transaction fingerprints
- cached external signals keep source URL and verification metadata
- external-source cache records stay separate from user-owned records; user dashboards join them only at response-build time
- recommendation and tax advisory outputs now return freshness-backed evidence blocks instead of only opaque summaries

#### Score And Enrich

- finance dashboards compute cash flow, debt pressure, savings, recurring commitments, and lifestyle concentration
- finance dashboards now also compute an assets-versus-liabilities layer using active balances, investments, loans, and vehicle usage context
- behavioral dashboards compute stress and pattern signals
- career dashboards compute job fit, market risk, projections, and timing guidance
- career dashboards now also compute study recommendations from experience stage, latest job gaps, and live opening signals
- career dashboards now also compute compensation benchmark summaries when salary-bearing evidence is present in parsed openings or recruiter/JD intake
- investment dashboards now also compute verified market-context guidance with proof and freshness metadata
- relationship dashboards now blend partner inputs, household affordability pressure, and verified external planning context
- risk dashboards blend manual risk with finance, behavior, mobility, and external market context
- mobility dashboards compute compliance, service cost, trip cost, maintenance recommendations, and part-impact guidance from service history plus issue history
- support tickets are classified into severity, handler, and resolution route
- credit bureau reports are uploaded and reviewed in Documents; the separate credit score page was removed on 2026-11-06 and internal estimates are never labelled as CIBIL or bureau scores
- the tax optimizer applies only tax-year rules checked against the enacted law (2025-26 and tax year 2026-27 under the Income-tax Act, 2025) and warns when a newer Budget is published
- career opportunities show interview preparation prompts built only from the saved job match (no AI model or network call)
- savings goals show progress and an even monthly amount to reach the target by its date; progress is what you enter, not matched transactions
- portfolio guidance is rule-based general information; ALFRED records no age and gives no age-based advice

#### Store For Reuse

- raw user records remain in module tables
- parsed or extracted payloads remain attached to their source records
- accepted corrections remain attached to the same source records instead of being stored as an unlinked side channel
- verified external records are cached separately
- heavy dashboard summaries can also be stored as revision-keyed materialized payloads so repeated reads do not recompute the full graph every second
- support tickets store summarized issue context, internal-clock metadata, and triage routing context
- dashboards read the stored data rather than trusting transient request state

### Career Timing Logic

Career timing is not a generic "take risk now" flag. It is a blended readiness estimate that currently uses:

- current role and experience
- listed or manual skills
- latest parsed resume, if available
- latest job-fit analysis, if available
- current macro and job-market risk
- liquid cash across active non-credit accounts
- active loan EMI and rent or fixed monthly load

The result is a timing payload with:

- readiness score
- readiness level
- exact window start and end dates
- next review date
- recommended move types such as job switch, promotion ask, upskilling, or side-income bet
- blockers that should be resolved before a larger career risk

### What The System Does Not Do Yet

- unrestricted autonomous crawling
- self-training without explicit review boundaries
- guaranteed correctness for every uploaded format
- visual OCR confidence overlays and end-user parser correction queues
- official-source verification for every user-entered field across every module
- fully autonomous retraining or self-healing across unsupported modules without reviewed data boundaries

### Current Design Rule

ALFRED should prefer:

- source-backed data over unsupported claims
- parser confidence over silent acceptance
- explicit freshness windows over permanent cached assumptions
- circuit-breaker fallback over repeated failing upstream calls
- server-side internal-clock timestamps over browser-derived event timing
- scoped aggregation over loading entire histories when only a summary is needed
- live chart datasets or explicit empty states over demo or placeholder graph data
- user-scoped learning memory over cross-user parser contamination

## Ownership and release fingerprints

_Moved from `docs/OWNERSHIP.md` on 2026-12-03._

**Alfred - Finance Assistant** is a product of **Life on our Trails**.
Copyright © 2026 Life on our Trails. See [NOTICE.txt](../NOTICE.txt).

The persistent project identifier is
`4bd97575-d520-4add-b0db-0afe0661156f`. It appears in the website metadata,
packaged notice and release manifest. It identifies this project; it is public
and does not prevent copying or establish a cryptographic identity.

Each release includes `SHA256SUMS.txt` and `release-manifest.json`. Compare a
download's SHA-256 value with the official GitHub release to detect altered
files. The manifest also records the source commit and whether tracked source
files had uncommitted changes when packaged. These hashes are not digital
signatures. Windows code signing is not configured for the preview installer; see [Windows code signing](NATIVE_WINDOWS.md#windows-code-signing).

A public repository can be viewed and forked under GitHub's terms. Copyright
notices, checksums and attribution cannot make public code impossible to copy,
modify or reverse engineer. Third-party libraries retain their own licenses.
See [GitHub's licensing guidance](https://docs.github.com/en/repositories/managing-your-repositorys-settings-and-features/customizing-your-repository/licensing-a-repository).

No tracking, hidden callbacks, destructive anti-tamper logic or embedded secrets
are used for this attribution. Repository history preserves the development
record; released binary hashes preserve the identity of each published build.

## Local email token rotation

_Moved from `docs/EMAIL_TOKEN_ROTATION.md` on 2026-12-03._

**Operation boundary — 2026-10-15:** Verified fallback re-encryption tooling is present; live token re-encryption/old-key removal was not performed or authorized. Keep both decryptable key paths until separately approved backup/atomic apply/re-read verification. The unrouted legacy Gmail helper writes plaintext token JSON and must not be used for onboarding. [Provider register](INTEGRATIONS.md#alfred-external-integration-register).

EmailConnection OAuth access and refresh tokens are encrypted at rest with the
primary DJANGO_SECRET_KEY; DJANGO_SECRET_KEY_FALLBACKS permit temporary old-key
reads. Signing-key rotation alone does not rewrite existing encrypted tokens.

Do not run these commands on a private/live database without explicit operator
authorization. No live rotation was performed during M14 development.

1. Stop token writers and take a verified protected database/config backup.
2. Establish the new primary and keep old keys as temporary fallbacks in the
   untracked local environment. Never print or commit keys/token values.
3. Rehearse on a disposable copy using `manage.py reencrypt_email_tokens`.
   This defaults to dry-run and emits counts only. Any invalid token blocks key
   retirement; obtain the missing recovery key or separately reconcile that row.
4. With authorization, run `manage.py reencrypt_email_tokens --apply`.
   The transaction rotates fallback-encrypted values, encrypts legacy plaintext,
   verifies primary-only decryption after re-reading every non-empty value, and
   rolls back the entire run on invalid data, conflicts or verification failure.
5. Re-run dry-run: fallback, legacy and invalid counts must all be zero.
   Retain fallback keys in the protected recovery backup. Remove runtime
   fallbacks only after successful verification and confirming other signing-key
   consumers are covered; re-run primary-only dry-run and restart acceptance.

Current-primary ciphertext and empty/null fields remain unchanged. A repeated
apply is idempotent. No schema migration is needed. Existing timestamps, expiry,
provider/account ownership and connection status remain unchanged. Rotation
preserves the original Fernet issuance timestamp, following the existing
[MultiFernet rotation API](https://cryptography.io/en/latest/fernet/#cryptography.fernet.MultiFernet.rotate).

Rollback: keep writers stopped; restore the protected pre-rotation database and
its compatible key set if necessary. Never remove the only decryptable original
or overwrite newer accepted token writes. The command never removes keys.
