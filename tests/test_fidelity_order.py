r"""Fidelity proof sees ORDER and strict whitespace (review findings C1 and I1).

Each test converts a small source with real Pandoc, damages the canonical document in one
way, and asserts the verdict of ``check`` and the error code.  The only things allowed to
differ from a plain reading of the source are the named exceptions (float captions,
block-start whitespace); everything else must fail when moved.
"""
import copy

import pytest

from texcanon import fidelity, pandoc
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


def nodes(doc, t):
    return [n for n in walk(doc["blocks"]) if n.get("t") == t or n.get("type") == t]


def codes(f):
    return [w["code"] for w in f["whitespace"]] + [s["code"] for s in f["sequences"]]


def ops(f):
    return [m["op"] for m in f["mismatches"]]


PARAS = ("Πρώτη παράγραφος εδώ.\n\n"
         "\\begin{verbatim}\nx <- 1\n\\end{verbatim}\n\n"
         "Δεύτερη παράγραφος εκεί.\n\n"
         "Τρίτη \\footnote{Υποσημείωση α.} και \\index{s}{λήμμα}τέλος.\n")


@pytest.fixture(scope="module")
def paras():
    r = run(PARAS)
    assert r.ok, r.report
    assert [b["type"] for b in r.doc["blocks"]] == ["para", "code", "para", "para"]
    return r


# --------------------------------------------------------------------------- C1: order

def test_original_passes(paras):
    f = fid(paras)
    assert f["ok"], f
    assert f["obligations"] == {"content": True, "order": True, "whitespace": True,
                                "captions": True, "code": True}


def test_swapped_paragraphs_fail(paras):
    d = copy.deepcopy(paras.doc)
    b = d["blocks"]
    b[0], b[2] = b[2], b[0]
    f = fid(paras, d)
    assert not f["ok"]
    assert set(ops(f)) & {"moved", "order"}
    assert any(m["line"] in (1, 7) or m.get("from_line") in (1, 7) for m in f["mismatches"])
    assert f["obligations"]["order"] is False and f["obligations"]["content"] is True


def test_code_block_moved_to_the_end_fails(paras):
    d = copy.deepcopy(paras.doc)
    b = d["blocks"]
    b.append(b.pop(1))
    assert not fid(paras, d)["ok"]


def test_reversed_blocks_fail(paras):
    d = copy.deepcopy(paras.doc)
    d["blocks"].reverse()
    assert not fid(paras, d)["ok"]


def test_footnote_moved_to_another_paragraph_fails(paras):
    d = copy.deepcopy(paras.doc)
    p3 = d["blocks"][3]["content"]
    note = next(n for n in p3 if n.get("t") == "note")
    p3.remove(note)
    d["blocks"][0]["content"].append(note)
    assert not fid(paras, d)["ok"]


def test_swapped_list_items_fail():
    res = run("\\begin{itemize}\n\\item Αλφα βήτα\n\\item Γάμμα δέλτα\n\\end{itemize}\n")
    assert res.ok, res.report
    d = copy.deepcopy(res.doc)
    items = d["blocks"][0]["items"]
    items[0], items[1] = items[1], items[0]
    assert not fid(res, d)["ok"]


TABLE = ("\\begin{tabular}{ll}\nαα & ββ \\\\\nγγ & δδ \\\\\n\\end{tabular}\n")


def test_swapped_table_rows_and_cells_fail():
    res = run(TABLE)
    assert res.ok, res.report
    d = copy.deepcopy(res.doc)
    t = nodes(d, "table")[0]
    t["rows"][0], t["rows"][1] = t["rows"][1], t["rows"][0]
    assert not fid(res, d)["ok"]
    d = copy.deepcopy(res.doc)
    c = nodes(d, "table")[0]["rows"][0]["cells"]
    c[0], c[1] = c[1], c[0]
    assert not fid(res, d)["ok"]


FIGS = ("\\begin{figure}\n\\includegraphics{a.pdf}\n\\caption{Πρώτη λεζάντα}\n\\end{figure}\n\n"
        "Κείμενο ενδιάμεσα.\n\n"
        "\\begin{figure}\n\\includegraphics{b.pdf}\n\\caption{Δεύτερη λεζάντα}\n\\end{figure}\n")


def test_swapped_floats_fail():
    res = run(FIGS)
    assert res.report["fidelity"]["ok"], res.report["fidelity"]
    d = copy.deepcopy(res.doc)
    b = d["blocks"]
    assert [x["type"] for x in b] == ["figure", "para", "figure"]
    b[0], b[2] = b[2], b[0]
    assert not fid(res, d)["ok"]


