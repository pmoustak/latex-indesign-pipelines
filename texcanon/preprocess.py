r"""Prepare a LaTeX source for Pandoc without changing its content.

Pandoc's LaTeX reader keeps no source positions, so before conversion we inject
plain-text markers ``⟦L123⟧`` at the start of source lines.  They travel through
Pandoc as ordinary text and the builder turns them back into ``src-line``
attributes (and removes them).  Markers are *not* placed where text would
change the meaning: inside verbatim, math, tabular bodies and non-content
arguments (e.g. ``\includegraphics[...]``).  On lines with ``\item`` the marker
goes after ``\item`` (Pandoc drops text that precedes the first item).

Other rewrites (all recorded, none of them touches content):
* verbatim-like environments (``code``, ``lstlisting``...) become ``verbatim``,
  because Pandoc parses unknown environments as raw LaTeX and a ``$`` inside R
  code makes it swallow everything up to the next ``$`` (figures included);
* container environments (``defarea``) become ``⟦BEGIN:k⟧ … ⟦END:k⟧`` paragraphs
  that the builder folds back into one element;
* commands Pandoc renders as stray text (``\cline{3-5}`` → "3-5") are blanked;
* an end-of-line ``%`` (comment + newline + the next line's leading blanks) is removed,
  as TeX does; Pandoc would put a space there (recorded in ``Prepared.comment_joins``);
* ``\verb`` is rewritten to ``\verb|⟦V3⟧|``: the builder takes the exact text from the source;
* the control space ``\ `` becomes ``{} ``: Pandoc reads ``\ `` as a no-break
  space, LaTeX prints an ordinary (breakable) one;
* ``\hspace``, ``\hfill``, ``\phantom``, ``\hphantom`` in text become ``{} `` (decision Δ3):
  Pandoc drops them and the words on either side would fuse.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field

from .latex import Container, Graphic, SourceInfo, Tabular, Verbatim, read_opt

ITEM_RE = re.compile(r"\\item(?![A-Za-z@])")
# a line ending like this continues on the next line (an argument follows): an accent's argument
# too (\'<NL>{e}, round 3 KB-2), or the line marker would land under the accent
ARG_END_RE = re.compile(r"(\}|\]|\\[A-Za-z@]+\*?|\\['`^\"~=.])\s*$")


def marker(line: int) -> str:
    return f"\u27e6L{line}\u27e7"


def verb_token(k: int) -> str:
    return f"\u27e6V{k}\u27e7"


class MarkerCollisionError(ValueError):
    """MARKER_COLLISION: the source already contains our marker characters."""

    def __init__(self, line: int):
        self.line = line
        super().__init__(f"MARKER_COLLISION (\u03b3\u03c1\u03b1\u03bc\u03bc\u03ae {line}): \u03b7 \u03c0\u03b7\u03b3\u03ae \u03c0\u03b5\u03c1\u03b9\u03ad\u03c7\u03b5\u03b9 \u03c4\u03bf\u03c5\u03c2 \u03c7\u03b1\u03c1\u03b1\u03ba\u03c4\u03ae\u03c1\u03b5\u03c2 \u27e6 \u03ae \u27e7, "
                         "\u03c0\u03bf\u03c5 \u03c7\u03c1\u03b7\u03c3\u03b9\u03bc\u03bf\u03c0\u03bf\u03b9\u03b5\u03af \u03b7 \u03bc\u03b5\u03c4\u03b1\u03c4\u03c1\u03bf\u03c0\u03ae \u03c9\u03c2 \u03b4\u03b5\u03af\u03ba\u03c4\u03b5\u03c2\u00b7 \u03b7 \u03bc\u03b5\u03c4\u03b1\u03c4\u03c1\u03bf\u03c0\u03ae \u03b8\u03b1 \u03ad\u03c3\u03c0\u03b1\u03b6\u03b5 \u03bb\u03ac\u03b8\u03bf\u03c2 \u03c4\u03b1 \u03c4\u03bc\u03ae\u03bc\u03b1\u03c4\u03b1")


class PreprocessOverlapError(ValueError):
    """PREPROCESS_OVERLAP: two rewrites of preprocess cover overlapping source ranges (R3)."""

    def __init__(self, line: int):
        self.line = line
        super().__init__(f"PREPROCESS_OVERLAP (γραμμή {line}): δύο αντικαταστάσεις πριν από το Pandoc "
                         "επικαλύπτονται· η μετατροπή θα αλλοίωνε το κείμενο")


def check_markers(text: str) -> None:
    """Refuse a source that contains the marker characters (before Pandoc, before anything else)."""
    for ch in ("\u27e6", "\u27e7"):
        k = text.find(ch)
        if k >= 0:
            raise MarkerCollisionError(text.count("\n", 0, k) + 1)


@dataclass
class Prepared:
    text: str
    verbatims: list[Verbatim]
    tabulars: list[Tabular]
    graphics: list[Graphic]
    containers: list[Container]
    captions: list[int]
    unmarked_lines: list[int] = field(default_factory=list)
    # every end-of-line ``%`` removed before Pandoc: {line, start, end, removed, keep_break}
    comment_joins: list[dict] = field(default_factory=list)


def _inside(spans: list[tuple[int, int]], off: int, inclusive_start: bool = False) -> bool:
    for a, b in spans:
        if (a <= off if inclusive_start else a < off) and off < b:
            return True
    return False


def _plan(info: SourceInfo) -> tuple[list[tuple[int, int, str]], list[int], list[dict]]:
    """The edits (start, end, replacement), the unmarked lines and the comment-join log."""
    s = info.text
    edits: list[tuple[int, int, str]] = []

    for a, b in info.strip_spans:
        edits.append((a, b, re.sub(r"[^\n]", " ", s[a:b])))
    for off in info.control_spaces:
        # "\ " is an ordinary interword space; Pandoc would emit a no-break space.
        # "{}" keeps the space after a control word without changing what prints.
        if not _inside(info.raw_spans, off, inclusive_start=True):
            edits.append((off, off + 1, "{}"))
    for a, b in info.spacing_spans:
        # decision Δ3: \hspace / \hfill / \phantom / \hphantom print a gap between the words;
        # Pandoc drops them, so they become one space ("{}" ends a control word before them)
        edits.append((a, b, " " if _inside(info.raw_spans, a, inclusive_start=True) else "{} "))
    for a, b in info.footnotetext_spans:
        # round 3, DIFF-1: Pandoc does not know \footnotetext; as \footnote it gives a note node,
        # which the builder marks numbered=false (the analyzer's info.notes)
        edits.append((a, b, "\\footnote"))
    for a, b in info.layout_env_spans:
        # round 3, DIFF-1: \begin{small} / \end{small} print nothing; Pandoc would keep the whole
        # environment raw.  "{}" (not "") so that no blank line, and no \par, appears in its place
        edits.append((a, b, "{}"))
    for v in info.verbatims:
        edits.append((v.begin, v.content_start, "\\begin{verbatim}\n"))
        edits.append((v.end, v.end_after, "\\end{verbatim}"))
    for k, v in enumerate(info.verbs):
        edits.append((v.start, v.end, "\\verb|" + verb_token(k) + "|"))
    for k, c in enumerate(info.containers):
        title = s[c.title[0]:c.title[1]] if c.title else ""
        if c.title:
            # 2\u03b2 (c05:1105): the rewrites inside the title (control space, \verb, \hspace ...) are
            # applied to the copy, and leave the main list (they would overlap the copy)
            ta, tb = c.title
            inner = [e for e in edits if e[1] > e[0] and ta <= e[0] and e[1] <= tb]
            if inner:
                title = apply_edits(title, [(a - ta, b - ta, r) for a, b, r in inner])
                edits = [e for e in edits if e not in inner]
        edits.append((c.begin, c.begin_after,
                      f"\n\n\u27e6BEGIN:{k}\u27e7\n\n\u27e6TITLE:{k}\u27e7{marker(c.begin_line)}{title}\n\n"))
        edits.append((c.end, c.end_after, f"\n\n\u27e6END:{k}\u27e7\n\n"))

    no_mark: list[tuple[int, int]] = []
    no_mark += [(v.begin, v.end_after) for v in info.verbatims]
    no_mark += info.math_spans
    no_mark += [(info.lines.start(t.begin_line), info.lines.start(t.end_line) + 1) for t in info.tabulars]
    skip = info.skip_spans + info.raw_spans

    lines = s.split("\n")
    unmarked: list[int] = []
    prev = ""
    for no, text in enumerate(lines, 1):
        start = info.lines.start(no)
        stripped = text.strip()
        if not stripped or stripped.startswith("%"):
            continue
        if _inside(no_mark, start) or _inside(skip, start, inclusive_start=True):
            unmarked.append(no)
            prev = text
            continue
        if stripped[0] in "{[" and ARG_END_RE.search(prev):
            unmarked.append(no)          # continuation of a previous command's arguments
            prev = text
            continue
        m = ITEM_RE.search(text)
        if m and "%" not in text[:m.start()]:
            pos = m.end()
            k = pos
            while k < len(text) and text[k] in " \t":
                k += 1
            if text[k:k + 1] == "[":
                try:
                    _, _, pos = read_opt(text, k)
                except Exception:
                    pass
            edits.append((start + pos, start + pos, marker(no)))
        else:
            edits.append((start, start, marker(no)))
        prev = text

    # end-of-line "%": TeX drops the comment, the newline and the next line's leading blanks
    others = [(a, b) for a, b, _ in edits if b > a]
    joins = [j for j in info.comment_joins
             if not any(a < j.end and j.start < b for a, b in others)]
    for j in joins:
        if j.keep_break:
            continue
        # the next line continues this one: its marker (if it had one) moves behind the removed text
        moved = [e for e in edits if e[0] == e[1] and j.start < e[0] <= j.end and e[2].startswith("⟦L")]
        edits = [e for e in edits if e not in moved]
        edits += [(j.end, j.end, e[2]) for e in moved]
    for j in joins:
        edits.append((j.start, j.end, ""))
    log = [{"line": j.line, "start": j.start, "end": j.end, "removed": s[j.start:j.end],
            "keep_break": j.keep_break} for j in joins]

    # E1c: no line marker between a heading and its \label, so that Pandoc makes the label the
    # heading's id (the builder then writes it inside the heading)
    for a, b in info.heading_labels:
        edits = [e for e in edits if not (e[0] == e[1] and a < e[0] <= b)]

    # an insertion strictly inside a replaced range would corrupt it: drop it
    replaced = [(a, b) for a, b, _ in edits if b > a]
    edits = [e for e in edits if e[1] > e[0] or not _inside(replaced, e[0])]
    return edits, sorted(set(unmarked)), log


def collect_edits(info: SourceInfo) -> list[tuple[int, int, str]]:
    """The (start, end, replacement) edits preprocess applies to ``info.text``."""
    return _plan(info)[0]


def check_overlaps(s: str, edits: list[tuple[int, int, str]]) -> None:
    """R3: two replacements over overlapping ranges cannot both be applied (the second would cut
    into the first one's output): refuse the source instead of corrupting it silently."""
    spans = sorted((a, b) for a, b, _ in edits if b > a)
    for (a1, b1), (a2, b2) in zip(spans, spans[1:]):
        if a2 < b1:
            raise PreprocessOverlapError(s.count("\n", 0, a2) + 1)


def apply_edits(s: str, edits: list[tuple[int, int, str]]) -> str:
    """Apply non-overlapping edits in one pass (pieces + join).  Same result as applying them
    right to left sorted by (start, end): at one offset the insertions come first, the one
    listed last in front, then the replacement."""
    order = sorted(range(len(edits)), key=lambda k: (edits[k][0], edits[k][1], -k))
    pieces, pos = [], 0
    for k in order:
        a, b, rep = edits[k]
        pieces.append(s[pos:a])
        pieces.append(rep)
        pos = max(pos, b)
    pieces.append(s[pos:])
    return "".join(pieces)


def preprocess(info: SourceInfo) -> Prepared:
    edits, unmarked, log = _plan(info)
    check_overlaps(info.text, edits)
    out = apply_edits(info.text, edits)
    return Prepared(out, list(info.verbatims), list(info.tabulars), list(info.graphics),
                    list(info.containers), list(info.captions), unmarked, log)
