"""A Windows notification-area icon owned by the running native supervisor.

Windows permits pystray's message loop on a dedicated thread:
https://pystray.readthedocs.io/en/latest/usage.html
"""
from __future__ import annotations

from hashlib import sha256
import logging
import os
from pathlib import Path
import subprocess
import threading
from urllib.parse import urlsplit
import webbrowser


def _edge():
    """Microsoft Edge ships with Windows 10 and 11; per-machine first, then a per-user install."""
    if os.name != "nt":
        return None
    for base in (os.environ.get("ProgramFiles(x86)"), os.environ.get("ProgramFiles"), os.environ.get("LOCALAPPDATA")):
        if base and (Path(base) / "Microsoft" / "Edge" / "Application" / "msedge.exe").is_file():
            return Path(base) / "Microsoft" / "Edge" / "Application" / "msedge.exe"
    return None


def _installed_app(url):
    """Edge's arguments for ALFRED installed as an app from Settings (own icon, shortcuts and count), or None.
    Edge names an installed app after its address: SHA-256 twice, the first 32 hex digits written as a to p."""
    port = urlsplit(url).port
    digest = sha256(sha256(f"http://localhost:{port}/".encode()).digest()).hexdigest()[:32]
    app = "".join(chr(ord("a") + int(digit, 16)) for digit in digest)
    profiles = Path(os.environ.get("LOCALAPPDATA") or ".") / "Microsoft" / "Edge" / "User Data"
    for folder in sorted(profiles.glob(f"*/Web Applications/_crx_*{app}")):
        return [f"--profile-directory={folder.parents[1].name}", f"--app-id={app}"]
    return None


def _focus_open_window():
    """Bring an ALFRED Edge app window to the front if one is open. App windows show the bare page title, which
    base.html ends with " · ALFRED"; a normal Edge window adds " - Microsoft Edge", so an ALFRED tab there is not reused."""
    if os.name != "nt":
        return False
    import ctypes
    from ctypes import wintypes
    user32, kernel32 = ctypes.windll.user32, ctypes.windll.kernel32
    found = []

    def edge_owned(hwnd):
        pid = wintypes.DWORD()
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        handle = kernel32.OpenProcess(0x1000, False, pid.value)  # PROCESS_QUERY_LIMITED_INFORMATION
        if not handle:
            return False
        try:
            size = wintypes.DWORD(1024)
            path = ctypes.create_unicode_buffer(size.value)
            return bool(kernel32.QueryFullProcessImageNameW(handle, 0, path, ctypes.byref(size))) and \
                path.value.lower().endswith("\\msedge.exe")
        finally:
            kernel32.CloseHandle(handle)

    @ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    def visit(hwnd, _):
        length = user32.GetWindowTextLengthW(hwnd)
        if length and user32.IsWindowVisible(hwnd):
            title = ctypes.create_unicode_buffer(length + 1)
            user32.GetWindowTextW(hwnd, title, length + 1)
            if title.value.endswith(" · ALFRED") and edge_owned(hwnd):
                found.append(hwnd)
                return False
        return True

    user32.EnumWindows(visit, 0)
    if not found:
        return False
    if user32.IsIconic(found[0]):
        user32.ShowWindow(found[0], 9)  # SW_RESTORE
    user32.SetForegroundWindow(found[0])
    return True


def open_app_window(url):
    """Owner 2026-12-17: ALFRED opens in its own window (Edge app mode: no tabs or address bar, its own taskbar icon).
    Owner 2026-12-22: opening ALFRED again brings that window forward instead of a second copy.
    Without Edge, or if it will not start, the default browser opens it as before."""
    try:
        if _focus_open_window():
            return True
    except (OSError, AttributeError):
        logging.exception("Could not look for an open ALFRED window; opening a new one")
    edge = _edge()
    if edge:
        try:
            subprocess.Popen([str(edge), *(_installed_app(url) or [f"--app={url}"])], close_fds=True)
            return True
        except OSError:
            logging.exception("Edge app window could not start; opening the default browser")
    webbrowser.open(url)
    return False