def test_duplicated_and_dropped_paragraph_are_content_errors(paras):
    d = copy.deepcopy(paras.doc)
    d["blocks"].insert(1, copy.deepcopy(d["blocks"][0]))
    f = fid(paras, d)
    assert not f["ok"] and f["obligations"]["content"] is False
    d = copy.deepcopy(paras.doc)
    del d["blocks"][2]
    f = fid(paras, d)
    assert not f["ok"] and f["obligations"]["content"] is False
    assert set(ops(f)) <= {"delete", "insert", "replace"}


# --------------------------------------------------------------------------- markers

MARKS = ("Πρώτη \\index{s}{κλειδί}παράγραφος \\label{lab1}εδώ.\n\n"
         "Δεύτερη παράγραφος \\ref{lab1} εκεί.\n\n"
         "\\includegraphics{pic.pdf}\n\n"
         "Τρίτη παράγραφος.\n")


@pytest.fixture(scope="module")
def marks():
    r = run(MARKS)
    assert r.report["fidelity"]["ok"], r.report["fidelity"]
    return r


@pytest.mark.parametrize("t", ["index", "anchor", "xref"])
def test_moved_inline_marker_fails(marks, t):
    d = copy.deepcopy(marks.doc)
    para = next(b for b in d["blocks"] if b["type"] == "para"
                and any(n.get("t") == t for n in b["content"]))
    n = next(n for n in para["content"] if n.get("t") == t)
    para["content"].remove(n)
    target = next(b for b in d["blocks"] if b["type"] == "para" and b is not para)
    target["content"].append(n)
    assert not fid(marks, d)["ok"]


def test_moved_image_only_block_fails(marks):
    d = copy.deepcopy(marks.doc)
    b = d["blocks"]
    k = next(i for i, x in enumerate(b) if any(n.get("t") == "image" for n in walk(x)))
    b.append(b.pop(k))
    assert not fid(marks, d)["ok"]


# --------------------------------------------------------------------------- I1: whitespace

def test_space_added_after_a_switch_is_caught():
    src = "Το \\en DC.\\gr\nΤι είναι;\n"
    res = run(src)
    f = res.report["fidelity"]
    assert not f["ok"]
    w = [x for x in f["whitespace"] if x["code"] == "WHITESPACE_ADDED"]
    assert w and w[0]["line"] == 2 and w[0]["at"] == "Τ"


def test_lost_and_added_space_inside_a_word():
    res = run("ένα δύο τρίτο\n")
    d = copy.deepcopy(res.doc)
    n = nodes(d, "text")[0]
    n["v"] = "ένα δύοτρίτο"
    assert "WHITESPACE_LOST" in codes(fid(res, d))
    d = copy.deepcopy(res.doc)
    n = nodes(d, "text")[0]
    n["v"] = "ένα δύο τρί τo".replace("o", "ο")
    f = fid(res, d)
    assert not f["ok"]
    res2 = run("ένα δύο\n")
    d = copy.deepcopy(res2.doc)
    nodes(d, "text")[0]["v"] = "έ να δύο"
    assert "WHITESPACE_ADDED" in codes(fid(res2, d))


@pytest.mark.parametrize("src,kind", [
    ("α\\footnote{β} γ\n", "note"),
    ("α $x$ β\n", "math"),
    ("α \\verb|x| β\n", "code"),
])
def test_space_removed_after_inline_object_is_lost(src, kind):
    res = run(src)
    assert res.ok, res.report
    d = copy.deepcopy(res.doc)
    last = [n for n in nodes(d, "text")][-1]
    last["v"] = last["v"].lstrip()
    assert "WHITESPACE_LOST" in codes(fid(res, d))


def test_block_start_exemption():
    assert run("\\section{A}Text\n").ok
    assert run("Α\\footnote{Δείτε} Β\n").ok


def test_leading_space_of_list_item_after_switch_passes():
    src = "\\en \\begin{itemize}\n\\item \\gr\n  (1,1)\n\\end{itemize}\n"
    res = run(src)
    f = res.report["fidelity"]
    assert f["ok"], f


def test_paragraph_split_inside_a_word_is_block_split():
    res = run("αβγδ εζ\n")
    d = copy.deepcopy(res.doc)
    p = d["blocks"][0]
    p["content"][0]["v"] = "αβ"
    p2 = copy.deepcopy(p)
    p2["content"][0]["v"] = "γδ εζ"
    d["blocks"] = [p, p2]
    f = fid(res, d)
    assert not f["ok"] and "BLOCK_SPLIT" in codes(f)


