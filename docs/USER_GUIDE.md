# User guide

Using the local assistant and reviewing imported statements, loans and investments.

## Using the local assistant

_Moved from `docs/LOCAL_ASSISTANT_GUIDE.md` on 2026-12-03._

In **Data Sources**, choose **Check local knowledge readiness** to see your retained
document and owner-confirmed memory counts, latest save times and retention limits.
Opening the page leaves private storage unopened. The explicit check uses the
existing expiry and changed-source rules; document copies remain unverified evidence.
It runs locally without inference or external services. Use **Documents** to review,
add or remove consented sources, and **Memory, privacy and retention** for facts and
retention controls. An unavailable vault needs existing recovery controls and its
protected key backup; the check never creates replacement keys.

![Local knowledge readiness using synthetic data](images/usability/knowledge-readiness.png)

Pending bank, loan and investment reviews in **Data Sources** show their confirmation
deadline. **Reopen expired review** opens the retained preview with confirmation
blocked. Keep edited previews and re-upload the original for a fresh review; retry
an unedited source in **Documents**. An unavailable deadline needs inspection in the
source review. The center does not extend deadlines or retry an import automatically.

![Expired source review and recovery guidance using synthetic data](images/usability/review-expiry.png)

With approved local history enabled, type in **Search saved titles on this page**
to filter titles immediately. Choose **Search saved messages** to also find text
inside retained questions and answers, then reopen a matching conversation.
Search stays on this device, uses no AI provider and creates no plaintext index.
It scans at most 50 conversations with 20 turns each; expired or deleted history
cannot be found. Search phrases clear on navigation/reload. Saved answers remain
historical hypotheses, so reopen source records for current evidence.

![Finding a saved answer on a synthetic account, with the unsent draft preserved](images/usability/private-message-search.png)

If private history status is unavailable, page-only **Career application progress**
and **Reviewed records from one document** can still use their selected local sources.
Open **Private conversation history** and choose **Retry history status** to check
again without losing your draft or changing retention consent. General chat waits
for known status. A changed saved conversation must still be reopened before resuming.
Source ownership, current revisions and sign-in remain required.

![Retrying history status on a synthetic account without enabling retention or losing its draft](images/usability/history-status-retry.png)

Under **Include local records**, choose the records to use for this question.
The permission note names the selected read-only data tool. Expand **Available
local read-only tools** to see the current catalogue. These tools read your own
Finance records, reviewed statement/document evidence, recorded Career application progress or saved Travel preferences;
they do not make changes, book travel, trade or contact external providers.
General chat keeps its existing verified-memory and conversation controls.

If a local source read cannot return validated evidence within its budget, your
question stays in the composer. Review or reload the source, then retry. Database
and file reads finish safely; ALFRED discards late results. External MCP servers
are not enabled by this catalogue. New actions still require their separate review
and confirmation flow.

![Local read-only tool permissions and a retained question on a synthetic account](images/usability/local-tools.png)

For application progress, choose **My recorded Career application progress**, then
ask "Summarize my application progress". You can also use **Review application
progress with ALFRED** on Career. The snapshot shows recorded stages and follow-up
dates, with scan limits and missing dates explained. **Open source records** returns
to Career to review or update them. Reopen and ask again to see changes.

Career snapshots stay on the page even when conversation history is enabled.
They work without a model and do not verify that an application or message was sent.
No salary, contacts, resume text or job-description text is included.

If Career shows **Follow-up dates need review**, select the affected opportunity,
then choose **Review retained history and recovery**. Inspect the current source.
Choose a stage and an explicit date you can confirm, then select **Preview recovery**.
Review the new timeline and choose **Confirm recovery and retain original**, or
**Cancel review**. Nothing is sent to employers.

Confirmation starts a new owner-reported timeline. The exact original history stays
under **Prior retained timelines**; its older follow-ups do not count in the new
timeline. Reopen **Review retained history** to inspect it. Normal stage editing
becomes available after recovery. These reports are not independently verified.

Reviews expire after ten minutes and reject changed records or changed fields.
If confirmation is interrupted, retry the same card or reload Career. Each review
can save only once. Recovery supports at most five retained timelines and a bounded
source size; larger or incompatible records stay intact for separate review.

![A synthetic recovered timeline with its exact earlier source retained for review](images/usability/career-history-recovery.png)

![Synthetic Career history marked unavailable while a valid follow-up remains visible](images/usability/career-history-review.png)

![Recorded application progress on a synthetic account with history enabled and the Career snapshot kept page-only](images/usability/career-progress.png)

