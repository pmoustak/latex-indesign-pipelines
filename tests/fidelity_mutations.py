r"""Mutation operators and an independent oracle for the property tests of the fidelity check.

The oracle reads a canonical document with a plain depth-first JSON walk (key order, no
reader logic from ``texcanon.fidelity``) and returns what the document PRINTS: character
tokens with a "whitespace precedes" flag, code characters including whitespace, and
zero-width marker tokens.  A mutation is *effective* when the oracle's output changes; the
checker must then reject the document.  Benign rewrites leave the oracle unchanged and the
checker must accept.

Excluded by design (the oracle sees no change, so they are never asserted): swapping
identical items, paragraph-boundary moves that keep the character stream, spaces before
block ends, whitespace inside math/URL, merging paragraphs at a real boundary (documented
residual: the stream has no paragraph flag).
"""
from __future__ import annotations

import copy
import random

BLOCK_KEYS_PENDING = ("title", "term", "caption", "short_caption")
MARKERS = ("index", "anchor", "xref", "image")


# --------------------------------------------------------------------------- oracle

def oracle(doc: dict) -> list[tuple]:
    out: list[tuple] = []
    pending = [True]

    def text(s: str, kind: str) -> None:
        for ch in s:
            if kind == "code":
                out.append(("c", ch, "code", pending[0]))
                pending[0] = False
            elif ch in " \t\r\n":
                if kind == "text":
                    out.append(("w", ch))       # the exact whitespace character is part of what is printed
                    pending[0] = True
            else:
                out.append(("c", ch, kind, pending[0]))
                pending[0] = False

    def marker(kind: str, payload: str) -> None:
        out.append(("m", kind, payload))

    def walk(n) -> None:
        if isinstance(n, list):
            for x in n:
                walk(x)
            return
        if not isinstance(n, dict):
            return
        t = n.get("t")
        typ = n.get("type")
        if t is None and typ is not None:
            pending[0] = True
            if typ == "code":
                text(n["text"], "code")
            else:
                for k, v in n.items():
                    if k in ("src", "lang"):
                        continue
                    if k in BLOCK_KEYS_PENDING:
                        pending[0] = True
                    walk(v)
            pending[0] = True
            return
        if t == "text":
            text(n["v"], "text")
        elif t == "math":
            marker("@math[", "")                # Α3: the two ends of a formula are part of what prints
            text(n["tex"], "math")
            marker("@math]", "")
        elif t == "url":
            text(n["v"], "url")
        elif t == "code" and "v" in n:
            text(n["v"], "code")
        elif t == "note":
            walk(n["blocks"])
            pending[0] = False
        elif t == "break":
            pending[0] = True
        elif t == "index":
            marker("@index", f"{n['set']}|{n['raw']}")
        elif t == "anchor":
            marker("@label", f"label|{n['id']}")
        elif t == "xref":
            marker("@ref", f"{n['kind']}|{n['target']}")
        elif t == "image":
            marker("@image", n["path"])
        elif "c" in n:
            walk(n["c"])
        else:                                   # a container of blocks without a type of its own (list item dict etc.)
            for k, v in n.items():
                if k in ("src", "lang"):
                    continue
                if k in BLOCK_KEYS_PENDING:
                    pending[0] = True
                walk(v)

    walk(doc["blocks"])
    return _w2(out)


INVISIBLE = ("@index", "@label")


def _w2(out: list[tuple]) -> list[tuple]:
    """\\index and \\label print nothing and LaTeX keeps one space across them (\\@bsphack /
    \\@esphack): the side of the whitespace does not change what prints.  Canonical form: the
    whitespace that follows a run of them goes before the run."""
    res: list[tuple] = []
    i, n = 0, len(out)
    while i < n:
        if out[i][0] == "m" and out[i][1] in INVISIBLE:
            j = i
            while j < n and out[j][0] == "m" and out[j][1] in INVISIBLE:
                j += 1
            k = j
            while k < n and out[k][0] == "w":
                k += 1
            res.extend(out[j:k])
            res.extend(out[i:j])
            i = k
        else:
            res.append(out[i])
            i += 1
    return res


# --------------------------------------------------------------------------- collection helpers