# solutions_short.tex:795 and :1411 as they stand in the book (self-contained excerpt)
SOL = r"""\begin{enumerate}
\item
\begin{enumerate}
\en \item \gr
  (1,1), (1,2), \ldots , (1,6) ,
  \ldots
  (6,1), (6,2), \ldots , (6,6) \\[1ex]
\end{enumerate}
\item
\en (a) \gr Από την Ενότητα,
\en $U(\textbf{y}; \mu) = \frac{n}{\mu}$ και $I(\mu) = \frac{n}{\mu}$.\gr
\en (b) \gr $\frac{U}{\sqrt{I}}$ και το \en CI \gr αποτελέσματος.
\end{enumerate}
"""


def test_solutions_short_patterns():
    res = run(SOL)
    f = res.report["fidelity"]
    ws = {(w["code"], w["at"]) for w in f["whitespace"]}
    lines = {w["line"] for w in f["whitespace"]}
    # \ldots swallows the line end, so "...(6,1)" has no space; "$...$.\gr<NL>\en (b)" has none either
    assert ("WHITESPACE_ADDED", "(") in ws, f
    assert 7 in lines and 12 in lines, f["whitespace"]
    # the leading space of the list item (1,1) after \en \item \gr is NOT reported (block start)
    assert 5 not in lines, f["whitespace"]


# --------------------------------------------------------------------------- code

CODE = "\\begin{Verbatim}\nif x:\n    y <- 1   \n  z\n\\end{Verbatim}\n\nΑ \\verb|a b| β\n"


def test_code_whitespace_edits_fail():
    res = run(CODE)
    assert res.ok, res.report
    for old, new in (("    y", "y"), ("1   ", "1"), ("if x:", "if  x:")):
        d = copy.deepcopy(res.doc)
        c = nodes(d, "code")
        blk = next(b for b in c if b.get("type") == "code")
        assert old in blk["text"]
        blk["text"] = blk["text"].replace(old, new)
        f = fid(res, d)
        assert not f["ok"] and "CODE_TEXT" in codes(f), (old, f)
    d = copy.deepcopy(res.doc)
    v = next(n for n in nodes(d, "code") if "v" in n)
    v["v"] = "ab"
    f = fid(res, d)
    assert not f["ok"] and "VERB_TEXT" in codes(f)


# --------------------------------------------------------------------------- captions (E1)

def cap_ok(src):
    res = run(src)
    f = fid(res)
    assert f["ok"], f
    return res


def test_captions_in_every_position_pass():
    cap_ok("\\begin{table}\n\\begin{tabular}{l}\nα\\\\\n\\end{tabular}\n\\caption{Πίνακας}\n\\end{table}\n")
    cap_ok("\\begin{table}\n\\caption{Πίνακας}\n\\begin{tabular}{l}\nα\\\\\n\\end{tabular}\n\\end{table}\n")
    cap_ok("\\begin{figure}\n\\caption{Λεζάντα}\n\\includegraphics{a.pdf}\n\\end{figure}\n")
    cap_ok("\\begin{figure}\n\\includegraphics{a.pdf}\n\\caption{Λεζάντα}\n\\includegraphics{b.pdf}\n\\end{figure}\n")
    cap_ok("\\begin{table}\n\\begin{tabular}{l}\nα\\\\\n\\end{tabular}\n\\caption{Π1}\n\\end{table}\n\n"
           "\\begin{table}\n\\begin{tabular}{l}\nβ\\\\\n\\end{tabular}\n\\caption{Π2}\n\\end{table}\n")
    cap_ok("\\begin{table}\nΠριν\n\n\\begin{tabular}{l}\nα\\\\\n\\end{tabular}\n\nΜετά\n"
           "\\caption{Π}\n\\end{table}\n")
    cap_ok("\\begin{figure}\n\\includegraphics{a.pdf}\n\\caption{Ίδια}\n\\end{figure}\n\n"
           "\\begin{figure}\n\\includegraphics{b.pdf}\n\\caption{Ίδια}\n\\end{figure}\n")
    cap_ok("\\begin{figure}\n\\includegraphics{a.pdf}\n"
           "\\caption[Σύντομη]{Μακριά\\footnote{Σημ.}\\index{s}{όρος} λεζάντα}\n\\end{figure}\n")
    cap_ok("\\begin{figure}\n\\begin{subfigure}{.5\\textwidth}\n\\includegraphics{a.pdf}\n"
           "\\caption{Υπο α}\n\\end{subfigure}\n\\begin{subfigure}{.5\\textwidth}\n"
           "\\includegraphics{b.pdf}\n\\caption{Υπο β}\n\\end{subfigure}\n"
           "\\caption{Κύρια}\n\\end{figure}\n")


