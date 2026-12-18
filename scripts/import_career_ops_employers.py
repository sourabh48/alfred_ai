"""Build Career's company list from the Career Ops employer registry (owner 2026-12-18: many companies were missing).

Usage: python -I scripts/import_career_ops_employers.py <career-ops checkout> <commit sha>
Source: https://github.com/career-ops-hq/career-ops, folder employers/boards/ (CC BY 4.0, "Employer registry by the
career-ops contributors"). Only the Greenhouse, Lever and Ashby rows are kept: ALFRED reads those boards through their
free public APIs. Retired rows are dropped. The upstream third-party notices are copied next to the data.
"""
import json
import re
import shutil
import sys
from pathlib import Path

ATS = ("greenhouse", "lever", "ashby")
BOARD = re.compile(r"[A-Za-z0-9._-]{1,100}")
OUT = Path(__file__).resolve().parents[1] / "apps" / "career" / "data"


def rows(boards: Path):
    for ats in ATS:
        for file in sorted((boards / ats).glob("*.ndjson")):
            for line in file.read_text(encoding="utf-8").splitlines():
                row = json.loads(line) if line.strip() else {}
                name = " ".join(str(row.get("name") or "").split())[:80]
                region = "eu" if row.get("region") == "eu" else ""
                if row.get("retired") or not name or not BOARD.fullmatch(str(row.get("board") or "")) or ".." in row["board"]:
                    continue
                yield name, ats, row["board"], region


def main(checkout: str, sha: str) -> int:
    employers = Path(checkout) / "employers"
    found = sorted(set(rows(employers / "boards")), key=lambda r: (r[0].casefold(), r[1], r[2], r[3]))
    OUT.mkdir(parents=True, exist_ok=True)
    header = [f"# Employer registry by the career-ops contributors, CC BY 4.0, https://github.com/career-ops-hq/career-ops",
              f"# Taken from employers/boards/ at commit {sha}: Greenhouse, Lever and Ashby rows only, retired rows left out,",
              "# columns reduced to name, ATS, board id and region. Licence: https://creativecommons.org/licenses/by/4.0/",
              "# Third-party notices for the board addresses: career_ops_employers_NOTICES.md"]
    lines = header + ["\t".join(row) for row in found]
    (OUT / "career_ops_employers.tsv").write_text("\n".join(lines) + "\n", encoding="utf-8", newline="\n")
    shutil.copyfile(employers / "THIRD_PARTY_NOTICES.md", OUT / "career_ops_employers_NOTICES.md")
    print(f"{len(found)} boards written")
    return 0


if __name__ == "__main__":
    sys.exit(main(*sys.argv[1:3]))
