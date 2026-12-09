# ALFRED 2.0

A privacy-first Windows application connecting personal finance, documents,
wealth, investment research, career, travel and local intelligence. ALFRED runs
locally or on your LAN using **Django + Waitress + Huey + SQLite**. Ollama is the
default AI route; encrypted memory and reviewed evidence supplement canonical
calculations. Planned 2.0 upgrades reuse this application rather than separate apps.

## Current verified status

Generated from the [canonical inventory and PR checkpoint](docs/PROJECT_STATUS.md).
Counts describe accepted scopes, not universal accuracy or production readiness.

<!-- BEGIN STATUS DASHBOARD -->
**Baseline: 115/143 (80.4%) verified.**

IMPLEMENTED_NOT_ACCEPTED: 10 | PARTIALLY_IMPLEMENTED: 14 | BLOCKED_APPROVAL: 0 | BLOCKED_EXTERNAL: 2 | NOT_IMPLEMENTED: 1 | COMPLETE_VERIFIED: 115 | OWNER_DESCOPED: 1

PR/CI: master `4b89e52` CI_FAILED on Chrome shard 2 only (run 48278090867: Linux, four Windows backend shards and native PASS; the one failing wait passes locally on the same commit; re-run pending). Last exact-head green: `8430b84` (run 47253583057). PR #16/#18/#19 closed by the owner 2026-10-27; PR #20/#21/#22 merged; no open PR. Master ruleset blocks deletion and force push since 2026-11-12 (RUNTIME-12). Pages rebuilds from master:/docs on every push.

Extensions: **0/13 accepted**; separate source-bound story ledger.

2.0 completion stories: **12/12 accepted**; all must be accepted before ALFRED 3.0 starts.

Assistant stories (assistant, ALFRED Link, AI speed and phone app): **20/50 accepted**, 1 owner-descoped; separate ledger.
<!-- END STATUS DASHBOARD -->

