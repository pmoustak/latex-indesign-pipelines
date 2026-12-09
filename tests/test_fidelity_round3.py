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


# =========================================================================== 2α / E1c: a heading's \label
# Decision 8/12: a \label after \chapter/\section/\subsection/\subsubsection belongs to the heading
# when only blanks, ONE line end and comments stand between "}" and \label.  A blank line, text,
# \index or any other command between: the label stays where it is written.

def heading_and_body(doc):
    b = doc["blocks"]
    h = next(x for x in b if x["type"] == "heading")
    body = b[b.index(h) + 1]
    return h, body


def strip_src(node):
    if isinstance(node, dict):
        return {k: strip_src(v) for k, v in node.items() if k != "src"}
    if isinstance(node, list):
        return [strip_src(v) for v in node]
    return node


E1C_IN = ["\\section{Τίτλος}\\label{s}\nΣώμα.\n", "\\section{Τίτλος}\n\\label{s}\nΣώμα.\n",
          "\\section{Τίτλος}  \n   \\label{s}\nΣώμα.\n", "\\section{Τίτλος}% σχόλιο\n\\label{s}\nΣώμα.\n",
          "\\section{Τίτλος}\n% σχόλιο\n\\label{s}\nΣώμα.\n", "\\chapter{Τίτλος}\n\\label{s}\nΣώμα.\n",
          "\\subsection{Τίτλος}\n\\label{s}\nΣώμα.\n", "\\subsubsection{Τίτλος}\n\\label{s}\nΣώμα.\n"]


@pytest.mark.parametrize("src", E1C_IN)
def test_heading_label_goes_inside_the_heading(src):
    r = accepts(src)
    h, body = heading_and_body(r.doc)
    assert h["content"][-1] == {"t": "anchor", "id": "s", "src": h["content"][-1]["src"]}
    assert not any(n.get("t") == "anchor" for n in body["content"])


def test_same_line_and_next_line_give_the_same_canonical():
    a = accepts(E1C_IN[0]).doc
    b = accepts(E1C_IN[1]).doc
    assert strip_src(a["blocks"]) == strip_src(b["blocks"])


@pytest.mark.parametrize("src", ["\\section{Τίτλος}\n\n\\label{s}\nΣώμα.\n",
                                 "\\section{Τίτλος}\nΚείμενο \\label{s} σώμα.\n",
                                 "\\section{Τίτλος}\n\\index{s}{λ}\\label{s}\nΣώμα.\n",
                                 "\\section{Τίτλος}\n\\noindent\\label{s}\nΣώμα.\n",
                                 "\\section{Τίτλος}\n% σχόλιο\n\n\\label{s}\nΣώμα.\n"])
def test_heading_label_stays_where_written(src):
    r = accepts(src)
    h, body = heading_and_body(r.doc)
    assert not any(n.get("t") == "anchor" for n in h["content"])
    assert any(n.get("t") == "anchor" for n in body["content"])


def test_heading_label_moved_out_of_the_heading_fails():
    r = accepts(E1C_IN[1])

    def out(d):
        h, body = heading_and_body(d)
        body["content"].insert(0, h["content"].pop())
    d = copy.deepcopy(r.doc)
    out(d)
    assert not fid(r, d)["ok"]


# =========================================================================== 2β: a defarea title with rewrites inside
# The title is copied into the container token; the rewrites inside it (control space, \verb,
# \hspace) used to overlap the copy (c05:1105, which made Pandoc fail on the whole chapter).

@pytest.mark.parametrize("src,title", [
    ("Πριν.\n\n\\begin{defarea}{Επίπεδο $\\alpha$ \\ (σημαντικότητας)}\nΚείμενο.\n\\end{defarea}\n\nΜετά.\n",
     "(σημαντικότητας)"),
    ("Πριν.\n\n\\begin{defarea}{Τίτλος\\hspace{1cm}εδώ}\nΚείμενο.\n\\end{defarea}\n\nΜετά.\n", "Τίτλος εδώ"),
    ("Πριν.\n\n\\begin{defarea}{Τίτλος \\verb|x y| εδώ}\nΚείμενο.\n\\end{defarea}\n\nΜετά.\n", "εδώ"),
])
def test_defarea_title_with_rewrites_converts(src, title):
    r = accepts(src)
    c = next(n for n in walk(r.doc["blocks"]) if n.get("type") == "container")
    t = "".join(n.get("v", "") for n in walk(c["title"]) if n.get("t") in ("text", "code"))
    assert title in t, c["title"]


