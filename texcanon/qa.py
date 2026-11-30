"""QA: findings about the source, reported and never repaired.

Every finding is ``{"code","level","kind","file","line","col","text","msg","proposal"?}``.

* ``kind == "editorial"``: the text itself is not final (placeholders, "a/b"
  alternatives).  It stays verbatim; no replacement is ever proposed.
* ``kind == "markup"``: a LaTeX command defect that makes the engine print something
  other than what is written.  A ``proposal`` may change LaTeX commands only (or, for
  LATIN_IN_GREEK, swap a Latin letter for the Greek homoglyph it was meant to be, which
  does not change the printed word).

The levels come from ``[qa.levels]`` in policy.toml.  Source rules need only the
analyzer's ``SourceInfo``; GREEK_IN_ENGLISH also needs the built document.
"""
from __future__ import annotations

import re
import unicodedata

from .latex import FORMAT_TAGS, LatexError, SourceInfo, nfc, read_group, read_opt, skip_ws
from .policy import Policy

KINDS = {
    "PLACEHOLDER": "editorial",
    "SLASH_ALTERNATIVE": "editorial",
    "LATIN_IN_GREEK": "markup",
    "GREEK_IN_ENGLISH": "markup",
    "SWITCH_EATS_SPACE": "markup",
    "INDEX_RANGE": "markup",
    "INDEX_EMPTY": "markup",
    "URL_SPACE": "markup",
    "EMPTY_FORMAT": "markup",
}
DEFAULT_LEVELS = {
    "PLACEHOLDER": "warning", "SLASH_ALTERNATIVE": "warning", "LATIN_IN_GREEK": "warning",
    "GREEK_IN_ENGLISH": "error", "SWITCH_EATS_SPACE": "warning", "INDEX_RANGE": "warning",
    "INDEX_EMPTY": "warning", "URL_SPACE": "warning", "EMPTY_FORMAT": "info",
}

GREEK = "\u0370-\u03ff\u1f00-\u1fff"
SLASH_RE = re.compile(f"[{GREEK}]+(?: ?/ ?[{GREEK}]+)+")
GREEK_CHAR_RE = re.compile(f"[{GREEK}]")
HOMOGLYPHS = {"A": "Α", "B": "Β", "E": "Ε", "Z": "Ζ", "H": "Η", "I": "Ι", "K": "Κ", "M": "Μ",
              "N": "Ν", "O": "Ο", "P": "Ρ", "T": "Τ", "Y": "Υ", "X": "Χ", "o": "ο", "v": "ν"}
SWITCH_RE = re.compile(r"(?<=[^\s{(\[\\])\\(gr|en)(?![A-Za-z@])([ \t\r\n]+)(?=[^\W\d_])")
INDEX_RE = re.compile(r"\\index(?![A-Za-z@])\s*\{")
URL_RE = re.compile(r"\\(url|href)(?![A-Za-z@])\s*\{")
CAPTION_RE = re.compile(r"\\caption(?![A-Za-z@])\s*\[")
EMPTY_FORMAT_RE = re.compile(
    r"\\(" + "|".join(sorted(FORMAT_TAGS, key=len, reverse=True)) + r")(?![A-Za-z@])\s*\{\}")
RANGE_RE = re.compile(r"\|([()])")


def _blank(chars: list[str], a: int, b: int) -> None:
    for i in range(max(a, 0), min(b, len(chars))):
        if chars[i] not in "\r\n":
            chars[i] = " "


def _mask(info: SourceInfo) -> str:
    """The source with verbatim bodies, math and comments blanked (same offsets)."""
    chars = list(info.text)
    for v in info.verbatims:
        _blank(chars, v.content_start, v.end)
    for a, b in info.math_spans:
        _blank(chars, a, b)
    s = "".join(chars)
    for m in re.finditer(r"(?<!\\)((?:\\\\)*)%[^\n]*", s):
        _blank(chars, m.start() + len(m.group(1)), m.end())
    return "".join(chars)


