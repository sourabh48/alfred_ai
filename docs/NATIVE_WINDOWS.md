# ALFRED on Windows

ALFRED's Windows app runs **Waitress + Huey + SQLite** on your PC. Docker, WSL, Redis and Celery are not needed.
The interface opens in your browser; hidden processes handle web requests and background jobs.

Contents: [install](#install-and-use-alfred---finance-assistant) · [start and stop](#start-and-stop) ·
[data](#data-and-secrets) · [background jobs](#background-processing) · [local AI](#local-ai-prerequisites) ·
[backup](#backup-and-restore) · [source setup](#windows-source-application-setup) ·
[package](#standalone-windows-package) · [code signing](#windows-code-signing) ·
[Docker profile](#local-hosting) · [configuration](#configuration) · [repository map](#repository-map) ·
[website](#website-and-search-visibility)

## Install and use Alfred - Finance Assistant

**[Open this guide as a website](https://sourabh48.github.io/alfred_ai/guide/)** · A product of Life on our Trails

The Windows x64 app includes Python and every library. The pictures are illustrations, not screenshots.

### 1. Download

![Download ALFRED-Setup.exe from the GitHub release](guide/images/01-download.svg)

Download **[ALFRED-Setup.exe](https://github.com/sourabh48/alfred_ai/releases/download/v1.1.0-preview.1/ALFRED-Setup.exe)**,
or the [portable ZIP](https://github.com/sourabh48/alfred_ai/releases/download/v1.1.0-preview.1/ALFRED-Windows-x64.zip)
and extract it completely. [Checksums](https://github.com/sourabh48/alfred_ai/releases/download/v1.1.0-preview.1/SHA256SUMS.txt)
are on the release page. This published preview is older than the current source and is not digitally signed.
**Use it only for a first try.** Do not install it over a newer ALFRED, and do not open data with it that a newer ALFRED
has used: the preview does not check for that.

### 2. Install

![Follow ALFRED Setup to install the application and shortcuts](guide/images/02-install.svg)

Run the installer. It installs for your Windows account only; no administrator access is needed. It adds desktop
and Start menu shortcuts and an uninstaller.

### 3. Launch

![Open the launcher and wait for your browser to open](guide/images/03-launch.svg)

Open **ALFRED** from the desktop or Start menu. For the portable copy, run **ALFRED Launcher.exe** and keep
`_internal` and both executables together. The launcher shows progress, then opens your browser at
`http://127.0.0.1:8000/` (or the next free port). Sign in with Google, GitHub or Microsoft.

### 4. Use the tray icon

![Find the ALFRED A icon in the Windows tray and right-click for its menu](guide/images/04-tray.svg)

The **A icon** stays in the notification area while ALFRED runs. If Windows hides it, open the **↑ arrow** near
the clock.

| Tray action | What it does |
| --- | --- |
| **Open ALFRED**, or click the icon | Opens the right browser address |
| **Installation guide** | Opens the bundled guide offline |
| **Open data folder** | Opens this copy's data folder |
| **Stop ALFRED** | Finishes active work and shuts down; the icon then disappears |

Closing the browser leaves background jobs running.

### Update, uninstall and keep your data

- Data lives in `%LOCALAPPDATA%\ALFRED`, apart from the program files. Updating, replacing the portable folder
  or uninstalling keeps it. A release never imports data from a source checkout.
- Back up before moving data or updating; see [Backup and restore](BACKUP_AND_RESTORE.md).
- To update, run a newer installer. For a portable copy, stop ALFRED and replace its program folder.
- To uninstall, use **Uninstall ALFRED** in the Start menu, Windows Settings > Apps, or **Uninstall ALFRED.cmd**.
  Update and uninstall change nothing while ALFRED still runs from that folder, whichever data folder it uses: stop it from
  its tray icon and try again. After an update that was cut off, run the same installer again. Uninstall removes the startup entry
  only if that entry points to this installation.

## Start and stop

From a source checkout, double-click **Start ALFRED.cmd** (or the `ALFRED.lnk` shortcut) and **Stop ALFRED.cmd**.
First startup can take a minute while migrations run and static files are prepared. Starting ALFRED again opens the
running instance. `Start ALFRED.cmd` prefers an existing `dist` build; after changing source, use the Python
commands below to run the current code.

```powershell
.\.venv\Scripts\python.exe alfred_native.py status
.\.venv\Scripts\python.exe alfred_native.py start --no-browser
.\.venv\Scripts\python.exe alfred_native.py stop
# A packaged executable using another data folder:
.\dist\ALFRED\ALFRED.exe start --data-dir <data folder>
```

The launcher answers this PC only unless home-network access is turned on (below).

### Automatic startup after Windows sign-in

The simplest way is **Settings > Start with Windows** in ALFRED. It switches the current user's `ALFRED` Run entry
on or off and chooses whether ALFRED opens the browser or starts quietly in the tray. It reads the entry back
through WMI, so the status shown is what Windows will run, including a switch-off in Windows Startup apps. The
browser choice is stored as `ALFRED_START_OPENS_BROWSER` in `config\local.env`.

From a checkout you can also double-click **Enable ALFRED startup.cmd**, or run:

```powershell
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\scripts\set_windows_autostart.ps1 -Action Enable
```

- It starts the packaged executable quietly, or the checkout's `.venv\Scripts\pythonw.exe` when there is no
  `dist\ALFRED`. For another data folder add `-DataDirectory <folder>`; for another installation pass
  `-Executable` too.
- `-Action Status` shows the entry and `-Action Disable` removes it. Neither stops ALFRED.
- It runs after Windows sign-in; it is not a service. Check ALFRED after your next real sign-in.

### Use ALFRED from your phone or another PC on home Wi-Fi

Off by default; ALFRED then answers only this PC. To open it from other devices on your home network, add
`ALFRED_LAN_ACCESS=true` to `config\local.env` in the data folder and restart ALFRED. It prints (and records in
`artifacts\native\runtime.json`) addresses such as `http://192.168.1.20:8000/`.

- When Windows asks whether to let `pythonw.exe` (or `ALFRED.exe`) communicate, allow **Private networks** only.
- ALFRED refuses any device outside the home ranges 10.x, 172.16-31.x, 192.168.x and fd00::/8, and accepts only
  this PC's own addresses and name.
- A phone on the home Wi-Fi opens the sign-in link that ALFRED shows on the PC as a QR code. Both screens show the same
  code and you approve the phone on the signed-in PC. There are no passwords. Google, GitHub and Microsoft sign-in
  work only at this PC's `127.0.0.1` address.
- The `http://` address is plain HTTP. Use it only on a Wi-Fi network you trust. Another device stays signed in there for
  12 hours; over HTTPS (next point) it stays signed in.
- ALFRED also answers HTTPS on port 8443 (or the next free port), so other computers get a secure address for
  notifications. It makes its own root certificate, limited to home-network addresses and `.local` names, and a
  server certificate renewed automatically. Keys stay encrypted in `artifacts\local-tls`. Settings > Phone
  notifications has the certificate download, install steps and fingerprint.
- Phones away from home use ALFRED Link (Settings > Remote access), whose single address carries passkeys, push and
  the installed app.
- If the router gives this PC a new address, restart ALFRED.

## Data and secrets

All writable state stays in the selected data folder:

| Path | Content |
| --- | --- |
| `db.sqlite3` | Accounts and records |
| `media` | Private uploads |
| `ml_models` | Locally trained models |
| `config/native.env` | Generated local secret; keep it private and with your backups |
| `config/local.env` | Your settings and keys; never committed |
| `config/alfred_ui.json` | Optional UI overrides |
| `artifacts/native/jobs.sqlite3` | Background queue and results |
| `artifacts/native/cache/json-v1` | Shared local cache (JSON only) |
| `artifacts/native/server.log`, `worker.log` | Startup and background diagnostics |

- `--data-dir` wins over `ALFRED_DATA_DIR`. Otherwise a source run uses its checkout and the executable uses
  `%LOCALAPPDATA%\ALFRED`.
- When an existing database is first adopted, the previous Django signing key is kept as a fallback, so old
  encrypted email tokens stay readable.
- The installer holds code, libraries, OCR assets and static files only. It never contains your database,
  uploads, models, settings or secrets.

## Private storage permission repair

ALFRED refuses a data or configuration folder that grants access to anyone but its owner and SYSTEM. New folders
are created private before any key, database, queue, cache or backup is written. An existing installation with
broad permissions needs a separately approved repair; startup never changes permissions by itself.

In an installed ALFRED, copy the data into a folder that ALFRED made itself, as in
[Plain local copy](BACKUP_AND_RESTORE.md#plain-local-copy). The steps below need a source checkout.

Dry run first. It records the current permissions as a rollback plan; keep the plan private and outside the data
folder:

```powershell
& $python alfred_private_storage.py $dataDirectory --plan $retainedPermissionPlan
$planHash = (Get-FileHash -LiteralPath $retainedPermissionPlan -Algorithm SHA256).Hash.ToLowerInvariant()
```

After explicit approval, a verified backup and stopping ALFRED:

```powershell
& $python alfred_private_storage.py $dataDirectory --plan $retainedPermissionPlan --expected-sha256 $planHash --apply --authorization-reference $approvalReference --quiesced
```

- Every target and its original permissions must still match the plan.
- Only the Windows owner and SYSTEM keep access. No file contents, keys or records change.
- `--rollback` instead of `--apply` restores the plan after writers stop. It refuses if files changed. Restoring
  broad permissions brings the original privacy problem back.

## Background processing

The running supervisor owns the tray icon. It stays after the launcher and browser close. Headless checks can set
`ALFRED_NO_TRAY=1`; normal launches show it.

One Huey consumer runs two thread workers and a scheduler. The queue and the shared cache each use their own SQLite
file. Startup waits for a real queued probe to finish before opening the browser.

| Job | Schedule while running (UTC) |
| --- | --- |
| Scheduler heartbeat, trip reminders, private memory save | Every minute |
| Model engine check, resuming unfinished research, reading listed research sites | Every 2 minutes |
| Daily briefing pushes at each person's hour, debate of new investment suggestions | Every 5 minutes |
| Expired travel data cleanup, catch-up of missed daily jobs | Every 15 minutes |
| Low-confidence statement retry | Every 20 minutes, up to 3 documents |
| Google Calendar and Tasks sync, check of a newly trained chat model | Every 30 minutes |
| Task suggestions | Hourly at half past |
| Crypto value refresh | Every 4 hours |
| Verified evidence refresh | Every 6 hours, up to 75 records |
| Fund value refresh | Daily at 02:00 and 18:00 |
| Budget publication check | Daily at 01:45 |
| Evidence cleanup | Daily at 02:15 |
| Chat model training, only when it is set up | Daily at 02:30 |
| Expired private memory cleanup | Daily at 03:00 |
| Eligible model training | Daily at 03:00, subject to consent and data gates |
| Search quality check | Daily at 04:30, does its work once a week |
| Investment research suggestions | Daily at 13:00 |
| Encrypted off-PC backup, once it is set up | Daily at 20:15 |

- India is 5 hours 30 minutes ahead of UTC, so chat model training starts at 08:00 and the backup at 01:45 there.
- When the PC was off, a daily job with no success for 25 hours runs soon after ALFRED is open again. The fund and
  crypto value, evidence, Budget, cleanup, training, search quality, investment, task and backup jobs work this way.
- Shutdown waits for work in progress; queued jobs survive a restart.
- A job is claimed before it leaves the queue and acknowledged only after it finishes. After an abrupt stop,
  repeatable maintenance jobs are replayed up to three times. Interrupted imports, training and unknown jobs keep
  their payload for review instead of running twice. This is not exactly-once execution.
- Review and retry a kept job:

  ```powershell
  .\ALFRED.exe jobs
  .\ALFRED.exe retry-job --job-id <ID-from-jobs>
  ```

- Project Details flags jobs awaiting review. Job outcomes are kept for 30 days without document contents or
  task arguments.
- Schedules do not run while the PC or ALFRED is off. Pages, charts, controls and fonts are bundled, so ALFRED
  opens offline; outside sources and map tiles need the internet.

## Local AI prerequisites

Assistant answers, private memory and document questions use ALFRED's own model engine on this PC at
`127.0.0.1:11434`. There is no separate Ollama app: ALFRED starts the engine (the official Ollama Windows engine,
unpacked into `engine\ollama` next to the source checkout) within two minutes when nothing answers, with cloud models
turned off. `ALFRED_OLLAMA_ENGINE` points at another `ollama.exe`; `ALFRED_OLLAMA_MODELS` (default
`%USERPROFILE%\.ollama\models`) is the model folder.

The installer does not include the engine. An installed ALFRED looks for it in `engine\ollama` inside its own program
folder, or where `ALFRED_OLLAMA_ENGINE` points. **Stop ALFRED**, updating and uninstalling do not stop an engine or a
chat model training run that has already started; both are separate programs.

ALFRED never downloads a model itself. Open PowerShell in the `engine\ollama` folder and pull these two while online;
they then work offline:

```powershell
.\ollama pull all-minilm:latest
.\ollama pull qwen3.5:4b
```

- Models are not part of a backup. When the chosen chat model is not on this PC, ALFRED answers with one that is, and
  Settings says so.
- `ollama list` shows what is installed. The engine logs to `engine.log` beside `ollama.exe`.
- `ALFRED_MEMORY_OLLAMA_MODEL` picks another local reasoning model. Cloud-hosted Ollama models are refused.
- ALFRED starts without either model; the assistant then says the local model is unavailable.
- `ALFRED_LOCAL_AI_THINKING` (default `auto`) lets a model with the `thinking` capability reason privately before
  answering hard general or travel questions. Quick lookups and questions about your own records never think. `on`
  thinks for every general or travel question; `off` never does.
- `ALFRED_LOCAL_AI_THINKING_TOKENS` (default 3072) is added to the answer budget for that hidden reasoning, which is
  never shown or saved. Keep `ALFRED_LOCAL_AI_TIMEOUT_SECONDS` above the time your GPU needs for about 4,000 tokens.

## Backup and restore

Nightly encrypted off-PC backup, plain local copies and restoring on a new PC are all in
[Backup and restore](BACKUP_AND_RESTORE.md). In short: stop ALFRED before a plain copy, always restore into a new,
empty data folder, start ALFRED with `--data-dir` pointing there, and check your totals before using it.

## Windows source application setup

Developers who want the full test and CI workflow should read [Development](DEVELOPMENT.md). This section covers
what a fresh Windows PC needs to run from source. Never initialize a new database or replace keys for an existing
installation.

**Python.** Use 64-bit CPython 3.12 with pip, venv and Tcl/Tk; newer series are not validated for the whole
dependency set. [Python 3.12.10](https://www.python.org/downloads/release/python-31210/) is the last 3.12 release
with Windows installers. Select x64, pip, Tcl/Tk, the launcher and the long-path option. Check:

```powershell
py -3.12 --version
py -3.12 -c "import struct; print(struct.calcsize('P') * 8)"
```

The second command must print `64`.

**Other tools.**

- Git for Windows.
- Windows PowerShell 5.1 or PowerShell 7. No administrator account or permanent execution-policy change is
  needed; use `powershell.exe -NoProfile -ExecutionPolicy Bypass -File <script>` if local policy blocks a script.
- Chrome, for the browser tests. Selenium Manager fetches the matching driver on first use.
- Tesseract (optional), for scanned-document OCR on top of the bundled RapidOCR. Install it with English data and
  set `TESSERACT_CMD=C:\Program Files\Tesseract-OCR\tesseract.exe` in the data folder's `config/local.env`.
- The Microsoft x64 Visual C++ Redistributable, only if an import reports a missing MSVC runtime. If pip tries to
  compile a pinned package, check that Python is 64-bit 3.12 instead of changing packages.
- Node, npm and Java are not needed. JavaScript libraries are checked into `static/vendor`.

**Clone and set up.** Do not clone over an existing checkout.

```powershell
git clone https://github.com/sourabh48/alfred_ai.git alfred_ai
Set-Location .\alfred_ai
if (-not (Test-Path .\config\local.env)) { Copy-Item .\config\native.local.env.example .\config\local.env }
.\scripts\setup_windows.ps1
```

`setup_windows.ps1` creates `.venv` if absent, checks Python and x64, installs `requirements.txt` (which includes
the CPU PyTorch index), runs `pip check`, keeps existing environment files, creates runtime folders and runs
`manage.py check` with the native settings. It does not migrate or start ALFRED. Options:

```powershell
.\scripts\setup_windows.ps1 -DataDirectory 'F:\ALFRED_DATA' -PythonExecutable 'C:\Path\To\Python312\python.exe'
.\scripts\setup_windows.ps1 -MigrateFresh
```

`-MigrateFresh` migrates an empty new data folder and refuses any existing `db.sqlite3`.

- `config/native.local.env.example` is the native template; `config/local.env.example` is the Docker template.
  Do not mix them.
- Settings load from process variables, then `config/local.env`, then a legacy `.env`. The native signing key then
  comes from `config/native.env`. Keep that file with its database; setup refuses an existing database without it.
- Keep graphify and other agent tools out of the application venv.

**Launch.**

```powershell
.\.venv\Scripts\python.exe alfred_native.py start
.\.venv\Scripts\python.exe alfred_native.py status
.\.venv\Scripts\python.exe alfred_native.py stop
```

Add `--data-dir <folder>` to all three if setup used another folder. The launcher applies pending migrations, so
back up a kept database before starting newer code.

## Standalone Windows package

The Windows x64 release carries its own Python 3.12 runtime and libraries. The destination PC needs no Python, pip,
virtual environment, Docker, PostgreSQL or Redis. Binaries are published as
[release assets](https://github.com/sourabh48/alfred_ai/releases/tag/v1.1.0-preview.1), never committed:
[installer](https://github.com/sourabh48/alfred_ai/releases/download/v1.1.0-preview.1/ALFRED-Setup.exe),
[portable ZIP](https://github.com/sourabh48/alfred_ai/releases/download/v1.1.0-preview.1/ALFRED-Windows-x64.zip),
[checksums](https://github.com/sourabh48/alfred_ai/releases/download/v1.1.0-preview.1/SHA256SUMS.txt) and
[manifest](https://github.com/sourabh48/alfred_ai/releases/download/v1.1.0-preview.1/release-manifest.json).
That preview predates most current features.

### Build a release

From the configured development environment, into a new output folder:

```powershell
.\.venv\Scripts\python.exe -m PyInstaller packaging/ALFRED.spec --noconfirm --distpath artifacts/releases/next-build --workpath build
.\.venv\Scripts\python.exe scripts/verify_packaged_launcher.py --bundle artifacts/releases/next-build/ALFRED
.\.venv\Scripts\python.exe scripts/verify_native_runtime.py --executable artifacts/releases/next-build/ALFRED/ALFRED.exe --launcher "artifacts/releases/next-build/ALFRED/ALFRED Launcher.exe" --browser --extended --load-users 24 --load-writes 20 --load-seconds 120
.\.venv\Scripts\python.exe scripts/package_windows_release.py --bundle artifacts/releases/next-build/ALFRED --output artifacts/releases/next-build/distributables --iscc F:/ALFRED-tools/InnoSetup/ISCC.exe --signing-mode development
.\.venv\Scripts\python.exe scripts/verify_windows_installer.py --installer artifacts/releases/next-build/distributables/ALFRED-Setup.exe --report artifacts/ops/next-installer-lifecycle.json
```

- These commands make an `UNSIGNED DEVELOPMENT BUILD`. See [Windows code signing](#windows-code-signing).
- Build tools are in `requirements-build.txt`; Inno Setup 6.7.3 builds the installer.
- The bundle carries `build-provenance.json` with its exact commit and tree. Build and assembly need a clean
  matching checkout and a fresh output folder; older bundles and existing outputs are refused.
- Packaging checks the bundled Python, Tcl/Tk, OCR models, templates and web assets, scans for private runtime
  paths, verifies the ZIP and writes `SHA256SUMS.txt` and a release manifest.
- The installer verifier needs no registered ALFRED installation. It uses disposable data and a program path with
  spaces and an apostrophe, checks upgrade retention, failed-shutdown protection and uninstall cleanup, and restores
  the original startup entry and desktop shortcut.
- For the clean-PC and reboot kit, see [Acceptance](ACCEPTANCE.md#clean-pc-and-reboot-acceptance).

To seal the free keys into a copy for other people (owner decision 2026-11-19), set
`$env:ALFRED_BUNDLE_KEYS_FROM = "<data folder>\config\local.env"` before the PyInstaller step. Only keys that can
never charge are sealed (sign-in clients, FRED, Alpha Vantage, Finnhub, Reddit); Google Maps and other
paid keys are always left out. The sealed file lives only in `build/` and the bundle, never in Git. Someone who
unpacks the installer can still recover them, so only free keys belong there.

### Verify the runtime

```powershell
.\.venv\Scripts\python.exe scripts/verify_native_runtime.py --browser --extended
.\.venv\Scripts\python.exe scripts/verify_native_runtime.py --executable dist/ALFRED/ALFRED.exe --browser
```

The extended check needs the official axe-core 4.13.0 npm package extracted to `artifacts/tools/package` (see the
pinned download and hash in the CI workflow). It runs 12 concurrent users by default, seven pages at four widths,
automated WCAG checks, keyboard navigation and a worker killed mid-job. `--load-users 24 --load-writes 20
--load-seconds 120` gives 480 synthetic writes and two minutes of dashboard checks per user. This is a bounded
synthetic load, not proof of real-world capacity.

### Long-running observation

To prove the schedules really run, keep Windows awake and ALFRED running:

```powershell
.\.venv\Scripts\python.exe scripts/observe_native_runtime.py --data-dir <data folder> --hours 18 --keep-awake --report artifacts/ops/native_overnight_verification-NEW-RUN.json
.\.venv\Scripts\python.exe scripts/observe_native_runtime.py --data-dir <data folder> --report artifacts/ops/native_overnight_verification-NEW-RUN.json --status
```

- Use a new report name each run; old evidence is never overwritten. An interrupted run or missed schedule is a
  failed proof. Exit code 0 means a completed pass.
- In India the refresh runs at 05:30, 11:30, 17:30 and 23:30, cleanup at 07:45 and training at 08:30. Training may
  rightly skip models whose consent or data gates are unmet.
- `scripts/set_observation_autostart.ps1 -Action Enable|Status|Disable -PythonExecutable <venv python>` keeps
  retrying a full observation (at least ten hours) after restarts, through a separate `ALFRED Verification`
  startup entry. It removes that entry after a pass. After fixing a failed attempt, retry explicitly with
  `scripts/complete_native_observation.py --retry-failed`.

## Windows code signing

ALFRED has two build modes. `scripts/package_windows_release.py` refuses to run without `--signing-mode` and never
falls back from signed to unsigned.

| | `development` | `release` |
|---|---|---|
| Certificate | None | Public-CA certificate, required |
| Label | `UNSIGNED DEVELOPMENT BUILD` on the console, Setup's version name and file description, ZIP and output folder | None |
| Smart App Control | Nothing is claimed. Windows may block it. Never disable Windows security for it | Needs a separate clean-PC observation |
| Failure | Unchanged behaviour | Stops, and removes that run's Setup, ZIP and manifests |

**Status: `BLOCKED_CERTIFICATE`.** The owner decided on 2026-11-02 not to buy a paid certificate. Unsigned
development builds are the working mode. Windows, including Smart App Control, may block them, and that block is
never bypassed. Release mode stays in place for the day that decision changes.

### If the decision changes

- [Smart App Control](https://learn.microsoft.com/en-us/windows/apps/develop/smart-app-control/code-signing-for-smart-app-control)
  only trusts certificates from trusted providers (RSA or ECC). A self-signed certificate is refused at preflight.
  A valid signature still does not guarantee every launch is allowed, so the result must be observed.
- A release needs an **individual-validated (IV) code-signing certificate** from a CA in the Microsoft Trusted Root
  Program. EV is not needed. The private key must live in hardware (FIPS 140-2 Level 2 or Common Criteria EAL 4+),
  so there is no PFX mode. Since 1 March 2026 a certificate lasts at most 460 days.
- Checked 2026-11-02 for an individual in India: Microsoft Artifact Signing is limited to the US and Canada;
  SSL.com and Certum sell individual certificates. Before paying, ask the CA in writing whether an Indian resident
  and Indian identity documents are accepted and whether it works with SignTool on this PC.
- Never put a private key, PFX, password, PIN or token in chat, in this repository or in the signing configuration.
- `AppPublisher` in `packaging/ALFRED.iss` is "Life on our Trails", but an IV certificate carries the owner's legal
  name, which Windows shows. Decide whether `AppPublisher` should match.

### SignTool

SignTool comes with the [Windows SDK](https://learn.microsoft.com/en-us/windows/win32/seccrypto/signtool) ("Windows
SDK Signing Tools for Desktop Apps"), usually at `C:\Program Files (x86)\Windows Kits\10\bin\<version>\x64\signtool.exe`.
The preflight refuses a SignTool that is not validly signed by Microsoft.

It was tested on 2026-11-02 with a throwaway untrusted certificate and synthetic files: signing and timestamping
work; a self-signed certificate, an unreachable timestamp service, a wrong thumbprint, a changed byte and an unsigned
file are all refused; an Inno compile stops at the first failed signature. Not covered: a chain to a trusted root
(needs a real certificate) and the `/dlib` remote provider. To repeat it, set `ALFRED_SIGNING_E2E=1` and
`ALFRED_SIGNTOOL=<path>` (optionally `ALFRED_TEST_TIMESTAMP_URL=<url>`) and run
`python -m unittest tests.test_windows_signing`.

### Signing configuration

Keep this file **outside the repository**. Any other field, such as a password, is refused.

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
| CA cloud key shown in the Windows store through its client (for example SimplySign) | `certificate_store` | Same command |
| Remote service with a SignTool digest library | `remote_dlib`, with `dlib` and `dmdf` paths | `certificate_sha1` is optional; the publisher must still match |

Commands use `signtool sign /fd SHA256 /tr <url> /td SHA256 /d ALFRED /sha1 <thumbprint>` (or `/dlib` and `/dmdf`).
A failed timestamp fails the build after three attempts. Signing is refused in CI (`CI` or `GITHUB_ACTIONS` set).

### Build

Unsigned, for isolated synthetic testing:

```powershell
.\.venv\Scripts\python.exe scripts/package_windows_release.py --bundle artifacts/releases/next-build/ALFRED --output artifacts/releases/next-build/distributables --iscc F:/ALFRED-tools/InnoSetup/ISCC.exe --signing-mode development
```

Signed, only with the owner's explicit decision for that exact commit (signing changes the bundle in place):

```powershell
.\.venv\Scripts\python.exe scripts/package_windows_release.py --bundle artifacts/releases/next-build/ALFRED --output artifacts/releases/next-build/distributables --iscc F:/ALFRED-tools/InnoSetup/ISCC.exe --signing-mode release --signing-config D:\private\alfred-signing.json --authorize-production-signing (git rev-parse HEAD) --approve-unsigned-third-party
```

Order: check the configuration, SignTool and certificate; refuse the whole plan if any file is unacceptable; sign the
bundle; let Inno embed it; sign the kit's PowerShell scripts; verify everything; then write the manifests. Hardware
tokens may ask for a PIN per signature, so enable single logon for the session if the CA allows it.

### What gets signed

`python scripts/windows_signing.py inventory --bundle <bundle>` lists the roles without changing anything. Files are
classified by content, so a renamed executable is still found.

| Role | Files | Treatment |
|---|---|---|
| `alfred_owned` | `ALFRED.exe`, `ALFRED Launcher.exe` | Signed before embedding. Inno's `signcheck` refuses unsigned copies |
| `vendor_preserved` | Third-party PE with a valid vendor signature | Never re-signed; hash must not change |
| `third_party_signed_as_distributor` | Third-party PE with no signature | Blocks unless `--approve-unsigned-third-party`; original hash kept |
| Blocked | Bad vendor signature, PE-named non-PE file, `.msi` or `.jar` | The build stops |
| `recorded_unsignable` | `.cmd`, `.bat` | Hash recorded; covered only by the clean-PC observation |
| Generated by Inno | Setup, `unins000.exe`, temporary self-copies | Signed by Inno (`SignTool=alfredsign`, `SignedUninstaller=yes`) |
| Inno's helper | `_isetup/_setup64.tmp` | **Unsigned; SignTool cannot reach it.** Listed in `acceptance_blockers` |
| Never candidates | Python source, databases, models, data | Never signed or changed |

A real bundle (2026-11-02) held 2 owned, 47 vendor-signed and 414 unsigned third-party files (`.pyd`, DLLs and
`torch/bin/protoc.exe`). **Those 414 files are the main release decision:** App Control policies also check loaded
DLLs, so leaving them unsigned is expected to fail on a protected PC. The portable ZIP cannot carry a signature; its
contents are signed and its hash recorded.

### Verify

`signing-manifest.json` records each file's hash, role, publisher, thumbprint, timestamp and result, with no secrets.

```powershell
python scripts/windows_signing.py verify-release --manifest <output>/signing-manifest.json --bundle <bundle> --signtool <signtool.exe>
python scripts/windows_signing.py verify-installed --manifest <output>/signing-manifest.json --install-dir <installed folder>
.\.venv\Scripts\python.exe scripts/verify_windows_installer.py --installer <output>/ALFRED-Setup.exe --report <new report path> --signing-manifest <output>/signing-manifest.json
signtool verify /pa /v <file>
Get-AuthenticodeSignature <file> | Format-List Status, SignatureType, SignerCertificate, TimeStamperCertificate
```

Rejected: missing, corrupt or unexpected signatures, a wrong publisher or thumbprint, no timestamp, a non-SHA-256
digest, any changed byte and any unlisted executable.

### Smart App Control test

**Status: `NOT_OBSERVED`** (it needs a signed release). Never turn Smart App Control off on the owner's PC; the
script refuses that PC.

1. Prepare a clean Windows 11 PC or VM with Smart App Control **On**.
2. From the signed release folder run `.\verify_smart_app_control.ps1 -Phase Install -Installer .\ALFRED-Setup.exe`
   (add `-Interactive` once to watch the wizard).
3. Restart Windows, then run `-Phase AfterRestart`, then `-Phase Uninstall`.

Each phase writes `<phase>-observed.json` with launches, signatures, background processes and
[CodeIntegrity events](https://learn.microsoft.com/en-us/windows/apps/develop/smart-app-control/test-your-app-with-smart-app-control)
3076, 3077, 3033 and 3034. It records only what it observed.

| Symptom | Likely meaning | Do |
|---|---|---|
| `WinError 4551`, "An Application Control policy has blocked this file" | An unsigned or low-reputation file was blocked | Read event 3077 and fix the named file. Never disable the protection |
| An identical unsigned file sometimes runs | Possibly a changing cloud reputation answer | Do not treat one success as proof. Sign the file |
| Event 3077 names a `.pyd` or `.dll` | A third-party binary was left unsigned | Rebuild with approved distributor signing |
| Event 3077 names `is-*.tmp` or `_iu*.tmp` | Inno's temporary copy was not trusted | Check `SignedUninstaller=yes` and the certificate |
| `NotTimeValid` | Expired with no timestamp | Re-sign with a working timestamp URL |
| `HashMismatch` | Bytes changed after signing | Treat as tampering; rebuild |
| Chain failure | Root not trusted on this PC | Check the CA chain. Never add a root by hand |
| SmartScreen "unknown publisher" on a signed file | A new certificate has little reputation | Observe and record |

### Renewal and release

- Renew before expiry, keeping the same subject if possible, then update `certificate_sha1` and rebuild. Earlier
  timestamped files stay valid. If a key is compromised, ask the CA to revoke it and withdraw affected releases.
- Signing never authorizes publication, deployment or a merge. Keep the previous release and manifest; to roll
  back, reinstall the previous Setup. Signing touches no user data and sends only file hashes.

## Local hosting

The selected setup is the native Windows app above. This section describes the optional Docker Compose profile.
ALFRED runs on the local host or a trusted LAN. The Compose stack runs Django, PostgreSQL, Redis, a Celery worker and
the beat scheduler, with persistent volumes. Local AI and the private memory vault need the native app: inside a
container `127.0.0.1:11434` is the container itself, and the vault needs Windows user-bound key protection.

### First run

Start Docker Desktop and confirm `docker compose version` works. Create the local environment file if missing:

```powershell
if (-not (Test-Path config\local.env)) {
    Copy-Item config\local.env.example config\local.env
}
```

The image runs as the non-root user `alfred` (UID 10001). A volume created by an older image is owned by root, so
run this once after rebuilding:

```powershell
docker compose --env-file config/local.env -f docker-compose.local.yml run --rm --no-deps --user root --entrypoint chown web -R 10001:10001 /app/media /app/artifacts /app/staticfiles /app/ml_models
```

Edit `config/local.env` before using real data:

- Replace `DJANGO_SECRET_KEY` and `DB_PASSWORD` with long random values. The web service refuses the example key.
- Keep `DB_NAME` and `DB_USER` consistent with the database you create.
- Set `ALFRED_DELETE_SOURCE_UPLOADS_AFTER_EXTRACTION`; `true` deletes raw uploads after extraction.
- Set `ALFRED_TIME_ZONE` (for example `Asia/Kolkata`). Containers cannot read the Windows zone.
- For LAN access set `ALFRED_BIND_ADDRESS=<host-LAN-IP>`, add that IP to `ALLOWED_HOSTS`, and add
  `http://<host-LAN-IP>:8000` to `CSRF_TRUSTED_ORIGINS` and `CORS_ALLOWED_ORIGINS`. Allow inbound traffic only on the
  private firewall profile.
- Optional: `ALFRED_WEB_PORT`, `ALFRED_WEB_WORKERS`, `ALFRED_WEB_TIMEOUT` and `ALFRED_WORKER_CONCURRENCY`.

Always pass `--env-file config/local.env`. Never print `docker compose config` without `--quiet`; it can show secrets.

```powershell
docker compose --env-file config/local.env -f docker-compose.local.yml config --quiet
docker compose --env-file config/local.env -f docker-compose.local.yml up --build -d
docker compose --env-file config/local.env -f docker-compose.local.yml exec web python manage.py createsuperuser
```

Open `http://localhost:8000/` (or the LAN address). PostgreSQL reads its password only when its volume is first
created; changing `DB_PASSWORD` later does not change it.

### Day-to-day commands

```powershell
docker compose --env-file config/local.env -f docker-compose.local.yml up -d
docker compose --env-file config/local.env -f docker-compose.local.yml down
docker compose --env-file config/local.env -f docker-compose.local.yml ps
docker compose --env-file config/local.env -f docker-compose.local.yml logs -f web worker beat
docker compose --env-file config/local.env -f docker-compose.local.yml exec web python manage.py check
docker compose --env-file config/local.env -f docker-compose.local.yml exec web python manage.py migrate --check
docker compose --env-file config/local.env -f docker-compose.local.yml exec web python manage.py makemigrations --check --dry-run
```

After updating code, run `up --build -d`. Web startup applies migrations and collects static files; worker and
beat wait for web health. Back up before changes that need migrations. The Compose web service and the native app
both default to port 8000 and use separate databases.

### Verify the stack

```powershell
.\.venv\Scripts\python.exe scripts/local_stack_ops.py verify
```

It checks Docker, the Compose configuration, all five services' health, migrations, Django checks, HTTP liveness,
Redis and the worker, and writes `artifacts/ops/local_stack_verification.json`. It never starts or stops services.
The example secret, a wildcard `ALLOWED_HOSTS` or a non-private bind address such as `0.0.0.0` are blockers. A pass
covers that moment only; also run a backup and restore check, a host restart, a second-device request if you use
the LAN, and watch scheduled jobs complete.

The optional dependency probe:

```powershell
docker compose --env-file config/local.env -f docker-compose.local.yml exec web python scripts/run_production_readiness_probe.py
```

Do not add `--require-ready` for LAN hosting unless HTTPS is configured; the strict probe expects HTTPS, secure
cookies and HSTS.

An isolated synthetic cache benchmark (temporary SQLite, 3,000 synthetic rows, no network) writes
`artifacts/cache/isolated_synthetic_benchmark.json`:

```powershell
.\.venv\Scripts\python.exe scripts/benchmark_local_cache.py
```

### Persistence and backups

Compose declares the volumes `alfred_local_postgres`, `alfred_local_redis`, `alfred_local_media`,
`alfred_local_artifacts`, `alfred_local_staticfiles` and `alfred_local_models`, prefixed with the project name
(`alfred-local` by default). Do not use `down -v` unless you intend to delete this data. Back up with the paired
database and file helper in [Backup and restore](BACKUP_AND_RESTORE.md#docker-compose-profile-optional).

### Local access and secrets

- Keep `config/local.env` untracked and protect the host account.
- Keep port 8000 off the public internet; allow only trusted LAN devices.
- Give each family member their own ALFRED account.

## Configuration

Shared UI wording (brand, sign-in, error pages, expense and ML runtime guidance) comes from a config file rather
than templates. It loads in this order:

1. `config/alfred_ui.json` (optional, ignored by Git)
2. `config/alfred_ui.example.json` (tracked example)
3. Built-in defaults in `alfred_ai/services/ui_config.py`

If both files are missing or invalid, the built-in defaults keep the app working. To customize, copy the example to
`config/alfred_ui.json` and edit it. Keep secrets and machine-specific wording out of the tracked example.

For a fresh source data folder, choose an empty private folder outside the checkout: `ALFRED_DATA_DIR` selects the
local config and keys, `DATABASE_URL=sqlite:///...` the matching database, and `ALFRED_MEDIA_ROOT` a separate upload
folder for source runs. Folders with broad permissions are refused; see
[permission repair](#private-storage-permission-repair).

The ML runtime banner explains startup approval and scikit-learn availability. ALFRED prefers scikit-learn for
tabular training and falls back to its own deterministic models if Windows blocks the scikit-learn DLLs.

## Repository map

| Location | Purpose |
| --- | --- |
| `alfred_native.py`, `alfred_launcher.py`, `alfred_tray.py` | Windows server, launcher and tray icon |
| `alfred_private_storage.py` | Private folder permissions |
| `alfred_link/` | ALFRED Link remote access |
| `alfred_ai/`, `apps/` | Django settings, services and features |
| `templates/`, `static/` | Browser interface and bundled assets |
| `tests/` | Automated tests |
| `scripts/` | Operations, verification and release tools |
| `packaging/` | Installer, bundle specification and project identity |
| `docs/index.html`, `docs/guide/` | Public website and offline installation guide |
| `docs/*.md` | Guides, requirements and status |
| `config/` | Examples and ignored local configuration |
| `dist/`, `release/`, `build/`, `artifacts/` | Ignored packages, installers and evidence |
| `db.sqlite3`, `media/`, private models and config | Ignored user data; keep it when cleaning |

## Website and search visibility

- Product website: https://sourabh48.github.io/alfred_ai/ · Installation guide: https://sourabh48.github.io/alfred_ai/guide/
- GitHub Pages publishes `master:/docs`, with `.nojekyll` serving the HTML as written. It publishes documentation
  only; the app and all data stay local. The packaged `guide/index.html` also works offline.
- Both pages have titles, descriptions, canonical URLs, image descriptions and sharing metadata. The home page has
  factual SoftwareApplication JSON-LD, with no ratings or reviews. `sitemap.xml` lists both pages.
- No Search Console ownership is configured. To add it: add `https://sourabh48.github.io/alfred_ai/` as a URL-prefix
  property in your own Search Console, add Google's verification file or meta tag to `docs`, push (with the owner's
  publishing OK), verify, and submit `sitemap.xml`. A project-level `robots.txt` would not apply; crawlers read the
  domain's root.
