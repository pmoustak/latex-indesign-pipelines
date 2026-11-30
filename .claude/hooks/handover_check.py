"""Claude Code Stop hook: hand-over discipline for texcanon.

Blocks the end of a turn (once) while there are commits newer than the last commit
that touched CHANGELOG.md, unless CHANGELOG.md is already being edited in the working
tree.  Never blocks twice in a row (stop_hook_active) and never fails the session:
any git problem means "allow".
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path


def git(repo: Path, *args: str) -> str:
    return subprocess.run(["git", *args], cwd=repo, capture_output=True, check=True,
                          timeout=20).stdout.decode("utf-8", "replace").strip()


def unlogged_commits(repo: Path) -> list[str]:
    if git(repo, "status", "--porcelain", "--", "CHANGELOG.md"):
        return []                                    # being updated right now
    last = git(repo, "log", "-1", "--format=%H", "--", "CHANGELOG.md")
    rng = f"{last}..HEAD" if last else "HEAD"
    out = git(repo, "log", "--format=%h %s", rng)
    return [line for line in out.splitlines() if line.strip()]


def main() -> int:
    try:
        payload = json.loads(sys.stdin.buffer.read().decode("utf-8") or "{}")
    except ValueError:
        payload = {}
    if payload.get("stop_hook_active"):
        return 0
    repo = Path(os.environ.get("CLAUDE_PROJECT_DIR") or Path(__file__).resolve().parents[2])
    try:
        missing = unlogged_commits(repo)
    except (OSError, subprocess.SubprocessError):
        return 0
    if not missing:
        return 0
    shown = "\n".join(f"  - {c}" for c in missing[:20])
    reason = (
        "Παράδοση συνεδρίας: τα παρακάτω commits δεν έχουν καταγραφεί στο CHANGELOG.md:\n"
        f"{shown}\n"
        "Ενημέρωσε το CHANGELOG.md (ενότητα [Unreleased]: τι άλλαξε, αποφάσεις, εκτός repository, "
        "τι εκκρεμεί). Έλεγξε αν χρειάζεται ενημέρωση και το CLAUDE.md και το "
        ".claude/skills/texcanon/SKILL.md (εντολές, διαδρομές, διαδικασίες)."
    )
    sys.stdout.buffer.write(json.dumps({"decision": "block", "reason": reason},
                                       ensure_ascii=False).encode("utf-8"))
    return 0


if __name__ == "__main__":
    sys.exit(main())
