r"""Windows entry point for ALFRED's local web server and durable task queue.

Source: .venv\Scripts\python.exe alfred_native.py start
Packaged: ALFRED.exe [start|stop|status] [--data-dir PATH] [--no-browser]
"""
from __future__ import annotations

import argparse
import json
import logging
import os
from pathlib import Path
import sqlite3
from contextlib import closing
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
import uuid
from alfred_private_storage import PrivateStorageUnavailable, private_directory


FROZEN = getattr(sys, "frozen", False)
ASSETS = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent))


def data_directory(value=None):
    if value or os.environ.get("ALFRED_DATA_DIR"):
        return Path(value or os.environ["ALFRED_DATA_DIR"]).expanduser().resolve()
    if FROZEN:
        return Path(os.environ.get("LOCALAPPDATA", Path.home())) / "ALFRED"
    return Path(__file__).resolve().parent


def runtime_directory(data):
    private_directory(data)
    path = data / "artifacts" / "native"
    return private_directory(path)


def _status_folder(data):
    """The same folder for finding or stopping an ALFRED that already runs: other people being able to read it is a reason not
    to start, never a reason why ALFRED could not be stopped, updated or uninstalled."""
    try:
        return runtime_directory(data)
    except PrivateStorageUnavailable:
        path = data / "artifacts" / "native"
        if not path.is_dir():
            raise
        return path


def write_json(path, payload):
    temporary = path.with_name(f"{path.name}.{uuid.uuid4().hex}.tmp")
    temporary.write_text(json.dumps(payload, indent=2), encoding="utf-8")
    # Windows readers/scanners can briefly deny replacement without denying writes.
    for attempt in range(6):
        try:
            os.replace(temporary, path)
            return
        except PermissionError:
            if attempt==5: raise
            time.sleep(0.05 * 2**attempt)


