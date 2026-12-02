r"""Analyzer additions of review round 1 (no Pandoc): structural boundary bits, zero-width structural
markers, whitespace inside formulas, thin space / discretionary hyphen, escaped URL characters."""
from texcanon.latex import (HB_BRK, HB_CELL, HB_ENV, HB_ITEM, HB_NOTE, HB_PAR, HB_ROW, HB_START, analyze,
                            verbatim_text)
from texcanon.policy import load_policy

P = load_policy()


def chars(src):
    return analyze(src, P).stream


def by(src, ch):
    return next(c for c in chars(src) if c.ch == ch)


def test_first_character_has_start_bit():
    assert chars("ab\n")[0].hb & HB_START


def test_blank_line_and_par_bits():
    assert by("a\n\nb\n", "b").hb & HB_PAR
    assert by("a\n \t\nb\n", "b").hb & HB_PAR
    assert not by("a\nb\n", "b").hb & HB_PAR
    assert by("a%\n\nb\n", "b").hb & HB_PAR            # the comment ate the line end, the empty line remains
    assert not by("a%\nb\n", "b").hb & HB_PAR
    assert by("a\\eject\n\nb\n", "b").hb & HB_PAR      # a control word swallows one line end only


def test_item_cell_row_break_note_bits():
    assert by("\\begin{itemize}\\item x\\end{itemize}\n", "x").hb & HB_ITEM
    st = {c.ch: c for c in chars("\\begin{tabular}{ll}\na & b \\\\\nc & d \\\\\n\\end{tabular}\ne\n")}
    assert st["b"].hb & HB_CELL and not st["b"].hb & HB_ROW
    assert st["c"].hb & HB_ROW and not st["c"].hb & HB_CELL
    assert not st["e"].hb & (HB_ROW | HB_CELL)             # the last \\ ends the table, it starts no row
    assert by("a \\\\ b\n", "b").hb & HB_BRK
    assert by("a\\newline b\n", "b").hb & HB_BRK
    assert by("a\\footnote{b}c\n", "b").hb & HB_NOTE
    assert not by("a\\footnote{b}c\n", "c").hb & HB_NOTE


def test_cells_left_empty_at_the_row_end_start_nothing():
    st = {c.ch: c for c in chars("\\begin{tabular}{lll}\na & b & \\\\\nc & d & e\\\\\n\\end{tabular}\n")}
    assert st["c"].hb & HB_ROW and not st["c"].hb & HB_CELL


def test_braces_and_spaces_are_no_structural_boundary():
    assert by("\\emph{a}b\n", "b").hb == 0
    assert by("a b\n", "b").hb == 0
    assert by("\\section{A}b\n", "b").hb & HB_ENV


def test_footnote_markers_and_ws_do_not_leak():
    info = analyze("A\\footnote{B }c\n", P)
    kinds = [(k, p) for _, k, p in info.marks]
    assert kinds == [("@note[", ""), ("@note]", "")]
    (o1, _, _), (o2, _, _) = info.marks
    assert info.text[o1:o2] == "B "
    assert not by("A\\footnote{B }c\n", "c").ws


def test_heading_level_follows_pandoc():
    levels = lambda src: [p for _, k, p in analyze(src, P).marks if k == "@heading"]
    assert levels("\\section{A}\n\\subsection{B}\n") == ["1", "2"]
    assert levels("\\chapter{A}\n\\section{B}\n\\subsection{C}\n") == ["1", "2", "3"]


def test_list_table_link_markers():
    info = analyze("\\begin{itemize}\\item a\\end{itemize}\\begin{enumerate}\\item b\\end{enumerate}\n"
                   "\\begin{tabular}{l}c\\end{tabular}\\href{http://x.org/a\\%}{t}\n", P)
    assert [(k, p) for _, k, p in info.marks] == [
        ("@list", "bullet"), ("@list/", "bullet"), ("@list", "ordered"), ("@list/", "ordered"),
        ("@table", ""), ("@table/", ""), ("@link", "http://x.org/a%"), ("@link/", "")]   # round 2, Α5: the link's end


def test_math_keeps_inner_whitespace_and_mode():
    st = chars("a $x \\alpha b$ c\n")
    m = [c for c in st if c.kind == "math"]
    assert {c.mode for c in m} == {"inline"}
    ws = {c.ch: c.ws for c in m}
    assert ws["x"] is True                      # the space before the formula belongs to its first character
    assert ws["\\"] is True and ws["b"] is True
    assert ws["a"] is False                     # no space between \ and alpha's letters
    assert {c.mode for c in chars("$$x$$ \\[y\\] \\(z\\)\n") if c.ch in "xyz"} == {"display", "inline"}
    assert [c.mode for c in chars("$$x$$ \\[y\\] \\(z\\)\n") if c.kind == "math"] == ["display", "display", "inline"]
    assert by("\\begin{equation}x\\end{equation}\n", "x").mode == "display"


def test_math_trailing_space_does_not_leak_to_text():
    z = [c for c in chars("$x $z\n") if c.kind == "text"]
    assert [c.ch for c in z] == ["z"] and not z[0].ws


def test_thin_space_and_discretionary_hyphen_are_characters():
    assert "".join(c.ch for c in chars("a\\,b\n")) == "a\u2006b"
    assert "".join(c.ch for c in chars("a\\-b\n")) == "a\u00adb"
    assert by("a\\@ b\n", "b").ws                # \@ is a control symbol: the space after it stays


def test_url_escapes():
    st = analyze("\\url{a\\%b\\_c}\n", P).stream
    assert "".join(c.ch for c in st) == "a%b_c"
    pct = next(c for c in st if c.ch == "%")
    assert pct.end - pct.start == 2 and all(c.kind == "url" for c in st)


def test_label_directly_after_caption_is_the_float_id():
    src = ("\\begin{figure}\n\\includegraphics{a.png}\n\\caption{C}\\label{x}\n\\label{y}\n\\end{figure}\n"
           "\\label{z}\n")
    info = analyze(src, P)
    fb = {r.key: r.float_begin for r in info.refs}
    assert fb["x"] == 0 and fb["y"] == -1 and fb["z"] == -1
    assert info.float_ends[0] == src.index("\\end{figure}")


def test_verbatim_text_has_no_cr():
    src = "\\begin{verbatim}\r\nx  y\r\n  z\r\n\\end{verbatim}\r\n"
    info = analyze(src, P)
    assert verbatim_text(info, info.verbatims[0]) == "x  y\n  z"
