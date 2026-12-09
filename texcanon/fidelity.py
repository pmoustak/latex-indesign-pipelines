r"""Fidelity proof: the canonical document prints exactly what the source prints.

The analyzer (``latex.analyze``, no Pandoc) yields every printed character with its source
span.  Here the finished document is read back in reading order into ONE flat sequence of
tokens (printed characters plus zero-width markers for index entries, labels, references,
images, links, headings, lists, tables and the two ends of every footnote), and that sequence
must be EQUAL to the source's: same characters, same kind (text / math / code / url, math with
its mode), same markers, same ORDER.  There are no segments and no line numbers in the verdict.

``ok`` is true if and only if all of these hold (each an equality or an exact predicate;
diagnosis and localisation never influence it):

  O1  main sequence: doc tokens (captions removed) == source tokens (captions removed);
  O2  whitespace: strict on every aligned pair (see ``_ws_problems``), main and captions; a
      block start of the document must sit on a source boundary of its kind, and a source item,
      cell, row, note start or blank line must be a block start of the document
      (``_bits_problem``); text carries exactly one U+0020 per whitespace run and none at the
      edge of a block (WHITESPACE_FORM); blanks inside a formula are compared, blanks inside
      a URL are an error;
  O3  captions: groups equal pairwise (count, text, whitespace, short/long split), each inside
      its own float;
  O4  code: code blocks and ``\verb`` texts (and the ``\verb*`` flag) equal the source exactly;
  O5  nodes: no raw node, no horizontal rule, no empty block, no unknown node type or key, index
      fields equal to what ``raw`` says (RAW_NODE, EMPTY_BLOCK, INVALID_DOC, INDEX_FIELDS).

Named exceptions (complete list; anything else that moves or differs fails):

  E1  float captions.  Pandoc lifts ``\caption`` out of the figure/table into a field, so its
      position inside the float is not representable.  Captions are removed from the main
      sequence on both sides and compared as groups, paired in order; the source caption must
      lie inside its own float's token range.  E1a: the float's ``\label`` is emitted by the
      builder next to the float, so the range is widened over directly adjacent label markers
      (and only over those, never over text or images).
  E1b the ``\label`` that directly follows a figure's ``\caption`` is the figure's id: Pandoc
      lifts it and the builder writes it after the figure body, so on the source side it is
      read at the end of the figure.  Any other label stays where it is written.
  E1c a heading's \label (decision 8/12/2026): the \label after \chapter, \section, \subsection
      or \subsubsection with only blanks, comments and ONE line end between (no blank line, no
      text, no \index or other command) is the heading's id; preprocess keeps line markers out
      of the gap, Pandoc makes it the id, the builder writes it inside the heading, and the
      analyzer reads it there.  Any other \label stays where it is written.
  W1  block-start whitespace: the first printed token of a block is exempt from whitespace
      equality, only when the source has a structural boundary of that kind there
      (otherwise BLOCK_SPLIT / BLOCK_MERGED).

Markers (W2, a rule, not an exception: it is what LaTeX prints).  A marker that PRINTS (\ref,
\includegraphics, the footnote mark) is compared like a character: whitespace before it is
strict and it is the block's first token when it opens one.  \index, \label and \href print
nothing; LaTeX keeps one space across \index/\label (\@bsphack/\@esphack) and drops the one
after them at the start of a paragraph, so the whitespace runs on to the next printed token;
their block starts are compared (a marker moved over a paragraph, item, cell or heading
boundary fails), and so is whether they stand in a figure (MARKER_FLOAT).  A \label on the
line of a heading is the heading's id (Pandoc; the builder writes it inside the heading).

Known residuals (documented, not silent): a paragraph split/merge between two source
boundaries of the same kind (e.g. text sliding across a blank line to the other side of another
one); a float with no text, no image and no label has no observable position; format
attributes that print nothing (``lang``, table alignment/head, code env/options, list start).

When the sequences are equal every text run, formula and code block gets its exact source
span (``src.start`` / ``src.end``: character offsets in the source).
"""
from __future__ import annotations

import bisect
import difflib
import hashlib
import json
import unicodedata
from collections import Counter

from .indexterm import parse_index
from .latex import (HB_BRK, HB_CELL, HB_ENV, HB_ITEM, HB_NOTE, HB_PAR, HB_ROW, TOKEN_RE, MarkState,
                    PChar, SourceInfo, list_payload, verbatim_text)
from .preprocess import Prepared

MAX_REPORTED = 200
DIFFLIB_LIMIT = 250_000          # |a| * |b| above this: patience diff instead of difflib
GRAM = 12                        # anchor length of the patience diff / minimum length of a "move"
SHOW = 400                       # longest expected/found text kept in a report entry


class _Tok:
    """One token of the document sequence: a printed character or a zero-width marker."""
    __slots__ = ("key", "line", "kind", "ws", "bits", "node", "mk", "fig")

    def __init__(self, key, line, kind, ws, bits, node, mk, fig=False):
        self.key = key
        self.line = line
        self.kind = kind
        self.ws = ws
        self.bits = bits            # D_* structural starts between the previous character and this one
        self.node = node
        self.mk = mk
        self.fig = fig              # read inside a figure (markers)

    @property
    def bs(self) -> bool:
        return bool(self.bits)


# structural starts seen by the reader (the document side of the source's HB_* bits)
D_P = 1          # a block (paragraph, heading, list, cell, title, caption part, note ...) starts
D_ITEM = 2       # a list item / description term starts
D_CELL = 4       # a table cell that is not the first of its row starts
D_ROW = 8        # the first cell of a row after the first starts
D_NOTE = 16      # the text of a footnote starts
D_BRK = 32       # a line break
D_FREE = 64      # the body of a description item: the source has no boundary token there

