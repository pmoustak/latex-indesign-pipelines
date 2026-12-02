r"""Round 1 of the adversarial review of the fidelity check: every confirmed bypass must fail,
every confirmed false failure must pass.

Bypasses: the verdict used to ignore note nesting, block boundaries, table grids, block type,
unknown/raw nodes, whitespace form, math/URL whitespace, index fields and more.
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


def nodes(doc, t):
    return [n for n in walk(doc["blocks"]) if n.get("t") == t or n.get("type") == t]


def rejects(res, fn):
    d = copy.deepcopy(res.doc)
    fn(d)
    f = fid(res, d)
    assert not f["ok"], f"mutation accepted: {f}"
    return f


def accepts(src):
    res = run(src)
    f = fid(res)
    assert f["ok"], f
    return res


def codes(f):
    return [w["code"] for w in f["whitespace"]] + [s["code"] for s in f["sequences"]]


# --------------------------------------------------------------------------- notes vs body

S_NOTE = ("Πρώτη παράγραφος εδώ.\n\nΔεύτερη παράγραφος εκεί.\n\n"
          "Τρίτη \\footnote{Υποσημείωση α.} και τέλος.\n")


@pytest.fixture(scope="module")
def note3():
    r = run(S_NOTE)
    assert fid(r)["ok"]
    return r


def test_paragraph_turned_into_footnote_fails(note3):
    def fn(d):
        p2 = d["blocks"].pop(1)
        d["blocks"][0]["content"].append({"t": "note", "blocks": [p2]})
    rejects(note3, fn)


def test_footnote_turned_into_body_text_fails(note3):
    def fn(d):
        p = d["blocks"][2]["content"]
        k = next(i for i, n in enumerate(p) if n.get("t") == "note")
        p[k:k + 1] = p[k]["blocks"][0]["content"]
    rejects(note3, fn)


S_FN2 = "Πρώτη παράγραφος\\footnote{Σημείωση ένα.}\n\nΔεύτερη παράγραφος εκεί.\n"


def test_footnote_relocated_to_next_paragraph_fails():
    r = run(S_FN2)
    assert fid(r)["ok"]

    def fn(d):
        p1, p2 = d["blocks"][0]["content"], d["blocks"][1]["content"]
        note = p1.pop(next(i for i, n in enumerate(p1) if n.get("t") == "note"))
        p2[0:0] = [note, {"t": "text", "v": " ", "lang": "el", "src": {"line": 3}}]
    rejects(r, fn)


def test_footnote_relocated_to_next_list_item_fails():
    r = run("\\begin{itemize}\n\\item Πρώτο\\footnote{Σημείωση.}\n\\item Δεύτερο\n\\end{itemize}\n")
    assert fid(r)["ok"]

    def fn(d):
        i1, i2 = d["blocks"][0]["items"]
        c1, c2 = i1[0]["content"], i2[0]["content"]
        note = c1.pop(next(i for i, n in enumerate(c1) if n.get("t") == "note"))
        c2[0:0] = [note, {"t": "text", "v": " ", "lang": "el", "src": {"line": 3}}]
    rejects(r, fn)


def test_footnote_boundary_slid_fails():
    r = run("Κείμενο\\footnote{Α Β Γ} τέλος.\n")
    assert fid(r)["ok"]

    def fn(d):
        c = d["blocks"][0]["content"]
        k = next(i for i, n in enumerate(c) if n.get("t") == "note")
        inner = c[k]["blocks"][0]["content"][0]
        inner["v"] = "Β Γ"
        c.insert(k, {"t": "text", "v": " Α", "lang": "el", "src": {"line": 1}})
    rejects(r, fn)


# --------------------------------------------------------------------------- tables

S_TAB = "\\begin{tabular}{ll}\nA1 & B1 \\\\\nA2 & B2 \\\\\n\\end{tabular}\n"


@pytest.fixture(scope="module")
def tab():
    r = run(S_TAB)
    assert fid(r)["ok"]
    return r


def test_table_cell_moved_across_rows_fails(tab):
    def fn(d):
        rows = nodes(d, "table")[0]["rows"]
        rows[0]["cells"].append(rows[1]["cells"].pop(0))
    rejects(tab, fn)


def test_table_rows_merged_fails(tab):
    def fn(d):
        rows = nodes(d, "table")[0]["rows"]
        rows[0]["cells"] += rows[1]["cells"]
        del rows[1]
    rejects(tab, fn)


def test_table_dissolved_into_paragraphs_fails(tab):
    def fn(d):
        t = d["blocks"].pop(0)
        for row in t["rows"]:
            for cell in row["cells"]:
                d["blocks"] += cell["blocks"]
    rejects(tab, fn)


# --------------------------------------------------------------------------- boundary sliding

def _paras(d, a, b):
    d["blocks"][:] = [
        {"type": "para", "src": {"line": 1}, "content": [{"t": "text", "v": a, "lang": "el", "src": {"line": 1}}]},
        {"type": "para", "src": {"line": 3}, "content": [{"t": "text", "v": b, "lang": "el", "src": {"line": 3}}]}]


def test_paragraph_boundary_slid_fails():
    r = run("Αλφα βήτα.\n\nΓάμμα δέλτα.\n")
    assert fid(r)["ok"]
    rejects(r, lambda d: _paras(d, "Αλφα", "βήτα. Γάμμα δέλτα."))


def test_list_item_boundary_slid_fails():
    r = run("\\begin{itemize}\n\\item Αλφα βήτα.\n\\item Γάμμα δέλτα.\n\\end{itemize}\n")
    assert fid(r)["ok"]

    def fn(d):
        it = d["blocks"][0]["items"]
        it[0][0]["content"][0]["v"] = "Αλφα"
        it[1][0]["content"][0]["v"] = "βήτα. Γάμμα δέλτα."
    rejects(r, fn)


def test_table_cell_boundary_slid_fails():
    r = run("\\begin{tabular}{ll}\nΑλφα βήτα & Γάμμα δέλτα \\\\\n\\end{tabular}\n")
    assert fid(r)["ok"]

    def fn(d):
        c = nodes(d, "table")[0]["rows"][0]["cells"]
        c[0]["blocks"][0]["content"][0]["v"] = "Αλφα"
        c[1]["blocks"][0]["content"][0]["v"] = "βήτα Γάμμα δέλτα"
    rejects(r, fn)


def test_heading_paragraph_boundary_slid_fails():
    r = run("\\section{Αλφα}\n\nΒήτα γάμμα.\n")
    assert fid(r)["ok"]

    def fn(d):
        d["blocks"][0]["content"][0]["v"] = "Αλφα Βήτα"
        d["blocks"][1]["content"][0]["v"] = "γάμμα."
    rejects(r, fn)


# --------------------------------------------------------------------------- block types

def test_heading_level_changed_fails():
    r = run("\\section{Αλφα}\n\nΚείμενο.\n")
    assert fid(r)["ok"]
    rejects(r, lambda d: d["blocks"][0].__setitem__("level", 3))


def test_paragraph_turned_into_heading_fails():
    r = run("\\section{Αλφα}\n\nΚείμενο.\n")
    rejects(r, lambda d: d["blocks"][1].update({"type": "heading", "level": 1, "command": None}))


def test_list_flattened_to_paragraphs_fails():
    r = run("\\begin{itemize}\n\\item Αλφα\n\\item Βήτα\n\\end{itemize}\n")
    assert fid(r)["ok"]

    def fn(d):
        lst = d["blocks"].pop(0)
        for item in lst["items"]:
            d["blocks"] += item
    rejects(r, fn)


def test_list_ordered_flag_changed_fails():
    r = run("\\begin{itemize}\n\\item Αλφα\n\\item Βήτα\n\\end{itemize}\n")
    rejects(r, lambda d: d["blocks"][0].__setitem__("ordered", True))


def test_invented_rule_fails():
    r = run("Αλφα.\n")
    rejects(r, lambda d: d["blocks"].append({"type": "rule", "src": {"line": 1}}))


def test_invented_empty_block_fails():
    r = run("Αλφα.\n")
    rejects(r, lambda d: d["blocks"].append({"type": "para", "src": {"line": 1}, "content": []}))


# --------------------------------------------------------------------------- attributes

def test_verb_star_flag_checked():
    r = run("Αλφα \\verb*|a b| βήτα.\n")
    assert fid(r)["ok"]

    def fn(d):
        nodes(d, "code")[0]["visible_space"] = False
    f = rejects(r, fn)
    assert "VERB_STAR" in codes(f)


def test_math_mode_checked():
    r = run("Αλφα $x$ βήτα $$y$$ γάμμα.\n")
    assert fid(r)["ok"]
    for k in (0, 1):
        def fn(d, k=k):
            m = nodes(d, "math")[k]
            m["mode"] = "inline" if m["mode"] == "display" else "display"
        rejects(r, fn)


def test_link_url_checked():
    r = run("Δες \\href{http://a.org}{εδώ} τώρα.\n")
    assert fid(r)["ok"]
    rejects(r, lambda d: nodes(d, "link")[0].__setitem__("url", "http://evil"))


def test_image_options_checked():
    r = run("\\includegraphics[width=3cm]{a.png}\n")
    assert fid(r)["ok"]
    rejects(r, lambda d: nodes(d, "image")[0].__setitem__("options", "width=1cm"))


# --------------------------------------------------------------------------- raw / unknown nodes

S_P = "Πριν \\emph{α} μετά.\n"


@pytest.mark.parametrize("node", [
    {"t": "raw", "tex": "ΕΠΙΠΛΕΟΝ", "src": {"line": 1}},
    {"t": "raw", "tex": "\\hspace{3cm}"},
    {"t": "foo", "v": "INJECTED"},
    {"t": "space", "v": " "},
])
def test_invented_inline_nodes_fail(node):
    r = run(S_P)
    rejects(r, lambda d: d["blocks"][0]["content"].append(copy.deepcopy(node)))


@pytest.mark.parametrize("block", [
    {"type": "raw", "pandoc": "Foo", "src": {"line": 1}},
    {"type": "raw", "tex": "\\vspace{5cm}", "src": {"line": 1}},
    {"type": "foo", "text": "INJECTED PARA"},
])
def test_invented_blocks_fail(block):
    r = run(S_P)
    rejects(r, lambda d: d["blocks"].append(copy.deepcopy(block)))


def test_unknown_key_with_text_fails():
    r = run(S_P)
    rejects(r, lambda d: nodes(d, "emph")[0].__setitem__("v", "INJ"))
    rejects(r, lambda d: d["blocks"][0]["content"][0].__setitem__("alt", "INJ"))


# --------------------------------------------------------------------------- whitespace form

@pytest.mark.parametrize("ws", ["      ", "\t", "\n", "\u00a0 "])
def test_whitespace_run_or_kind_changed_fails(ws):
    r = run("Αλφα βήτα γάμμα δέλτα.\n")
    assert fid(r)["ok"]

    def fn(d):
        t = d["blocks"][0]["content"][0]
        t["v"] = t["v"].replace("βήτα ", "βήτα" + ws, 1)
    if ws == "\u00a0 ":
        pytest.skip("NBSP is a printed character, covered by the text comparison")
    rejects(r, fn)


def test_leading_and_trailing_space_in_block_fails():
    r = run("Αλφα βήτα.\n\nΓάμμα.\n")
    rejects(r, lambda d: d["blocks"][0]["content"][0].__setitem__("v", " Αλφα βήτα."))
    rejects(r, lambda d: d["blocks"][0]["content"][0].__setitem__("v", "Αλφα βήτα. "))
    rejects(r, lambda d: d["blocks"][0]["content"].append({"t": "text", "v": " ", "lang": "el", "src": {"line": 1}}))


def test_invented_break_at_token_boundary_fails():
    r = run("\\emph{Α}β\n")
    assert fid(r)["ok"]

    def fn(d):
        c = d["blocks"][0]["content"]
        c.insert(1, {"t": "break"})
    f = rejects(r, fn)
    assert "BLOCK_SPLIT" in codes(f)

    def fn2(d):
        c = d["blocks"][0]["content"]
        d["blocks"][:] = [{"type": "para", "src": {"line": 1}, "content": [c[0]]},
                          {"type": "para", "src": {"line": 1}, "content": c[1:]}]
    rejects(r, fn2)


def test_break_replacing_space_fails():
    r = run("Αλφα βήτα\n")

    def fn(d):
        t = d["blocks"][0]["content"][0]
        t["v"] = "Αλφα"
        d["blocks"][0]["content"] += [{"t": "break"}, {"t": "text", "v": "βήτα", "lang": "el", "src": {"line": 1}}]
    rejects(r, fn)


def test_real_line_break_still_passes():
    accepts("Αλφα \\\\ βήτα\n")
    accepts("Αλφα\\newline βήτα\n")


# --------------------------------------------------------------------------- footnote whitespace

@pytest.mark.parametrize("src", ["Α\\footnote{Β }γ\n", "Α\\footnote{Β\n}γ\n", "Α\\footnote{Β }\\footnote{Γ }δ\n",
                                 "\\emph{Α\\footnote{Β }γ}\n", "Α\\footnote{\n  Β\n}.\n"])
def test_space_inside_footnote_closing_brace_passes(src):
    accepts(src)


def test_space_added_after_footnote_fails():
    r = run("Α\\footnote{Β }γ\n")

    def fn(d):
        c = d["blocks"][0]["content"]
        c.append({"t": "text", "v": " γ", "lang": "el", "src": {"line": 1}})
        c.remove(next(n for n in c if n.get("t") == "text" and n["v"] == "γ"))
    rejects(r, fn)


# --------------------------------------------------------------------------- math / url whitespace

def test_math_whitespace_checked():
    r = run("Πριν $\\text{a b}$ μετά.\n")
    assert fid(r)["ok"]
    rejects(r, lambda d: nodes(d, "math")[0].__setitem__("tex", "\\text{ab}"))
    r = run("Πριν $\\alpha b$ μετά.\n")
    assert fid(r)["ok"]
    rejects(r, lambda d: nodes(d, "math")[0].__setitem__("tex", "\\alphab"))


def test_url_whitespace_checked():
    r = run("Δες \\url{http://x.org/a} τώρα.\n")
    assert fid(r)["ok"]
    rejects(r, lambda d: nodes(d, "url")[0].__setitem__("v", "http://x.org/ a"))


def test_math_with_inner_spaces_passes():
    accepts("Πριν $a \\text{ hello world } b$ και \\[ x  =  y \\] μετά.\n")


# --------------------------------------------------------------------------- index

def test_index_levels_checked():
    r = run("Α\\index{λέξεις}{πρώτο!δεύτερο@Δεύτερο} β\n")
    assert fid(r)["ok"]
    f = rejects(r, lambda d: nodes(d, "index")[0].__setitem__("levels", [{"text": "ΑΛΛΟ", "sort": "ζ"}]))
    assert "INDEX_FIELDS" in codes(f)
    rejects(r, lambda d: nodes(d, "index")[0].__setitem__("encap", "textbf"))


def test_index_set_raw_collision_fails():
    r = run("Α\\index{a|b}{c} β\n")
    assert fid(r)["ok"]

    def fn(d):
        n = nodes(d, "index")[0]
        n["set"], n["raw"] = "a", "b|c"
    rejects(r, fn)


# --------------------------------------------------------------------------- captions

def test_caption_text_moved_between_short_and_long_fails():
    r = run("\\begin{figure}\n\\includegraphics{a.png}\n\\caption{Πρώτο δεύτερο}\n\\end{figure}\n")
    assert fid(r)["ok"]

    def fn(d):
        f = nodes(d, "figure")[0]
        f["short_caption"] = [{"t": "text", "v": "Πρώτο", "lang": "el", "src": {"line": 3}}]
        f["caption"][0]["v"] = "δεύτερο"
    f = rejects(r, fn)
    assert "CAPTION_SPLIT" in codes(f)


def test_caption_short_merged_into_long_fails():
    r = run("\\begin{figure}\n\\includegraphics{a.png}\n\\caption[Σύντομη]{Μακριά λεζάντα}\n\\end{figure}\n")
    assert fid(r)["ok"]

    def fn(d):
        f = nodes(d, "figure")[0]
        f["caption"] = f["short_caption"] + [{"t": "text", "v": " ", "lang": "el", "src": {"line": 3}}] + f["caption"]
        f["short_caption"] = None
    rejects(r, fn)


# --------------------------------------------------------------------------- CRLF verbatim

def test_crlf_verbatim_has_no_cr():
    src = "Α\r\n\r\n\\begin{verbatim}\r\nx  y\r\n  z\r\n\\end{verbatim}\r\n\r\nβ\r\n"
    r = run(src)
    code = nodes(r.doc, "code")[0]
    assert "\r" not in code["text"], repr(code["text"])
    assert code["text"] == "x  y\n  z"
    assert fid(r)["ok"]
    d = copy.deepcopy(r.doc)
    nodes(d, "code")[0]["text"] = "x  y\r\n  z\r"
    assert not fid(r, d)["ok"]


# --------------------------------------------------------------------------- spacing commands

def texts(doc):
    return "".join(n["v"] for n in walk(doc["blocks"]) if n.get("t") == "text")


# decision Δ3 (2/12/2026): the builder writes a space where \hspace / \hfill (and \phantom,
# \hphantom: the analyzer's same set) print a gap in text, so the words do not fuse
@pytest.mark.parametrize("src", ["Αλφα\\hfill βήτα\n", "Αλφα\\hspace{1cm}βήτα\n", "Αλφα\\hspace*{1cm}βήτα\n",
                                 "Αλφα\\phantom{xy}βήτα\n", "Αλφα\\hphantom{xy}βήτα\n",
                                 "\\textit{Αλφα\\hfill βήτα}\n", "Αλφα \\hspace{1cm} βήτα\n"])
def test_spacing_command_between_words_prints_a_space(src):
    r = accepts(src)
    assert texts(r.doc) == "Αλφα βήτα", texts(r.doc)


def test_spacing_command_keeps_paragraph_break_and_math():
    r = accepts("Αλφα\\hfill\n\nΒήτα.\n")
    assert [b["type"] for b in r.doc["blocks"]] == ["para", "para"]
    r = accepts("Πριν $a \\hspace{1pt} b$ μετά.\n")
    assert nodes(r.doc, "math")[0]["tex"] == "a \\hspace{1pt} b"
    accepts("\\begin{tabular}{ll}\n\\hspace{3ex} Α & \\hspace{-2ex} Β \\\\\n\\end{tabular}\n\nΜετά.\n")


def test_hfill_at_line_edges_passes():
    accepts("Αλφα \\hfill βήτα\n")
    accepts("\\hfill Αλφα\n")


# --------------------------------------------------------------------------- false failures

@pytest.mark.parametrize("src", ["Αλφα\\,βήτα\n", "Αλφα \\, βήτα\n", "10\\,km και 5\\,\\%\n", "a\\-b\n",
                                 "Αλφα\\- βήτα\n", "a\\,5\n", "$a$\\,$b$\n"])
def test_thin_space_and_discretionary_hyphen_pass(src):
    accepts(src)


def test_control_symbol_at_keeps_following_space():
    r = run("Α.\\@ β\n")
    assert fid(r)["ok"], fid(r)


def test_label_before_image_in_float_passes():
    accepts("\\begin{figure}\n\\caption{Λεζ}\\label{f}\n\\includegraphics{a.png}\n\\end{figure}\nΜετά.\n")
    accepts("\\begin{figure}\n\\label{f}\\includegraphics{a.png}\n\\caption{Λεζ}\n\\end{figure}\nΜετά.\n")


def test_url_with_escaped_characters_passes():
    r = accepts("\\url{http://a.b/\\%}\n")
    assert nodes(r.doc, "url")[0]["v"] == "http://a.b/%"
    accepts("\\url{http://a.b/\\#x\\_y}\n")


def test_section_short_title_is_not_printed():
    accepts("\\section[Σύντομος]{Μακρύς τίτλος}\nΚείμενο.\n")


def test_description_list_and_items_pass():
    accepts("\\begin{description}\n\\item[Όρος] Ορισμός εδώ.\n\\item[Άλλος] Άλλος ορισμός.\n\\end{description}\n")
    accepts("\\begin{enumerate}\n\\item Αλφα\n\n  Δεύτερη παράγραφος.\n\\item Βήτα\n\\end{enumerate}\n")


def test_nested_structures_pass():
    accepts("\\begin{itemize}\n\\item Α\n  \\begin{enumerate}\n  \\item Β\\footnote{Γ.}\n  \\end{enumerate}\n"
            "\\item Δ\n\\end{itemize}\n\nΤέλος.\n")
    accepts("\\begin{tabular}{ll}\nΑ & Β \\\\ \\hline\nΓ & Δ \\\\\n\\end{tabular}\n\nΜετά.\n")


# --------------------------------------------------------------------------- found while measuring c01 and the book

def test_math_edge_whitespace_fails():
    r = run("Πριν $x$ μετά.\n")
    assert fid(r)["ok"]
    rejects(r, lambda d: nodes(d, "math")[0].__setitem__("tex", " x "))


def test_table_with_empty_cells_passes():
    accepts("\\begin{tabular}{lll}\nA & & \\\\\n & B & C \\\\\n\\end{tabular}\n\nΜετά.\n")
    accepts("\\begin{tabular}{lll}\nA & B & \\\\\nC & D & E \\\\\n\\end{tabular}\n")


def test_control_word_swallowing_the_line_end_keeps_the_paragraph_break():
    accepts("Αλφα\\eject\n\nΒήτα.\n")


def test_text_after_a_line_break_has_no_leading_space():
    r = accepts("Αλφα \\\\\n Βήτα $x$ γάμμα\n")
    texts = [n for n in walk(r.doc["blocks"]) if n.get("t") == "text"]
    assert texts[1]["v"].startswith("Βήτα")


def test_url_with_blank_is_cleaned_and_reported():
    r = run("\\url{http://a.b/c /d}\n")
    assert nodes(r.doc, "url")[0]["v"] == "http://a.b/c/d"
    assert any(i["code"] == "URL_SPACE_DROPPED" and i["level"] == "info" for i in r.report["issues"])
    assert fid(r)["ok"]


def test_text_after_caption_in_figure_is_its_own_block():
    accepts("\\begin{figure}\n\\includegraphics{a.png}\n\\caption{Λεζ}.\n\\label{f}\n\\end{figure}\nΜετά.\n")


def test_marker_then_space_at_paragraph_start_passes():
    accepts("\\index{s}{λήμμα} Αλφα βήτα.\n")
