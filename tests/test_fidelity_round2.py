r"""Round 2 of the adversarial review of the fidelity check
(docs/research/2026-12-01-fidelity-attack-round2.md): every confirmed bypass must fail, every
confirmed false failure must pass.  One section per finding, in the order they were fixed.
"""
import copy
from pathlib import Path

import pytest

from texcanon import pandoc
from texcanon.fidelity import check
from texcanon.pipeline import convert, convert_file

try:
    EXE = pandoc.find_pandoc()
except pandoc.PandocError:          # pragma: no cover
    EXE = None
pytestmark = pytest.mark.skipif(EXE is None, reason="Pandoc not available")

C01 = Path(__file__).resolve().parents[2] / "c01.tex"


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


def accepts(src):
    res = run(src)
    f = fid(res)
    assert f["ok"], f
    return res


def rejects(res, fn):
    d = copy.deepcopy(res.doc)
    fn(d)
    f = fid(res, d)
    assert not f["ok"], f"mutation accepted: {f}"
    return f


def codes(f):
    return [w["code"] for w in f["whitespace"]] + [s["code"] for s in f["sequences"]]


def content_lists(doc):
    """Every inline list that belongs to a block (para / marks / heading content), in order."""
    return [n["content"] for n in walk(doc["blocks"]) if isinstance(n.get("content"), list)]


def find(lst, t):
    return next(k for k, n in enumerate(lst) if n.get("t") == t)


# =========================================================================== Α1: whitespace at markers
# A marker that prints something (\ref, \includegraphics, the footnote mark) is compared like a
# printed character: the whitespace before it, and after it, is strict, and at the start of a
# block it is the block's first token.  \index and \label print nothing; LaTeX keeps one space
# across them (\@bsphack/\@esphack), so the side of the space does not matter for them.

def strip_text_before(t):
    def fn(d):
        for lst in content_lists(d):
            for k, n in enumerate(lst):
                if n.get("t") == t and k and lst[k - 1].get("t") == "text":
                    lst[k - 1]["v"] = lst[k - 1]["v"].rstrip(" ")
                    return
        raise AssertionError("no text before " + t)
    return fn


def move_space_after(t):
    def fn(d):
        for lst in content_lists(d):
            for k, n in enumerate(lst):
                if n.get("t") == t and k and lst[k - 1].get("t") == "text" and lst[k + 1].get("t") == "text":
                    lst[k - 1]["v"] = lst[k - 1]["v"].rstrip(" ")
                    lst[k + 1]["v"] = " " + lst[k + 1]["v"]
                    return
        raise AssertionError("no text around " + t)
    return fn


@pytest.mark.parametrize("src,t", [("Σχήμα \\ref{a} δείχνει.\n", "xref"),
                                   ("Λέξη \\footnote{Σημείωση εδώ.}επόμενη λέξη.\n", "note"),
                                   ("Λέξη \\footnote{Σημείωση εδώ.} επόμενη λέξη.\n", "note"),
                                   ("Πριν \\includegraphics{a.png} μετά.\n", "image")])
def test_space_before_a_printing_marker_is_strict(src, t):
    r = accepts(src)
    f = rejects(r, strip_text_before(t))
    assert "WHITESPACE_LOST" in codes(f), f


@pytest.mark.parametrize("src,t", [("Δες a \\ref{x}b τέλος.\n", "xref"),
                                   ("Δες a \\includegraphics{x.png}b τέλος.\n", "image")])
def test_space_moved_across_a_printing_marker_fails(src, t):
    r = accepts(src)
    rejects(r, move_space_after(t))


def test_space_added_before_a_footnote_mark_fails():
    r = accepts("Λέξη\\footnote{Σημείωση εδώ.}επόμενη.\n")

    def add(d):
        lst = content_lists(d)[0]
        lst[find(lst, "note") - 1]["v"] += " "
    f = rejects(r, add)
    assert "WHITESPACE_ADDED" in codes(f), f


