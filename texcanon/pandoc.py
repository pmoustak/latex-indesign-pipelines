"""Running Pandoc (LaTeX → Pandoc JSON AST)."""
from __future__ import annotations

import functools
import hashlib
import json
import os
import re
import shutil
import subprocess
import tomllib
from pathlib import Path

READER = "latex+raw_tex-auto_identifiers"
REPO_ROOT = Path(__file__).resolve().parent.parent
LOCK = REPO_ROOT / "tools" / "pandoc.lock.toml"
DEFAULT_TIMEOUT = 120.0


class PandocError(RuntimeError):
    pass


def tool_dirs(tools: Path) -> list[Path]:
    """``pandoc-<version>`` folders under ``tools``, newest version first (3.14 > 3.9)."""
    def version(d: Path) -> tuple[int, ...]:
        return tuple(int(x) for x in re.findall(r"\d+", d.name))
    return sorted((d for d in tools.glob("pandoc-*") if d.is_dir()), key=version, reverse=True)


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def verify(exe: Path, lock: Path = LOCK) -> None:
    """Refuse any Pandoc whose sha256 or version differs from the lock file.

    R4: the sha256 is checked first, so an unknown executable is never run; a missing lock
    file is an error (only ``find_pandoc(lock=None)`` skips the check, for tests)."""
    if not Path(lock).is_file():
        raise PandocError(f"Λείπει το lock του Pandoc ({lock}).")
    want = tomllib.loads(Path(lock).read_text(encoding="utf-8"))
    got_sha = _sha256(Path(exe))
    if got_sha != want["sha256"].lower():
        raise PandocError(f"Το sha256 του {exe} ({got_sha}) δεν ταιριάζει με το lock ({lock}).")
    got_version = pandoc_version(exe)
    if got_version != want["version"]:
        raise PandocError(f"Pandoc {got_version} στο {exe}, το lock ζητά {want['version']} ({lock}).")


@functools.lru_cache(maxsize=None)
def _verified(exe: str, lock: str, size: int, mtime_ns: int) -> None:
    verify(Path(exe), Path(lock))


def ensure_verified(exe: Path, lock: Path = LOCK) -> None:
    """``verify`` once per file state (path, size, mtime): the sha256 of Pandoc is costly and
    ``convert`` runs many times.  A changed file is verified again (round 3, REVIEW-3)."""
    st = Path(exe).stat()
    _verified(str(Path(exe).resolve()), str(lock), st.st_size, st.st_mtime_ns)


def find_pandoc(configured: str | None = None, base: Path | None = None,
                lock: Path | None = LOCK) -> Path:
    """Configured path → $TEXCANON_PANDOC → La2X2In/tools/pandoc-*/ → PATH.

    The first existing candidate is verified against ``lock`` (sha256, then version); a missing
    lock file is an error.  Pass ``lock=None`` to skip the check (tests only).
    """
    candidates: list[Path] = []
    if configured:
        p = Path(configured)
        candidates.append(p if p.is_absolute() or base is None else base / p)
    if os.environ.get("TEXCANON_PANDOC"):
        candidates.append(Path(os.environ["TEXCANON_PANDOC"]))
    tools = REPO_ROOT.parent / "tools"
    if tools.is_dir():
        for d in tool_dirs(tools):
            candidates += [d / "pandoc.exe", d / "pandoc"]
    found = shutil.which("pandoc")
    if found:
        candidates.append(Path(found))
    for c in candidates:
        if c.is_file():
            exe = c.resolve()
            if lock is not None:
                verify(exe, lock)
            return exe
    raise PandocError("Δεν βρέθηκε το Pandoc (ούτε στο La2X2In/tools ούτε στο PATH).")


@functools.lru_cache(maxsize=None)
def pandoc_version(exe: Path) -> str:
    """Version string of ``exe``; Pandoc is asked once per path per process."""
    out = subprocess.run([str(exe), "--version"], capture_output=True, check=True,
                         timeout=DEFAULT_TIMEOUT).stdout
    return out.decode("utf-8", "replace").splitlines()[0].split()[-1]


def latex_to_ast(exe: Path, text: str, timeout: float = DEFAULT_TIMEOUT) -> tuple[dict, list[str]]:
    """Run Pandoc sandboxed (no file or network access) with a time limit."""
    args = [str(exe), "--sandbox", "-f", READER, "-t", "json"]
    try:
        proc = subprocess.run(args, input=text.encode("utf-8"), capture_output=True, timeout=timeout)
    except subprocess.TimeoutExpired:
        raise PandocError(f"Το Pandoc ξεπέρασε το όριο χρόνου (timeout {timeout} s).") from None
    warnings = [ln for ln in proc.stderr.decode("utf-8", "replace").splitlines() if ln.strip()]
    if proc.returncode != 0:
        raise PandocError("Το Pandoc απέτυχε: " + " | ".join(warnings[:5]))
    return json.loads(proc.stdout.decode("utf-8")), warnings