To create a savings goal, ask "add a savings goal Bike of 1000.25". To report
progress, ask "update Bike saved to 250.10". Review the name, amount and date in
the proposal, then choose **Confirm** or **Cancel**. Proposals expire after ten
minutes. If you change the goal elsewhere, ask again to obtain a fresh review.
Cancelled or expired cards cannot change a goal. These actions use the existing
Budgets validation locally and do not require a model or a paid API.

If confirmation is interrupted, retry the **same card** or check **Budgets**.
The same proposal can save only once, including after ALFRED restarts. A repeated
confirmation returns its receipt without overwriting subsequent changes. Reloading
the page clears the visible card; saved goals remain in Budgets. The local action
audit retains a keyed fingerprint and outcome, without the request, goal name or
amount. Clearing that audit makes its old proposals unavailable.

![Savings-goal review with synthetic values and an expiring Confirm card](images/usability/confirmed-action.png)

If local AI is unavailable, supported requests such as **Explain this record**
can still display current Finance, Loan, Investment, Budget or reviewed-statement
source cards. Select the owned record under **Include local records**, then ask.
ALFRED labels this as recorded evidence and supplies no model explanation or new
calculation. Open a citation to inspect verification, dates, currency and limitations.
Unsupported questions or changed evidence still require review; this recovery
does not enable cloud access or save a conversation turn.

![Current synthetic investment evidence recovered during a local adapter connection refusal](images/usability/offline-records.png)

Open **AI Assistant** from the sidebar. Under **Local answer style**, choose
Automatic, Concise, Detailed explanation, Comparison or Step by step. Enter your
question and press **Ask ALFRED**, or Ctrl+Enter. Automatic follows explicit
requests for brevity, detail, comparisons or steps. Answers have bounded lengths
and deadlines; detailed financial and document replies have a stricter limit.

Completed answers display headings, emphasis, inline code, fenced code blocks,
flat lists, quotes and simple pipe tables. Wide tables and code blocks can be
focused and scrolled with the keyboard. The same formatting appears when you
reopen a saved conversation; the original encrypted transcript is preserved.

Links, images and raw HTML supplied in answer text stay inert text. Verified source
links remain in the separate evidence cards. Questions and unverified streaming
previews remain plain text. Irregular or oversized tables fall back to text so
values are retained. Advanced Markdown and code syntax colouring are not supported.

![Formatted local comparison from a synthetic fictional prompt](images/usability/answer-format.png)

With private history off, local general-chat follow-ups can use up to three recent
turns from the current page. That dialogue stays in page memory. **New conversation**,
navigation or reload clears it. It is omitted when you choose cloud fallback;
private history remains a separate opt-in with retention and recovery controls.

![Local answer choices and conversation, using synthetic data](images/usability/local-answer-style.png)

Local general chat streams an **unverified preview** with history on or off.
Press **Stop generation** to cancel, including by keyboard. Stop, timeout or a
broken connection preserves the draft and labels any preview **Partial, unverified**.
It has no source links, memory promotion or history-save controls. Use **Retry**
to request a complete answer. If the output limit is reached, choose Concise or
narrow the question. Partial previews never enter saved history. With approved
history enabled, only completed, validated local answers are retained. If the final
response is lost after saving, **Retry** the same draft to recover its saved answer
without another turn or model call. A stopped connection may already have a completed
turn saved; reopen history to check. Follow-ups use the same bounded local context.

![Unverified preview and Stop generation, using synthetic data](images/usability/local-stream.png)

Figures and source-backed output are buffered until the complete response passes
validation. Source links and accepted answer controls appear only after validation.
Finance, saved financial records, statement evidence, verified loan closures and
Travel preferences also support **Stop generation** during local processing.
Their output stays buffered until source and answer checks finish. Stop preserves
the draft; local source reads finish safely and late results are discarded. Reopen
a citation to inspect the current record. Supported recorded-value questions can
still return canonical source cards when Ollama is unavailable.

Reviewed-record document questions and Career progress keep their fast page-only
responses. Consented cloud fallback retains its complete-response path. History
privacy and financial grounding rules still apply.

![Unsupported model figures withheld after local source validation, using a synthetic account](images/usability/domain-source-validation.png)

If Ollama is unavailable, the draft remains in the composer. Open Settings →
Diagnostics to check local inference, then use **Retry**. External fallback still
requires its separate public-query consent; the answer-style selection controls
local generation.