def test_space_between_two_notes_is_strict():
    r = accepts("Α\\footnote{x.} \\footnote{y.}Β.\n")

    def drop(d):
        lst = content_lists(d)[0]
        k = find(lst, "note")
        assert lst[k + 1] == {"t": "text", "v": " ", "lang": lst[k + 1]["lang"], "src": lst[k + 1]["src"]}
        del lst[k + 1]
    rejects(r, drop)


@pytest.mark.parametrize("src,t", [("\\ref{x} δείχνει ότι.\n", "xref"),
                                   ("\\includegraphics{a.png} δείχνει.\n", "image"),
                                   ("\\begin{itemize}\n\\item \\ref{x} δείχνει.\n\\end{itemize}\n", "xref")])
def test_space_after_a_block_initial_printing_marker_is_strict(src, t):
    r = accepts(src)

    def drop(d):
        for lst in content_lists(d):
            k = next((k for k, n in enumerate(lst) if n.get("t") == t), None)
            if k is not None:
                assert lst[k + 1]["v"].startswith(" ")
                lst[k + 1]["v"] = lst[k + 1]["v"][1:]
                return
        raise AssertionError
    f = rejects(r, drop)
    assert "WHITESPACE_LOST" in codes(f), f


def test_space_added_after_a_block_initial_ref_fails():
    r = accepts("\\ref{x}δείχνει ότι.\n")

    def add(d):
        lst = content_lists(d)[0]
        lst[find(lst, "xref") + 1]["v"] = " " + lst[find(lst, "xref") + 1]["v"]
    f = rejects(r, add)
    assert "WHITESPACE_ADDED" in codes(f), f


@pytest.mark.parametrize("src", ["\\index{s}{λήμμα} Αλφα βήτα.\n", "\\index{s}{λήμμα}\nΑλφα βήτα.\n",
                                 "\\label{p} Αλφα βήτα.\n", "\\label{p}\\index{s}{λ}\nΑλφα βήτα.\n",
                                 "Πριν.\n\n\\index{s}{λήμμα}\nΑλφα βήτα.\n",
                                 "\\begin{itemize}\n\\item \\index{s}{λ} Αλφα βήτα.\n\\end{itemize}\n"])
def test_no_leading_space_after_block_initial_index_or_label(src):
    """In vertical mode LaTeX ignores the space after \\index / \\label: the paragraph starts
    with the word.  The builder used to write ' Αλφα' (17 paragraphs of c01)."""
    r = accepts(src)
    last = content_lists(r.doc)[-1]
    first_text = next(n for n in last if n.get("t") == "text")
    assert first_text["v"] == "Αλφα βήτα.", first_text

    def add(d):
        lst = content_lists(d)[-1]
        n = next(n for n in lst if n.get("t") == "text")
        n["v"] = " " + n["v"]
    f = rejects(r, add)
    assert "WHITESPACE_FORM" in codes(f), f


@pytest.mark.parametrize("src,doc_texts", [
    ("Αλφα \\index{s}{λ} βήτα.\n", ["Αλφα", " βήτα."]),         # space after the index instead of before
    ("Αλφα \\index{s}{λ} βήτα.\n", ["Αλφα ", "βήτα."]),
    ("Αλφα \\index{s}{λ}βήτα.\n", ["Αλφα", " βήτα."]),           # LaTeX prints "Αλφα βήτα" either way
    ("Αλφα\\label{x} βήτα.\n", ["Αλφα ", "βήτα."]),
])
def test_side_of_the_space_at_index_or_label_does_not_matter(src, doc_texts):
    r = accepts(src)
    d = copy.deepcopy(r.doc)
    lst = d["blocks"][0]["content"]
    texts = [n for n in lst if n.get("t") == "text"]
    assert len(texts) == 2
    texts[0]["v"], texts[1]["v"] = doc_texts
    assert fid(r, d)["ok"], fid(r, d)


