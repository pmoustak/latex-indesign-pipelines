r"""QA rules: they only REPORT; text is never changed."""
import csv
import json

import pytest

from texcanon import pandoc, qa
from texcanon.__main__ import main
from texcanon.latex import analyze
from texcanon.pipeline import convert
from texcanon.policy import DEFAULT_POLICY as P_PATH, load_policy

P = load_policy()

try:
    EXE = pandoc.find_pandoc()
except pandoc.PandocError:          # pragma: no cover
    EXE = None

needs_pandoc = pytest.mark.skipif(EXE is None, reason="Pandoc not available")


def find(src, code, policy=P):
    return [f for f in qa.check(analyze(src, policy), None, policy, file="t.tex") if f["code"] == code]


def codes(src):
    return {f["code"] for f in qa.check(analyze(src, P), None, P)}


# --- finding shape / levels ---------------------------------------------------------------

def test_finding_shape_and_default_levels():
    (f,) = find("Α διαθέσιμο/προσβάσιμο β\n", "SLASH_ALTERNATIVE")
    assert f["kind"] == "editorial" and f["level"] == "warning" and f["file"] == "t.tex"
    assert (f["line"], f["col"]) == (1, 3)
    assert f["text"] == "διαθέσιμο/προσβάσιμο"
    assert "proposal" not in f
    assert P.qa_levels["GREEK_IN_ENGLISH"] == "error"
    assert P.qa_levels["EMPTY_FORMAT"] == "info"


def test_level_override_from_policy(tmp_path):
    toml = open(str(P_PATH), encoding="utf-8").read()
    toml = toml.replace('SLASH_ALTERNATIVE = "warning"', 'SLASH_ALTERNATIVE = "error"')
    p = tmp_path / "p.toml"
    p.write_text(toml, encoding="utf-8")
    pol = load_policy(p)
    assert find("α/β\n", "SLASH_ALTERNATIVE", pol)[0]["level"] == "error"


def test_invalid_level_is_rejected(tmp_path):
    from texcanon.policy import PolicyError
    toml = open(str(P_PATH), encoding="utf-8").read().replace(
        'SLASH_ALTERNATIVE = "warning"', 'SLASH_ALTERNATIVE = "fatal"')
    p = tmp_path / "p.toml"
    p.write_text(toml, encoding="utf-8")
    with pytest.raises(PolicyError):
        load_policy(p)


def test_crlf_and_bom_line_numbers():
    src = "\ufeffπρώτη\r\nδεύτερη α/β\r\n"
    (f,) = find(src, "SLASH_ALTERNATIVE")
    assert (f["line"], f["col"]) == (2, 9)
    src2 = "\ufeffΑ/Β\r\n"
    (g,) = find(src2, "SLASH_ALTERNATIVE")
    assert (g["line"], g["col"]) == (1, 1)


# --- PLACEHOLDER ----------------------------------------------------------------------------

def test_placeholder_in_text_and_caption_option():
    src = "Κείμενο TODO εδώ\n\\caption[List of figure caption goes here]{Λ}\n"
    fs = find(src, "PLACEHOLDER")
    assert [(f["line"], f["kind"], f["level"]) for f in fs] == [(1, "editorial", "warning"),
                                                                 (2, "editorial", "warning")]


def test_no_placeholder_in_clean_text():
    assert find("Καθαρό κείμενο.\n", "PLACEHOLDER") == []


# --- SLASH_ALTERNATIVE ----------------------------------------------------------------------

def test_slash_alternative_with_spaces():
    (f,) = find("Αντιθέτως/ Τουναντίον\n", "SLASH_ALTERNATIVE")
    assert f["text"] == "Αντιθέτως/ Τουναντίον"


@pytest.mark.parametrize("src", [
    "Ο τύπος $α/β$ είναι\n",
    "Δείτε \\url{http://a.gr/β/γ} εδώ\n",
    "% σχόλιο α/β\nΚείμενο\n",
    "x/y και 1/2\n",
    "\\begin{verbatim}\nα/β\n\\end{verbatim}\n",
])
def test_slash_not_reported_outside_text(src):
    assert find(src, "SLASH_ALTERNATIVE") == []


# --- LATIN_IN_GREEK -------------------------------------------------------------------------

