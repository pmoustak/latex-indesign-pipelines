r"""Builder (Pandoc AST → canonical document) and the fidelity proof, on real Pandoc."""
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


def walk(node):
    if isinstance(node, dict):
        yield node
        for v in node.values():
            yield from walk(v)
    elif isinstance(node, list):
        for v in node:
            yield from walk(v)


def items(res, t):
    return [n for n in walk(res.doc["blocks"]) if n.get("t") == t or n.get("type") == t]


def texts(res):
    return [(n["v"], n["lang"], n["src"]["line"]) for n in items(res, "text")]


# --- text and provenance ----------------------------------------------------------

def test_paragraph_runs_carry_their_source_line():
    res = run("Πρώτη γραμμή\nδεύτερη.\n")
    assert res.ok, res.report
    assert texts(res) == [("Πρώτη γραμμή", "el", 1), (" δεύτερη.", "el", 2)]


def test_runs_carry_exact_source_offsets():
    src = "Α β.\n\nΓ \\textbf{δ} ε.\n"
    res = run(src)
    for n in items(res, "text"):
        a, b = n["src"]["start"], n["src"]["end"]
        assert src[a:b].strip() == n["v"].strip()


def test_line_is_the_line_of_the_first_printed_character():
    res = run("Α\n\\[\nx = 1\n\\]\nΒ\n")
    assert res.ok, res.report
    assert items(res, "math")[0]["src"]["line"] == 3


def test_ligatures_are_what_latex_prints():
    res = run("a---b, x--y, it's\n")
    assert res.ok, res.report
    assert texts(res)[0][0] == "a\u2014b, x\u2013y, it\u2019s"


def test_heading_with_label():
    res = run("\\section{Τίτλος}\\label{s1}\nΚείμενο\n")
    assert res.ok, res.report
    h = items(res, "heading")[0]
    assert (h["command"], h["src"]["line"]) == ("section", 1)
    assert [n["id"] for n in items(res, "anchor")] == ["s1"]


def test_nested_formatting():
    res = run("\\textbf{\\textit{α}} β\n")
    p = res.doc["blocks"][0]
    assert p["content"][0]["t"] == "strong"
    assert p["content"][0]["c"][0]["t"] == "emph"


def test_language_switches_and_group_scope():
    res = run("Α \\en Word \\gr Β \\textbf{\\en X} Γ\n")
    assert res.ok, res.report
    assert [(v.strip(), lang) for v, lang, _ in texts(res)] == [
        ("Α", "el"), ("Word", "en"), ("Β", "el"), ("X", "en"), ("Γ", "el")]


def test_index_entry_is_kept_verbatim_and_parsed():
    res = run("α\\index{s}{Λήμμα!υπο|(} β\n")
    assert res.ok, res.report
    ix = items(res, "index")[0]
    assert (ix["set"], ix["raw"]) == ("s", "Λήμμα!υπο|(")
    assert [lv["text"] for lv in ix["levels"]] == ["Λήμμα", "υπο"]
    assert ix["range"] == "open"


def test_lists():
    res = run("\\begin{enumerate}\n\\item Ένα\n\\item Δύο\n\\end{enumerate}\n")
    assert res.ok, res.report
    lst = items(res, "list")[0]
    assert lst["ordered"] is True and len(lst["items"]) == 2


def test_container_environment_becomes_one_element():
    res = run("Πριν\n\n\\begin{defarea}{Ορισμός}\nΣώμα.\n\\end{defarea}\n\nΜετά\n")
    assert res.ok, res.report
    d = items(res, "container")[0]
    assert d["element"] == "definition"
    assert d["title"][0]["v"] == "Ορισμός"
    assert d["blocks"][0]["content"][0]["v"] == "Σώμα."


def test_figure_with_caption_and_image():
    src = ("\\begin{figure}\n\\centering\n\\includegraphics[scale=0.5]{fig/a.pdf}\n"
           "\\caption[Σύντομη]{Μεγάλη λεζάντα}\n\\label{f1}\n\\end{figure}\n")
    res = run(src)
    assert res.ok, res.report
    f = items(res, "figure")[0]
    assert f["caption"][0]["v"] == "Μεγάλη λεζάντα"
    assert f["short_caption"][0]["v"] == "Σύντομη"
    img = items(res, "image")[0]
    assert (img["path"], img["options"]) == ("fig/a.pdf", "scale=0.5")