def test_double_space_around_index_fails():
    r = accepts("Αλφα \\index{s}{λ} βήτα.\n")

    def both(d):
        lst = d["blocks"][0]["content"]
        texts = [n for n in lst if n.get("t") == "text"]
        texts[0]["v"], texts[1]["v"] = "Αλφα ", " βήτα."
    f = rejects(r, both)
    assert "WHITESPACE_FORM" in codes(f), f


@pytest.mark.skipif(not C01.is_file(), reason="c01.tex not available")
def test_c01_space_before_ref_and_note_is_checked():
    r = convert_file(C01, exe=EXE)
    assert fid(r)["ok"]
    rejects(r, strip_text_before("xref"))
    rejects(r, strip_text_before("note"))


# =========================================================================== Α2: markers across block boundaries
# A zero-width marker records the block starts before it; a marker moved over a paragraph,
# item, cell or heading boundary no longer sits on the same side of it.

def test_index_moved_to_the_next_paragraph_fails():
    r = accepts("Πρώτη παράγραφος.\\index{a}{πρώτο}\n\nΔεύτερη παράγραφος.\\label{p:two}\n\nΤρίτη.\n")
    b = r.doc["blocks"]
    assert b[0]["content"][-1]["t"] == "index" and b[1]["content"][-1]["t"] == "anchor"

    def index_down(d):
        d["blocks"][1]["content"].insert(0, d["blocks"][0]["content"].pop())

    def label_down(d):
        d["blocks"][2]["content"].insert(0, d["blocks"][1]["content"].pop())

    def index_up(d):          # from the start of a paragraph to the end of the previous one
        d["blocks"][0]["content"].append(d["blocks"][1]["content"].pop(0))
    assert "BLOCK_SPLIT" in codes(rejects(r, index_down))
    assert "BLOCK_SPLIT" in codes(rejects(r, label_down))
    r2 = accepts("Πρώτη.\n\n\\index{a}{x}Δεύτερη.\n")
    assert "BLOCK_MERGED" in codes(rejects(r2, index_up))


def test_index_moved_to_the_next_item_fails():
    r = accepts("\\begin{itemize}\n\\item Πρώτο.\\index{a}{x}\n\\item Δεύτερο.\n\\end{itemize}\n")

    def fn(d):
        items = nodes(d, "list")[0]["items"]
        items[1][0]["content"].insert(0, items[0][0]["content"].pop())
    rejects(r, fn)


def test_label_moved_to_the_next_cell_fails():
    r = accepts("\\begin{tabular}{ll}\nΑ\\label{x} & Β \\\\\n\\end{tabular}\n\nΜετά.\n")

    def fn(d):
        cells = nodes(d, "table")[0]["rows"][0]["cells"]
        cells[1]["blocks"][0]["content"].insert(0, cells[0]["blocks"][0]["content"].pop())
    rejects(r, fn)


@pytest.mark.parametrize("src", ["Κείμενο.\n\n\\section{Τίτλος}\\label{s:a}\nΣώμα.\n",
                                 "Κείμενο.\n\n\\section{Τίτλος} \\label{s:a}\nΣώμα.\n"])
def test_heading_label_moved_into_the_body_fails(src):
    """A \\label on the heading's line is the heading's id: the builder writes it inside."""
    r = accepts(src)
    b = r.doc["blocks"]
    assert b[1]["type"] == "heading" and b[1]["content"][-1]["t"] == "anchor"

    def fn(d):
        d["blocks"][2]["content"].insert(0, d["blocks"][1]["content"].pop())
    assert "BLOCK_SPLIT" in codes(rejects(r, fn))


@pytest.mark.parametrize("src", ["Κείμενο.\n\n\\section{Τίτλος}\n\\label{s:a}\nΣώμα κειμένου.\n",
                                 "Κείμενο.\n\n\\section{Τίτλος}\n\n\\label{s:a}\nΣώμα κειμένου.\n"])
