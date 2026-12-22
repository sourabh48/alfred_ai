# Backup and restore

How to back up ALFRED and get it back after a problem or a lost PC. Pick the section for the runtime that holds your
data: the normal Windows app (native SQLite) or the optional Docker Compose profile.

Ground rules:

- Never overwrite a running data folder. Always restore into a new, empty folder and check it before using it.
- Keep every backup and key until a newer one is verified. Never export the key in plain text.
- Keep the backup key apart from the backups.
- The four recovery results (local backup, off-PC copy, portable key, device-loss restore) are separate.
  See the [recovery gate](ACCEPTANCE.md#recovery-gate).

## Windows app (native SQLite)

### What makes up your data

All of it lives in the data folder (`%LOCALAPPDATA%\ALFRED` for the installed app):

| Path | Contents |
| --- | --- |
| `db.sqlite3` (and any `-wal` / `-shm` sidecars) | Your records |
| `media/` | Documents, photos, reports and CVs |
| `ml_models/` | Trained models and their registry |
| `config/` | Local settings and secrets (keep them private) |
| `artifacts/native/jobs.sqlite3` | Queued background jobs |

The backup key is in `artifacts/backup-key/`. Keep it out of plain copies; its locked copy goes to Google Drive.

### Off-PC backup to Cloudflare R2 (owner decision 2026-11-19)

One-time setup:

1. Create a free Cloudflare account, an R2 bucket and an API token limited to that bucket (Object Read & Write).
   Put `ALFRED_MEMORY_R2_ACCOUNT_ID`, `ALFRED_MEMORY_R2_BUCKET`, `ALFRED_MEMORY_R2_ACCESS_KEY` and
   `ALFRED_MEMORY_R2_SECRET_KEY` in the data folder's `config/local.env`, plus `ALFRED_CLOUD_BACKUP_AUTHORIZED=true`.
   Never paste them in a chat.
2. In the Google Cloud project used for sign-in, turn on the Google Drive API and add the `drive.appdata` permission.
3. In ALFRED, open Settings > Backup key. Choose a passphrase of 12 or more characters that you keep on paper or
   in your head. Press "Make the key and lock it", then "Save the locked copy to Google Drive".

After that, ALFRED backs itself up every night:

- One archive of everything, made while ALFRED runs, encrypted with the backup key before it leaves the PC, then
  read back from R2 and hash-checked.
- R2 keeps the newest 7 nightly archives and the PC keeps the newest one. An older archive is removed only after a
  newer one is verified. Archives uploaded by hand are never touched.
- The bucket stays inside Cloudflare's free allowance: old nightly copies make room first, the newest verified one
  always stays, an archive that still does not fit is not uploaded, and tries are capped each month.
- Nothing runs until R2 is set up, cloud backup is turned on and the key's locked copy is saved off the PC.

A manual backup (stop ALFRED first):

```powershell
.venv\Scripts\python.exe scripts\cloud_backup.py --data-dir <data folder> upload --create --backup-dir <new backup folder> --key-file <data folder>\artifacts\backup-key\backup.key --recovery-copy-confirmed
```

`list` shows what is in the bucket.

### Restore on a new PC after a loss

1. Install ALFRED and start it with a new, empty data folder.
2. Sign in with Google, open Settings > Backup key, press "New PC: fetch the locked copy from Google Drive" and type
   the passphrase.
3. Open PowerShell in the ALFRED program folder. Put the R2 settings from the one-time setup in the new data folder's
   `config/local.env`, list the archives and download the newest into another new folder:

   ```powershell
   .\ALFRED.exe backup --data-dir <new data folder> list
   ```

   ```powershell
   .\ALFRED.exe backup --data-dir <new data folder> download --archive <sha256 from list> --key-file <new data folder>\artifacts\backup-key\backup.key --to <download folder>
   ```

4. Restore it into a third new folder:

   ```powershell
   .\ALFRED.exe restore --backup <download folder> --key-file <key file> --restore <restored data folder>
   ```

5. Start ALFRED with `--data-dir <restored data folder>`, sign in and check your totals before you adopt it.

From a source checkout, use `.venv\Scripts\python.exe scripts\cloud_backup.py` and `scripts\release_recovery.py` with the
same options.

### The copy made before an update

When a new version has to change the database, ALFRED first copies it to `artifacts/native/before-upgrade/` in the data
folder and keeps the newest two copies. If the copy cannot be made, nothing is changed and ALFRED says so. An older
version refuses data that a newer one has already changed. To go back, stop ALFRED, keep the current `db.sqlite3`
somewhere safe, put the copy in its place and install the older version. Anything recorded after the update is not in the copy.

### What the restore tool checks

`scripts/release_recovery.py` verifies the authenticated archive, restores into a new private staging folder and
checks file hashes, SQLite integrity and foreign keys, and row and schema snapshots. Only then does it publish the
folder you asked for.

- It refuses an existing destination, even one created at the same moment. Windows uses a non-replacing rename;
  Linux needs `renameat2(RENAME_NOREPLACE)`; other systems fail safely.
- If a restore fails, the destination stays absent and `<destination>.restore-incomplete-<nonce>` is kept as
  evidence. Do not start ALFRED from it or merge it. Retry into a new destination.
- A restore on the same PC with its DPAPI-protected key does not prove device-loss recovery.

### Plain local copy

1. Stop ALFRED and wait for shutdown to finish.
2. Copy the paths in the table above into a private backup folder outside the data folder. Include any
   `db.sqlite3-wal` / `-shm` sidecars, or use SQLite's backup API as the verification script does.
3. To restore, start ALFRED with `--data-dir` pointing at a new, empty folder holding the copy. Never mix an old
   copy into a newer folder or leave the newer database's sidecars beside the restored database.

Check the restored copy with the matching code version:

```powershell
.\.venv\Scripts\python.exe manage.py check
.\.venv\Scripts\python.exe manage.py migrate --check
```

If newer code needs migrations, keep a copy of the restored database before applying them.

### Check the app after any restore

Open `/health/live/`, sign in, and check the document center, expenses, credit reports, a retained file and Project
Details. Confirm background jobs resume. Record the date, backup used, command results and any missing files.

## Docker Compose profile (optional)

Use this only if your data lives in the optional PostgreSQL stack. Docker Desktop, Compose, the local environment
file, a running PostgreSQL service and the built web image are required.

```powershell
.\.venv\Scripts\python.exe scripts/local_stack_ops.py backup
.\.venv\Scripts\python.exe scripts/local_stack_ops.py backup --output-root 'E:\ALFRED-backups'
```

The helper pauses the web, worker and beat services while it captures:

| File | Contents |
| --- | --- |
| `database.dump` | PostgreSQL custom-format dump |
| `files.tar.gz` | The `media`, `ml_models` and `artifacts` volumes |
| `manifest.json` | Version, row counts, file sizes and hashes, completion and restart status |

- Backups default to `artifacts/backups/<UTC timestamp>-<suffix>/`. Plan a maintenance window; stop any other
  writers yourself and do not run two backups at once.
- Accept a backup only when the command succeeds and `manifest.json` has `complete: true` and
  `writers_resumed: true`. Incomplete folders are kept for diagnosis and cannot pass a restore check.

Test a backup without touching live data:

```powershell
.\.venv\Scripts\python.exe scripts/local_stack_ops.py restore-check 'E:\ALFRED-backups\<backup-directory>'
.\.venv\Scripts\python.exe scripts/local_stack_ops.py --env-file 'config\recovery.local.env' restore-check 'E:\ALFRED-backups\<backup-directory>'
```

The check verifies the manifest and checksums, rejects unsafe archive paths, restores into a temporary database
named `alfred_restore_check_<id>`, compares every table's row count and drops the temporary database.
`restore_check.json` must report `accepted: true` and `cleanup_complete: true`. Checksums catch accidental damage,
not a deliberately rewritten backup.

Limits:

- Keep a copy on a different disk. Store the environment file and secrets separately; the helper leaves them out.
- Redis queues, task results and cache are not included. Static files can be rebuilt with `collectstatic`.
- Uploads already removed by the retention policy cannot come back.
- No command overwrites the live database. A full recovery restores into an empty replacement stack, validates it,
  then switches over while the old stack stays stopped.
- Do not pipe a dump or archive through PowerShell text redirection or `Get-Content`.

## Older procedures

The October 2026 7-Zip recovery bundle (`scripts/prepare_encrypted_recovery.ps1`), its OneDrive and pendrive steps
and the Windows reinstall checklist are in
[the last version of this guide that held them](https://github.com/sourabh48/alfred_ai/blob/ef25bdcd26f231b9719b4daa7538d4073b543cdb/docs/BACKUP_AND_RESTORE.md#windows-recovery-from-the-encrypted-alfred-backup).
Use them only to open a bundle made by that script.
