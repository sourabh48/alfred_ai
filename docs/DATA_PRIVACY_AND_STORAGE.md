# Data Privacy And Storage

ALFRED handles bank statements, loan documents, resumes, vehicle documents and private history. Treat every
install as sensitive financial-data infrastructure. Sensitive data stays on this PC; the outside services and what
each one receives are listed in [Integrations](INTEGRATIONS.md#alfred-external-integration-register).

## What is encrypted

- Saved AI memories, their index and restore journal use a vault key bound to the Windows user.
- Email OAuth access and refresh tokens are encrypted before they are saved. See
  [Local email token rotation](#local-email-token-rotation).
- Off-PC backups are encrypted on this PC before upload. See [Backup and restore](BACKUP_AND_RESTORE.md).
- The main SQLite database is **not** encrypted. Windows file permissions protect it (see
  [Local storage controls](#local-storage-controls)).

## Uploaded files

`ALFRED_DELETE_SOURCE_UPLOADS_AFTER_EXTRACTION` decides whether an uploaded file is kept after its fields are
extracted. It is off by default in the Windows app, which keeps owned files in its private local vault, and on by
default elsewhere. When it is on, these files are deleted once the parsed row is saved, and `raw_file_retention`
records what happened:

- bank and card statements
- resumes
- investment portfolio imports
- loan documents, including closure and foreclosure documents
- vehicle documents and service invoices

Trip photos and videos are personal media, not extraction documents, so this switch never deletes them. They are
served only to their owner; deleting one or resetting account data removes its file.

Deleting a document in **Documents** removes its record, the rows imported from it where ALFRED tracks that link,
its search-index entry, and its stored file once no other record uses it. Backups made earlier keep their own copy.

## What the app keeps

- parsed transaction rows and statement metadata
- loan, foreclosure and repayment details
- investment holdings
- resume and job-description fields, and parser learning memory (per person, never shared across people)
- vehicle document fields and service logs
- savings goals (name, target, saved amount, optional date)
- parser status, confidence and `raw_file_retention`
- money snapshots: when money fields moved from float to Decimal, each app kept the original values in an
  owner-scoped `*MoneySnapshot` table for recovery. APIs never show them. An owner data reset or account deletion
  removes them.

Nothing is kept from speech: **Speak** recordings and **Read aloud** audio are processed in memory on this PC.

## Local storage controls

The Windows launcher checks its data directory before it reads configuration or starts any writer. New data,
configuration, memory and backup directories get an owner-and-SYSTEM-only permission list. Parser and OCR files get
private permissions before any sensitive byte is written. An existing directory with unsafe permissions is refused,
and existing keys and data are never replaced. The fix is the
[private storage permission repair](NATIVE_WINDOWS.md#private-storage-permission-repair).

File permissions keep out other ordinary Windows accounts. They do not stop the PC's administrator or the owner.

Before entering real financial documents:

- Keep the PC on a trusted private network, and never expose port `8000` to the internet.
- If another device needs access, allow only trusted LAN devices in Windows Firewall or the router.
- Keep `config/local.env` private and out of Git.
- Use a strong Windows password and disk encryption where possible.
- Keep backups (see [Backup and restore](BACKUP_AND_RESTORE.md)).
- Give each family member their own account and use the family-link code instead of sharing sign-ins.

## Developer access boundary

1. The owner runs the PC and controls its data.
2. Developers do not receive `config/local.env`, database copies, raw documents or access to the PC unless the
   owner approves it.
3. Updates come from Git or a release; migrations and checks run on the owner's PC.

This is not zero-knowledge storage. Anyone with effective access to the data directory can read the database.

## Data collection and processing

### Where data comes from

From the person:

- profile fields (role, skills, salary, income, rent, city)
- uploaded files (statements, loan documents, resumes, vehicle documents, service bills)
- manual records (expenses, loans, family and dependants, service logs, risk inputs, savings goals)
- pasted job links, recruiter mails and job descriptions

From the internet, all public data (the full list is in [Integrations](INTEGRATIONS.md#alfred-external-integration-register)):

- World Bank indicators, Yahoo Finance and AMFI prices, Google News headlines and job feeds
- travel places, routes and weather from Google Maps Platform
- a daily check of indiabudget.gov.in for a newer Budget year, which only shows a notice and never changes tax rules

Public results are stored as `VerifiedExternalInsight` records with their source URL, freshness window and
timestamps. They stay separate from people's records and are joined only when a page is built.

### How it is processed

1. **Forms.** Django validates the fields, stamps the record with the server clock, and saves it under the signed-in
   person. Dashboards re-read the stored data.
2. **Uploads.** `/documents/` takes statements, loan PDFs, vehicle documents, service bills and resumes. Several files
   can be chosen at once, but each is parsed on its own so its status and confidence stay with it. A weak or unrelated
   file goes to the review queue; accepted corrections are saved on the source record and feed that person's parser
   learning. Weak statement PDFs can be retried later with deeper OCR. Repeated statements are de-duplicated with
   account-scoped transaction fingerprints.
3. **Loan closure.** A foreclosure or no-due document must match the selected loan before the loan can close. Loans
   never close automatically.
4. **Public data.** Requests go only to allow-listed sources. Payloads are cut down to the fields used, stored with a
   checksum and freshness window, and reused until stale. Repeated failures trip a circuit breaker.
5. **Dashboards.** Finance, career, investment, family, risk and mobility pages compute their figures from stored
   data. Heavy summaries may be cached by data revision. Charts show live data or a plain empty state, never demo data.

### Career timing

Career timing is a readiness estimate, not a "take a risk now" flag. It uses the current role and experience,
skills, the latest resume and job match, market risk, liquid cash, and loan EMIs plus rent. It returns a readiness
score and level, a date window, a next review date, suggested moves (switch, promotion ask, upskilling, side income)
and the blockers to clear first.

### Design rules

ALFRED prefers:

- source-backed data over unsupported claims
- parser confidence and review over silent acceptance
- explicit freshness windows over permanent cached assumptions
- server-clock timestamps over browser timing
- scoped summaries over loading whole histories
- per-person learning over shared parser memory

## Ownership and release fingerprints

**Alfred - Finance Assistant** is a product of **Life on our Trails**.
Copyright © 2026 Life on our Trails. See [NOTICE.txt](../NOTICE.txt).

The persistent project identifier is `4bd97575-d520-4add-b0db-0afe0661156f`. It appears in the website metadata,
packaged notice and release manifest. It is public and is not a cryptographic identity.

Each release includes `SHA256SUMS.txt` and `release-manifest.json`. Compare a download's SHA-256 value with the
official GitHub release to detect altered files. The manifest also records the source commit and whether tracked
files had uncommitted changes when packaged. These hashes are not digital signatures; the installer is unsigned (see
[Windows code signing](NATIVE_WINDOWS.md#windows-code-signing)).

A public repository can be viewed and forked under GitHub's terms, and attribution cannot stop copying. Third-party
libraries keep their own licences. See
[GitHub's licensing guidance](https://docs.github.com/en/repositories/managing-your-repositorys-settings-and-features/customizing-your-repository/licensing-a-repository).
No tracking, hidden callbacks, anti-tamper logic or embedded secrets are used for attribution.

## Local email token rotation

`EmailConnection` OAuth tokens are encrypted with the primary `DJANGO_SECRET_KEY`. `DJANGO_SECRET_KEY_FALLBACKS` lets
ALFRED read tokens made with an old key. Rotating the key alone does not rewrite saved tokens.

Never run these commands on a real database without the owner's approval.

1. Stop anything that writes tokens. Take a verified, protected backup of the database and configuration.
2. Set the new primary key and keep the old keys as fallbacks in `config/local.env`. Never print or commit keys or
   token values.
3. Rehearse on a disposable copy with `manage.py reencrypt_email_tokens`. It is a dry run by default and prints counts
   only. Any invalid token blocks key retirement.
4. With approval, run `manage.py reencrypt_email_tokens --apply`. In one transaction it re-encrypts fallback-key and
   legacy plain-text values, re-reads every value with the primary key only, and rolls back everything on any error.
5. Run the dry run again: fallback, legacy and invalid counts must all be zero. Keep the old keys in the protected
   backup. Remove them from the runtime only after this check, then restart and check again.

A repeated apply changes nothing. No migration is needed. Rotation keeps each token's original Fernet timestamp
([MultiFernet rotate](https://cryptography.io/en/latest/fernet/#cryptography.fernet.MultiFernet.rotate)).

Rollback: keep writers stopped and restore the protected pre-rotation database with its matching keys. The command
never removes keys.