def test_code_is_taken_verbatim_from_the_source():
    src = "\\begin{code}\n> x <- c(1,  2) # 'a'--b\n\\end{code}\n"
    res = run(src)
    assert res.ok, res.report
    assert items(res, "code")[0]["text"] == "> x <- c(1,  2) # 'a'--b"


def test_footnote():
    res = run("Κείμενο\\footnote{Σημείωση εδώ.} συνέχεια.\n")
    assert res.ok, res.report
    note = items(res, "note")[0]
    assert note["blocks"][0]["content"][0]["v"] == "Σημείωση εδώ."


def test_inline_and_display_math():
    res = run("Έστω $\\binom{N}{n}$ και\n\\[\nx = 1\n\\]\nτέλος\n")
    assert res.ok, res.report
    assert [(m["mode"], m["tex"].strip()) for m in items(res, "math")] == [
        ("inline", "\\binom{N}{n}"), ("display", "x = 1")]


def test_table_rows_carry_their_lines():
    src = ("\\begin{tabular}{ll}\n\\hline\nΑ & Β \\\\\n\\hline\nΓ & Δ \\\\\n\\end{tabular}\n")
    res = run(src)
    assert res.ok, res.report
    t = items(res, "table")[0]
    assert [r["src"]["line"] for r in t["rows"]] == [3, 5]


def test_control_space_stays_an_ordinary_space():
    # Pandoc turns "\ " into a no-break space; LaTeX prints a normal, breakable one
    res = run("Στις ΗΠΑ\\ που ζουν\n")
    assert res.ok, res.report
    assert texts(res)[0][0] == "Στις ΗΠΑ που ζουν"


def test_control_space_inside_raw_argument_is_left_alone():
    res = run("α\\index{s}{Λ\\ Μ} β\n")
    assert res.ok, res.report
    assert items(res, "index")[0]["raw"] == "Λ\\ Μ"


def test_text_after_caption_keeps_source_order_and_is_reported():
    src = ("\\begin{figure}\n\\includegraphics{a.pdf}\n\\caption{Λεζάντα}.\n\\end{figure}\n")
    res = run(src)
    assert res.report["fidelity"]["ok"], res.report["fidelity"]
    assert any(i["code"] == "TEXT_IN_FIGURE" and i["line"] == 3 for i in res.report["issues"])


def test_placeholder_is_reported_once_per_run():
    res = run("\\begin{figure}\n\\includegraphics{a.pdf}\n"
              "\\caption[List of figure caption goes here]{Λ}\n\\end{figure}\n")
    assert [i["code"] for i in res.report["issues"]].count("PLACEHOLDER") == 1


# --- the proof catches what it must catch --------------------------------------------

def test_fidelity_detects_an_altered_character():
    res = run("Πρώτη γραμμή\nδεύτερη.\n")
    doc = copy.deepcopy(res.doc)
    first = next(n for n in walk(doc["blocks"]) if n.get("t") == "text")
    first["v"] = first["v"].replace("γ", "κ", 1)
    report = check(res.info, res.prepared, doc)
    assert not report["ok"]
    assert report["mismatches"][0]["line"] == 1


def test_fidelity_detects_a_lost_word():
    res = run("ένα δύο τρία\n")
    doc = copy.deepcopy(res.doc)
    first = next(n for n in walk(doc["blocks"]) if n.get("t") == "text")
    first["v"] = "ένα τρία"
    assert not check(res.info, res.prepared, doc)["ok"]


def test_fidelity_detects_a_lost_space():
    res = run("ένα δύο\n")
    doc = copy.deepcopy(res.doc)
    first = next(n for n in walk(doc["blocks"]) if n.get("t") == "text")
    first["v"] = "έναδύο"
    report = check(res.info, res.prepared, doc)
    assert not report["ok"]
    assert report["whitespace"][0]["code"] == "WHITESPACE_LOST"


def test_unknown_raw_latex_is_kept_and_reported():
    res = run("α \\en \\foo{x} β\n")
    assert not res.ok
    assert any(i["code"] == "UNCONVERTED_RAW" for i in res.report["issues"])
    assert items(res, "raw")


def test_document_is_schema_valid():
    res = run("\\section{Τ}\nΑ \\textit{β} $x$\\footnote{γ}\n")
    assert res.report["schema_errors"] == []