def test_swapped_captions_between_adjacent_figures_fail():
    res = run(FIGS)
    d = copy.deepcopy(res.doc)
    figs = [b for b in d["blocks"] if b["type"] == "figure"]
    figs[0]["caption"], figs[1]["caption"] = figs[1]["caption"], figs[0]["caption"]
    f = fid(res, d)
    assert not f["ok"] and "CAPTION_TEXT" in codes(f)


def test_caption_moved_to_another_float_fails():
    src = ("\\begin{figure}\n\\includegraphics{a.pdf}\n\\end{figure}\n\nΚείμενο.\n\n"
           "\\begin{figure}\n\\includegraphics{b.pdf}\n\\caption{Λεζάντα}\n\\end{figure}\n")
    res = run(src)
    assert res.report["fidelity"]["ok"], res.report["fidelity"]
    d = copy.deepcopy(res.doc)
    figs = [b for b in d["blocks"] if b["type"] == "figure"]
    figs[0]["caption"] = figs[1]["caption"]
    figs[1]["caption"] = []
    f = fid(res, d)
    assert not f["ok"] and "CAPTION_PLACE" in codes(f)


def test_caption_moved_across_a_textless_float_fails():
    src = ("\\begin{figure}\n\\includegraphics{a.pdf}\n\\caption{Λεζάντα}\n\\end{figure}\n\n"
           "\\begin{figure}\n\\includegraphics{b.pdf}\n\\end{figure}\n")
    res = run(src)
    assert res.report["fidelity"]["ok"], res.report["fidelity"]
    d = copy.deepcopy(res.doc)
    figs = [b for b in d["blocks"] if b["type"] == "figure"]
    figs[1]["caption"] = figs[0]["caption"]
    figs[0]["caption"] = []
    f = fid(res, d)
    assert not f["ok"] and "CAPTION_PLACE" in codes(f)


def test_caption_text_altered_and_count_changed():
    res = run(FIGS)
    d = copy.deepcopy(res.doc)
    fig = next(b for b in d["blocks"] if b["type"] == "figure")
    fig["caption"][0]["v"] = fig["caption"][0]["v"].replace("ρ", "ς")
    f = fid(res, d)
    assert not f["ok"] and "CAPTION_TEXT" in codes(f)
    d = copy.deepcopy(res.doc)
    fig = next(b for b in d["blocks"] if b["type"] == "figure")
    fig["caption"] = []
    f = fid(res, d)
    assert not f["ok"] and "CAPTION_COUNT" in codes(f)


def test_description_list_passes():
    res = run("\\begin{description}\n\\item[όρος] ορισμός εδώ\n\\item[άλλος] άλλος ορισμός\n"
              "\\end{description}\n")
    assert fid(res)["ok"], fid(res)


# --------------------------------------------------------------------------- soundness

def test_verdict_does_not_depend_on_diagnosis(paras, monkeypatch):
    monkeypatch.setattr(fidelity, "localise", lambda a, b: [])
    d = copy.deepcopy(paras.doc)
    b = d["blocks"]
    b[0], b[2] = b[2], b[0]
    f = fid(paras, d)
    assert f["ok"] is False
    assert any(m["op"] == "unexplained" for m in f["mismatches"])


def test_equality_path_never_localises(paras, monkeypatch):
    def boom(*a, **k):
        raise AssertionError("localise called on the equality path")
    monkeypatch.setattr(fidelity, "localise", boom)
    assert fid(paras)["ok"]


def test_wrongly_shaped_node_is_invalid_doc_not_an_exception(paras):
    d = copy.deepcopy(paras.doc)
    d["blocks"][0]["content"].append(copy.deepcopy(d["blocks"][2]))
    f = fid(paras, d)
    assert f["ok"] is False
    assert "INVALID_DOC" in codes(f)


def test_spans_still_assigned_and_cover_the_stream_once():
    res = run(PARAS)
    n = len(res.info.stream)
    starts = [x["src"]["start"] for x in nodes(res.doc, "text")]
    assert all("start" in x["src"] and "end" in x["src"] for x in nodes(res.doc, "text"))
    assert starts == sorted(starts) and len(set(starts)) == len(starts)
    f = res.report["fidelity"]
    assert f["chars"] == n == f["doc_chars"]
    assert f["main_chars"] <= n
