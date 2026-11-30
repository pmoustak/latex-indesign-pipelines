"""Stop hook: a turn may not end while commits are missing from CHANGELOG.md."""
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

HOOK = Path(__file__).resolve().parents[1] / ".claude" / "hooks" / "handover_check.py"


def git(repo, *args):
    subprocess.run(["git", *args], cwd=repo, check=True, capture_output=True,
                   env={**os.environ, "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@t",
                        "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@t"})


def commit(repo, name, text, msg):
    (repo / name).write_text(text, encoding="utf-8")
    git(repo, "add", name)
    git(repo, "commit", "-q", "-m", msg)


def run_hook(repo, payload=None):
    p = subprocess.run([sys.executable, str(HOOK)], input=json.dumps(payload or {}).encode(),
                       capture_output=True, env={**os.environ, "CLAUDE_PROJECT_DIR": str(repo)})
    assert p.returncode == 0, p.stderr
    out = p.stdout.decode("utf-8").strip()
    return json.loads(out) if out else None


@pytest.fixture
def repo(tmp_path):
    git(tmp_path, "init", "-q")
    commit(tmp_path, "CHANGELOG.md", "# Changelog\n", "changelog")
    return tmp_path


def test_allows_stop_when_changelog_is_current(repo):
    assert run_hook(repo) is None


def test_blocks_when_a_commit_is_not_in_the_changelog(repo):
    commit(repo, "code.py", "x = 1\n", "Add code")
    out = run_hook(repo)
    assert out["decision"] == "block"
    assert "Add code" in out["reason"] and "CHANGELOG.md" in out["reason"]


def test_allows_when_changelog_is_edited_in_the_working_tree(repo):
    commit(repo, "code.py", "x = 1\n", "Add code")
    (repo / "CHANGELOG.md").write_text("# Changelog\n- code\n", encoding="utf-8")
    assert run_hook(repo) is None


def test_never_blocks_twice_in_a_row(repo):
    commit(repo, "code.py", "x = 1\n", "Add code")
    assert run_hook(repo, {"stop_hook_active": True}) is None


def test_outside_a_git_repository_does_nothing(tmp_path):
    assert run_hook(tmp_path) is None