Private conversation history requires both local operator authorization and your
explicit consent with a retention period. Open the private-history panel to enable
it when available. Saved conversations can be reopened after restarting ALFRED.
The assistant uses a bounded selection of recent general-chat turns for follow-up
questions. Reopened answers are labelled historical and their sources may be stale.

Inside the private-history panel, **Search saved titles on this page** filters
the saved conversation list as you type. It searches titles, without sending the
search text to a server or model. Clear the search to see the full owned list.
Reopen a conversation, edit its title and press **Save conversation title** (or
Enter in the title field). This keeps the transcript and original expiry. If
another window changed it, reopen the conversation before retrying; your unsent
question remains in the composer.

![Renamed conversation and local title search, using synthetic data](images/usability/conversation-history-controls.png)

Conversation statements remain unverified dialogue. Saving a conversation never
adds verified memory facts or changes your financial records. For document or
financial questions, select the owned source and inspect its evidence cards.
Unsupported numeric or currency claims are withheld from AI prose. Check missing
evidence rather than treating a longer answer as greater certainty.

## Review and import a bank statement

_Moved from `docs/STATEMENT_IMPORT_REVIEW_GUIDE.md` on 2026-12-03._

This guide describes the current development candidate. Installation of that
candidate on the owner's runtime remains separately approved. The screenshot uses
a synthetic account and PDF; it contains no owner data.

1. Open **Expenses** or the **Statements** section of **Documents**. Choose a PDF
   and select **Extract for review** (or the statement upload button in Documents).
2. Open **Review extracted rows** beside the uploaded file. Extraction saves a
   preview and retains the source. It does not create accounts or transactions.
3. Open the original source. Check the account number, date, amount, debit/credit
   direction and closing balance. Parser confidence describes extraction quality;
   it does not authenticate a bank or verify the values.
4. Correct any values and select **Save corrections and review again**. The
   original extracted values remain visible under each row. Save each page before
   moving between pages; up to 100 rows appear on a page.
5. Review the displayed new/duplicate counts and proposed account closing balance.
   Select the review checkbox, then **Confirm reviewed import**. The existing
   canonical services add new transactions and record the supplied closing balance.
6. Return to Expenses to inspect the account and dashboard. Reopening a confirmed
   preview shows its confirmed status. Repeating the same confirmation returns its
   receipt without posting again.

![Statement review with original extraction and an owner correction](images/usability/statement-review.png)

Separate loan postings and closures are not approved by statement confirmation.
Currency is not inferred or converted. If an account or source changed while you
reviewed it, ALFRED rejects the stale confirmation; reopen the preview and check
the current values. An edited preview is preserved when retry is requested.

For a partial extraction, review the partial-page notice. **Documents → Retry**
prepares a new extraction for review; background processing cannot post its rows.
An extraction expires after 24 hours and a confirmation token after 30 minutes.
If confirmation expires, reopen the page; if the extraction itself expired, retry
the original. For an expired edited preview, keep its corrections and re-upload
the original as a new source. Sources and confirmation receipts are retained.