def test_heading_label_on_a_later_line_opens_the_body(src):
    """On a later line (the book's habit), preprocess's line marker stands between heading and
    label, so Pandoc does not make it the id: the label opens the next paragraph."""
    r = accepts(src)
    body = r.doc["blocks"][2]["content"]
    assert body[0]["t"] == "anchor" and body[1]["v"] == "Σώμα κειμένου."

    def to_end(d):
        lst = d["blocks"][2]["content"]
        lst.append(lst.pop(0))
    rejects(r, to_end)


def test_figure_label_moved_out_of_the_figure_fails():
    r = accepts("\\begin{figure}\n\\includegraphics{a.png}\n\\caption{Λεζάντα}\\label{f:a}\n\\end{figure}\n\nΜετά.\n")

    def fn(d):
        fig = d["blocks"][0]["blocks"]
        lab = fig.pop()["content"][0]
        d["blocks"][1]["content"].insert(0, lab)
    rejects(r, fn)


@pytest.mark.parametrize("src", [
    "Κείμενο.\n\n\\section{Τίτλος}\\label{s:a}\nΣώμα.\n",
    "\\section{Τίτλος}\n\\label{s:a}\n\\index{s}{λ}Σώμα.\n",
    "\\begin{figure}\n\\label{f}\\includegraphics{a.png}\n\\caption{Λεζ}\n\\end{figure}\nΜετά.\n",
    "Πριν.\n\n\\index{s}{λήμμα}\n\nΜετά.\n",
    "\\begin{itemize}\n\\item \\index{s}{λ}Πρώτο.\n\\item \\label{i}Δεύτερο.\n\\end{itemize}\n",
    # (a \label at the very start of the FIRST cell is dropped by Pandoc: a true failure, see Β1)
    "\\begin{tabular}{ll}\n\\index{s}{λ}Α & \\label{c}Β \\\\\n\\end{tabular}\n\nΜετά.\n",
    "Α\\footnote{\\index{s}{λ}Σημείωση.} β.\n",
])
def test_markers_in_their_own_block_pass(src):
    accepts(src)


# =========================================================================== Α7: the optional argument of a list
# \begin{enumerate}[label=\thechapter.\arabic{*}] prints "1.1", "1.2" ...; Pandoc drops it.  The
# canonical list keeps it verbatim in "options" and the check compares it in the list marker.

CHAPTER_LABEL = r"label=\thechapter.\arabic{*}"
LIST_SRC = r"""\begin{enumerate}[label=\thechapter.\arabic{*}]
\item Πρώτη άσκηση.
  \begin{enumerate}[(a)]
  \item Σκέλος.
  \end{enumerate}
\item Δεύτερη άσκηση.
\end{enumerate}

\begin{itemize}[label=--]
\item Κουκκίδα.
\end{itemize}

\begin{description}
\item[Όρος] Ορισμός.
\end{description}

\begin{enumerate}
\item Χωρίς όρισμα.
\end{enumerate}
"""


def lists(doc):
    return [n for n in walk(doc["blocks"]) if n.get("type") in ("list", "deflist")]


def test_list_options_are_kept_verbatim():
    r = accepts(LIST_SRC)
    assert [l.get("options") for l in lists(r.doc)] == [CHAPTER_LABEL, "(a)", "label=--", None, None]
    assert r.report["schema_errors"] == []


def test_description_with_options_is_refused_not_lost():
    """Pandoc cannot read \\begin{description}[..] and leaves raw LaTeX: a failure, never a silent loss
    (0 such lists in the book)."""
    r = run("\\begin{description}[style=nextline]\n\\item[Όρος] Ορισμός.\n\\end{description}\n")
    assert not fid(r)["ok"] and "RAW_NODE" in codes(fid(r))


