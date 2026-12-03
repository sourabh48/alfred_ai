# ALFRED on Windows

Latest development acceptance, 2026-10-16: source/package candidate 4aa7ac7 passed
local native, browser, repeat-build and M21 rollback checks; it is not deployed.
See [package evidence](NATIVE_WINDOWS.md#standalone-windows-package) and [current status](PROJECT_STATUS.md).
Production source remains 3932f391. A current read-only check could not reach
port 8000; no service action or private DB access was attempted. The audit poll
below is historical and does not establish present availability.

Final audit poll: /health/live/ 200, /health/native/ 404 on a runserver listener;
no audit runtime action. Verify actual data/worker/native identity before assuming
the documented native launcher currently owns port 8000.

**Current runtime baseline — 2026-10-15:** Source 3932f391 is deployed in F:/ALFRED/alfred_ai; selected private runtime is F:/ALFRED/restored-runtime/db.sqlite3. Preserve operator config/keys/media/queues. Historical native/package gates passed, but this audit did not observe service health on 8000 and did not restart it. Real-account, sign-in, separate-PC and installer acceptance remain open. [Acceptance plan](ACCEPTANCE.md#alfred-end-to-end-product-acceptance).

See the [standalone package guide](NATIVE_WINDOWS.md#standalone-windows-package),
[acceptance continuation](https://github.com/sourabh48/alfred_ai/blob/5cfb84d5f77d68ed1988fc01281c3304501d988a/docs/ACCEPTANCE_20260925.md) and
[18 September verification report](https://github.com/sourabh48/alfred_ai/blob/5cfb84d5f77d68ed1988fc01281c3304501d988a/docs/NATIVE_HARDENING_VERIFICATION.md)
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
[current release](NATIVE_WINDOWS.md#standalone-windows-package) and use the ALFRED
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

Assistant answers, private memory and document questions use ALFRED's own model
engine on this computer at the fixed address `127.0.0.1:11434`. There is no
separate Ollama app: ALFRED starts the engine (the official Ollama Windows
engine, unpacked into `engine\ollama` next to the app folder) within two minutes when nothing
answers, with cloud models turned off. `ALFRED_OLLAMA_ENGINE` points at another
`ollama.exe`; `ALFRED_OLLAMA_MODELS` (default `%USERPROFILE%\.ollama\models`) is
the model folder. ALFRED never downloads a model. Pull these two models while
online; they then work offline:

```powershell
F:\ALFRED\engine\ollama\ollama.exe pull all-minilm:latest
F:\ALFRED\engine\ollama\ollama.exe pull qwen3.5:4b
```

`ollama.exe list` shows what is installed. The engine writes its messages to
`engine.log` beside `ollama.exe`. `ALFRED_MEMORY_OLLAMA_MODEL` selects a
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
See [Windows acceptance](ACCEPTANCE.md#clean-pc-and-reboot-acceptance) for the separate-PC/reboot kit.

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

## Install and use Alfred - Finance Assistant

_Moved from `docs/INSTALLATION.md` on 2026-12-03._

**Release/acceptance boundary — 2026-10-15:** M15 AI/UI source 3932f391 was deployed locally; packaged synthetic acceptance does not certify installation on a fresh PC. Preserve existing data/config/keys and use the existing launcher with its selected data directory. New-account initialization examples below are for new isolated installs, never a restored private installation. Separate-PC install/upgrade/uninstall, Windows sign-in and normal-account acceptance remain pending. See [acceptance plan](ACCEPTANCE.md#alfred-end-to-end-product-acceptance).

**[Open this guide as a website](https://sourabh48.github.io/alfred_ai/guide/)** · A product of Life on our Trails

[← Project overview](../README.md) · [Windows downloads](https://github.com/sourabh48/alfred_ai/releases/tag/v1.1.0-preview.1) · [Developer setup](DEVELOPMENT.md)

Use this guide to install the Windows x64 application. Python and dependencies
are included. The images below are illustrated instructions, not screenshots;
Windows and setup screens can vary.

### 1. Download

![Download ALFRED-Setup.exe from the GitHub release](guide/images/01-download.svg)

Download **[ALFRED-Setup.exe](https://github.com/sourabh48/alfred_ai/releases/download/v1.1.0-preview.1/ALFRED-Setup.exe)**.
For portable use, choose the ZIP and extract it completely. Checksums are on the
release page. This preview installer is not digitally signed.

### 2. Install

![Follow ALFRED Setup to install the application and shortcuts](guide/images/02-install.svg)

Run the installer and follow setup. Installation is for your Windows account;
administrator access is not required. ALFRED adds desktop and Start menu
shortcuts and an uninstaller.

### 3. Launch

![Open the launcher and wait for your browser to open](guide/images/03-launch.svg)

Open **ALFRED** from the desktop or Start menu, then create an account or sign in
when the browser opens. In the portable folder, run **ALFRED Launcher.exe**.
Keep `_internal` and both executables together.

The usual address is `http://127.0.0.1:8000/`. Use the launcher to find the correct
address if ALFRED selected another port.

### 4. Use the tray icon

![Find the ALFRED A icon in the Windows tray and right-click for its menu](guide/images/04-tray.svg)

The **A icon** remains in the Windows notification area while ALFRED runs.
If Windows hides it, open the **↑ arrow** near the clock. Windows taskbar settings
let you choose which icons stay visible.

| Tray action | What it does |
| --- | --- |
| **Open ALFRED**, or click the icon | Opens the correct browser address |
| **Installation guide** | Opens the bundled illustrated guide offline |
| **Open data folder** | Opens this runtime's selected data folder |
| **Stop ALFRED** | Finishes active work and shuts down; the icon disappears afterward |

Closing the browser leaves background jobs running. The icon also appears when
ALFRED starts quietly after Windows sign-in.

### Update, uninstall and keep your data

Installed and portable copies use `%LOCALAPPDATA%\ALFRED` by default. Source
checkouts use their repository folder. Installing a release does not import
development data automatically.

Back up the database, uploads, models and private configuration together before
moving data or updating. Run a newer installer to update; for portable use,
stop ALFRED and replace its program folder. Uninstall through the Start menu,
Windows Settings → Apps, or **Uninstall ALFRED.cmd**. Saved data is retained.

[Backup and restore](NATIVE_WINDOWS.md#backup-and-restore) ·
[Full package guide](NATIVE_WINDOWS.md#standalone-windows-package) · [Privacy and storage](DATA_PRIVACY_AND_STORAGE.md)

### Developer installation

Developers use **Git and Python 3.12** to create a virtual environment, install
requirements and start `alfred_native.py`. Follow the separate
[developer setup instructions](../README.md#install-and-develop) and
[testing/build guide](DEVELOPMENT.md). These steps are unnecessary for the
installer and portable downloads.

## Windows source application setup

_Moved from `docs/WINDOWS_SETUP.md` on 2026-12-03._

**Existing installation safety — 2026-10-15:** Setup/init examples apply to new synthetic/fresh installs. Never replace keys or initialize a new DB for the existing F:/ALFRED/restored-runtime installation. Deployed source is 3932f391; current service health requires authorized operational diagnosis. Obtain current SDK/toolchain and use [acceptance plan](ACCEPTANCE.md#alfred-end-to-end-product-acceptance) before a real upgrade.

Prepared on 2026-10-05 for the pre-reinstall checkpoint. These are recovery
instructions to retain now; Windows has not been reinstalled and private data
has not been restored by this preparation. Read the
[reinstall checklist](BACKUP_AND_RESTORE.md#windows-reinstall-checklist) before formatting.

The current Git checkout is **F:\ALFRED**, containing `manage.py`. Its
`alfred_ai` subdirectory is the Django package. A new clone may use a different
folder; run commands from the folder containing `manage.py`.

### Git

Install [Git for Windows](https://git-scm.com/install/windows), then verify
`git --version`. GitHub authentication recovery is separate from the source
checkout; keep account recovery or SSH key recovery available independently.

### Supported Python version

Use **64-bit CPython 3.12** with pip, venv and Tcl/Tk. The current validated
installation is 3.12.2; the bootstrap deliberately selects the 3.12 series,
because the pinned scientific packages have been validated on it. Django 6
requires Python 3.12 or newer, but newer Python series have not been validated
for the whole dependency set.

Use the [official Python Windows installation guide](https://docs.python.org/3.12/using/windows.html).
[Python 3.12.10](https://www.python.org/downloads/release/python-31210/) is the
last 3.12 release with the traditional Windows binary installers; subsequent
3.12 releases provide security fixes. Select the x64 installer, pip, Tcl/Tk,
the Python launcher and the long-path option. If using another distribution
of 3.12, verify its patch/security support and use `-PythonExecutable` below.

```powershell
py -3.12 --version
py -3.12 -c "import struct; print(struct.calcsize('P') * 8)"
```

The second command must print `64`. Use a supported Windows installation.

### PowerShell

Windows PowerShell 5.1 or PowerShell 7 works. The scripts do not require an
administrator account or a persistent execution-policy change. If local
policy blocks a reviewed script, use a process-scoped invocation:

```powershell
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\scripts\setup_windows.ps1
```

[Microsoft documents execution-policy scopes](https://learn.microsoft.com/en-us/powershell/module/microsoft.powershell.core/about/about_execution_policies).
Organization Group Policy may still apply.

### Browser required by Selenium

ALFRED opens the default browser for normal use. Install Chrome for the
existing Chrome regression workflow. Selenium is included in the Python
requirements; [Selenium Manager](https://www.selenium.dev/documentation/selenium_manager/)
can obtain the matching driver. The first browser test needs network access
for its driver unless already available. Browser profiles, cookies and caches
are private runtime data and are not source dependencies.

### OCR / Tesseract

RapidOCR, ONNX Runtime, its packaged model assets and PyMuPDF are installed by
the Python requirements for general document OCR. **Scanned document OCR
also uses Tesseract** when it is installed. For that feature,
follow the [Tesseract Windows installation instructions](https://tesseract-ocr.github.io/tessdoc/Installation.html)
(which link the Windows installer), install English language data, and set
this path privately in the selected data directory's `config/local.env`:

```text
TESSERACT_CMD=C:\Program Files\Tesseract-OCR\tesseract.exe
```

Verify the installed executable with:

```powershell
& 'C:\Program Files\Tesseract-OCR\tesseract.exe' --version
```

### Visual C++ / build tools

Scientific, OCR and audio packages use native Windows DLLs. Install the
[Microsoft x64 Visual C++ Redistributable](https://learn.microsoft.com/en-us/cpp/windows/latest-supported-vc-redist)
if their imports report a missing MSVC runtime. The tested Python/x64
dependencies use wheels; Visual Studio C++ Build Tools are not a normal
application prerequisite. If pip tries to compile a pinned package, first
check that Python is 64-bit 3.12 and investigate the missing wheel rather
than silently changing packages.

### Node / npm and Java

Neither is required to run or rebuild this source application's web assets.
JavaScript libraries are checked into `static/vendor`; the application has
no Node build step or Java service. Node may be needed for agent tooling;
follow [agent tooling recovery](https://github.com/sourabh48/alfred_ai/blob/5cfb84d5f77d68ed1988fc01281c3304501d988a/artifacts/reinstall/AGENT_TOOLS_REINSTALL.md)
for that separate installation. The native runtime uses Waitress, Huey and
SQLite without a PostgreSQL, Redis, Docker or Celery service.

### Clone

The pre-reinstall branch is `codex/native-runtime-hardening-20260918`.
Use the verified commit recorded in the final checkpoint when choosing the
recovery revision, rather than assuming `master` contains the preparation.

```powershell
New-Item -ItemType Directory -Path F:\ALFRED -Force | Out-Null
Set-Location F:\ALFRED
git clone --branch codex/native-runtime-hardening-20260918 https://github.com/sourabh48/alfred_ai.git alfred_ai
Set-Location .\alfred_ai
git rev-parse HEAD
```

Do not clone over an existing checkout. If restoring the existing private
installation, use the separately verified backup manifest and the
post-reinstall recovery prompt before first startup. Preserve
`config/native.env` alongside its database; it protects encrypted credentials
and signed sessions. Bootstrap refuses an existing database without this
file. Fresh application setup does not restore accounts or private files.

### Fresh venv and dependencies

The bootstrap handles this, or run the equivalent dependency steps manually:

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install --upgrade pip
python -m pip install -r requirements.txt
python -m pip check
```

Use a new venv; copying the old `.venv` is unnecessary. `requirements.txt` is
the dependency entry point and includes the CPU PyTorch index. Retain any
versioned constraints it references. These are large downloads; allow disk
space and network access. Do not mix Graphify or global agent-tool packages
into the application venv.

### Environment setup and bootstrap

`config/native.local.env.example` is the safe **native Windows** template.
`config/local.env.example` is the separate Compose/PostgreSQL template.
For a fresh native profile, copy only when the destination does not exist:

```powershell
if (-not (Test-Path .\config\local.env)) {
    Copy-Item .\config\native.local.env.example .\config\local.env
}
.\scripts\setup_windows.ps1
```

The script creates `.venv` if absent, checks Python/x64, installs dependencies,
runs `pip check`, preserves existing environment files, creates runtime
directories, and runs Django `manage.py check` in the actual native settings
context. It reuses the launcher's one-time `config/native.env` creation and
does not run migrations or start ALFRED by default. Stop ALFRED and let its
worker finish before rerunning setup on an existing installation.

Select a different runtime data folder or explicit Python installation with:

```powershell
.\scripts\setup_windows.ps1 -DataDirectory 'F:\ALFRED_DATA' -PythonExecutable 'C:\Path\To\Python312\python.exe'
```

Provider credentials belong only in the data folder's private
`config/local.env`. Native settings use SQLite, local diskcache and Huey;
do not carry over Compose database/broker settings as a native template.
Local configuration precedence is explicit process variables, then
`config/local.env`, then legacy `.env`. Native configuration then loads its
persisted signing key from `config/native.env`. Never replace that file
while recovering an existing database.

### Migrations and Django validation

For an empty new data directory, the bootstrap can migrate explicitly:

```powershell
.\scripts\setup_windows.ps1 -MigrateFresh
```

This refuses any existing `db.sqlite3`, including a restored database. It
runs the equivalent of `python manage.py check` and
`python manage.py migrate --noinput` after the same native configuration used
by the launcher. Do not use fresh-database migration as a private-data
recovery command.

For source-development checks using `alfred_ai.settings`, select the matching
data folder and SQLite explicitly. Explicit source configuration keeps priority;
when no source signing key is configured, settings reuse the persisted
`config/native.env` key instead of a public development default:

```powershell
$env:ALFRED_LOCAL_RUNTIME = 'true'
$env:ALFRED_AUTO_TRAIN_ON_STARTUP = 'false'
$env:ALFRED_DATA_DIR = 'F:\ALFRED\alfred_ai'
$env:DATABASE_URL = 'sqlite:///F:/ALFRED/alfred_ai/db.sqlite3'
.\.venv\Scripts\python.exe manage.py check
.\.venv\Scripts\python.exe manage.py makemigrations --check --dry-run
# On an empty development database only:
.\.venv\Scripts\python.exe manage.py migrate
Remove-Item Env:DATABASE_URL, Env:ALFRED_LOCAL_RUNTIME, Env:ALFRED_AUTO_TRAIN_ON_STARTUP, Env:ALFRED_DATA_DIR
```

Change the example database path to your actual checkout. Retained native
databases should be reviewed and backed up before a launcher upgrade, which
automatically applies pending migrations. Optional browser validation is
`.\.venv\Scripts\python.exe scripts/run_browser_regressions.py --browser Chrome --require-browser`;
the runner uses disposable test data.

### Launch

From the repository root, for the default source runtime data folder:

```powershell
.\.venv\Scripts\python.exe alfred_native.py start
.\.venv\Scripts\python.exe alfred_native.py status
.\.venv\Scripts\python.exe alfred_native.py stop
```

Use `--data-dir 'F:\ALFRED_DATA'` on all three commands if setup used that
folder. The native launcher starts Waitress, the persistent Huey queue and the
tray icon, applies migrations, collects static assets, and opens the browser
at `http://127.0.0.1:8000/` (or the next free port). Source defaults to its
checkout; packaged releases default to `%LOCALAPPDATA%\ALFRED`. Closing the
browser leaves the worker running; use `stop` for graceful shutdown.

`Start ALFRED.cmd` also works, but it prefers an existing `dist` build. Use the
explicit Python command after rebuilding a source checkout to select its
current code. Package creation and Inno Setup are optional release tasks,
documented in [Windows packaging](NATIVE_WINDOWS.md#standalone-windows-package); they are not required
to launch the source application.

## Standalone Windows package

_Moved from `docs/WINDOWS_PACKAGE.md` on 2026-12-03._

**Latest local review candidate — 2026-10-16:** Frozen source
`4aa7ac70fa27c1410e695470af5c3987235244b1`, branch
`release/post-audit-runtime-20261016`, is not deployed or published. A fresh
Python 3.12.10 / Django 6.0.9 bundle passed 35 native checks including seven
packaged Chrome flows. Exact-source gates passed 797 backend / 40 Chrome /
34 source-native/Ollama and actual M21 restore/promotion/restart/worker-crash/
source-rollback acceptance. The completed backend/Chrome/native suites have zero
failures/skips; M21's intentional worker failure is recorded separately.
[Current status](PROJECT_STATUS.md) records pending operational gates.

Local ignored evidence is under
`artifacts/releases/post-audit-4aa7ac7-28624710`: build/source manifest, complete
bundle inventory, copied native proof, hash-pinned dependency inputs and portable
verification. A second assembly in `post-audit-4aa7ac7-repeat-fa68edd5` matched
all 10,322 file paths and bytes, including these SHA-256 values:

| Accepted artifact | SHA-256 |
| --- | --- |
| `ALFRED.exe` | `39ef797c876cbbb434a467ef0697709524ff9a41c8f12c8adc05ac768673b5dc` |
| `ALFRED Launcher.exe` | `024ceab3c78756f2ad5e3e3f15abad4c130ab2c3debfbac068f28c19fc33dcae` |
| `portable/ALFRED-Windows-x64.zip` | `6db90bd1c03cb4689c7719030369efc3ba28c0cb1c393d2e92e4967e7465a90a` |

The 468,439,826-byte ZIP's 10,322 entries were independently decompressed and
matched to the accepted inventory by size and SHA-256. The acceptance kit is
prepared beside it. This is an application archive, not an encrypted user-data
backup. No private runtime was packaged, deployed or exported.

The SDK matched 151 application packages; those packages and bootstrap pip kept
their versions when five declared build tools were added. All 156 application/
build distributions have recorded public input hashes (154 wheels / two source
archives). Bootstrap pip is 25.0.1. Source-archive backend provenance and an
independent clean environment remain distinct from same-SDK repeatability.
Builds used fixed `PYTHONHASHSEED=1` and commit-time `SOURCE_DATE_EPOCH`, as in
[PyInstaller's reproducible-build guidance](https://www.pyinstaller.org/en/stable/advanced-topics.html#creating-a-reproducible-build).
These are build-process inputs; do not set them globally for application runtime.
Use a disposable data/configuration root and the house
`scripts.release_validation.environment` to strip operator credentials and disable
cloud, paid reasoning and startup training before analysis. Preserve its receipts
and use a fresh output directory. No installer compiler was available here;
installer lifecycle, separate-PC/reboot, normal-account and device-loss recovery
acceptance remain NOT_RUN. No live update or GitHub publication is authorized.

The Windows x64 release contains its own Python 3.12 runtime and application
dependencies. No Python, pip, virtual environment, Docker, PostgreSQL or Redis
installation is required on the destination PC.

The historical [1.1.0 travel preview verification](https://github.com/sourabh48/alfred_ai/blob/5cfb84d5f77d68ed1988fc01281c3304501d988a/docs/TRAVEL_RELEASE_VERIFICATION_20260929.md)
records that preview's package fingerprints, travel checks and local upgrade.

Previously published [Windows preview downloads](https://github.com/sourabh48/alfred_ai/releases/tag/v1.1.0-preview.1)
(these are not the local post-audit candidate):

- [Windows installer](https://github.com/sourabh48/alfred_ai/releases/download/v1.1.0-preview.1/ALFRED-Setup.exe)
- [Portable ZIP](https://github.com/sourabh48/alfred_ai/releases/download/v1.1.0-preview.1/ALFRED-Windows-x64.zip)
- [SHA-256 checksums](https://github.com/sourabh48/alfred_ai/releases/download/v1.1.0-preview.1/SHA256SUMS.txt)
- [Release manifest](https://github.com/sourabh48/alfred_ai/releases/download/v1.1.0-preview.1/release-manifest.json)

Local builds remain in the ignored `release` folder; binaries are distributed
as release assets rather than committed to Git. The developer's complete local
release folder also contains separate-PC acceptance launchers and a machine-bound
manifest; see `ACCEPTANCE.txt` there. That acceptance kit is separate from the
public downloads.
The [28 September tray verification](https://github.com/sourabh48/alfred_ai/blob/5cfb84d5f77d68ed1988fc01281c3304501d988a/docs/WINDOWS_TRAY_VERIFICATION_20260928.md)
records the preceding release's launcher, tray, installer and guide checks. The
[27 September verification](https://github.com/sourabh48/alfred_ai/blob/5cfb84d5f77d68ed1988fc01281c3304501d988a/docs/WINDOWS_PACKAGE_VERIFICATION_20260927.md)
records the previous release's checks, uninstall behavior and cleanup. The
[26 September runtime verification](https://github.com/sourabh48/alfred_ai/blob/5cfb84d5f77d68ed1988fc01281c3304501d988a/docs/WINDOWS_PACKAGE_VERIFICATION_20260926.md)
records the previous release's runtime, load, mobile and accessibility checks.

### Start using ALFRED

Follow the [illustrated installation guide](NATIVE_WINDOWS.md#install-and-use-alfred---finance-assistant) for pictures of
the download, setup, first launch and tray controls. The same guide is bundled
for offline use under **Installation guide** in the tray menu.

Choose either distribution:

- **Installer:** run `ALFRED-Setup.exe`, then open ALFRED from the desktop or
  Start menu. Installation is per Windows user and does not need administrator
  access.
- **Portable ZIP:** extract all of `ALFRED-Windows-x64.zip`, then double-click
  `ALFRED Launcher.exe` inside the `ALFRED` folder. Keep `_internal` and both
  executable files together. `Start ALFRED.cmd` opens the same launcher.

The launcher shows progress while the local server and worker start, then opens
the default browser. On a new PC, create an account. Double-click `Stop ALFRED.cmd`
or use the installed Stop ALFRED shortcut to finish background work and stop.
Closing the browser leaves scheduled work running.

The **ALFRED A icon** remains in the Windows notification area while the native
server runs, including quiet startup after sign-in. Click it to open the app;
right-click for the installation guide, data folder and graceful shutdown.
If Windows places it in the overflow area, use the arrow next to the clock.

To uninstall an installed copy, choose **Uninstall ALFRED** in the Start menu,
use Windows Settings > Apps, or run **Uninstall ALFRED.cmd** in its program
folder. Setup creates the actual `unins000.exe` uninstaller and its installation
record. Keep those files together. Uninstall cancels before deleting files if
ALFRED cannot stop; retry after background work finishes. It removes an ALFRED
sign-in entry only when that entry points to this installation. Saved data is
retained. For a portable copy, stop ALFRED and delete the extracted program folder.

Data is stored in `%LOCALAPPDATA%\ALFRED`, separately from the program files.
Replacing the portable folder, updating or uninstalling retains that data.
On the development checkout, the root `Start ALFRED.cmd` explicitly selects
`F:\ALFRED` so the existing workspace accounts and uploads remain available.
Neither distributable includes those accounts, private uploads or credentials.

The interface assets and OCR engines are bundled. Live external sources need
internet access. Background schedules run only while Windows and ALFRED are on.

### Build the same release

From the configured development environment:

```powershell
.\.venv\Scripts\python.exe -m PyInstaller packaging/ALFRED.spec --noconfirm --distpath artifacts/releases/next-build --workpath build
.\.venv\Scripts\python.exe scripts/verify_packaged_launcher.py --bundle artifacts/releases/next-build/ALFRED
.\.venv\Scripts\python.exe scripts/verify_native_runtime.py --executable artifacts/releases/next-build/ALFRED/ALFRED.exe --launcher "artifacts/releases/next-build/ALFRED/ALFRED Launcher.exe" --browser --extended --load-users 24 --load-writes 20 --load-seconds 120
.\.venv\Scripts\python.exe scripts/package_windows_release.py --bundle artifacts/releases/next-build/ALFRED --output artifacts/releases/next-build/distributables --iscc F:/ALFRED-tools/InnoSetup/ISCC.exe --signing-mode development
.\.venv\Scripts\python.exe scripts/verify_windows_installer.py --installer artifacts/releases/next-build/distributables/ALFRED-Setup.exe --report artifacts/ops/next-installer-lifecycle.json
```

These commands make an `UNSIGNED DEVELOPMENT BUILD`. For signed releases and verification, see [Windows code signing](NATIVE_WINDOWS.md#windows-code-signing).

Use a new output directory for a new release. Packaging checks the bundled
Python, Tcl/Tk, OCR models, templates and web assets; scans for private runtime
paths; verifies the ZIP CRCs; and writes `SHA256SUMS.txt` and a release manifest.
The integration runner clears system Python environment variables and removes
the development tools from the packaged process's PATH.

The installer verifier requires no existing registered ALFRED installation. It
uses disposable data and a program path with spaces and an apostrophe, verifies
upgrade retention and failed-shutdown protection, and restores the original
Windows startup entry and desktop shortcut after checking ownership-aware
uninstall cleanup. Before making changes it saves the original Windows state
and any desktop shortcut in its generated test folder, allowing recovery if
Windows or the test process is interrupted.

The separate-PC and real reboot checks remain distinct from local packaged
verification. Follow [Windows acceptance](ACCEPTANCE.md#clean-pc-and-reboot-acceptance) and retain its
Fresh/Reboot proofs and the [human observations](ACCEPTANCE.md#human-acceptance-checks).

## Windows code signing

_Moved from `docs/WINDOWS_CODE_SIGNING.md` on 2026-12-03._

ALFRED has two explicit build modes. `scripts/package_windows_release.py` refuses
to run without `--signing-mode`, and it never falls back from signed to unsigned.

| | `development` | `release` |
|---|---|---|
| Certificate | None | Public-CA certificate, required |
| Label | `UNSIGNED DEVELOPMENT BUILD` on the console, Setup's version name and file description, ZIP and output folder | None |
| Smart App Control | Nothing is claimed. Windows may block it. Never disable Windows security for it | Needs a separate clean-PC observation |
| Failure | Unchanged behaviour | Stops, and removes that run's Setup, ZIP and manifests |

**Current status: `BLOCKED_CERTIFICATE`.** Owner decision, 2026-11-02: no paid certificate
will be bought ("i dont wanna pay for a cert"). No public-CA certificate is configured, so no
build is publicly trusted and final trusted-signature acceptance stays blocked.

Unsigned development builds are the working mode. Windows, including Smart App Control on the
owner's PC, may block them, and that block is never bypassed. Release mode stays in place and
refuses to run without a certificate. It can be used only if this decision changes.

### What Smart App Control needs

[Microsoft's guidance](https://learn.microsoft.com/en-us/windows/apps/develop/smart-app-control/code-signing-for-smart-app-control)
says it only considers certificates from trusted providers, and that it accepts
both RSA and ECC. A self-signed certificate is never presented as publicly trusted:
the preflight refuses one. A valid signature does not prove that Smart App Control
or SmartScreen will allow every execution, so the result must be observed.

### Certificate requirements, if the decision changes

**Nothing here is planned: the owner declined a paid certificate on 2026-11-02.** This section
is reference only. A release would need an **individual-validated (IV) code-signing
certificate** from a CA in the Microsoft Trusted Root Program. Do not put a private key, PFX,
password, PIN or token in chat, in a file in this repository, or in the signing configuration.

**Prerequisites for an individual developer in India, as far as checked on 2026-11-02:**

- [Microsoft Artifact Signing is not available](https://learn.microsoft.com/en-us/azure/artifact-signing/quickstart):
  individual developers must be in the United States or Canada.
- [SSL.com sells IV certificates](https://www.ssl.com/faqs/ssl-ov-validation-requirements/) and verifies identity,
  address and telephone number. Delivery is a FIPS 140-2 USB token or its eSigner cloud service.
- [Certum sells Open Source Code Signing](https://shop.certum.eu/open-source-code-signing.html)
  to natural persons, with a SimplySign cloud key. Certum adds "Open Source Developer" to the
  certificate name. ALFRED's licensing must meet that product's terms, so ask Certum first.
- EV is not a requirement. This pipeline does not need it.
- Before paying, ask the CA in writing: is an applicant resident in India accepted, which
  Indian identity documents are accepted, and can it be used with Windows SignTool on this PC?
  **Those three answers were not confirmed by this research.** Prices are not recorded here.

**Rules that shape the choice:**

- The private key must live in hardware (FIPS 140-2 Level 2 or Common Criteria EAL 4+). A
  downloadable PFX is not how a public CA issues these, so this pipeline has no PFX mode.
- Since [1 March 2026, a certificate lasts at most 460 days](https://knowledge.digicert.com/alerts/code-signing-certificates-459-day-validity).
  Plan a renewal about once a year.

**Provide these non-secret values in your local configuration. None is a secret, but none is needed in chat:**

| Value | Where it comes from |
|---|---|
| `publisher_subject` | The certificate's exact subject, from `certutil -store -user My` or the certificate's Details tab |
| `certificate_sha1` | The certificate's thumbprint |
| `timestamp_url` | The RFC 3161 URL in **your CA's** documentation. None is built in |
| `signtool` | Absolute path of `signtool.exe` |

**Publisher name decision for the owner.** `AppPublisher` in `packaging/ALFRED.iss` is "Life on
our Trails", but an IV certificate carries your legal name. Windows prompts will show the
certificate's name. Keep one stable identity, and decide whether `AppPublisher` should change to match.

### Install SignTool

SignTool comes with the [Windows SDK](https://learn.microsoft.com/en-us/windows/win32/seccrypto/signtool).
Install only its "Windows SDK Signing Tools for Desktop Apps" feature. It is typically at
`C:\Program Files (x86)\Windows Kits\10\bin\<version>\x64\signtool.exe`. The preflight refuses a
SignTool that is not validly signed by Microsoft. Take it from Microsoft and not from third-party
repackaged copies. SignTool applies a signature but gives no certificate or trust, so it does not change `BLOCKED_CERTIFICATE`.

**Tested with real SignTool on 2026-11-02.** Version 10.0.28000 x64 came from Microsoft's Visual Studio
channel (one MSI and three cabs, 5 MB, hash-checked and Microsoft-signed), and was unpacked with
`msiexec /a` into a temporary folder without being installed. With a throwaway untrusted certificate
and synthetic files, these results were observed:

| Case | Observed |
|---|---|
| Sign with `/fd SHA256 /tr /td SHA256` and DigiCert's public timestamp service | Signed and timestamped. Refused only because the test root is untrusted |
| Trusted vendor files (`ISCC.exe`, `python312.dll`) through `signtool verify /pa /v /tw` | Parsed cleanly, with SHA-256 digest and timestamp |
| Self-signed certificate at preflight | Refused: self-signed, `UntrustedRoot`, root not Microsoft-distributed |
| Unreachable timestamp service | Signing failed, and the file stayed unsigned |
| Wrong thumbprint | Signing failed, and the file stayed unsigned |
| Changed byte after signing | `HashMismatch`, and verify failed |
| Unsigned file | Verify failed |
| Inno compile using the real callback | Stopped at the first signature, with no Setup and no signing record |

Not covered: a signature that chains to a trusted root through this pipeline, which needs a real
certificate, and the `/dlib` remote provider. No trusted file without a timestamp was available, so
that case was checked through Windows' signature fields and recorded text only.

To repeat this, set `ALFRED_SIGNING_E2E=1` and `ALFRED_SIGNTOOL=<path>`, and optionally
`ALFRED_TEST_TIMESTAMP_URL=<url>`, then run `python -m unittest tests.test_windows_signing`.

### Signing configuration

Keep this file **outside the repository**. Anything else in it, such as a password field, is refused.

```json
{
  "schema": 1,
  "provider": "certificate_store",
  "publisher_subject": "CN=Exact Name, O=Exact Name, L=City, S=State, C=IN",
  "certificate_sha1": "40 HEX CHARACTERS",
  "machine_store": false,
  "timestamp_url": "URL FROM YOUR CA'S DOCUMENTATION",
  "signtool": "C:\\Program Files (x86)\\Windows Kits\\10\\bin\\VERSION\\x64\\signtool.exe"
}
```

| Key location | Provider | Note |
|---|---|---|
| USB token or HSM whose certificate appears in the Windows store | `certificate_store` | The token's own software handles the PIN |
| CA cloud key that appears in the Windows store through its client (for example SimplySign) | `certificate_store` | Same command |
| Remote service with a SignTool digest library | `remote_dlib`, with `dlib` and `dmdf` paths | `certificate_sha1` is optional because some services rotate certificates. The publisher still must match |

Commands use `signtool sign /fd SHA256 /tr <url> /td SHA256 /d ALFRED /sha1 <thumbprint>`, or
`/dlib` and `/dmdf` for a remote library. A failed timestamp fails the build, after three attempts.

Signing is refused in CI (`CI` or `GITHUB_ACTIONS` set). Production credentials stay off ordinary CI and development machines.

### Build

Unsigned, for isolated synthetic testing:

```powershell
.\.venv\Scripts\python.exe scripts/package_windows_release.py --bundle artifacts/releases/next-build/ALFRED --output artifacts/releases/next-build/distributables --iscc F:/ALFRED-tools/InnoSetup/ISCC.exe --signing-mode development
```

Signed. This needs the owner's explicit decision for that exact commit, because signing changes the bundle in place:

```powershell
.\.venv\Scripts\python.exe scripts/package_windows_release.py --bundle artifacts/releases/next-build/ALFRED --output artifacts/releases/next-build/distributables --iscc F:/ALFRED-tools/InnoSetup/ISCC.exe --signing-mode release --signing-config D:\private\alfred-signing.json --authorize-production-signing (git rev-parse HEAD) --approve-unsigned-third-party
```

The order is: check configuration, SignTool and certificate; refuse the whole plan if any file is
unacceptable; sign the bundle; let Inno embed it; sign the kit's PowerShell scripts; verify everything; then write the manifests.

Hardware tokens may ask for a PIN on each signature. A release signs hundreds of files, so
enable the token's single-logon option for the signing session if the CA allows it.

### What gets signed

The roles come from `python scripts/windows_signing.py inventory --bundle <bundle>`, which changes
nothing. Files are classified by content, so a renamed PE is still found.

| Role | Files | Treatment |
|---|---|---|
| `alfred_owned` | `ALFRED.exe`, `ALFRED Launcher.exe` | Signed before embedding. Inno's `signcheck` refuses unsigned copies. Any other signature blocks |
| `vendor_preserved` | Third-party PE with a valid embedded vendor signature | Never re-signed. Hash must not change |
| `third_party_signed_as_distributor` | Third-party PE with no signature | Blocks unless `--approve-unsigned-third-party` is given. Original hash is kept in the manifest |
| Blocked | Corrupt, expired or untrusted vendor signature; PE-named non-PE file; unsupported format such as `.msi` or `.jar` | The build stops. Re-signing never hides a bad vendor signature |
| `recorded_unsignable` | `.cmd`, `.bat` | Cannot carry Authenticode. Recorded with a hash, and covered only by the clean-PC observation |
| Generated by Inno | Setup, `unins000.exe`, temporary self-copies | Signed by Inno during compile, using `SignTool=alfredsign` and `SignedUninstaller=yes` |
| Inno's helper | `_isetup/_setup64.tmp`, extracted to temp | **Unsigned, and SignTool does not reach it.** Listed in the manifest's `acceptance_blockers` |
| Never candidates | Python source, databases, model files, other data | Never signed or changed |

The portable ZIP cannot carry Authenticode. Its PE contents are signed, its hash is recorded, and
extracted `.cmd` files may be treated differently by Windows than installed ones.

**Inventory of one real frozen bundle (master `96d4637`, read-only, 2026-11-02):** 2 owned, 47
vendor-signed (Python Software Foundation, Microsoft, Intel, Eclipse), 414 unsigned third-party
(`.pyd`, DLLs and `torch/bin/protoc.exe`), 2 `.cmd`, 0 blockers.

**Those 414 files are the main release decision.** Windows App Control policies evaluate loaded
DLLs as well as executables, so leaving them unsigned is expected to fail on a protected PC, though
this has not been observed for this bundle. Signing them states that you distribute them. It adds a
signature and does not change their code.

Timestamping is what keeps a signature valid after the certificate's normal expiry, subject to trust and
revocation rules. Windows then reports it `Valid`. An expired signature with no timestamp reports `NotTimeValid`, and the pipeline rejects it.

### Verify

`signing-manifest.json` records each file's SHA-256, name, role, publisher, thumbprint, status,
timestamp and result, with no secrets. A release build writes it only after everything verifies.

```powershell
python scripts/windows_signing.py verify-release --manifest <output>/signing-manifest.json --bundle <bundle> --signtool <signtool.exe>
python scripts/windows_signing.py verify-installed --manifest <output>/signing-manifest.json --install-dir <installed folder>
.\.venv\Scripts\python.exe scripts/verify_windows_installer.py --installer <output>/ALFRED-Setup.exe --report <new report path> --signing-manifest <output>/signing-manifest.json
signtool verify /pa /v <file>
```

```powershell
Get-AuthenticodeSignature <file> | Format-List Status, SignatureType, SignerCertificate, TimeStamperCertificate
```

Rejected: missing, corrupt or unexpected signatures; a wrong publisher or thumbprint; no timestamp; a non-SHA-256 file digest; any changed byte; any unlisted executable.

### Smart App Control test

Never turn Smart App Control off on the owner's PC, and do not run this there. The script refuses that PC by its fingerprint.

1. Prepare a clean Windows 11 PC or VM with Smart App Control **On**. Microsoft documents that
   switching its mode is one-way unless the current mode is Evaluation, so plan for a fresh install or reset.
2. Copy the signed release folder there, then run these from it:

```powershell
.\verify_smart_app_control.ps1 -Phase Install -Installer .\ALFRED-Setup.exe
```

3. Restart Windows, then run:

```powershell
.\verify_smart_app_control.ps1 -Phase AfterRestart
```

```powershell
.\verify_smart_app_control.ps1 -Phase Uninstall
```

Each phase writes `<phase>-observed.json`: Setup launch, temporary code and its signatures, install, ALFRED launch, the
native background processes, restart, uninstaller launch and completion, plus [CodeIntegrity events
3076, 3077](https://learn.microsoft.com/en-us/windows/apps/develop/smart-app-control/test-your-app-with-smart-app-control), 3033 and 3034.
Run `-Phase Install -Interactive` on one pass to observe the wizard, and save screenshots of any prompt in the evidence folder.
The JSON records what happened. It is not a pass for anything it did not observe.

**Status: `NOT_OBSERVED`.** This test needs a signed release, so it cannot run while the certificate is declined.

**Evidence from Inno Setup 6.7.3 on 2026-11-02, using a synthetic Setup and a throwaway untrusted
certificate on this PC, with no ALFRED code or data.** The compiler asked to sign `uninst.e32.tmp`, then the finished Setup. At
run time `is-*.tmp/Probe-Setup.tmp` and the installed `unins000.exe` carried that certificate's
signature. `_isetup/_setup64.tmp` (6,144 bytes) did not. The log gave no sign it was executed.
Windows ran this untrusted Setup here and logged no CodeIntegrity event, so that run says
nothing about what Smart App Control will do with a real release.

#### Common errors

| Symptom | Likely meaning | Do |
|---|---|---|
| `WinError 4551`, or "An Application Control policy has blocked this file" | Code Integrity blocked an unsigned, untrusted or low-reputation file | Read events 3077. Fix the file named there. Never disable the protection |
| Identical unsigned file sometimes runs, sometimes not | Seen on this PC; a varying cloud reputation answer is a possible cause, not a confirmed one | Do not treat one success as proof. Sign the file |
| Event 3077 names a `.pyd` or `.dll` | Third-party binary was left unsigned | Rebuild with the approved distributor signing |
| Event 3077 names `is-*.tmp` or `_iu*.tmp` | Inno's temporary copy was not trusted | Confirm `SignedUninstaller=yes` and the certificate |
| `NotTimeValid` | Expired with no timestamp | Re-sign with a working timestamp URL |
| `HashMismatch` | Bytes changed after signing | Treat as tampering. Rebuild |
| `UnknownError`, or chain failure | Root is not trusted on this PC | Check the CA's chain. Do not add a root by hand to get past it |
| SmartScreen "unknown publisher" warning on a signed file | New certificates can have little reputation | Observe and record. Reputation grows with use, and signing does not guarantee it |

### Renewal and rotation

Renew before expiry, ideally keeping the same subject so the publisher stays stable. Then update
`certificate_sha1` and rebuild. Files signed and timestamped earlier stay valid. A changed subject
is a publisher change: tell users and update `publisher_subject` deliberately. If a key is
compromised, ask the CA to revoke it, build again with a new certificate, and withdraw affected releases.

### Release and rollback

Signing does not authorize publication, deployment or a merge. Signed release builds need the owner's
authorization per commit. Keep the prior release and its manifest. To roll back, reinstall the prior
signed Setup. Saved data lives in `%LOCALAPPDATA%\ALFRED` and is not touched by signing, which adds
no data migration, key rotation or backup deletion. Signing and timestamping are the only network
steps, carrying file hashes and not private data. The installed application stays local-first and offline-capable.

Large installers: Inno's documentation recommends disk spanning for large signed Setup files because Windows
verification at launch can be slow. It would change delivery from one file to several, so it is not
enabled. Reconsider it if the clean-PC run shows a long delay at launch.

## Local hosting

_Moved from `docs/LOCAL_HOSTING.md` on 2026-12-03._

**Selected runtime — 2026-10-15:** Local Windows-native remains the deployed path; Compose is optional. Keep loopback/private LAN and do not add public cloud hosting from these guides. Current service health was not observed during audit. Real provider settings remain disabled; see [configuration](NATIVE_WINDOWS.md#configuration).

For the selected native Windows setup, use [Native Windows](NATIVE_WINDOWS.md):
Waitress, Huey and SQLite start together from a double-click launcher or the
standalone installer. The rest of this document describes the optional Docker
Compose alternative.

ALFRED runs on the local host or a trusted LAN. The Docker Compose stack runs
Django, PostgreSQL, Redis, a Celery worker, and the beat scheduler, with persistent
volumes for application data and files.

### First run

Install/start Docker Desktop and confirm `docker compose version` works in
PowerShell. From the repository root, create the local environment file if it
does not already exist:

```powershell
if (-not (Test-Path config\local.env)) {
    Copy-Item config\local.env.example config\local.env
}
```

The image runs as the non-root user `alfred` (UID 10001). A volume created by an
older image is owned by root, so run this once after rebuilding:

```powershell
docker compose --env-file config/local.env -f docker-compose.local.yml run --rm --no-deps --user root --entrypoint chown web -R 10001:10001 /app/media /app/artifacts /app/staticfiles /app/ml_models
```

Edit `config/local.env` before using real data:

- Replace `DJANGO_SECRET_KEY` and `DB_PASSWORD` with long random values.
- Keep `DB_NAME` and `DB_USER` consistent with the database you create.
- Set `ALFRED_DELETE_SOURCE_UPLOADS_AFTER_EXTRACTION` to match your retention
  choice; `true` deletes raw uploaded PDFs/images after extraction.
- Set `ALFRED_TIME_ZONE` (for example `Asia/Kolkata`). Containers cannot read the
  Windows zone, so without it they log a warning and use the Asia/Kolkata fallback.
- For LAN access, add `ALFRED_BIND_ADDRESS=<host-LAN-IP>`, add that IP to
  `ALLOWED_HOSTS`, and add `http://<host-LAN-IP>:8000` to
  `CSRF_TRUSTED_ORIGINS` and `CORS_ALLOWED_ORIGINS`. Allow inbound traffic only
  from trusted devices on the Windows Firewall private-network profile.

The default binding is `127.0.0.1:8000`, so another device cannot reach it until
the LAN binding is configured. `ALFRED_WEB_PORT` can override the host port; use
that port in the trusted origins and browser URLs too. The optional
`ALFRED_WEB_WORKERS`, `ALFRED_WEB_TIMEOUT`, and `ALFRED_WORKER_CONCURRENCY`
settings control web workers, request timeout, and worker concurrency.

Always pass `--env-file config/local.env`: Compose needs it for database and
port interpolation as well as the environment loaded inside app containers.
Avoid printing `docker compose config` without `--quiet`; the expanded output
can contain secrets.

```powershell
docker compose --env-file config/local.env -f docker-compose.local.yml config --quiet
docker compose --env-file config/local.env -f docker-compose.local.yml up --build -d
docker compose --env-file config/local.env -f docker-compose.local.yml exec web python manage.py createsuperuser
```

Open `http://localhost:8000/` with the default binding, or
`http://<host-LAN-IP>:8000/` with a LAN binding. PostgreSQL's initialization
variables apply only when its volume is first created; editing `DB_PASSWORD`
later does not change the password already stored by PostgreSQL.

### Day-to-day commands

Start or stop services while keeping their volumes:

```powershell
docker compose --env-file config/local.env -f docker-compose.local.yml up -d
docker compose --env-file config/local.env -f docker-compose.local.yml down
```

Inspect services and logs:

```powershell
docker compose --env-file config/local.env -f docker-compose.local.yml ps
docker compose --env-file config/local.env -f docker-compose.local.yml logs -f web worker beat
```

After updating code, rebuild/recreate the services with `up --build -d`. The web
startup applies database migrations and collects static files; worker and beat
wait for web health. Preserve a backup before changes that require migrations.

Run application and migration checks:

```powershell
docker compose --env-file config/local.env -f docker-compose.local.yml exec web python manage.py check
docker compose --env-file config/local.env -f docker-compose.local.yml exec web python manage.py migrate --check
docker compose --env-file config/local.env -f docker-compose.local.yml exec web python manage.py makemigrations --check --dry-run
```

### Repeatable runtime verification

Using the host's Python 3.12+ environment, run:

```powershell
.\.venv\Scripts\python.exe scripts/local_stack_ops.py verify
```

This checks Docker access, Compose configuration, all five service health
statuses, applied migrations, Django checks, HTTP liveness, Redis, and worker
response. It writes `artifacts/ops/local_stack_verification.json` on the host
and exits with status 1 if validation fails. The command does not start or stop
services or apply migrations. A missing Docker CLI, daemon, or environment file
is recorded as a blocker. So are the example `DJANGO_SECRET_KEY` or
`DB_PASSWORD`, a wildcard `ALLOWED_HOSTS`, and an `ALFRED_BIND_ADDRESS` that is
not a loopback or private LAN address, such as `0.0.0.0`. The web service itself
refuses to start with the example `DJANGO_SECRET_KEY`.

An accepted result confirms the checks at that moment. Complete these separate
operational checks before claiming recovery and sustained operation:

1. Run a backup and its isolated restore check as described in
   [Backup and restore](BACKUP_AND_RESTORE.md).
2. In an agreed maintenance window, restart the host, start Docker Desktop if
   needed, and rerun verification. Confirm accounts and retained files persist.
   Docker restart policies take effect once the Docker engine is running.
3. Request the configured URL from a second trusted LAN device if LAN access is
   required.
4. Observe the relevant scheduled job outcomes over their actual schedule;
   worker ping and a running beat process alone do not prove jobs completed.

The optional application dependency probe writes inside the artifacts volume:

```powershell
docker compose --env-file config/local.env -f docker-compose.local.yml exec web python scripts/run_production_readiness_probe.py
```

Do not use `--require-ready` for normal LAN hosting unless you intentionally
configured its HTTPS controls. The strict probe expects HTTPS redirect, secure
cookies, and HSTS.

#### Isolated synthetic cache benchmark

To exercise larger dashboard histories without using configured application
data or Redis:

```powershell
.\.venv\Scripts\python.exe scripts/benchmark_local_cache.py
```

The script creates a temporary SQLite database, a private local-memory cache,
and 3,000 synthetic expense rows plus dashboard fixtures. It disables startup
training and network access, runs ten sequential requests per endpoint plus
internal cache checks, then removes temporary storage. The report at
`artifacts/cache/isolated_synthetic_benchmark.json` records behavior for all 21
cache namespaces and endpoint latency. This measures a single synthetic user
through Django's test client; Redis, simultaneous users, actual external data,
and trained-model performance still require separate evidence.

### Persistence and backups

Compose declares these logical volume names:

- `alfred_local_postgres`
- `alfred_local_redis`
- `alfred_local_media`
- `alfred_local_artifacts`
- `alfred_local_staticfiles`
- `alfred_local_models`

Docker prefixes the actual names with the Compose project name (`alfred-local`
by default). Host folders with similar names are separate from these volumes.
Do not use `down -v` unless you intend to delete this data.

Use the paired PostgreSQL and file backup helper, followed by the isolated
restore check in [Backup and restore](BACKUP_AND_RESTORE.md). A database-only
dump omits retained media, trained models, and runtime artifacts.

### What Compose does not include

Local AI and private memory work only in the native Windows runtime. ALFRED calls
Ollama at the fixed address `127.0.0.1:11434`, which inside a container is the
container itself, and the private memory vault needs Windows user-bound key
protection. Use the native runtime when you need them.

### Local access and secrets

- Keep `config/local.env` untracked and protect the host's user account.
- Keep port `8000` off the public internet and restrict LAN access to trusted
  devices.
- Give family members separate ALFRED accounts.
- Keep a protected backup on a separate disk, including separately stored
  runtime configuration needed for recovery.

### Optional native development mode

For development without Docker:

```powershell
.\.venv\Scripts\python.exe manage.py migrate
.\.venv\Scripts\python.exe manage.py createsuperuser
.\.venv\Scripts\python.exe manage.py runserver
```

This uses native settings and may use SQLite and local-memory cache depending
on your local configuration. Worker and beat processes need to be run
separately if required. Native data has its own recovery procedure in
[Backup and restore](BACKUP_AND_RESTORE.md).

## Configuration

_Moved from `docs/CONFIGURATION.md` on 2026-12-03._

**Current native configuration — 2026-10-15:** Preserve operator files/keys; this audit did not load or overwrite their values. The selected live data directory is F:/ALFRED/restored-runtime, with explicit db.sqlite3 there. Do not initialize a new checkout database when resuming. ALFRED_MEMORY_OPENAI_AUTHORIZED and ALFRED_MEMORY_CLOUD_AUTHORIZED remain false, and no real sync provider is selected. Config/native.env/local.env must be untracked and owner-protected; current broad read grants are an audit finding requiring separately approved maintenance. See [provider activation boundaries](INTEGRATIONS.md#alfred-external-integration-register).

ALFRED now supports a config-backed UI copy layer so the shared brand, auth, error-page, expense, and ML-runtime guidance text does not need to stay hardcoded in templates.

### Files

Post-audit Windows development checks private SQLite/config/cache permissions
before use and protects retained/temporary uploads before writing data. A fresh
source installation should select an empty private data directory and explicit
SQLite path outside the code checkout. Use `ALFRED_DATA_DIR` for local config/key
selection and `DATABASE_URL=sqlite:///...` for the matching absolute database path;
`ALFRED_MEDIA_ROOT` selects a separate private source/debug upload directory
(native continues to use its selected data directory's media subdirectory).
verify the selected path before any initialization. Existing native data, keys or
operator edits must be preserved, not moved or replaced by these examples.
Broad existing file/directory ACLs fail safely and need the separately authorized
[permission repair](NATIVE_WINDOWS.md#private-storage-permission-repair). No startup
silently repairs production. No new migration is introduced by this protection.

- `config/alfred_ui.example.json`
  Tracked example config committed to the repo.
- `config/alfred_ui.json`
  Optional local override file. This file is ignored by git.

### Load order

1. `config/alfred_ui.json`
2. `config/alfred_ui.example.json`
3. Built-in defaults in `alfred_ai/services/ui_config.py`

If the local file is missing, ALFRED falls back to the example file. If both files are missing or invalid, ALFRED falls back to the built-in defaults in code so the app still renders.

### Suggested workflow

1. Copy `config/alfred_ui.example.json` to `config/alfred_ui.json`
2. Adjust brand or copy text locally
3. Keep secrets and machine-specific wording out of the tracked example file

### Why this exists

- Keeps shared UI copy in one place
- Reduces repeated hardcoded strings across templates and JavaScript
- Lets developers customize local branding or wording without editing templates directly

### ML runtime note

The ML runtime banner explains both startup approval and scikit-learn availability. ALFRED prefers scikit-learn for tabular model training when Windows allows it, but it still falls back to the in-repo deterministic models if scikit-learn DLLs are blocked.

## Docker setup status

_Moved from `docs/DOCKER_SETUP_STATUS.md` on 2026-12-03._

**Scope — 2026-10-15:** Docker remains an optional runtime profile. Native M15 source is deployed at 3932f391; Docker presence/configuration is not proof that the current private database uses PostgreSQL or that a fresh full-cycle Docker gate passed. This audit performed no Docker/service operations. [Current architecture](ARCHITECTURE.md).

Checked 17 September 2026 after the host restarted.

Docker is optional for ALFRED. The [native Windows application](NATIVE_WINDOWS.md)
runs Django with Waitress, Huey and SQLite without Docker or WSL. The Compose configuration provides a
separate PostgreSQL, Redis, web, Celery worker and beat runtime. Those services
still require operational verification.

Completed during the requested Docker setup:

- Installed Docker Desktop 4.91.0 for the current Windows user.
- Verified the installer against the published SHA-256 checksum and its valid
  Docker publisher signature.
- Confirmed Docker CLI 29.8.0 and Compose 5.5.1 are available.
- Passed `docker compose --env-file config/local.env -f docker-compose.local.yml config --quiet`.
- Installed WSL 2.7.14.0. The elevated feature-setup script did not leave a
  completion report before the host restarted, so full Windows feature
  readiness has not been independently accepted.

Windows still reports `VirtualizationFirmwareEnabled: false` and
`HypervisorPresent: false` on this AMD Ryzen/Gigabyte B550 AORUS PRO AC host.
The Linux engine, ALFRED containers and PostgreSQL recovery checks have not
passed. Evidence: `artifacts/ops/docker_desktop_setup.json`.

If continuing with Docker, enable **SVM Mode** in the BIOS. Gigabyte's B550/A520
guide places it under **Advanced Mode → Tweaker → Advanced CPU Settings**;
menu names can vary by BIOS revision. Enter BIOS with Delete during startup,
enable SVM, and save with F10. Then open Docker Desktop and verify that the
Linux engine starts before starting ALFRED's Compose stack.

Sources: [Docker Windows requirements](https://docs.docker.com/desktop/setup/install/windows-install/)
and [Gigabyte B550/A520 BIOS guide](https://www.gigabyte.com/FileUpload/Global/WebPage/954/images/B550_A520%20BIOS_e_Web.pdf).

The native application was restarted and its readiness and login routes
returned HTTP 200 at `http://127.0.0.1:8000/`. Starting the Compose web service
on port 8000 would conflict with that native server; choose a separate local
port or stop the native server when switching runtimes. Their databases are
separate, and starting Compose does not migrate the existing SQLite data.

## Repository map and cleanup

_Moved from `docs/REPOSITORY.md` on 2026-12-03._

**Current repository state — 2026-10-15:** Deployed/GitHub master is 3932f391. Isolated audit documentation and unfinished M20 work must not be confused with production source. Protected operator edits in main are preserved; no audit push or live source update is authorized. Use [master matrix](PROJECT_STATUS.md) and [roadmap](PROJECT_STATUS.md); the earlier cleanup below is historical and does not prove all experimental code is safe.

| Location | Purpose |
| --- | --- |
| `alfred_native.py`, `alfred_launcher.py`, `alfred_tray.py` | Windows server, launcher and notification icon |
| `alfred_ai/`, `apps/` | Runtime configuration and application features |
| `templates/`, `static/` | Browser interface and bundled assets |
| `tests/` | Automated regression coverage |
| `scripts/` | Operational, verification and release tools |
| `packaging/` | Installer, bundle specification and project identity |
| `docs/index.html`, `docs/guide/` | Product website and offline installation guide |
| `docs/*.md`, `docs/releases/` | Technical guides, historical evidence and release notes |
| `config/` | Examples and ignored local configuration |
| `dist/`, `release/`, `build/`, `artifacts/` | Ignored generated packages, installers and verification evidence |
| `db.sqlite3`, `media/`, private model/configuration files | Ignored user data; retain when updating or cleaning |

### 28 September cleanup

Removed ten empty, unreferenced placeholder modules: the old cron and external
update script, six training scripts, and two preprocessing files. Removed the
obsolete `scripts/training_scripts/train_salary_model.py`, which imported
nonexistent exports and depended on an absent CSV. The maintained salary trainer
remains in `apps/ml_engine/training/train_salary.py`, used by the orchestrator.

Required `__init__.py` files, active training paths, database migrations, useful
test evidence and historical verification reports remain. History is available
in Git. This cleanup does not assert that every unused branch in the application
has been proven unreachable.

## Website and search visibility

_Moved from `docs/WEBSITE.md` on 2026-12-03._

**Scope — 2026-10-15:** GitHub master is source-synchronized at 3932f391. GitHub Pages publishes documentation only; a successful Pages deployment does not prove backend/browser/native CI or a cloud-hosted ALFRED runtime. Search Console ownership/indexing and actual current search visibility remain unverified. Product capability/acceptance claims should follow the [matrix](PROJECT_STATUS.md), without model-accuracy or live-provider claims.

Product website: https://sourabh48.github.io/alfred_ai/

Installation guide: https://sourabh48.github.io/alfred_ai/guide/

GitHub renders `README.md` at the repository URL. It does not execute HTML there.
The public website uses GitHub Pages with `master` and `/docs` as its source;
`.nojekyll` serves the authored HTML directly. This publishes documentation only.
The application and all user data continue to run locally or on the chosen LAN.
The packaged `guide/index.html` also works offline.

Both HTML pages have descriptive titles, descriptions, canonical HTTPS URLs,
indexable robots metadata, semantic headings, image descriptions and social
sharing metadata. The homepage includes factual SoftwareApplication JSON-LD;
no ratings or reviews are fabricated. `sitemap.xml` lists the two public pages.

Google does not guarantee discovery, indexing, rankings or rich results. The
site can be submitted as a URL-prefix property in Google Search Console:

1. Add `https://sourabh48.github.io/alfred_ai/` to your own Search Console account.
2. Obtain Google's verification HTML file or meta tag and add it to `docs`.
3. Push the change, complete verification and submit `sitemap.xml`.
4. Inspect the homepage and guide URLs and request indexing if needed.

No Search Console ownership token is configured yet. A project-level
`/alfred_ai/robots.txt` would not control the host: crawlers look at the domain's
root `/robots.txt`. The HTML metadata and sitemap provide the relevant signals.

References: [GitHub Pages publishing sources](https://docs.github.com/en/pages/getting-started-with-github-pages/configuring-a-publishing-source-for-your-github-pages-site),
[Google sitemap guidance](https://developers.google.com/search/docs/crawling-indexing/sitemaps/build-sitemap),
[Google software application markup](https://developers.google.com/search/docs/appearance/structured-data/software-app).
