# ALFRED on Windows

Latest development acceptance, 2026-10-16: source/package candidate 4aa7ac7 passed
local native, browser, repeat-build and M21 rollback checks; it is not deployed.
See [package evidence](WINDOWS_PACKAGE.md) and [current status](PROJECT_STATUS.md).
Production source remains 3932f391. A current read-only check could not reach
port 8000; no service action or private DB access was attempted. The audit poll
below is historical and does not establish present availability.

Final audit poll: /health/live/ 200, /health/native/ 404 on a runserver listener;
no audit runtime action. Verify actual data/worker/native identity before assuming
the documented native launcher currently owns port 8000.

**Current runtime baseline — 2026-10-15:** Source 3932f391 is deployed in F:/ALFRED/alfred_ai; selected private runtime is F:/ALFRED/restored-runtime/db.sqlite3. Preserve operator config/keys/media/queues. Historical native/package gates passed, but this audit did not observe service health on 8000 and did not restart it. Real-account, sign-in, separate-PC and installer acceptance remain open. [Acceptance plan](ALFRED_END_TO_END_ACCEPTANCE.md).

See the [standalone package guide](WINDOWS_PACKAGE.md),
[acceptance continuation](ACCEPTANCE_20260925.md) and
[18 September verification report](NATIVE_HARDENING_VERIFICATION.md)
for dated test results, executable proof, backups and remaining acceptance work.

The native application uses **Waitress + Huey + SQLite**. Docker, WSL, Redis
and a Celery service are unnecessary for this runtime. The interface opens in
your browser; two hidden processes handle web requests and background jobs.

## Start and stop

For the existing checkout, double-click the **ALFRED** shortcut (`ALFRED.lnk`)
or **Start ALFRED.cmd** in `F:\ALFRED`.
It uses the existing account database, uploads and models. First startup may
take a minute while it applies migrations and prepares static assets.
Double-click **Stop ALFRED.cmd** to stop after current work finishes.

For a separate installation, run `ALFRED-Setup.exe` from the
[current release](WINDOWS_PACKAGE.md) and use the ALFRED
desktop shortcut. The installer includes Python and the application libraries.
It creates a separate data folder at `%LOCALAPPDATA%\ALFRED`; existing checkout
data is not silently copied into a new installation.

The default address is `http://127.0.0.1:8000/`. If another program occupies
that port, the launcher chooses the next available port and opens it. Starting
ALFRED again opens the same running instance. Closing the browser keeps jobs
running; Stop ALFRED closes the server and worker.

Command-line controls:

```powershell
.\.venv\Scripts\python.exe alfred_native.py status
.\.venv\Scripts\python.exe alfred_native.py start --no-browser
.\.venv\Scripts\python.exe alfred_native.py stop
# Installed/portable executable, explicitly using the existing checkout data:
.\dist\ALFRED\ALFRED.exe start --data-dir F:\ALFRED
```

The native launcher binds to this computer only. LAN service and Windows
auto-start are separate configurations, not enabled by this installer.

### Automatic startup after Windows sign-in

The simplest way is **Settings > Start with Windows** in ALFRED (for the person who
manages ALFRED on this PC). It switches the same current-user `ALFRED` Run entry
on or off and chooses whether ALFRED opens in the browser or starts quietly in the
notification area. It writes and reads the entry through WMI, so the status shown
is what Windows itself will run, including a switch-off in Windows Startup apps.
The browser choice is kept in `config\local.env` as `ALFRED_START_OPENS_BROWSER`.

For the existing checkout, double-click **Enable ALFRED startup.cmd** in
`F:\ALFRED`. Wait for its confirmation before closing the window. Alternatively,
run the following in PowerShell from `F:\ALFRED`:

```powershell
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\scripts\set_windows_autostart.ps1 -Action Enable
```

This registers a current-user Windows Run entry named `ALFRED`. It starts the
packaged executable quietly with the existing checkout data and no browser.
A source checkout without `dist\ALFRED` starts with the checkout's own
`.venv\Scripts\pythonw.exe`, which opens no window. If your data lives in
another folder, add it: `"Enable ALFRED startup.cmd" -DataDirectory F:\ALFRED\restored-runtime`.
Windows sign-in is required; this is not a service that runs before login.
The execution-policy option applies only to this script process.
Keep the complete `dist\ALFRED` folder in place. For another installation, pass
`-Executable` and `-DataDirectory` explicitly to select its executable and data.

