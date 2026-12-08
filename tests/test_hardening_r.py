r"""Hardening from the code review of 8/12/2026 (R1–R5): one section per item."""
import copy

import pytest

from texcanon import pandoc
from texcanon.fidelity import check
from texcanon.pipeline import convert

try:
    EXE = pandoc.find_pandoc()
except pandoc.PandocError:          # pragma: no cover
    EXE = None
needs_pandoc = pytest.mark.skipif(EXE is None, reason="Pandoc not available")

NBSP = "\u00a0"


def run(src):
    return convert(src, exe=EXE)


def walk(node):
    if isinstance(node, dict):
        yield node
        for v in node.values():
            yield from walk(v)
    elif isinstance(node, list):
        for v in node:
            yield from walk(v)


def texts(doc):
    return [n for n in walk(doc["blocks"]) if n.get("t") == "text"]


# =========================================================================== R1: ~ is U+00A0 (decision 8/12)
# The engine prints a space that does not break: the canonical keeps U+00A0 and the check compares
# it as a character of its own (it is not U+0020 and not "no space").

TILDE = ["Σχήμα~\\ref{x} δείχνει.\n", "a~b και c.\n",
         "\\begin{figure}\n\\includegraphics{a.png}\n\\caption{Σχήμα~\\ref{y} εδώ}\n\\end{figure}\n\nΜετά.\n",
         "Λέξη\\footnote{Δες~\\ref{z} εδώ.} μετά.\n"]


@needs_pandoc
@pytest.mark.parametrize("src", TILDE)
def test_tilde_is_a_no_break_space_in_the_canonical(src):
    r = run(src)
    assert r.report["fidelity"]["ok"], r.report["fidelity"]
    assert "".join(n["v"] for n in texts(r.doc)).count(NBSP) == 1


@needs_pandoc
@pytest.mark.parametrize("src", TILDE)
@pytest.mark.parametrize("change", [lambda v: v.replace(NBSP, " "), lambda v: v.replace(NBSP, "")])
def test_tilde_cannot_become_a_space_or_vanish(src, change):
    r = run(src)
    d = copy.deepcopy(r.doc)
    for n in texts(d):
        n["v"] = change(n["v"])
    assert not check(r.info, r.prepared, d)["ok"]


@needs_pandoc
def test_space_cannot_become_a_no_break_space():
    r = run("a~b και c.\n")
    d = copy.deepcopy(r.doc)
    for n in texts(d):
        n["v"] = n["v"].replace(" και", NBSP + "και")
    assert not check(r.info, r.prepared, d)["ok"]


# =========================================================================== R2: a content marker needs its MarkState
# Only structural markers (heading, list, table, note end, math ends, verb, code, link end) may
# carry no MarkState; a content marker without one used to be skipped silently.

@needs_pandoc
@pytest.mark.parametrize("src,attr", [("Σχήμα \\ref{x} δείχνει.\n", "refs"),
                                      ("Λέξη \\index{s}{λ} εδώ.\n", "indexes"),
                                      ("Πριν \\includegraphics{a.png} μετά.\n", "graphics")])
def test_content_marker_without_state_fails(src, attr):
    r = run(src)
    assert r.report["fidelity"]["ok"]
    getattr(r.info, attr)[0].at = None
    f = check(r.info, r.prepared, r.doc)
    assert not f["ok"] and any(w["code"] == "MARKER_STATE" for w in f["whitespace"]), f


# =========================================================================== R3: preprocess edits
# Two replacements that overlap used to be applied one after the other (right to left), silently
# corrupting the text; now preprocess refuses them (PREPROCESS_OVERLAP, with the line).  The
# edits are applied in one pass; the result is the same as the old right-to-left loop.

from pathlib import Path                                    # noqa: E402

from texcanon.latex import analyze                          # noqa: E402
from texcanon.policy import load_policy                     # noqa: E402
from texcanon.preprocess import PreprocessOverlapError, apply_edits, collect_edits, preprocess  # noqa: E402

BOOK = Path(__file__).resolve().parents[2] / "book-src"
BOOK_FILES = (["frontmatter/preface.tex"] + [f"Chapters/chapter{i}/c0{i}.tex" for i in range(1, 10)]
              + ["Chapters/Appendices/RApp.tex", "Chapters/Appendices/PythonApp.tex",
                 "Chapters/Solutions/solutions_short.tex"])


def right_to_left(s, edits):
    """The application loop preprocess had until 8/12 (the reference for equivalence)."""
    out = s
    for a, b, rep in sorted(edits, key=lambda e: (e[0], e[1]), reverse=True):
        out = out[:a] + rep + out[b:]
    return out


