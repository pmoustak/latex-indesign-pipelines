"""LaTeX helpers.

* argument readers (read_group / read_opt / read_args),
* ``analyze``: an independent scan of the source that does NOT use Pandoc.  It
  yields the command inventory, the content words per source line (the
  reference for the coverage proof) and the positions the preprocessor needs,
* ``convert_snippet``: converts the small LaTeX fragments Pandoc leaves raw
  (\\en, \\index{..}{..}, \\label, ...) into builder events.
"""
from __future__ import annotations

import bisect
import re
import unicodedata
from collections import Counter, defaultdict
from dataclasses import dataclass, field

from .policy import Policy

# Markers injected by the preprocessor (see preprocess.py).
TOKEN_RE = re.compile("\u27e6(?:L(\\d+)|(BEGIN|TITLE|END):(\\d+))\u27e7")
WORD_RE = re.compile(r"[^\W_]+")
CMD_RE = re.compile(r"\\([A-Za-z@]+)(\*?)|\\(.)", re.S)
MATH_CMD_RE = re.compile(r"\\[A-Za-z@]+")
TEX_DEFS = frozenset({"def", "gdef", "edef", "xdef"})   # take TeX parameter text, not [n]

ACCENTS = {
    "'": "\u0301", "`": "\u0300", "^": "\u0302", '"': "\u0308", "~": "\u0303",
    "=": "\u0304", ".": "\u0307",
}
# Single-character control symbols: text they produce ("" = nothing, " " = separator).
SINGLE_TEXT = {
    "%": "%", "&": "&", "$": "$", "#": "#", "_": "_", "{": "{", "}": "}",
    "-": "", "/": "", "@": "", "!": "", " ": " ", ",": " ", ";": " ", ":": " ",
    ">": " ", "\n": " ", "\t": " ", "\\": " ",
}


# Commands that print fixed text.
TEXT_COMMANDS = {"ldots": "…", "dots": "…", "LaTeX": "LaTeX", "TeX": "TeX",
                 "textbackslash": "\\"}
REF_COMMANDS = ("label", "ref", "pageref", "eqref")
# TeX input ligatures of the text fonts (Ligatures=TeX), longest match first.
LIGATURES = (("---", "—"), ("--", "–"), ("``", "“"), ("''", "”"),
             ("`", "‘"), ("'", "’"))


def nfc(s: str) -> str:
    return unicodedata.normalize("NFC", s)


# an accent over nothing (\^{}): the spacing character for these, the combining mark for the rest
SPACING_ACCENTS = {"'": "'", "`": "`", "^": "^", "~": "~"}
DOTLESS = {"\\i": "ı", "\\j": "ȷ"}


def accented(ch: str, base: str) -> str:
    r"""``\'{ab}`` → "áb": the accent goes on the first letter.

    Round 3 (KB-3, KB-5, CONTENT-6): an accent prints a glyph over anything.  The Unicode form
    follows the usual convention (Pandoc's): over nothing (``\^{}``) the spacing ASCII character
    for ' ` ^ ~ and the combining mark alone for " = .; over a control space (``\^{\ }``) U+00A0
    and the combining mark; over ``\i``/``\j`` the dotless letter and the combining mark.
    Anything else that is not a letter yields "" (and the check then fails: no silent glyph)."""
    raw, base = base, base.strip()
    if base and base[0].isalpha():
        return nfc(base[0] + ACCENTS[ch]) + base[1:]
    if not base:
        return SPACING_ACCENTS.get(ch, ACCENTS[ch])
    if base == "\\" and raw.lstrip().startswith("\\ "):     # {\ }: a control space (strip() ate the blank)
        return " " + ACCENTS[ch]
    if base in DOTLESS:
        return DOTLESS[base] + ACCENTS[ch]
    return ""


E1C_HEADINGS = frozenset({"chapter", "section", "subsection", "subsubsection"})


def heading_label_gap_ok(gap: str) -> bool:
    r"""E1c (decision 8/12/2026): the text between a heading's closing brace and a \label lets the
    label belong to the heading iff it holds only blanks, comments and line ends without a blank
    line (a line with nothing but blanks is a \par).  Text, \index or any other command: no."""
    pieces = gap.split("\n")
    for k, piece in enumerate(pieces):
        code = re.split(r"(?<!\\)%", piece, maxsplit=1)[0]
        if code.strip(" \t\r"):
            return False                                  # something printed or a command
        if 0 < k < len(pieces) - 1 and "%" not in piece:
            return False                                  # a blank line between: \par
    return True


def accent_arg_start(s: str, j: int) -> int:
    r"""Where the argument of an accent command starts: TeX skips blanks and one line end before
    an undelimited macro argument (``Cram\' {e}r`` prints "Cramér", KB-2).  A blank line is a
    \par, not skipped."""
    k = j
    while k < len(s) and s[k] in " \t\r":
        k += 1
    if k < len(s) and s[k] == "\n":
        m = k + 1
        while m < len(s) and s[m] in " \t\r":
            m += 1
        if m < len(s) and s[m] == "\n":
            return j                                    # blank line: leave it to the caller
        k = m
    return k


def words(s: str, math: bool = False) -> list[str]:
    if math:
        s = MATH_CMD_RE.sub(" ", s)
    return [nfc(w) for w in WORD_RE.findall(s)]


class LatexError(Exception):
    def __init__(self, msg: str, pos: int):
        super().__init__(msg)
        self.pos = pos


def eol(s: str, i: int) -> int:
    j = s.find("\n", i)
    return len(s) if j < 0 else j


def skip_ws(s: str, i: int) -> int:
    n = len(s)
    while i < n:
        c = s[i]
        if c in " \t\r\n":
            i += 1
        elif c == "%":
            i = eol(s, i) + 1
        else:
            break
    return min(i, n)


def read_group(s: str, i: int, verbatim: bool = False) -> tuple[int, int, int]:
    """``s[i] == '{'``. Returns (content_start, content_end, next_index).

    ``verbatim``: ``%`` is an ordinary character (a URL such as ``a%20b``), not a comment."""
    depth, j, n = 0, i, len(s)
    while j < n:
        c = s[j]
        if c == "\\":
            j += 2
            continue
        if c == "%" and not verbatim:
            j = eol(s, j)
            continue
        if c == "{":
            depth += 1
        elif c == "}":
            depth -= 1
            if depth == 0:
                return i + 1, j, j + 1
        j += 1
    raise LatexError("μη ισορροπημένο {", i)


