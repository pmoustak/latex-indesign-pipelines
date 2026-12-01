r"""Analyzer additions the global fidelity check relies on (no Pandoc needed)."""
from pathlib import Path

import pytest

from texcanon.latex import analyze, verbatim_text
from texcanon.policy import load_policy

P = load_policy()
HERE = Path(__file__).resolve().parent
FIXTURE = HERE / "fixtures" / "mini_chapter.tex"
C01 = HERE.parents[1] / "c01.tex"


def spans_text(src, info):
    return [[src[a:b] for a, b in lst] for lst in info.caption_args]


def test_caption_args_cover_short_and_long():
    src = "\\begin{figure}\n\\caption[s]{l}\n\\end{figure}\n\\begin{figure}\n\\caption{only}\n\\end{figure}\n"
    info = analyze(src, P)
    assert spans_text(src, info) == [["s", "l"], ["only"]]
    assert len(info.captions) == len(info.caption_args) == 2


def test_caption_args_real_c01_case():
    src = "\\begin{figure}\n\\caption[List of figure caption goes here]{Λεζάντα \\textit{x}}\n\\end{figure}\n"
    info = analyze(src, P)
    assert spans_text(src, info) == [["List of figure caption goes here", "Λεζάντα \\textit{x}"]]
    # the printed characters of both arguments lie inside the spans
    inside = [c for c in info.stream if any(a <= c.start < b for a, b in info.caption_args[0])]
    assert len(inside) == len(info.stream)


def test_caption_floats_extent():
    src = ("\\begin{figure}\n\\includegraphics{a.pdf}\n\\caption{A}\n\\end{figure}\n"
           "\\caption{outside}\n")
    info = analyze(src, P)
    (b, e), (b2, e2) = info.caption_floats
    assert src[b:].startswith("\\begin{figure}") and src[e:].startswith("\\end{figure}")
    assert (b2, e2) == (-1, -1)


def test_ref_and_graphic_start_offsets():
    src = "α \\label{k} β \\ref{k}\n\\includegraphics[width=1cm]{p.pdf}\n"
    info = analyze(src, P)
    assert [(r.kind, src[r.start:r.start + 4]) for r in info.refs] == [("label", "\\lab"), ("ref", "\\ref")]
    assert [src[g.start:g.start + 16] for g in info.graphics] == ["\\includegraphics"]


def test_graphic_default_start_keeps_old_constructor_working():
    from texcanon.latex import Graphic, RefEntry
    assert Graphic("x.png", None, 1).start == -1
    assert RefEntry("ref", "k", 1).start == -1


def test_verbatim_text_is_the_builder_expression():
    src = "\\begin{verbatim}\nx <- 1\n  y\n  \\end{verbatim}\n"
    info = analyze(src, P)
    (v,) = info.verbatims
    assert verbatim_text(info, v) == "x <- 1\n  y"


@pytest.mark.parametrize("path", [FIXTURE, C01])
def test_stream_starts_are_non_decreasing(path):
    if not path.is_file():
        pytest.skip("source not available")
    info = analyze(path.read_bytes().decode("utf-8").lstrip("﻿"), P)
    starts = [c.start for c in info.stream]
    assert starts == sorted(starts)
    assert [i.start for i in info.indexes] == sorted(i.start for i in info.indexes)
