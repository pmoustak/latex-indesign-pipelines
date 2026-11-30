"""Regression on the real chapter (La2X2In/c01.tex), when it is present next to the repo."""
from pathlib import Path

import pytest

from texcanon import pandoc, qa
from texcanon.pipeline import convert_file

C01 = Path(__file__).resolve().parents[2] / "c01.tex"

try:
    EXE = pandoc.find_pandoc()
except pandoc.PandocError:          # pragma: no cover
    EXE = None


@pytest.mark.skipif(EXE is None or not C01.is_file(), reason="c01.tex or Pandoc not available")
def test_c01_text_is_reproduced_exactly():
    res = convert_file(C01, exe=EXE)
    f = res.report["fidelity"]
    assert f["ok"], {k: f[k] for k in ("mismatches", "whitespace", "sequences")}
    assert f["chars"] == f["doc_chars"] > 70000
    assert res.report["schema_errors"] == []
    # only source defects remain: QA findings (placeholders, ...), the stray "." after a caption
    assert {i["code"] for i in res.report["issues"]} <= set(qa.KINDS) | {"TEXT_IN_FIGURE"}