def test_latin_homoglyph_in_greek_word_has_proposal():
    (f,) = find("το Aρχείο μας\n", "LATIN_IN_GREEK")     # Latin A
    assert f["kind"] == "markup" and f["text"] == "Aρχείο"
    assert f["proposal"] == "Αρχείο" and f["proposal"] != f["text"]
    assert (f["line"], f["col"]) == (1, 4)
    (g,) = find("συχνoτήτων\n", "LATIN_IN_GREEK")        # Latin o
    assert g["proposal"] == "συχνοτήτων"


def test_latin_in_greek_without_homoglyph_has_no_proposal():
    (f,) = find("Πeαρσον q\n", "LATIN_IN_GREEK")
    assert "proposal" not in f


def test_caption_short_title_does_not_glue_to_the_caption():
    assert find("\\caption[Short title here]{Λεζάντα}\n", "LATIN_IN_GREEK") == []


@pytest.mark.parametrize("src", ["Greek λέξη και English word\n", "Η \\en R \\gr γλώσσα\n",
                                 "το R-τετράγωνο\n"])
def test_pure_words_are_not_latin_in_greek(src):
    assert find(src, "LATIN_IN_GREEK") == []


# --- SWITCH_EATS_SPACE ----------------------------------------------------------------------

def test_switch_eats_space():
    (f,) = find("(\\en Uniform Crime Reports)\\gr του\n", "SWITCH_EATS_SPACE")
    assert f["kind"] == "markup" and f["proposal"] == "\\gr{} "
    assert (f["line"], f["col"]) == (1, 28)
    (g,) = find("αβγ\\en Word\n", "SWITCH_EATS_SPACE")
    assert g["proposal"] == "\\en{} "


@pytest.mark.parametrize("src", ["λέξη \\gr του\n", "λέξη\\gr{} του\n", "% x\\gr του\n",
                                 "\\gr\\en x\n", "$a\\gr b$\n", "\\grammar x\n"])
def test_switch_after_space_is_fine(src):
    assert find(src, "SWITCH_EATS_SPACE") == []


# --- INDEX_RANGE / INDEX_EMPTY --------------------------------------------------------------

def test_index_range_open_without_close_and_close_without_open():
    src = ("\\index{s}{Α|(}\n"          # 1 open, never closed
           "\\index{s}{Β|(}\n"          # 2
           "\\index{s}{Β|)}\n"          # 3 fine
           "\\index{s}{Γ|)}\n"          # 4 close without open
           "\\index{Δ|(}\n"             # 5 plain form, open ..
           "\\index{Δ|(}\n"             # 6 nested re-open
           "\\index{Δ|)}\n")            # 7
    fs = find(src, "INDEX_RANGE")
    assert sorted((f["line"], f["text"]) for f in fs) == [(1, "Α"), (4, "Γ"), (6, "Δ")]
    assert all(f["kind"] == "markup" and f["level"] == "warning" for f in fs)


def test_index_range_paired_is_clean_and_sets_are_separate():
    assert find("\\index{s}{Α|(} κείμενο \\index{s}{Α|)}\n", "INDEX_RANGE") == []
    fs = find("\\index{s}{Α|(}\\index{t}{Α|)}\n", "INDEX_RANGE")
    assert len(fs) == 2


def test_index_empty():
    fs = find("\\index{s}{} και \\index{} και \\index{s}{Όρος}\n", "INDEX_EMPTY")
    assert len(fs) == 2
    assert find("\\index{s}{Όρος}\n", "INDEX_EMPTY") == []


# --- URL_SPACE ------------------------------------------------------------------------------

def test_url_space():
    (f,) = find("\\url{http://a.gr/x y}\n", "URL_SPACE")
    assert f["text"] == "http://a.gr/x y" and "proposal" not in f
    assert len(find("\\href{http://a.gr/x\n y}{τίτλος}\n", "URL_SPACE")) == 1
    assert find("\\url{http://a.gr/x} \\href{http://b.gr}{α β}\n", "URL_SPACE") == []


# --- EMPTY_FORMAT ---------------------------------------------------------------------------

def test_empty_format():
    (f,) = find("\\textit{} Κείμενο\n", "EMPTY_FORMAT")
    assert f["level"] == "info" and f["kind"] == "markup" and f["col"] == 1
    assert find("\\textit{Κείμενο}\n", "EMPTY_FORMAT") == []


# --- GREEK_IN_ENGLISH (needs the built doc) -------------------------------------------------