# Content markers (W2).  A PRINTING marker puts something on the page (a number, a picture, the
# footnote mark): like a printed character, the whitespace and the block starts before it are
# its own and are compared strictly.  An INVISIBLE marker prints nothing: LaTeX keeps one space
# across \index / \label (\@bsphack, \@esphack), so the whitespace runs on to the next printed
# token; only its block starts (and its figure) are compared.  Structural markers (heading, list,
# table, end of note) carry neither.
PRINTING = frozenset({"@ref", "@image", "@note["})
INVISIBLE = frozenset({"@index", "@label", "@link"})


def _prints(key) -> bool:
    """A printing marker; the start of an unnumbered note (\\footnotetext, round 3 DIFF-1) prints
    no mark in the text, so it is invisible."""
    return key[0] in PRINTING and not (key[0] == "@note[" and key[1] == "unnumbered")

# Keys a node may carry (the canonical schema, ``additionalProperties: false``).  An unknown key,
# an unknown node type, anything the reader does not read: the document is invalid, never "skipped".
_SRC = {"src"}
BLOCK_KEYS = {
    "para": {"type", "src", "content"}, "marks": {"type", "src", "content"},
    "heading": {"type", "level", "command", "src", "content"},
    "list": {"type", "ordered", "start", "options", "src", "items"},
    "container": {"type", "env", "element", "src", "title", "blocks"},
    "group": {"type", "env", "src", "blocks"}, "quote": {"type", "env", "src", "blocks"},
    "deflist": {"type", "options", "src", "items"},
    "figure": {"type", "src", "blocks", "short_caption", "caption"},
    "table": {"type", "src", "short_caption", "caption", "columns", "rows"},
    "code": {"type", "env", "options", "src", "text"},
    "rule": {"type", "src"}, "raw": {"type", "src", "pandoc", "tex"},
}
TAGS = {"emph", "strong", "smallcaps", "u", "sup", "sub", "strike", "code"}
INLINE_KEYS = {
    "text": {"t", "v", "lang", "src"}, "verb": {"t", "v", "visible_space", "src"},
    "tag": {"t", "c"}, "link": {"t", "url", "c"}, "math": {"t", "mode", "tex", "src"},
    "url": {"t", "v", "src"}, "note": {"t", "src", "blocks", "numbered"}, "image": {"t", "path", "options", "src"},
    "index": {"t", "set", "raw", "src", "levels", "range", "encap", "see", "see_kind"},
    "anchor": {"t", "id", "src"}, "xref": {"t", "kind", "target", "src"}, "break": {"t"},
    "raw": {"t", "tex", "pandoc", "src"},
}
ROW_KEYS = {"src", "head", "cells"}
CELL_KEYS = {"align", "rowspan", "colspan", "blocks"}
DEFITEM_KEYS = {"term", "defs"}


def _only(n: dict, allowed: set, what: str) -> None:
    extra = set(n) - allowed
    if extra:
        raise ValueError(f"{what}: unknown key {sorted(extra)[0]!r}")