Use `-Action Status` to inspect the entry or `-Action Disable` to remove it,
with the same paths if you supplied them. These commands do not stop ALFRED or
interrupt an ongoing verification. Windows Settings > Apps > Startup can also
disable the entry. Registering it does not prove an actual Windows sign-in;
check ALFRED after the next normal sign-in. Verification has a separate startup
control described below.

### Use ALFRED from your phone or another PC on home Wi-Fi

Off by default; ALFRED then answers only this PC. To open it from other devices on
your home network, add `ALFRED_LAN_ACCESS=true` to `config\local.env` in the data
folder and restart ALFRED. It prints (and records in `artifacts\native\runtime.json`)
addresses such as `http://192.168.1.20:8000/` to open on the other device.

- When Windows asks whether to let `pythonw.exe` (or `ALFRED.exe`) communicate,
  allow **Private networks** only. Never allow public networks.
- ALFRED refuses any device outside the home ranges 10.x, 172.16-31.x, 192.168.x
  and fd00::/8, and accepts only this PC's own addresses and name.
- Other devices sign in with an ALFRED password. Google, GitHub and Microsoft
  sign-in accept only this PC's `127.0.0.1` address.
- The `http://` address is plain HTTP inside your home network: use it only on a
  Wi-Fi network you trust, never on public or shared Wi-Fi.
- ALFRED also answers HTTPS on port 8443 (the next free port if taken), so other
  computers on the home network get a secure address for notifications. Phones
  use only the ALFRED Link address (Settings > Remote access): passkeys, push and
  the installed app belong to one address. It makes
  its own root certificate, limited to home-network addresses and `.local` names,
  and a server certificate for this PC (397 days, renewed automatically). Keys
  stay encrypted in `artifacts\local-tls`. Settings > Phone notifications has the
  certificate download, the Windows install steps and its SHA-256 fingerprint.
  Windows asks once more to allow private networks for the HTTPS port. If the
  PC's address changes, restart ALFRED; computers that installed the root keep working.
- If the router gives this PC a new address, restart ALFRED to pick it up.

## Data and secrets

All writable state stays in the selected data folder:

| Path | Content |
| --- | --- |
| `db.sqlite3` | Accounts and application records |
| `media` | Retained private uploads |
| `ml_models` | Locally trained artifacts |
| `config/native.env` | Automatically generated local secret; keep private |
| `config/alfred_ui.json` | Optional UI overrides |
| `artifacts/native/jobs.sqlite3` | Persistent background queue and results |
| `artifacts/native/cache/json-v1` | Shared local cache, JSON only; older rows beside it are never opened |
| `artifacts/native/server.log`, `worker.log` | Startup and background diagnostics |

First adoption of an existing database records the previous Django signing key
as a fallback. Existing encrypted email tokens remain readable and new tokens
use the new key. Keep `config/native.env` with backups. An explicit
`--data-dir` wins over `ALFRED_DATA_DIR`; otherwise the source launcher uses its
repository and the executable uses `%LOCALAPPDATA%\ALFRED`.

The installer contains code, libraries, OCR engine assets and static files.
It excludes your database, uploads, learned models, local settings and secrets.
Uninstalling the application retains the separate data folder.

## Private storage permission repair

Post-audit development refuses an existing data/configuration directory that
grants access beyond its owner and SYSTEM. It creates new private directories
before writing keys, databases, queues, caches or recovery payloads. Existing
installations need a separately approved repair; no runtime startup silently
changes their ACLs. Use an explicit writable data directory outside the source
checkout for a fresh installation.

From the reviewed development checkout, first select the actual runtime and a
new retained plan path outside it. The plan contains original permissions and
private filenames, so its directory is protected and must remain private:

```powershell
& $python alfred_private_storage.py $dataDirectory --plan $retainedPermissionPlan
$planHash = (Get-FileHash -LiteralPath $retainedPermissionPlan -Algorithm SHA256).Hash.ToLowerInvariant()
```

This command is a dry run: it inspects the target and records a rollback plan.
Obtain explicit repair authorization, verify a current backup, stop all writers
using the documented launcher, and review the selected Windows owner. Only then:

```powershell
& $python alfred_private_storage.py $dataDirectory --plan $retainedPermissionPlan --expected-sha256 $planHash --apply --authorization-reference $approvalReference --quiesced
```

Every target and original ACL must still match the retained plan before repair.
Only the Windows owner and SYSTEM retain access; the owner-run launcher, server,
worker and scheduler use that same identity. A distinct service identity requires
a separately reviewed permission policy, not a broad Users grant. No file
contents, encryption keys or financial records are changed. On interruption,
retain the plan and inspect the partially protected tree before retrying.

An authorized permission rollback uses the same pinned plan with `--rollback`
instead of `--apply`, after writers stop. It refuses a changed file inventory,
size or modification time; it never blindly restores ACLs over new writes.
Restoring the old broad ACL may reintroduce the original privacy issue. This is
local permission repair, not a portable-key or device-loss recovery test.

## Background processing

On Windows, the running supervisor owns an ALFRED notification-area icon.
It stays after the launcher and browser close. Click it to open the selected
local port, or right-click for the offline installation guide, data folder and
**Stop ALFRED**. The icon remains during graceful shutdown and is removed when
jobs finish. Windows may place it under the notification area's arrow.
Headless development checks can set `ALFRED_NO_TRAY=1`; normal launches show it.

One Huey consumer runs two thread workers and a scheduler. The queue uses its
own SQLite file; the shared cache also uses SQLite. Startup waits for a real
queued probe to complete before opening the browser.

| Job | Schedule while running (UTC) |
| --- | --- |
| Scheduler heartbeat | Every minute |
| Low-confidence statement retry | Every 20 minutes, up to 3 documents |
| Verified evidence refresh | Every 6 hours, up to 75 records |
| Evidence cleanup | Daily at 02:15 |
| Eligible model training | Daily at 03:00, subject to existing consent/data gates |

Shutdown waits for in-flight work; queued jobs survive restart. The native
SQLite adapter now records a claim before removing a queued job and acknowledges
it only after completion. Queue/schedule transfers are atomic and SQLite uses
full synchronous writes. An exclusive worker lock prevents concurrent recovery.
After an abrupt stop, repeatable maintenance jobs are replayed up to three times.
Interrupted imports, training and unknown jobs retain their payload for review;
their application changes cannot share the queue transaction, so automatic
replay could repeat partially completed changes. This is not exactly-once
execution or a hardware power-loss certification.

```powershell
.\ALFRED.exe jobs
.\ALFRED.exe retry-job --job-id <ID-from-jobs>
```

Check partial changes before explicitly retrying a retained job. Project Details
flags jobs awaiting review. Job outcomes and timing are retained for 30 days in
`artifacts/native/jobs.sqlite3`; document contents and task arguments are not
copied into the operational history. Unfinished claims are never aged out.

Schedules do not run while the application/computer is off. External source
refreshes and Travel map tiles still need internet access. Pages, charts,
controls and fonts use bundled assets, so ALFRED starts and opens offline.

## Local AI prerequisites

Assistant answers, private memory and document questions use Ollama on this
computer at the fixed address `127.0.0.1:11434`. ALFRED never downloads a model.
Install Ollama and these two models while online; they then work offline:

```powershell
ollama pull all-minilm:latest
ollama pull qwen3.5:4b
```

`ollama list` shows what is installed. `ALFRED_MEMORY_OLLAMA_MODEL` selects a
different local reasoning model; cloud-hosted Ollama models are refused. Startup
does not depend on either model. Without them the rest of ALFRED keeps working
and the assistant reports that the local model is unavailable.

`ALFRED_LOCAL_AI_THINKING` (default `auto`) lets a model that reports the
`thinking` capability (for example Qwen 3.5 or Gemma 4) reason privately before
answering hard general or travel questions: puzzles, optimisation, itineraries,
schedules, or questions with many figures. Quick lookups and owner-record
questions never think. `on` thinks for every general or travel question, `off`
never does. `ALFRED_LOCAL_AI_THINKING_TOKENS` (default 3072) is added to the
answer budget for that hidden reasoning, which is never shown or saved; it is
dropped first if the sources would not fit the context window. A thinking answer
takes longer, so keep `ALFRED_LOCAL_AI_TIMEOUT_SECONDS` above the time your GPU
needs for about 4,000 tokens.