@pytest.mark.parametrize("mutate", [
    lambda d: lists(d)[0].pop("options"),                                   # dropped (the old pipeline)
    lambda d: lists(d)[0].__setitem__("options", r"label=\arabic*."),      # changed
    lambda d: lists(d)[4].__setitem__("options", "(i)"),                    # invented
    lambda d: lists(d)[3].__setitem__("options", "style=nextline"),         # description
    lambda d: (lists(d)[0].__setitem__("options", "(a)"),                   # swapped outer / inner
               lists(d)[1].__setitem__("options", CHAPTER_LABEL)),
])
def test_list_options_are_checked(mutate):
    r = accepts(LIST_SRC)
    f = rejects(r, mutate)
    assert any("list" in m["kinds"] or "marker" in m["kinds"] for m in f["mismatches"]), f   # not INVALID_DOC


def test_list_options_stay_on_their_list_after_an_unconverted_list():
    """c02:153: a list Pandoc cannot convert stays raw; the options of the lists after it must
    not slide onto the wrong list (they did, and the check caught it as 'moved')."""
    r = run("\\begin{description}[style=nextline]\n\\item[Όρος] Ορισμός.\n\\end{description}\n\n"
            "\\begin{itemize}\n\\item Πρώτη.\n\\end{itemize}\n\n"
            "\\begin{enumerate}[(a)]\n\\item Δεύτερη.\n\\end{enumerate}\n")
    assert [l.get("options") for l in lists(r.doc)] == [None, "(a)"]
    assert "LIST_COUNT" not in {i["code"] for i in r.report["issues"]}
    f = fid(r)
    assert not [m for m in f["mismatches"] if m["op"] in ("moved", "order")], f["mismatches"]


def math_nodes(doc):
    return [n for n in walk(doc["blocks"]) if n.get("t") == "math"]


def split_math(at):
    def fn(d):
        lst = content_lists(d)[0]
        k = find(lst, "math")
        m = lst[k]
        a, b = dict(m, tex=m["tex"][:at]), dict(copy.deepcopy(m), tex=m["tex"][at:])
        lst[k:k + 1] = [a, b]
    return fn


def test_formula_split_fails():
    r = accepts("Πριν $a=b$ μετά.\n")
    rejects(r, split_math(2))                       # $a=$$b$
    r = accepts("Πριν \\[ x+y \\] μετά.\n")
    rejects(r, split_math(2))


def test_formulas_merged_fail():
    r = accepts("Πριν $a$ $b$ μετά.\n")

    def merge(d):
        lst = content_lists(d)[0]
        k = find(lst, "math")
        assert lst[k + 1]["v"] == " " and lst[k + 2]["t"] == "math"
        lst[k:k + 3] = [dict(lst[k], tex=lst[k]["tex"] + " " + lst[k + 2]["tex"])]
    rejects(r, merge)                               # $a b$
    r = accepts("Πριν $a$$b$ μετά.\n")

    def merge_adjacent(d):
        lst = content_lists(d)[0]
        k = find(lst, "math")
        lst[k:k + 2] = [dict(lst[k], tex=lst[k]["tex"] + lst[k + 1]["tex"])]
    rejects(r, merge_adjacent)                      # $ab$


@pytest.mark.parametrize("src", ["Πριν $a$ $b$ μετά.\n", "$x$,$y$ και $$z$$.\n", "Α \\(a\\) β \\[b\\] γ.\n",
                                 "\\begin{align}\na &= b\n\\end{align}\n", "Λεζάντα\\index{s}{$x$ όρος} εδώ.\n",
                                 # a marker right after the closing delimiter: the formula ends first
                                 "Τύπος $a$\\index{s}{λ} εδώ.\n", "Τύπος $a$\\footnote{Σ.} εδώ.\n",
                                 "\\begin{align}\na &= b\n\\end{align}\\label{e}\nΜετά.\n"])
def test_formulas_pass(src):
    accepts(src)