def _classify(v: list) -> str | None:
    if not v:
        return None
    if all(isinstance(x, dict) and "type" in x and "t" not in x for x in v):
        return "blocks"
    if all(isinstance(x, dict) and "t" in x for x in v):
        return "inlines"
    if all(isinstance(x, list) for x in v):
        return "items"
    if all(isinstance(x, dict) and "cells" in x for x in v):
        return "rows"
    if all(isinstance(x, dict) and "blocks" in x and "align" in x for x in v):
        return "cells"
    return None


def lists_of(doc: dict) -> list[tuple[str, list]]:
    found: list[tuple[str, list]] = []

    def rec(n):
        if isinstance(n, dict):
            for v in n.values():
                rec(v)
        elif isinstance(n, list):
            k = _classify(n)
            if k:
                found.append((k, n))
            for x in n:
                rec(x)
    rec(doc["blocks"])
    return found


def nodes_of(doc: dict, pred) -> list[dict]:
    out: list[dict] = []

    def rec(n):
        if isinstance(n, dict):
            if pred(n):
                out.append(n)
            for v in n.values():
                rec(v)
        elif isinstance(n, list):
            for x in n:
                rec(x)
    rec(doc["blocks"])
    return out


def _inside_ids(n) -> set:
    ids: set = set()

    def rec(x):
        if isinstance(x, (dict, list)):
            ids.add(id(x))
            for v in (x.values() if isinstance(x, dict) else x):
                rec(v)
    rec(n)
    return ids


def is_text(n: dict) -> bool:
    return n.get("t") == "text" and bool(n.get("v"))


def is_float(n: dict) -> bool:
    return n.get("type") in ("figure", "table")


def has_caption(n: dict) -> bool:
    return bool(n.get("caption") or n.get("short_caption"))


LETTERS = "αβγδεζηθικλμνξοπρστυφχψωabcxyz"


def _edit_str(s: str, rng: random.Random, keep_space=True) -> str | None:
    """delete / replace / insert one non-space character."""
    pos = [i for i, ch in enumerate(s) if ch not in " \t\r\n"]
    if not pos:
        return None
    i = rng.choice(pos)
    op = rng.choice(["del", "rep", "ins"])
    if op == "del":
        return s[:i] + s[i + 1:]
    ch = rng.choice(LETTERS)
    if op == "rep":
        return s[:i] + (ch if ch != s[i] else "ζ" if s[i] != "ζ" else "ξ") + s[i + 1:]
    return s[:i] + ch + s[i:]


# --------------------------------------------------------------------------- effective mutations

def m_char_edit(doc, rng):
    c = nodes_of(doc, is_text)
    if not c:
        return False
    n = rng.choice(c)
    new = _edit_str(n["v"], rng)
    if new is None:
        return False
    n["v"] = new
    return True


def m_ws_edit(doc, rng):
    c = [n for n in nodes_of(doc, is_text) if len(n["v"].strip()) > 1]
    if not c:
        return False
    n = rng.choice(c)
    s = n["v"]
    inner = [i for i in range(1, len(s)) if s[i] not in " \t\r\n" and s[i - 1] not in " \t\r\n"]
    spaces = [i for i in range(1, len(s) - 1) if s[i] == " " and s[i - 1] not in " \t\r\n" and s[i + 1] not in " \t\r\n"]
    ops = (["ins"] if inner else []) + (["del"] if spaces else [])
    if not ops:
        return False
    if rng.choice(ops) == "ins":
        i = rng.choice(inner)
        n["v"] = s[:i] + " " + s[i:]
    else:
        i = rng.choice(spaces)
        n["v"] = s[:i] + s[i + 1:]
    return True


def _list_pick(doc, rng, min_len=2):
    c = [(k, l) for k, l in lists_of(doc) if len(l) >= min_len]
    return rng.choice(c) if c else None


def m_list_delete(doc, rng):
    p = _list_pick(doc, rng, 1)
    if not p:
        return False
    del p[1][rng.randrange(len(p[1]))]
    return True


def m_list_duplicate(doc, rng):
    p = _list_pick(doc, rng, 1)
    if not p:
        return False
    i = rng.randrange(len(p[1]))
    p[1].insert(i, copy.deepcopy(p[1][i]))
    return True


def m_list_swap(doc, rng):
    p = _list_pick(doc, rng)
    if not p:
        return False
    i, j = rng.sample(range(len(p[1])), 2)
    p[1][i], p[1][j] = p[1][j], p[1][i]
    return True


def m_list_move(doc, rng):
    p = _list_pick(doc, rng)
    if not p:
        return False
    i = rng.randrange(len(p[1]))
    x = p[1].pop(i)
    p[1].insert(rng.randrange(len(p[1]) + 1), x)
    return True


