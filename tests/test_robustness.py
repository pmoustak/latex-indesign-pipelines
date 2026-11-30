r"""Source hash / BOM / CRLF policy, fail-early checks, `%` joins and \verb (30/11/2026)."""
import hashlib
import json

import pytest

from texcanon import pandoc
from texcanon.latex import analyze
from texcanon.pipeline import MarkerCollisionError, convert, convert_file
from texcanon.policy import load_policy

P = load_policy()

try:
    EXE = pandoc.find_pandoc()
except pandoc.PandocError:          # pragma: no cover
    EXE = None

needs_pandoc = pytest.mark.skipif(EXE is None, reason="Pandoc not available")


def walk(n):
    if isinstance(n, dict):
        yield n
        for v in n.values():
            yield from walk(v)
    elif isinstance(n, list):
        for v in n:
            yield from walk(v)


def text_of(doc):
    return "".join(n["v"] for n in walk(doc["blocks"]) if n.get("t") == "text")


# ---------------------------------------------------------------- Task A

@needs_pandoc
def test_same_hash_from_both_entry_points_with_bom_and_crlf(tmp_path):
    raw = "\ufeffΠρώτη γραμμή\r\n\r\nΔεύτερη γραμμή\r\n".encode("utf-8")
    f = tmp_path / "x.tex"
    f.write_bytes(raw)
    a = convert_file(f, exe=EXE)
    b = convert(raw.decode("utf-8"), exe=EXE, source="x.tex")
    want = hashlib.sha256(raw).hexdigest()
    assert a.doc["source"]["sha256"] == b.doc["source"]["sha256"] == want
    for r in (a, b):
        s = r.doc["source"]
        assert s["bom"] is True and s["newline"] == "CRLF" and s["position_unit"] == "codepoint"
        assert s["chars"] == len(raw.decode("utf-8")) - 1       # BOM is not part of the text


@needs_pandoc
def test_crlf_bom_source_converts_with_fidelity_and_line_numbers(tmp_path):
    src = "\ufeffΠρώτη \\textbf{λέξη}\r\n%σχόλιο\r\nδεύτερη γραμμή\r\n\r\nΤρίτη\r\nτέλος\r\n"
    f = tmp_path / "x.tex"
    f.write_bytes(src.encode("utf-8"))
    r = convert_file(f, exe=EXE)
    assert r.ok, r.report["fidelity"]
    paras = [b for b in r.doc["blocks"] if b["type"] == "para"]
    assert [p["src"]["line"] for p in paras] == [1, 5]
    last = [n for n in walk(paras[1]) if n.get("t") == "text"][-1]
    assert last["src"]["line"] == 6
    # offsets count CR and are code points into the text without BOM
    body = src[1:]
    first = [n for n in walk(paras[0]) if n.get("t") == "text"][0]
    assert body[first["src"]["start"]:first["src"]["end"]].startswith("Πρώτη")


@needs_pandoc
@pytest.mark.parametrize("text,nl", [("a\nb\n", "LF"), ("a\r\nb\r\n", "CRLF"),
                                     ("a\r\nb\n", "mixed"), ("a b", "none")])
def test_newline_kinds(text, nl):
    r = convert(text, exe=EXE)
    assert r.doc["source"]["newline"] == nl
    assert r.doc["source"]["bom"] is False


@needs_pandoc
def test_str_input_hash_is_hash_of_utf8_bytes():
    r = convert("Γειά\n", exe=EXE)
    assert r.doc["source"]["sha256"] == hashlib.sha256("Γειά\n".encode("utf-8")).hexdigest()


def test_schema_declares_new_source_fields():
    from texcanon.pipeline import SCHEMA
    props = SCHEMA["properties"]["source"]["properties"]
    assert {"bom", "newline", "position_unit"} <= set(props)
    assert "code point" in json.dumps(SCHEMA["properties"]["source"]).lower()


# ---------------------------------------------------------------- Task B

def test_marker_characters_in_source_are_refused():
    for bad in ("a \u27e6L3\u27e7 b\n", "x\n\u27e7\n"):
        with pytest.raises(MarkerCollisionError) as ei:
            convert(bad)
        assert "MARKER_COLLISION" in str(ei.value)
    with pytest.raises(MarkerCollisionError) as ei:
        convert("ok\nok\n\u27e6\n")
    assert ei.value.line == 3


@needs_pandoc
def test_count_mismatches_are_errors():
    import inspect
    from texcanon import builder
    src = inspect.getsource(builder)
    # every count/row mismatch between the analyzer and Pandoc is an error
    assert '"warning", "TABLE_ROWS"' not in src


