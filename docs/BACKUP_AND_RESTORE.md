# Backup and restore

**Select the actual runtime — 2026-10-15:** Production is currently the native restored-runtime SQLite installation; the Compose procedures below are optional profile instructions, not commands to run on it. Preserve existing local encrypted pre-M15 backups, configuration/keys/media/queues and later writes. Independent local restore passed historically; off-device/key/device-loss recovery is unverified under a M15-only waiver. No cancelled key dialogs or backup deletion. [Distinct recovery gates](ACCEPTANCE.md#alfred-end-to-end-product-acceptance).

Keep application data and its related files in one dated recovery set. The
Docker Compose runtime uses PostgreSQL and named volumes; native development
may use SQLite and directories in the checkout. Select the procedure for the
runtime that actually contains your data.

## Docker Compose recovery set

Run the helper from the repository root using Python 3.12 or later. The examples
use the project's Windows virtual environment. Docker Desktop, Compose, the
local environment file, a running PostgreSQL service, and the built web image
are required.

```powershell
.\.venv\Scripts\python.exe scripts/local_stack_ops.py backup
```

This command pauses running web, worker, and beat services while it captures:

| File | Contents |
| --- | --- |
| `database.dump` | PostgreSQL custom-format dump of the configured application database |
| `files.tar.gz` | The `media`, `ml_models`, and `artifacts` volumes mounted by the web service |
| `manifest.json` | Backup version, table row counts, file sizes and SHA-256 hashes, archive hashes, completion and service restart status |

Backups default to `artifacts/backups/<UTC timestamp>-<random suffix>/` on the
host. To place them on another local disk:

```powershell
.\.venv\Scripts\python.exe scripts/local_stack_ops.py backup --output-root 'E:\ALFRED-backups'
```

The helper attempts to restart only services that were running at the start,
including after a failed dump or stop. Allow a maintenance window: requests and
scheduled processing are unavailable while those services are stopped. External
writers using the same database or volumes must also be stopped separately.
Avoid overlapping backup runs or changing services during the operation.

Accept a backup only when the command succeeds and `manifest.json` has
`complete: true`. Confirm `writers_resumed: true` and check service health
afterward. A successful dump can remain usable even if restarting a service
fails; the command still fails and the manifest records that restart failure.
Incomplete backup folders are retained for diagnosis and cannot pass a restore
check.

### Test the backup without replacing live data

Use the exact directory printed by the backup command:

```powershell
.\.venv\Scripts\python.exe scripts/local_stack_ops.py restore-check 'E:\ALFRED-backups\<backup-directory>'
```

The check validates the manifest and archive checksums, rejects unsafe or
duplicate archive paths, and extracts files into a temporary host directory
before connecting to Docker. It restores PostgreSQL into a generated database
named `alfred_restore_check_<random id>` on the existing server, compares every
public table's row count, and drops that temporary database. Existing application
tables and mounted files are not restore targets.

`restore_check.json` in the backup folder must report both `accepted: true` and
`cleanup_complete: true`. If cleanup fails, acceptance remains false and the
temporary database name is recorded for investigation. The server needs enough
free disk space for a second database, and the host needs space for extracted
files. Treat these backups as trusted local recovery material; checksums detect
accidental changes, not a maliciously rewritten backup and manifest.

For a nondefault environment file, place the option before the command:

```powershell
.\.venv\Scripts\python.exe scripts/local_stack_ops.py --env-file 'config\recovery.local.env' restore-check 'E:\ALFRED-backups\<backup-directory>'
```

The helper applies that environment file to Compose interpolation and the app
containers. Keep all real environment files untracked.

### Recovery scope and limitations

- Keep a protected copy on a different disk. A backup under the checkout does
  not protect against loss of that disk.
- Store the runtime environment/secrets separately in a protected local backup;
  the helper intentionally excludes them. Also retain the matching code version
  and image/build inputs needed to recreate the application.
- Redis queues, task results, and cache state are excluded. Review pending jobs
  and retry/rebuild work as appropriate after an actual recovery. Static files
  can be regenerated with `collectstatic`.
- Uploads already deleted by the configured retention policy cannot be recovered
  from a later backup.
- The isolated check verifies restoration, row counts, and file integrity. It
  does not boot a second application, compare every database value, or prove
  recovery after a host restart.
- There is no automated backup scheduler or command that overwrites the live
  database. A full recovery requires a planned maintenance procedure: retain the
  old database and volumes, restore the dump and all three file roots into an
  empty replacement stack, validate the application there, then resume work.
  Keep the old stack stopped while the replacement is active.

Do not pass a binary dump or tar archive through PowerShell text redirection or
`Get-Content`. The helper uses binary subprocess streams to preserve the bytes.

## Native SQLite recovery set

The encrypted release-recovery tool (`scripts/release_recovery.py`) verifies an
authenticated archive, restores into a new private sibling staging directory and
checks file hashes, SQLite integrity/foreign keys and typed row/schema snapshots
before publishing the requested destination. Publication refuses an existing
destination, including one created concurrently. Windows uses its non-replacing
directory rename; Linux requires `renameat2(RENAME_NOREPLACE)`. Other unsupported
hosts/filesystems fail closed and retain staging.

If restoration fails or is interrupted, the requested destination stays absent;
the private `<destination>.restore-incomplete-<nonce>` directory is retained as
failure evidence. Do not start ALFRED from that directory or merge it with another
runtime. Retry to a new destination with the retained authenticated backup and
matching key. No automatic deletion, blind overwrite or production activation is
part of this operation. A same-device DPAPI recovery does not prove device-loss
or portable-key acceptance.

For a native runtime configured to use SQLite, stop Django and all worker/beat
processes before copying anything. Back up these together:

| Path | Contents |
| --- | --- |
| `db.sqlite3` and any remaining `db.sqlite3-wal` / `db.sqlite3-shm` sidecars | Application data and any outstanding SQLite write-ahead log state |
| `media/` | Retained documents, photos, reports, and resumes |
| `ml_models/` | Trained models and registry state |
| `artifacts/` | Runtime evidence, training outputs, and scheduler state |

Keep the dated backup outside those source directories to avoid copying a
backup into itself. Securely retain the native runtime's local environment file
separately. These file-copy instructions do not apply to a native runtime that
has been configured to use PostgreSQL.

To restore, keep all application processes stopped, move the current database,
its sidecars, and the three directories into a separate recovery folder, then
copy the entire saved set back. Do not merge an old file tree into a newer one
or leave the newer database's sidecars alongside the restored database.

Run checks with the restored application's matching code version:

```powershell
.\.venv\Scripts\python.exe manage.py check
.\.venv\Scripts\python.exe manage.py migrate --check
```

If a code upgrade requires migrations, preserve the restored copy before
applying them. Start Django and validate the application before starting workers
and beat.

## Application validation after recovery

Check `/health/live/`, login, the document center, expenses, credit reports,
linked files that were retained, and project details for a superuser. Confirm
that relevant schedules and background jobs resume. Record the date, backup
directory, command outcomes, and any missing retained files before treating a
full recovery drill as complete.

## Windows recovery from the encrypted ALFRED backup

_Moved from `docs/WINDOWS_ENCRYPTED_RECOVERY.md` on 2026-12-03._

### Current recovery boundary — 2026-10-15

Main source is 3932f391; latest verified pre-M15 local set: F:/ALFRED_BACKUPS/m15-prepromotion-20261015-000251. Independent local restore/reconciliation passed historically. HDD copy is user reported; portable key/device-loss restore remains UNVERIFIED. The OneDrive procedure below is an archive-specific historical method, not a current selected/verified destination.

Preserve every backup and key. No cancelled dialogs, plaintext key workaround, key rotation, deletion, live restore or invented destination is authorized. Current-profile DPAPI is not portable. The M15-only waiver does not certify a Windows wipe. Use [four distinct recovery gates](ACCEPTANCE.md#alfred-end-to-end-product-acceptance).

Any new approved recovery uses the actual retained manifest/source/key method and disposable destination, authentic decryption, complete inventory, SQLite/FK integrity and canonical reconciliation. Never test restore into live data. Do not execute the historical commands as today's operating procedure without a new explicit plan.

### Historical 2026-10-06 archive-specific procedure

Prepared before the PC wipe. These are later recovery instructions; no Windows
reinstall, private-data restore or backup deletion was performed by writing this
document. A command example is not evidence of a completed backup. Use the final
verified backup evidence for the retained copy, archive names and source commit.

The permanent source repository is `sourabh48/alfred_ai`. The user reports uploading
the **Desktop recovery folder** to **OneDrive**. That report is not yet proof of
cloud recovery: a fresh download and the complete verification below are required.
A **6 GB pendrive** remains an alternative retained copy, separate from the Windows
target disk. The Desktop folder alone is temporary and will not survive the wipe.
No temporary GitHub backup repository has been created. Git LFS and its quota are
not required for OneDrive or the pendrive. The encrypted archive is
`alfred-private-backup-20261006.7z.001`, one part of 67,915,749 bytes, bound to
source commit `5bf9cbe3e4c0c609e5fff5adf135ebcdc6a213b4`. Its local archive,
extraction, private hashes and all 17 SQLite checks passed. These local results
do not prove the OneDrive or pendrive copy: verify the actual retained copy below.

Keep only the five approved backup files together in the encrypted folder:
`.gitattributes`, `README_RECOVERY.md`, `backup-manifest-public.json`,
`encrypted-backup-sha256.txt` and the encrypted archive part. The prepared Desktop
bundle is `ALFRED_RECOVERY_20261006`, with those five files in `encrypted/`,
portable `tools/7za.exe`, and recovery documentation in `docs/`. Copy the **whole
bundle** to the retained destination; after reinstall, download it from OneDrive
or copy it from the pendrive to the new Desktop before following the restore steps.
Later safe source documentation may advance HEAD; the archive's verified
`source_git_head` remains the application recovery checkpoint.

### Before wiping

Saving the bundle on this PC's Desktop or in a local OneDrive sync folder is not
proof of the retained backup. For OneDrive, use its normal web **Download** command
to download the whole uploaded folder into a new `C:\ALFRED_ONEDRIVE_REMOTE_VERIFY`
folder, outside OneDrive sync, the Desktop bundle and original staging. Keep the
downloaded ZIP if OneDrive supplies one. Extract it into a new folder using trusted
tools; reject absolute paths, `..` traversal and symbolic-link/reparse entries that
could write outside that folder. Do not overwrite an existing copy. Locate the
bundle root beneath any ZIP wrapper directory and confirm the entire bundle is
present, including `encrypted/.gitattributes`. Follow Microsoft's
[normal download instructions](https://support.microsoft.com/en-gb/onedrive/download-files-and-folders-from-onedrive-or-sharepoint).

Use the trusted existing checkout and local 7-Zip for pre-wipe verification.
Compare the downloaded encrypted archive and portable tool hashes against the
trusted local recovery evidence before running any downloaded script or tool.
Set `$SourceRoot` to `F:\ALFRED` and `$BackupClone` to the fresh cloud download's
`ALFRED_RECOVERY_20261006\encrypted` folder. For the pendrive alternative, use its
actual `encrypted` folder and read the bytes directly from that device. The later
restore example clones source into a new location.

Do not wipe until the final evidence confirms the complete retained copy,
matching SHA256 hashes read from the fresh cloud download or physical device,
successful decryption/archive test,
extraction, every private-file hash and all SQLite integrity checks.
Both runtime profiles and the historical Docker disk must be included unless
the disk is explicitly proved unnecessary. Keep originals until that gate
passes. Keep the archive password in a trusted source that survives the wipe;
never paste it into an agent/chat, command argument, script, Git or a manifest.
If using a pendrive, safely eject and disconnect it before Windows installation or
disk cleanup. It must survive the wipe. Do not reformat it, select it as the
Windows target disk or use it to create Windows installation media.

The prepared helper uses `-p` only when creating the encrypted archive. With
the verified Windows 7-Zip 26.03 console, test/extract commands omit that switch
and prompt automatically for encrypted archives; a bare `-p` there supplies an
empty password. Enter the real password directly in the visible local console,
with no transcript or redirected logging.

Confirm GitHub password/recovery, 2FA/recovery codes, email and later CLI/browser
authentication can be recovered independently of this PC. Confirm Windows
installation media and the intended target disk. Required ALFRED signing keys,
fallback keys, provider configuration and OAuth state must survive inside the
encrypted backup or another independently recoverable secure source.
For OneDrive recovery, separately confirm Microsoft-account login, 2FA/recovery
and recovery email are accessible after the wipe. GitHub readiness does not prove
Microsoft-account readiness. Request YES/NO only, never passwords or recovery codes.

7z AES-256 must use encrypted headers. If choosing the optional GitHub alternative
instead of OneDrive or the pendrive, use a **different, private** repository containing only
encrypted archives and safe metadata; never use `sourabh48/alfred_ai`. The
proposed temporary name is `sourabh48/alfred-private-recovery-202610`; verify the
actual repository and private visibility. The planned 1500 MiB volumes fit the
2 GB per-file Git LFS limit for GitHub Free/Pro, but check current account
storage/bandwidth usage and limits before uploading. At preparation time the
published Free/Pro allowances are 10 GiB storage and 10 GiB download bandwidth.
A fresh verification clone consumes download bandwidth. Do not omit data to
fit a quota. [Git LFS file limits](https://docs.github.com/en/repositories/working-with-files/managing-large-files/about-git-large-file-storage),
[Git LFS billing/allowances](https://docs.github.com/en/billing/concepts/product-billing/git-lfs).

### Install recovery prerequisites after Windows reinstall

Install Git for Windows, a working authenticated GitHub Git client, and 64-bit
Python 3.12. Use the official portable 7-Zip included in the retained bundle, or
install official 7-Zip if needed. Git LFS and GitHub CLI are needed only for the
optional GitHub backup alternative. Follow
[Windows setup](NATIVE_WINDOWS.md#windows-source-application-setup) for ALFRED's actual browser/OCR/runtime
requirements. Agent Node/Bun tools are separate from application dependencies.
Use [official 7-Zip](https://www.7-zip.org/) and [Git LFS](https://git-lfs.com/).

```powershell
git --version
py -3.12 --version
$BundleRoot = Join-Path ([Environment]::GetFolderPath('DesktopDirectory')) 'ALFRED_RECOVERY_20261006'
$SevenZip = Join-Path $BundleRoot 'tools\7za.exe'
if (-not (Test-Path -LiteralPath $SevenZip -PathType Leaf)) { $SevenZip = 'C:\Program Files\7-Zip\7z.exe' }
if (-not (Test-Path -LiteralPath $SevenZip -PathType Leaf)) { throw 'Restore the portable 7-Zip tool or install official 7-Zip first.' }
```

Authenticate through the normal interactive flow. Do not transfer tokens into
the source or backup checkout. Use a recovery working folder with sufficient
free space for the archives, extracted private data and migration safety copies.
Protect this folder as private; decrypted data must never be committed.

### Clone source and use the retained Desktop bundle

Do not clone over an existing checkout. These example locations are new paths;
the source root is the folder containing `manage.py`, not its `alfred_ai` package.
The complete bundle should now have been downloaded from OneDrive or copied from
the retained pendrive to the new Desktop. Keep the retained backup untouched
through recovery verification.

```powershell
$ErrorActionPreference = 'Stop'
$SourceRoot = 'F:\ALFRED\alfred_ai'
$RecoveryRoot = 'C:\ALFRED_RECOVERY'
$BackupClone = Join-Path $BundleRoot 'encrypted'
$Recovered = Join-Path $RecoveryRoot 'decrypted-checkpoint'
$ExpectedSourceHead = '5bf9cbe3e4c0c609e5fff5adf135ebcdc6a213b4'
New-Item -ItemType Directory -Path 'F:\ALFRED', $RecoveryRoot -Force | Out-Null
git clone --branch codex/native-runtime-hardening-20260918 https://github.com/sourabh48/alfred_ai.git $SourceRoot
if ($LASTEXITCODE -ne 0) { throw 'Source clone failed.' }
if (-not (Test-Path -LiteralPath $BackupClone -PathType Container)) { throw 'Retained encrypted backup folder is unavailable.' }
```

Check every encrypted part after copying the retained bundle back to Desktop.
For the mandatory **pre-wipe retained-copy test**, set `$BackupClone` to the fresh
OneDrive download's `encrypted` folder or the actual USB `encrypted` folder;
read both the hash list and archive bytes from that copy, not the original Desktop,
sync cache or staging folder. Cross-check against the trusted final backup evidence:

```powershell
$HashRecords = @(Get-Content -LiteralPath (Join-Path $BackupClone 'encrypted-backup-sha256.txt') | Where-Object { $_.Trim() })
if ($HashRecords.Count -eq 0) { throw 'Encrypted archive hashes are missing.' }
foreach ($HashRecord in $HashRecords) {
    if ($HashRecord -notmatch '^([a-f0-9]{64})  (alfred-private-backup-\d{8}\.7z\.\d{3})$') { throw 'Invalid encrypted archive hash record.' }
    $ExpectedHash = $Matches[1]
    $Part = Join-Path $BackupClone $Matches[2]
    if ((Get-FileHash -LiteralPath $Part -Algorithm SHA256).Hash.ToLowerInvariant() -ne $ExpectedHash) { throw 'Retained archive hash mismatch.' }
}
```

#### Optional alternative: private GitHub backup

Skip this section for OneDrive or pendrive recovery. Only if a complete PRIVATE
GitHub backup was subsequently uploaded and its fresh download tested, replace
`$BackupClone` with a new local clone path and use its actual repository name:

```powershell
$BackupClone = Join-Path $RecoveryRoot 'encrypted-backup'
$BackupRepository = 'sourabh48/alfred-private-recovery-202610' # Use the verified actual name.
git lfs version
git lfs install
gh auth login
gh auth status
$RepositoryInfo = gh repo view $BackupRepository --json nameWithOwner,visibility | ConvertFrom-Json
if ($LASTEXITCODE -ne 0 -or $RepositoryInfo.visibility -ne 'PRIVATE') { throw 'Private backup repository cannot be confirmed.' }
git clone "https://github.com/$BackupRepository.git" $BackupClone
if ($LASTEXITCODE -ne 0) { throw 'Encrypted backup clone failed.' }
git -C $BackupClone lfs pull
if ($LASTEXITCODE -ne 0) { throw 'Git LFS download failed.' }
git -C $BackupClone lfs fsck
if ($LASTEXITCODE -ne 0) { throw 'Git LFS verification failed.' }
```

#### Check the archive-bound source commit

For every method, cross-check the public manifest against the final pre-wipe
evidence and checkout the exact archive-bound source:

```powershell
$Public = Get-Content -LiteralPath (Join-Path $BackupClone 'backup-manifest-public.json') -Raw | ConvertFrom-Json
if ($Public.source_git_head -notmatch '^[0-9a-f]{40}$' -or $Public.source_git_head -ne $ExpectedSourceHead) { throw 'Recovery source commit differs from the verified checkpoint.' }
git -C $SourceRoot checkout --detach $Public.source_git_head
if ($LASTEXITCODE -ne 0) { throw 'Recovery source commit is unavailable.' }
if ((git -C $SourceRoot rev-parse HEAD).Trim() -ne $Public.source_git_head) { throw 'Source HEAD mismatch.' }
git -C $SourceRoot status --short
```

Use the SHA and backup location recorded in the final pre-wipe evidence to
cross-check the public manifest. After recovery validation, create a
development branch from this exact commit if continuing engineering work. Do not
let a newer branch tip silently replace the known recovery checkpoint.

The public manifest contains only its timestamp, source SHA, encrypted part
count/total, archive filename pattern and source/frozen/Docker inclusion flags.
Per-part names and SHA256 hashes are in `encrypted-backup-sha256.txt`; detailed
private filenames, counts and hashes remain inside the encrypted archive.

### Verify encrypted volumes from the retained backup and decrypt interactively

Run the versioned verifier from the exact source checkpoint against the retained
encrypted folder: the fresh OneDrive download or USB folder for the pre-wipe
copy test, the new Desktop copy after reinstall, or a newly downloaded GitHub
clone for that alternative.
It checks every
allowed file and volume, contiguous part
numbers, counts, sizes, SHA256, the independent hash file, archive test,
decryption, extraction, private manifest and SQLite databases. LFS pointer text
is not archive content and fails the size/hash check. The verifier uses only
Python's standard library; the application venv need not exist yet. Despite its
`VerifyDownloaded` mode name, this operation works directly on the retained folder
and makes no GitHub call. It does not require a temporary repository to exist.
Run this helper from the cloned source's `scripts/` directory as shown; its
source/runtime path checks depend on that location.

```powershell
$RecoveryPython = (py -3.12 -c "import sys; print(sys.executable)").Trim()
if ($LASTEXITCODE -ne 0) { throw 'Python 3.12 is unavailable.' }
powershell.exe -NoProfile -ExecutionPolicy Bypass -File (Join-Path $SourceRoot 'scripts/prepare_encrypted_recovery.ps1') `
    -Mode VerifyDownloaded -RepositoryDirectory $BackupClone `
    -SevenZipExecutable $SevenZip -PythonExecutable $RecoveryPython `
    -ExtractionDirectory $Recovered
if ($LASTEXITCODE -ne 0) { throw 'Retained encrypted recovery verification failed.' }
```

Enter the password only at the local 7-Zip console prompt. The helper never
passes the actual password in arguments. Do not enable transcripts or redirect decrypted archive listings
into material uploaded to GitHub. The internal `manifest.json` and
`backup-manifest.json` can contain private filenames, original roots and detailed
hashes; keep them inside the private recovery folder.

### Verify extracted private data before using it

The archive root contains the complete backup manifest and labelled data
directories. The preceding verifier checks every recorded private file, not only
a representative sample, including all 17 SQLite databases and historical WAL
state. Its safe `remote-verification.local.json` result is written beside the
backup folder; that filename records the chosen input verification, rather than
proving where the input was downloaded. Record fresh OneDrive download provenance
separately in the safe final evidence; no sharing URL or access token belongs in Git.
Keep the decrypted checkpoint private.
For a separate read-only recheck:

```powershell
$PrivateCheckpoint = $Recovered
& $RecoveryPython (Join-Path $SourceRoot 'scripts/verify_private_recovery.py') --backup-directory $PrivateCheckpoint
if ($LASTEXITCODE -ne 0) { throw 'Private backup verification failed.' }
```

Confirm the internal manifest represents both runtime labels, their databases,
the expected durable queues, private configuration, media and learned model
state. Check a representative uploaded file locally without publishing its name
or contents. Verify the additional-private label contains the historical Docker
disk when `included.docker_vhdx` is true. No ALFRED process should be started from
this extraction directory. A failed integrity check blocks startup and cleanup;
preserve the original encrypted download and extracted snapshots before repair.

### Map each runtime profile to its new location

The old active data root was `F:\ALFRED`, while the old Git root was also
`F:\ALFRED`. The new example clone is `F:\ALFRED\alfred_ai`. Restore by label and
chosen new location; do not blindly reuse absolute paths from the old manifest.

| Internal label | Original role | New example destination |
|---|---|---|
| `repository-runtime` | Source/default native data | `$SourceRoot` |
| `external-runtime-01` | Packaged/native profile | `$env:LOCALAPPDATA\ALFRED` |
| `external-runtime-02` | Historical first-start native profile with retained state | `$env:LOCALAPPDATA\ALFRED_RECOVERED_HISTORY\external-runtime-02` |
| `additional-private-00` | Historical Docker data disk | `%LOCALAPPDATA%\ALFRED_RECOVERED_DOCKER`, pending compatibility review |
| Remaining `additional-private-*` | Historical cleanup/pre-update backups, private validation inputs and earlier operator snapshots | `$env:LOCALAPPDATA\ALFRED_RECOVERED_HISTORY\<label>` |

Confirm the labels against the internal `sources` table before copying. Extra
runtime or additional-private labels require their own explicit mapping. Any
`configured-state/ALFRED_REGISTRY_PATH` or `configured-state/ALFRED_PERSONALITY_PATH`
data needs its configuration path updated privately to the selected new location.
Do not merge the two profile databases or replace one profile's key with another.
The real pre-wipe inventory found the historical first-start profile, private
cleanup/pre-update snapshots, unique validation inputs and six older operator
backup directories. Preserve their reviewed selection as well as the two main
profiles. Their detailed original paths are in the encrypted internal manifest.
Keep historical snapshots and their signing-key containers separate; do not
start them, merge their databases or automatically overwrite a current profile.

Use fresh target data locations, before bootstrap creates secret files. Refuse
to overwrite an existing private database or `config/native.env`. Copy labelled
runtime contents with directory structure preserved; `/E` below does not delete
destination files and must not be changed to `/MIR` or `/PURGE`.

```powershell
$FrozenRoot = Join-Path $env:LOCALAPPDATA 'ALFRED'
foreach ($Target in @($SourceRoot, $FrozenRoot)) {
    if ((Test-Path -LiteralPath (Join-Path $Target 'db.sqlite3')) -or
        (Test-Path -LiteralPath (Join-Path $Target 'config/native.env')) -or
        (Test-Path -LiteralPath (Join-Path $Target 'config/local.env')) -or
        (Test-Path -LiteralPath (Join-Path $Target '.env'))) {
        throw 'A target already contains private data; review it before restoring.'
    }
}
robocopy (Join-Path $PrivateCheckpoint 'repository-runtime') $SourceRoot /E /COPY:DAT /DCOPY:DAT /R:1 /W:1 /NFL /NDL /NP
if ($LASTEXITCODE -ge 8) { throw 'Source runtime copy failed.' }
robocopy (Join-Path $PrivateCheckpoint 'external-runtime-01') $FrozenRoot /E /COPY:DAT /DCOPY:DAT /R:1 /W:1 /NFL /NDL /NP
if ($LASTEXITCODE -ge 8) { throw 'Frozen runtime copy failed.' }
$Internal = Get-Content -LiteralPath (Join-Path $PrivateCheckpoint 'manifest.json') -Raw | ConvertFrom-Json
$Mappings = @{'repository-runtime'=$SourceRoot; 'external-runtime-01'=$FrozenRoot}
$HistoryRoot = Join-Path $env:LOCALAPPDATA 'ALFRED_RECOVERED_HISTORY'
New-Item -ItemType Directory -Path $HistoryRoot -ErrorAction Stop | Out-Null
Copy-Item -LiteralPath (Join-Path $PrivateCheckpoint 'manifest.json') -Destination (Join-Path $HistoryRoot 'manifest.json')
$HistoricalLabels = Get-ChildItem -LiteralPath $PrivateCheckpoint -Directory | Where-Object {
    $_.Name -match '^additional-private-(?!00$)\d+$|^external-runtime-(?!01$)\d+$'
}
foreach ($HistoricalLabel in $HistoricalLabels) {
    $HistoricalTarget = Join-Path $HistoryRoot $HistoricalLabel.Name
    robocopy $HistoricalLabel.FullName $HistoricalTarget /E /COPY:DAT /DCOPY:DAT /R:1 /W:1 /NFL /NDL /NP
    if ($LASTEXITCODE -ge 8) { throw 'Historical private recovery copy failed.' }
    $Mappings[$HistoricalLabel.Name] = $HistoricalTarget
}
foreach ($File in $Internal.files) {
    $Segments = $File.backup_path -split '/',2
    if ($Mappings.ContainsKey($Segments[0])) {
        $DestinationFile = Join-Path $Mappings[$Segments[0]] $Segments[1]
        if ((Get-FileHash -LiteralPath $DestinationFile -Algorithm SHA256).Hash.ToLowerInvariant() -ne $File.sha256) {
            throw 'Restored profile file differs from the verified snapshot.'
        }
    }
}
$BeforeMigration = Join-Path $RecoveryRoot 'before-migration'
New-Item -ItemType Directory -Path $BeforeMigration -ErrorAction Stop | Out-Null
Copy-Item -LiteralPath (Join-Path $SourceRoot 'db.sqlite3') -Destination (Join-Path $BeforeMigration 'source-db.sqlite3')
Copy-Item -LiteralPath (Join-Path $FrozenRoot 'db.sqlite3') -Destination (Join-Path $BeforeMigration 'frozen-db.sqlite3')
```

Retain the hash-verified extracted checkpoint unchanged as the full rollback
copy, including queues and configuration. Verify destination file hashes against
the corresponding manifest entries before using either profile. Review restored
configuration privately for old absolute paths. Do not copy `.venv`, build/dist,
ordinary logs, generated static output, browser profiles or IDE/tool caches.

Keep the historical VHDX offline until its contents and Docker/WSL compatibility
are understood. Do not overwrite a newly initialized Docker data disk or attach
the recovered disk read/write as a guess. Install Docker/WSL only if recovery of
the historical Compose data is actually needed; preserve the verified VHDX while
using a separate copy for inspection. It is separate from native SQLite startup.
Copy it out of the disposable extraction folder before that folder can be
cleaned up, keeping a permanent private retained copy:

```powershell
if ($Public.included.docker_vhdx) {
    $RetainedDockerRoot = Join-Path $env:LOCALAPPDATA 'ALFRED_RECOVERED_DOCKER'
    if (Test-Path -LiteralPath $RetainedDockerRoot) { throw 'Review the existing retained Docker destination.' }
    New-Item -ItemType Directory -Path $RetainedDockerRoot -ErrorAction Stop | Out-Null
    $RecoveredDisk = Join-Path $PrivateCheckpoint 'additional-private-00/ext4.vhdx'
    $RetainedDisk = Join-Path $RetainedDockerRoot 'ext4.vhdx'
    Copy-Item -LiteralPath $RecoveredDisk -Destination $RetainedDisk -ErrorAction Stop
    if ((Get-FileHash -LiteralPath $RecoveredDisk -Algorithm SHA256).Hash -ne
        (Get-FileHash -LiteralPath $RetainedDisk -Algorithm SHA256).Hash) { throw 'Retained Docker disk hash mismatch.' }
}
```

If the disk is required to recover historical records, complete that recovery
and validate those records before declaring the recovery complete. An unread,
unclassified Docker disk is not evidence that historical data is unnecessary.

### Fresh environment, reviewed migrations and launch

Create a fresh application environment using the retained source instructions.
The setup script preserves restored configuration and refuses a retained database
without its signing-key file. **Do not use `-MigrateFresh` for a restored profile.**

```powershell
Set-Location $SourceRoot
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\scripts\setup_windows.ps1 -DataDirectory $SourceRoot
if ($LASTEXITCODE -ne 0) { throw 'Restored source setup failed.' }
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\scripts\setup_windows.ps1 -DataDirectory $FrozenRoot
if ($LASTEXITCODE -ne 0) { throw 'Restored frozen-profile setup failed.' }
```

With ALFRED stopped, inspect pending migrations for each restored profile before
first startup. This uses the same native configuration and lock helpers as the
launcher; it does not change the database.

```powershell
@'
from contextlib import ExitStack
from pathlib import Path
import sys
from alfred_native import InstanceLock, configure
data = Path(sys.argv[1]).resolve()
with ExitStack() as locks:
    locks.enter_context(InstanceLock(data, 'instance.lock'))
    locks.enter_context(InstanceLock(data, 'worker.lock'))
    configure(data)
    from django.core.management import call_command
    call_command('check')
    call_command('migrate', plan=True, interactive=False)
'@ | .\.venv\Scripts\python.exe - $SourceRoot
if ($LASTEXITCODE -ne 0) { throw 'Migration review failed.' }
```

Repeat for `$FrozenRoot`. Review the migration plan against the recorded
engineering checkpoint; retained operator databases had not yet received all
source currency migrations before reinstall preparation. Keep the pre-migration
copy and do not substitute missing data with a fresh empty database. Native
startup applies pending migrations. Launch one profile at a time and verify it
before moving to the next:

```powershell
.\.venv\Scripts\python.exe alfred_native.py start --data-dir $SourceRoot
.\.venv\Scripts\python.exe alfred_native.py status --data-dir $SourceRoot
# Verify application records locally, then stop gracefully.
.\.venv\Scripts\python.exe alfred_native.py stop --data-dir $SourceRoot
```

Check users, accounts, transactions/expenses, budgets, loans, investments,
documents, Travel plans, private media, learned state and queue/runtime health
against expected pre-wipe records. A successful process start alone does not prove
finance recovery. Keep the two profiles separate. Existing OAuth/provider
credentials may require interactive renewal even when their encrypted state was
restored; verify encrypted credentials can be read without publishing them.

### Rebuild native application and reinstall agents

Rebuild from recovered source and the fresh venv; do not reuse old build/dist
folders or an older release as the current checkpoint. Use a new output path:

```powershell
.\.venv\Scripts\python.exe -m PyInstaller packaging/ALFRED.spec --noconfirm --distpath artifacts/releases/restored-build --workpath build
if ($LASTEXITCODE -ne 0) { throw 'Native rebuild failed.' }
.\.venv\Scripts\python.exe scripts/verify_packaged_launcher.py --bundle artifacts/releases/restored-build/ALFRED
if ($LASTEXITCODE -ne 0) { throw 'Rebuilt native package verification failed.' }
& '.\artifacts\releases\restored-build\ALFRED\ALFRED.exe' start --data-dir $FrozenRoot
& '.\artifacts\releases\restored-build\ALFRED\ALFRED.exe' status --data-dir $FrozenRoot
# Verify the recovered profile, worker and important data, then stop gracefully.
& '.\artifacts\releases\restored-build\ALFRED\ALFRED.exe' stop --data-dir $FrozenRoot
```

Follow [Windows packaging](NATIVE_WINDOWS.md#standalone-windows-package) for additional package/release
validation and optional installer creation. Reinstall Codex, Claude Code,
Graphify, gstack, Ponytail and skills CLI using
[agent tooling recovery](https://github.com/sourabh48/alfred_ai/blob/5cfb84d5f77d68ed1988fc01281c3304501d988a/artifacts/reinstall/AGENT_TOOLS_REINSTALL.md).
Canonical project-local skills arrive with the source clone. Global caches and
old host-specific junctions are not restore dependencies.

### Historical signing-key recovery and rotation

The historical public signing key is compromised. Preserve any needed fallback
only inside the encrypted recovery archive/private configuration until every
encrypted historical value can be recovered. Do not promote it to the new active
key or leave indefinite dependence undocumented. After successful recovery,
identify every signing/encryption use, establish a new active key, decrypt with
the required old/fallback key, re-encrypt with the new key, verify records and
then retire the compromised fallback. Keep a protected rollback checkpoint
through verification. Rotate affected external credentials when applicable and
assess public Git history/older-package remediation separately. Never retire a
key destructively before proving all protected data can be read and re-encrypted.

### Delete the temporary remote repository only after verified recovery

This section applies only to the optional GitHub backup method. No temporary
GitHub repository exists for OneDrive or pendrive recovery, so there is no remote
GitHub repository to delete and no GitHub-deletion gate for those methods.

Keep the temporary GitHub repository until downloaded hashes and decryption,
SQLite integrity, application records/finance, media, source Git, rebuilt native
runtime and required tooling have all been verified. Resolve the signing-key
recovery/rotation requirements before discarding their only protected copy.
**Ask the user for explicit deletion confirmation at that time.** The pre-wipe
request does not authorize deletion before those gates or replace that later
confirmation. Deleting a local clone does not delete the GitHub repository.

After explicit confirmation, use the actual recorded temporary repository name:

```powershell
gh repo view $BackupRepository --json nameWithOwner,visibility
# Confirm this is the temporary private recovery repository, never alfred_ai.
# If the CLI needs delete_repo scope, authenticate its normal interactive flow:
# gh auth refresh --scopes delete_repo
gh repo delete $BackupRepository
if ($LASTEXITCODE -ne 0) { throw 'Remote backup repository deletion failed.' }
$AuthenticatedOwner = (gh api user --jq .login).Trim()
if ($LASTEXITCODE -ne 0 -or $AuthenticatedOwner -ne 'sourabh48') { throw 'Owner authentication must work before deletion verification.' }
gh repo view sourabh48/alfred_ai --json nameWithOwner
gh api "repos/$BackupRepository"
# Expected: HTTP 404, while authentication and permanent-source access above work.
```

Check the web interface as well if deletion/access is ambiguous. An authentication
failure is not evidence of deletion. Record successful remote deletion.

### Retain the OneDrive or pendrive backup until ALFRED recovery is verified

Keep the encrypted OneDrive folder or USB backup until SQLite integrity, finance/data records,
documents/media, Travel state, both required runtime profiles, native queue,
source Git and the rebuilt native runtime are verified after reinstall. Resolve
the compromised-key recovery/rotation requirements before discarding their only
protected copy. Obtain the user's explicit confirmation before erasing this
retained backup.

Only after recovery is proven and retained application copies verified should
reviewed local encrypted clones, extraction/staging and verification folders be
removed. For the optional GitHub method, also require confirmed remote deletion
as described above. First verify that every required historical
profile, operator backup and private validation input has a retained hash-checked
copy outside those temporary folders, along with its private original-path map.
Do not discard a historical key or snapshot merely because the main profile
starts. Resolve each absolute folder and confirm it is
the intended temporary recovery directory before recursive deletion; never run
cleanup against the source checkout, active runtime profiles or their sole
remaining private-data copy.

## Windows reinstall checklist

_Moved from `docs/WINDOWS_REINSTALL_CHECKLIST.md` on 2026-12-03._

### Current gate — 2026-10-15

Main source: F:/ALFRED/alfred_ai at 3932f391; data: F:/ALFRED/restored-runtime. M15 deployment/push completed. Local restoration passed; HDD copy is user reported and independent device-loss recovery is UNVERIFIED. Windows wipe is not authorized/certified by the M15-only waiver. Cancelled passphrase workflows remain cancelled.

Use the newest actual manifest and [four recovery gates](ACCEPTANCE.md#alfred-end-to-end-product-acceptance); verify keys outside the old profile, authentic disposable restoration, financial/family ownership and durable coverage. Keep all backups. Current source checks use master, not the old native-hardening branch. Dated 17-DB/OneDrive paths/counts/prompts below are historical for their archive, not a new recovery plan.

### Historical pre-reinstall checklist

This checklist covers preparation before complete PC cleanup. `F:\ALFRED` is the actual checkout. The user reports uploading the prepared encrypted Desktop bundle to OneDrive; cloud recovery remains unverified. Follow `WINDOWS_ENCRYPTED_RECOVERY.md` and do not wipe until permanent source and the chosen retained backup pass verification. A pendrive or PRIVATE GitHub/LFS repository remains an alternative.

### Before reinstall

- [ ] All intended source, migrations, templates, static assets, tests, dependencies, CI, scripts and project-local skills are committed.
- [ ] Git working tree is clean or every remaining item is understood; `git status` and `git diff --check` pass.
- [ ] Latest branch commit is pushed; `git ls-remote origin refs/heads/codex/native-runtime-hardening-20260918` equals `git rev-parse HEAD`.
- [ ] Current tracked tree has no real secrets, private documents, databases, tokens, profiles, logs or runtime backups.
- [ ] No required source exists only on the old Windows installation; an isolated source/dependency rebuild has passed.
- [ ] Temporary staging is outside source; the complete Desktop handoff bundle is retained in OneDrive or on the pendrive. Private runtime data remains AES-256/header-encrypted; permanent source remains source-only. A Desktop-only copy will be erased; a local sync cache is not cloud-download proof.
- [ ] ALFRED writers are stopped cleanly; both `F:\ALFRED` and `%LOCALAPPDATA%\ALFRED` private state are backed up.
- [ ] Any historical Docker/WSL data is accounted for; an inactive Compose configuration is not proof its former data never existed.
- [ ] Private local config and original native secret keys are included; do not replace keys for an existing database.
- [ ] Internal detailed manifest is encrypted; safe public manifest and every archive-part SHA256 are complete. Original/copied databases pass integrity checks.
- [ ] For OneDrive, download the whole folder through its normal web Download command into a new `C:\ALFRED_ONEDRIVE_REMOTE_VERIFY` folder outside OneDrive sync, Desktop and original staging. Preserve any downloaded ZIP and extract into a fresh folder with trusted tools, rejecting absolute/traversal/reparse entries. The actual fresh download passes hashes, interactive archive decryption/test, extraction, all internal file hashes and all 17 SQLite checks. A reported upload alone is insufficient.
- [ ] For the pendrive alternative, read and verify the actual device copy through the same checks. For the optional GitHub alternative, require PRIVATE visibility, complete LFS upload and a fresh remote download passing those checks. Reuse `prepare_encrypted_recovery.ps1 -Mode VerifyDownloaded` against the selected retained copy.
- [ ] Strong archive password is recoverable OFF this PC and was never placed in chat, Git, scripts, arguments or logs.
- [ ] Independent password manager/secret source is accessible without this Windows installation. Do not put secret values into Git.
- [ ] GitHub sign-in/2FA/recovery or SSH-key recovery is available independently. Active CLI authentication on this machine is insufficient.
- [ ] For OneDrive, Microsoft-account login, 2FA/recovery and recovery email are independently recoverable after the wipe; obtain YES/NO confirmation only. GitHub confirmations do not establish Microsoft-account recovery.
- [ ] Agent tools and their versions, global/project paths and reinstall verification commands are documented in `artifacts/reinstall/AGENT_TOOLS_REINSTALL.md`.
- [ ] Windows installation media and required drivers are available independently.
- [ ] Target cleanup disks are known. Keep the verified OneDrive backup until post-Windows data/source/native recovery is proven. If using the pendrive, safely eject/disconnect it before wiping and do not reformat it into installation media. For the optional GitHub method, retain its remote repository until recovery and later explicit deletion confirmation.
- [ ] `artifacts/reinstall/PRE_REINSTALL_FINAL_STATUS.md` explicitly reports a completed gate and `SAFE TO REINSTALL WINDOWS = YES`.

Useful final read-only commands:

```powershell
git status
git diff --check
git rev-parse HEAD
git ls-remote origin refs/heads/codex/native-runtime-hardening-20260918
```

The plaintext staging script requires an explicit destination outside Git. Follow its quiescence instructions. Local staging and the Desktop bundle are temporary; only verification from a fresh OneDrive download, the retained pendrive or the optional GitHub remote download proves the selected recovery path.

### After reinstall

Use `docs/WINDOWS_ENCRYPTED_RECOVERY.md` and `docs/WINDOWS_SETUP.md`. No post-Windows restore steps are executed during this preparation task.