def read_opt(s: str, i: int) -> tuple[int, int, int]:
    """``s[i] == '['``. Returns (content_start, content_end, next_index)."""
    depth, j, n = 0, i + 1, len(s)
    while j < n:
        c = s[j]
        if c == "\\":
            j += 2
            continue
        if c == "%":
            j = eol(s, j)
            continue
        if c == "{":
            depth += 1
        elif c == "}":
            depth -= 1
        elif c == "]" and depth == 0:
            return i + 1, j, j + 1
        j += 1
    raise LatexError("μη ισορροπημένο [", i)


def _match_cmd(s: str, k: int) -> re.Match:
    """Control sequence at ``s[k] == '\\'``; a lone trailing backslash is an error."""
    m = CMD_RE.match(s, k)
    if m is None:
        raise LatexError("λείπει το όνομα της εντολής", k)
    return m


@dataclass
class Arg:
    kind: str
    start: int
    end: int


def read_args(s: str, i: int, spec: str, verbatim: bool = False) -> tuple[list[Arg], int]:
    args: list[Arg] = []
    n = len(s)
    for ch in spec:
        k = skip_ws(s, i)
        if ch == "s":
            if k < n and s[k] == "*":
                i = k + 1
        elif ch in "oO":
            if k < n and s[k] == "[":
                a, b, i = read_opt(s, k)
                args.append(Arg(ch, a, b))
        elif ch in "mM":
            if k >= n:
                raise LatexError("λείπει όρισμα", i)
            if s[k] == "{":
                a, b, i = read_group(s, k, verbatim)
            elif s[k] == "\\":
                m = _match_cmd(s, k)
                a, b, i = k, m.end(), m.end()
            else:
                a, b, i = k, k + 1, k + 1
            args.append(Arg(ch, a, b))
    return args, i


def find_math_end(s: str, i: int) -> int:
    r"""The ``$`` that closes an inline formula opened before ``i``.  Inside braces (``\text{..}``,
    ``\mbox{..}``) a ``$`` opens a formula of its own and does not close this one (round 2, Β3).
    A formula cannot hold a blank line: if no ``$`` at brace depth 0 comes before one (unbalanced
    braces), the first unescaped ``$`` is taken, as before."""
    n, depth, j = len(s), 0, i
    while j < n:
        c = s[j]
        if c == "\\":
            j += 2
            continue
        if c == "{":
            depth += 1
        elif c == "}":
            depth = max(0, depth - 1)
        elif c == "$" and depth == 0:
            return j
        elif c == "\n" and BLANK_LINE_RE.match(s, j):
            break
        j += 1
    return find_unescaped(s, "$", i)


BLANK_LINE_RE = re.compile(r"\n[ \t\r]*\n")


def find_unescaped(s: str, ch: str, i: int) -> int:
    while True:
        j = s.find(ch, i)
        if j < 0:
            return -1
        k, bs = j - 1, 0
        while k >= 0 and s[k] == "\\":
            bs += 1
            k -= 1
        if bs % 2 == 0:
            return j
        i = j + 1


class LineMap:
    def __init__(self, s: str):
        self.starts = [0] + [m.end() for m in re.finditer("\n", s)]

    def line(self, off: int) -> int:
        return bisect.bisect_right(self.starts, off)

    def start(self, line: int) -> int:
        return self.starts[line - 1]


# --------------------------------------------------------------------------- analysis


@dataclass
class Verbatim:
    env: str
    begin: int
    begin_line: int
    opts: str | None
    content_start: int
    content_line: int
    end: int
    end_after: int
    end_line: int


@dataclass
class Verb:
    r"""Inline ``\verb`` (``\verb*`` when ``star``): ``text`` is what stands between the delimiters."""
    start: int          # offset of the backslash
    end: int            # after the closing delimiter
    text_start: int
    line: int
    star: bool
    text: str


@dataclass
class CommentJoin:
    """A ``%`` comment that TeX removes together with its end of line and the next line's leading blanks."""
    start: int          # offset of the ``%``
    end: int            # after the removed text
    line: int
    keep_break: bool    # the next line is blank: the newline stays (paragraph break)


@dataclass
class Tabular:
    begin_line: int
    end_line: int
    row_lines: list[int]


@dataclass(frozen=True)
class MarkState:
    """What precedes a zero-width marker of the printed sequence (\\ref, \\includegraphics, the
    footnote mark, \\index, \\label, \\href): whitespace, the structural boundaries (HB_* bits)
    since the previous printed character or printing marker, and whether it stands in a figure."""
    ws: bool
    hb: int
    fig: bool


@dataclass
class ListEnv:
    """An itemize / enumerate / description environment, in the order of its \\begin."""
    kind: str               # "bullet" | "ordered" | "def"
    begin: int
    line: int
    options: str | None     # the optional argument exactly as written ([label=\thechapter.\arabic{*}])
    items: int = 0          # round 3, ORDER-4: its \item count (an empty item prints a number too)


def list_payload(kind: str, options: str | None) -> str:
    """Payload of the "@list" marker: the kind, and the optional argument when there is one."""
    return kind if options is None else f"{kind}[{options}]"


@dataclass
class Graphic:
    path: str
    options: str | None
    line: int
    start: int = -1     # offset of the command
    at: MarkState | None = None


@dataclass
class Container:
    env: str
    element: str
    begin: int
    begin_after: int
    begin_line: int
    title: tuple[int, int] | None
    end: int = -1
    end_after: int = -1
    end_line: int = -1


@dataclass
class PChar:
    """One printed, non-whitespace character and the source span it comes from."""
    ch: str
    start: int
    end: int
    kind: str           # "text" | "math" | "code"
    ws: bool            # real whitespace precedes it
    brk: bool           # any token boundary (whitespace, command, brace) precedes it
    hb: int = 0         # structural boundaries (HB_* bits) between the previous printed character and this one
    mode: str = ""      # math only: "inline" | "display"


@dataclass
class IndexEntry:
    set: str
    raw: str
    line: int
    start: int
    end: int
    at: MarkState | None = None


@dataclass
class RefEntry:
    kind: str           # "label" | "ref" | "pageref" | "eqref"
    key: str
    line: int
    start: int = -1     # offset of the command
    float_begin: int = -1   # \label standing directly in a figure: offset of that begin{figure}
    at: MarkState | None = None


def _single(c: PChar) -> bool:
    return c.kind == "text" and c.end - c.start == 1