class _Reader:
    """Walk the canonical document in reading order and list its tokens.

    Tolerant by design: ``check`` may run before schema validation, so a wrongly shaped node
    raises here and ``check`` turns that into ``ok=False`` with an INVALID_DOC entry.  Nothing is
    skipped silently: unknown node types and unknown keys raise."""

    def __init__(self):
        self.main: list[_Tok] = []
        self.out = self.main
        self.caps: list[list[_Tok]] = []
        self.cap_split: list[int] = []                   # tokens of the short caption, per group
        self.floats: list[tuple[int, int, int]] = []     # (caption group, main lo, main hi)
        self.block_codes: list[str] = []
        self.verbs: list[tuple[str, bool]] = []
        self.problems: list[dict] = []
        self.ws = True          # whitespace precedes the next printed character
        self.bits = D_P         # structural starts since the last printed character
        self.wsn = 0            # whitespace characters of the current run (text)
        self.lead = True        # nothing printed since the block started (invisible markers aside)
        self.fig = 0            # depth of figures around the reading position
        self.table_shapes: list[list[list[bool]]] = []     # per table: rows of "cell prints"
        self.list_items: list[int] = []                    # per list / deflist: item count

    # -- state
    def problem(self, code: str, line: int, msg: str) -> None:
        self.problems.append({"code": code, "line": line, "msg": msg})

    def start(self, extra: int = 0, par: bool = True) -> None:
        """A structural start.  The whitespace run that ends here is trailing (not allowed)."""
        if self.wsn:
            self.problem("WHITESPACE_FORM", self.line, "κενό στο τέλος μπλοκ")
        self.wsn = 0
        self.ws = True
        self.lead = True
        self.bits |= extra | (D_P if par else 0)

    line = 0

    def chars(self, s: str, line: int, kind: str, node: dict, mode: str = "") -> None:
        if not isinstance(s, str):
            raise TypeError(f"text expected, got {type(s).__name__}")
        self.line = line
        out = self.out
        if kind == "math" and s != s.strip(" \t\r\n"):
            self.problem("WHITESPACE_FORM", line, "κενό στην άκρη τύπου")
        first, w = True, False
        for ch in s:
            if ch not in " \t\r\n" and unicodedata.category(ch) == "Cc":
                # Α8: no control character is printed text (pdfLaTeX reads ^^L as \par)
                self.problem("CONTROL_CHAR", line, f"χαρακτήρας ελέγχου U+{ord(ch):04X}")
            if ch in " \t\r\n":
                if kind == "text":
                    if ch != " ":
                        self.problem("WHITESPACE_FORM", line, f"κενός χαρακτήρας {ch!r} στο κείμενο")
                    self.wsn += 1
                    if self.wsn == 2:
                        self.problem("WHITESPACE_FORM", line, "διπλό κενό")
                    elif self.lead and self.bits:
                        self.problem("WHITESPACE_FORM", line, "κενό στην αρχή μπλοκ")
                    self.ws = True
                elif kind == "math":
                    w = w or not first
                elif kind == "url":
                    self.problem("URL_WHITESPACE", line, "κενό μέσα σε διεύθυνση")
                continue
            if kind == "math":
                key = (ch, kind, mode)
                ws = self.ws if first else w
                first, w = False, False
            else:
                key = (ch, kind)
                ws = self.ws
            out.append(_Tok(key, line, kind, ws, self.bits, node, False))
            self.ws = False
            self.bits = 0
            self.wsn = 0
            self.lead = False

    def marker(self, kind: str, payload: str, line: int, node) -> None:
        self.out.append(_Tok((kind, payload), line, "marker", self.ws, self.bits, node, True, self.fig > 0))
        if _prints((kind, payload)):
            # it prints (a number, a picture, the note mark): the whitespace run and the block
            # starts before it are its own, as for a character (W2)
            self.ws = False
            self.bits = 0
            self.wsn = 0
            self.lead = False

    def blocks(self, blocks: list, first: int = 0, par: bool = True) -> None:
        if not isinstance(blocks, list):
            raise TypeError("blocks expected")
        for k, b in enumerate(blocks):
            self.start(first if k == 0 else 0, par if k == 0 else True)
            self.block(b)
            self.start()

    def block(self, b: dict) -> None:
        t = b["type"]
        if t not in BLOCK_KEYS:
            raise ValueError(f"unknown block type {t!r}")
        _only(b, BLOCK_KEYS[t], t)
        line = (b.get("src") or {}).get("line", 0)
        self.line = line
        if t in ("para", "marks", "heading"):
            if not b["content"] or all(isinstance(n, dict) and n.get("t") == "text"
                                       and not str(n.get("v", "")).strip() for n in b["content"]):
                # round 3, KB-1: a block that holds only empty text prints nothing too
                self.problem("EMPTY_BLOCK", line, f"κενό μπλοκ {t}")
            if t == "heading":
                self.marker("@heading", str(b["level"]), line, b)
            self.inlines(b["content"])
        elif t == "list":
            kind = "ordered" if b["ordered"] is True else "bullet"
            self.marker("@list", list_payload(kind, b.get("options")), line, b)
            self.list_items.append(len(b["items"]))         # round 3, ORDER-4
            for item in b["items"]:
                self.start(D_ITEM)
                self.blocks(item)
            self.marker("@list/", kind, line, b)
        elif t == "container":
            self.start()
            self.inlines(b["title"])
            self.blocks(b["blocks"])
        elif t in ("group", "quote"):
            self.blocks(b["blocks"])
        elif t == "deflist":
            self.marker("@list", list_payload("def", b.get("options")), line, b)
            self.list_items.append(len(b["items"]))         # round 3, ORDER-4
            for item in b["items"]:
                _only(item, DEFITEM_KEYS, "deflist item")
                self.start(D_ITEM)
                self.inlines(item["term"])
                for d in item["defs"]:
                    self.blocks(d, D_FREE, par=False)
            self.marker("@list/", "def", line, b)
        elif t == "figure":
            lo = len(self.out)
            self.fig += 1
            try:
                self.blocks(b["blocks"])
                self.captions(b, lo)
            finally:
                self.fig -= 1
        elif t == "table":
            lo = len(self.out)
            self.marker("@table", "", line, b)
            shape: list[list[bool]] = []
            self.table_shapes.append(shape)                 # round 3, KB-6 / ORDER-3
            for r, row in enumerate(b["rows"]):
                _only(row, ROW_KEYS, "table row")
                self.bits &= ~(D_CELL | D_ROW)      # empty cells at the end of a row start nothing
                shape.append([])
                for c, cell in enumerate(row["cells"]):
                    _only(cell, CELL_KEYS, "table cell")
                    self.start(D_ROW if c == 0 and r > 0 else D_CELL if c > 0 else 0)
                    before = len(self.out)
                    self.blocks(cell["blocks"])
                    shape[-1].append(any(not d.mk for d in self.out[before:]))
            self.marker("@table/", "", line, b)
            self.captions(b, lo)
        elif t == "code":
            text = b["text"]
            self.block_codes.append(text)
            self.marker("@code", "", line, b)       # Α6: its place, even when it holds only blanks
            self.chars(text, line, "code", b)
        elif t == "rule":
            self.problem("RAW_NODE", line, "οριζόντια γραμμή που δεν υπάρχει στην πηγή")
        else:                                   # raw
            self.problem("RAW_NODE", line, f"ακατέργαστο μπλοκ: {str(b.get('pandoc') or b.get('tex'))[:60]}")

    def captions(self, b: dict, lo: int) -> None:
        """E1: the caption (short, then long) is a group of its own, never part of the main sequence."""
        short, long_ = b.get("short_caption"), b.get("caption")
        if not short and not long_:
            return
        hi = len(self.out)
        saved, group = self.out, []
        self.out = group
        self.bits = 0                       # starts that led nowhere in the body are not the caption's
        split = 0
        try:
            for k, part in enumerate((short, long_)):
                if part:
                    self.start()
                    self.inlines(part)
                if k == 0:
                    split = len(group)
            self.start()
        finally:
            self.out = saved
        if saved is self.main:
            self.floats.append((len(self.caps), lo, hi))
        self.caps.append(group)
        self.cap_split.append(split)
        self.bits = 0

    def inlines(self, inl: list) -> None:
        if not isinstance(inl, list):
            raise TypeError("inlines expected")
        for n in inl:
            t = n["t"]
            line = (n.get("src") or {}).get("line", 0)
            self.line = line
            if t == "text":
                _only(n, INLINE_KEYS["text"], "text")
                self.chars(n["v"], line, "text", n)
            elif t == "math":
                _only(n, INLINE_KEYS["math"], "math")
                self.marker("@math[", n["mode"], line, n)       # Α3: the ends of the formula
                self.chars(n["tex"], line, "math", n, n["mode"])
                self.marker("@math]", n["mode"], line, n)
            elif t == "code" and "v" in n:          # \verb: literal text
                _only(n, INLINE_KEYS["verb"], "verb")
                self.verbs.append((n["v"], n.get("visible_space") is True))
                self.marker("@verb", "", line, n)   # Α6: its place, even when it holds only blanks
                self.chars(n["v"], line, "code", n)
                if n["v"]:
                    self.wsn = 0                    # Β2: it prints between two spaces (an empty one does not)
            elif t == "url":
                _only(n, INLINE_KEYS["url"], "url")
                self.chars(n["v"], line, "url", n)
            elif t == "note":
                _only(n, INLINE_KEYS["note"], "note")
                # a space before the note mark is printed, it ends here; an unnumbered note
                # (\footnotetext, numbered=false) has no mark in the text
                self.marker("@note[", "unnumbered" if n.get("numbered") is False else "", line, n)
                self.blocks(n["blocks"], D_NOTE)
                self.marker("@note]", "", line, n)
                self.ws = False                     # the closing brace is not a block start
                self.bits = 0
                self.wsn = 0
                self.lead = False
            elif t == "break":
                _only(n, INLINE_KEYS["break"], "break")
                self.start(D_BRK, par=False)
            elif t == "index":
                _only(n, INLINE_KEYS["index"], "index")
                self.marker("@index", json.dumps([n["set"], n["raw"]], ensure_ascii=False), line, n)
                self.index_fields(n, line)
            elif t == "anchor":
                _only(n, INLINE_KEYS["anchor"], "anchor")
                self.marker("@label", f"label|{n['id']}", line, n)
            elif t == "xref":
                _only(n, INLINE_KEYS["xref"], "xref")
                self.marker("@ref", f"{n['kind']}|{n['target']}", line, n)
            elif t == "image":
                _only(n, INLINE_KEYS["image"], "image")
                self.marker("@image", json.dumps([n["path"], n["options"]], ensure_ascii=False), line, n)
            elif t == "link":
                _only(n, INLINE_KEYS["link"], "link")
                self.marker("@link", n["url"], line, n)
                self.inlines(n["c"])
                self.marker("@link/", "", line, n)         # Α5: where the link text ends
            elif t in TAGS:
                _only(n, INLINE_KEYS["tag"], t)
                self.inlines(n["c"])
            elif t == "raw":
                self.problem("RAW_NODE", line, f"ακατέργαστο LaTeX: {str(n.get('tex') or n.get('pandoc'))[:60]}")
            else:
                raise ValueError(f"unknown inline type {t!r}")

    def index_fields(self, n: dict, line: int) -> None:
        """levels / sort / encap / see / range are derived from ``raw``: they must say what it says."""
        try:
            term = parse_index(n["raw"])
            exp: dict = {"levels": [{"text": lv.text, "sort": lv.sort} for lv in term.levels]}
            for key in ("range", "encap", "see", "see_kind"):
                val = getattr(term, key)
                if val is not None:
                    exp[key] = val
        except ValueError as e:
            # R5: an entry that does not parse has no fields to prove; it fails, whatever the
            # node carries (it used to be compared with {} and pass when the node had none)
            self.problem("INDEX_FIELDS", line, f"λήμμα που δεν αναλύεται: {e}")
            return
        got = {k: n[k] for k in ("levels", "range", "encap", "see", "see_kind") if k in n}
        if got != exp:
            self.problem("INDEX_FIELDS", line, f"πεδία λήμματος {got} αντί για {exp}")