@needs_pandoc
def test_greek_in_english_run():
    res = convert("Αρχή\n\n\\en FBI είναι ο αριθμός\n\n\\gr Τέλος\n", exe=EXE)
    fs = [i for i in res.report["issues"] if i["code"] == "GREEK_IN_ENGLISH"]
    assert len(fs) == 1
    f = fs[0]
    assert f["level"] == "error" and f["kind"] == "markup" and f["line"] == 3
    assert f["proposal"] == "add \\gr before the Greek text"
    assert not res.ok
    assert res.report["qa"]["GREEK_IN_ENGLISH"] == 1


@needs_pandoc
def test_greek_homoglyph_inside_english_word_proposes_latin_letter():
    # "CΙ" with Greek Iota, "Νormal" with Greek Nu: typing errors, not a missing \gr
    res = convert("Αρχή \\en bootstrap CΙ and Νormal model \\gr τέλος\n", exe=EXE)
    fs = sorted((i["text"], i.get("proposal")) for i in res.report["issues"]
                if i["code"] == "GREEK_IN_ENGLISH")
    assert fs == [("CΙ", "CI"), ("Νormal", "Normal")]


@needs_pandoc
def test_real_greek_and_homoglyph_in_one_english_run():
    res = convert("Αρχή \\en Νormal είναι ο \\gr τέλος\n", exe=EXE)
    fs = sorted((i["text"], i.get("proposal")) for i in res.report["issues"]
                if i["code"] == "GREEK_IN_ENGLISH")
    assert ("Νormal", "Normal") in fs
    assert any(p == "add \\gr before the Greek text" for _, p in fs)


@needs_pandoc
def test_correct_language_switch_is_clean():
    res = convert("Αρχή \\en FBI report \\gr και τέλος\n", exe=EXE)
    assert not [i for i in res.report["issues"] if i["code"] == "GREEK_IN_ENGLISH"]


@needs_pandoc
def test_pipeline_issue_shape_and_ok_with_warnings_only():
    res = convert("Κείμενο α/β εδώ\n", exe=EXE)
    (i,) = [i for i in res.report["issues"] if i["code"] == "SLASH_ALTERNATIVE"]
    assert {"level", "code", "line", "msg"} <= set(i)
    assert res.ok and res.report["qa"] == {"SLASH_ALTERNATIVE": 1}


# --- CLI ------------------------------------------------------------------------------------

@needs_pandoc
def test_cli_qa_json_csv_and_exit_codes(tmp_path):
    a = tmp_path / "a.tex"
    a.write_bytes("\ufeffΚείμενο α/β εδώ\r\n".encode("utf-8"))
    out, csv_path = tmp_path / "o.json", tmp_path / "o.csv"
    assert main(["qa", str(a), "-o", str(out), "--csv", str(csv_path)]) == 0
    data = json.loads(out.read_text(encoding="utf-8"))
    assert data["totals"]["SLASH_ALTERNATIVE"] == 1
    assert data["files"][0]["findings"][0]["line"] == 1
    raw = csv_path.read_bytes()
    assert raw.startswith(b"\xef\xbb\xbf")
    rows = list(csv.reader(raw.decode("utf-8-sig").splitlines()))
    assert rows[0] == ["file", "line", "col", "code", "kind", "level", "text", "proposal", "msg"]
    assert rows[1][3] == "SLASH_ALTERNATIVE"

    b = tmp_path / "b.tex"
    b.write_text("\\en FBI είναι\n", encoding="utf-8")
    assert main(["qa", str(b), "-o", str(tmp_path / "b.json")]) == 1


def test_cli_qa_missing_file_fails_but_source_rules_still_run(tmp_path):
    out = tmp_path / "o.json"
    assert main(["qa", str(tmp_path / "nope.tex"), "-o", str(out)]) == 1
    data = json.loads(out.read_text(encoding="utf-8"))
    assert data["files"][0]["failed"]


@needs_pandoc
def test_cli_qa_conversion_failure_still_reports_source_rules(tmp_path):
    a = tmp_path / "a.tex"
    a.write_text("Κείμενο α/β \\begin{foo}\n", encoding="utf-8")
    out = tmp_path / "o.json"
    rc = main(["qa", str(a), "-o", str(out)])
    data = json.loads(out.read_text(encoding="utf-8"))
    assert any(f["code"] == "SLASH_ALTERNATIVE" for f in data["files"][0]["findings"])
    assert rc in (0, 1)