# =========================================================================== DIFF-1a: size environments
# \begin{small}..\end{small} (also footnotesize, scriptsize) changes the font size, prints nothing;
# Pandoc kept the whole environment raw (RAW_NODE: c02:2364 lost the exercises).  Now they are
# layout environments: their content converts as if they were not there.

@pytest.mark.parametrize("env", ["small", "footnotesize", "scriptsize"])
def test_size_environment_is_transparent(env):
    src = ("Πριν.\n\n\\begin{" + env + "}\n\\section*{Ασκήσεις}\n\\begin{enumerate}[label=1.\\arabic*]\n"
           "\\item Πρώτη.\n\\item Δεύτερη.\n\\end{enumerate}\n\\end{" + env + "}\n\nΜετά.\n")
    r = accepts(src)
    types = [b["type"] for b in r.doc["blocks"]]
    assert types == ["para", "heading", "list", "para"], types
    assert not [i for i in r.report["issues"] if i["level"] == "error"], r.report["issues"]


def test_size_environment_inside_a_paragraph_keeps_it_one_paragraph():
    r = accepts("Αρχή\n\\begin{small}\nμικρά\n\\end{small}\nτέλος.\n")
    assert [b["type"] for b in r.doc["blocks"]] == ["para"]


# =========================================================================== DIFF-1b: \footnotetext (pending item 5)
# The book's 12 uses: \renewcommand\thefootnote{}% then \footnotetext{$^*$...}: an unnumbered
# footnote, no mark in the text.  Named exception: a note node with numbered=false; its start
# marker prints nothing (invisible for W2).  \footnotetext without an empty \thefootnote: refused.

FNT = ("Κείμενο της παραγράφου.\n\\renewcommand\\thefootnote{}%\n"
       "\\footnotetext{$^*$Οι ενότητες με αστερίσκο είναι προαιρετικές.}\n"
       "\\renewcommand\\thefootnote{\\arabic{footnote}}\n\nΕπόμενη\\footnote{Κανονική.} παράγραφος.\n")


def notes(doc):
    return [n for n in walk(doc["blocks"]) if n.get("t") == "note"]


def test_footnotetext_is_an_unnumbered_note():
    r = accepts(FNT)
    ns = notes(r.doc)
    assert [n.get("numbered", True) for n in ns] == [False, True]
    assert "προαιρετικές" in "".join(t["v"] for t in walk(ns[0]["blocks"]) if t.get("t") == "text")
    assert r.report["schema_errors"] == []
    assert not [i for i in r.report["issues"] if i["level"] == "error"], r.report["issues"]


@pytest.mark.parametrize("mutate", [
    lambda d: notes(d)[0].pop("numbered"),                       # becomes numbered
    lambda d: notes(d)[1].__setitem__("numbered", False),        # the numbered one loses its mark
])
def test_footnotetext_numbering_is_checked(mutate):
    r = accepts(FNT)
    d = copy.deepcopy(r.doc)
    mutate(d)
    assert not fid(r, d)["ok"]


def test_footnotetext_without_empty_thefootnote_is_refused():
    r = run("Κείμενο.\\footnotetext{Σημείωση.}\n")
    assert not r.ok


# =========================================================================== DIFF-1c: \mbox{\boldmath ...}
# c02:205 \item {\mbox{\boldmath$P(A \mid B) = ...$}}: \boldmath only switches math to bold (prints
# nothing; Pandoc does not know it and kept the whole \mbox raw); \mbox prints its argument.

@pytest.mark.parametrize("src", ["Πριν {\\mbox{\\boldmath$P(A \\mid B) = 1$}} μετά.\n",
                                 "Πριν \\mbox{λέξη} μετά.\n",
                                 "\\begin{itemize}\n\\item {\\mbox{\\boldmath$P(A) = 1$}}\n\\end{itemize}\n"])