class _Ctx:
    def __init__(self, info: SourceInfo, policy: Policy, file: str | None):
        self.info, self.policy, self.file = info, policy, file
        self.out: list[dict] = []
        self.bom = info.text.startswith("\ufeff")

    def pos(self, off: int) -> tuple[int, int]:
        lm = self.info.lines
        line = lm.line(off)
        col = off - lm.start(line) + 1
        if line == 1 and self.bom:
            col = max(col - 1, 1)
        return line, col

    def add(self, code: str, off: int | None, text: str, msg: str, proposal: str | None = None,
            line: int | None = None, col: int | None = None) -> None:
        if off is not None:
            line, col = self.pos(off)
        f = {"code": code,
             "level": self.policy.qa_levels.get(code, DEFAULT_LEVELS[code]),
             "kind": KINDS[code], "file": self.file, "line": line or 1, "col": col or 1,
             "text": text, "msg": msg}
        if proposal is not None:
            f["proposal"] = proposal
        self.out.append(f)


def _text_runs(stream) -> list[list]:
    """Printed text as runs of PChars (kind == "text"); other kinds break a run."""
    runs, cur = [], []
    for c in stream:
        if c.kind == "text":
            cur.append(c)
        elif cur:
            runs.append(cur)
            cur = []
    if cur:
        runs.append(cur)
    return runs


def _spaced(run) -> tuple[str, list]:
    """Text of a run with one space where the source had whitespace, and the PChar of
    every character (None for the inserted spaces)."""
    chars, owners = [], []
    for k, c in enumerate(run):
        if c.ws and k:
            chars.append(" ")
            owners.append(None)
        chars.append(c.ch)
        owners.append(c)
    return "".join(chars), owners


def _phrase_re(ph: str) -> re.Pattern:
    body = r"\s+".join(re.escape(w) for w in ph.split())
    return re.compile(r"(?<![^\W_])" + body + r"(?![^\W_])", re.I)


# --------------------------------------------------------------------------- rules

def _placeholders(cx: _Ctx, mask: str) -> None:
    pats = [(ph, _phrase_re(ph)) for ph in cx.policy.placeholders]
    hits: list[tuple[int, int, str, str]] = []       # (offset, length, matched, placeholder)
    for run in _text_runs(cx.info.stream):
        s, owners = _spaced(run)
        for ph, rx in pats:
            for m in rx.finditer(s):
                o = owners[m.start()]
                hits.append((o.start, m.end() - m.start(), m.group(), ph))
    for a, b in _caption_options(cx, mask):
        for ph, rx in pats:
            for h in rx.finditer(cx.info.text, a, b):
                hits.append((h.start(), h.end() - h.start(), h.group(), ph))
    hits.sort(key=lambda h: (h[0], -h[1]))
    last_end = -1
    for off, ln, text, ph in hits:
        if off < last_end:
            continue                                  # same place, shorter placeholder
        last_end = off + ln
        cx.add("PLACEHOLDER", off, text, f"Κείμενο-placeholder στην πηγή: {text!r}")


def _slash(cx: _Ctx) -> None:
    for run in _text_runs(cx.info.stream):
        s, owners = _spaced(run)
        for m in SLASH_RE.finditer(s):
            cx.add("SLASH_ALTERNATIVE", owners[m.start()].start, m.group(),
                   f"Εναλλακτικές με κάθετο στο κείμενο: {m.group()!r}")


def _script(ch: str) -> str:
    name = unicodedata.name(ch, "")
    return "greek" if name.startswith("GREEK") else "latin" if name.startswith("LATIN") else ""


def _caption_options(cx: _Ctx, mask: str) -> list[tuple[int, int]]:
    """The short title of a caption (square brackets) is not printed next to the long one."""
    spans = []
    for m in CAPTION_RE.finditer(mask):
        try:
            a, b, _ = read_opt(cx.info.text, m.end() - 1)
        except LatexError:
            continue
        spans.append((a, b))
    return spans