## Backup and restore

1. Stop ALFRED and wait for shutdown to finish.
2. Copy `db.sqlite3`, `media`, `ml_models`, `config`, and
   `artifacts/native/jobs.sqlite3` to a private backup folder. Include any
   `db.sqlite3-wal`/`db.sqlite3-shm` sidecars still present, or use SQLite's
   backup API as in the verification script. Keep the folder together.
3. Restore into a **new empty data folder** and start with `--data-dir` pointing
   there. Sign in, check totals, and download a retained document before adopting
   it. Do not overwrite a running data folder.

The verification script demonstrates a SQLite backup-API snapshot, restored
login/session, financial totals and private file download over real HTTP.
It uses synthetic records in disposable folders, never the live account.

### Off-PC backup (Cloudflare R2) and the backup key (owner decision 2026-11-19)

One-time setup:

1. Create a free Cloudflare account, an R2 bucket and an API token limited to that bucket (Object Read & Write).
   Put `ALFRED_MEMORY_R2_ACCOUNT_ID`, `ALFRED_MEMORY_R2_BUCKET`, `ALFRED_MEMORY_R2_ACCESS_KEY` and
   `ALFRED_MEMORY_R2_SECRET_KEY` in the data folder's `config/local.env`, and `ALFRED_CLOUD_BACKUP_AUTHORIZED=true`.
   Never paste them in a chat.
2. In the Google Cloud project used for sign-in, turn on the Google Drive API and add the `drive.appdata` permission.
3. In ALFRED: Settings > Backup key. Choose a passphrase (12+ characters, kept on paper or in your head), press
   "Make the key and lock it", then "Save the locked copy to Google Drive". The card shows the key file path.

Each backup (ALFRED stopped first):

```powershell
.venv\Scripts\python.exe scripts\cloud_backup.py --data-dir F:\ALFRED\restored-runtime upload --create --backup-dir F:\ALFRED\backup-YYYYMMDD --key-file F:\ALFRED\restored-runtime\artifacts\backup-key\backup.key --recovery-copy-confirmed
```

The archive is encrypted on the PC, uploaded, read back from R2 and hash-checked. `list` shows what is in the bucket.
The bucket always stays inside Cloudflare's free allowance: every upload first clears parts that a cut-off upload left
behind and is refused when everything in the bucket plus the new archive would pass 9 GB; the nightly backup removes its
oldest copies first (never the newest verified one) and stops for the month after 60 tries (at most about 70,000 of the
free million writes).

New PC after a loss: install ALFRED, start it with a new empty data folder, sign in with Google, open Settings >
Backup key, press "New PC: fetch the locked copy from Google Drive" and type the passphrase. Then download and restore
into another new empty folder:

```powershell
.venv\Scripts\python.exe scripts\cloud_backup.py --data-dir <new data folder> download --archive <sha256 from list> --key-file <new data folder>\artifacts\backup-key\backup.key --to <download folder>
```

```powershell
.venv\Scripts\python.exe scripts\release_recovery.py --backup <download folder> --key-file <key file> --restore <restored data folder>
```

Start ALFRED with `--data-dir <restored data folder>`, sign in and check totals before adopting it.

## Reproduce verification and build

```powershell
.\.venv\Scripts\python.exe scripts/verify_native_runtime.py --browser
.\.venv\Scripts\python.exe scripts/verify_native_runtime.py --browser --extended
.\.venv\Scripts\python.exe manage.py test --noinput
.\.venv\Scripts\python.exe -m PyInstaller packaging/ALFRED.spec --noconfirm
.\.venv\Scripts\python.exe scripts/verify_native_runtime.py --executable dist/ALFRED/ALFRED.exe --browser
.\.venv\Scripts\python.exe scripts/package_windows_release.py --bundle dist/ALFRED --output artifacts/windows-release --iscc F:/ALFRED-tools/InnoSetup/ISCC.exe --signing-mode development
```

To build the free keys into a copy for other people (owner decision 2026-11-19), set
`$env:ALFRED_BUNDLE_KEYS_FROM = "F:\ALFRED\restored-runtime\config\local.env"` before the PyInstaller step.
Only keys that can never charge are sealed (sign-in clients, FRED, Alpha Vantage, Reddit, OpenRouteService); Google
Maps and other paid keys are always left out. The sealed file lives only in `build/` and the bundle, never in Git.
Encryption keeps them out of plain text; someone who unpacks the installer can still recover them, so only free keys
belong there.