def test_mbox_and_boldmath_convert(src):
    r = accepts(src)
    assert not [i for i in r.report["issues"] if i["level"] == "error"], r.report["issues"]


# =========================================================================== Group 2: structure that prints no character
# KB-6 / ORDER-3: an empty cell or row added or removed in the middle of a table (text changes
# column or row) passed; ORDER-4: an empty \item (prints a bullet or a number) added or removed
# passed; KB-1: a block with only an empty text node passed.  Now the table grid (which cells
# hold printed text) and the item count of every list are compared, and such a block is EMPTY_BLOCK.

def table_rows(d):
    return next(n for n in walk(d["blocks"]) if n.get("type") == "table")["rows"]


def empty_cell(like):
    return dict(copy.deepcopy(like), blocks=[])


def test_empty_cell_added_or_removed_fails():
    r = accepts("\\begin{tabular}{lll}\na & & b \\\\\nc & d & e \\\\\n\\end{tabular}\n\nΜετά.\n")

    def drop_middle(d):
        del table_rows(d)[0]["cells"][1]

    def add_middle(d):
        cells = table_rows(d)[1]["cells"]
        cells.insert(1, empty_cell(cells[0]))
    for fn in (drop_middle, add_middle):
        d = copy.deepcopy(r.doc)
        fn(d)
        f = fid(r, d)
        assert not f["ok"] and "TABLE_SHAPE" in codes(f), f


def test_empty_row_added_or_removed_fails():
    r = accepts("\\begin{tabular}{l}\nA \\\\\n\\\\\nB \\\\\n\\end{tabular}\n\nΜετά.\n")

    def drop_row(d):
        del table_rows(d)[1]

    def add_row(d):
        rows = table_rows(d)
        rows.insert(1, copy.deepcopy(rows[1]))
    for fn in (drop_row, add_row):
        d = copy.deepcopy(r.doc)
        fn(d)
        f = fid(r, d)
        assert not f["ok"] and "TABLE_SHAPE" in codes(f), f


def test_empty_item_added_or_removed_fails():
    r = accepts("\\begin{enumerate}\n\\item Α\n\\item\n\\item Β\n\\end{enumerate}\n\nΜετά.\n")

    def drop_item(d):
        lst = next(n for n in walk(d["blocks"]) if n.get("type") == "list")
        del lst["items"][1]

    def add_item(d):
        lst = next(n for n in walk(d["blocks"]) if n.get("type") == "list")
        lst["items"].insert(0, [])
    for fn in (drop_item, add_item):
        d = copy.deepcopy(r.doc)
        fn(d)
        f = fid(r, d)
        assert not f["ok"] and "LIST_ITEMS" in codes(f), f


def test_block_with_only_empty_text_fails():
    r = accepts("Άλφα βήτα.\n\nΤελευταία.\n")
    d = copy.deepcopy(r.doc)
    d["blocks"].insert(1, {"type": "para", "src": {"line": 1},
                           "content": [{"t": "text", "v": "", "lang": "el", "src": {"line": 1}}]})
    f = fid(r, d)
    assert not f["ok"] and "EMPTY_BLOCK" in codes(f), f


@pytest.mark.parametrize("src", [
    "\\begin{tabular}{lll}\nΑ & Β \\\\\n\\hline\nΓ & Δ & Ε \\\\ \\hline\n\\end{tabular}\n\nΜετά.\n",
    "\\begin{tabular}{ll}\n\\multicolumn{2}{c}{Τίτλος} \\\\\nΑ & Β \\\\\n\\end{tabular}\n\nΜετά.\n",
    "\\begin{tabular}{ll}\nΑ & \\\\\n & Β\n\\end{tabular}\n\nΜετά.\n",
    "\\begin{itemize}\n\\item Α\n  \\begin{enumerate}\n  \\item Β\n  \\item Γ\n  \\end{enumerate}\n\\item Δ\n\\end{itemize}\n",
    "\\begin{description}\n\\item[Όρος] Ορισμός.\n\\item[Άλλος] Άλλο.\n\\end{description}\n",
])
def test_ordinary_tables_and_lists_still_pass(src):
    accepts(src)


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
