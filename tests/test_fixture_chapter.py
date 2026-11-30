"""End-to-end regression on a synthetic chapter that lives in the repository.

It exercises what the real chapter does (language switches, index ranges, footnote,
figure, table, list, display and inline math, verbatim, \\verb, end-of-line %, control
space, ligatures, quotes, URL) and carries known QA findings, so the suite does not
depend on ../c01.tex.
"""
from pathlib import Path

import pytest

from texcanon import pandoc
from texcanon.pipeline import convert, convert_file

FIXTURE = Path(__file__).with_name("fixtures") / "mini_chapter.tex"

try:
    EXE = pandoc.find_pandoc()
except pandoc.PandocError:          # pragma: no cover
    EXE = None

pytestmark = pytest.mark.skipif(EXE is None, reason="Pandoc not available")


@pytest.fixture(scope="module")
def res():
    return convert_file(FIXTURE, exe=EXE)


def walk(n):
    if isinstance(n, dict):
        yield n
        for v in n.values():
            yield from walk(v)
    elif isinstance(n, list):
        for v in n:
            yield from walk(v)


def test_text_is_reproduced_exactly(res):
    f = res.report["fidelity"]
    assert f["ok"], {k: f[k] for k in ("mismatches", "whitespace", "sequences")}
    assert f["mismatch_count"] == 0 and f["whitespace_count"] == 0
    assert f["chars"] == f["doc_chars"] > 900
    assert res.report["schema_errors"] == []


def test_only_expected_issues_and_gate_passes(res):
    errors = [i for i in res.report["issues"] if i["level"] == "error"]
    assert errors == []
    assert res.ok
    assert res.report["qa"] == {"SLASH_ALTERNATIVE": 1, "LATIN_IN_GREEK": 1,
                                "SWITCH_EATS_SPACE": 1, "INDEX_RANGE": 1}


def test_tex_conventions_are_applied(res):
    text = "".join(n["v"] for n in walk(res.doc["blocks"]) if n.get("t") == "text")
    assert "10–20" in text and "παύλα — όπως" in text
    assert "“εισαγωγικό”" in text and "‘απλό’" in text
    assert "κέντρο.Αυτή" in text                         # end-of-line % joins, like TeX
    assert "Ενότητα " in text                       # ~ is a no-break space
    assert "Reports)του" in text                         # the space eaten by \gr is reported, not repaired


def test_languages_and_structure(res):
    nodes = list(walk(res.doc["blocks"]))
    assert {n["lang"] for n in nodes if n.get("t") == "text" and n["v"].strip() in ("R", "Python")} == {"en"}
    blocks = {n.get("type") for n in nodes}              # block elements
    inlines = {n.get("t") for n in nodes}                # inline elements
    assert {"heading", "list", "figure", "table", "code", "para"} <= blocks
    assert {"note", "math", "emph", "strong"} <= inlines
    assert any(n.get("t") == "code" and n.get("v") == "mean(y)" for n in nodes)


def test_same_hash_from_text_and_file(res):
    again = convert(FIXTURE.read_bytes().decode("utf-8"), exe=EXE)
    assert again.doc["source"]["sha256"] == res.doc["source"]["sha256"]


def test_conversion_is_deterministic(res):
    again = convert_file(FIXTURE, exe=EXE)
    assert again.doc == res.doc