def apply_ligatures(stream: list[PChar], counts: Counter) -> list[PChar]:
    """Merge source-adjacent text characters into the character LaTeX prints."""
    out: list[PChar] = []
    i, n = 0, len(stream)
    while i < n:
        c = stream[i]
        if _single(c) and c.ch in "-`'":
            for seq, lig in LIGATURES:
                run = stream[i:i + len(seq)]
                if (len(run) == len(seq) and "".join(x.ch for x in run) == seq
                        and all(_single(x) for x in run)
                        and all(run[t].end == run[t + 1].start for t in range(len(run) - 1))):
                    out.append(PChar(lig, run[0].start, run[-1].end, "text", c.ws, c.brk, c.hb))
                    counts[seq] += 1
                    i += len(seq)
                    break
            else:
                out.append(c)
                i += 1
            continue
        out.append(c)
        i += 1
    return out


FLOAT_ENV_RE = re.compile(r"(?:figure|table)$")


HB_START = 1      # start of the document
HB_PAR = 2        # blank line or \par
HB_ITEM = 4       # \item
HB_CELL = 8       # & in a tabular
HB_ROW = 16       # \\ in a tabular
HB_NOTE = 32      # first character of a footnote text
HB_BRK = 64       # \\ outside a tabular, \newline, \linebreak
HB_ENV = 128      # \begin / \end of an environment, heading or caption command: a block MAY start here

# Pandoc's header level of each heading command: \section is level 1, unless the file has a
# \chapter, which is then level 1 and pushes every other command one level down.
HEADING_LEVEL = {"chapter": 1, "section": 1, "subsection": 2, "subsubsection": 3, "paragraph": 4}
LIST_ENVS = {"itemize": "bullet", "enumerate": "ordered", "description": "def"}
SPACING_LAYOUT = frozenset({"hfill", "hspace", "phantom", "hphantom"})   # layout commands that print a gap
URL_ESCAPABLE = "%#&_~^{}$"


def unescape_url(s: str) -> str:
    r"""What ``\url`` / ``\href`` print or link: a backslash before a special character is dropped."""
    out, i = [], 0
    while i < len(s):
        if s[i] == "\\" and i + 1 < len(s) and s[i + 1] in URL_ESCAPABLE:
            out.append(s[i + 1])
            i += 2
        else:
            out.append(s[i])
            i += 1
    return "".join(out)


def verbatim_text(info: "SourceInfo", v: Verbatim) -> str:
    r"""The text of a verbatim environment as the canonical document keeps it (the last
    line break and the blanks before ``\end`` are not part of it; CRLF line ends are LF, as
    TeX prints no CR).  Builder and fidelity check share this one expression."""
    text = info.text[v.content_start:v.end].replace("\r\n", "\n")
    return re.sub(r"\n[ \t]*\Z", "", text)


@dataclass
class SourceInfo:
    text: str
    lines: LineMap
    commands: list[tuple[str, str, int]] = field(default_factory=list)   # (class, name, line)
    words: dict[int, Counter] = field(default_factory=lambda: defaultdict(Counter))
    verbatims: list[Verbatim] = field(default_factory=list)
    verbs: list[Verb] = field(default_factory=list)
    comment_joins: list[CommentJoin] = field(default_factory=list)
    tabulars: list[Tabular] = field(default_factory=list)
    graphics: list[Graphic] = field(default_factory=list)
    containers: list[Container] = field(default_factory=list)
    captions: list[int] = field(default_factory=list)
    # per \caption, in source order: the spans of its printed arguments ([short] and {long})
    caption_args: list[list[tuple[int, int]]] = field(default_factory=list)
    # per \caption: (offset of \begin, offset of \end) of the innermost figure/table-like
    # environment around it, (-1, -1) when it stands in none, (begin, -1) when never closed
    caption_floats: list[tuple[int, int]] = field(default_factory=list)
    skip_spans: list[tuple[int, int]] = field(default_factory=list)
    math_spans: list[tuple[int, int]] = field(default_factory=list)
    strip_spans: list[tuple[int, int]] = field(default_factory=list)
    # content arguments of "custom" commands: Pandoc keeps them as raw LaTeX, so a
    # line marker inside would end up in the text of e.g. an index term
    raw_spans: list[tuple[int, int]] = field(default_factory=list)
    errors: list[tuple[str, int]] = field(default_factory=list)
    # what LaTeX prints, character by character (see PChar)
    stream: list[PChar] = field(default_factory=list)
    indexes: list[IndexEntry] = field(default_factory=list)
    refs: list[RefEntry] = field(default_factory=list)
    # zero-width structural markers of the printed sequence: (offset, kind, payload) for
    # headings, lists, tables, links and the two ends of every footnote text
    marks: list[tuple[int, str, str]] = field(default_factory=list)
    float_ends: dict[int, int] = field(default_factory=dict)    # begin{figure} offset -> its \end offset
    # begin{table} offset -> offset just after the last \end{tabular} inside it: where the builder
    # writes the table's id (Β1); text after the tabular is lifted out of the table, after it
    table_tab_ends: dict[int, int] = field(default_factory=dict)
    ligatures: Counter = field(default_factory=Counter)
    # offsets of "\ " in text: Pandoc would make them no-break spaces
    control_spaces: list[int] = field(default_factory=list)
    # (start, end) of \hspace / \hfill / \phantom / \hphantom in text (arguments included, the
    # spaces a bare control word swallows not): Pandoc drops them, the words would fuse (Δ3)
    spacing_spans: list[tuple[int, int]] = field(default_factory=list)
    # per \footnote / \footnotetext in source order: numbered (False for \footnotetext), and the
    # spans of the \footnotetext command names (preprocess writes \footnote there for Pandoc)
    notes: list[bool] = field(default_factory=list)
    footnotetext_spans: list[tuple[int, int]] = field(default_factory=list)
    # \begin{..} / \end{..} of layout environments (small, footnotesize ...): blanked before Pandoc
    layout_env_spans: list[tuple[int, int]] = field(default_factory=list)
    # E1c: (end of the heading command, start of its \label) for every heading label
    heading_labels: list[tuple[int, int]] = field(default_factory=list)
    # MarkState of the "@note[" and "@link" marks, by (offset, kind)
    mark_state: dict[tuple[int, str], MarkState] = field(default_factory=dict)
    lists: list[ListEnv] = field(default_factory=list)
    # round 3, KB-6/ORDER-3: per tabular in the order of its \begin, its rows, each a list of
    # cells: True when the cell prints something (the final empty row after the last \\ dropped)
    table_shapes: list[list[list[bool]]] = field(default_factory=list)


