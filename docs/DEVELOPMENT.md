# Development and verification

**Current source workflow — 2026-10-15:** Start isolated work from the intended
committed development checkpoint. Never run tests against
F:/ALFRED/restored-runtime/db.sqlite3. Use disposable ALFRED_DATA_DIR, DATABASE_URL,
registry/cache/media/queues and an absent local env file; disable startup training
and real OpenAI/cloud. Obtain the configured SDK before Python commands. Existing
M20 history is integrated in the post-audit branch. Exact source pins, M16/M17
evidence and M18 clean-environment progress are in [Project Status](PROJECT_STATUS.md).
See the [roadmap](PROJECT_STATUS.md) and
[master prompt](https://github.com/sourabh48/alfred_ai/blob/5cfb84d5f77d68ed1988fc01281c3304501d988a/artifacts/audit/ALFRED_MASTER_COMPLETION_CODEX_PROMPT.md).

M18 removes the retired interactive OAuth/voice SDKs from direct requirements.
Historical constraint entries do not install those packages themselves. The older
development venv's shared-library fallback is not clean-install evidence; use the
recorded disposable venv and its receipts to resume validation.

Use Python 3.12 for the currently tested development environment. Packaged
Windows users can follow [Native Windows](NATIVE_WINDOWS.md) directly.
Run these commands from the repository root in PowerShell.

## Set up a fresh checkout

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install pip==26.2.2
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
$env:ALFRED_DATA_DIR = Join-Path $env:LOCALAPPDATA 'ALFRED-Development'
$env:DATABASE_URL = 'sqlite:///' + (Join-Path $env:ALFRED_DATA_DIR 'db.sqlite3').Replace('\', '/')
$env:ALFRED_AUTO_TRAIN_ON_STARTUP = 'false'
$env:ALFRED_MEMORY_OPENAI_AUTHORIZED = 'false'
$env:ALFRED_MEMORY_CLOUD_AUTHORIZED = 'false'
.\.venv\Scripts\python.exe alfred_native.py start
```

The native launcher creates local configuration, applies migrations, prepares
static assets and starts the server, worker and scheduler in the explicit
development data folder above. Keep it separate from production and source.
Existing unsafe storage is refused; do not bypass the ACL guard to start it.
Keep an existing `.venv` if it is already set up.

For Django's development server, set `ALFRED_LOCAL_RUNTIME=true` and use
`python manage.py runserver` with the selected environment. `runserver` is one
word; it starts only the development web server. Use the native launcher to
exercise background jobs too. Runtime secrets belong in untracked local files;
see [native configuration and data](NATIVE_WINDOWS.md#data-and-secrets).

## Backend checks

```powershell
$env:ALFRED_LOCAL_RUNTIME = 'true'
$env:ALFRED_AUTO_TRAIN_ON_STARTUP = 'false'
$env:ALFRED_RUN_BROWSER_TESTS = 'false'
.\.venv\Scripts\python.exe manage.py check
.\.venv\Scripts\python.exe manage.py test --noinput
```

Use a disposable checkout/data folder for wider integration work. Browser tests
are intentionally separate from the normal backend run; skipped browser cases
in that run are not browser verification.

Travel calendar tests skip until the pinned independent ICAL.js parser is present.
It is a test tool, ignored by Git and never loaded by ALFRED. Install it once per
checkout, from a network-enabled machine, with the commands in the "Prepare pinned
independent calendar test parser" step of `.github/workflows/browser-regression.yml`.
The release gate rejects skipped backend tests, so a skip here is not verification.

## Browser checks

```powershell
.\.venv\Scripts\python.exe scripts/run_browser_regressions.py --browser Chrome --require-browser --proof-label local-chrome
```

Use `--browser Edge --proof-label local-edge` for Edge. The runner enables
`ALFRED_RUN_BROWSER_TESTS=true`; `--require-browser` rejects an unavailable or
skipped browser run. Summaries, screenshots, HTML and supported browser logs go
to `artifacts/browser`, including `browser_regression_summary.json` and a labeled
summary. `--artifact-dir` or `ALFRED_BROWSER_ARTIFACT_DIR` can select another folder.
The CI workflow is `.github/workflows/browser-regression.yml`.
The complete browser suite runs on Windows with real user-bound encryption and
zero skips. Linux runs portable browser workflows and `tests.test_memory_platform`
to verify unsupported private storage fails closed; it has no plaintext fallback.
Linux results do not establish private-memory acceptance.

CI runs the complete discovered Windows suite in three measured shards. Existing
`native-windows`, `linux-secure-failure` and `selenium` check names remain; selenium
is now the aggregate and fails if any shard/job/proof is incomplete.
The backend gate is split the same way: `native-windows-shards` runs four measured
backend shards (`tests/backend_durations.json`) plus the native runtime check in parallel, and
`native-windows` is the aggregate that fails unless every backend module ran exactly once
on the exact commit. Re-measure the durations when a module is added to `BACKEND`. Each Windows
job gets fresh SQLite/data/media/cache/browser state and real DPAPI semantics.
The canonical `browser_regression_summary.ci-chrome.json` artifact stays available;
raw artifacts are named `browser-regression-artifacts-shard-{0,1,2}`. Do not treat
one shard, local collection, or a cancelled run as complete browser acceptance.

`--profile-tests` writes per-case timings/outcomes and setup/browser/login/artifact
phases in `test-results.<label>.json`. Use a fresh `--artifact-dir` for retained
evidence. `--collect-only` discovers without executing and cannot be combined with
`--require-browser`. A measured shard example is:

```powershell
.\.venv\Scripts\python.exe scripts/run_browser_regressions.py --browser Chrome --require-browser --shard-count 3 --shard-index 0 --durations-file tests/browser_durations.json --proof-label ci-chrome-shard-0 --artifact-dir artifacts/browser/shard-0
```

All three shard reports must match the committed inventory/duration manifest,
source and checkout SHA, run and platform; every intended test executes once with
zero skips. Add a new browser case by measuring it in the isolated runner and
updating `tests/browser_durations.json`; unmeasured IDs fail rather than disappear.
Timing weights are assignment inputs, not an observed speed improvement. Pip
caches cover requirements/constraints only. Never cache runtime, vault or user data.

## Native runtime and recovery

```powershell
.\.venv\Scripts\python.exe scripts/verify_native_runtime.py --browser --extended
.\.venv\Scripts\python.exe scripts/verify_native_runtime.py --executable dist/ALFRED/ALFRED.exe --browser --extended
```

These checks create isolated synthetic accounts and data. Extended verification
includes concurrent users, responsive pages and automated accessibility; it
requires the pinned axe-core package described in [Native Windows](NATIVE_WINDOWS.md).
Build instructions and the real overnight observer are also documented there.
Keep real Windows sign-in/reboot and [clean-PC acceptance](ACCEPTANCE.md#clean-pc-and-reboot-acceptance)
separate from a process restart test.

## Additional diagnostics

```powershell
.\.venv\Scripts\python.exe scripts/refresh_verified_evidence.py --require-healthy
.\.venv\Scripts\python.exe scripts/exercise_materialized_cache_traffic.py
```

The refresh command contacts configured sources and updates due evidence; it is
not a read-only check. Its proof is written under `artifacts/evidence`.
The cache exercise creates deterministic staging proof under `artifacts/cache`
for all 21 registered materialized namespaces. Staging proof does not establish
capacity under real workloads. See [recorded verification](https://github.com/sourabh48/alfred_ai/blob/5cfb84d5f77d68ed1988fc01281c3304501d988a/docs/NATIVE_HARDENING_VERIFICATION.md)
and the [completion audit](ACCEPTANCE.md#locallan-completion-audit) for results and limits.

The optional PostgreSQL/Redis/Celery runtime has its own
[Compose instructions](NATIVE_WINDOWS.md#local-hosting). Native Windows runs use Huey.

## Claude Code tooling migration

_Moved from `docs/CLAUDE_TOOLING_MIGRATION.md` on 2026-12-03._

Recorded 2026-10-31 against base `626c5bcf294004b3f238bc66551ec356bcbf89d2` on `development/alfred-integrated`. No ALFRED runtime file changed.

### Before and after

| Area | Before: Codex and legacy | After: Claude Code |
| --- | --- | --- |
| Instructions | `AGENTS.md` | `CLAUDE.md` imports `AGENTS.md` and adds Claude notes |
| ALFRED skills | `.agents/skills` | Same 5 copied to `.claude/skills` |
| Other skills | 11 JetBrains-sourced, Graphify, gstack, Ponytail | 2 security skills, Graphify and 6 Ponytail skills imported. Graphify and Ponytail run only when invoked by name |
| Agents | No agent definitions, only interface metadata | 10 read-only project subagents |
| Hooks | 1 Graphify, 3 Ponytail | None enabled, and no `.claude/settings.json` was created |

### Skills

Format: NAME | TYPE | SOURCE | VERSION | ENTRY POINT | COMPATIBILITY | STATUS

| Name | Type | Source | Version | Entry point | Compatibility | Status |
| --- | --- | --- | --- | --- | --- | --- |
| alfred-project-context | Project | `.agents/skills` | Unversioned | SKILL.md | Yes | RECOVERED, imported unchanged |
| alfred-finance-correctness | Project | `.agents/skills` | Unversioned | SKILL.md | Yes | RECOVERED, imported unchanged |
| alfred-travel-engineering | Project | `.agents/skills` | Unversioned | SKILL.md | Yes | RECOVERED, imported unchanged |
| alfred-security-review | Project | `.agents/skills` | Unversioned | SKILL.md | Yes | RECOVERED, imported unchanged |
| alfred-release-gate | Project | `.agents/skills` | Unversioned | SKILL.md | Yes | RECOVERED, imported unchanged |
| security-best-practices | Third party | `.agents/skills` (JetBrains/skills lock entry; authored by OpenAI) | Unversioned | SKILL.md | Yes | Imported unchanged |
| security-threat-model | Third party | `.agents/skills` (JetBrains/skills lock entry) | Unversioned | SKILL.md | Yes | Imported unchanged |
| graphify | Third party | `.codex/skills` | 0.9.76 | SKILL.md | Partial: CLI blocked on this host | Imported, runs only when invoked by name |
| ponytail, -audit, -debt, -gain, -help, -review | Third party, MIT | Codex plugin cache | 5.3.3 (4.11.0 not present) | SKILL.md | Yes, skills only | Imported, run only when invoked by name |
| gstack and gstack-* (56) | Third party | `~/.codex/skills` | 1.91.22.0 | SKILL.md | Not verified | DISABLED_PENDING_APPROVAL, not imported |
| integration-resilience-engineer, observability-integrator, performance-concurrency-advisor, schema-migration-planner, test-suite-builder, transaction-consistency-designer, project-context-ingestion | Third party | `.agents/skills` | Unversioned | SKILL.md | No: written for Kotlin and Spring | Not imported |
| refactoring-code | Third party | `.agents/skills` | Unversioned | SKILL.md | No: requires Rider | Not imported |
| playwright | Third party | `.agents/skills` | Unversioned | SKILL.md | Not needed: project tests use Selenium, and it depends on playwright-cli | Not imported |
| imagegen, openai-docs, review-agent, skill-installer | Codex system | `~/.codex/skills/.system` | Unversioned | SKILL.md | Codex only | Not imported |
| skill-creator | System | Codex system and Claude synced | Unversioned | SKILL.md | Yes | Existing global Claude entry reused |
| 12 other claude.ai synced skills | User | `~/.claude/skills/synced` | Managed | SKILL.md | Yes | Existing global entries reused |
| aws-security, aws-sdk-python-usage, other Bedrock or AWS skills, web-design-guidelines | Requested | Not found | None | None | None | MISSING, not invented |

No skill was newly created because all 5 ALFRED skills already existed. The legacy checkout's copies are older: its `alfred-project-context` still points to retired audit files. They were left in place and not imported.

Adaptation: the 7 Graphify and Ponytail `SKILL.md` copies gained `disable-model-invocation: true`. This keeps Graphify from trying a blocked CLI and keeps Ponytail's minimal-change rules out of finance and security work unless someone asks for them.

### Agents

| Discovered | Type | Status |
| --- | --- | --- |
| Claude agent definitions | None in repo, legacy or user folders | Nothing to convert |
| `agents/openai.yaml` in 10 `.agents` skills and in gstack skills | Codex interface metadata, not role prompts | Not converted |
| Development Council roles in `scripts/development_council.py` | Runtime system | Kept separate. `alfred_ai/council/` does not exist |

Configured as NEWLY_CREATED in `.claude/agents/`: project-architect, django-backend-reviewer, financial-correctness-auditor, security-privacy-auditor, ai-ml-auditor, investment-wealth-auditor, travel-career-reviewer, windows-release-auditor, test-quality-reviewer and independent-code-reviewer. Each is limited to Read, Grep and Glob, so none can edit files or run commands.

### Hooks

| Hook | Source | Finding | Status |
| --- | --- | --- | --- |
| `graphify hook-check` on PreToolUse Bash | `.codex/hooks.json` | Deliberate no-op. `graphify.exe` is blocked by Windows Application Control, so a direct copy would fail on each match | DISABLED_PENDING_APPROVAL |
| `graphify hook-guard search` | Graphify 0.9.76 | Valid Claude output through the uv tool Python. It tells Claude to run `graphify query` first, which the blocked command cannot do | DISABLED_PENDING_APPROVAL |
| Ponytail session_start | Codex plugin | Injects rules into every session, writes flag files and can prompt for status-line setup | DISABLED_PENDING_APPROVAL |
| Ponytail user_prompt_submit | Codex plugin | Tracks mode on each prompt and writes state | DISABLED_PENDING_APPROVAL |
| Ponytail subagent_start | Codex plugin | Injects rules into every subagent, including audit agents | DISABLED_PENDING_APPROVAL |
| Ponytail claude-band | Claude plugin manifest | Declares no hook events, only a UI module | Not imported |

No pre-tool safety, post-edit, privacy, release, session or checkpoint hook exists in any inspected location. No Git hook is active. Codex's `notify` setting is not a project hook and was left alone. No replacement hook was invented, because `CLAUDE.md` already covers session orientation.

### Verification

A read-only validation script run at this HEAD found 0 problems:

- 14 skills have valid frontmatter, and their references resolve.
- 10 agents have matching names, read-only tools and existing preloaded skills.
- The 7 imported `.agents` skills match their sources byte for byte.
- `.codex/hooks.json`, the Codex Graphify skill and `AGENTS.md` hashes are unchanged.
- Git shows only `.claude/`, `CLAUDE.md` and this file as new. No tracked file changed.
- A scan of the new files found no credential patterns, personal paths or account email.
- `~/.claude/settings.json` is unchanged in keys, and no Ponytail flag file was created.

After the session reloaded the project:

- `CLAUDE.md` and the imported `AGENTS.md` loaded as project instructions.
- All 7 skills that Claude may call were listed, and `alfred-project-context` loaded when invoked.
- All 10 agents were invoked. Each read a repository file, reported its preloaded skills, and reported no tool that can write files or run commands. These are the agents' own reports of their tools, and no write was attempted.

In a separate non-interactive Claude Code process, run on a clean export of only the staged files:

- All 5 ALFRED skills and all 10 agents were discovered.
- Every agent's preloaded skills are present in the export.
- `CLAUDE.md` loaded. The export used a stub `AGENTS.md`, so that import was not retested there.

Not verified:

- The 7 Graphify and Ponytail skills can only be started by a person, so they have not been run.
- A real `git clone` of a commit has not been tested, because nothing is committed.

### Owner approvals

1. Graphify: allow `graphify.exe` under Windows Application Control, or approve a project wrapper. Calling the CLI can also refresh installed skill copies, so approve that behavior too.
2. Ponytail hooks: approve them only if its rules should apply to every session. Installing the plugin from its marketplace also needs approval.
3. gstack: choose any read-only skills to import. Its preamble runs helper scripts, its folder includes telemetry and update helpers, and several skills ship, deploy or import browser cookies.

### Limitations

- `.gitignore` excludes `/.claude/skills/` and was not changed. Only the 5 ALFRED skills are tracked, added with `git add -f`. The security, Graphify and Ponytail copies stay local, so a fresh clone will not have them. A new skill in that folder also needs `git add -f`; edits to tracked skills do not.
- `security-privacy-auditor` preloads only `alfred-security-review`, so every committed agent works from committed skills.
- Skill copies can drift from `.agents/skills`, which remains the source for the ALFRED skills. `skills-lock.json` does not track the Claude copies.
- `AGENTS.md` tells agents to use Graphify first. `CLAUDE.md` overrides that for Claude Code on this host until approval 1 is resolved.

## Claude audit and completion prompt

_Moved from `docs/CLAUDE_HANDOFF.md` on 2026-12-03 (the current parts; the rest is under [History](ACCEPTANCE.md#history))._
### Project context

- Repository: https://github.com/sourabh48/alfred_ai
- Default branch: `master`; recent work branch:
  `codex/native-runtime-hardening-20260918`. Inspect before switching branches.
- Website: https://sourabh48.github.io/alfred_ai/
- Illustrated guide: https://sourabh48.github.io/alfred_ai/guide/
- Product name: `Alfred - Finance Assistant`.
- Copyright: `Copyright (c) 2026 Life on our Trails. All rights reserved.`
- Project ID: `4bd97575-d520-4add-b0db-0afe0661156f`.
- Runtime: Django, Waitress, Huey, SQLite and diskcache. Native Windows is the
  supported local runtime. Docker/PostgreSQL/Redis/Celery is an optional route.
- A Windows tray icon belongs to the native supervisor. Closing the browser or
  launcher leaves it running; Stop ALFRED uses graceful shutdown.

Read `AGENTS.md`, `README.md`, `docs/DEVELOPMENT.md`, `docs/NATIVE_WINDOWS.md`,
`docs/WINDOWS_PACKAGE.md`, `docs/WINDOWS_TRAY_VERIFICATION_20260928.md`,
`docs/COMPLETION_AUDIT.md`, `docs/CONFIGURATION.md`, `docs/WEBSITE.md`,
`docs/OWNERSHIP.md`, and `docs/REPOSITORY.md` before changing behavior.

### Configuration to verify

| Setting | Expected behavior |
| --- | --- |
| Existing Python | `F:\ALFRED\.venv\Scripts\python.exe`, Python 3.12; verify it before use and use PyCharm's environment tool if available |
| Source default data | `F:\ALFRED` |
| Installed/portable default data | `%LOCALAPPDATA%\ALFRED` |
| Explicit data selection | `--data-dir` overrides `ALFRED_DATA_DIR` |
| Native secret | Generated in the selected data folder's `config/native.env`; do not print, replace or commit it |
| Other local secrets | Untracked `config/local.env`; inspect key names without exposing values |
| Default URL | `http://127.0.0.1:8000/`; launcher can choose another available port |
| Native queue/backend | Huey and SQLite, selected by `alfred_native.py`; no Redis service required |
| Desktop icon | Normal startup must not set `ALFRED_NO_TRAY=1`; this variable is for deliberate headless checks |
| UI overrides | `config/alfred_ui.json`, then tracked example, then built-in defaults |
| Startup | Current-user `ALFRED` Run entry; verify executable and selected data path |
| Observation startup | Separate `ALFRED Verification` Run entry; do not confuse it with normal app startup |
| Public site | GitHub Pages: `master`, `/docs`, HTTPS, `.nojekyll`; documentation only |

`config/local.env.example` describes the optional container profile. Do not
blindly copy its PostgreSQL/Redis settings over the native configuration.
Keep loopback as the default. LAN access requires deliberate bind, allowed-host,
CSRF/origin and firewall configuration plus a real second-device test. Do not
expose private application routes to the public internet.

## Local release gates (M20/M21)

_Moved from `docs/RELEASE_GATES.md` on 2026-12-03._

Existing engine from `feature/m20-release-gates` / 0052410 is integrated into
`fix/post-audit-critical-20261015`. See [current status](PROJECT_STATUS.md) for
fresh evidence. Select the isolated development Python 3.12 interpreter; do not
install updates into the running production environment.

Latest local proof: frozen `release/post-audit-runtime-20261016` /
`4aa7ac70fa27c1410e695470af5c3987235244b1` has technical PASS, fresh same-host
package PASS and actual M21 PASS. Production remains BLOCKED/unauthorized.
See [current status](PROJECT_STATUS.md) for exact counts and limitations. The
manifest at `artifacts/release-gates/post-audit-quiescence-20261016/release.json`
pins that source; documentation-only successor commits do not substitute their
HEAD or automatically inherit its evidence. Fixture operator/backup results are
bound to their synthetic paths, not the live installation.

```powershell
$python = '.\.venv\Scripts\python.exe'
$candidate = git rev-parse HEAD
$baseline = '3932f391aa4eed7b3200ad3b034f7991435e01e4'
& $python scripts/release_gate.py preflight --release-id m20-local --candidate $candidate --baseline $baseline --output artifacts/release-gates/m20-local
& $python scripts/release_gate.py validate --output artifacts/release-gates/m20-local --profile targeted --test-label tests.test_release_gate --test-label tests.test_release_validation
& $python scripts/release_gate.py validate --output artifacts/release-gates/m20-local --profile backend
& $python scripts/release_gate.py validate --output artifacts/release-gates/m20-local --profile browser
& $python scripts/release_gate.py validate --output artifacts/release-gates/m20-local --profile native --with-ollama
& $python scripts/release_gate.py validate --output artifacts/release-gates/m20-local --profile packaged --bundle $freshBundle --package-manifest $freshPackageManifest --with-ollama
& $python scripts/release_gate.py status --output artifacts/release-gates/m20-local
```

Preflight requires a full exact candidate SHA at a clean checkout, including
untracked source. It inventories the baseline range and blocks undeclared
dependency/migration changes. Declare reviewed paths explicitly with
`--expected-dependency` / `--expected-migration`; this does not apply migrations.
The manifest preserves this policy for subsequent validation runs.

Optional `--target-repo` checks the target's exact baseline and records hashes of
protected operator files. Unknown edits or operator edits overlapping the release
diff block, rather than being stashed, deleted or overwritten automatically.
Candidate additions that collide with existing ignored files also fail this gate;
Git's ordinary fast-forward can overwrite such files despite a clean status.
Credential scanning includes quoted JSON access/refresh tokens and client secrets.
Only exact reviewed public fixture path/value hashes are exempted. Successful
runners with zero/skipped required tests report NOT_RUN, never PASS; failed
runners remain FAIL.
Release and standalone browser runs select fresh runtime/media roots and strip
operator/cloud credentials. A failing backend or browser suite stops the full
pipeline before later expensive gates; those gates remain NOT_RUN.
Clean tracked checkpoint files changed by the candidate are source changes, not
operator overlays. Their actual local edits still block when they overlap the
candidate; unchanged protected operator files remain hashed across promotion.

Exit codes: 0 requested command scope passed, 1 failed, 2 blocked/incomplete.
Preflight/targeted PASS is **not** full release readiness. Both the JSON and
Markdown report separately show technical, operational and approval status.
`status` returns nonzero until every required release gate is satisfied or an
explicitly scoped operational waiver is valid. A technical failure is not waivable.

Profiles reuse the established combined M14/M15 backend labels, the existing
Chrome runner and the native synthetic runtime drill. Targeted tests do not fill
the complete backend gate. Zero/skipped tests cannot pass a release suite.
Child environments remove operator secrets, force disposable SQLite and disable
real OpenAI and cloud sync. Diagnostic logs keep test names/counts and omit raw
tracebacks, exception messages, OCR text, paths and model/user payloads.
Every run has a new log identity and retains previous results. Explicit retries
can replace a failed gate only with new passing evidence. Package validation
requires the exact clean source receipt, both executable hashes and the existing
bundle inspector before invoking native/Chrome acceptance. No supplied package
means NOT_RUN; this command never installs a build tool or reuses old proof.

Pinned privacy scanning covers all candidate files and intermediate unpublished
commits. It does not read the live database or working-copy private configuration.
Known synthetic S3/disposable rehearsal identifiers are narrowly classified;
test filenames do not grant a general secret exemption. Findings contain only
codes and hashed references, never the matched credential or private payload.

The existing GitHub workflow now proposes master-push checks and invokes this
engine for backend/source/privacy/drift validation. It uploads redacted summary
artifacts and retains native/browser jobs. This branch is not published: actual
M20 remote CI and required-check/branch-protection evidence remain NOT_RUN.
The successful M15 GitHub Pages run is unrelated to backend/native/browser CI.

### Backup and independent local restore

The one-runtime wrapper reuses native locks, the SQLite backup mechanism, the
private manifest verifier and the Windows vault ACL/key-protection helpers.
It deliberately does not run the older whole-PC scanner or cancelled key dialogs.
It reads an existing Fernet/DPAPI-protected key supplied by path. It never generates,
exports or rotates recovery keys. Synthetic unit fixtures alone create test keys.

```powershell
& $python scripts/release_gate.py backup --output artifacts/release-gates/m20-local --runtime $selectedRuntime --backup-directory $newPrivateBackup --key-file $existingProtectedKey --target-repo $baselineSource
& $python scripts/release_gate.py recovery --output artifacts/release-gates/m20-local --backup-directory $newPrivateBackup --key-file $existingProtectedKey --restore-directory $newDisposableRestore
```

All paths are explicit operator selections; variables above are not guessed real
destinations. The destination must be new, outside runtime/source, without links,
and separate from the existing key. Native/worker locks and SQLite write barriers
must be available. This command will not stop a running service; it rejects writers.
The locks identify native writers; recorded PIDs can be stale or reused. The stop
command waits for both locks after stopped status, and backup retains them until
capture ends. SQLite reservations independently reject database writers.
It captures the default native database, queue, configuration, media and existing
encrypted-memory directory, preserving committed WAL rows through SQLite's API.
Custom external storage is not silently assumed covered; review/extend the coverage
manifest before using this default-layout adapter for such a release.

Encrypted payloads use authenticated one-MiB chunks and an authenticated manifest;
archive names contain only chunk indices. A fresh process decrypts and restores into
a new ACL-private location, checks every count/size/hash, SQLite integrity/FKs,
typed row/schema fingerprints, configuration/media and source recovery inventory.
Raw record values and private filenames stay inside the encrypted manifest and
private restore. Detailed public findings/exception contents are never logged.

New private restore/evidence copies are retained locally. After verified success
only this operation's transient capture scratch is removed, with a checked boundary.
No source file, recovery archive or previous backup is deleted or overwritten.
For transfer, select only `recovery.zip` and `backup.json`, never the plaintext
ACL-private disposable verification tree. Keep the key separately protected.

The report records LOCAL_BACKUP_VERIFIED independently of OFF_DEVICE_COPY_VERIFIED,
PORTABLE_KEY_VERIFIED and INDEPENDENT_DEVICE_LOSS_RESTORE_VERIFIED. Raw portable key
format, matching hashes and current-profile DPAPI success do not prove device-loss
recovery. The old M15 waiver is not inherited.

### Controlled promotion

`promote` defaults to a non-mutating dry run. Supply explicit `--target-repo`,
`--runtime` and `--environment rehearsal|production`; an existing manifest pins
the candidate. `--execute` additionally requires an existing key and a new
`--authorization` JSON bound to the exact release, target, runtime, gate-evidence
digest and approved archive digest. Approval must expire within 24 hours. It
does not transfer to another release or environment. The rehearsal runtime must
carry its exact `.alfred-release-rehearsal.json` binding. An injected test service
operator is forbidden for production.

The engine checkpoints each stage, stops through the existing native launcher,
captures a fresh encrypted quiesced backup and independent restore, verifies no
migrations are pending, then performs only `git merge --ff-only <exact SHA>`.
It preserves operator hashes, checks native/worker/scheduler health and compares
canonical data after restart. Schema changes require a separate reviewed migration
procedure; this command never applies a migration or installs a dependency.

Interruption is recorded and requires review before resumption. Completion is
idempotent for that same target/runtime only. If explicitly authorized, failure
recovery preserves a new encrypted diagnostic backup and switches source back to
the baseline without force. It never overwrites a database. Changed data/schema
blocks blind rollback and requires manual reconciliation. Failed rollback is
BLOCKED, never COMPLETE. No release command pushes to GitHub.

Local development tests exercise real Git/SQLite/encryption with simulated service
actions; they are not actual native or real-account acceptance evidence.

### M21 disposable rehearsal

After the pinned backend, Chrome and native/Ollama gates pass:

```powershell
& $python scripts/release_gate.py rehearse --output $releaseEvidence --rehearsal-directory $newPrivateSandbox --port 8150
```

The sandbox must be new and outside the candidate checkout. The command accepts
only the engine's current hashed, successful house-native fixture. It creates a
local source clone at the baseline, a separately encrypted synthetic backup and
restored runtime, then exercises actual native startup, Chrome navigation, exact
promotion, restart/memory persistence, worker crash injection and source rollback.
Only a new synthetic fixture key is generated, profile-protected on Windows; it
cannot decrypt existing backups. No live path is a test target. Failed evidence
and backups remain. Rehearsal authorization is bound to the sandbox and never
authorizes production. Same-host recovery does not fill off-device/key gates.

### Evidence, waivers and approval

`record --evidence <JSON>` accepts operational observations only, bound to this
release ID and candidate SHA. Include `gate`, `status`, `observed_utc`,
`authorized_by`, `authorization_evidence` and `reason`. A PASS requires
`evidence_files` whose hashes are retained. Device-loss restore additionally
requires explicit observations of decryption, SQLite integrity, reconciled
inventory and independence from the original profile. These are labeled operator
attestations; never use synthetic evidence for an actual account/device.

A waiver also requires `decision: YES` and `scope: this_release_only`; it stays
WAIVED_BY_USER. Financial/privacy/source/local-backup/operator/remote-Git gates
cannot be attested or waived. Evidence history is retained. Do not place secrets
in notes or attachments.

`approval-request` with explicit target/runtime/environment writes a bound
`approval-request.json` with PENDING decision and empty author/evidence/expiry.
It never generates authorization. The operator must review the gate report and
provide a separate explicit YES before supplying that file to `promote --execute`.
The production preflight rechecks remote ancestry. A backup from another runtime
cannot authorize shutdown. After promotion, actual human acceptance may remain
BLOCKED; `complete` only records completion after all required observations pass.

Read [the human acceptance checklist](ACCEPTANCE.md#release-specific-operator-acceptance). Proposed GitHub
required checks are `native-windows` and `selenium` from Browser Regression.
Enforce them on master only after separately authorized publication, actual remote
CI PASS and explicit repository-settings approval. No command changes protections.

## Production Readiness

_Moved from `docs/PRODUCTION_READINESS.md` on 2026-12-03._

**Local development update — 2026-10-16:** Frozen 4aa7ac7 has local technical,
same-host packaged/repeat-build and synthetic M21 PASS. It has not replaced
production 3932f391. Real-account, installer/clean-PC, independently recoverable
off-device materials and remote CI/protection remain unverified; production
promotion/ACL repair require new approval. See [authoritative status](PROJECT_STATUS.md).

**Scope correction — 2026-10-15:** ALFRED's selected production installation is local Windows-native Waitress/Huey/SQLite, with deployed source 3932f391. The PostgreSQL/Redis/HTTPS/Celery proof contract below applies to an optional public/server profile; it is not a mandatory replacement for the approved loopback runtime. No public/cloud deployment decision has been made. M15 deployment passed dated gates, while normal-account/clean-PC/device-loss acceptance and present service health remain open. Use [current acceptance](ACCEPTANCE.md#alfred-end-to-end-product-acceptance); never invoke live probes or data writes merely to satisfy a documentation checkbox.

ALFRED is now being treated as a local or LAN-hosted application by default. For that path, follow [Local Hosting](NATIVE_WINDOWS.md#local-hosting).

This document still defines the stricter public-production readiness gates. ALFRED should not be exposed to the public internet until environment-backed checks are green. The application has core Django flows, cache materialization, browser regression wiring, Celery schedules, and supervised-model lifecycle checks, but public-production maturity still depends on deployment proof.

### Current State

The percentages below are legacy dashboard/proof estimates, not audited completion
or approval criteria. Native Huey/durable-queue scheduling is the selected local
runtime; the following Celery items describe the optional server profile.

- Large-data hardening is at 90% in Project Details after deterministic staging traffic exercised all 21 materialized cache namespaces.
- Browser/UI regression coverage is implemented, but full UI maturity remains gated on repeated no-skip local Chrome or Edge and CI Chrome summaries.
- Batch jobs are implemented through Celery worker and beat schedules for ML training, statement retry, verified-intelligence refresh, verified-intelligence cleanup, and production heartbeat proof.
- Verified evidence refresh can be exercised manually with `python scripts/refresh_verified_evidence.py --require-healthy`, which writes `artifacts/evidence/verified_evidence_refresh_summary.json` for Project Details.
- Public-production deployment readiness can be probed with `python scripts/run_production_readiness_probe.py --require-ready`, which writes `artifacts/ops/production_readiness_summary.json` for Project Details.
- Project Details now exposes a Deployment Readiness card and `production_readiness` payload. It remains gated until production database, shared cache, Celery runtime, security settings, browser CI, and production-like cache traffic are all proven.
- Project Details keeps product Scope Completion separate from deployment readiness and shows Production Blockers as their own percentage.

### Required For Public Production

- Run Django with `DEBUG=false`, a real `DJANGO_SECRET_KEY`, production `ALLOWED_HOSTS`, HTTPS, secure cookies, HSTS, explicit CSRF/CORS origins, and a bounded authenticated-session timeout.
- Use a production database such as PostgreSQL, run migrations, and configure backup and restore checks.
- Use Redis or another shared cache backend for Django cache state and materialized dashboard telemetry; local-memory cache is only for development.
- Run separate Celery worker and Celery beat processes with Redis broker/result backend.
- Keep `/health/live/` for process liveness separate from `/health/ready/`, which checks database and shared-cache readiness.
- Store media and generated artifacts in durable storage with access controls.
- Keep browser-regression CI green with `ALFRED_RUN_BROWSER_TESTS=true`, zero skipped Selenium tests, and uploaded browser artifacts.
- Record sustained production-like cache telemetry for all materialized namespaces under realistic concurrency and payload volume.

### Required Environment Variables For Public Production

| Variable | Production expectation |
| --- | --- |
| `ALFRED_LOCAL_RUNTIME` | `false` |
| `DEBUG` | `false` |
| `DJANGO_SECRET_KEY` | Set to a strong secret, not the local fallback |
| `ALLOWED_HOSTS` | Explicit production hostnames |
| `CSRF_TRUSTED_ORIGINS` | Explicit HTTPS origins |
| `CORS_ALLOWED_ORIGINS` | Explicit origins when cross-origin browser access is required |
| `DATABASE_URL` | Optional single PostgreSQL connection URL |
| `DB_ENGINE` | Production backend such as `django.db.backends.postgresql` when `DATABASE_URL` is not used |
| `DB_NAME`, `DB_USER`, `DB_PASSWORD`, `DB_HOST`, `DB_PORT` | Production database connection settings when `DATABASE_URL` is not used |
| `CACHE_BACKEND` | Shared backend such as `django.core.cache.backends.redis.RedisCache` |
| `CACHE_LOCATION` | Shared cache location, usually Redis |
| `REDIS_URL` | Redis broker/result backend for Celery |
| `CELERY_BROKER_URL`, `CELERY_RESULT_BACKEND` | Optional explicit Celery URLs; default to `REDIS_URL` when omitted |
| `CELERY_TASK_ALWAYS_EAGER` | Must be `false` in production |
| Sessions | Owner decision 2026-11-19: no idle timeout, countdown or browser-close expiry; a session lasts a year from the last visit, or until Sign out. The old `ALFRED_SESSION_*` and `SESSION_EXPIRE_AT_BROWSER_CLOSE` settings are ignored |
| `ALFRED_DELETE_SOURCE_UPLOADS_AFTER_EXTRACTION` | `true`, so raw uploaded documents are deleted after parser extraction |
| `ALFRED_PRODUCTION_DEPLOYMENT_PROOF` | Optional path to the recorded production deployment proof JSON |
| `ALFRED_MATERIALIZED_CACHE_TRAFFIC_PROOF` | Optional path to a cache traffic proof artifact |

The local defaults and `docker-compose.local.yml` are intentionally convenient for local/LAN hosting. They are not public-production proof.

### Batch Job Processes

Start these alongside the Django web process:

```bash
celery -A alfred_ai worker -l info
celery -A alfred_ai beat -l info
```

The current beat schedule includes:

- `apps.ml_engine.continual.tasks.run_global_training_cycle` every 24 hours.
- `apps.expenses.tasks.retry_low_confidence_statement_uploads` every 20 minutes.
- `apps.integrations.tasks.refresh_verified_external_intelligence` every 6 hours.
- `apps.integrations.tasks.cleanup_verified_external_intelligence` every 24 hours.
- `alfred_ai.tasks.production_beat_heartbeat` every 5 minutes for safe beat runtime proof.

### Public Deployment Proof Contract

Project Details reads `artifacts/ops/production_readiness_summary.json` by default, or the path in `ALFRED_PRODUCTION_DEPLOYMENT_PROOF`. The proof must be generated from the deployed environment and include:

- `source: production_deployment_probe`
- `environment: production`
- required production environment variables with `ALFRED_LOCAL_RUNTIME=false` and `DEBUG=false`
- PostgreSQL engine, usable connection, `SELECT 1`, current migrations, and safe isolated persistence proof
- Redis shared cache backend plus write/read/delete health
- Redis-backed Celery broker connection, worker ping, safe task execution/result retrieval, beat schedule health, required scheduled task count, and fresh beat heartbeat
- `DEBUG=false`, configured hosts, production secret, HTTPS redirect, secure/HttpOnly cookies, HSTS, CSRF origins, restricted CORS, and response hardening headers
- static configuration plus configured `/health/live/` and `/health/ready/` endpoints
- CI Chrome browser proof with zero skipped Selenium tests
- production-like shared-cache traffic covering every materialized namespace

Staging cache proof can move Large-data hardening to 90%, but it does not close production readiness by itself.

Run the deployment probe only after the production web process can load settings, migrations are applied, the Redis-backed cache is configured, Celery worker and beat are running, browser-regression CI has produced `browser_regression_summary.ci-chrome.json`, and materialized cache telemetry has been exercised against the shared cache.

### Production Blocker Checklist

| Project Details blocker | What closes it | Command or proof |
| --- | --- | --- |
| Production database config | Runtime env points Django at PostgreSQL, not SQLite | `DB_ENGINE=django.db.backends.postgresql` plus PostgreSQL connection settings |
| Shared cache config | Django cache uses Redis or another shared backend | `CACHE_BACKEND=django.core.cache.backends.redis.RedisCache` and `CACHE_LOCATION` |
| Celery config | Broker/result backend use deployed Redis and required beat entries remain configured | `REDIS_URL` plus `python manage.py check` |
| Production security config | Local runtime disabled, debug disabled, real secret, explicit hosts/origins, HTTPS redirect, secure cookies, and HSTS | `python scripts/run_production_readiness_probe.py --require-ready` |
| Database runtime proof | Deployed app can connect to PostgreSQL, run `SELECT 1`, verify migrations, and create/read/delete an isolated probe record | readiness probe database section |
| Shared cache runtime proof | Deployed app can write/read/delete through Redis shared cache | readiness probe cache section |
| Celery worker and beat proof | Worker ping succeeds, a safe probe task executes through the worker/result backend, and beat heartbeat is fresh | readiness probe Celery section |
| Production cache traffic proof | Shared-cache telemetry covers every registered materialized namespace under deployed traffic | `python scripts/exercise_materialized_cache_traffic.py --allow-live-external` then readiness probe |
| Browser CI proof | GitHub browser-regression job writes CI Chrome summary with zero skipped Selenium tests | `artifacts/browser/browser_regression_summary.ci-chrome.json` |

The local Docker Compose file describes the optional server dependency shape. The selected local installation is Windows-native; neither profile closes public-production runtime/security acceptance merely by existing in source.