def read_state(data):
    try:
        return json.loads((_status_folder(data) / "runtime.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def running_state(data):
    state = read_state(data)
    port = state.get("port")
    if not isinstance(port, int) or not 1 <= port <= 65535:
        return None
    try:
        # Ignore machine proxy settings for the local control connection.
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        with opener.open(f"http://127.0.0.1:{port}/health/native/", timeout=2) as response:
            payload = json.load(response)
        if payload.get("status") == "ok" and payload.get("instance") == state.get("instance"):
            return state
    except (OSError, ValueError):
        pass
    return None


def child_command(command, data, *extra):
    prefix = [sys.executable] if FROZEN else [sys.executable, str(Path(__file__).resolve())]
    return [*prefix, command, "--data-dir", str(data), *extra]


def fresh_log(path, largest=5_000_000):
    """A log that has grown large becomes the one old copy. shortcut: checked when its program starts, so one very long run can pass it."""
    try:
        if path.stat().st_size > largest:
            os.replace(path, path.with_name(f"{path.stem}.old.log"))
    except OSError:  # not there yet, or still open in a program that is ending
        pass
    return path


def spawn(command, data, *extra):
    log = fresh_log(runtime_directory(data) / ("worker.log" if command == "worker" else "server.log"))
    flags = subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0
    with log.open("ab", buffering=0) as output:
        return subprocess.Popen(
            child_command(command, data, *extra), cwd=data, stdin=subprocess.DEVNULL,
            stdout=output, stderr=output, creationflags=flags,
        )


def configure(data):
    """Run before importing Django, the project, or any task module."""
    private_directory(data)
    runtime_directory(data)
    config = data / "config"
    private_directory(config)
    # Choose the backend before importing any alfred_ai module: its package
    # initializer otherwise starts Celery before native settings are selected.
    os.environ.update({
        "DJANGO_SETTINGS_MODULE": "alfred_ai.native_settings",
        "ALFRED_TASK_BACKEND": "huey",
        "ALFRED_LOCAL_RUNTIME": "true",
        "ALFRED_AUTO_TRAIN_ON_STARTUP": "false",
        "ALFRED_DATA_DIR": str(data),
        "ALFRED_REGISTRY_PATH": str(data / "ml_models" / "alfred" / "model_registry"),
    })
    import environ
    from alfred_ai.local_config import load_local_environment, native_secret_file
    load_local_environment(data)
    if getattr(sys, "frozen", False):  # ASSIST2-008: the installed app keeps downloaded voices with its data, not in the bundle
        os.environ.setdefault("ALFRED_SPEECH_MODEL_DIR", str(data / "ml_models" / "speech"))
    key = config / "native.env"
    kept = key.is_file() and "DJANGO_SECRET_KEY=" in key.read_text(encoding="utf-8", errors="replace")
    if not kept and (started_before(data) or ((data / "db.sqlite3").exists() and not os.environ.get("DJANGO_SECRET_KEY"))):
        raise StartRefused(restore_help(data, key, "The file with ALFRED's own key is missing or empty, and without it your sign-ins and saved connections "
                                                   "cannot be opened.", key_only=True))
    secret_file = native_secret_file(data)
    os.environ.pop("DJANGO_SECRET_KEY_FALLBACKS", None)
    environ.Env.read_env(secret_file, overwrite=True)
    if not os.environ.get("DJANGO_SECRET_KEY"):
        raise RuntimeError(f"Set DJANGO_SECRET_KEY in {secret_file}.")
    os.chdir(data)
    import django
    django.setup()


class InstanceLock:
    """An OS lock is released on process exit, including a crashed process."""
    def __init__(self, data, name="instance.lock"):
        self.file = (_status_folder(data) / name).open("a+b")

    def __enter__(self):
        try:
            return self._acquire()
        except Exception:
            self.file.close()
            raise

    def _acquire(self):
        self.file.seek(0)
        if os.name == "nt":
            import msvcrt
            if not self.file.read(1):
                self.file.write(b"0")
                self.file.flush()
            self.file.seek(0)
            msvcrt.locking(self.file.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl
            fcntl.flock(self.file, fcntl.LOCK_EX | fcntl.LOCK_NB)
        return self

    def __exit__(self, *_):
        self.file.close()


def parent_is_running(pid):
    if os.name == "nt":
        import ctypes
        from ctypes import wintypes
        kernel = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel.OpenProcess.argtypes = (wintypes.DWORD, wintypes.BOOL, wintypes.DWORD)
        kernel.OpenProcess.restype = wintypes.HANDLE
        kernel.WaitForSingleObject.argtypes = (wintypes.HANDLE, wintypes.DWORD)
        kernel.CloseHandle.argtypes = (wintypes.HANDLE,)
        handle = kernel.OpenProcess(0x00100000, False, pid)
        if not handle:
            return False
        try:
            return kernel.WaitForSingleObject(handle, 0) == 258  # WAIT_TIMEOUT: still alive
        finally:
            kernel.CloseHandle(handle)
    try:
        os.kill(pid, 0)
        return True
    except ProcessLookupError:
        return False


def worker(data, instance, parent_pid):
    # A surviving worker may still be finishing after its supervisor died.
    # Never recover claims while another consumer can still execute them.
    with InstanceLock(data, "worker.lock"):
        return consume(data, instance, parent_pid)


def consume(data, instance, parent_pid):
    os.environ["ALFRED_NATIVE_INSTANCE"] = instance
    configure(data)
    from alfred_ai import native_tasks  # noqa: F401 -- explicit task discovery for frozen builds
    from django.core.cache import cache
    from huey.contrib.djhuey import HUEY
    from huey.consumer import ConsumerStopped

    recovery = HUEY.storage.recover(HUEY.deserialize_task)
    write_json(runtime_directory(data) / "job-recovery.json", {"time": time.time(), **recovery})

    from apps.ml_engine.services import ai_lane  # AI speed S6: jobs wait while the owner chats
    alert_jobs = {"native_telegram_briefing", "native_travel_reminders"}

    @HUEY.pre_execute()
    def _lane_in(task):
        ai_lane.begin_job(ai_lane.ALERTS if task.name.rsplit(".", 1)[-1] in alert_jobs else ai_lane.BACKGROUND)

    @HUEY.post_execute()
    def _lane_out(task, task_value, exc):
        ai_lane.end_job()

    # A separate queue consumer with thread workers works on Windows.
    consumer = HUEY.create_consumer(workers=2, worker_type="thread", periodic=True)
    stop = runtime_directory(data) / f"worker-stop-{instance}"
    consumer.start()
    from alfred_ai.services import telegram_bot  # owner 2026-11-25; idle until a bot token is set
    telegram_bot.start_polling(lambda: not stop.exists() and parent_is_running(parent_pid))
    health_check = time.monotonic()
    try:
        while not stop.exists() and parent_is_running(parent_pid):
            cache.set("native:worker-heartbeat", {"instance": instance, "time": time.time()}, timeout=15)
            try:
                health_check = consumer.loop(health_check)
            except ConsumerStopped:
                break
    finally:
        # Complete in-flight tasks before closing. Queued tasks stay on disk.
        consumer.stop(graceful=True)
        cache.delete("native:worker-heartbeat")
        stop.unlink(missing_ok=True)


class StartRefused(RuntimeError):
    """ALFRED must not open this data; the message is shown to the person."""


def started_before(data):
    """A start fills the static folder only after the database and the key are in place, so both must exist from then on."""
    return any((data / "artifacts" / "native" / "static").glob("*"))


def restore_help(data, path, problem, key_only=False):
    """What is wrong, where the file is, and the restore commands that work today (docs/BACKUP_AND_RESTORE.md)."""
    text = f"{problem} ALFRED did not start. It changed and deleted nothing, and it will not repair or replace this file by itself.\nThe file: {path}\n\n"
    # The same places as auto_backup.nightly_folder() and backup_key.key_path(), which need Django; a finished check writes local-restore.json.
    backups = sorted(found.parent for found in (data.parent / f"{data.name}-backups" / "nightly").glob("*/local-restore.json"))
    key = data / "artifacts" / "backup-key" / "backup.key"
    if not backups or not key.is_file():
        return text + ("There is no backup on this PC that ALFRED can open. If you turned on backup to Cloudflare R2, follow \"Restore on a new PC after a loss\" in "
                       "https://github.com/sourabh48/alfred_ai/blob/master/docs/BACKUP_AND_RESTORE.md")
    restored = data.parent / f"{data.name}-restored-{backups[-1].name}"
    def line(*words):
        return "& " + " ".join(word if word.startswith("--") or word in ("restore", "start") else "'" + str(word).replace("'", "''") + "'" for word in map(str, words))
    program = [sys.executable] if FROZEN else [sys.executable, Path(__file__).resolve()]
    text += (f"To restore the newest backup on this PC ({backups[-1].name}), open PowerShell and run these two lines. The first puts the backup into a new folder; "
             "the second starts ALFRED from that folder.\n"
             f"{line(*program, 'restore', '--backup', backups[-1], '--key-file', key, '--restore', restored)}\n{line(*program, 'start', '--data-dir', restored)}\n\n"
             + ("When your totals are right, stop ALFRED, give the old folder another name and give the restored folder the old one's name. "
                "Until then the ALFRED shortcut opens the old folder.\n" if FROZEN else "")
             + "Anything recorded after that backup is not in it, so keep the old folder.")
    return text + (f" To keep your newest records instead, run only the first line, then copy {restored / 'config' / 'native.env'} to the place named above "
                   "and start ALFRED as usual." if key_only else "")


def check_database(data):
    """Refuse a damaged database, or one that is gone from a folder ALFRED has used: opening it would start an empty one."""
    path = data / "db.sqlite3"
    if not path.is_file() or not path.stat().st_size:
        if started_before(data):
            raise StartRefused(restore_help(data, path, "The database with your records is missing or empty."))
        return
    try:
        with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True, timeout=30)) as connection:
            sound = connection.execute("PRAGMA quick_check(1)").fetchone()[0] == "ok"
    except sqlite3.DatabaseError as error:
        if getattr(error, "sqlite_errorcode", 0) & 0xFF not in (sqlite3.SQLITE_CORRUPT, sqlite3.SQLITE_NOTADB):
            return  # busy or not readable right now is not damage; the start itself reports it
        sound = False
    if not sound:
        raise StartRefused(restore_help(data, path, "The database with your records is damaged."))
    jobs = data / "artifacts" / "native" / "jobs.sqlite3"
    try:
        if jobs.is_file():
            with closing(sqlite3.connect(jobs.as_uri() + "?mode=ro", uri=True, timeout=30)) as connection:
                sound = connection.execute("PRAGMA quick_check(1)").fetchone()[0] == "ok"
    except sqlite3.DatabaseError as error:
        sound = getattr(error, "sqlite_errorcode", 0) & 0xFF not in (sqlite3.SQLITE_CORRUPT, sqlite3.SQLITE_NOTADB)
    if not sound:
        raise StartRefused(f"ALFRED's list of background jobs is damaged, so ALFRED did not start. Your records are in another file and are not affected.\n"
                           f"The file: {jobs}\n\nMove it, and any {jobs.name}-wal and {jobs.name}-shm beside it, to another folder and start ALFRED again. "
                           "It makes a new list. A document that was still waiting to be read must be added again.")


UPGRADE_COPIES = 2


def before_upgrade(data, connection=None):
    """Refuse data a newer ALFRED has already changed, and copy the database before this ALFRED changes it (audit
    2026-12-22). A copy stays ".pending" until the upgrade finishes, so retries of a failed one keep the original."""
    from django.db.migrations.executor import MigrationExecutor
    if connection is None:
        from django.db import connection
    executor = MigrationExecutor(connection)
    newest, applied = {}, executor.loader.applied_migrations
    for app, name in executor.loader.disk_migrations:
        newest[app] = max(newest.get(app, ""), name[:4])
    if any(app in newest and name[:4].isdigit() and name[:4] > newest[app] for app, name in applied):
        raise StartRefused("A newer ALFRED has already updated this data, so this older one did not open it. Nothing was changed. "
                           "Install the newer ALFRED again.")
    folder = data / "artifacts" / "native" / "before-upgrade"
    if not applied or not executor.migration_plan(executor.loader.graph.leaf_nodes()) or list(folder.glob("*.pending.sqlite3")):
        return
    try:  # after a crash the old worker finishes its job first; it must not write while the data changes
        with InstanceLock(data, "worker.lock"):
            pass
    except OSError:
        raise StartRefused("ALFRED is still finishing its last job, so it did not update your data yet. Wait a few minutes and start ALFRED again.") from None
    private_directory(folder)
    made = folder / time.strftime("db-%Y%m%dT%H%M%SZ.pending.sqlite3", time.gmtime())
    part = made.with_suffix(".part")
    try:
        with closing(sqlite3.connect(data / "db.sqlite3", timeout=30)) as source, closing(sqlite3.connect(part)) as copy:
            source.backup(copy)
            if copy.execute("PRAGMA quick_check").fetchone()[0] != "ok":
                raise sqlite3.DatabaseError("the copy did not pass its check")
        os.replace(part, made)
    except (OSError, sqlite3.Error) as error:
        part.unlink(missing_ok=True)
        raise StartRefused(f"ALFRED could not copy your data before updating it, so it changed nothing ({error}). "
                           "Free some disk space and start ALFRED again.") from error


def upgrade(data):
    from django.core.management import call_command
    try:
        call_command("migrate", interactive=False, verbosity=1)
    except Exception as error:
        kept = sorted((data / "artifacts" / "native" / "before-upgrade").glob("*.pending.sqlite3"))
        if not kept:  # a first start: there were no records to copy
            raise
        raise StartRefused(
            f"ALFRED could not finish updating your data, so it did not start. Your records as they were before the update are safe in this file:\n{kept[-1]}\n\n"
            "Start ALFRED again first; it goes on where it stopped. If it fails again, go back to the version you had:\n"
            f"1. Move db.sqlite3, db.sqlite3-wal and db.sqlite3-shm from {data} together to another folder. The last two may not be there.\n"
            "2. Copy the file named above into that folder's old place and name it db.sqlite3.\n"
            "3. Install the older ALFRED again and start it.") from error


def after_upgrade(data):
    folder = data / "artifacts" / "native" / "before-upgrade"
    for made in folder.glob("*.pending.sqlite3"):
        os.replace(made, made.with_name(made.name.replace(".pending", "")))
    for old in sorted(folder.glob("db-*Z.sqlite3"))[:-UPGRADE_COPIES]:
        old.unlink()


def collect_pages(data):
    """Django keeps a collected file that is newer than the program's own. After going back to an older ALFRED that would show
    the newer version's pages, so another build marks them all old; nothing is deleted."""
    from django.core.management import call_command
    build, seen = Path(sys.executable).parent / "build-provenance.json", data / "artifacts" / "native" / "static-build.json"
    wanted = build.read_text(encoding="utf-8") if FROZEN and build.is_file() else ""
    if wanted and (not seen.is_file() or seen.read_text(encoding="utf-8") != wanted):
        for path in (data / "artifacts" / "native" / "static").rglob("*"):
            if path.is_file():
                os.utime(path, (86400, 86400))
    call_command("collectstatic", interactive=False, verbosity=0)
    if wanted:
        seen.write_text(wanted, encoding="utf-8")


def queued(ask, seconds=60):
    """Put the start-up job on the queue. Another program can hold the queue for a moment, for example a backup."""
    deadline = time.monotonic() + seconds
    while True:
        try:
            return ask()
        except sqlite3.OperationalError:
            if time.monotonic() > deadline:
                raise StartRefused("Another program is using ALFRED's list of background jobs. Wait a minute and start ALFRED again.") from None
            time.sleep(0.5)


def first_answer(probe, child, respawn, seconds=90, pause=5):
    """Wait for the worker's first answer. After a crash the old worker may still hold the queue for a few seconds, so a new
    one that stopped at once is started again instead of waiting the whole time for nothing."""
    def answer():
        try:
            return probe.get()
        except sqlite3.OperationalError:  # the worker is writing to the queue right now: ask again
            return None

    deadline = time.monotonic() + seconds
    while (result := answer()) is None:
        if time.monotonic() > deadline:
            raise StartRefused("ALFRED's background worker did not start. Wait a minute and start ALFRED again; the reason is in worker.log.")
        if child.poll() is not None:
            time.sleep(pause)
            child = respawn()
        time.sleep(0.2)
    return result, child


def serve(data, port):
    try:
        lock = InstanceLock(data)
        lock.__enter__()
    except OSError:
        print("ALFRED is already starting or running for this data folder.")
        return 0
    runtime = runtime_directory(data)
    instance = uuid.uuid4().hex
    os.environ["ALFRED_NATIVE_INSTANCE"] = instance
    state = {"instance": instance, "pid": os.getpid(), "status": "starting", "port": port}
    write_json(runtime / "runtime.json", state)
    child = server = tray = https = None
    configured = False
    try:
        check_database(data)
        configure(data)
        before_upgrade(data)
        configured = True
        from django.core.management import CommandError, call_command
        from django.core.wsgi import get_wsgi_application
        from alfred_ai.services.native_web import create_native_server
        from alfred_ai.services.upload_limits import clear_abandoned_uploads
        from alfred_ai.tasks import production_probe_task

        with closing(sqlite3.connect(data / "db.sqlite3", timeout=30)) as connection:
            connection.execute("PRAGMA journal_mode=WAL")
        upgrade(data)
        after_upgrade(data)
        try:
            call_command("prune_private_memory", verbosity=0)
        except CommandError as error:  # chat memory never keeps the money records shut; the daily job tries again
            print(error, flush=True)
        clear_abandoned_uploads()
        call_command("sync_private_memory", seconds=5, verbosity=0)
        call_command("checkpoint_knowledge_hub", seconds=2, verbosity=0)
        collect_pages(data)
        child = spawn("worker", data, "--instance", instance, "--parent-pid", str(os.getpid()))
        # This is an actual queued task, not eager execution or a process ping.
        probe = queued(lambda: production_probe_task.delay(instance))
        result, child = first_answer(probe, child, lambda: spawn("worker", data, "--instance", instance, "--parent-pid", str(os.getpid())))
        if result.get("probe_id") != instance:
            raise RuntimeError("The background worker did not return the startup probe.")
        application = get_wsgi_application()
        for candidate in range(port, min(port + 20, 65536)):
            try:
                server = create_native_server(application, candidate)
                state["port"] = candidate
                break
            except OSError as error:
                if getattr(error, "winerror", None) not in (10048, 10013) and error.errno != 98:
                    raise
        if server is None:
            raise StartRefused(f"Other programs are using every port ALFRED tried ({port} to {candidate}). Your data was not changed. "
                               "Close them or restart the PC, then start ALFRED again.")
        thread = threading.Thread(target=server.run, name="alfred-web", daemon=True)
        thread.start()
        state.update(status="running", worker_pid=child.pid, started_at=time.time())
        write_json(runtime / "runtime.json", state)
        print(f"ALFRED is ready at http://127.0.0.1:{state['port']}/", flush=True)
        from alfred_ai.services import alfred_link
        from alfred_tray import open_app_window
        from apps.ml_engine.services import alarm_clock
        alarm_clock.start(lambda: open_app_window(f"http://127.0.0.1:{state['port']}/"))  # ASSIST2-025: alarms ring here
        alfred_link.boot(state["port"])  # ALFRED Link (phone access from anywhere) only if the owner turned it on
        from django.conf import settings
        if getattr(settings, "ALFRED_LAN_ACCESS", False):
            from alfred_ai.services.native_web import lan_addresses
            state["lan_urls"] = [f"http://{address}:{state['port']}/" for address in lan_addresses()]
            write_json(runtime / "runtime.json", state)
            print("On your home Wi-Fi: " + (", ".join(state["lan_urls"]) or "no private network address found"), flush=True)
            from alfred_ai.services import local_tls
            https = local_tls.start(application)  # phones need HTTPS for notifications and app install
            if https is not None:
                state["https_port"] = local_tls.running_port()
                state["lan_urls"] += [f"https://{address}:{state['https_port']}/" for address in lan_addresses()]
                write_json(runtime / "runtime.json", state)
                print(f"Phones (HTTPS, after installing ALFRED's certificate from Settings): port {state['https_port']}", flush=True)
        from alfred_tray import start_tray
        tray = start_tray(
            data, state, ASSETS,
            on_stop=lambda: (runtime / f"stop-{instance}").touch(),
            record=lambda payload: write_json(runtime / "tray.json", payload),
        )
        restarts = []
        while not (runtime / f"stop-{instance}").exists():
            if not thread.is_alive():
                raise RuntimeError("The local web server stopped unexpectedly.")
            if child.poll() is not None:
                restarts = [stamp for stamp in restarts if time.time() - stamp < 60]
                if len(restarts) >= 3:
                    raise RuntimeError("The background worker repeatedly stopped. See worker.log.")
                restarts.append(time.time())
                child = spawn("worker", data, "--instance", instance, "--parent-pid", str(os.getpid()))
                state["worker_pid"] = child.pid
                write_json(runtime / "runtime.json", state)
            time.sleep(0.5)
    except StartRefused as error:
        state["error"] = str(error)
        raise
    finally:
        def step(action, *args, **kwargs):  # one step that fails, for example on a full disk, must not skip the ones after it
            try:
                action(*args, **kwargs)
            except Exception:
                logging.exception("A shutdown step failed")

        def close_app_parts():
            from apps.ml_engine.services import alarm_clock
            step(alarm_clock.close)
            from alfred_ai.services import alfred_link
            step(alfred_link.stop)  # the public address stops answering with ALFRED

        state["status"] = "stopping"
        step(write_json, runtime / "runtime.json", state)
        if tray is not None:
            step(tray.mark_stopping)
        if configured:
            step(close_app_parts)
        if https is not None:
            step(https.shutdown)
            step(https.server_close)
        if server is not None:
            step(server.close)
            step(server.task_dispatcher.shutdown, timeout=30)
        if child is not None and child.poll() is None:
            step((runtime / f"worker-stop-{instance}").touch)
            child.wait()  # Do not cut off a running document import or model save.
        if configured:
            step(call_command, "sync_private_memory", seconds=5, verbosity=0)
            step(call_command, "checkpoint_knowledge_hub", seconds=2, verbosity=0)
        step((runtime / f"stop-{instance}").unlink, missing_ok=True)
        if tray is not None:
            step(tray.close)
        state["status"] = "stopped"
        step(write_json, runtime / "runtime.json", state)
        lock.__exit__()
    return 0


def start(data, port, open_browser):
    try:
        state = running_state(data)
        child = spawn("serve", data, "--port", str(port)) if state is None else None
    except (OSError, PrivateStorageUnavailable) as error:
        raise StartRefused(f"ALFRED cannot use its data folder {data}, so it did not start ({error}). "
                           "Check that the drive is connected and that you may write there, then start ALFRED again.") from error
    if state is None:
        deadline = time.monotonic() + 180
        while time.monotonic() < deadline:
            state = running_state(data)
            if state:
                break
            if child.poll() not in (None, 0):
                raise StartRefused(read_state(data).get("error") or f"ALFRED could not start. The reason is at the end of {runtime_directory(data) / 'server.log'}")
            if child.poll() == 0 and read_state(data).get("status") == "stopped":  # it met an ALFRED that was still stopping
                child = spawn("serve", data, "--port", str(port))
            time.sleep(0.5)
        if state is None:
            raise StartRefused(f"ALFRED is still starting, or still finishing its last jobs. Wait a few minutes and start it again; the details are in {runtime_directory(data) / 'server.log'}")
    url = f"http://127.0.0.1:{state['port']}/"
    print(f"ALFRED is running: {url}\nData folder: {data}")
    if open_browser:
        from alfred_tray import open_app_window
        open_app_window(url)
    return 0


def stop(data):
    state = read_state(data)
    # PIDs can be reused after a reboot. OS locks identify our processes;
    # an unrelated process with the old PID must never affect stop behaviour.
    try:
        inactive = InstanceLock(data)
        inactive.__enter__()
    except OSError:
        pass  # A supervisor owns the folder; ask it to stop below.
    else:
        try:
            try:
                with InstanceLock(data, "worker.lock"):
                    state["status"] = "stopped"
                    write_json(_status_folder(data) / "runtime.json", state)
            except OSError:
                print("The server has stopped; its background worker is finishing current work.")
                return 1
        finally:
            inactive.__exit__()
    if state.get("status") in ("starting", "running", "stopping") and state.get("instance"):
        (_status_folder(data) / f"stop-{state['instance']}").touch()
        deadline = time.monotonic() + 120
        while time.monotonic() < deadline:
            try:  # the locks, not the written status: a full disk can keep "stopped" from being written
                with InstanceLock(data), InstanceLock(data, "worker.lock"):
                    print("ALFRED stopped. Your data and queued jobs are saved.")
                    return 0
            except OSError:
                pass
            time.sleep(0.5)
        print("Shutdown requested. ALFRED will stop after its current jobs finish.")
        return 1
    print("ALFRED is not running for this data folder.")
    return 0


def main():
    if len(sys.argv) > 1 and sys.argv[1] == "--ocr-worker":
        from alfred_ai.services.ocr_process import run_frozen_worker
        return run_frozen_worker(sys.argv[2:])
    if sys.argv[1:2] == ["backup"]:  # an installed ALFRED has no scripts folder or Python: ALFRED.exe backup list / download / upload
        from scripts.cloud_backup import main as backup_main
        return backup_main(sys.argv[2:])
    if sys.argv[1:2] == ["restore"]:
        from scripts.release_recovery import main as restore_main
        return restore_main(sys.argv[2:])
    parser = argparse.ArgumentParser(description="ALFRED local Windows application",
                                     epilog="Backups: 'backup --help' and 'restore --help' (see docs/BACKUP_AND_RESTORE.md)")
    parser.add_argument("command", nargs="?", default="start", choices=("start", "stop", "status", "serve", "worker", "jobs", "retry-job"))
    parser.add_argument("--job-id", help="Interrupted job ID shown by the jobs command")
    parser.add_argument("--data-dir")
    parser.add_argument("--port", type=int, default=8000)
    parser.add_argument("--no-browser", action="store_true")
    parser.add_argument("--instance", default="")
    parser.add_argument("--parent-pid", type=int, default=0)
    args = parser.parse_args()
    if not 1 <= args.port <= 65535:
        parser.error("--port must be between 1 and 65535")
    data = data_directory(args.data_dir)
    if args.command in ("jobs", "retry-job"):
        configure(data)
        from alfred_ai import native_tasks  # noqa: F401
        from huey.contrib.djhuey import HUEY
        if args.command == "retry-job":
            if not args.job_id:
                parser.error("retry-job requires --job-id from the jobs command")
            HUEY.storage.retry_review(args.job_id, HUEY.deserialize_task)
            print("Reviewed job queued for another attempt.")
        else:
            print(json.dumps(HUEY.storage.review_jobs(HUEY.deserialize_task), indent=2))
        return 0
    if args.command == "serve":
        return serve(data, args.port)
    if args.command == "worker":
        if not args.instance or not args.parent_pid:
            parser.error("worker requires --instance and --parent-pid")
        return worker(data, args.instance, args.parent_pid)
    if args.command == "stop":
        return stop(data)
    if args.command == "status":
        state = running_state(data)
        print(json.dumps({"running": bool(state), "data_dir": str(data), "runtime": state or read_state(data)}, indent=2))
        return 0 if state else 1
    return start(data, args.port, not args.no_browser)


if __name__ == "__main__":
    for stream in (sys.stdout, sys.stderr):
        if stream is not None:  # a Windows account named in Hindi is in every path printed below; the old code page cannot write it
            stream.reconfigure(encoding="utf-8", errors="replace")
    try:
        if FROZEN and Path(sys.executable).stem == "ALFRED Launcher":
            from alfred_launcher import main as launcher_main
            raise SystemExit(launcher_main())
        raise SystemExit(main())
    except Exception as error:
        if isinstance(error, StartRefused) and "serve" not in sys.argv[1:2]:
            print(error, file=sys.stderr)  # the launcher shows this text in its window: the reason only, no Python details
        else:
            logging.exception("ALFRED failed")
        if FROZEN and sys.stderr is None:
            import ctypes
            ctypes.windll.user32.MessageBoxW(0, str(error), "ALFRED could not start", 0x10)
        raise SystemExit(1)
