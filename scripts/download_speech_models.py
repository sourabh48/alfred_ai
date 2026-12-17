"""One-time, owner-approved download of the offline speech models and the Piper runtime (AI-18, ASSIST2-008).

The files and their pinned hashes live in apps/ml_engine/services/speech_models.py, which Settings uses too.
After this runs, speech works offline; nothing here runs at startup.
"""
from __future__ import annotations

import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
TARGET = Path(os.environ.get("ALFRED_SPEECH_MODEL_DIR") or ROOT / "ml_models" / "speech")


def main() -> int:
    from apps.ml_engine.services.speech_models import download_all
    try:
        for line in download_all(TARGET):
            print(line)
    except ValueError as exc:
        raise SystemExit(str(exc))
    print(f"Speech models ready in {TARGET}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
