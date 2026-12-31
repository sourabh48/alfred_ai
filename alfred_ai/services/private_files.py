"""Small settings files that the web server and the background worker, two separate processes, both read and write."""
import json
import os
import time
from contextlib import contextmanager
from pathlib import Path


@contextmanager
def locked(path, seconds=10):
    """One holder at a time for the lock file at path, across processes and threads. Windows frees it when a process ends."""
    deadline = time.monotonic() + seconds
    with open(path, "a+b") as handle:
        while True:
            handle.seek(0)
            try:
                if os.name == "nt":
                    import msvcrt
                    msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
                else:
                    import fcntl
                    fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except OSError:
                if time.monotonic() >= deadline:
                    raise TimeoutError("Another part of ALFRED is using this file.") from None
                time.sleep(0.05)
        try:
            yield
        finally:
            if os.name == "nt":
                handle.seek(0)
                msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)


def _patiently(work):
    """Windows can refuse a file for a moment while another process replaces or scans it."""
    for attempt in range(6):
        try:
            return work()
        except PermissionError:
            if attempt == 5:
                raise
            time.sleep(0.05 * 2**attempt)


def read_text(path):
    """The text, or None when there is no such file. Any other trouble is raised: a file that could not be read is not an empty one."""
    try:
        return _patiently(lambda: Path(path).read_text(encoding="utf-8"))
    except FileNotFoundError:
        return None


def replace_text(path, text):
    """The whole new text or the whole old one, also after a power cut."""
    path = Path(path)
    temporary = path.with_name(path.name + ".saving")
    with open(temporary, "w", encoding="utf-8") as handle:
        handle.write(text)
        handle.flush()
        os.fsync(handle.fileno())
    _patiently(lambda: os.replace(temporary, path))


def change_json(path, change):
    """Read the file's object, change it and save it as one step: another process cannot come in between. change gets {} when
    there is no such file, and may raise to leave it as it is. A damaged file is kept under another name; one that cannot be
    read at all stops the change."""
    path = Path(path)
    with locked(path.with_suffix(".lock")):
        try:
            data = json.loads(read_text(path) or "{}")
        except ValueError:
            set_aside(path)
            data = {}
        replace_text(path, json.dumps(change(data if isinstance(data, dict) else {})))


def set_aside(path):
    """Keep a damaged file under another name, so a new one can be started without losing it."""
    path = Path(path)
    _patiently(lambda: os.replace(path, path.with_name(f"{path.name}.damaged-{int(time.time())}")))