class _Analyzer:
    def __init__(self, text: str, policy: Policy):
        self.s = text
        self.p = policy
        self.info = SourceInfo(text=text, lines=LineMap(text))
        self.lm = self.info.lines
        self.buf: list[str] = []
        self.buf_off: list[int] = []
        self.open_tabular: list[tuple[int, int]] = []
        self.open_containers: list[Container] = []
        self.env_stack: list[tuple[str, int]] = []      # (name, offset of \begin)
        self.float_captions: dict[int, list[int]] = {}  # \begin offset of an open float -> its captions
        self.kind = "text"          # "text", or "index" inside an \index argument
        self.pending_ws = True
        self.pending_brk = True
        self.pending_hb = HB_START
        self.caption_end = -1       # offset after the last \caption
        self.heading_end = -1       # offset after the last heading command
        self.heading_cmd = ""      # its name
        self.thefootnote_empty = False      # after \renewcommand\thefootnote{}
        self.shape_stack: list[tuple[int, list[list[bool]]]] = []   # open tabulars: (index, rows)
        self.list_stack: list[int] = []     # open lists: index in info.lists
        self.nl = 0                 # line ends in the whitespace run being read (2 = blank line)

    # -- content buffer (words) and printed stream
    def add(self, text: str, off: int, kind: str | None = None, end: int | None = None) -> None:
        kind = kind or self.kind
        for k, ch in enumerate(text):
            self.buf.append(ch)
            self.buf_off.append(off + k if len(text) > 1 else off)
            if kind == "index":
                continue                    # printed in the index, not here
            if ch in " \t\r\n":
                if kind == "text":
                    self.pending_ws = self.pending_brk = True
                    if ch == "\n":
                        self.nl += 1
                        if self.nl >= 2:
                            self.pending_hb |= HB_PAR
                continue
            if end is not None:
                self.emit(ch, off, end, kind)
            else:
                a = off + k if len(text) > 1 else off
                self.emit(ch, a, a + 1, kind)

    def emit(self, ch: str, a: int, b: int, kind: str, mode: str = "") -> None:
        self.info.stream.append(PChar(ch, a, b, kind, self.pending_ws, self.pending_brk, self.pending_hb, mode))
        if self.shape_stack:
            self.shape_stack[-1][1][-1][-1] = True          # the current cell prints something
        self.pending_ws = self.pending_brk = False
        self.pending_hb = 0
        self.nl = 0

    def mark(self, off: int, kind: str, payload: str = "") -> None:
        self.info.marks.append((off, kind, payload))

    def sep(self) -> None:
        self.buf.append(" ")
        self.buf_off.append(-1)
        self.pending_brk = True
        self.nl = 0

    def space(self) -> None:
        """Printed whitespace that is not a source space (``\\ ``, ``\\\\``, ``\\quad``)."""
        self.sep()
        if self.kind != "index":
            self.pending_ws = True

    def swallow(self, i: int) -> int:
        """TeX skips the spaces, and one end of line, after a control word."""
        s, n = self.s, len(self.s)
        while i < n and s[i] in " \t\r":
            i += 1
        if i < n and s[i] == "\n":
            i += 1
            self.nl = 1                     # the line end counts: an empty line after it is a paragraph break
            while i < n and s[i] in " \t\r":
                i += 1
        return i

    def line(self, off: int) -> int:
        return self.lm.line(off)

    def error(self, msg: str, off: int) -> None:
        self.info.errors.append((msg, self.line(off)))

    # -- main loop
    def run(self) -> SourceInfo:
        self.scan(0, len(self.s))
        self.info.stream = apply_ligatures(self.info.stream, self.info.ligatures)
        push = 1 if any(k == "@heading" and p == "chapter" for _, k, p in self.info.marks) else 0
        self.info.marks = [(o, k, str(HEADING_LEVEL[p] + (push if p != "chapter" else 0)) if k == "@heading" else p)
                           for o, k, p in self.info.marks]
        joined = "".join(self.buf)
        for m in WORD_RE.finditer(joined):
            off = self.buf_off[m.start()]
            self.info.words[self.line(off)][nfc(m.group())] += 1
        for name, off in self.env_stack:
            self.error(f"Το περιβάλλον {name} δεν κλείνει", off)
        self.info.tabulars.sort(key=lambda t: t.begin_line)
        self.info.containers.sort(key=lambda c: c.begin)
        return self.info

    def scan(self, a: int, b: int, index_mode: bool = False) -> None:
        s = self.s
        i = a
        while i < b:
            c = s[i]
            if c == "%":
                # a comment eats its end of line and the next line's leading spaces
                i = self.comment(i, b)
                continue
            if c == "\\":
                m = CMD_RE.match(s, i)
                if m is None:
                    i += 1
                    continue
                try:
                    i = self.control(m, i, index_mode)
                except LatexError as e:
                    # report and go on: the rest of the source must still be analysed
                    self.error(f"{m.group()}: {e}", e.pos)
                    i = m.end()
                continue
            if c == "$":
                if s.startswith("$$", i):
                    i = self.math(i + 2, s.find("$$", i + 2), 2, i, mode="display")
                else:
                    i = self.math(i + 1, find_math_end(s, i + 1), 1, i)
                continue
            if c in "{}":
                self.sep()
                i += 1
                continue
            if c == "~":
                self.add(" ", i)
                i += 1
                continue
            if c == "&" and self.open_tabular:
                self.space()                # cell separator, not text
                if self.shape_stack:
                    self.shape_stack[-1][1][-1].append(False)
                self.pending_hb |= HB_CELL
                i += 1
                continue
            if index_mode and c == "|":
                j = i + 1
                while j < b and s[j].isalpha():
                    j += 1
                self.sep()
                i = j
                continue
            if index_mode and c == '"' and i + 1 < b:
                self.add(s[i + 1], i + 1)
                i += 2
                continue
            self.add(c, i)
            i += 1

    def comment(self, i: int, b: int) -> int:
        """Skip the comment at ``s[i] == '%'``; record it when TeX joins the two lines."""
        s = self.s
        e = eol(s, i)
        k = e + 1
        while k < b and s[k] in " \t\r":
            k += 1
        keep = k >= b or s[k] == "\n"             # next line is blank: \par, the newline must stay
        joins = self.info.comment_joins
        joined = s[self.lm.start(self.line(i)):i].strip() != "" or (bool(joins) and joins[-1].end == i)
        if joined and e < len(s):
            joins.append(CommentJoin(i, e if keep else k, self.line(i), keep))
        self.nl = 1                         # the comment ate the line end, which still ends the line
        return k

    def control(self, m: re.Match, i: int, index_mode: bool) -> int:
        """Handle the control sequence matched at ``i``; return the next index."""
        s = self.s
        if m.group(1):
            name, j = m.group(1), m.end()
            if name == "begin":
                return self.begin(i, j)
            if name == "end":
                return self.end(i, j)
            return self.command(name, i, j, index_mode)
        ch, j = m.group(3), m.end()
        if ch == "[":
            return self.math(j, s.find("\\]", j), 2, i, mode="display")
        if ch == "(":
            return self.math(j, s.find("\\)", j), 2, i)
        if ch in ACCENTS:
            return self.accent(ch, j, i)
        if ch == "\\":
            self.space()
            if self.open_tabular:
                self.pending_hb = (self.pending_hb & ~HB_CELL) | HB_ROW     # cells left empty at the row end start nothing
                if self.shape_stack:
                    self.shape_stack[-1][1].append([False])
            else:
                self.pending_hb |= HB_BRK
            # like LaTeX's \@ifnextchar, look past spaces for * and [..]
            k = skip_ws(s, j)
            if s[k:k + 1] == "*":
                j = k + 1
                k = skip_ws(s, j)
            if s[k:k + 1] == "[":
                _, _, e = read_opt(s, k)
                self.info.skip_spans.append((k, e))
                return e
            return j
        if ch in " \t\n" and self.kind == "text":
            self.info.control_spaces.append(i)
        t = SINGLE_TEXT.get(ch, " ")
        if ch == ",":
            self.sep()
            self.add(" ", i, end=j)        # thin space: Pandoc keeps U+2006
        elif ch == "-":
            self.sep()
            self.add("­", i, end=j)        # discretionary hyphen: Pandoc keeps U+00AD
        elif t == " ":
            self.space()
        elif t:
            self.add(t, i, end=j)
        return j

    def math(self, a: int, k: int, dlen: int, start: int, whole: bool = False, mode: str = "inline") -> int:
        """Math from ``a`` to ``k``; ``whole``: the formula includes its delimiters
        (environments: ``\\begin{align}`` decides the layout of the formula)."""
        if k < 0:
            self.error("Μαθηματικά που δεν κλείνουν", start)
            return len(self.s)
        self.info.math_spans.append((start, k + dlen))
        cleaned = MATH_CMD_RE.sub(lambda m: " " * len(m.group()), self.s[a:k])
        self.sep()
        for off, ch in enumerate(cleaned):
            self.buf.append(ch)
            self.buf_off.append(a + off if ch != " " else -1)
        if self.kind != "index":
            # Α3: the two ends of the formula are zero-width markers, so a formula split in two
            # or two formulas merged into one do not give the same sequence
            self.mark(start, "@math[", mode)
            self.mark(k + dlen, "@math]", mode)     # after the closing delimiter (first at a tie)
            # whitespace between two characters of the formula is kept (it is printed inside
            # \text{..} and separates a control word from a letter); the text-level whitespace
            # before the formula belongs to its first character
            first, w = True, False
            for off in (range(start, k + dlen) if whole else range(a, k)):
                ch = self.s[off]
                if ch.isspace():
                    w = w or not first
                    continue
                if not first:
                    self.pending_ws = self.pending_brk = w
                self.emit(ch, off, off + 1, "math", mode)
                first, w = False, False
            if not first:
                self.pending_ws = self.pending_brk = False
        self.sep()
        return k + dlen

    def accent(self, ch: str, j: int, i: int) -> int:
        s = self.s
        j = accent_arg_start(s, j)
        if s[j:j + 1] == "{":
            a, b, k = read_group(s, j)
            base = s[a:b]
        else:
            k = j + 1
            base = s[j:k]
        text = accented(ch, base)
        if text:
            self.add(text, i, end=k)
        return k

    def command(self, name: str, i: int, j: int, index_mode: bool) -> int:
        s = self.s
        cls, spec = self.p.command(name)
        line = self.line(i)
        if name == "@":
            return j                    # a control symbol, not a control word: the space after it is kept
        self.info.commands.append((cls or "unknown", name, line))
        self.sep()
        if name == "verb":
            return self.verb(i, j, line)
        # what precedes the command, for the marker it may yield (see MarkState)
        at = MarkState(self.pending_ws, self.pending_hb,
                       any(n.rstrip("*") == "figure" for n, _ in self.env_stack))
        if cls == "space" or (cls == "layout" and name in SPACING_LAYOUT):
            self.space()
        if name == "item":
            self.pending_hb |= HB_ITEM
            if self.list_stack:
                self.info.lists[self.list_stack[-1]].items += 1
        elif name == "par":
            self.pending_hb |= HB_PAR
        elif name in ("newline", "linebreak"):
            self.pending_hb |= HB_BRK
        elif name in HEADING_LEVEL:
            self.pending_hb |= HB_ENV
            self.mark(i, "@heading", name)
        if cls == "definition":
            k = skip_ws(s, j)
            target = ""
            if s.startswith("\\", k):
                m = _match_cmd(s, k)
                target, k = s[k:m.end()].strip(), m.end()
            elif s[k:k + 1] == "{":
                a0, b0, k = read_group(s, k)
                target = s[a0:b0].strip()
            k2 = skip_ws(s, k)
            while s[k2:k2 + 1] == "[":
                _, _, k = read_opt(s, k2)
                k2 = skip_ws(s, k)
            if name in TEX_DEFS and s[k2:k2 + 1] != "{":
                # TeX parameter text (#1, (#1,#2), ...) runs up to the body's "{"
                k2 = s.find("{", k2)
                if k2 < 0:
                    raise LatexError("λείπει το σώμα του ορισμού", j)
            if s[k2:k2 + 1] == "{":
                a1, b1, k = read_group(s, k2)
                if target == "\\thefootnote":
                    # round 3, DIFF-1: \renewcommand\thefootnote{} makes the next notes unnumbered
                    self.thefootnote_empty = s[a1:b1].strip() == ""
            self.info.skip_spans.append((j, k))
            return k
        try:
            args, k = read_args(s, j, spec, verbatim=name == "url")
        except LatexError as e:
            self.error(f"\\{name}: {e}", i)
            return j
        if name in self.p.strip:
            self.info.strip_spans.append((i, k))
        for arg in args:
            if arg.kind in "om":
                self.info.skip_spans.append((arg.start, arg.end))
            else:
                if cls == "custom":
                    self.info.raw_spans.append((arg.start, arg.end))
                if name == "url":
                    # \url prints its argument verbatim (no ligatures, ~ is a tilde; \% prints %)
                    self.url_text(arg)
                    self.sep()
                    continue
                if name == "caption":
                    self.pending_hb |= HB_ENV
                note = name in ("footnote", "footnotetext") and arg.kind == "M"
                if note:
                    self.info.mark_state[(arg.start, "@note[")] = at
                    if name == "footnote":
                        # the footnote mark prints: what preceded it is its own (like a character's)
                        self.pending_hb = HB_NOTE
                        self.mark(arg.start, "@note[")
                        self.info.notes.append(True)
                    else:
                        # round 3, DIFF-1: \footnotetext after \renewcommand\thefootnote{} is a note
                        # without a mark in the text (numbered=false); its start prints nothing
                        if not self.thefootnote_empty:
                            self.error("\\footnotetext χωρίς κενό \\thefootnote: δεν υποστηρίζεται", i)
                        self.pending_hb |= HB_NOTE
                        self.mark(arg.start, "@note[", "unnumbered")
                        self.info.notes.append(False)
                        self.info.footnotetext_spans.append((i, j))
                saved = self.kind
                if name == "index":
                    self.kind = "index"
                self.scan(arg.start, arg.end, index_mode or name == "index")
                self.kind = saved
                self.sep()
                if note:
                    # TeX prints the note apart from the text: a space before the closing brace
                    # does not separate the text that follows
                    self.mark(arg.end, "@note]")
                    self.pending_hb &= ~HB_NOTE
                    self.pending_ws = False
        if name in HEADING_LEVEL or name == "caption":
            self.pending_hb |= HB_ENV
        if name == "href" and args and args[0].kind == "m":
            self.mark(i, "@link", unescape_url(s[args[0].start:args[0].end].strip()))
            self.info.mark_state[(i, "@link")] = at
            text = next((a for a in args if a.kind == "M"), None)
            if text is not None:
                self.mark(text.end, "@link/")          # Α5: where the link text ends
        if name == "index" and len(args) == 2:
            self.info.indexes.append(IndexEntry(s[args[0].start:args[0].end].strip(),
                                                s[args[1].start:args[1].end], line,
                                                args[1].start, args[1].end, at))
        elif name in REF_COMMANDS and args:
            top = self.env_stack[-1] if self.env_stack else None
            # Pandoc makes a \label that follows its \caption directly the id of the figure
            after_caption = self.caption_end >= 0 and skip_ws(s, self.caption_end) == i
            fb = top[1] if name == "label" and top and top[0].rstrip("*") == "figure" and after_caption else -1
            if name == "label" and after_caption and fb < 0 and "\n" not in s[self.caption_end:i]:
                # Β1: on the caption's own line (no line marker between) Pandoc makes the label the
                # id of the table around it, and the builder writes it right after the table
                fb = next((off for n, off in reversed(self.env_stack) if n.rstrip("*") == "table"), -1)
            if (name == "label" and self.heading_end >= 0 and self.heading_cmd in E1C_HEADINGS
                    and heading_label_gap_ok(s[self.heading_end:i])):
                # E1c: Pandoc makes the \label that follows a heading (blanks, one line end,
                # comments between) the heading's id, and the builder writes it inside the
                # heading: it belongs there.  preprocess keeps line markers out of the gap.
                at = MarkState(at.ws, 0, at.fig)
                self.info.heading_labels.append((self.heading_end, i))
            self.info.refs.append(RefEntry(name, s[args[0].start:args[0].end].strip(), line, i, fb, at))
            if name != "label":
                # \ref prints a number: what preceded it is its own (like a character's)
                self.pending_ws = False
                self.pending_hb = 0
        if name in TEXT_COMMANDS:
            self.add(TEXT_COMMANDS[name], i, end=k)
        if cls == "layout" and name in SPACING_LAYOUT and self.kind == "text":
            self.info.spacing_spans.append((i, k))
        if k == j:
            k = self.swallow(k)
        if name == "includegraphics":
            opts = next((s[a.start:a.end] for a in args if a.kind == "o"), None)
            path = next((s[a.start:a.end] for a in args if a.kind == "m"), "")
            self.info.graphics.append(Graphic(path.strip(), opts, line, i, at))
            # the picture prints: what preceded it is its own (like a character's)
            self.pending_ws = False
            self.pending_hb = 0
        elif name in HEADING_LEVEL:
            self.heading_end = k
            self.heading_cmd = name
        elif name == "caption":
            self.caption_end = k
            self.info.captions.append(line)
            self.info.caption_args.append([(a.start, a.end) for a in args if a.kind in "OM"])
            fl = next((off for n, off in reversed(self.env_stack) if FLOAT_ENV_RE.search(n.rstrip("*"))), None)
            if fl is None:
                self.info.caption_floats.append((-1, -1))
            else:
                self.info.caption_floats.append((fl, -1))
                self.float_captions.setdefault(fl, []).append(len(self.info.caption_floats) - 1)
        return k

    def url_text(self, arg: Arg) -> None:
        text, kind = self.s[arg.start:arg.end], "url" if self.kind == "text" else self.kind
        k = 0
        while k < len(text):
            off = arg.start + k
            if text[k] == "\\" and k + 1 < len(text) and text[k + 1] in URL_ESCAPABLE:
                self.add(text[k + 1], off, kind, end=off + 2)
                k += 2
            else:
                self.add(text[k], off, kind)
                k += 1

    def verb(self, i: int, j: int, line: int) -> int:
        r"""``\verb<d>text<d>`` / ``\verb*<d>text<d>``: no TeX interpretation inside."""
        s = self.s
        star = s[j - 1] == "*"                  # CMD_RE already consumed a ``*`` after the name
        k = j
        if k >= len(s) or s[k] in " \t\r\n":
            raise LatexError("λείπει ο οριοθέτης", i)
        e = s.find(s[k], k + 1)
        nl = s.find("\n", k + 1)
        if e < 0 or 0 <= nl < e:
            raise LatexError("δεν κλείνει στην ίδια γραμμή", i)
        text = s[k + 1:e]
        if self.kind != "index":
            self.mark(i, "@verb")                   # Α6: its place, even when it holds only blanks
        self.add(text, k + 1, kind="code")
        self.info.verbs.append(Verb(i, e + 1, k + 1, line, star, text))
        self.sep()
        return e + 1

    def begin(self, i: int, j: int) -> int:
        s = self.s
        line = self.line(i)
        k = skip_ws(s, j)
        if s[k:k + 1] != "{":
            self.error("\\begin χωρίς όνομα περιβάλλοντος", i)
            return j
        a, b, k = read_group(s, k)
        name = s[a:b].strip()
        env = self.p.env(name)
        cls = env["class"] if env else None
        self.info.commands.append(("env:" + (cls or "unknown"), name, line))
        self.sep()
        self.pending_hb |= HB_ENV
        if cls == "tabular":
            self.mark(i, "@table")
        if cls == "verbatim":
            endtok = "\\end{" + name + "}"
            e = s.find(endtok, k)
            if e < 0:
                self.error(f"Το περιβάλλον {name} δεν κλείνει", i)
                return len(s)
            opts, k2 = None, k
            if "o" in env.get("args", "") and s[k:k + 1] == "[":
                oa, ob, k2 = read_opt(s, k)
                opts = s[oa:ob]
                self.info.skip_spans.append((oa, ob))
            line_end, rest = eol(s, k2), k2
            while rest < line_end and s[rest] in " \t\r":
                rest += 1
            if rest < min(line_end, e):
                # LaTeX engines disagree on this text (verbatim prints it, listings
                # drops it): keep it so nothing is lost, and let a human decide.
                self.error(f"Κείμενο στη γραμμή του \\begin{{{name}}}: ελέγξτε αν τυπώνεται", i)
                cstart = rest
            else:
                cstart = min(line_end + 1, e)
            self.sep()
            self.mark(i, "@code")                   # Α6: its place, even when it holds only blanks
            self.add(s[cstart:e], cstart, kind="code")
            self.sep()
            self.info.verbatims.append(Verbatim(
                name, i, line, opts, cstart, self.line(cstart), e, e + len(endtok), self.line(e)))
            self.pending_hb |= HB_ENV
            return e + len(endtok)
        if cls == "math":
            endtok = "\\end{" + name + "}"
            e = s.find(endtok, k)
            # the span must include \end{...}, or a line marker lands inside the math
            return self.math(k, e, len(endtok), i, whole=True, mode="display")
        self.env_stack.append((name, i))
        try:
            args, k = read_args(s, k, env.get("args", "") if env else "")
        except LatexError as ex:
            self.error(f"\\begin{{{name}}}: {ex}", i)
            if name in LIST_ENVS:
                self.info.lists.append(ListEnv(LIST_ENVS[name], i, line, None))
                self.mark(i, "@list", LIST_ENVS[name])
            return k
        if name in LIST_ENVS:
            # Α7: the optional argument (label=\thechapter.\arabic{*}, (a) ...) sets what the items
            # print as their numbers; Pandoc drops it, the canonical list keeps it as "options"
            opts = next((s[a.start:a.end] for a in args if a.kind == "o"), None)
            self.info.lists.append(ListEnv(LIST_ENVS[name], i, line, opts))
            self.list_stack.append(len(self.info.lists) - 1)
            self.mark(i, "@list", list_payload(LIST_ENVS[name], opts))
        title = None
        for arg in args:
            if arg.kind in "om":
                self.info.skip_spans.append((arg.start, arg.end))
            else:
                if title is None:
                    title = (arg.start, arg.end)
                self.scan(arg.start, arg.end)
                self.sep()
        if cls == "tabular":
            self.open_tabular.append((line, k))
            self.info.table_shapes.append([])
            self.shape_stack.append((len(self.info.table_shapes) - 1, [[False]]))
        elif cls == "container":
            self.open_containers.append(Container(name, env.get("element", name), i, k, line, title))
        elif cls == "layout":
            self.info.layout_env_spans.append((i, k))      # \begin{small}: blanked before Pandoc
        self.pending_hb |= HB_ENV
        return k

    def end(self, i: int, j: int) -> int:
        s = self.s
        k = skip_ws(s, j)
        if s[k:k + 1] != "{":
            return j
        a, b, k = read_group(s, k)
        name = s[a:b].strip()
        self.sep()
        was_open = any(n == name for n, _ in self.env_stack)
        self.close_env(name, i)
        env = self.p.env(name)
        cls = env["class"] if env else None
        self.pending_hb |= HB_ENV
        if cls == "layout" and was_open:
            self.info.layout_env_spans.append((i, k))      # \end{small}: blanked before Pandoc
        if was_open:
            if name in LIST_ENVS:
                self.mark(i, "@list/", LIST_ENVS[name])
                if self.list_stack:
                    self.list_stack.pop()
            elif cls == "tabular":
                self.mark(i, "@table/")
                self.pending_hb &= ~(HB_ROW | HB_CELL)     # the last \\ ends the table, not a row
        if cls == "tabular" and self.shape_stack:
            idx, rows = self.shape_stack.pop()
            if len(rows) > 1 and rows[-1] == [False]:
                rows.pop()                                  # the last \\ ends the table, not a row
            self.info.table_shapes[idx] = rows
        if cls == "tabular" and self.open_tabular:
            bline, body = self.open_tabular.pop()
            self.info.tabulars.append(Tabular(bline, self.line(i), tabular_rows(s, body, i, self.lm)))
            tb = next((off for n, off in reversed(self.env_stack) if n.rstrip("*") == "table"), None)
            if tb is not None:
                self.info.table_tab_ends[tb] = k
        elif cls == "container" and self.open_containers:
            c = self.open_containers.pop()
            c.end, c.end_after, c.end_line = i, k, self.line(i)
            self.info.containers.append(c)
        return k


    def close_env(self, name: str, i: int) -> None:
        """Match ``\\end{name}`` against the open environments and report mismatches."""
        if name not in (n for n, _ in self.env_stack):
            self.error(f"\\end{{{name}}} χωρίς αντίστοιχο \\begin{{{name}}}", i)
            return
        while self.env_stack:
            open_name, off = self.env_stack.pop()
            if open_name.rstrip("*") in ("figure", "table"):
                self.info.float_ends[off] = i
            for k in self.float_captions.pop(off, ()):
                self.info.caption_floats[k] = (off, i)
            if open_name == name:
                return
            self.error(f"Το περιβάλλον {open_name} δεν κλείνει (κλείνει πρώτα το {name})", off)