def marked_lines(prep: Prepared) -> list[int]:
    return sorted({int(m.group(1)) for m in TOKEN_RE.finditer(prep.text) if m.group(1)})


def _context(src: str, info: SourceInfo, line: int) -> str:
    if line < 1 or line > len(info.lines.starts):
        return ""
    a = info.lines.start(line)
    b = src.find("\n", a)
    text = src[a:b if b >= 0 else len(src)]
    return text if len(text) <= 160 else text[:157] + "..."


# ---------------------------------------------------------------------------- source sequence

def _source_tokens(info: SourceInfo) -> list[tuple]:
    """(start, key, PChar | MarkState | None) for every printed character and marker, in source
    order.  Content markers carry their MarkState (W2), structural markers None."""
    markers: list[tuple] = []
    for x in info.indexes:
        markers.append((x.start, ("@index", json.dumps([x.set, x.raw], ensure_ascii=False)), x.at))
    for r in info.refs:
        if r.kind == "label":
            at, state = r.start, r.at
            end = (info.table_tab_ends.get(r.float_begin, info.float_ends.get(r.float_begin, -1))
                   if r.float_begin >= 0 else -1)
            if end >= 0:
                # E1b: a \label standing directly in a figure is the figure's id; Pandoc lifts it
                # and the builder writes it after the figure body, wherever it stands in the source
                # (in a block of its own there, or not: a block MAY start, as at \end{figure}).
                # Β1: the same for a table, where the label is written right after the table
                at, state = end, MarkState(False, HB_ENV, r.at.fig if r.at else True)
            markers.append((at, ("@label", f"label|{r.key}"), state))
        else:
            markers.append((r.start, ("@ref", f"{r.kind}|{r.key}"), r.at))
    for g in info.graphics:
        markers.append((g.start, ("@image", json.dumps([g.path, g.options], ensure_ascii=False)), g.at))
    for off, kind, payload in info.marks:
        markers.append((off, (kind, payload), info.mark_state.get((off, kind))))
    # stable; the end of a formula is recorded just after its closing delimiter, where a \label
    # or \index may start too: the formula ends first
    markers.sort(key=lambda t: (t[0], t[1][0] != "@math]"))
    stream = info.stream
    out: list[tuple] = []
    mi, nm = 0, len(markers)
    for c in stream:
        while mi < nm and markers[mi][0] <= c.start:
            out.append(markers[mi])
            mi += 1
        out.append((c.start, (c.ch, c.kind, c.mode) if c.mode else (c.ch, c.kind), c))
    out.extend(markers[mi:])
    return out


def _split_captions(info: SourceInfo, toks: list[tuple]) -> tuple[list[tuple], list[list[tuple]]]:
    caps: list[list[tuple]] = [[] for _ in info.caption_args]
    if not info.caption_args:
        return toks, caps
    spans = sorted((a, b, k) for k, lst in enumerate(info.caption_args) for a, b in lst)
    starts = [s[0] for s in spans]
    main: list[tuple] = []
    for t in toks:
        i = bisect.bisect_right(starts, t[0]) - 1
        if i >= 0 and t[0] < spans[i][1]:
            caps[spans[i][2]].append(t)
        else:
            main.append(t)
    return main, caps