# =========================================================================== Β1: \caption{..}\label{..} in a table
# On the caption's own line Pandoc makes the label the table's id; the builder dropped it (a
# warning TABLE_ID) and the check rightly said "delete ⟦label⟧".  Now the builder writes it right
# after the table, and the analyzer reads it at the end of the table (E1b, as for figures).

TABLE_TOP = "\\begin{table}\n\\caption{Πίνακας}\\label{t}\n\\begin{tabular}{l}\n α \\\\\n\\end{tabular}\n\\end{table}\n\nΜετά.\n"
TABLE_BOTTOM = "\\begin{table}\n\\begin{tabular}{l}\n α \\\\\n\\end{tabular}\n\\caption{Πίνακας}\\label{t}\n\\end{table}\n\nΜετά.\n"
TABLE_BOOK = "\\begin{table}\n\\caption{Πίνακας}\n\\label{t}\n\\begin{tabular}{l}\n α \\\\\n\\end{tabular}\n\\end{table}\n\nΜετά.\n"


def anchors(doc):
    return [n["id"] for n in walk(doc["blocks"]) if n.get("t") == "anchor"]


TABLE_C07 = ("\\begin{table}[h]\n\\begin{center}\n\\caption{Δεδομένα.} \\label{t}\n\\begin{tabular}{l}\n α \\\\\n"
             "\\end{tabular}\n\\end{center}\n\\textit{Πηγή}: Ρώμη.\n\\end{table}\n\nΜετά.\n")   # c07:822


@pytest.mark.parametrize("src", [TABLE_TOP, TABLE_BOTTOM, TABLE_BOOK, TABLE_C07,
                                 TABLE_TOP.replace("\\label{t}", " \\label{t}")])
def test_table_label_after_caption_is_kept(src):
    r = accepts(src)
    assert anchors(r.doc) == ["t"]
    assert "TABLE_ID" not in {i["code"] for i in r.report["issues"]}


@pytest.mark.parametrize("src", [TABLE_TOP, TABLE_BOTTOM])
def test_table_label_is_checked(src):
    r = accepts(src)
    b = r.doc["blocks"]
    assert b[0]["type"] == "table" and b[1]["content"][0]["t"] == "anchor"

    def drop(d):
        del d["blocks"][1]

    def before(d):
        d["blocks"].insert(0, d["blocks"].pop(1))

    def into_next(d):
        lab = d["blocks"].pop(1)["content"][0]
        d["blocks"][1]["content"].insert(0, lab)

    def into_table(d):
        d["blocks"][0]["rows"][0]["cells"][0]["blocks"][0]["content"].append(d["blocks"].pop(1)["content"][0])
    rejects(r, drop)
    rejects(r, before)
    rejects(r, into_table)
    # the same place in reading order (right after the table = start of what follows): a soft
    # boundary (\end{table}), documented residual, accepted
    d = copy.deepcopy(r.doc)
    into_next(d)
    assert fid(r, d)["ok"]


def test_book_exercise_lists_keep_their_numbering():
    r = accepts("\\section*{Ασκήσεις}\n\\begin{enumerate}[label=1.\\arabic*]\n\\item Α.\n\\item Β.\n\\end{enumerate}\n")
    assert lists(r.doc)[0]["options"] == r"label=1.\arabic*"


# =========================================================================== Α4: commands the analyzer does not know
# \S, \copyright, \pounds, \oe, \today ... print a glyph the analyzer has no entry for: the check
# cannot prove anything about them, so it fails (fail closed), as the pipeline already does.

@pytest.mark.parametrize("cmd,glyph", [("\\S", "§"), ("\\copyright", "©"), ("\\pounds", "£"), ("\\oe", "œ")])
def test_unknown_glyph_command_fails_the_check(cmd, glyph):
    r = run(f"AA {cmd} BB\n")
    f = fid(r)
    assert not f["ok"] and "UNKNOWN_COMMAND" in codes(f), f

    def drop(d):                                    # the dropping direction: used to pass
        for n in walk(d["blocks"]):
            if n.get("t") == "text":
                n["v"] = n["v"].replace(glyph, "").replace("  ", " ")
    rejects(r, drop)