_ROW_NOISE = re.compile(r"\\(?:hline|toprule|midrule|bottomrule)(?![A-Za-z])|\\cline\s*\{[^}]*\}|%[^\n]*")


def tabular_rows(s: str, a: int, b: int, lm: LineMap) -> list[int]:
    """Source line of every non-empty row of a tabular body."""
    segments, depth, start, i = [], 0, a, a
    while i < b:
        c = s[i]
        if c == "%":
            i = eol(s, i)
            continue
        if c == "\\":
            if s.startswith("\\\\", i) and depth == 0:
                segments.append((start, i))
                i += 2
                if s[i:i + 1] == "[":
                    _, _, i = read_opt(s, i)
                start = i
                continue
            i += 2
            continue
        if c == "{":
            depth += 1
        elif c == "}":
            depth -= 1
        i += 1
    segments.append((start, b))
    rows = []
    for x, y in segments:
        cleaned = _ROW_NOISE.sub(lambda m: " " * len(m.group()), s[x:y])
        m = re.search(r"\S", cleaned)
        if m:
            rows.append(lm.line(x + m.start()))
    return rows


def analyze(text: str, policy: Policy) -> SourceInfo:
    return _Analyzer(text, policy).run()


# --------------------------------------------------------------------------- snippets

FORMAT_TAGS = {
    "textit": "emph", "emph": "emph", "textbf": "strong", "texttt": "code",
    "textsc": "smallcaps", "underline": "u", "textsuperscript": "sup",
    "textsubscript": "sub", "textrm": None, "textnormal": None, "textup": None, "textsf": None,
    "mbox": None,       # prints its argument (Pandoc keeps \mbox raw under raw_tex; round 3, DIFF-1)
}
DECL_TAGS = {
    "ttfamily": "code", "tt": "code", "bf": "strong", "bfseries": "strong",
    "it": "emph", "itshape": "emph", "em": "emph", "scshape": "smallcaps",
    "rm": None, "normalfont": None, "sffamily": None, "sf": None, "mdseries": None, "upshape": None,
}
REF_KINDS = {"ref", "pageref", "eqref"}


