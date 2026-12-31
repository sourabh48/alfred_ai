"""ASSIST2-016: say when a newer ALFRED release exists. Read only: nothing is downloaded or installed.

It reads the public release list of ALFRED's own GitHub repository and compares the newest release, previews included, with the source
commit this build was made from (build-provenance.json in the installed app, the Git HEAD in a checkout). Nothing
about the person or their data is sent; GitHub sees only that this PC asked.
"""
from __future__ import annotations

import json
import re
import subprocess
import sys
from pathlib import Path

from django.conf import settings
from django.core.cache import cache
from django.utils import timezone

REPO = "sourabh48/alfred_ai"
API = f"https://api.github.com/repos/{REPO}"
SECONDS = 6 * 3600
SHA = re.compile(r"[0-9a-f]{40}")
TAG = re.compile(r"v?\d+\.\d+\.\d+(?:-[0-9A-Za-z.]+)?")


def current_commit() -> str | None:
    if getattr(sys, "frozen", False):
        try:
            commit = json.loads((Path(sys.executable).parent / "build-provenance.json").read_text(encoding="utf-8")).get("source_commit")
        except (OSError, ValueError, AttributeError):
            return None
    else:
        try:
            commit = subprocess.run(["git", "rev-parse", "HEAD"], cwd=settings.BASE_DIR, capture_output=True, text=True,
                                    timeout=5, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)).stdout.strip()
        except (OSError, subprocess.SubprocessError):
            return None
    return commit if isinstance(commit, str) and SHA.fullmatch(commit) else None


def _get(path):
    from alfred_ai.services import public_http
    response = public_http.request("GET", API + path, headers={"User-Agent": "ALFRED update check",
                                   "Accept": "application/vnd.github+json"}, max_bytes=1_000_000)
    return json.loads(response.content)


def check(*, force=False) -> dict:
    from alfred_ai.services import public_http

    if not force and (cached := cache.get("alfred:update-check")):
        return cached
    commit = current_commit()
    result = {"checked_at": timezone.now().isoformat(timespec="minutes"), "current": commit[:7] if commit else None,
              "installs_nothing": True}
    try:
        # Not /releases/latest: GitHub leaves previews out of it, and answers 404 while only previews exist.
        published = [item for item in _get("/releases?per_page=10") if item.get("draft") is False and item.get("published_at")]
        if not published:
            return result | {"state": "none", "text": "No release has been published yet."}
        latest = max(published, key=lambda item: item["published_at"])
        preview = latest.get("prerelease") is True
        newest, named = ("newest preview", "preview release") if preview else ("latest release", "release")
        tag, page = str(latest.get("tag_name") or ""), str(latest.get("html_url") or "")
        if not TAG.fullmatch(tag) or not page.startswith(f"https://github.com/{REPO}/releases/"):
            raise ValueError("unexpected release")
        result.update(release=tag, preview=preview, url=page, published=str(latest.get("published_at") or "")[:10])
        if commit is None:
            result.update(state="unknown", text=f"The {newest} is {tag}. This build's version could not be read, so ALFRED cannot tell whether it is newer.")
        else:
            try:
                status = _get(f"/compare/{commit}...{tag}").get("status")
            except public_http.PublicHTTPError as exc:
                if exc.status != 404:
                    raise
                status = "unknown"  # GitHub does not have this build's commit
            result.update({
                "ahead": dict(state="newer", text=f"A newer {named}, {tag}, is available. {'A preview can still change or have faults. ' if preview else ''}ALFRED does not download or install it; open the release page to read about it."),
                "identical": dict(state="current", text=f"This build is {named} {tag}, the newest."),
                "behind": dict(state="current", text=f"This build is newer than the {newest} ({tag})."),
                "diverged": dict(state="diverged", text=f"This build has changes that are not in the {newest} ({tag}), and that release has changes not in this build."),
            }.get(status, dict(state="unknown", text=f"The {newest} is {tag}; GitHub could not compare it with this build.")))
    except (public_http.PublicHTTPError, ValueError, OSError, AttributeError, TypeError) as exc:
        if isinstance(exc, OSError) or getattr(exc, "code", "") in {"timeout", "network_error"}:
            return result | {"state": "failed", "text": "GitHub could not be reached to check for updates. Nothing was changed."}
        return result | {"state": "failed", "text": "GitHub answered, but ALFRED could not read its list of releases. Nothing was changed; try again later."}
    cache.set("alfred:update-check", result, SECONDS)
    return result