def m_list_reverse(doc, rng):
    p = _list_pick(doc, rng)
    if not p:
        return False
    p[1].reverse()
    return True


def m_list_rotate(doc, rng):
    p = _list_pick(doc, rng)
    if not p:
        return False
    k = rng.randrange(1, len(p[1]))
    p[1][:] = p[1][k:] + p[1][:k]
    return True


def _move_other(doc, rng, pick_elem=None):
    all_lists = lists_of(doc)
    for _ in range(30):
        kind, src = rng.choice(all_lists)
        cand = [i for i, x in enumerate(src) if pick_elem is None or (isinstance(x, dict) and pick_elem(x))]
        if not cand:
            continue
        targets = [l for k, l in all_lists if k == kind and l is not src]
        if not targets:
            continue
        i = rng.choice(cand)
        dst = rng.choice(targets)
        if id(dst) in _inside_ids(src[i]):
            continue
        x = src.pop(i)
        dst.insert(rng.randrange(len(dst) + 1), x)
        return True
    return False


def m_move_other(doc, rng):
    return _move_other(doc, rng)


def m_move_note(doc, rng):
    return _move_other(doc, rng, lambda x: x.get("t") == "note")


def m_float_move(doc, rng):
    return _move_other(doc, rng, is_float) if rng.random() < 0.5 else _float_within(doc, rng)


def _float_within(doc, rng):
    c = [(k, l) for k, l in lists_of(doc) if k == "blocks" and len(l) >= 2 and any(isinstance(x, dict) and is_float(x) for x in l)]
    if not c:
        return False
    _, l = rng.choice(c)
    i = rng.choice([i for i, x in enumerate(l) if isinstance(x, dict) and is_float(x)])
    x = l.pop(i)
    l.insert(rng.randrange(len(l) + 1), x)
    return True


def _marker(n):
    return n.get("t") in MARKERS


def m_marker_del(doc, rng):
    for _ in range(30):
        kind, l = rng.choice(lists_of(doc))
        idx = [i for i, x in enumerate(l) if kind == "inlines" and _marker(x)]
        if idx:
            del l[rng.choice(idx)]
            return True
    return False


def m_marker_move(doc, rng):
    return _move_other(doc, rng, _marker)


def m_code_edit(doc, rng):
    blocks = nodes_of(doc, lambda n: n.get("type") == "code" and n.get("text"))
    verbs = nodes_of(doc, lambda n: n.get("t") == "code" and n.get("v"))
    c = [(b, "text") for b in blocks] + [(v, "v") for v in verbs]
    if not c:
        return False
    node, key = rng.choice(c)
    s = node[key]
    op = rng.choice(["char", "indent", "interior", "trailing", "delspace"])
    if op == "char":
        new = _edit_str(s, rng)
        if new is None:
            return False
    elif op == "indent":
        new = rng.choice(["  ", "\t"]) + s
    elif op == "interior":
        i = rng.randrange(1, len(s)) if len(s) > 1 else 0
        new = s[:i] + " " + s[i:]
    elif op == "trailing":
        new = s + " "
    else:
        sp = [i for i, ch in enumerate(s) if ch == " "]
        if not sp:
            return False
        i = rng.choice(sp)
        new = s[:i] + s[i + 1:]
    node[key] = new
    return True


def m_math_edit(doc, rng):
    c = nodes_of(doc, lambda n: n.get("t") == "math" and n.get("tex"))
    if not c:
        return False
    n = rng.choice(c)
    new = _edit_str(n["tex"], rng)
    if new is None:
        return False
    n["tex"] = new
    return True


def _floats(doc):
    return nodes_of(doc, is_float)


def m_caption_swap(doc, rng):
    f = [x for x in _floats(doc) if has_caption(x)]
    if len(f) < 2:
        return False
    a, b = rng.sample(f, 2)
    for k in ("short_caption", "caption"):
        a[k], b[k] = b.get(k), a.get(k)
    return True


def m_caption_move(doc, rng):
    with_c = [x for x in _floats(doc) if has_caption(x)]
    without = [x for x in _floats(doc) if not has_caption(x)]
    if not with_c or not without:
        return False
    a, b = rng.choice(with_c), rng.choice(without)
    for k in ("short_caption", "caption"):
        b[k], a[k] = a.get(k), None if k == "short_caption" else []
    return True


