r"""Builder: Pandoc AST (of the marked source) → canonical document.

Pandoc supplies the *structure* (paragraphs, headings, lists, emphasis...).  The
text is never edited here: Pandoc's characters are passed through, verbatim and
code are copied from the source, and ``fidelity.check`` then proves, character by
character, that the result is exactly what the independent analyzer says LaTeX
prints.  Source positions come from the ``⟦L123⟧`` markers (running "current
line"), and from the analyzer's lists for things Pandoc moves around (captions,
table rows, code, images).
"""
from __future__ import annotations

import re
from collections import Counter

from .indexterm import parse_index
from .latex import TOKEN_RE, SourceInfo, convert_snippet, verbatim_text
from .policy import Policy
from .preprocess import Prepared

FORMAT_VERSION = "0.1"
VERB_RE = re.compile("⟦V(\\d+)⟧")
LIST_BEGIN_RE = re.compile(r"\\begin\s*\{(?:itemize|enumerate|description)\}")
NOTE_RE = re.compile(r"\\footnote(?:text)?(?![A-Za-z@])")
HEADING_COMMANDS = ("part", "chapter", "section", "subsection", "subsubsection", "paragraph")
INLINE_TAGS = {"Emph": "emph", "Strong": "strong", "SmallCaps": "smallcaps", "Underline": "u",
               "Superscript": "sup", "Subscript": "sub", "Strikeout": "strike"}
QUOTES = {"DoubleQuote": ("“", "”"), "SingleQuote": ("‘", "’")}
VISIBLE = {"text", "math", "url", "image", "note", "xref", "raw", "break"}


def visible(node: dict) -> bool:
    t = node.get("t")
    if t == "code" and "v" in node:                 # \verb: literal text
        return True
    if t in VISIBLE:
        return t != "text" or node["v"].strip() != ""
    return any(visible(c) for c in node.get("c", ()))


def body_text(node) -> list[dict]:
    """Non-blank text runs, not counting captions (they are the figure's own text)."""
    out: list[dict] = []
    if isinstance(node, dict):
        if node.get("t") == "text" and node["v"].strip():
            out.append(node)
        for k, v in node.items():
            if k not in ("caption", "short_caption"):
                out += body_text(v)
    elif isinstance(node, list):
        for v in node:
            out += body_text(v)
    return out