def _latin_in_greek(cx: _Ctx, mask: str) -> None:
    opts = _caption_options(cx, mask)

    def in_opt(c) -> bool:
        return any(a <= c.start < b for a, b in opts)

    for run in _text_runs(cx.info.stream):
        word: list = []
        for c in run + [None]:
            if c is not None and c.ch.isalpha() and not (c.ws and word) and not (
                    word and opts and in_opt(c) != in_opt(word[-1])):
                word.append(c)
                continue
            if word:
                _check_word(cx, word)
            word = [c] if c is not None and c.ch.isalpha() else []


def _check_word(cx: _Ctx, word: list) -> None:
    scripts = [_script(c.ch) for c in word]
    if "greek" not in scripts or "latin" not in scripts:
        return
    text = "".join(c.ch for c in word)
    latin = [c.ch for c, sc in zip(word, scripts) if sc == "latin"]
    proposal = None
    if all(ch in HOMOGLYPHS for ch in latin):
        proposal = "".join(HOMOGLYPHS.get(c.ch, c.ch) if sc == "latin" else c.ch
                           for c, sc in zip(word, scripts))
    cx.add("LATIN_IN_GREEK", word[0].start, text,
           f"Λέξη με ελληνικά και λατινικά γράμματα ({''.join(latin)}): {text!r}", proposal)


def _switch_eats_space(cx: _Ctx, mask: str) -> None:
    for m in SWITCH_RE.finditer(mask):
        if re.search(r"\\(?:gr|en)$", mask[:m.start()]):
            continue                                  # nothing printed between the switches
        word_end = m.end()
        while word_end < len(mask) and mask[word_end].isalpha():
            word_end += 1
        snippet = re.sub(r"\s+", " ", cx.info.text[max(m.start() - 12, 0):word_end])
        name = m.group(1)
        cx.add("SWITCH_EATS_SPACE", m.start(), snippet,
               f"Το \\{name} καταπίνει το κενό που ακολουθεί: οι λέξεις κολλάνε στην εκτύπωση",
               f"\\{name}{{}} ")


def _index(cx: _Ctx, mask: str) -> None:
    text = cx.info.text
    state: dict[tuple[str, str], list[int]] = {}      # key -> offsets of currently open ranges
    first_seen: dict[tuple[str, str], str] = {}
    for m in INDEX_RE.finditer(mask):
        try:
            a, b, k = read_group(text, m.end() - 1)
            set_, raw = "", text[a:b]
            k2 = skip_ws(text, k)
            if text[k2:k2 + 1] == "{":
                a2, b2, _ = read_group(text, k2)
                set_, raw = text[a:b].strip(), text[a2:b2]
        except LatexError:
            continue
        rng = RANGE_RE.search(raw)
        base = raw[:raw.index("|")] if "|" in raw else raw
        base = base.strip()
        if not base:
            cx.add("INDEX_EMPTY", m.start(), text[m.start():m.end() + len(raw) + 2].strip(),
                   "Κενό λήμμα ευρετηρίου")
            continue
        if not rng:
            continue
        key = (set_, nfc(base))
        first_seen.setdefault(key, base)
        opened = state.setdefault(key, [])
        if rng.group(1) == "(":
            if opened:
                cx.add("INDEX_RANGE", m.start(), base,
                       f"Εύρος ευρετηρίου «{base}»: ξανανοίγει ενώ είναι ήδη ανοιχτό (από τη γραμμή "
                       f"{cx.pos(opened[-1])[0]})")
                continue                              # the first open stays the open one
            opened.append(m.start())
        elif opened:
            opened.pop()
        else:
            cx.add("INDEX_RANGE", m.start(), base,
                   f"Εύρος ευρετηρίου «{base}»: κλείνει χωρίς να έχει ανοίξει")
    for key, opened in state.items():
        for off in opened:
            cx.add("INDEX_RANGE", off, first_seen[key],
                   f"Εύρος ευρετηρίου «{first_seen[key]}»: ανοίγει και δεν κλείνει")


def _url_space(cx: _Ctx, mask: str) -> None:
    text = cx.info.text
    for m in URL_RE.finditer(mask):
        try:
            a, b, _ = read_group(text, m.end() - 1)
        except LatexError:
            continue
        url = text[a:b]
        if re.search(r"\s", url):
            cx.add("URL_SPACE", m.start(), re.sub(r"\s+", " ", url) if "\n" in url else url,
                   f"Κενό μέσα στη διεύθυνση του \\{m.group(1)}")