def m_caption_edit(doc, rng):
    c = []
    for f in _floats(doc):
        for k in ("short_caption", "caption"):
            c += [n for n in (f.get(k) or []) if is_text(n)]
    if not c:
        return False
    n = rng.choice(c)
    new = _edit_str(n["v"], rng)
    if new is None:
        return False
    n["v"] = new
    return True


def m_caption_delete(doc, rng):
    f = [x for x in _floats(doc) if has_caption(x)]
    if not f:
        return False
    x = rng.choice(f)
    x["short_caption"], x["caption"] = None, []
    return True


def m_split_para(doc, rng):
    c = [(l, i) for k, l in lists_of(doc) if k == "blocks" for i, b in enumerate(l)
         if b.get("type") == "para" and any(is_text(n) and len(n["v"]) > 1 for n in b["content"])]
    if not c:
        return False
    l, i = rng.choice(c)
    b = l[i]
    ti = rng.choice([j for j, n in enumerate(b["content"]) if is_text(n) and len(n["v"]) > 1])
    n = b["content"][ti]
    cut = rng.randrange(1, len(n["v"]))
    first = dict(n, v=n["v"][:cut])
    second = dict(copy.deepcopy(n), v=n["v"][cut:])
    nb = copy.deepcopy(b)
    nb["content"] = [second] + copy.deepcopy(b["content"][ti + 1:])
    b["content"] = b["content"][:ti] + [first]
    l.insert(i + 1, nb)
    return True


def m_space_at_marker(doc, rng):
    """Round 2, Α1: add or remove the space before or after a marker that prints (a reference
    number, a picture, a footnote mark)."""
    c = [(l, i) for k, l in lists_of(doc) if k == "inlines" for i, n in enumerate(l)
         if isinstance(n, dict) and n.get("t") in ("xref", "image", "note")]
    rng.shuffle(c)
    for l, i in c:
        ops = []
        if i > 0 and is_text(l[i - 1]) and l[i - 1]["v"].strip():
            ops.append("before")
        if i + 1 < len(l) and is_text(l[i + 1]) and l[i + 1]["v"].strip():
            ops.append("after")
        if not ops:
            continue
        if rng.choice(ops) == "before":
            v = l[i - 1]["v"]
            l[i - 1]["v"] = v[:-1] if v.endswith(" ") else v + " "
        else:
            v = l[i + 1]["v"]
            l[i + 1]["v"] = v[1:] if v.startswith(" ") else " " + v
        return True
    return False


def m_math_split(doc, rng):
    """Round 2, Α3: one formula becomes two ($a=b$ -> $a=$$b$)."""
    c = [(l, i) for k, l in lists_of(doc) if k == "inlines" for i, n in enumerate(l)
         if isinstance(n, dict) and n.get("t") == "math" and len(n["tex"].strip()) > 1]
    if not c:
        return False
    l, i = rng.choice(c)
    tex = l[i]["tex"]
    cuts = [j for j in range(1, len(tex)) if tex[j - 1] not in " \t\r\n" and tex[j] not in " \t\r\n"]
    if not cuts:
        return False
    j = rng.choice(cuts)
    l[i:i + 1] = [dict(l[i], tex=tex[:j]), dict(copy.deepcopy(l[i]), tex=tex[j:])]
    return True


def m_math_merge(doc, rng):
    """Round 2, Α3: two formulas, adjacent or one space apart, become one ($a$ $b$ -> $a b$)."""
    c = []
    for k, l in lists_of(doc):
        if k != "inlines":
            continue
        for i, n in enumerate(l):
            if not (isinstance(n, dict) and n.get("t") == "math"):
                continue
            if i + 1 < len(l) and l[i + 1].get("t") == "math" and l[i + 1]["mode"] == n["mode"]:
                c.append((l, i, 2, ""))
            elif (i + 2 < len(l) and is_text(l[i + 1]) and l[i + 1]["v"] == " "
                  and l[i + 2].get("t") == "math" and l[i + 2]["mode"] == n["mode"]):
                c.append((l, i, 3, " "))
    if not c:
        return False
    l, i, span, sep = rng.choice(c)
    l[i:i + span] = [dict(l[i], tex=l[i]["tex"] + sep + l[i + span - 1]["tex"])]
    return True