[Current task and exact resume](docs/EXECUTION_STATE.md) ·
[Requirements](docs/ALFRED_2_0_REQUIREMENTS.md) ·
[Dependency queue](docs/EXECUTION_QUEUE.md) ·
[143-capability evidence](docs/PROJECT_STATUS.md) ·
[Acceptance gates](docs/ACCEPTANCE.md#alfred-end-to-end-product-acceptance)

Implemented, verified, configured-provider, real-account, native/packaged and
production acceptance are separate states. A pushed branch is not a merged PR;
a merge is not deployment authorization. No current production health is claimed.

## Screenshots

Current source build with made-up sample data (`acceptance_demo`); no personal records.

| Dashboard | Assistant proposes, you confirm |
|---|---|
| ![Dashboard with financial overview](docs/assets/screens/dashboard.webp) | ![Assistant proposing a savings goal with Confirm and Read aloud](docs/assets/screens/assistant.webp) |
| **Savings goals** | **Travel planner** |
| ![Savings goals with progress](docs/assets/screens/budgets.webp) | ![Travel planner chat and saved plan](docs/assets/screens/travel.webp) |
| **Investments** | **Phone-width window** |
| ![Investment portfolio summary](docs/assets/screens/investments.webp) | <img src="docs/assets/screens/dashboard-mobile.webp" width="260" alt="Dashboard in a phone-width window"> |

## Features and coordinated upgrades

- **Finance and Wealth 2.0:** canonical income/expenses/loans/net worth, budgets,
  INR savings goals, a financial ZIP export, tax-year 2026-27 rules with a daily
  notice-only Budget check, reconciliation and source-grounded planning; expand
  reserves, snapshots, look-through and reviewable proposals. Preserve Decimal precision. Currency/FX/
  valuation policy remains unapproved; never infer denomination from location.
- **Career 2.0:** owned resume/JD/recruiter workflows, skill gaps, configurable
  Bengaluru/Java/Spring Boot/AWS search interests, job/application outcomes,
  interview preparation and evidence-labelled salary/career scenarios. No implicit sending.
- **Travel 2.0:** conversational discovery, private plans, private trip photos and videos, day/stop editing,
  motorcycle/pillion budgets, maps and dated evidence. Expand routed detours,
  independently supported restrictions, organizers/reminders and exports. Car
  routing never proves motorcycle legality; links do not establish bookings/permits.
  Stop distances are straight-line until an approved routing key enables road detours.
- **Investment 2.0:** owned portfolios, imports, evidence and scenarios; expand
  fundamentals/valuation, risk challenge, watchlists and goal-aware research.
  Portfolio guidance is rule-based general information, never age-based advice.
  Suggestions are uncertain; no automatic stock trading or unapproved market feed.
- **Shared intelligence:** owner-isolated documents/citations, encrypted learning
  candidates and reviewed packs, local models, quality/readiness checks, bounded
  jobs, offline recovery and explicit confirmation. Private Git sync stays disabled.
  The assistant can take spoken questions and read replies aloud fully offline
  (Whisper and Piper); the microphone is on only between Speak and Stop listening.

Aurelio is reference-only; TREK ideas are independently implemented; TradingAgents
uses compatible Python engine reuse through thin adapters. Career Ops business
behavior is incrementally ported into Django from the
[resolved repository](https://github.com/career-ops-hq/career-ops).
No new upstream integration is claimed. See the [pinned matrix](docs/UPSTREAM_REFERENCE_MATRIX.md),
[shared boundaries](docs/ARCHITECTURE.md#alfred-20-integration-boundaries) and
[CI/integration lanes](docs/CI_PIPELINE_STATE.md).

## Install and develop

For users: [Windows installation](docs/NATIVE_WINDOWS.md#install-and-use-alfred---finance-assistant), [package guide](docs/NATIVE_WINDOWS.md#standalone-windows-package)
and [native runtime/recovery](docs/NATIVE_WINDOWS.md). Existing downloadable previews
are historical artifacts; they do not contain every current development feature.
Never promote a package or modify production based only on this README.
On a checkout, double-click `Start ALFRED.cmd` to start and `Stop ALFRED.cmd` to stop.

ALFRED is local or LAN-hosted and should not be exposed to the public internet.
See [local hosting](docs/NATIVE_WINDOWS.md#local-hosting) and
[data privacy and storage](docs/DATA_PRIVACY_AND_STORAGE.md).

For developers: [development setup](docs/DEVELOPMENT.md), [repository map](docs/NATIVE_WINDOWS.md#repository-map-and-cleanup),
[Travel providers](docs/TRAVEL.md#travel-provider-policy-and-architecture) and [project instructions](AGENTS.md).
Keep secrets in ignored `config/local.env`; use the configured Python SDK and
isolated synthetic test data.

Keys (owner decision 2026-11-19):

1. **Each person's own keys** in Settings > Online services, encrypted per person: Google Maps Platform
   (`TRAVEL_GOOGLE_MAPS_API_KEY`, with Map Tiles, Places (New), Routes and Weather enabled; the one travel data source),
   Skyscanner once the partner account is approved (see [Travel providers](docs/TRAVEL.md#travel-provider-policy-and-architecture)),
   and optionally their own Alpha Vantage key.
2. **Built-in free keys** (Google, GitHub and Microsoft sign-in clients, FRED, Alpha Vantage, Reddit, OpenRouteService) are sealed into
   the installer at build time from the builder's private `config/local.env`; never committed. Sign-in redirect URI:
   `http://localhost:8000/auth/<google|github|microsoft>/callback/`. Sign-in confirms each person's email; there is no password or phone check.
3. **Career email**: each person ticks one of their own sign-in addresses (Gmail or Outlook) and grants send access on Google's or
   Microsoft's own screen; no address or app password is typed. Every email still needs its own review and Send.

No cloud deployment wiring or AWS runtime activation.

Check generated inventory views with the configured SDK:

```powershell
python scripts/project_execution.py --check
```

Use `--write` only after intentional tracker/requirements changes. The script is
network-free; it does not verify product behavior or activate integrations.

## Exact Codex commands

- **`continue`** — read EXECUTION_STATE, verify Git/HEAD, recover the current task
  and its incomplete step. Reuse valid evidence. If finished, report READY_FOR_NEXT
  and wait; do not start another task.
- **`next`** — checkpoint or explicitly defer the current task, select the next
  eligible queue item in phase/module order, execute that one task, then stop.
- **`status`** — read-only report of refs, PR/CI, task progress, baseline/modules,
  extensions, remaining categories and approval decisions. No source mutations.
- **`sprint`** — continuously select eligible scopes during this active execution;
  isolate section PRs, code while CI runs, and reconcile at milestones. Automatic
  merges require all review/protection/privacy/publication gates.

Before interruption, record exact tests/artifacts, refs, changed/dirty files,
blockers and the next command in EXECUTION_STATE. Never reset, clean, force-push,
automatically stash or overwrite uncertain work. Master/Pages publishing and
production require the documented approvals; do not bypass missing reviews or 403s.

## Historical evidence

The dated reports and original Git history remain intact. They establish only
what was tested then, not the acceptance of the current development branch.
[README at the prior checkpoint](https://github.com/sourabh48/alfred_ai/blob/5af834c/README.md)
retains the earlier distribution/setup record.

<details>
<summary>Recorded 2026-09-26 through 2026-10-15 release evidence</summary>

### Historical verification receipts

**Recorded Windows verification, 26–29 September 2026.** These are completed
checks within the scope of the linked reports, not a claim of universal accuracy.

| Check | Recorded result |
| --- | --- |
| Then-current launcher and tray | Real Windows icon registered and removed correctly; offline guide present |
| Then-current packaged native runtime | **23 checks passed** on 28 September |
| Then-current concurrent local usage | **24 users, 480 writes, zero errors** |
| Then-current installed upgrade | **1.0.1 → 1.1.0 passed**, existing records retained and uninstaller present |
| Backend regression suite | **466 passed**; 11 browser cases skipped and checked separately |
| Chrome browser workflows | **11 passed**, zero skips, including travel planning |
| Full installer lifecycle | **6 passed** on the previous release; current full uninstall acceptance remains open |
| Observation and supervisor logic | **16 focused tests passed** |
| Tray/native/launcher logic | **16 focused tests passed** after branding changes |
| OCR, backup/restore, mobile layouts and automated accessibility | Passed within the documented test scope |

[Travel preview release verification](https://github.com/sourabh48/alfred_ai/blob/5cfb84d5f77d68ed1988fc01281c3304501d988a/docs/TRAVEL_RELEASE_VERIFICATION_20260929.md) ·
[Previous tray and release verification](https://github.com/sourabh48/alfred_ai/blob/5cfb84d5f77d68ed1988fc01281c3304501d988a/docs/WINDOWS_TRAY_VERIFICATION_20260928.md) ·
[Previous release verification](https://github.com/sourabh48/alfred_ai/blob/5cfb84d5f77d68ed1988fc01281c3304501d988a/docs/WINDOWS_PACKAGE_VERIFICATION_20260927.md) ·
[Native runtime evidence](https://github.com/sourabh48/alfred_ai/blob/5cfb84d5f77d68ed1988fc01281c3304501d988a/docs/WINDOWS_PACKAGE_VERIFICATION_20260926.md) ·
[Completion audit](docs/ACCEPTANCE.md#locallan-completion-audit)

Still open: installation and reboot on a clean second Windows PC, a completed
continuous observation of scheduled jobs, manual screen-reader testing, heavier
real usage, and accuracy checks against independently reviewed documents and
outcomes. Model fitting alone does not establish accuracy. Optional LAN access
and live email/bureau integrations require their own configuration and validation.

The checkout includes [verification startup controls](docs/NATIVE_WINDOWS.md#verification-across-windows-sign-ins)
that retain interrupted reports and begin a fresh observation after sign-in.
Starting an observation does not count as passing it.


</details>