def _empty_format(cx: _Ctx, mask: str) -> None:
    for m in EMPTY_FORMAT_RE.finditer(mask):
        cx.add("EMPTY_FORMAT", m.start(), m.group(), f"Κενό όρισμα στο \\{m.group(1)}")


def _walk_text(node, out: list[dict]) -> None:
    if isinstance(node, dict):
        if node.get("t") == "text":
            out.append(node)
        for v in node.values():
            _walk_text(v, out)
    elif isinstance(node, list):
        for v in node:
            _walk_text(v, out)


LATIN_OF = {g: l for l, g in HOMOGLYPHS.items()}
WORD_RE = re.compile(r"[^\W\d_]+")


def _col_in_line(cx: _Ctx, line: int, needle: str) -> int | None:
    text, start = cx.info.text, cx.info.lines.start(line)
    end = text.find("\n", start)
    k = text[start:end if end >= 0 else len(text)].find(needle)
    if k < 0:
        return None
    return k + 1 - (1 if line == 1 and cx.bom else 0)


def _greek_in_english(cx: _Ctx, doc: dict) -> None:
    """Greek letters in an English run.  Two different defects:

    * a Greek homoglyph inside a Latin word ("CΙ", "Νormal"): a typing error; the
      proposal is the Latin letter (same printed word, publisher decision (α));
    * real Greek text after ``\\en`` without ``\\gr``: pdfLaTeX loses letters (every «ο»).
    """
    runs: list[dict] = []
    _walk_text(doc.get("blocks", []), runs)
    for n in runs:
        v = n.get("v", "")
        if n.get("lang") != "en" or not GREEK_CHAR_RE.search(v):
            continue
        line = n.get("src", {}).get("line", 1)
        rest = list(v)
        for w in WORD_RE.finditer(v):
            word = w.group()
            scripts = {_script(ch) for ch in word}
            greek = [ch for ch in word if _script(ch) == "greek"]
            if {"greek", "latin"} <= scripts and all(ch in LATIN_OF for ch in greek):
                cx.add("GREEK_IN_ENGLISH", None, word,
                       f"Ελληνικό γράμμα μέσα σε αγγλική λέξη ({''.join(greek)}): {word!r}",
                       "".join(LATIN_OF.get(ch, ch) for ch in word),
                       line=line, col=_col_in_line(cx, line, word))
                rest[w.start():w.end()] = " " * len(word)
        rest_s = "".join(rest)
        g = GREEK_CHAR_RE.search(rest_s)
        if not g:
            continue
        shown = v.strip()
        cx.add("GREEK_IN_ENGLISH", None, shown if len(shown) <= 80 else shown[:77] + "...",
               "Ελληνικά γράμματα μέσα σε αγγλικό τμήμα (\\en): λείπει \\gr και η γραμματοσειρά "
               "χάνει χαρακτήρες", "add \\gr before the Greek text",
               line=line, col=_col_in_line(cx, line, v[g.start():g.start() + 12]))


# --------------------------------------------------------------------------- entry point

def check(info: SourceInfo, doc: dict | None, policy: Policy, file: str | None = None) -> list[dict]:
    """All findings, sorted by position.  ``doc`` (the built document) may be None:
    GREEK_IN_ENGLISH is then skipped."""
    cx = _Ctx(info, policy, file)
    mask = _mask(info)
    _placeholders(cx, mask)
    _slash(cx)
    _latin_in_greek(cx, mask)
    _switch_eats_space(cx, mask)
    _index(cx, mask)
    _url_space(cx, mask)
    _empty_format(cx, mask)
    if doc is not None:
        _greek_in_english(cx, doc)
    cx.out.sort(key=lambda f: (f["line"], f["col"], f["code"]))
    return cx.out


def summary(findings: list[dict]) -> dict[str, int]:
    out: dict[str, int] = {}
    for f in findings:
        out[f["code"]] = out.get(f["code"], 0) + 1
    return out