def m_label_into_heading(doc, rng):
    """E1c (9/12): a label further down climbs into the end of a heading above it, over text."""
    seq = []                                    # (kind, list, index) in reading order

    def walk_blocks(blocks):
        for b in blocks:
            if not isinstance(b, dict):
                continue
            if b.get("type") == "heading":
                seq.append(("heading", b["content"], None))
            elif isinstance(b.get("content"), list):
                for i, n in enumerate(b["content"]):
                    if isinstance(n, dict) and n.get("t") == "anchor":
                        seq.append(("anchor", b["content"], i))
            for key in ("blocks",):
                if isinstance(b.get(key), list):
                    walk_blocks(b[key])
            for item in b.get("items", []) if isinstance(b.get("items"), list) else []:
                if isinstance(item, list):
                    walk_blocks(item)

    walk_blocks(doc["blocks"])
    pairs = [(h, a) for k, h in enumerate(seq) if h[0] == "heading"
             for a in seq[k + 1:] if a[0] == "anchor"]
    if not pairs:
        return False
    (_, hcontent, _), (_, alist, ai) = rng.choice(pairs)
    hcontent.append(alist.pop(ai))
    return True


EFFECTIVE = {
    "char_edit": m_char_edit, "ws_edit": m_ws_edit, "space_at_marker": m_space_at_marker,
    "label_into_heading": m_label_into_heading,
    "math_split": m_math_split, "math_merge": m_math_merge,
    "list_delete": m_list_delete, "list_duplicate": m_list_duplicate, "list_swap": m_list_swap,
    "list_move": m_list_move, "list_reverse": m_list_reverse, "list_rotate": m_list_rotate,
    "move_other": m_move_other, "move_note": m_move_note, "float_move": m_float_move,
    "marker_del": m_marker_del, "marker_move": m_marker_move,
    "code_edit": m_code_edit, "math_edit": m_math_edit,
    "caption_swap": m_caption_swap, "caption_move": m_caption_move,
    "caption_edit": m_caption_edit, "caption_delete": m_caption_delete,
    "split_para": m_split_para,
}


# --------------------------------------------------------------------------- benign rewrites

def b_split_text(doc, rng):
    c = [(l, i) for k, l in lists_of(doc) if k == "inlines" for i, n in enumerate(l)
         if is_text(n) and " " in n["v"].strip()]
    if not c:
        return False
    l, i = rng.choice(c)
    n = l[i]
    sp = [j for j, ch in enumerate(n["v"]) if ch == " " and 0 < j < len(n["v"]) - 1]
    if not sp:
        return False
    j = rng.choice(sp)
    a, b = dict(n, v=n["v"][:j]), dict(copy.deepcopy(n), v=n["v"][j:])
    l[i:i + 1] = [a, b]
    return True


def b_merge_text(doc, rng):
    c = [(l, i) for k, l in lists_of(doc) if k == "inlines" for i in range(len(l) - 1)
         if is_text(l[i]) and is_text(l[i + 1]) and l[i].get("lang") == l[i + 1].get("lang")]
    if not c:
        return False
    l, i = rng.choice(c)
    l[i:i + 2] = [dict(l[i], v=l[i]["v"] + l[i + 1]["v"])]
    return True


def b_widen_ws(doc, rng):
    c = [n for n in nodes_of(doc, is_text) if " " in n["v"]]
    if not c:
        return False
    n = rng.choice(c)
    sp = [i for i, ch in enumerate(n["v"]) if ch == " "]
    i = rng.choice(sp)
    n["v"] = n["v"][:i] + rng.choice(["  ", "\n", "\t", " \n "]) + n["v"][i + 1:]
    return True


def b_change_lang(doc, rng):
    c = nodes_of(doc, lambda n: n.get("t") == "text")
    if not c:
        return False
    for n in rng.sample(c, min(3, len(c))):
        n["lang"] = rng.choice(["en", "el", "fr"])
    return True


def b_rewrite_src(doc, rng):
    c = nodes_of(doc, lambda n: isinstance(n.get("src"), dict))
    if not c:
        return False
    for n in rng.sample(c, min(5, len(c))):
        n["src"]["line"] = rng.randrange(1, 999)
        n["src"].pop("start", None)
        n["src"].pop("end", None)
    return True