# ---------------------------------------------------------------------------- localisation

def _anchors(a, b, x0, x1, y0, y1):
    """Unique GRAM-grams present once on each side, longest increasing run, extended."""
    if x1 - x0 < GRAM or y1 - y0 < GRAM:
        return []
    ga: dict = {}
    for i in range(x0, x1 - GRAM + 1):
        h = hash(tuple(a[i:i + GRAM]))
        ga[h] = -1 if h in ga else i
    gb: dict = {}
    for j in range(y0, y1 - GRAM + 1):
        h = hash(tuple(b[j:j + GRAM]))
        gb[h] = -1 if h in gb else j
    pairs = sorted((i, gb[h]) for h, i in ga.items()
                   if i >= 0 and gb.get(h, -1) >= 0 and a[i:i + GRAM] == b[gb[h]:gb[h] + GRAM])
    if not pairs:
        return []
    tails: list[int] = []               # patience sorting on the b positions
    tail_idx: list[int] = []
    prev = [-1] * len(pairs)
    for k, (_, j) in enumerate(pairs):
        p = bisect.bisect_left(tails, j)
        if p == len(tails):
            tails.append(j)
            tail_idx.append(k)
        else:
            tails[p] = j
            tail_idx[p] = k
        prev[k] = tail_idx[p - 1] if p else -1
    chain = []
    k = tail_idx[-1]
    while k >= 0:
        chain.append(pairs[k])
        k = prev[k]
    chain.reverse()
    out = []
    ex, ey = x0, y0                     # end of the previous anchor
    for i, j in chain:
        if i < ex or j < ey:
            continue
        lo = 0
        while i - lo > ex and j - lo > ey and a[i - lo - 1] == b[j - lo - 1]:
            lo += 1
        hi = GRAM
        while i + hi < x1 and j + hi < y1 and a[i + hi] == b[j + hi]:
            hi += 1
        out.append((i - lo, j - lo, lo + hi))
        ex, ey = i + hi, j + hi
    return out


def _coalesce(ops: list[tuple]) -> list[tuple]:
    """Merge differences separated by a short 'equal' run (< GRAM tokens): between two texts that
    merely differ (a moved paragraph against its neighbour) difflib finds chance matches, and
    the report would be a spray of fragments."""
    out: list[tuple] = []
    last = len(ops) - 1
    for k, op in enumerate(ops):
        if (op[0] == "equal" and 0 < k < last and op[2] - op[1] < GRAM and out and out[-1][0] != "equal"):
            out.append(("equal-noise",) + op[1:])
            continue
        if out and out[-1][0] == "equal-noise" and op[0] != "equal":
            noise = out.pop()
            prev = out.pop()
            op = ("replace", prev[1], op[2], prev[3], op[4])
            out.append(op)
            continue
        if op[0] != "equal" and out and out[-1][0] != "equal" and out[-1][0] != "equal-noise":
            prev = out.pop()
            op = ("replace", prev[1], op[2], prev[3], op[4])
        out.append(op)
    res = []
    for op in out:
        if op[0] == "equal-noise":
            op = ("equal",) + op[1:]
        elif op[0] != "equal":
            tag = "replace" if op[2] > op[1] and op[4] > op[3] else ("delete" if op[2] > op[1] else "insert")
            op = (tag,) + op[1:]
        res.append(op)
    return res


def localise(a: list, b: list) -> list[tuple]:
    """Opcodes (tag, i1, i2, j1, j2) turning ``a`` into ``b``, 'equal' ranges included.

    Diagnosis only: nothing here decides ``ok``.  Common prefix and suffix are trimmed;
    small windows go to difflib, large ones to an iterative patience diff (plain difflib on
    a whole chapter takes half a minute)."""
    out: list[tuple] = []
    stack = [(0, len(a), 0, len(b), False)]
    while stack:
        x0, x1, y0, y1, deep = stack.pop()
        p = 0
        while x0 + p < x1 and y0 + p < y1 and a[x0 + p] == b[y0 + p]:
            p += 1
        if p:
            out.append(("equal", x0, x0 + p, y0, y0 + p))
            x0 += p
            y0 += p
        s = 0
        while x1 - s > x0 and y1 - s > y0 and a[x1 - 1 - s] == b[y1 - 1 - s]:
            s += 1
        if s:
            out.append(("equal", x1 - s, x1, y1 - s, y1))
            x1 -= s
            y1 -= s
        if x0 == x1 and y0 == y1:
            continue
        if x0 == x1:
            out.append(("insert", x0, x0, y0, y1))
        elif y0 == y1:
            out.append(("delete", x0, x1, y0, y0))
        elif (x1 - x0) * (y1 - y0) <= DIFFLIB_LIMIT:
            sm = difflib.SequenceMatcher(None, a[x0:x1], b[y0:y1], autojunk=False)
            wops = [(tag, x0 + i1, x0 + i2, y0 + j1, y0 + j2) for tag, i1, i2, j1, j2 in sm.get_opcodes()]
            out.extend(_coalesce(wops) if deep else wops)
        else:
            anchors = _anchors(a, b, x0, x1, y0, y1)
            if not anchors:
                out.append(("replace", x0, x1, y0, y1))
                continue
            px, py = x0, y0
            for i, j, n in anchors:
                stack.append((px, i, py, j, True))
                out.append(("equal", i, i + n, j, j + n))
                px, py = i + n, j + n
            stack.append((px, x1, py, y1, True))
    out.sort(key=lambda o: (o[1], o[3], o[2]))
    return out


def _render(keys) -> str:
    parts = []
    for k in keys:
        if k[0][:1] == "@":
            name, payload = k[0][1:], k[1]
            if name == "index":
                payload = "|".join(json.loads(payload))
            elif name == "image":
                path, opts = json.loads(payload)
                payload = path if opts is None else f"{path}[{opts}]"
            elif name == "label":
                payload = payload.split("|", 1)[1]
            parts.append(f"⟦{name}:{payload}⟧" if payload else f"⟦{name}⟧")
        else:
            parts.append(k[0])
    s = "".join(parts)
    return s if len(s) <= SHOW else s[:SHOW - 1] + "…"


