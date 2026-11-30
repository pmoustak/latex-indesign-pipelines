"""Pandoc hardening: timeout, sandbox, pinned version + sha256, version read once."""
import hashlib
import subprocess

import pytest

from texcanon import pandoc


class _Proc:
    def __init__(self, stdout=b"", stderr=b"", returncode=0):
        self.stdout, self.stderr, self.returncode = stdout, stderr, returncode


def test_latex_to_ast_runs_sandboxed_with_timeout(monkeypatch, tmp_path):
    seen = {}

    def fake_run(args, **kw):
        seen["args"], seen["kw"] = args, kw
        return _Proc(stdout=b'{"blocks": []}')

    monkeypatch.setattr(pandoc.subprocess, "run", fake_run)
    ast, warnings = pandoc.latex_to_ast(tmp_path / "pandoc.exe", "x", timeout=7)
    assert ast == {"blocks": []} and warnings == []
    assert "--sandbox" in seen["args"]
    assert seen["kw"]["timeout"] == 7


def test_latex_to_ast_timeout_becomes_pandoc_error(monkeypatch, tmp_path):
    def fake_run(args, **kw):
        raise subprocess.TimeoutExpired(args, kw.get("timeout"))

    monkeypatch.setattr(pandoc.subprocess, "run", fake_run)
    with pytest.raises(pandoc.PandocError, match="timeout|χρόνο"):
        pandoc.latex_to_ast(tmp_path / "pandoc.exe", "x", timeout=1)


def test_pandoc_version_is_read_once(monkeypatch, tmp_path):
    exe = tmp_path / "pandoc.exe"
    exe.write_bytes(b"fake")
    calls = []

    def fake_run(args, **kw):
        calls.append(args)
        return _Proc(stdout=b"pandoc 9.9\nmore\n")

    pandoc.pandoc_version.cache_clear()
    monkeypatch.setattr(pandoc.subprocess, "run", fake_run)
    assert pandoc.pandoc_version(exe) == "9.9"
    assert pandoc.pandoc_version(exe) == "9.9"
    assert len(calls) == 1
    pandoc.pandoc_version.cache_clear()


def _lock(tmp_path, version, sha):
    p = tmp_path / "pandoc.lock.toml"
    p.write_text(f'version = "{version}"\nsha256 = "{sha}"\n', encoding="utf-8")
    return p


def test_verify_accepts_matching_lock(monkeypatch, tmp_path):
    exe = tmp_path / "pandoc.exe"
    exe.write_bytes(b"binary")
    monkeypatch.setattr(pandoc, "pandoc_version", lambda e: "3.14")
    pandoc.verify(exe, _lock(tmp_path, "3.14", hashlib.sha256(b"binary").hexdigest()))


@pytest.mark.parametrize("version,sha", [("3.14", "0" * 64), ("3.15", None)])
def test_verify_rejects_mismatch(monkeypatch, tmp_path, version, sha):
    exe = tmp_path / "pandoc.exe"
    exe.write_bytes(b"binary")
    monkeypatch.setattr(pandoc, "pandoc_version", lambda e: "3.14")
    sha = sha or hashlib.sha256(b"binary").hexdigest()
    with pytest.raises(pandoc.PandocError):
        pandoc.verify(exe, _lock(tmp_path, version, sha))


def test_find_pandoc_checks_lock(monkeypatch, tmp_path):
    exe = tmp_path / "pandoc.exe"
    exe.write_bytes(b"other build")
    monkeypatch.setattr(pandoc, "pandoc_version", lambda e: "3.14")
    with pytest.raises(pandoc.PandocError):
        pandoc.find_pandoc(str(exe), lock=_lock(tmp_path, "3.14", "0" * 64))


def test_repository_lock_matches_installed_pandoc():
    exe = pandoc.find_pandoc()          # verifies against tools/pandoc.lock.toml
    assert pandoc.pandoc_version(exe) == "3.14"