def b_space_side_invisible(doc, rng):
    """W2: move the one space at an \\index / \\label to its other side (LaTeX prints the same)."""
    c = []
    for k, l in lists_of(doc):
        if k != "inlines":
            continue
        for i in range(1, len(l) - 1):
            if not (isinstance(l[i], dict) and l[i].get("t") in ("index", "anchor")
                    and is_text(l[i - 1]) and is_text(l[i + 1])):
                continue
            a, b = l[i - 1]["v"], l[i + 1]["v"]
            if a.strip() and b.strip() and a.endswith(" ") and not a.endswith("  ") and not b.startswith(" "):
                c.append((l, i, "right"))
            elif a.strip() and b.strip() and b.startswith(" ") and not b.startswith("  ") and not a.endswith(" "):
                c.append((l, i, "left"))
    if not c:
        return False
    l, i, side = rng.choice(c)
    if side == "right":
        l[i - 1]["v"] = l[i - 1]["v"][:-1]
        l[i + 1]["v"] = " " + l[i + 1]["v"]
    else:
        l[i + 1]["v"] = l[i + 1]["v"][1:]
        l[i - 1]["v"] += " "
    return True


# widening a space to "  " / newline / tab used to be benign; review round 1 made the whitespace form
# part of the proof (canonical text carries exactly one U+0020 per whitespace run), so it is EFFECTIVE now
EFFECTIVE["widen_ws"] = b_widen_ws
BENIGN = {"split_text": b_split_text, "merge_text": b_merge_text,
          "change_lang": b_change_lang, "rewrite_src": b_rewrite_src,
          "space_side_invisible": b_space_side_invisible}


# --------------------------------------------------------------------------- base documents

SYNTH = r"""\section{Πρώτη ενότητα}\label{sec1}
Αρχική παράγραφος με \textbf{έντονο\footnote{Υποσημείωση μέσα σε έντονο.}} κείμενο και τύπο $x^2 + y$.
Δεύτερη γραμμή της παραγράφου\index{s}{όρος α} με ευρετήριο και διεύθυνση \url{http://example.org/a}.

\begin{itemize}
\item Πρώτο στοιχείο λίστας
  \begin{enumerate}
  \item Εμφωλευμένο ένα
  \item Εμφωλευμένο δύο \verb|a  b|
  \end{enumerate}
\item Δεύτερο στοιχείο\footnote{Σημείωση λίστας.}
\end{itemize}

\begin{description}
\item[όρος] ορισμός του όρου εδώ
\item[άλλος] άλλος ορισμός
\end{description}

\[ \frac{a}{b} = c \]

\begin{Verbatim}
for i in x:
    print(i)   
  y <- 2
\end{Verbatim}

Παράγραφος με παραπομπή στην ενότητα \ref{sec1} και αναφορά.

\begin{figure}
\includegraphics{one.pdf}
\caption[Σύντομη]{Πρώτη εικόνα\footnote{Σημείωση λεζάντας.}\index{s}{εικόνα}}
\label{fig1}
\end{figure}

Κείμενο μεταξύ των εικόνων.

\begin{figure}
\caption{Δεύτερη εικόνα}
\includegraphics{two.pdf}
\end{figure}

\begin{figure}
\includegraphics{three.pdf}
\end{figure}

\begin{table}
\begin{tabular}{ll}
αα & ββ \\
γγ & δδ \\
\end{tabular}
\caption{Πρώτος πίνακας}
\label{tab1}
\end{table}

\begin{table}
\caption{Δεύτερος πίνακας}
\begin{tabular}{ll}
εε & ζζ \\
\end{tabular}
\end{table}

Δύο τύποι $a+1$ $b$ και κολλητοί $c$$d=2$ στη σειρά.

Τελική παράγραφος.
"""


def synthetic_source() -> str:
    return SYNTH


def build_bases(exe, tests_dir) -> dict:
    """name -> (Result, seeds): synthetic source, the fixture chapter, a clean slice of c01."""
    from pathlib import Path

    from texcanon.pipeline import convert, convert_file
    tests_dir = Path(tests_dir)
    bases = {"synthetic": (convert(SYNTH, exe=exe), 25),
             "fixture": (convert_file(tests_dir / "fixtures" / "mini_chapter.tex", exe=exe), 25)}
    c01 = tests_dir.parents[1] / "c01.tex"
    if c01.is_file():
        lines = c01.read_bytes().decode("utf-8").lstrip("﻿").splitlines(keepends=True)
        for n in range(300, 169, -1):           # the longest prefix that is a clean document
            r = convert("".join(lines[:n]), exe=exe)
            if r.report["fidelity"]["ok"]:
                bases["c01_slice"] = (r, 8)
                break
    return bases
