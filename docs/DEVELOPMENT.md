# Development and verification

How to set up a source checkout, run the checks, use the agent tooling and run the release gates.
Installed users can skip this file and follow [Native Windows](NATIVE_WINDOWS.md).

Rules for test runs:

- Use Python 3.12 (the version CI uses). Run commands from the repository root in PowerShell.
- Always test against a disposable data folder: set `ALFRED_DATA_DIR`, `DATABASE_URL`, and private cache,
  media and queue folders, and leave out the real `config/local.env`.
- Never run tests against the owner's runtime database (`F:/ALFRED/restored-runtime/db.sqlite3`).
- Turn off startup training and real cloud calls in test runs.
- Project status and evidence live in [PROJECT_STATUS](PROJECT_STATUS.md).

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

The native launcher creates the local configuration, applies migrations, prepares static files and starts the
web server, worker and scheduler in the data folder above. It refuses a data folder with unsafe permissions; do
not bypass that check.

For Django's development server, set `ALFRED_LOCAL_RUNTIME=true` and run `python manage.py runserver`.
It starts only the web server. Use the native launcher when you need background jobs too.
Runtime secrets belong in untracked local files; see [data and secrets](NATIVE_WINDOWS.md#data-and-secrets).

### Configuration at a glance

| Setting | Behaviour |
| --- | --- |
| Data folder | `--data-dir`, else `ALFRED_DATA_DIR`, else `%LOCALAPPDATA%\ALFRED` for the installed app and the checkout folder for a source run |
| Native secret | Generated in the data folder's `config/native.env`. Never print, replace or commit it |
| Other secrets | Untracked `config/local.env`. Inspect key names only, never values |
| Address | `http://127.0.0.1:8000/`; the launcher picks another free port if needed |
| Queue | Huey on SQLite, chosen by `alfred_native.py`. No Redis needed |
| Tray icon | Owned by the native supervisor. Closing the browser leaves ALFRED running. `ALFRED_NO_TRAY=1` is only for headless checks |
| UI overrides | `config/alfred_ui.json`, then the tracked example, then built-in defaults |
| Start with Windows | Settings > Start with Windows writes the current user's `ALFRED` Run entry |
| Home network | Off by default. See [phone or another PC on home Wi-Fi](NATIVE_WINDOWS.md#use-alfred-from-your-phone-or-another-pc-on-home-wi-fi) |
| Public site | GitHub Pages serves `master:/docs` (documentation only) |

`config/local.env.example` describes the optional container profile. Do not copy its PostgreSQL or Redis
settings into the native configuration.

## Backend checks

```powershell
$env:ALFRED_LOCAL_RUNTIME = 'true'
$env:ALFRED_AUTO_TRAIN_ON_STARTUP = 'false'
$env:ALFRED_RUN_BROWSER_TESTS = 'false'
.\.venv\Scripts\python.exe manage.py check
.\.venv\Scripts\python.exe manage.py test --noinput
```

- Browser tests are skipped in this run on purpose. A skipped browser case is not browser verification.
- CI runs the modules listed in `BACKEND` in `scripts/release_validation.py`. Every test file that is not
  browser-gated must be in that list or in `BACKEND_NOT_IN_CI` with a reason (`tests.test_release_validation`
  checks this). After adding one, re-measure `tests/backend_durations.json`.
- Travel calendar tests skip until the pinned ICAL.js test parser is present. It is a test tool, ignored by Git
  and never loaded by ALFRED. Install it once with the commands in the "Prepare pinned independent calendar test
  parser" step of `.github/workflows/browser-regression.yml`. The release gate rejects skipped tests.

## Browser checks

```powershell
.\.venv\Scripts\python.exe scripts/run_browser_regressions.py --browser Chrome --require-browser --proof-label local-chrome
```

- Use `--browser Edge --proof-label local-edge` for Edge.
- The runner sets `ALFRED_RUN_BROWSER_TESTS=true`. `--require-browser` fails a run with no browser or with skips.
- Results go to `artifacts/browser`, including `browser_regression_summary.json` and a labelled summary.
  `--artifact-dir` or `ALFRED_BROWSER_ARTIFACT_DIR` picks another folder.
- `--profile-tests` writes per-test timings to `test-results.<label>.json`. `--collect-only` lists tests without
  running them and cannot be combined with `--require-browser`.

CI (`.github/workflows/browser-regression.yml`):

- `native-windows-shards` runs four measured backend shards (`tests/backend_durations.json`) and the native check.
  `native-windows` is the aggregate. It fails unless every backend module ran exactly once on the exact commit.
- `selenium-shards` runs the whole Chrome suite on Windows in three measured shards with real DPAPI encryption and
  zero skips. `selenium` is the aggregate and fails if any shard or proof is incomplete.
- `linux-secure-failure` runs portable browser tests and `tests.test_memory_platform` on Linux to prove that private
  storage fails closed there. Linux results are not private-memory acceptance.
- Each job starts with fresh SQLite, data, media, cache and browser state. Pip caches cover requirements only.

A measured shard run looks like this:

```powershell
.\.venv\Scripts\python.exe scripts/run_browser_regressions.py --browser Chrome --require-browser --shard-count 3 --shard-index 0 --durations-file tests/browser_durations.json --proof-label ci-chrome-shard-0 --artifact-dir artifacts/browser/shard-0
```

A new browser test needs a measured duration in `tests/browser_durations.json`; unmeasured tests fail. CI has no
model engine, so a browser test that needs one must fake it.

## Native runtime and recovery

```powershell
.\.venv\Scripts\python.exe scripts/verify_native_runtime.py --browser --extended
.\.venv\Scripts\python.exe scripts/verify_native_runtime.py --executable dist/ALFRED/ALFRED.exe --browser --extended
```

These checks create isolated synthetic accounts and data. `--extended` adds concurrent users, page widths and
automated accessibility; it needs the pinned axe-core package described in [Native Windows](NATIVE_WINDOWS.md).
A process restart is not a Windows sign-in or reboot test; see [Acceptance](ACCEPTANCE.md#clean-pc-and-reboot-acceptance).

## Other diagnostics

```powershell
.\.venv\Scripts\python.exe scripts/refresh_verified_evidence.py --require-healthy
.\.venv\Scripts\python.exe scripts/exercise_materialized_cache_traffic.py
```

- The refresh command contacts the configured sources and updates due evidence. It is not read-only.
  Its proof goes to `artifacts/evidence`.
- The cache exercise writes staging proof for all registered materialized namespaces to `artifacts/cache`.
  Staging proof does not show capacity under real load.

## Agent tooling

| Folder | Used by | Contents |
| --- | --- | --- |
| `.claude/skills/` | Claude Code | The 5 ALFRED skills (`alfred-*`). Start with `alfred-project-context` |
| `.claude/agents/` | Claude Code | 10 read-only review agents (Read, Grep and Glob only) |
| `.agents/skills/` | Codex | The same 5 ALFRED skills plus third-party skills pinned in `skills-lock.json` |
| `.codex/` | Codex | The graphify skill and a Codex hook file |

- Keep each `alfred-*` skill identical in `.claude/skills/` and `.agents/skills/`.
- `.gitignore` excludes `/.claude/skills/`. A new skill there needs `git add -f`; edits to tracked skills do not.
- No Claude Code hooks are enabled in the repository.
- The review agents are unrelated to the runtime Development Council in `scripts/development_council.py`.
- Windows Application Control blocks `graphify.exe`. Run graphify through the uv tool's Python:
  `~/AppData/Roaming/uv/tools/graphifyy/Scripts/python.exe -m graphify update .` (`graphify-out/` is ignored).

## Local release gates (M20/M21)

`scripts/release_gate.py` checks a release candidate, backs it up, rehearses and (only with written approval)
promotes it. It never pushes to GitHub and never changes branch protection. Use the isolated Python 3.12
environment; never install updates into the running installation.

```powershell
$python = '.\.venv\Scripts\python.exe'
$candidate = git rev-parse HEAD
$baseline = '<full SHA of the release now installed>'
& $python scripts/release_gate.py preflight --release-id m20-local --candidate $candidate --baseline $baseline --output artifacts/release-gates/m20-local
& $python scripts/release_gate.py validate --output artifacts/release-gates/m20-local --profile targeted --test-label tests.test_release_gate --test-label tests.test_release_validation
& $python scripts/release_gate.py validate --output artifacts/release-gates/m20-local --profile backend
& $python scripts/release_gate.py validate --output artifacts/release-gates/m20-local --profile browser
& $python scripts/release_gate.py validate --output artifacts/release-gates/m20-local --profile native --with-ollama
& $python scripts/release_gate.py validate --output artifacts/release-gates/m20-local --profile packaged --bundle $freshBundle --package-manifest $freshPackageManifest --with-ollama
& $python scripts/release_gate.py status --output artifacts/release-gates/m20-local
```

Exit codes: 0 passed, 1 failed, 2 blocked or incomplete. A targeted or preflight pass is not release readiness.

**Preflight**

- Needs the full candidate SHA in a clean checkout, untracked files included.
- Blocks dependency or migration changes that are not declared. Declare reviewed ones with
  `--expected-dependency` and `--expected-migration`. Preflight never applies a migration.
- `--target-repo` checks the target's baseline and hashes its protected operator files (the `PROTECTED` list in
  the script). Unknown edits, operator edits that overlap the release, and new files that collide with ignored
  local files all block. Nothing is stashed, deleted or overwritten.

**Validate**

- Each profile reuses the existing backend labels, the Chrome runner and the native synthetic drill.
- Zero or skipped required tests report NOT_RUN, never PASS. A failing backend or browser suite stops the later gates.
- Child runs drop operator secrets, use disposable SQLite and disable real cloud calls.
  Logs keep test names and counts only: no tracebacks, OCR text, paths or user data.
- Package validation needs the clean source receipt, both executable hashes and the bundle inspector.
  No package means NOT_RUN. Old proof is never reused.
- The privacy scan covers every candidate file and unpublished commit. Findings hold codes and hashes only.

**Backup and independent restore**

```powershell
& $python scripts/release_gate.py backup --output artifacts/release-gates/m20-local --runtime $selectedRuntime --backup-directory $newPrivateBackup --key-file $existingProtectedKey --target-repo $baselineSource
& $python scripts/release_gate.py recovery --output artifacts/release-gates/m20-local --backup-directory $newPrivateBackup --key-file $existingProtectedKey --restore-directory $newDisposableRestore
```

- Every path is chosen by the operator. The destination must be new, outside the runtime and source, and apart from the key.
- The backup uses an existing protected key. It never creates, exports or rotates recovery keys.
- It rejects running writers instead of stopping a service. It captures the database (WAL rows included), queue,
  configuration, media and encrypted memory of the default native layout.
- Payloads are encrypted in authenticated 1 MiB chunks with an authenticated manifest. A fresh process restores
  into a new private folder and checks counts, sizes, hashes, SQLite integrity and foreign keys, and row and schema
  fingerprints.
- Nothing is deleted except this run's own scratch files. To move a backup, copy only `recovery.zip` and
  `backup.json`, and keep the key apart.
- The report keeps LOCAL_BACKUP_VERIFIED, OFF_DEVICE_COPY_VERIFIED, PORTABLE_KEY_VERIFIED and
  INDEPENDENT_DEVICE_LOSS_RESTORE_VERIFIED separate.

**Controlled promotion**

- `promote` is a dry run by default. It needs `--target-repo`, `--runtime` and `--environment rehearsal|production`.
- `--execute` also needs an existing key and an `--authorization` JSON bound to the exact release, target,
  runtime, evidence digest and archive digest. It expires within 24 hours and never transfers to another release.
- The engine stops ALFRED through the native launcher, takes a fresh encrypted backup and restore, confirms no
  migration is pending, runs `git merge --ff-only <exact SHA>`, restarts and compares canonical data.
- It never applies a migration or installs a dependency. An interrupted run needs review before it resumes.
- If authorized, a failure switches the source back to the baseline without force and never overwrites a database.
  Changed data or schema blocks a blind rollback. A failed rollback is BLOCKED, never COMPLETE.

**M21 disposable rehearsal**

```powershell
& $python scripts/release_gate.py rehearse --output $releaseEvidence --rehearsal-directory $newPrivateSandbox --port 8150
```

Run it after the backend, Chrome and native gates pass. The sandbox must be new and outside the checkout. It clones
the baseline, restores a separately encrypted synthetic backup, then runs native startup, Chrome navigation,
promotion, restart and memory persistence, a worker crash and a source rollback. Its fixture key cannot decrypt
real backups. A rehearsal never authorizes production.

**Evidence, waivers and approval**

- `record --evidence <JSON>` stores operator observations for this release ID and SHA: `gate`, `status`,
  `observed_utc`, `authorized_by`, `authorization_evidence` and `reason`. A PASS needs `evidence_files`.
- A waiver also needs `decision: YES` and `scope: this_release_only`. Financial, privacy, source, local-backup,
  operator and remote-Git gates can never be waived. Technical failures are never waivable.
- `approval-request` writes a PENDING `approval-request.json`. It never authorizes anything. The operator reviews
  the report and gives a separate explicit YES before `promote --execute`.
- Record human checks with the [operator checklist](ACCEPTANCE.md#release-specific-operator-acceptance).

## Production Readiness

ALFRED is a local or LAN-hosted application by default. The selected installation is Windows-native
Waitress, Huey and SQLite; follow [local hosting](NATIVE_WINDOWS.md#local-hosting). No public or cloud deployment
has been decided, and ALFRED should not be exposed to the public internet.

The rest of this section is the stricter gate for an optional public server profile (PostgreSQL, Redis,
Celery worker and beat, HTTPS). It exists in code (the Project Details "Deployment Readiness" card and the
readiness probe) but the native app does not use it. The local defaults and `docker-compose.local.yml` are
convenient for local hosting; they are not public-production proof.

### Required For Public Production

- `DEBUG=false`, a real `DJANGO_SECRET_KEY`, explicit `ALLOWED_HOSTS`, HTTPS, secure cookies, HSTS and explicit
  CSRF and CORS origins.
- PostgreSQL with migrations applied and tested backup and restore.
- Redis or another shared cache for Django cache state and materialized dashboard telemetry.
- Separate Celery worker and beat processes with a Redis broker and result backend.
- `/health/live/` for liveness, separate from `/health/ready/`, which checks the database and shared cache.
- Durable, access-controlled storage for media and generated files.
- Green browser CI with `ALFRED_RUN_BROWSER_TESTS=true`, zero skipped Selenium tests and uploaded artifacts.
- Record sustained production-like cache telemetry for every materialized namespace under realistic load.

### Required Environment Variables For Public Production

| Variable | Production value |
| --- | --- |
| `ALFRED_LOCAL_RUNTIME` | `false` |
| `DEBUG` | `false` |
| `DJANGO_SECRET_KEY` | A strong secret, not the local fallback |
| `ALLOWED_HOSTS` | Explicit production hostnames |
| `CSRF_TRUSTED_ORIGINS` | Explicit HTTPS origins |
| `CORS_ALLOWED_ORIGINS` | Explicit origins, only when cross-origin access is needed |
| `DATABASE_URL` | Optional single PostgreSQL URL |
| `DB_ENGINE`, `DB_NAME`, `DB_USER`, `DB_PASSWORD`, `DB_HOST`, `DB_PORT` | Database settings when `DATABASE_URL` is not used |
| `CACHE_BACKEND`, `CACHE_LOCATION` | A shared cache such as `django.core.cache.backends.redis.RedisCache` |
| `REDIS_URL` | Redis broker and result backend for Celery |
| `CELERY_BROKER_URL`, `CELERY_RESULT_BACKEND` | Optional; default to `REDIS_URL` |
| `CELERY_TASK_ALWAYS_EAGER` | `false` |
| `ALFRED_DELETE_SOURCE_UPLOADS_AFTER_EXTRACTION` | `true`, so raw uploads are deleted after extraction |
| `ALFRED_PRODUCTION_DEPLOYMENT_PROOF` | Optional path to the deployment proof JSON |
| `ALFRED_MATERIALIZED_CACHE_TRAFFIC_PROOF` | Optional path to a cache traffic proof |

Sessions (owner decision 2026-11-19): no idle timeout or browser-close expiry. A session lasts a year from the
last visit, or until Sign out. The old `ALFRED_SESSION_*` and `SESSION_EXPIRE_AT_BROWSER_CLOSE` settings are ignored.

### Batch Job Processes

```bash
celery -A alfred_ai worker -l info
celery -A alfred_ai beat -l info
```

The beat schedule runs the global training cycle (24 h), the low-confidence statement retry (20 min), the
verified-intelligence refresh (6 h) and cleanup (24 h), and `alfred_ai.tasks.production_beat_heartbeat` (5 min).

### Public Deployment Proof Contract

Project Details reads `artifacts/ops/production_readiness_summary.json`, or the path in
`ALFRED_PRODUCTION_DEPLOYMENT_PROOF`. Generate it on the deployed server with
`python scripts/run_production_readiness_probe.py --require-ready`. It must contain:

- `source: production_deployment_probe` and `environment: production`
- the required variables, with `ALFRED_LOCAL_RUNTIME=false` and `DEBUG=false`
- PostgreSQL: connection, `SELECT 1`, current migrations and an isolated write, read and delete
- Redis shared cache: write, read and delete
- Celery: broker connection, worker ping, a safe task round trip, beat schedule and a fresh heartbeat
- security settings, response headers, static files and both health endpoints
- CI Chrome proof with zero skipped Selenium tests
- production-like shared-cache traffic for every materialized namespace

Run the probe only when the web process loads, migrations are applied, Redis and Celery are running, browser CI has
produced `browser_regression_summary.ci-chrome.json` and the cache traffic has been exercised.

### Production Blocker Checklist

| Project Details blocker | What closes it | Command or proof |
| --- | --- | --- |
| Production database config | Django points at PostgreSQL, not SQLite | `DB_ENGINE=django.db.backends.postgresql` plus connection settings |
| Shared cache config | Django cache uses Redis or another shared backend | `CACHE_BACKEND=django.core.cache.backends.redis.RedisCache` and `CACHE_LOCATION` |
| Celery config | Broker and result backend use the deployed Redis; beat entries configured | `REDIS_URL` plus `python manage.py check` |
| Production security config | Local runtime and debug off, real secret, explicit hosts and origins, HTTPS, secure cookies, HSTS | `python scripts/run_production_readiness_probe.py --require-ready` |
| Database runtime proof | Connect, `SELECT 1`, migrations, isolated probe record | Probe database section |
| Shared cache runtime proof | Write, read and delete through the shared cache | Probe cache section |
| Celery worker and beat proof | Worker ping, probe task round trip, fresh beat heartbeat | Probe Celery section |
| Production cache traffic proof | Telemetry for every namespace under deployed traffic | `python scripts/exercise_materialized_cache_traffic.py --allow-live-external`, then the probe |
| Browser CI proof | CI Chrome summary with zero skipped Selenium tests | `artifacts/browser/browser_regression_summary.ci-chrome.json` |