class NativeTray:
    def __init__(self, data, instance, port, assets, on_stop, record):
        self.data = Path(data)
        self.instance = instance
        self.url = f"http://127.0.0.1:{port}/"
        self.assets = Path(assets)
        self.on_stop = on_stop
        self.record = record
        self.icon = None
        self.thread = None
        self.ready = threading.Event()
        self.closing = threading.Event()
        self.stopping = False

    def _record(self, status, **extra):
        try:
            self.record({"instance": self.instance, "pid": os.getpid(),
                         "status": status, "url": self.url, **extra})
        except OSError:
            logging.exception("Could not record ALFRED tray status")

    def open_workspace(self, *_):
        if not self.stopping:
            threading.Thread(target=open_app_window, args=(self.url,), daemon=True).start()

    def open_data(self, *_):
        os.startfile(str(self.data))

    def open_guide(self, *_):
        guide = self.assets / "guide" / "index.html"
        if not guide.is_file():
            guide = self.assets / "docs" / "guide" / "index.html"
        webbrowser.open(guide.resolve().as_uri())

    def request_stop(self, *_):
        if self.stopping:
            return
        # Use the supervisor's existing graceful shutdown, never kill its jobs.
        self.on_stop()
        self.mark_stopping()

    def mark_stopping(self):
        self.stopping = True
        if self.icon:
            try:
                self.icon.title = "ALFRED — finishing work and stopping"
                self.icon.update_menu()
            except Exception:
                logging.exception("Could not update ALFRED tray during shutdown")
        self._record("stopping", visible=bool(self.icon and self.icon.visible))

    def _setup(self, icon):
        try:
            if self.closing.is_set():
                icon.stop()
                return
            icon.visible = True
            self._record("running", visible=True, window_handle=getattr(icon, "_hwnd", None),
                         icon_id=0)  # The pinned pystray Win32 backend uses uID=0.
        except Exception:
            logging.exception("ALFRED notification icon could not be shown")
            self._record("unavailable", visible=False)
            icon.stop()
        finally:
            self.ready.set()

    def _run(self):
        try:
            import pystray
            from PIL import Image

            with Image.open(self.assets / "static" / "alfred.ico") as source:
                image = source.convert("RGBA")
            self.icon = pystray.Icon(
                "ALFRED", image, f"ALFRED — running at {self.url}",
                pystray.Menu(
                    pystray.MenuItem(lambda _: "ALFRED is stopping…" if self.stopping else "ALFRED is running",
                                     None, enabled=False),
                    pystray.Menu.SEPARATOR,
                    pystray.MenuItem("Open ALFRED", self.open_workspace, default=True,
                                     enabled=lambda _: not self.stopping),
                    pystray.MenuItem("Installation guide", self.open_guide),
                    pystray.MenuItem("Open data folder", self.open_data),
                    pystray.Menu.SEPARATOR,
                    pystray.MenuItem("Stop ALFRED", self.request_stop,
                                     enabled=lambda _: not self.stopping),
                ),
            )
            if not self.closing.is_set():
                self.icon.run(setup=self._setup)
        except Exception:
            # A missing desktop/shell must not bring down the web server.
            logging.exception("ALFRED notification icon is unavailable")
            self._record("unavailable", visible=False)
        finally:
            self.ready.set()

    def start(self):
        self.thread = threading.Thread(target=self._run, name="alfred-tray", daemon=True)
        self.thread.start()
        return self

    def close(self):
        self.closing.set()
        self.ready.wait(5)
        if self.icon:
            try:
                self.icon.stop()
            except Exception:
                logging.exception("Could not remove ALFRED tray icon")
        if self.thread:
            self.thread.join(timeout=5)
        self._record("stopped", visible=False)


def start_tray(data, state, assets, on_stop, record):
    if os.name != "nt" or os.environ.get("ALFRED_NO_TRAY") == "1":
        return None
    return NativeTray(data, state["instance"], state["port"], assets, on_stop, record).start()