@pytest.mark.parametrize("src,line", [
    ("Πριν.\n\n\\begin{defarea}{Τίτλος\\hspace{1cm}εδώ}\nΚείμενο.\n\\end{defarea}\n", 3),
    ("Πριν.\n\\begin{defarea}{Τίτλος \\verb|x| εδώ}\nΚείμενο.\n\\end{defarea}\n", 2),
    # the book's case, c05:1105: a control space in the title; the old loop left a stray "}" that
    # made Pandoc fail on the whole chapter
    ("Πριν.\n\\begin{defarea}{Επίπεδο $\\alpha$ \\ (σημαντικότητας)}\nΚείμενο.\n\\end{defarea}\n", 2),
])
def test_overlapping_replacements_are_refused(src, line):
    info = analyze(src, load_policy())
    with pytest.raises(PreprocessOverlapError) as e:
        preprocess(info)
    assert e.value.line == line and "PREPROCESS_OVERLAP" in str(e.value)


def test_one_pass_application_keeps_insertion_order():
    s = "abcdef"
    edits = [(2, 2, "X"), (2, 2, "Y"), (2, 4, "--"), (4, 4, "Z"), (0, 1, "")]
    assert apply_edits(s, edits) == right_to_left(s, edits)


@pytest.mark.skipif(not BOOK.is_dir(), reason="book-src not available")
@pytest.mark.parametrize("rel", BOOK_FILES)
def test_one_pass_is_byte_identical_on_the_book(rel):
    text = (BOOK / rel).read_bytes().decode("utf-8").lstrip("﻿")
    info = analyze(text, load_policy())
    edits = collect_edits(info)
    if rel.endswith("c05.tex"):         # the one overlap of the book (line 1105): refused now
        with pytest.raises(PreprocessOverlapError):
            preprocess(info)
        return
    assert preprocess(info).text == right_to_left(text, edits)


# =========================================================================== R4: Pandoc lock, sha256 before execution
import hashlib                                              # noqa: E402

from texcanon import pandoc as pandoc_mod                   # noqa: E402


def _write_lock(tmp_path, sha):
    p = tmp_path / "pandoc.lock.toml"
    p.write_text(f'version = "3.14"\nsha256 = "{sha}"\n', encoding="utf-8")
    return p


def test_wrong_sha256_never_runs_the_executable(monkeypatch, tmp_path):
    exe = tmp_path / "pandoc.exe"
    exe.write_bytes(b"not the locked build")

    def forbidden(*a, **k):
        raise AssertionError("the executable was run before its sha256 was checked")

    pandoc_mod.pandoc_version.cache_clear()
    monkeypatch.setattr(pandoc_mod.subprocess, "run", forbidden)
    with pytest.raises(pandoc_mod.PandocError, match="sha256"):
        pandoc_mod.verify(exe, _write_lock(tmp_path, "0" * 64))
    with pytest.raises(pandoc_mod.PandocError, match="sha256"):
        pandoc_mod.find_pandoc(str(exe), lock=_write_lock(tmp_path, "0" * 64))
    pandoc_mod.pandoc_version.cache_clear()


def test_missing_lock_is_an_error(tmp_path):
    exe = tmp_path / "pandoc.exe"
    exe.write_bytes(b"binary")
    missing = tmp_path / "no.lock.toml"
    with pytest.raises(pandoc_mod.PandocError, match="lock"):
        pandoc_mod.verify(exe, missing)
    with pytest.raises(pandoc_mod.PandocError, match="lock"):
        pandoc_mod.find_pandoc(str(exe), lock=missing)


def test_explicit_no_lock_skips_the_check(tmp_path):
    exe = tmp_path / "pandoc.exe"
    exe.write_bytes(b"binary")
    assert pandoc_mod.find_pandoc(str(exe), lock=None) == exe.resolve()


def test_matching_sha256_then_version(monkeypatch, tmp_path):
    exe = tmp_path / "pandoc.exe"
    exe.write_bytes(b"binary")
    monkeypatch.setattr(pandoc_mod, "pandoc_version", lambda e: "3.14")
    pandoc_mod.verify(exe, _write_lock(tmp_path, hashlib.sha256(b"binary").hexdigest()))


# =========================================================================== R5: an index entry that does not parse
# parse_index refuses it (two |, two @, empty term); the check used to expect "no fields" and
# accepted the node as it came.  Now it fails (INDEX_FIELDS), whatever the node carries.

@needs_pandoc
@pytest.mark.parametrize("raw", ["α|see{β}|textbf", "α@β@γ", " "])
def test_unparsable_index_entry_fails(raw):
    r = run("Λέξη\\index{s}{" + raw + "} εδώ.\n")
    f = r.report["fidelity"]
    assert not f["ok"] and any(s["code"] == "INDEX_FIELDS" for s in f["sequences"]), f


@needs_pandoc
def test_note_mark_without_state_fails():
    r = run("Λέξη\\footnote{Σ.} μετά.\n")
    assert r.report["fidelity"]["ok"]
    r.info.mark_state.clear()
    f = check(r.info, r.prepared, r.doc)
    assert not f["ok"] and any(w["code"] == "MARKER_STATE" for w in f["whitespace"]), f
