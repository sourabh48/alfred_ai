"""ALFRED Link (LINK2-001, owner decision 2026-12-03): phone access from anywhere through ALFRED's own `alfred-link.exe`.

The helper embeds a Tailscale node (tsnet) that listens only through Funnel; TLS ends on this PC and only the phone
paths reach ALFRED (see alfred_link/edge.go). This module turns it on and off, starts it with ALFRED, reads its status
from a token-protected port on 127.0.0.1 and stops it, after which the public address no longer answers.

- Each household signs in with its own free Tailscale account; no Tailscale key is bundled.
- Tailscale's state lives in artifacts/alfred-link (owner-only), which backups do not include.
- A per-boot secret proves to Django that a request came through the edge (EdgeBoundaryMiddleware in alfred_ai/middleware.py).
"""
from __future__ import annotations

import json
import os
import secrets
import string
import subprocess
import sys
import threading
import time
from pathlib import Path

from django.conf import settings

from .ocr_process import PASSED_ON

SECRET_ENV = "ALFRED_LINK_EDGE_SECRET"
SIGN_IN = "https://login.tailscale.com/"
STOP_SECONDS = 10
_lock = threading.Lock()
_run = {"process": None, "token": "", "port": None}


class LinkError(ValueError):
    pass


def folder() -> Path:
    return Path(os.environ.get("ALFRED_DATA_DIR") or settings.BASE_DIR) / "artifacts" / "alfred-link"


def command() -> list[str]:
    """How to start the helper: among the program files (_internal) when installed, build/alfred-link in a checkout."""
    if os.environ.get("ALFRED_LINK_COMMAND"):  # tests start a stand-in
        return json.loads(os.environ["ALFRED_LINK_COMMAND"])
    base = Path(sys._MEIPASS) if getattr(sys, "frozen", False) else Path(getattr(settings, "ASSET_DIR", settings.BASE_DIR)) / "build" / "alfred-link"
    return [str(base / "alfred-link.exe")]


def included() -> bool:
    found = command()
    return len(found) > 1 or Path(found[0]).is_file()


def _choices() -> dict:
    try:
        data = json.loads((folder() / "settings.json").read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def _save(data: dict) -> None:
    from alfred_private_storage import private_directory
    private_directory(folder())
    temporary = folder() / "settings.json.tmp"
    temporary.write_text(json.dumps(data), encoding="utf-8")
    temporary.replace(folder() / "settings.json")


def hostname() -> str:
    """alfred-xxxx: random, because the name appears in public certificate logs."""
    data = _choices()
    if not str(data.get("hostname", "")).startswith("alfred-"):
        data["hostname"] = "alfred-" + "".join(secrets.choice(string.ascii_lowercase + string.digits) for _ in range(4))
        _save(data)
    return data["hostname"]


def running() -> bool:
    process = _run["process"]
    return process is not None and process.poll() is None


def _control(method: str, path: str, timeout=3):
    """Ask the helper on 127.0.0.1 with this boot's token; None when it does not answer."""
    import urllib.request
    try:
        port = int(json.loads((folder() / "control.json").read_text(encoding="utf-8"))["port"])
    except (OSError, ValueError, KeyError, TypeError):
        return None
    request = urllib.request.Request(f"http://127.0.0.1:{port}{path}", method=method,
                                     headers={"Authorization": f"Bearer {_run['token']}"})
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))  # never through a proxy
    try:
        with opener.open(request, timeout=timeout) as response:
            body = response.read(65536)
            return json.loads(body) if body else {}
    except (OSError, ValueError):
        return None


def start(port: int) -> None:
    from alfred_private_storage import private_directory
    if not included():
        raise LinkError("This ALFRED build does not include ALFRED Link.")
    if not port:
        raise LinkError("ALFRED's own local address is not known yet. Restart ALFRED and try again.")
    with _lock:
        if running():
            return
        private_directory(folder())
        (folder() / "control.json").unlink(missing_ok=True)
        token, secret = secrets.token_urlsafe(32), secrets.token_urlsafe(32)
        # Only what Windows and the network need: the helper faces the internet and has no use for ALFRED's keys.
        environment = {name: value for name, value in os.environ.items() if name.upper() in PASSED_ON | {"HTTP_PROXY", "HTTPS_PROXY", "NO_PROXY"} or name.startswith("ALFRED_LINK_")}
        environment = {**environment, "ALFRED_LINK_DIR": str(folder()), "ALFRED_LINK_HOSTNAME": hostname(),
                       "ALFRED_LINK_UPSTREAM": f"http://127.0.0.1:{int(port)}", "ALFRED_LINK_TOKEN": token,
                       SECRET_ENV: secret, "TS_NO_LOGS_NO_SUPPORT": "true"}
        from alfred_native import fresh_log
        log = fresh_log(folder() / "alfred-link.log").open("ab")
        try:
            _run["process"] = subprocess.Popen(command(), env=environment, stdin=subprocess.DEVNULL, stdout=log, stderr=log,
                                               creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        finally:
            log.close()
        if os.name == "nt":  # Windows ends the helper when this process is gone, however it ended (0x2000 = kill on close)
            from alfred_ai.services.bounded_parser import windows_job
            _run["job"] = windows_job(0x2000, process=int(_run["process"]._handle))
        _run.update(token=token, port=int(port))
        os.environ[SECRET_ENV] = secret  # Django in this process checks it on every edge request


def stop() -> None:
    """Stop the helper; its public address stops answering. Kills it if it does not stop within 10 seconds."""
    with _lock:
        process = _run["process"]
        os.environ.pop(SECRET_ENV, None)  # from now on Django refuses anything claiming to come through the edge
        if process is None:
            return
        if process.poll() is None:
            _control("POST", "/stop")
            try:
                process.wait(STOP_SECONDS)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait(10)
        _run.update(process=None, token="")
        (folder() / "control.json").unlink(missing_ok=True)


def boot(port: int) -> None:
    """Called by the launcher once ALFRED answers on 127.0.0.1: start the helper if the owner turned it on."""
    _run["port"] = int(port)
    if _choices().get("on") and included():
        try:
            start(port)
        except (OSError, LinkError):
            pass  # Settings shows it as not running


def set_on(on: bool, port=None) -> dict:
    if not isinstance(on, bool):
        raise LinkError("Choose on or off.")
    if on and not included():
        raise LinkError("This ALFRED build does not include ALFRED Link.")
    data = _choices()
    data["on"] = on
    _save(data)
    if on:
        start(_run["port"] or port)
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline and _control("GET", "/status", timeout=1) is None and running():
            time.sleep(0.2)
    else:
        stop()
    return status()


def status() -> dict:
    found = _control("GET", "/status") if running() else None
    found = found if isinstance(found, dict) else {}
    auth = str(found.get("auth_url") or "")
    address = str(found.get("address") or "")
    return {"included": included(), "on": bool(_choices().get("on")), "running": running(), "answering": bool(found),
            "state": str(found.get("state") or ""), "sign_in_url": auth if auth.startswith(SIGN_IN) else "",
            "address": address if address.startswith("https://") and address.endswith(".ts.net/") else "",
            "funnel": bool(found.get("funnel")), "funnel_error": str(found.get("funnel_error") or "")[:300],
            "log_upload": found.get("log_upload", None)}
