r"""Fidelity proof: the canonical document prints exactly what the source prints.

The analyzer (``latex.analyze``, no Pandoc) yields every printed character with
its source span.  Here the finished document is read back, character by
character, and the two sequences must be identical — same characters, same
kind (text / math / code / url), same order — within each *segment* (the source
lines from one line marker to the next).  Whitespace is checked too: a space
that is in the source must be in the document, and the document may not split
what the source keeps together.

When a segment matches, every text run, formula and code block gets its exact
source span (``src.start`` / ``src.end``: character offsets in the source).
Index entries, labels/references and image paths are compared as ordered lists.
"""
from __future__ import annotations

import bisect
import difflib
from collections import defaultdict
from dataclasses import dataclass

from .latex import TOKEN_RE, SourceInfo
from .preprocess import Prepared

MAX_REPORTED = 200


@dataclass
class DChar:
    ch: str
    line: int
    kind: str
    ws: bool
    node: dict


class _Reader:
    """Walk the canonical document in source order and list its printed characters."""

    def __init__(self):
        self.out: list[DChar] = []
        self.ws = True
        self.indexes: list[tuple[str, str]] = []
        self.refs: list[tuple[str, str]] = []
        self.images: list[str] = []

    def chars(self, s: str, line: int, kind: str, node: dict) -> None:
        for ch in s:
            if ch in " \t\r\n":
                if kind == "text":
                    self.ws = True
                continue
            self.out.append(DChar(ch, line, kind, self.ws, node))
            self.ws = False

    def blocks(self, blocks: list) -> None:
        for b in blocks:
            self.ws = True
            self.block(b)
            self.ws = True

    def block(self, b: dict) -> None:
        t = b["type"]
        if t in ("para", "marks"):
            self.inlines(b["content"])
        elif t == "heading":
            self.inlines(b["content"])
        elif t == "list":
            for item in b["items"]:
                self.blocks(item)
        elif t == "container":
            self.inlines(b["title"])
            self.blocks(b["blocks"])
        elif t in ("group", "quote"):
            self.blocks(b["blocks"])
        elif t == "deflist":
            for item in b["items"]:
                self.inlines(item["term"])
                for d in item["defs"]:
                    self.blocks(d)
        elif t == "figure":
            # the caption goes where \caption stands among the figure's lines
            cap_lines = [n["src"]["line"] for key in ("short_caption", "caption")
                         for n in (b.get(key) or ()) if n.get("t") == "text"]
            body = b["blocks"]
            split = len(body)
            if cap_lines:
                split = next((k for k, blk in enumerate(body) if blk["src"]["line"] >= min(cap_lines)),
                             len(body))
            self.blocks(body[:split])
            self.captions(b)
            self.blocks(body[split:])
        elif t == "table":
            self.captions(b)
            for row in b["rows"]:
                for cell in row["cells"]:
                    self.blocks(cell["blocks"])
        elif t == "code":
            self.chars(b["text"], b["src"]["line"], "code", b)

    def captions(self, b: dict) -> None:
        for key in ("short_caption", "caption"):
            if b.get(key):
                self.ws = True
                self.inlines(b[key])

    def inlines(self, inl: list) -> None:
        for n in inl:
            t = n["t"]
            if t == "text":
                self.chars(n["v"], n["src"]["line"], "text", n)
            elif t == "math":
                self.chars(n["tex"], n["src"]["line"], "math", n)
            elif t == "code" and "v" in n:          # \verb: literal text
                self.chars(n["v"], n["src"]["line"], "code", n)
            elif t == "url":
                self.chars(n["v"], n["src"]["line"], "url", n)
            elif t == "note":
                self.blocks(n["blocks"])
                self.ws = False             # the closing brace is not whitespace
            elif t == "break":
                self.ws = True
            elif t == "index":
                self.indexes.append((n["set"], n["raw"]))
            elif t == "anchor":
                self.refs.append(("label", n["id"]))
            elif t == "xref":
                self.refs.append((n["kind"], n["target"]))
            elif t == "image":
                self.images.append(n["path"])
            elif "c" in n:
                self.inlines(n["c"])


def marked_lines(prep: Prepared) -> list[int]:
    return sorted({int(m.group(1)) for m in TOKEN_RE.finditer(prep.text) if m.group(1)})


