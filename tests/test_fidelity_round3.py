r"""Round 3 of the adversarial review (docs/research/2026-12-08-fidelity-attack-round3.md), fixed
in the order approved on 9/12/2026.  The repro scripts are in ..\ref-build\fidelity\2026-12-08\r3_*\.
"""
import copy

import pytest

from texcanon import pandoc
from texcanon.fidelity import check
from texcanon.pipeline import convert

try:
    EXE = pandoc.find_pandoc()
except pandoc.PandocError:          # pragma: no cover
    EXE = None
pytestmark = pytest.mark.skipif(EXE is None, reason="Pandoc not available")


def run(src):
    return convert(src, exe=EXE)


def fid(res, doc=None):
    return check(res.info, res.prepared, doc if doc is not None else res.doc)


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


def codes(f):
    return [w["code"] for w in f["whitespace"]] + [s["code"] for s in f["sequences"]]


def accepts(src):
    r = run(src)
    assert r.report["fidelity"]["ok"], r.report["fidelity"]
    return r


# =========================================================================== CONTENT-1
# \arabic{..} and \thefootnote print a number; as "layout" they were dropped with ok=True.

@pytest.mark.parametrize("src", ["Σελίδα \\arabic{page} τέλος.\n", "Σημ. \\thefootnote τέλος.\n",
                                 "Κεφάλαιο \\arabic{chapter}, ενότητα \\arabic{section}.\n"])
def test_counter_commands_in_text_fail_closed(src):
    r = run(src)
    f = r.report["fidelity"]
    assert not f["ok"] and "UNKNOWN_COMMAND" in codes(f), f


# =========================================================================== KB-3, KB-5, CONTENT-6, KB-2: accents
# An accent over \i, \j, a control space or nothing prints a glyph; the analyzer gave none, so the
# faithful document failed and a document WITHOUT the glyph passed (c04:50, {\ }\^{\ }).  The
# Unicode form of a bare accent follows the usual convention (Pandoc's): {} → the spacing
# ASCII character for ' ` ^ ~ and the combining mark alone for " = .; {\ } → U+00A0 + combining;
# \i, \j → ı, ȷ + combining.  KB-2: TeX skips blanks (and one line end) before the argument.

ACCENT_CASES = [("na\\\"{\\i}ve", "naı̈ve"), ("x{\\ }\\^{\\ }y", "x  ̂y"),
                ("x\\^{}y", "x^y"), ("x\\~{}y", "x~y"), ("x\\'{}y", "x'y"), ("x\\\"{}y", "ẍy"),
                ("x\\={}y", "x̄y"), ("\\'{\\j}", "ȷ́"),
                ("Cram\\' {e}r", "Cramér"), ("Cram\\' e r", "Cramé r"), ("Cram\\'\n{e}r", "Cramér")]


@pytest.mark.parametrize("src,printed", ACCENT_CASES)
def test_accent_prints_its_glyph(src, printed):
    r = accepts("Α " + src + " Β.\n")
    assert "".join(n["v"] for n in texts(r.doc)) == "Α " + printed + " Β."


@pytest.mark.parametrize("src,printed", [c for c in ACCENT_CASES if not c[0].startswith("Cram")])
def test_accent_glyph_cannot_be_deleted(src, printed):
    r = accepts("Α " + src + " Β.\n")
    d = copy.deepcopy(r.doc)
    for n in texts(d):
        for ch in ("̈", "̂", "́", "̄", "^", "~", "'"):
            n["v"] = n["v"].replace(ch, "")
    assert not fid(r, d)["ok"]


# =========================================================================== REVIEW-3: an explicit exe is verified too

def test_convert_verifies_an_explicit_executable(monkeypatch, tmp_path):
    fake = tmp_path / "pandoc.exe"
    fake.write_bytes(b"not the locked build")

    def forbidden(*a, **k):
        raise AssertionError("an unverified executable was run")

    monkeypatch.setattr(pandoc.subprocess, "run", forbidden)
    with pytest.raises(pandoc.PandocError, match="sha256"):
        convert("Κείμενο.\n", exe=fake)


@pytest.mark.parametrize("src", ["\\renewcommand\\thefootnote{\\arabic{footnote}}\nΚείμενο.\n",
                                 "\\renewcommand\\thefootnote{}%\nΚείμενο.\n",
                                 "\\renewcommand{\\thesubsection}{A.0.\\arabic{subsection}}\nΚείμενο.\n",
                                 "\\begin{enumerate}[label=\\thechapter.\\arabic{*}]\n\\item Α.\n\\end{enumerate}\n"])
def test_counter_commands_in_definitions_and_list_options_stay_silent(src):
    """The book's uses: inside \\renewcommand (a definition, skipped) and list options."""
    r = accepts(src)
    assert "UNKNOWN_COMMAND" not in {i["code"] for i in r.report["issues"]}