@needs_pandoc
def test_table_and_image_count_checks_exist():
    from texcanon.builder import Builder
    from texcanon.latex import Graphic, Tabular
    from texcanon.preprocess import preprocess
    info = analyze("a\n", P)
    info.graphics.append(Graphic("x.png", None, 1))
    info.tabulars.append(Tabular(1, 1, [1]))
    b = Builder(info, preprocess(info), P)
    b.build({"blocks": []})
    got = {(i["code"], i["level"]) for i in b.issues}
    assert {("IMAGE_COUNT", "error"), ("TABLE_COUNT", "error")} <= got


# ---------------------------------------------------------------- Task C1: `%` at end of line

@needs_pandoc
def test_percent_joins_lines_like_tex():
    r = convert("d%\n e f\n", exe=EXE)
    assert r.ok, r.report["fidelity"]
    assert text_of(r.doc) == "de f"
    joins = r.report["comment_joins"]
    assert len(joins) == 1 and joins[0]["line"] == 1
    assert r.report["stats"]["comment_joins"] == 1


@needs_pandoc
def test_percent_with_comment_text_and_tabs():
    r = convert("αβ% σχόλιο εδώ\n\t γδ ε\n", exe=EXE)
    assert r.ok
    assert text_of(r.doc) == "αβγδ ε"


@needs_pandoc
def test_percent_before_blank_line_keeps_paragraph_break():
    r = convert("a%\n\nb\n", exe=EXE)
    assert r.ok
    paras = [b for b in r.doc["blocks"] if b["type"] == "para"]
    assert len(paras) == 2
    r2 = convert("a%\n  \nb\n", exe=EXE)
    assert r2.ok and len([b for b in r2.doc["blocks"] if b["type"] == "para"]) == 2


@needs_pandoc
def test_escaped_percent_is_literal():
    r = convert("50\\%\nεπί\n", exe=EXE)
    assert r.ok
    assert text_of(r.doc).replace(" ", "") == "50%επί"
    assert r.report["stats"]["comment_joins"] == 0


@needs_pandoc
def test_percent_inside_url_is_not_a_comment():
    r = convert("see \\url{http://a.com/x%20y} ok\n", exe=EXE)
    assert r.ok, r.report["issues"]
    assert any(n.get("t") == "url" and n["v"] == "http://a.com/x%20y" for n in walk(r.doc["blocks"]))
    assert r.report["stats"]["comment_joins"] == 0


@needs_pandoc
def test_percent_inside_verbatim_is_not_a_comment():
    r = convert("\\begin{verbatim}\nx%\n y\n\\end{verbatim}\n", exe=EXE)
    assert r.ok
    code = [b for b in r.doc["blocks"] if b["type"] == "code"][0]
    assert code["text"].startswith("x%\n y")
    assert r.report["stats"]["comment_joins"] == 0


@needs_pandoc
def test_whole_line_comment_and_chains():
    r = convert("a\n% whole line\nb\n", exe=EXE)
    assert r.ok and text_of(r.doc).replace(" ", "") == "ab"
    r = convert("a%\n%x\n  b\n", exe=EXE)
    assert r.ok and text_of(r.doc) == "ab"


@needs_pandoc
def test_percent_join_with_crlf():
    r = convert("d%\r\n e f\r\n", exe=EXE)
    assert r.ok and text_of(r.doc) == "de f"


# ---------------------------------------------------------------- Task C2: \verb

def test_verb_chars_are_code_in_the_stream():
    for src, text in [("a \\verb|x_1 %y| b\n", "x_1%y"), ("\\verb+a|b+\n", "a|b"), ("\\verb*|p q|\n", "pq")]:
        st = analyze(src, P).stream
        assert "".join(c.ch for c in st if c.kind == "code") == text
    info = analyze("\\verb*|p q|\n", P)
    assert info.verbs[0].star is True and info.verbs[0].text == "p q"


def test_verb_is_a_known_command():
    info = analyze("\\verb|x|\n", P)
    assert not [c for c in info.commands if c[0] == "unknown"]
    assert info.errors == []


def test_unterminated_verb_is_an_error():
    assert analyze("\\verb|abc\ndef|\n", P).errors


@needs_pandoc
def test_verb_becomes_inline_code_node():
    r = convert("Γράψε \\verb|x_1 %y| και \\verb*|a  b| τέλος\n", exe=EXE)
    assert r.ok, (r.report["fidelity"], r.report["issues"])
    codes = [n for n in walk(r.doc["blocks"]) if n.get("t") == "code"]
    assert [(c["v"], c["visible_space"]) for c in codes] == [("x_1 %y", False), ("a  b", True)]
    assert text_of(r.doc) == "Γράψε  και  τέλος"
    assert r.report["stats"]["comment_joins"] == 0


@needs_pandoc
def test_verb_next_to_texttt_keeps_both():
    r = convert("\\texttt{t} \\verb|v| \\texttt{u}\n", exe=EXE)
    assert r.ok, r.report["issues"]
    codes = [n for n in walk(r.doc["blocks"]) if n.get("t") == "code"]
    assert len(codes) == 3 and "v" in codes[1] and "c" in codes[0] and "c" in codes[2]