class Builder:
    def __init__(self, info: SourceInfo, prep: Prepared, policy: Policy):
        self.info, self.prep, self.p = info, prep, policy
        self.src = info.text
        self.line = 0
        self.lang = policy.base_lang
        self.pending = False                    # a space is due before the next text
        self.targets: list[list] = []
        self.block_lists: set[int] = set()      # ids of the inline lists that are a block's content
        self.trailing: list[dict] = []          # blocks to write right after the current one
        self.issues: list[dict] = []
        self.layout: Counter = Counter()
        self.empty_formats = 0
        self.cap_i = self.tab_i = self.verb_i = self.gfx_i = self.vrb_i = self.list_i = self.note_i = 0
        self.heading_cmd = {line: name for cls, name, line in info.commands if name in HEADING_COMMANDS}

    # ------------------------------------------------------------------ helpers
    def issue(self, level: str, code: str, msg: str, line: int | None = None) -> None:
        self.issues.append({"level": level, "code": code, "line": self.line if line is None else line,
                            "msg": msg})

    def scoped(self, fn, *args):
        """Run ``fn`` inside a TeX group: a language switch does not leak out."""
        saved = self.lang
        try:
            return fn(*args)
        finally:
            self.lang = saved

    # ------------------------------------------------------------------ document
    def build(self, ast: dict) -> dict:
        blocks = self.blocks(ast.get("blocks", []))
        if self.cap_i != len(self.info.captions):
            self.issue("error", "CAPTION_COUNT",
                       f"Λεζάντες: {len(self.info.captions)} στην πηγή, {self.cap_i} στο έγγραφο", 0)
        if self.verb_i != len(self.info.verbatims):
            self.issue("error", "CODE_COUNT",
                       f"Κώδικας: {len(self.info.verbatims)} στην πηγή, {self.verb_i} στο έγγραφο", 0)
        if self.tab_i != len(self.info.tabulars):
            self.issue("error", "TABLE_COUNT",
                       f"Πίνακες: {len(self.info.tabulars)} στην πηγή, {self.tab_i} στο έγγραφο", 0)
        if self.gfx_i != len(self.info.graphics):
            self.issue("error", "IMAGE_COUNT",
                       f"Εικόνες: {len(self.info.graphics)} στην πηγή, {self.gfx_i} στο έγγραφο", 0)
        if self.vrb_i != len(self.info.verbs):
            self.issue("error", "VERB_COUNT",
                       f"\\verb: {len(self.info.verbs)} στην πηγή, {self.vrb_i} στο έγγραφο", 0)
        if self.list_i != len(self.info.lists):
            self.issue("error", "LIST_COUNT",
                       f"Λίστες: {len(self.info.lists)} στην πηγή, {self.list_i} στο έγγραφο", 0)
        return {"texcanon": FORMAT_VERSION, "lang": self.p.base_lang, "blocks": blocks}

    def list_options(self, kind: str, node: dict) -> None:
        """Α7: the optional argument of the source list, in the order of the \\begin (Pandoc's
        lists come in the same pre-order).  Call before the items are built."""
        k = self.list_i
        self.list_i += 1
        src = self.info.lists[k] if k < len(self.info.lists) else None
        if src is None or src.kind != kind:
            self.issue("error", "LIST_COUNT", f"Λίστα {kind} του Pandoc χωρίς αντίστοιχη λίστα στην πηγή "
                       f"({src.kind if src else 'καμία'})")
            return
        if src.options is not None:
            node["options"] = src.options

    # ------------------------------------------------------------------ blocks
    def blocks(self, bl: list) -> list:
        out: list = []
        stack: list[tuple[dict | None, list, str]] = [(None, out, self.lang)]
        for b in bl:
            tok = self.container_token(b)
            if tok is None:
                node = self.block(b)
                if node is not None:
                    stack[-1][1].append(node)
                if self.trailing:               # blocks a node leaves right after itself (a table's id)
                    stack[-1][1].extend(self.trailing)
                    self.trailing = []
                continue
            kind, k, rest = tok
            if kind == "BEGIN":
                c = self.prep.containers[k]
                self.line = c.begin_line
                node = {"type": "container", "env": c.env, "element": c.element,
                        "src": {"line": c.begin_line}, "title": [], "blocks": []}
                stack.append((node, node["blocks"], self.lang))
            elif kind == "TITLE":
                if stack[-1][0] is None:
                    self.issue("error", "CONTAINER", f"Τίτλος περιβάλλοντος {k} εκτός περιβάλλοντος")
                    continue
                stack[-1][0]["title"] = self.inlines(rest)
            else:                                           # END
                if len(stack) == 1:
                    self.issue("error", "CONTAINER", f"Τέλος περιβάλλοντος {k} χωρίς αρχή")
                    continue
                node, _, lang = stack.pop()
                self.lang = lang
                self.line = self.prep.containers[k].end_line
                stack[-1][1].append(node)
        while len(stack) > 1:
            node, _, lang = stack.pop()
            self.lang = lang
            self.issue("error", "CONTAINER", f"Το περιβάλλον {node['env']} δεν κλείνει στο AST",
                       node["src"]["line"])
            stack[-1][1].append(node)
        return out

    def container_token(self, b: dict):
        if b.get("t") not in ("Para", "Plain") or not b["c"] or b["c"][0].get("t") != "Str":
            return None
        m = TOKEN_RE.match(b["c"][0]["c"])
        if not m or not m.group(2):
            return None
        rest_str = b["c"][0]["c"][m.end():]
        rest = ([{"t": "Str", "c": rest_str}] if rest_str else []) + b["c"][1:]
        return m.group(2), int(m.group(3)), rest

    def block(self, b: dict) -> dict | None:
        t, c = b.get("t"), b.get("c")
        if t in ("Para", "Plain"):
            return self.para(c)
        if t == "Header":
            level, (ident, _, _), inl = c
            line = self.line
            content = self.scoped(self.inlines, inl)
            if ident:                       # Pandoc turns a following \label into the id
                content.append({"t": "anchor", "id": ident, "src": {"line": line}})
            cmd = self.heading_cmd.get(line)
            if cmd is None:
                self.issue("warning", "HEADING_LINE", "Δεν βρέθηκε εντολή επικεφαλίδας στη γραμμή", line)
            return {"type": "heading", "level": level, "command": cmd, "src": {"line": line},
                    "content": content}
        if t in ("BulletList", "OrderedList"):
            line = self.line
            attrs, items = (c[0], c[1]) if t == "OrderedList" else (None, c)
            node = {"type": "list", "ordered": t == "OrderedList", "src": {"line": line}}
            self.list_options("ordered" if t == "OrderedList" else "bullet", node)
            node["items"] = self.scoped(lambda: [self.blocks(it) for it in items])
            if attrs:
                node["start"] = attrs[0]
            return node
        if t == "Div":
            (ident, classes, _), inner = c
            line = self.line
            blocks = self.with_id(ident, line, self.scoped(self.blocks, inner))
            return {"type": "group", "env": classes[0] if classes else None, "src": {"line": line},
                    "blocks": blocks}
        if t == "BlockQuote":
            return {"type": "quote", "src": {"line": self.line}, "blocks": self.scoped(self.blocks, c)}
        if t == "Figure":
            return self.scoped(self.figure, c)
        if t == "Table":
            return self.scoped(self.table, c)
        if t == "CodeBlock":
            return self.code(c[1])
        if t == "RawBlock":
            return self.para([{"t": "RawInline", "c": c}])
        if t == "DefinitionList":
            node = {"type": "deflist", "src": {"line": self.line}}
            self.list_options("def", node)
            node["items"] = self.scoped(lambda: [
                {"term": self.inlines(term), "defs": [self.blocks(d) for d in defs]} for term, defs in c])
            return node
        if t == "HorizontalRule":
            return {"type": "rule", "src": {"line": self.line}}
        self.issue("error", "UNSUPPORTED_BLOCK", f"Μη υποστηριζόμενο στοιχείο Pandoc: {t}")
        return {"type": "raw", "src": {"line": self.line}, "pandoc": t}

    def para(self, inl: list) -> dict | None:
        start = self.line
        content = self.inlines(inl)
        if not content:
            return None
        first = next((n["src"]["line"] for n in content if n.get("t") == "text"), None)
        line = first if first is not None else (start if start else self.line)
        kind = "para" if any(visible(n) for n in content) else "marks"
        return {"type": kind, "src": {"line": line}, "content": content}

    def caption(self, cap: list) -> tuple[list | None, list | None]:
        short, long_blocks = cap
        if not short and not long_blocks:
            return None, None
        if self.cap_i >= len(self.info.captions):
            self.issue("error", "CAPTION_COUNT", "Λεζάντα στο AST χωρίς \\caption στην πηγή")
            cap_line = self.line
        else:
            cap_line = self.info.captions[self.cap_i]
        self.cap_i += 1
        saved = self.line
        self.line = cap_line
        s = self.scoped(self.inlines, short) if short else None
        long_inl: list = []
        for k, blk in enumerate(long_blocks):
            if blk.get("t") not in ("Plain", "Para"):
                self.issue("error", "CAPTION", f"Μη αναμενόμενο στοιχείο σε λεζάντα: {blk.get('t')}")
                continue
            if k:
                long_inl.append({"t": "break"})
            long_inl += self.scoped(self.inlines, blk["c"])
        self.line = saved
        return s, long_inl or None

    @staticmethod
    def with_id(ident: str, line: int, blocks: list) -> list:
        """A Pandoc identifier came from a \\label: keep it as an anchor."""
        if ident:
            blocks = blocks + [{"type": "marks", "src": {"line": line},
                                "content": [{"t": "anchor", "id": ident, "src": {"line": line}}]}]
        return blocks

    def figure(self, c) -> dict:
        (ident, _, _), cap, body = c
        line = self.line
        blocks = self.blocks(body)             # body first: sub-figure captions come before ours
        blocks = self.with_id(ident, line, blocks)
        for n in body_text(blocks):
            self.issue("warning", "TEXT_IN_FIGURE",
                       f"Κείμενο μέσα στην εικόνα, εκτός λεζάντας: {n['v'].strip()!r}", n["src"]["line"])
        short, long_ = self.caption(cap)
        return {"type": "figure", "src": {"line": line}, "blocks": blocks,
                "short_caption": short, "caption": long_}

    def table(self, c) -> dict:
        (ident, _, _), cap, colspecs, head, bodies, foot = c
        line = self.line
        short, long_ = self.caption(cap)
        rows_ast = list(head[1])
        for body in bodies:
            rows_ast += body[2] + body[3]
        rows_ast += foot[1]
        tab = self.info.tabulars[self.tab_i] if self.tab_i < len(self.info.tabulars) else None
        self.tab_i += 1
        lines = tab.row_lines if tab else []
        if len(lines) != len(rows_ast):
            self.issue("error", "TABLE_ROWS",
                       f"Γραμμές πίνακα: {len(lines)} στην πηγή, {len(rows_ast)} στο AST", line)
            lines = [tab.begin_line if tab else line] * len(rows_ast)
        nhead = len(head[1])
        rows = []
        for r, (row, rline) in enumerate(zip(rows_ast, lines)):
            self.line = rline
            cells = []
            for cell in row[1]:
                _, align, rowspan, colspan, cblocks = cell
                cells.append({"align": align["t"] if isinstance(align, dict) else align,
                              "rowspan": rowspan, "colspan": colspan,
                              "blocks": self.scoped(self.blocks, cblocks)})
            rows.append({"src": {"line": rline}, "head": r < nhead, "cells": cells})
        if tab:
            self.line = tab.end_line
        aligns = [cs[0]["t"] if isinstance(cs[0], dict) else cs[0] for cs in colspecs]
        if ident:
            # Β1: Pandoc makes a \label on the caption's line the table's id; the table node has no
            # place for it, so it is written right after the table (the analyzer reads it there, E1b)
            self.trailing += self.with_id(ident, line, [])
        return {"type": "table", "src": {"line": line}, "short_caption": short, "caption": long_,
                "columns": aligns, "rows": rows}

    def code(self, pandoc_text: str) -> dict:
        if self.verb_i >= len(self.info.verbatims):
            self.issue("error", "CODE_COUNT", "Κώδικας στο AST χωρίς αντίστοιχο στην πηγή")
            return {"type": "code", "env": None, "options": None, "src": {"line": self.line},
                    "text": pandoc_text}
        v = self.info.verbatims[self.verb_i]
        self.verb_i += 1
        text = verbatim_text(self.info, v)
        if text.rstrip("\n") != pandoc_text.rstrip("\n"):
            self.issue("info", "CODE_FROM_SOURCE",
                       "Ο κώδικας διαφέρει από του Pandoc· κρατήθηκε της πηγής", v.content_line)
        self.line = v.end_line
        return {"type": "code", "env": v.env, "options": v.opts, "src": {"line": v.content_line},
                "text": text}

    # ------------------------------------------------------------------ inlines
    def inlines(self, inl: list) -> list:
        out: list = []
        self.block_lists.add(id(out))
        self.targets.append(out)
        self.pending = False
        try:
            self.inl(inl)
        finally:
            self.targets.pop()
            self.pending = False
        return out

    def put(self, node: dict, flush: bool = True) -> None:
        if flush:
            self.flush()
        self.targets[-1].append(node)

    def at_line_start(self, tgt: list) -> bool:
        """Whitespace here is not text: nothing printed yet in this block or since a line break.
        Index and label nodes print nothing, and LaTeX ignores the space after them at the start
        of a paragraph (vertical mode), so they do not count (inside an inline tag they do)."""
        if not tgt:
            return True
        for n in reversed(tgt):
            t = n.get("t")
            if t == "break":
                return True
            if t not in ("index", "anchor"):
                return False
        return id(tgt) in self.block_lists

    def flush(self) -> None:
        """Write the pending space before something visible that is not text."""
        if not self.pending:
            return
        self.pending = False
        tgt = self.targets[-1]
        if self.at_line_start(tgt):
            return                          # whitespace at the start of a block or line is not text
        last = tgt[-1] if tgt else None
        if (last is not None and last.get("t") == "text" and last["lang"] == self.lang
                and last["src"]["line"] == self.line):
            last["v"] += " "
        else:
            tgt.append({"t": "text", "v": " ", "lang": self.lang, "src": {"line": self.line}})

    def text(self, s: str) -> None:
        """Add text: markers move the current line, whitespace collapses to one space."""
        pos = 0
        for m in TOKEN_RE.finditer(s):
            self._text(s[pos:m.start()])
            if m.group(1):
                self.line = int(m.group(1))
            else:
                self.issue("error", "MARKER", f"Δείκτης περιβάλλοντος μέσα σε κείμενο: {m.group()}")
            pos = m.end()
        self._text(s[pos:])

    def _text(self, s: str) -> None:
        for piece in re.split(r"([ \t\r\n]+)", s):
            if not piece:
                continue
            if piece[0] in " \t\r\n":
                self.pending = True
                continue
            tgt = self.targets[-1]
            if self.pending:
                if not self.at_line_start(tgt):             # whitespace at the start of a block or line is not text
                    piece = " " + piece
                self.pending = False
            last = tgt[-1] if tgt else None
            if (last is not None and last.get("t") == "text" and last["lang"] == self.lang
                    and last["src"]["line"] == self.line):
                last["v"] += piece
            else:
                tgt.append({"t": "text", "v": piece, "lang": self.lang, "src": {"line": self.line}})

    def inl(self, inl: list) -> None:
        for x in inl:
            t, c = x.get("t"), x.get("c")
            if t == "Str":
                self.text(c)
            elif t in ("Space", "SoftBreak"):
                self.pending = True
            elif t == "LineBreak":
                self.put({"t": "break"}, flush=False)
                self.pending = False
            elif t in INLINE_TAGS:
                self.container(INLINE_TAGS[t], c)
            elif t == "Code":
                m = VERB_RE.fullmatch(c[1])
                if m:
                    self.verb(int(m.group(1)))
                else:
                    self.container("code", [{"t": "Str", "c": c[1]}])
            elif t == "Span":
                self.scoped(self.inl, c[1])
            elif t == "Quoted":
                q_open, q_close = QUOTES[c[0]["t"]]
                self.text(q_open)
                self.inl(c[1])
                self.text(q_close)
            elif t == "Math":
                mode = "display" if c[0]["t"] == "DisplayMath" else "inline"
                self.put({"t": "math", "mode": mode, "tex": c[1], "src": {"line": self.line}})
            elif t == "Note":
                self.note(c)
            elif t == "Link":
                self.link(c)
            elif t == "Image":
                self.image(c)
            elif t == "RawInline":
                self.raw(c[1])
            else:
                self.issue("error", "UNSUPPORTED_INLINE", f"Μη υποστηριζόμενο στοιχείο Pandoc: {t}")
                self.put({"t": "raw", "tex": "", "pandoc": t})

    def verb(self, k: int) -> None:
        r"""``\verb`` text comes byte-exact from the source, never from Pandoc."""
        if k >= len(self.info.verbs):
            self.issue("error", "VERB_COUNT", "\\verb στο AST χωρίς αντίστοιχο στην πηγή")
            return
        v = self.info.verbs[k]
        self.vrb_i += 1
        self.put({"t": "code", "v": v.text, "visible_space": v.star, "src": {"line": v.line}})

    def container(self, tag: str, inner: list) -> None:
        self.flush()
        node = {"t": tag, "c": []}
        self.targets.append(node["c"])
        try:
            self.scoped(self.inl, inner)
        finally:
            self.targets.pop()
        if node["c"]:
            self.targets[-1].append(node)
        else:
            self.empty_formats += 1

    def note(self, blocks: list) -> None:
        node = {"t": "note", "src": {"line": self.line}, "blocks": []}
        # round 3, DIFF-1: \footnotetext (after \renewcommand\thefootnote{}) has no mark: numbered=false
        k = self.note_i
        self.note_i += 1
        unnumbered = k < len(self.info.notes) and self.info.notes[k] is False
        if unnumbered:
            node["numbered"] = False
        # an unnumbered note prints nothing in the text: like \index, it neither writes nor drops
        # the pending space (at the end of a paragraph TeX removes it)
        was_pending = self.pending
        self.put(node, flush=not unnumbered)
        saved_targets = self.targets
        self.targets = []
        try:
            node["blocks"] = self.scoped(self.blocks, blocks)
        finally:
            self.targets = saved_targets
        self.pending = was_pending if unnumbered else False

    def link(self, c) -> None:
        (_, classes, _), inner, (url, _) = c
        if "uri" in classes:
            clean = re.sub(r"\s+", "", url)
            if clean != url:
                # url.sty ignores blanks in the argument: the engine prints (and links) the address without them
                self.issue("info", "URL_SPACE_DROPPED", f"Κενό μέσα σε \\url, που η μηχανή αγνοεί: {url!r}")
            self.put({"t": "url", "v": clean, "src": {"line": self.line}})
        else:
            node = {"t": "link", "url": url, "c": []}
            self.put(node)
            self.targets.append(node["c"])
            try:
                self.scoped(self.inl, inner)
            finally:
                self.targets.pop()

    def image(self, c) -> None:
        path = c[2][0]
        if self.gfx_i >= len(self.info.graphics):
            self.issue("error", "IMAGE", f"Εικόνα στο AST χωρίς \\includegraphics: {path}")
            self.put({"t": "image", "path": path, "options": None, "src": {"line": self.line}})
            return
        g = self.info.graphics[self.gfx_i]
        self.gfx_i += 1
        if g.path != path:
            self.issue("error", "IMAGE", f"Εικόνα: πηγή {g.path!r}, AST {path!r}", g.line)
        self.put({"t": "image", "path": g.path, "options": g.options, "src": {"line": g.line}})

    def raw(self, tex: str) -> None:
        # markers that ended up inside a raw fragment still move the current line
        for m in TOKEN_RE.finditer(tex):
            if m.group(1):
                self.line = int(m.group(1))
        clean = TOKEN_RE.sub("", tex)
        events = convert_snippet(clean, self.p, self.lang)
        if events is None:
            self.issue("error", "UNCONVERTED_RAW", f"Ακατέργαστο LaTeX που δεν μετατράπηκε: {clean.strip()}")
            self.put({"t": "raw", "tex": clean, "src": {"line": self.line}})
            # the source lists inside stay raw: skip them, so that the options of the lists
            # after them stay on their own list (Α7)
            self.list_i += len(LIST_BEGIN_RE.findall(clean))
            self.note_i += len(NOTE_RE.findall(clean))
            return
        opened: list[dict] = []
        for ev in events:
            kind = ev[0]
            if kind == "text":
                self.text(ev[1])
            elif kind == "lang":
                self.lang = ev[1]
            elif kind == "open":
                self.flush()
                node = {"t": ev[1], "c": []}
                self.targets[-1].append(node)
                self.targets.append(node["c"])
                opened.append(node)
            elif kind == "close":
                if not opened:
                    self.issue("error", "UNCONVERTED_RAW", f"Ασύμμετρη ομάδα σε: {clean.strip()}")
                    continue
                node = opened.pop()
                self.targets.pop()
                if not node["c"]:
                    self.targets[-1].remove(node)
                    self.empty_formats += 1
            elif kind == "math":
                self.put({"t": "math", "mode": ev[1], "tex": ev[2], "src": {"line": self.line}})
            elif kind == "index":
                self.put(self.index(ev[1], ev[2]), flush=False)
            elif kind == "anchor":
                self.put({"t": "anchor", "id": ev[1], "src": {"line": self.line}}, flush=False)
            elif kind == "xref":
                self.put({"t": "xref", "kind": ev[1], "target": ev[2], "src": {"line": self.line}})
            elif kind == "url":
                self.put({"t": "url", "v": ev[1], "src": {"line": self.line}})
            elif kind == "layout":
                self.layout[ev[1]] += 1
        while opened:                       # convert_snippet closes its groups, but be safe
            opened.pop()
            self.targets.pop()

    def index(self, set_: str, raw: str) -> dict:
        node = {"t": "index", "set": set_, "raw": raw, "src": {"line": self.line}}
        try:
            term = parse_index(raw)
        except ValueError as e:
            self.issue("error", "INDEX", f"Λήμμα ευρετηρίου: {e}")
            return node
        node["levels"] = [{"text": lv.text, "sort": lv.sort} for lv in term.levels]
        for key in ("range", "encap", "see", "see_kind"):
            val = getattr(term, key)
            if val is not None:
                node[key] = val
        return node
