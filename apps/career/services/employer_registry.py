"""Known company job boards, from the Career Ops employer registry (owner 2026-12-18: many companies were missing).

Data: "Employer registry by the career-ops contributors", CC BY 4.0, https://github.com/career-ops-hq/career-ops
(employers/boards/, commit fc4f62aa), Greenhouse, Lever and Ashby rows only; built by
scripts/import_career_ops_employers.py. Board addresses carry the third-party notices in
apps/career/data/career_ops_employers_NOTICES.md. Nothing here reads the network.
"""
import re
from functools import lru_cache
from pathlib import Path

FILE = Path(__file__).resolve().parents[1] / "data" / "career_ops_employers.tsv"
ATS_LABELS = {"greenhouse": "Greenhouse", "lever": "Lever", "ashby": "Ashby"}
CREDIT = "Company list: Employer registry by the career-ops contributors (CC BY 4.0)."
CREDIT_URL = "https://github.com/career-ops-hq/career-ops/tree/main/employers"
SUFFIXES = re.compile(r"\b(inc|incorporated|llc|ltd|limited|pvt|private|corp|corporation|co|company|technologies|technology|"
                      r"labs|software|solutions|india|group|holdings|plc|gmbh)\b\.?", re.I)


def key(name: str) -> str:
    """Matching key: "Razorpay Software Pvt. Ltd." and "razorpay" are the same company."""
    return re.sub(r"[^0-9a-z]", "", SUFFIXES.sub(" ", str(name or "").casefold())) or re.sub(r"[^0-9a-z]", "", str(name or "").casefold())


@lru_cache(maxsize=1)
def boards() -> tuple:
    found = []
    for line in FILE.read_text(encoding="utf-8").splitlines():
        if line and not line.startswith("#"):
            name, ats, board, region = line.split("\t")
            found.append({"name": name, "board": ATS_LABELS[ats], "slug": board, "region": region})
    return tuple(found)


@lru_cache(maxsize=1)
def _by_key() -> dict:
    index = {}
    for row in boards():
        index.setdefault(key(row["name"]), []).append(row)
    return index


@lru_cache(maxsize=1)
def _by_board() -> dict:
    return {(row["board"], row["slug"].casefold(), row["region"]): row["name"] for row in boards()}


def find(name: str) -> list:
    """Every known board of the company with this name."""
    return list(_by_key().get(key(name), []))


def name_for(board: str, slug: str, region: str = "") -> str:
    """The employer's own name for a board id, or "" when the registry does not know the board."""
    return _by_board().get((board, str(slug or "").casefold(), region), "")


def search(query: str, limit: int = 12) -> list:
    """Companies whose name starts with the query come first, then names that contain it; one row per company."""
    wanted = " ".join(str(query or "").casefold().split())
    if len(wanted) < 2:
        return []
    starts, contains, seen = [], [], set()
    for row in boards():
        name = row["name"].casefold()
        if wanted in name and name not in seen:
            seen.add(name)
            (starts if name.startswith(wanted) else contains).append(row)
    return (starts + contains)[:limit]