# =========================================================================== Α5: the end of a link
HREF = "Πρώτη \\href{http://x.org}{σύνδεσμος εδώ} και μετά.\n"


def test_link_extent_is_checked():
    r = accepts(HREF)

    def shorten(d):
        lst = content_lists(d)[0]
        k = find(lst, "link")
        inner = lst[k]["c"]
        assert inner[0]["v"] == "σύνδεσμος εδώ"
        inner[0]["v"] = "σύνδεσμος"
        lst.insert(k + 1, dict(inner[0], v=" εδώ"))
        lst[k + 2]["v"] = lst[k + 2]["v"]

    def widen(d):
        lst = content_lists(d)[0]
        k = find(lst, "link")
        nxt = lst.pop(k + 1)
        lst[k]["c"].append(nxt)
    rejects(r, shorten)
    rejects(r, widen)


# =========================================================================== Α6: whitespace-only code has a position
def test_whitespace_only_code_cannot_move():
    r = accepts("Ena \\verb*| |dyo.\n\nTrito keimeno.\n")

    def move_verb(d):
        p1, p2 = d["blocks"][0]["content"], d["blocks"][1]["content"]
        p2.append(p1.pop(find(p1, "code")))
    rejects(r, move_verb)
    r = accepts("Proto.\n\n\\begin{verbatim}\n   \n\\end{verbatim}\n\nDeutero.\n")

    def move_block(d):
        b = d["blocks"]
        k = next(i for i, x in enumerate(b) if x["type"] == "code")
        b.append(b.pop(k))
    rejects(r, move_block)


# =========================================================================== Α8: control characters
@pytest.mark.parametrize("ch", ["\x0c", "\x0b", "\x85", "\x07"])
def test_control_character_in_text_fails(ch):
    """pdfLaTeX reads ^^L as \\par; no control character is printed text."""
    r = run(f"Ena{ch}dyo.\n")
    f = fid(r)
    assert not f["ok"] and "CONTROL_CHAR" in codes(f), f


# =========================================================================== Β2: a \verb that prints between two spaces
@pytest.mark.parametrize("src", ["a \\verb*| | b.\n", "a \\verb|  | b.\n", "a \\verb|x| b.\n"])
def test_verb_between_spaces_passes(src):
    accepts(src)


@pytest.mark.parametrize("src", ["Το \\verb|| και.\n", "a \\emph{} b.\n"])
def test_empty_group_between_spaces_is_a_real_double_space(src):
    """TeX keeps both spaces around an empty group: the engine prints a double space, so the
    canonical text cannot carry one space per run: a failure that points at the source."""
    r = run(src)
    assert "WHITESPACE_FORM" in codes(fid(r))


# =========================================================================== Β3: a formula inside \text inside a formula
@pytest.mark.parametrize("src", ["Είναι $\\text{ένα $x$ δύο}$ τέλος.\n",
                                 "Είναι $a + \\text{αν $b>0$}$ και $c$.\n",
                                 "Τιμή \\$5 και $x$ και \\$3.\n", "Τύπος $\\{a\\}$ εδώ.\n"])
def test_formula_inside_text_inside_formula_passes(src):
    accepts(src)


# =========================================================================== Β4: longtable, tabularx
@pytest.mark.parametrize("src", ["\\begin{longtable}{ll}\nα & β\\\\\nγ & δ\\\\\n\\end{longtable}\n\nΜετά.\n",
                                 "\\begin{tabularx}{\\textwidth}{lX}\nα & β\\\\\nγ & δ\\\\\n\\end{tabularx}\n\nΜετά.\n"])
def test_longtable_and_tabularx_pass(src):
    r = accepts(src)
    assert len(nodes(r.doc, "table")) == 1
