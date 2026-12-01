r"""The global check on real data: no false failures, marker/caption bookkeeping, speed."""
import copy
import time
from pathlib import Path

import pytest

from texcanon import fidelity, pandoc
from texcanon.fidelity import check
from texcanon.pipeline import convert_file

HERE = Path(__file__).resolve().parent
FIXTURE = HERE / "fixtures" / "mini_chapter.tex"
C01 = HERE.parents[1] / "c01.tex"

try:
    EXE = pandoc.find_pandoc()
except pandoc.PandocError:          # pragma: no cover
    EXE = None
pytestmark = pytest.mark.skipif(EXE is None, reason="Pandoc not available")


def marker_counts(doc):
    def walk(n):
        if isinstance(n, dict):
            yield n
            for v in n.values():
                yield from walk(v)
        elif isinstance(n, list):
            for v in n:
                yield from walk(v)
    c = {"index": 0, "anchor": 0, "xref": 0, "image": 0}
    for n in walk(doc["blocks"]):
        if n.get("t") in c:
            c[n["t"]] += 1
    return c


def caption_groups(doc):
    n = 0

    def walk(x):
        nonlocal n
        if isinstance(x, dict):
            if x.get("type") in ("figure", "table") and (x.get("caption") or x.get("short_caption")):
                n += 1
            for v in x.values():
                walk(v)
        elif isinstance(x, list):
            for v in x:
                walk(v)
    walk(doc["blocks"])
    return n


def test_fixture_markers_and_captions():
    res = convert_file(FIXTURE, exe=EXE)
    f = res.report["fidelity"]
    assert f["ok"], f
    assert caption_groups(res.doc) == 2
    mc = marker_counts(res.doc)
    assert mc["index"] == len(res.info.indexes)
    assert mc["image"] == len(res.info.graphics)
    assert mc["anchor"] + mc["xref"] == len(res.info.refs)
    assert f["obligations"] == {"content": True, "order": True, "whitespace": True,
                                "captions": True, "code": True}


@pytest.mark.skipif(not C01.is_file(), reason="c01.tex not available")
def test_c01_markers_captions_and_speed():
    res = convert_file(C01, exe=EXE)
    f = res.report["fidelity"]
    assert f["ok"], f
    assert caption_groups(res.doc) == 10
    mc = marker_counts(res.doc)
    assert mc["index"] == len(res.info.indexes)
    assert mc["image"] == len(res.info.graphics)
    assert mc["anchor"] + mc["xref"] == len(res.info.refs)
    t = time.perf_counter()
    check(res.info, res.prepared, res.doc)
    assert time.perf_counter() - t < 0.2 * 5          # 0.2 s on a quiet machine; generous for CI noise

    paras = [i for i, b in enumerate(res.doc["blocks"])
             if b["type"] == "para" and sum(len(n.get("v", "")) for n in b["content"]) > 60]
    d = copy.deepcopy(res.doc)
    a, b = paras[3], paras[-3]
    d["blocks"][a], d["blocks"][b] = d["blocks"][b], d["blocks"][a]
    t = time.perf_counter()
    bad = check(res.info, res.prepared, d)
    assert time.perf_counter() - t < 2
    assert not bad["ok"] and {m["op"] for m in bad["mismatches"]} <= {"moved", "order"}
    assert bad["obligations"]["content"] and not bad["obligations"]["order"]

    d = copy.deepcopy(res.doc)
    d["blocks"].reverse()
    t = time.perf_counter()
    assert not check(res.info, res.prepared, d)["ok"]
    assert time.perf_counter() - t < 5


@pytest.mark.skipif(not C01.is_file(), reason="c01.tex not available")
def test_spans_are_strictly_increasing_and_cover_the_stream_once():
    res = convert_file(C01, exe=EXE)
    f = res.report["fidelity"]
    assert f["main_chars"] <= f["chars"] == f["doc_chars"]
    starts = []
    for b in res.doc["blocks"]:
        if b["type"] == "para":
            starts += [n["src"]["start"] for n in b["content"] if n.get("t") == "text" and "start" in n["src"]]
    assert starts == sorted(starts) and len(set(starts)) == len(starts)


def test_localise_is_fast_and_exact_on_big_sequences():
    a = list(range(60000))
    b = a[:1000] + a[2000:] + a[1000:2000]
    t = time.perf_counter()
    ops = fidelity.localise(a, b)
    assert time.perf_counter() - t < 3
    # the opcodes tile both sequences
    assert ops[0][1] == 0 and ops[0][3] == 0 and ops[-1][2] == len(a) and ops[-1][4] == len(b)
    for (_, _, i2, _, j2), (_, i1, _, j1, _) in zip(ops, ops[1:]):
        assert (i2, j2) == (i1, j1)
