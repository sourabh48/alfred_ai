"""Build ALFRED Link's helper (alfred_link/, Go + Tailscale tsnet) into build/alfred-link/alfred-link.exe.

Always with -tags ts_omit_logtail, which removes Tailscale's log uploader from the binary; the helper refuses to run
without it. Uses Go from PATH or ALFRED_GO. Returns the built path, or None when no Go is available (the build then
has no ALFRED Link and Settings says so).
"""
import os
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
OUTPUT = ROOT / "build" / "alfred-link" / "alfred-link.exe"


def go():
    found = os.environ.get("ALFRED_GO") or shutil.which("go")
    return found if found and Path(found).is_file() else None


def build():
    compiler = go()
    if compiler is None:
        print("ALFRED Link not built: no Go toolchain (set ALFRED_GO or put go on PATH).", flush=True)
        return None
    OUTPUT.parent.mkdir(parents=True, exist_ok=True)
    environment = {**os.environ, "GOTOOLCHAIN": "local", "CGO_ENABLED": "0", "GOFLAGS": "-mod=readonly"}
    subprocess.run([compiler, "build", "-trimpath", "-tags", "ts_omit_logtail", "-ldflags", "-s -w", "-o", str(OUTPUT), "."],
                   cwd=ROOT / "alfred_link", env=environment, check=True)
    return OUTPUT


if __name__ == "__main__":
    sys.exit(0 if build() else 1)
