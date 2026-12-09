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


@pytest.mark.parametrize("src", ["\\renewcommand\\thefootnote{\\arabic{footnote}}\nΚείμενο.\n",
                                 "\\renewcommand\\thefootnote{}%\nΚείμενο.\n",
                                 "\\renewcommand{\\thesubsection}{A.0.\\arabic{subsection}}\nΚείμενο.\n",
                                 "\\begin{enumerate}[label=\\thechapter.\\arabic{*}]\n\\item Α.\n\\end{enumerate}\n"])
def test_counter_commands_in_definitions_and_list_options_stay_silent(src):
    """The book's uses: inside \\renewcommand (a definition, skipped) and list options."""
    r = accepts(src)
    assert "UNKNOWN_COMMAND" not in {i["code"] for i in r.report["issues"]}