Build tools are listed in `requirements-build.txt`. Inno Setup 6.7.3 builds the
installer. `artifacts/ops/native_huey_verification.json` and
`native_exe_verification.json` record integration results. The executable is
built for Windows x64; validation on a clean second PC remains a separate check.

Frozen bundles contain `build-provenance.json` with their exact Git commit and
tree. Build start/end and distribution assembly require a clean matching
checkout. Keep that source checked out through assembly and choose a fresh output
directory; the package helper rejects older bundles and existing release outputs.
Later checkpoints do not change the embedded source record.

The existing Docker/Celery configuration is retained as an optional alternative.

The extended check needs the official axe-core 4.13.0 npm package extracted to
`artifacts/tools/package`; see the pinned download/hash in the CI workflow.
It checks 12 concurrent users by default, seven pages at four widths, automated WCAG checks,
keyboard navigation and an executing worker killed during a test job.
Use `--load-users 24 --load-writes 20 --load-seconds 120` for 480 synthetic
writes followed by two minutes of repeated dashboard checks per user. Reports
record request counts, latency, arithmetic and ownership checks. This is a
bounded synthetic workload, not proof of capacity under arbitrary real usage.
See [Windows acceptance](WINDOWS_ACCEPTANCE.md) for the separate-PC/reboot kit.

For actual elapsed-time observation, keep Windows awake and ALFRED running:

```powershell
.\.venv\Scripts\python.exe scripts/observe_native_runtime.py --data-dir F:\ALFRED --hours 18 --keep-awake --report artifacts/ops/native_overnight_verification-NEW-RUN.json
```

An interrupted observation or missed schedule remains a failed/incomplete proof.
Use `--keep-awake` to prevent automatic Windows sleep during observation. Choose
a window that includes the daily cleanup and training times; the option does not
prevent manual shutdown or reboot.
In India, refresh runs at 05:30, 11:30, 17:30 and 23:30; cleanup at 07:45 and
eligible training at 08:30. A scheduled training cycle can legitimately skip
models because consent, data, freshness or runtime approval gates are unmet.

Use a new report filename for each run; existing evidence is never overwritten.
To check a saved run without starting work:

```powershell
.\.venv\Scripts\python.exe scripts/observe_native_runtime.py --data-dir F:\ALFRED --report artifacts/ops/native_overnight_verification-NEW-RUN.json --status
```

Status checks classify stale samples from an unfinished run as `interrupted`,
even if its saved status says `observing`. Exit code zero means a completed pass;
an active, interrupted or failed run returns one. The original report is retained.

### Verification across Windows sign-ins

The checkout can keep attempting a continuous observation after a host restart:

```powershell
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\scripts\set_observation_autostart.ps1 -Action Enable -PythonExecutable F:\ALFRED\.venv\Scripts\python.exe
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\scripts\set_observation_autostart.ps1 -Action Status
```

Use the project's configured Python executable. This developer verification
helper requires the checkout and its environment; the installed app itself
still runs without a separate Python installation.

Enable creates the current-user `ALFRED Verification` startup entry and starts
the supervisor quietly. The ordinary `ALFRED` startup entry is unchanged. Each
attempt lasts at least ten hours and covers the next refresh, cleanup and
training schedules with a thirty-minute margin. A reboot or sampling gap
requires a new full attempt; older reports remain in
`artifacts/ops/continuous-observation`. Status reads the latest report and
detects stale samples. The startup entry is removed after a completed pass.

The helper leaves power settings unchanged: keep Windows awake for a continuous
run. A completed failed attempt stops for investigation instead of being retried
silently. After fixing its cause, run `scripts/complete_native_observation.py`
with `--data-dir`, `--executable`, `--evidence-dir` and `--retry-failed` to make an
explicit retry. Preserve the prior evidence.

To cancel verification and remove only its own startup entry:

```powershell
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\scripts\set_observation_autostart.ps1 -Action Disable
```

The observer stops within approximately one sampling interval. ALFRED remains
running. Enabling again clears that cancellation marker.