def _context(src: str, info: SourceInfo, line: int) -> str:
    if line < 1 or line > len(info.lines.starts):
        return ""
    a = info.lines.start(line)
    b = src.find("\n", a)
    text = src[a:b if b >= 0 else len(src)]
    return text if len(text) <= 160 else text[:157] + "..."


def _compare_lists(name: str, expected: list, found: list, out: list) -> None:
    if expected == found:
        return
    sm = difflib.SequenceMatcher(None, expected, found, autojunk=False)
    for op, i1, i2, j1, j2 in sm.get_opcodes():
        if op != "equal":
            out.append({"list": name, "expected": [list(x) if isinstance(x, tuple) else x for x in expected[i1:i2]],
                        "found": [list(x) if isinstance(x, tuple) else x for x in found[j1:j2]]})


def check(info: SourceInfo, prep: Prepared, doc: dict) -> dict:
    marked = marked_lines(prep)

    def seg(line: int) -> int:
        k = bisect.bisect_right(marked, line) - 1
        return marked[k] if k >= 0 else 0

    reader = _Reader()
    reader.blocks(doc["blocks"])

    expected: dict[int, list] = defaultdict(list)
    for c in info.stream:
        expected[seg(info.lines.line(c.start))].append(c)
    found: dict[int, list] = defaultdict(list)
    for d in reader.out:
        found[seg(d.line)].append(d)

    mismatches: list[dict] = []
    whitespace: list[dict] = []
    spans: dict[int, list] = defaultdict(list)          # id(node) -> [node, start, end]
    for s in sorted(set(expected) | set(found)):
        e, f = expected.get(s, []), found.get(s, [])
        ek = [(c.ch, c.kind) for c in e]
        fk = [(d.ch, d.kind) for d in f]
        if ek != fk:
            sm = difflib.SequenceMatcher(None, ek, fk, autojunk=False)
            for op, i1, i2, j1, j2 in sm.get_opcodes():
                if op == "equal":
                    continue
                line = info.lines.line(e[i1].start) if i1 < len(e) else (f[j1].line if j1 < len(f) else s)
                mismatches.append({
                    "line": line, "segment": s, "op": op,
                    "expected": "".join(c.ch for c in e[i1:i2]),
                    "found": "".join(d.ch for d in f[j1:j2]),
                    "kinds": sorted({c.kind for c in e[i1:i2]} | {d.kind for d in f[j1:j2]}),
                    "context": _context(info.text, info, line)})
            continue
        for c, d in zip(e, f):
            if c.kind == "text":
                if c.ws and not d.ws:
                    whitespace.append({"code": "WHITESPACE_LOST", "line": info.lines.line(c.start),
                                       "at": c.ch, "context": _context(info.text, info, info.lines.line(c.start))})
                elif d.ws and not c.brk:
                    whitespace.append({"code": "WHITESPACE_ADDED", "line": info.lines.line(c.start),
                                       "at": c.ch, "context": _context(info.text, info, info.lines.line(c.start))})
            rec = spans.get(id(d.node))
            if rec is None:
                spans[id(d.node)] = [d.node, c.start, c.end]
            else:
                rec[1] = min(rec[1], c.start)
                rec[2] = max(rec[2], c.end)

    for node, a, b in spans.values():
        node["src"]["start"] = a
        node["src"]["end"] = b
        node["src"]["line"] = info.lines.line(a)     # exact now, not the marker's estimate

    sequences: list[dict] = []
    _compare_lists("index", [(x.set, x.raw) for x in info.indexes], reader.indexes, sequences)
    _compare_lists("refs", [(r.kind, r.key) for r in info.refs], reader.refs, sequences)
    _compare_lists("images", [g.path for g in info.graphics], reader.images, sequences)

    ok = not mismatches and not whitespace and not sequences
    return {"ok": ok, "chars": len(info.stream), "doc_chars": len(reader.out),
            "segments": len(set(expected) | set(found)),
            "mismatch_count": len(mismatches), "whitespace_count": len(whitespace),
            "mismatches": mismatches[:MAX_REPORTED], "whitespace": whitespace[:MAX_REPORTED],
            "sequences": sequences[:MAX_REPORTED]}
