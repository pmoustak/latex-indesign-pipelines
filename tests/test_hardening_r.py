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


@needs_pandoc
def test_note_mark_without_state_fails():
    r = run("Λέξη\\footnote{Σ.} μετά.\n")
    assert r.report["fidelity"]["ok"]
    r.info.mark_state.clear()
    f = check(r.info, r.prepared, r.doc)
    assert not f["ok"] and any(w["code"] == "MARKER_STATE" for w in f["whitespace"]), f