This bounded importer supports up to 2,000 extracted rows and an 8 MiB structured
extraction. Oversized or unreadable input is reported; missing balances are not
guessed. Other module imports have their own workflows and acceptance status in
the [usability milestone](USER_GUIDE.md#assistant-and-career-features-2026-11-11).

## Review a loan document

_Moved from `docs/LOAN_IMPORT_REVIEW_GUIDE.md` on 2026-12-03._

This guide describes the development candidate. Installing it over the owner's
application remains separately approved. Screenshots use synthetic data only.

1. Open **Loans**, choose lender PDFs and select **Extract Loan PDFs for Review**.
   Uploading saves an extraction and its original source; it changes no loans.
2. Select **Review extracted loans** beside the source in Loans or Documents.
   Open the retained original and check every field. Extraction confidence does
   not authenticate the lender or verify a balance.
3. Enter missing terms and correct extraction errors. Original values and their
   extracted, missing or owner-entered status remain visible. Currency and dates
   are never inferred. Select **Save corrections and review again** on each page.
4. Choose **Create a new loan**, **Link an existing loan**, or **Skip** for each
   row. Matching loans and conflicting values are shown. Linking preserves every
   existing loan field, including verified balances. Duplicate rows cannot create
   the same account twice. Closing loans uses the separate closure workflow.
5. Review all pages, select the approval checkbox, then **Confirm reviewed loan
   import**. Return to Loans to see the refreshed register and dashboard. Reopen
   the source from Documents to view its confirmed review without posting again.

![Loan document review on a narrow screen](images/usability/loan-review.png)

If a source, matched loan or draft changes, confirmation is rejected. Reload and
review the current values. A temporary failure rolls back the canonical writes;
the draft remains available for retry. Repeating an accepted confirmation returns
its receipt without creating another loan.

Drafts expire after 24 hours and confirmation tokens after 30 minutes. Reopening
renews the token. **Documents → Retry** prepares a new extraction for an unedited
draft; it cannot post loans or overwrite saved corrections. For expired edited
drafts, retain the corrections and upload the original again. Original files are
retained even when automatic extraction cleanup is enabled. Removing a reviewed
source, including a legacy upload, does not delete its canonical loan.

The bounded workflow supports 100 loan rows, 10 rows per page and 2 MiB of
structured extraction, subject to existing upload limits. Supported currencies
are INR, USD, EUR and GBP. Only existing canonical INR rules feed rupee totals;
there is no currency conversion. Sources that cannot supply reliable terms stay
unresolved until explicitly corrected or skipped.

## Review an investment statement

_Moved from `docs/INVESTMENT_IMPORT_REVIEW_GUIDE.md` on 2026-12-03._

This guide describes the development candidate. The screenshot uses a synthetic
PDF and account; installing the candidate remains separately approved.

1. Open **Investments**, select portfolio PDFs and choose **Extract for Review**.
   Uploading saves a draft and retains the source. It changes no holdings.
2. Select **Review extracted holdings** beside the file. Pending investment files
   also have a review link in the Documents review queue.
3. Open the retained original. Check asset identity, account, invested amount and
   current value. Positional amounts, inferred asset types and return assumptions
   are unverified. Extraction confidence does not authenticate a broker or issuer.
4. Correct missing or inaccurate values. Explicitly enter the currency and monthly
   contribution, including zero when appropriate. Select **Save reviewed values and
   review again**. Original extracted values remain visible. Save every page before
   moving to the next one.
5. Choose **Create**, **Link**, or **Skip** for each row. Matching uses asset name,
   institution and account together. Linking attaches evidence and preserves every
   existing holding field; conflicting document values do not overwrite valuations.
6. Review all pages, select the approval checkbox and **Confirm reviewed investment
   import**. Return to Investments to see the refreshed register and dashboard.
   Reopening or repeating the accepted confirmation cannot post twice.

![Investment document review](images/usability/investment-review.png)

If a draft, source or matching holding changes, ALFRED rejects the old confirmation.
Reload and review current values. Temporary posting failures roll back canonical
writes and preserve the draft. **Documents → Retry** extracts an unedited source
again; retries cannot post holdings or overwrite saved corrections.

Drafts expire after 24 hours; confirmation tokens expire after 30 minutes. Reopen
the page for a new token. For an expired edited draft, keep its corrections and
upload the retained original again. Original files remain available even if
automatic extraction cleanup is enabled. Removing a source preserves its holding.

The workflow supports up to 100 rows, 10 per page and 2 MiB of structured data,
within existing upload limits. Currency is never inferred or converted. Supported
choices are INR, USD, EUR and GBP; canonical rupee totals keep their existing rules.
This importer creates records or links evidence. Updating an existing valuation
uses the separate, explicit holding-edit controls.

## Assistant and Career features (2026-11-11)

_Moved from `docs/ALFRED_USABILITY_INTEGRATION.md` on 2026-12-03 (the current parts; the rest is under [History](ACCEPTANCE.md#history))._
### Expiry-aware source review navigation - 2026-11-11

USE-02/expired-review-navigation LOCAL_ACCEPTED / COMMITTED_LOCAL, source
0d34a7e753e783cf602e65b72e978897e64ec8ed on work/usability-integration. Bounded
owned bank/loan/investment review links explain expiry and safe edited-draft recovery.
No confirmation, retry, deadline or canonical-write change. Exact-source 77 backend/
3 Chrome PASS; four new Axe audits zero violations/manual contrast open. Source/
privacy/dependency/migration preflight and AST graph update PASS. No owner runtime,
schema, calculation, dependency or remote change. Baseline 85/143, extensions 0/13
unchanged; full USE-02 partial. Sprint's two leaves checkpointed; exact files,
receipts, limits and next executable instruction: STATE/TEST_EVIDENCE. Integration,
owner/CI/independent/package/release/MCP selection and 3.0 gates remain.


### Explicit knowledge source readiness - 2026-11-11

USE-02/knowledge-source-readiness LOCAL_ACCEPTED / COMMITTED_LOCAL at source
90f1ee90a9487e1d36a88cf9443825f083e0ca60 on work/usability-integration. Existing
Data Sources now offers an explicit local metadata-only vault check and recovery
links. Exact-source 99 backend/3 Chrome PASS; four new Axe audits zero violations,
manual contrast open. Source/privacy/dependency/migration preflight PASS; no owner
runtime/schema/financial/remote changes. Full USE-02 remains partial, baseline
85/143 and extensions 0/13 unchanged. Sprint continues safe preparation; canonical
integration, owner/CI/independent/package/release/3.0 gates remain. Exact files and
receipts: ai_progress/STATE.json and TEST_EVIDENCE.md.


### Cancellable domain chat - 2026-11-11

USE-03/cancellable-domain-chat LOCAL_ACCEPTED / COMMITTED_LOCAL on
`work/usability-integration`, final source 83f331994f9d672b852c105bc9970e4296ef794c,
base c1f850e229f5f3d21d9db802d6835a398196c6b5. Five existing local source scopes now
support Stop/retry; domain answers remain fully buffered, with source and financial
validation intact and canonical offline cards supported. Primary 1aee878 has 312
backend/8 Chrome PASS; final 83f3319 has 2 actual Waitress/Ollama PASS, no skips.
Four new Axe audits zero violations/manual contrast open. Final source/privacy/
dependency/migration preflight and AST graph update PASS. No owner runtime/remote/
calculation/schema/dependency/model-policy change; cache edit preserved. Baseline
85/143, extensions 0/13 unchanged. Full USE-03 and owner/CI/independent/package/release/
3.0 gates remain. READY_FOR_NEXT; no next task selected. Exact files/evidence and
next command: docs/ai_progress/STATE.json and TEST_EVIDENCE.md.

### Saved general streaming - 2026-11-11

USE-03/saved-general-streaming LOCAL_ACCEPTED / COMMITTED_LOCAL on
`work/usability-integration`, source `b9688647c776ce818a7ec4d2f218cd63639420a5`,
base `ba5d376df84fa179a9f124ca11198ce97cfd79d0`. Existing transport now serves
consented saved general chat through shared history/context/replay controls.
Transactional cancellation guard and honest completed-save/lost-response recovery
preserve drafts and single-turn retry. Exact-source 269 backend/6 Chrome/2 real
Waitress-Ollama PASS, zero skips; four new Axe audits zero violations/manual contrast
open. Clean source/privacy/dependency/migration preflight and AST graph update PASS.
No owner runtime/remote/schema/dependency/model-policy change; cache edit preserved.
Baseline 85/143 and extensions 0/13 unchanged. Full USE-03 and owner/CI/independent/
package/release/3.0 gates remain. READY_FOR_NEXT; no next task selected. Exact files,
receipts and next command: docs/ai_progress/STATE.json and TEST_EVIDENCE.md.

### Private message search - 2026-11-11

USE-03/private-message-search LOCAL_ACCEPTED / COMMITTED_LOCAL on
`work/usability-integration`, source `d1ba65750f95b1102d4a2cc32cb19c040a48791e`,
base `af2801d54b04acfc69bc39b27cc6bec775e731a1`. Bounded encrypted title/message
search reuses existing history/consent; no plaintext index, provider or excerpts.
Final-source 53 focused backend/6 Chrome PASS; four new Axe audits zero violations,
manual contrast open. Broader 261 backend PASS at b60d809 is recorded separately.
Windows new-process search at capacity PASS in 674ms, not a universal speed claim.
Final clean source/privacy/dependency/migration preflight and AST graph update PASS.
Owner/CI/independent/package/release/3.0 gates remain. No owner runtime or remote
change; cache edit preserved. Baseline 85/143 and extensions 0/13 unchanged.
READY_FOR_NEXT; no next task selected. Exact files, evidence and next instruction:
docs/ai_progress/STATE.json, TEST_EVIDENCE.md and docs/EXECUTION_STATE.md.

### History-outage page-only source recovery - 2026-11-11

USE-03/history-outage-page-only-sources LOCAL_ACCEPTED / COMMITTED_LOCAL on
`work/usability-integration`, source 9abff6e496dd009a6a1a7ef05fbe3dc92707f67d,
base 8d2a78f43aff8fb81e70f39ddae9bdcf63877214. Independent page-only questions work
without history status; metadata retry preserves drafts/consent and conflict/auth guards.
Exact-source 252 backend/5 Chrome PASS; four Axe audits zero violations/manual contrast
open. Real Ollama 1 FAIL in 32.770s at deadline, unchanged retry 1 PASS in 15.814s; both retained.
Clean source/privacy/dependency/migration preflight PASS; full release/CI/owner/package/
independent/3.0 gates remain open. No owner runtime or remote changes; cache edit preserved.
Baseline 85/143, extensions 0/13 unchanged. READY_FOR_NEXT; no next task selected.
Exact files, receipts and next command: docs/ai_progress/STATE.json,
TEST_EVIDENCE.md and docs/EXECUTION_STATE.md.

### Reviewed Career history recovery - 2026-11-11

USE-02/career-history-recovery LOCAL_ACCEPTED / COMMITTED_LOCAL on
`work/usability-integration`, sourcee2deec85ae6b4dd9475b6d785852545cc5496317,
base d33bd9f0884a5a7b7221c7a03315d77a7c363444. Owned preview/confirm/cancel recovers
an unavailable timeline with exact source retention and server-bound single-use review.
Exact-source246 backend/3 Chrome PASS; four recovery Axe audits zero violations/manual
contrast open. Actual private file-SQLite concurrency/new-process confirmation/replay
PASS; clean source/privacy/dependency/migration preflight PASS. Full parent/release/
owner/package/independent/CI/3.0 gates remain open. No owner runtime or remote changes.
Baseline85/143, extensions0/13 unchanged. READY_FOR_NEXT; no new task selected.
Exact files, receipts, limits and next command: docs/ai_progress/STATE.json,
TEST_EVIDENCE.md and docs/EXECUTION_STATE.md. Cache edit preserved.

### Career follow-up integrity - 2026-11-11

USE-04/career-follow-up-integrity LOCAL_ACCEPTED / COMMITTED_LOCAL on
`work/usability-integration`, source5a10279b58a1e6ade4806a3d0225b1a15ddc9d00,
basee9e35b7a62484de2f95292a333fc9a5c58060232. Shared Career history validation
repairs guessed dates/list crashes without rewriting invalid records. Exact-source
261 backend/3 Chrome PASS; four history Axe audits zero violations/manual contrast
open. Clean source/privacy/dependency/migration preflight PASS. No CI/push/PR/merge,
owner-runtime or deployment change. Release/owner/package/independent/3.0 gates
remain open. Baseline85/143, extensions0/13 unchanged. READY_FOR_NEXT, no next task.
Exact files, receipts, limitations and next command: docs/ai_progress/STATE.json,
TEST_EVIDENCE.md and docs/EXECUTION_STATE.md. Cache edit preserved.

### Career application progress - 2026-11-11

USE-04/career-application-progress LOCAL_ACCEPTED / COMMITTED_LOCAL on
`work/usability-integration`, source7643c25426a1bc65dcc92a09bc3d50ad0e8a9d93,
base05ac976828e913239f67c09ad21f15fc08e2262e. Exact-source337 backend/3 Chrome PASS;
four Career Axe audits zero violations/manual contrast open. Clean source/privacy/
dependency/migration preflight PASS. No CI/push/PR/merge/deployment or owner runtime
changes; technical/promotion/owner/package/independent/3.0 gates remain BLOCKED.
Baseline85/143, extensions0/13 unchanged; full USE-04 remains partial. READY_FOR_NEXT,
no next task selected. Exact files, receipts and next command: docs/ai_progress/STATE.json,
docs/ai_progress/TEST_EVIDENCE.md and docs/EXECUTION_STATE.md. Cache edit preserved.

### Local tool registry - 2026-11-11

USE-04/typed-read-only-tool-registry LOCAL_ACCEPTED / COMMITTED_LOCAL at
334db14b6ef51b35ad2d4bb5ac21cd617f7600a7 (base54eb766). Six existing adapters now
pass through typed owner/consent/output/deadline/audit controls and the actual chat UI.
296 backend/5 Chrome/1 real Ollama PASS; clean source/privacy/dependency/migration
preflight PASS. Full USE-04, MCP transport, owner/CI/package/independent/release gates
remain open. No owner runtime or remote change. READY_FOR_NEXT, no further selection.
Exact files/evidence: [STATE](https://github.com/sourabh48/alfred_ai/blob/5cfb84d5f77d68ed1988fc01281c3304501d988a/docs/ai_progress/STATE.json), [TEST_EVIDENCE](https://github.com/sourabh48/alfred_ai/blob/5cfb84d5f77d68ed1988fc01281c3304501d988a/docs/ai_progress/TEST_EVIDENCE.md).
