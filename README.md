# ALFRED 2.0

A private personal assistant for Windows. It brings together personal finance, documents, investments,
career, travel and a local AI assistant in one app. ALFRED runs on your PC or your home network using
**Django + Waitress + Huey + SQLite**. The AI runs locally through Ollama. Money figures come from exact
calculations, never from the AI's own arithmetic.

## Verification status

Generated from the [requirement tracker](docs/PROJECT_STATUS.md). Counts describe accepted scopes, not perfect
accuracy or production readiness.

<!-- BEGIN STATUS DASHBOARD -->
**Baseline: 124/143 (86.7%) verified.**

IMPLEMENTED_NOT_ACCEPTED: 5 | PARTIALLY_IMPLEMENTED: 9 | BLOCKED_APPROVAL: 0 | BLOCKED_EXTERNAL: 0 | NOT_IMPLEMENTED: 0 | COMPLETE_VERIFIED: 124 | OWNER_DESCOPED: 5

PR/CI: last exact-head green on master: `952bc360` (CI #335, all 11 jobs passed, 2026-12-17); newer master commits need their own run. No open PR. Master ruleset 27070437 blocks deletion and force push (RUNTIME-12). Pages rebuilds from master:/docs on every push.

Extensions: **13/13 accepted**; separate source-bound story ledger.

2.0 completion stories: **15/15 accepted**; the owner let ALFRED 3.0 work start on 2026-12-28 while the rest stays open.

Assistant stories (assistant, ALFRED Link, AI speed and phone app): **54/60 accepted**, 1 owner-descoped; separate ledger.

Everyday-life stories (the former 3.0 list, part of 2.0 since 2026-12-31): **0/75 accepted**; separate ledger.
<!-- END STATUS DASHBOARD -->

[Current checkpoint](docs/EXECUTION_STATE.md) ·
[Requirements](docs/ALFRED_2_0_REQUIREMENTS.md) ·
[Task queue](docs/EXECUTION_QUEUE.md) ·
[Evidence for all 143 capabilities](docs/PROJECT_STATUS.md) ·
[Acceptance](docs/ACCEPTANCE.md)

Implemented, verified and accepted are separate states. A pushed branch is not a merge, and a merge is not a
deployment.

## Screenshots

Made-up sample data (`acceptance_demo`); no personal records.

| Home | Ask ALFRED proposes, you confirm |
|---|---|
| ![Home with the main money figures and today's list](docs/assets/screens/dashboard.webp) | ![Ask ALFRED proposing a savings goal with Confirm, Cancel and Edit](docs/assets/screens/assistant.webp) |
| **Money overview** | **Loan what-if** |
| ![Money in and out by month, and spending by category](docs/assets/screens/money.webp) | ![Prepayment check showing interest and months saved](docs/assets/screens/loans.webp) |
| **Job applications** | **Travel planner** |
| ![Job applications with stages and the next step](docs/assets/screens/career.webp) | ![Trip planned in chat](docs/assets/screens/travel.webp) |
| **Investments** | **On a phone** |
| ![Investment totals, allocation and outlook](docs/assets/screens/investments.webp) | <img src="docs/assets/screens/dashboard-mobile.webp" width="220" alt="Home on a phone"> |

More pictures and steps: [User guide](docs/USER_GUIDE.md).

## What it does

- **Finance:** income, spending, bills, loans, net worth over time, budgets and savings goals, kept in `Decimal`. Tax rules
  for 2025-26 and 2026-27, reconciliation and a financial ZIP export. Each record keeps its own currency; totals never
  convert. Converted amounts are display-only approximations. Decision cards compare choices with your own figures.
- **Household:** where things are, when warranties and papers end, an emergency card, the pantry and your recipes,
  voice notes and a full-screen wall display. Household records are encrypted on this PC.
- **Documents:** bank, loan and investment statements are read on the PC, and you review the result before
  it is saved.
- **Career:** a tracker for every application, job search across company boards, CV matching, drafts and interview
  notes. Nothing is sent without your review.
- **Travel:** plan a trip by chat, then edit days and stops, budgets (including motorcycle and pillion), maps,
  trip photos and dated evidence. Links never count as bookings or permits.
- **Investments:** your portfolios, imports and research. Guidance is general and rule-based. There is no
  automatic trading.
- **Research:** public sources compared side by side, with what could not be checked. Your records are never sent.
- **Assistant:** answers from your own records with citations, and local speech in and out (Whisper and Piper).
  Alarms, timers, lists, notes and bills to remember are saved as soon as you ask. Money records, trips and messages
  wait for your confirmation.

Third-party credits are in [NOTICE.txt](NOTICE.txt); design boundaries are in the
[architecture](docs/ARCHITECTURE.md#alfred-20-integration-boundaries).

## Install and use

- Install: [Windows installation](docs/NATIVE_WINDOWS.md#install-and-use-alfred---finance-assistant) and the
  [standalone package](docs/NATIVE_WINDOWS.md#standalone-windows-package). Published installers are older
  previews and lack recent features.
- From a checkout: double-click `Start ALFRED.cmd` to start and `Stop ALFRED.cmd` to stop.
- Everyday use: [User guide](docs/USER_GUIDE.md).
- Backups: [Backup and restore](docs/BACKUP_AND_RESTORE.md).

ALFRED is local or LAN-hosted and should not be exposed to the public internet. For your phone away from home, use the
built-in Remote access in Settings, which pairs each phone. To report a security problem, see [SECURITY.md](SECURITY.md). See also
[local hosting](docs/NATIVE_WINDOWS.md#local-hosting) and [data privacy and storage](docs/DATA_PRIVACY_AND_STORAGE.md).

### Keys (owner decision 2026-11-19)

1. **Your own keys** go in Settings > Online services, encrypted per person. That page lists each key, what
   ALFRED uses it for and where to get it (Google Maps Platform, flight prices, market research and others).
2. **Built-in free keys** (Google, GitHub and Microsoft sign-in, FRED, Alpha Vantage, Finnhub, Reddit)
   are sealed into the installer at build time from the builder's private `config/local.env`. They are never
   committed. Sign-in redirect URI: `http://localhost:8000/auth/<google|github|microsoft>/callback/`.
3. **Sign-in** is only through Google, GitHub or Microsoft and confirms your email. There is no password.
   Only a copy with no sign-in keys at all, such as a fresh checkout, shows a username and password form.
4. **Career email** uses one of your own sign-in addresses, after you grant send access on Google's or
   Microsoft's own screen. Every email still needs its own review and Send.

## Develop

- [Development and verification](docs/DEVELOPMENT.md): setup, tests, CI and release gates.
- [Project rules for coding agents](AGENTS.md).
- Keep secrets in the ignored `config/local.env` and test only with isolated synthetic data.

After changing the tracker, check the generated views (network-free; it does not test the product):

```powershell
python scripts/project_execution.py --check
```

Use `--write` only after an intentional tracker or requirements change.

## History

Dated reports and older evidence are listed in [Acceptance › History](docs/ACCEPTANCE.md#history), each at its
last version in Git.