def _kinds(keys) -> set:
    return {"marker" if k[0][:1] == "@" else k[1] for k in keys}


# ---------------------------------------------------------------------------- checks

def _bits_problem(sb: int, db: int) -> str | None:
    """Structural starts: the document's block starts (``db``, D_* bits) against the source's
    boundaries before the same character (``sb``, HB_* bits).

    Forward: every block start of the document needs a source boundary of its kind (a space or a
    brace is not one).  Reverse: a source item, cell, row, note start or blank line needs the
    document to start something there.  a line break may vanish at the end of a paragraph."""
    if db:
        if db & D_ITEM and not sb & HB_ITEM:
            return "BLOCK_SPLIT"
        if db & D_CELL and not sb & HB_CELL:
            return "BLOCK_SPLIT"
        if db & D_ROW and not sb & HB_ROW:
            return "BLOCK_SPLIT"
        if db & D_NOTE and not sb & HB_NOTE:
            return "BLOCK_SPLIT"
        if db & D_BRK and not sb & (HB_BRK | HB_PAR):
            return "BLOCK_SPLIT"
        if db & D_P and not sb:
            return "BLOCK_SPLIT"
    if sb & HB_ITEM and not db & D_ITEM:
        return "BLOCK_MERGED"
    if sb & HB_CELL and not db & D_CELL:
        return "BLOCK_MERGED"
    if sb & HB_ROW and not db & D_ROW:
        return "BLOCK_MERGED"
    if sb & HB_NOTE and not db & D_NOTE:
        return "BLOCK_MERGED"
    if sb & HB_PAR and not db:
        return "BLOCK_MERGED"
    if sb & HB_BRK and not db & D_BRK and not sb & ~HB_BRK & 0xFFFF:
        return "BLOCK_MERGED"
    return None


def _ws_problems(info: SourceInfo, E: list[tuple], R: list[_Tok], base: dict | None = None) -> list[dict]:
    """Strict whitespace on aligned pairs.  Where the document starts a block (W1) the whitespace
    is not compared, but the block start itself must match a source boundary (``_bits_problem``).

    Markers (W2): a printing marker is compared like a character; an invisible one only for its
    block starts; both must stand in a figure on both sides or on neither (MARKER_FLOAT)."""
    out: list[dict] = []
    for (start, key, c), d in zip(E, R):
        if c is None and key[0] not in PRINTING and key[0] not in INVISIBLE:
            continue                            # structural marker: carries no state
        code = None
        if c is None or (d.mk and not isinstance(c, MarkState)):
            # R2: a content marker the analyzer recorded no state for: nothing can be compared
            # about it, so it fails instead of being skipped
            code = "MARKER_STATE"
        elif d.mk and c.fig != d.fig:
            code = "MARKER_FLOAT"
        elif c.hb or d.bits:
            code = _bits_problem(c.hb, d.bits)
        if code is None:
            if d.bits or (d.mk and not _prints(key)):
                continue
            if c.ws and not d.ws:
                code = "WHITESPACE_LOST"
            elif d.ws and not c.ws:
                code = "WHITESPACE_ADDED"
            else:
                continue
        line = info.lines.line(start)
        at = c.ch if isinstance(c, PChar) else _render([key])
        rec = {"code": code, "line": line, "at": at, "context": _context(info.text, info, line)}
        if base:
            rec.update(base)
        out.append(rec)
    return out


def _find_moves(ek, fk, nonequal, line_of):
    """Identify content that only changed place.

    A deleted run and an inserted run with identical keys are merged into one 'moved' (the
    insert is ``used``).  Two replaced runs that are each other's text (a swap) are both
    'moved'.  Runs shorter than GRAM keys do not count, except a single marker."""
    def long_enough(keys):
        return len(keys) >= GRAM or len(keys) == 1 and keys[0][0][:1] == "@"

    ins: dict = {}
    for n, (tag, i1, i2, j1, j2) in enumerate(nonequal):
        if tag == "insert" and long_enough(fk[j1:j2]):
            ins.setdefault(tuple(fk[j1:j2]), []).append(n)
    moved: dict[int, tuple] = {}
    used: set = set()
    for n, (tag, i1, i2, j1, j2) in enumerate(nonequal):
        if tag != "delete":
            continue
        cands = ins.get(tuple(ek[i1:i2]))
        if cands:
            m = cands.pop(0)
            used.add(m)
            moved[n] = (line_of(i1), line_of(nonequal[m][1]))
    rep: dict = {}
    for n, (tag, i1, i2, j1, j2) in enumerate(nonequal):
        if tag == "replace" and long_enough(fk[j1:j2]):
            rep.setdefault(tuple(fk[j1:j2]), []).append(n)
    for n, (tag, i1, i2, j1, j2) in enumerate(nonequal):
        if tag == "replace" and n not in moved:
            for m in rep.get(tuple(ek[i1:i2]), ()):
                if m != n and long_enough(ek[i1:i2]):
                    moved[n] = (line_of(i1), line_of(nonequal[m][1]))
                    break
    return moved, used


def _first_diff(a: str, b: str) -> int:
    n = min(len(a), len(b))
    for k in range(n):
        if a[k] != b[k]:
            return k
    return n


def _invalid(info, prep, exc) -> dict:
    return {"ok": False, "chars": len(info.stream), "doc_chars": 0, "segments": len(marked_lines(prep)),
            "mismatch_count": 0, "whitespace_count": 0, "mismatches": [], "whitespace": [],
            "sequences": [{"code": "INVALID_DOC", "msg": f"{type(exc).__name__}: {str(exc)[:200]}"}],
            "obligations": {"content": False, "order": False, "whitespace": False,
                            "captions": False, "code": False},
            "order": [], "order_count": 0, "reading_digest": None, "main_chars": 0}