def _last_lang(events: list[tuple], default: str) -> str:
    for ev in reversed(events):
        if ev[0] == "lang":
            return ev[1]
    return default


def convert_snippet(s: str, policy: Policy, lang: str) -> list[tuple] | None:
    """Convert a raw LaTeX fragment into builder events.

    Returns ``None`` when the fragment contains anything we do not understand,
    so the caller can report it instead of converting it half-way.
    """
    events: list[tuple] = []
    frames: list[dict] = [{"tags": 0, "lang": lang}]
    cur = {"lang": lang}
    i, n = 0, len(s)
    text: list[str] = []

    def flush():
        if text:
            t = re.sub(r"\s+", " ", "".join(text))
            if t:
                events.append(("text", t))
            text.clear()

    def set_lang(code):
        if code != cur["lang"]:
            flush()
            cur["lang"] = code
            events.append(("lang", code))

    def close_frame():
        fr = frames.pop()
        flush()
        for _ in range(fr["tags"]):
            events.append(("close",))
        set_lang(fr["lang"])

    try:
        while i < n:
            c = s[i]
            if c == "%":
                i = eol(s, i)
                continue
            if c == "{":
                flush()
                frames.append({"tags": 0, "lang": cur["lang"]})
                i += 1
                continue
            if c == "}":
                if len(frames) == 1:
                    return None
                close_frame()
                i += 1
                continue
            if c == "~":
                text.append("\u00a0")
                i += 1
                continue
            if c == "$":
                flush()
                if s.startswith("$$", i):
                    k = s.find("$$", i + 2)
                    if k < 0:
                        return None
                    events.append(("math", "display", s[i + 2:k]))
                    i = k + 2
                else:
                    k = find_math_end(s, i + 1)
                    if k < 0:
                        return None
                    events.append(("math", "inline", s[i + 1:k]))
                    i = k + 1
                continue
            if c != "\\":
                text.append(c)
                i += 1
                continue
            m = CMD_RE.match(s, i)
            if m is None:
                return None
            if m.group(3) is not None:
                ch = m.group(3)
                i = m.end()
                if ch in ACCENTS:
                    i = accent_arg_start(s, i)
                    if s[i:i + 1] == "{":
                        a, b, i = read_group(s, i)
                        base = s[a:b]
                    else:
                        base, i = s[i:i + 1], i + 1
                    text.append(accented(ch, base))
                elif ch in SINGLE_TEXT:
                    text.append(SINGLE_TEXT[ch])
                else:
                    return None
                continue
            name = m.group(1)
            j = m.end()
            # a control word swallows the spaces after it
            k = j
            while k < n and s[k] in " \t\r\n":
                k += 1
            cls, spec = policy.command(name)
            if name in policy.switches:
                set_lang(policy.switches[name])
                i = k
            elif name in policy.wrappers:
                args, i = read_args(s, j, "M")
                flush()
                saved = cur["lang"]
                set_lang(policy.wrappers[name])
                sub = convert_snippet(s[args[0].start:args[0].end], policy, cur["lang"])
                if sub is None:
                    return None
                events.extend(sub)
                cur["lang"] = _last_lang(sub, cur["lang"])
                set_lang(saved)
            elif name == "index":
                args, i = read_args(s, j, "mM")
                flush()
                events.append(("index", s[args[0].start:args[0].end].strip(), s[args[1].start:args[1].end]))
            elif name == "label":
                args, i = read_args(s, j, "m")
                flush()
                events.append(("anchor", s[args[0].start:args[0].end].strip()))
            elif name in REF_KINDS:
                args, i = read_args(s, j, "m")
                flush()
                events.append(("xref", name, s[args[0].start:args[0].end].strip()))
            elif name == "url":
                args, i = read_args(s, j, "M", verbatim=True)
                flush()
                events.append(("url", s[args[0].start:args[0].end]))
            elif name in FORMAT_TAGS:
                args, i = read_args(s, j, "M")
                flush()
                tag = FORMAT_TAGS[name]
                if tag:
                    events.append(("open", tag))
                saved = cur["lang"]
                sub = convert_snippet(s[args[0].start:args[0].end], policy, saved)
                if sub is None:
                    return None
                events.extend(sub)
                cur["lang"] = _last_lang(sub, saved)
                set_lang(saved)          # a group cannot leak its language switch
                if tag:
                    events.append(("close",))
            elif name in DECL_TAGS:
                i = k
                tag = DECL_TAGS[name]
                if tag:
                    flush()
                    events.append(("open", tag))
                    frames[-1]["tags"] += 1
            elif cls == "layout":
                _, i = read_args(s, j, spec)
                if spec == "":
                    i = k
                flush()
                events.append(("layout", name))
            elif cls == "space":
                text.append(" ")
                i = k
            elif name in ("ldots", "dots"):
                text.append("\u2026")
                i = k
            else:
                return None
        while len(frames) > 1:
            close_frame()
        flush()
        for _ in range(frames[0]["tags"]):
            events.append(("close",))
    except LatexError:
        return None
    return events
