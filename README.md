# ALFRED 2.0

A private personal assistant for Windows. It brings together personal finance, documents, investments,
career, travel and a local AI assistant in one app. ALFRED runs on your PC or your home network using
**Django + Waitress + Huey + SQLite**. The AI runs locally through Ollama. Money figures come from exact
calculations, never from the AI's own arithmetic.

## Verification status

Generated from the [requirement tracker](docs/PROJECT_STATUS.md). Counts describe accepted scopes, not perfect
accuracy or production readiness.

<!-- BEGIN STATUS DASHBOARD -->
**Baseline: 123/143 (86.0%) verified.**

IMPLEMENTED_NOT_ACCEPTED: 6 | PARTIALLY_IMPLEMENTED: 9 | BLOCKED_APPROVAL: 0 | BLOCKED_EXTERNAL: 0 | NOT_IMPLEMENTED: 0 | COMPLETE_VERIFIED: 123 | OWNER_DESCOPED: 5

PR/CI: last exact-head green on master: `952bc360` (CI #335, all 11 jobs passed, 2026-12-17); newer master commits need their own run. No open PR. Master ruleset 27070437 blocks deletion and force push (RUNTIME-12). Pages rebuilds from master:/docs on every push.

Extensions: **13/13 accepted**; separate source-bound story ledger.

2.0 completion stories: **14/15 accepted**; all must be accepted before ALFRED 3.0 starts.

Assistant stories (assistant, ALFRED Link, AI speed and phone app): **45/51 accepted**, 1 owner-descoped; separate ledger.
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

| Dashboard | Assistant proposes, you confirm |
|---|---|
| ![Dashboard with financial overview](docs/assets/screens/dashboard.webp) | ![Assistant proposing a savings goal with Confirm and Read aloud](docs/assets/screens/assistant.webp) |
| **Savings goals** | **Travel planner** |
| ![Savings goals with progress](docs/assets/screens/budgets.webp) | ![Travel planner chat and saved plan](docs/assets/screens/travel.webp) |
| **Investments** | **Phone-width window** |
| ![Investment portfolio summary](docs/assets/screens/investments.webp) | <img src="docs/assets/screens/dashboard-mobile.webp" width="260" alt="Dashboard in a phone-width window"> |

## What it does

- **Finance:** income, spending, loans, net worth, budgets and savings goals, kept in `Decimal`. Tax-year
  2026-27 rules, reconciliation and a financial ZIP export. Each record keeps its own currency; totals never
  convert. Converted amounts are display-only approximations.
- **Documents:** bank, loan and investment statements are read on the PC, and you review the result before
  it is saved.
- **Career:** your CV, job descriptions, recruiter messages, skill gaps, applications and interview notes.
  Nothing is sent without your review.
- **Travel:** plan a trip by chat, then edit days and stops, budgets (including motorcycle and pillion), maps,
  trip photos and dated evidence. Links never count as bookings or permits.
- **Investments:** your portfolios, imports and research. Guidance is general and rule-based. There is no
  automatic trading.
- **Assistant:** answers from your own records with citations, local speech in and out (Whisper and Piper),
  and every action waits for your confirmation.

How upstream projects are used is in the [upstream matrix](docs/UPSTREAM_REFERENCE_MATRIX.md) and the
[architecture](docs/ARCHITECTURE.md#alfred-20-integration-boundaries).

## Install and use

- Install: [Windows installation](docs/NATIVE_WINDOWS.md#install-and-use-alfred---finance-assistant) and the
  [standalone package](docs/NATIVE_WINDOWS.md#standalone-windows-package). Published installers are older
  previews and lack recent features.
- From a checkout: double-click `Start ALFRED.cmd` to start and `Stop ALFRED.cmd` to stop.
- Everyday use: [User guide](docs/USER_GUIDE.md).
- Backups: [Backup and restore](docs/BACKUP_AND_RESTORE.md).

ALFRED is local or LAN-hosted and should not be exposed to the public internet. See
[local hosting](docs/NATIVE_WINDOWS.md#local-hosting) and [data privacy and storage](docs/DATA_PRIVACY_AND_STORAGE.md).

### Keys (owner decision 2026-11-19)

1. **Your own keys** go in Settings > Online services, encrypted per person. That page lists each key, what
   ALFRED uses it for and where to get it (Google Maps Platform, flight prices, market research and others).
2. **Built-in free keys** (Google, GitHub and Microsoft sign-in, FRED, Alpha Vantage, Reddit, OpenRouteService)
   are sealed into the installer at build time from the builder's private `config/local.env`. They are never
   committed. Sign-in redirect URI: `http://localhost:8000/auth/<google|github|microsoft>/callback/`.
3. **Sign-in** is only through Google, GitHub or Microsoft and confirms your email. There is no password.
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