def check(info: SourceInfo, prep: Prepared, doc: dict) -> dict:
    marked = marked_lines(prep)

    def seg(line: int) -> int:
        k = bisect.bisect_right(marked, line) - 1
        return marked[k] if k >= 0 else 0

    reader = _Reader()
    try:
        reader.blocks(doc["blocks"])
    except Exception as exc:                  # wrongly shaped document: a failure, never an exception
        return _invalid(info, prep, exc)
    R = reader.main

    src_all = _source_tokens(info)
    E, E_caps = _split_captions(info, src_all)
    ek = [t[1] for t in E]
    fk = [d.key for d in R]
    main_equal = ek == fk
    line_at = info.lines.line

    def line_of(i: int) -> int:
        if not E:
            return 1
        return line_at(E[min(i, len(E) - 1)][0])

    spans: dict[int, list] = {}

    def add_spans(pairs) -> None:
        for (start, _, c), d in pairs:
            if not isinstance(c, PChar):
                continue
            rec = spans.get(id(d.node))
            if rec is None:
                spans[id(d.node)] = [d.node, start, c.end]
            else:
                if start < rec[1]:
                    rec[1] = start
                if c.end > rec[2]:
                    rec[2] = c.end

    mismatches: list[dict] = []
    whitespace: list[dict] = []
    sequences: list[dict] = []
    order_items: list[dict] = []
    content_ok = True

    # ---- O1 / O2 on the main sequence
    if main_equal:
        add_spans(zip(E, R))
        whitespace += _ws_problems(info, E, R)
    else:
        ops = localise(ek, fk)
        for tag, i1, i2, j1, j2 in ops:
            if tag == "equal":
                add_spans(zip(E[i1:i2], R[j1:j2]))
        nonequal = [o for o in ops if o[0] != "equal"]
        same_multiset = Counter(ek) == Counter(fk)
        content_ok = same_multiset
        moved, used = _find_moves(ek, fk, nonequal, line_of)
        for n, (tag, i1, i2, j1, j2) in enumerate(nonequal):
            if n in used:
                continue
            line = line_of(i1 - 1 if tag == "insert" and i1 > 0 else i1)
            if n in moved:
                op = "moved"
            elif same_multiset:
                op = "order"
            else:
                op = tag
            rec = {"line": line, "segment": seg(line), "op": op,
                   "expected": _render(ek[i1:i2]), "found": _render(fk[j1:j2]),
                   "kinds": sorted(_kinds(ek[i1:i2]) | _kinds(fk[j1:j2])),
                   "context": _context(info.text, info, line),
                   "doc_line": R[min(j1, len(R) - 1)].line if R else 0}
            if n in moved:
                rec["from_line"], rec["to_line"] = moved[n]
            if op in ("moved", "order"):
                order_items.append(rec)
            mismatches.append(rec)
        if not mismatches:                    # defensive: a failure with no explanation stays a failure
            mismatches.append({"line": 1, "segment": 0, "op": "unexplained", "expected": "", "found": "",
                               "kinds": [], "context": "", "doc_line": 0})

    # ---- O3 captions (E1)
    src_groups = [(k, g) for k, g in enumerate(E_caps) if g]
    doc_groups = [(i, g) for i, g in enumerate(reader.caps) if g]
    captions_ok = True
    if len(src_groups) != len(doc_groups):
        captions_ok = False
        sequences.append({"code": "CAPTION_COUNT", "expected": len(src_groups), "found": len(doc_groups)})
    else:
        main_starts = None
        float_of = {cap: (lo, hi) for cap, lo, hi in reader.floats}
        for j, ((k, sg), (gi, dg)) in enumerate(zip(src_groups, doc_groups)):
            first = min(a for a, _ in info.caption_args[k])
            cline = line_at(first)
            sk = [t[1] for t in sg]
            dk = [d.key for d in dg]
            if sk != dk:
                captions_ok = False
                ops = localise(sk, dk)
                bad = [o for o in ops if o[0] != "equal"]
                sequences.append({"code": "CAPTION_TEXT", "index": j, "line": cline,
                                  "expected": _render(sk), "found": _render(dk),
                                  "ops": [[o[0], _render(sk[o[1]:o[2]]), _render(dk[o[3]:o[4]])]
                                          for o in bad[:5]]})
                continue
            add_spans(zip(sg, dg))
            spans_k = info.caption_args[k]
            src_split = (sum(1 for t in sg if t[0] < spans_k[1][0]) if len(spans_k) == 2 else 0)
            if src_split != reader.cap_split[gi]:
                captions_ok = False
                sequences.append({"code": "CAPTION_SPLIT", "index": j, "line": cline,
                                  "expected": src_split, "found": reader.cap_split[gi]})
            problems = _ws_problems(info, sg, dg, {"caption": j})
            if problems:
                captions_ok = False
                whitespace += problems
            if main_equal and gi in float_of:
                lo, hi = float_of[gi]
                if main_starts is None:
                    main_starts = [t[0] for t in E]
                fb, fe = info.caption_floats[k] if k < len(info.caption_floats) else (-1, -1)
                if fb >= 0:
                    # the doc float's tokens must come from the source float around \caption.
                    # (Pandoc lifts text around a tabular out of the table, so the caption can
                    # lie outside the doc float's own range; its tokens may not.)
                    s_lo = bisect.bisect_left(main_starts, fb)
                    s_hi = bisect.bisect_right(main_starts, fe) if fe >= 0 else len(main_starts)
                    good = s_lo <= lo and hi <= s_hi
                    want = f"float tokens inside {s_lo}..{s_hi}"
                else:
                    # a caption outside any figure/table environment: it must lie in the doc
                    # float's range, widened over directly adjacent labels (E1a)
                    while lo > 0 and R[lo - 1].key[0] == "@label":
                        lo -= 1
                    while hi < len(R) and R[hi].key[0] == "@label":
                        hi += 1
                    m_src = bisect.bisect_left(main_starts, first)
                    good = lo <= m_src <= hi
                    want = f"caption inside {lo}..{hi}"
                if not good:
                    captions_ok = False
                    sequences.append({"code": "CAPTION_PLACE", "index": j, "line": cline,
                                      "expected": want, "found": f"doc float tokens {float_of[gi][0]}..{float_of[gi][1]}"})

    # ---- reader findings: raw nodes, empty blocks, whitespace form, URL whitespace, index fields
    for pr in reader.problems:
        sequences.append(pr)
    node_ok = not reader.problems

    # ---- Α4: a command or environment the analyzer does not know may print anything (\S, \oe,
    # \today ...): the source sequence is not known there, so nothing is proven (fail closed)
    unknown = [(cls, name, line) for cls, name, line in info.commands if cls in ("unknown", "env:unknown")]
    for cls, name, line in unknown:
        sequences.append({"code": "UNKNOWN_COMMAND", "line": line,
                          "msg": f"\\begin{{{name}}}" if cls == "env:unknown" else f"\\{name}"})
    node_ok = node_ok and not unknown

    # ---- round 3, KB-6 / ORDER-3 / ORDER-4: structure that prints no character.  The grid of every
    # table (which cells print something; trailing empty cells of a row do not count: Pandoc pads
    # rows to the column count) and the item count of every list, in the order of their \begin.
    def trim(rows):
        out = []
        for row in rows:
            row = list(row)
            while row and not row[-1]:
                row.pop()
            out.append(row)
        return out
    src_shapes = [trim(t) for t in info.table_shapes]
    doc_shapes = [trim(t) for t in reader.table_shapes]
    if src_shapes != doc_shapes:
        node_ok = False
        if len(src_shapes) != len(doc_shapes):
            sequences.append({"code": "TABLE_SHAPE", "line": 0,
                              "msg": f"πίνακες: {len(src_shapes)} στην πηγή, {len(doc_shapes)} στο έγγραφο"})
        else:
            for k, (a, b) in enumerate(zip(src_shapes, doc_shapes)):
                if a != b:
                    line = info.tabulars[k].begin_line if k < len(info.tabulars) else 0
                    sequences.append({"code": "TABLE_SHAPE", "line": line, "index": k,
                                      "msg": f"κελιά με κείμενο ανά γραμμή: πηγή {a}, έγγραφο {b}"})
    src_items = [lst.items for lst in info.lists]
    if src_items != reader.list_items:
        node_ok = False
        if len(src_items) != len(reader.list_items):
            sequences.append({"code": "LIST_ITEMS", "line": 0,
                              "msg": f"λίστες: {len(src_items)} στην πηγή, {len(reader.list_items)} στο έγγραφο"})
        else:
            for k, (a, b) in enumerate(zip(src_items, reader.list_items)):
                if a != b:
                    sequences.append({"code": "LIST_ITEMS", "line": info.lists[k].line, "index": k,
                                      "msg": f"στοιχεία: {a} στην πηγή, {b} στο έγγραφο"})

    # ---- O4 code
    code_ok = True
    exp_codes = [verbatim_text(info, v) for v in info.verbatims]
    for idx in range(max(len(exp_codes), len(reader.block_codes))):
        e = exp_codes[idx] if idx < len(exp_codes) else None
        f = reader.block_codes[idx] if idx < len(reader.block_codes) else None
        if e != f:
            code_ok = False
            line = info.verbatims[idx].content_line if idx < len(info.verbatims) else 0
            sequences.append({"code": "CODE_TEXT", "index": idx, "line": line,
                              "offset": _first_diff(e or "", f or ""),
                              "expected": None if e is None else e[:SHOW],
                              "found": None if f is None else f[:SHOW]})
    exp_verbs = [(v.text, v.star) for v in info.verbs]
    for idx in range(max(len(exp_verbs), len(reader.verbs))):
        e = exp_verbs[idx] if idx < len(exp_verbs) else None
        f = reader.verbs[idx] if idx < len(reader.verbs) else None
        if e != f:
            code_ok = False
            same_text = e is not None and f is not None and e[0] == f[0]
            sequences.append({"code": "VERB_STAR" if same_text else "VERB_TEXT", "index": idx,
                              "line": info.verbs[idx].line if idx < len(info.verbs) else 0,
                              "expected": None if e is None else e[0], "found": None if f is None else f[0],
                              "expected_visible_space": None if e is None else e[1],
                              "found_visible_space": None if f is None else f[1]})

    # ---- spans (the checker has assigned them only where the sequences are aligned)
    for node, a, b in spans.values():
        src = node.setdefault("src", {})
        src["start"] = a
        src["end"] = b
        src["line"] = line_at(a)             # exact now, not the marker's estimate

    markers_in_main = sum(1 for d in R if d.mk)
    markers_in_caps = sum(1 for g in reader.caps for d in g if d.mk)
    digest = hashlib.sha256()
    digest.update("".join(f"{d.key[0]}|{d.key[1]}|{int(d.ws)}\n" for d in R).encode("utf-8"))
    for g in reader.caps:
        digest.update(b"\x00")
        digest.update("".join(f"{d.key[0]}|{d.key[1]}|{int(d.ws)}\n" for d in g).encode("utf-8"))
    doc_chars = len(R) - markers_in_main + sum(len(g) for g in reader.caps) - markers_in_caps

    ok = not mismatches and not whitespace and not sequences
    return {
        "ok": ok, "chars": len(info.stream), "doc_chars": doc_chars, "segments": len(marked),
        "mismatch_count": len(mismatches), "whitespace_count": len(whitespace),
        "mismatches": mismatches[:MAX_REPORTED], "whitespace": whitespace[:MAX_REPORTED],
        "sequences": sequences[:MAX_REPORTED],
        "obligations": {"content": content_ok and captions_ok and node_ok, "order": not order_items,
                        "whitespace": main_equal and not whitespace,
                        "captions": captions_ok, "code": code_ok},
        "order": order_items[:MAX_REPORTED], "order_count": len(order_items),
        "reading_digest": digest.hexdigest(),
        "main_chars": len(R) - markers_in_main,
    }
