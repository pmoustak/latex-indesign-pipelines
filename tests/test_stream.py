r"""The analyzer's printed-character stream: the independent model of what LaTeX prints.

Every printed, non-whitespace character is listed with the source span it comes
from, its kind (text / math / code) and whether real whitespace or any token
boundary precedes it.  The fidelity check compares the builder's output to this.
"""
from texcanon.latex import analyze
from texcanon.policy import load_policy

P = load_policy()


def chars(src, kind=None):
    return "".join(c.ch for c in analyze(src, P).stream if kind is None or c.kind == kind)


def test_plain_text_chars_and_offsets():
    st = analyze("ab c\n", P).stream
    assert [(c.ch, c.start, c.end) for c in st] == [("a", 0, 1), ("b", 1, 2), ("c", 3, 4)]


def test_whitespace_flags():
    st = analyze("ab c\\textbf{d}e\n", P).stream
    flags = {c.ch: (c.ws, c.brk) for c in st}
    assert flags["b"] == (False, False)
    assert flags["c"] == (True, True)
    assert flags["d"] == (False, True)
    assert flags["e"] == (False, True)


def test_tex_ligatures_follow_latex():
    assert chars("a---b a--b ``q'' `s' it's\n") == "a\u2014ba\u2013b\u201cq\u201d\u2018s\u2019it\u2019s"


def test_ligature_span_covers_all_source_characters():
    em = [c for c in analyze("a---b\n", P).stream if c.ch == "\u2014"][0]
    assert (em.start, em.end) == (1, 4)


def test_dashes_split_by_a_group_are_not_a_ligature():
    assert chars("a-{}-b\n") == "a--b"


def test_tilde_is_a_no_break_space_character():
    assert chars("a~b\n") == "a\u00a0b"


def test_straight_double_quote_is_kept_as_is():
    assert chars('a "b" c\n') == 'a"b"c'


def test_text_commands_print_their_text():
    assert chars("x\\ldots y \\LaTeX\n") == "x\u2026yLaTeX"


def test_space_after_control_word_is_swallowed():
    st = analyze("a \\en Word\n", P).stream
    w = [c for c in st if c.ch == "W"][0]
    assert w.ws is True            # the space before \en is real


def test_space_after_control_word_alone_is_not_whitespace():
    st = analyze("a\\en Word\n", P).stream
    w = [c for c in st if c.ch == "W"][0]
    assert (w.ws, w.brk) == (False, True)


def test_comment_eats_the_newline():
    st = analyze("ab%c\nd\n", P).stream
    d = [c for c in st if c.ch == "d"][0]
    assert d.ws is False


def test_control_space_and_line_break_are_whitespace():
    st = analyze("I.\\ J.\\\\K\n", P).stream
    assert {c.ch: c.ws for c in st}["J"] is True
    assert {c.ch: c.ws for c in st}["K"] is True


def test_line_break_optional_argument_after_spaces_is_not_text():
    # LaTeX's \\ looks past spaces for [ (\@ifnextchar), as Pandoc does
    assert chars("a\\\\ [.05in] b\n") == "ab"
    assert chars("a\\\\*[2pt] b\n") == "ab"


def test_control_spaces_are_recorded():
    info = analyze("ΗΠΑ\\ που \\index{s}{a\\ b}\n", P)
    assert info.control_spaces == [3]


def test_math_is_kept_raw():
    assert chars("x $\\binom{N}{n}$ y\n", "math") == "\\binom{N}{n}"


def test_math_environment_is_kept_raw_with_its_environment():
    # the environment decides numbering/alignment, so it is part of the formula
    assert chars("\\begin{equation}\na = b\n\\end{equation}\n", "math") == \
        "\\begin{equation}a=b\\end{equation}"


def test_url_is_printed_verbatim():
    assert chars("\\url{http://a.b/~c--d}\n") == "http://a.b/~c--d"
    assert {c.kind for c in analyze("\\url{a~b}\n", P).stream} == {"url"}


def test_verbatim_is_kept_raw_without_ligatures():
    assert chars("\\begin{code}\nx <- 'a'--\n\\end{code}\n", "code") == "x<-'a'--"


def test_index_argument_is_not_printed_in_place():
    assert chars("a\\index{s}{Λήμμα}b\n") == "ab"


def test_index_entries_are_recorded_verbatim():
    info = analyze("a\\index{s}{Λήμμα!υπο|(}b\n", P)
    assert [(x.set, x.raw, x.line) for x in info.indexes] == [("s", "Λήμμα!υπο|(", 1)]


def test_labels_and_refs_are_recorded_in_order():
    info = analyze("\\label{a} x \\ref{b} \\eqref{c}\n", P)
    assert [(r.kind, r.key) for r in info.refs] == [("label", "a"), ("ref", "b"), ("eqref", "c")]


def test_ampersand_separates_cells_in_tabular():
    src = "\\begin{tabular}{ll}\nA & B \\\\\n\\end{tabular} x \\& y\n"
    assert chars(src) == "AB" + "x&y"
    b = [c for c in analyze(src, P).stream if c.ch == "B"][0]
    assert b.ws is True


def test_caption_short_and_long_are_text():
    assert chars("\\caption[S]{L}\n") == "SL"


def test_words_are_unchanged_by_the_stream():
    info = analyze("a~b x---y\n", P)
    assert dict(info.words[1]) == {"a": 1, "b": 1, "x": 1, "y": 1}
