"""One LaTeX file → canonical document + report (analyze → mark → Pandoc → build → prove)."""
from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from pathlib import Path

import jsonschema

from . import pandoc, qa
from .builder import Builder
from .fidelity import check
from .latex import SourceInfo, analyze
from .policy import Policy, load_policy
from .preprocess import MarkerCollisionError, Prepared, check_markers, preprocess  # noqa: F401 (re-exported)

BOM = "﻿"
CRLF = "\r\n"
SCHEMA = json.loads(Path(__file__).with_name("canonical.schema.json").read_text(encoding="utf-8"))


@dataclass
class Result:
    doc: dict
    report: dict
    ok: bool
    info: SourceInfo
    prepared: Prepared


def newline_kind(text: str) -> str:
    """LF, CRLF, mixed or none (a lone CR counts as a kind of its own, hence "mixed")."""
    crlf = text.count(CRLF)
    lf = text.count("\n") - crlf
    cr = text.count("\r") - crlf
    kinds = [k for k, n in (("LF", lf), ("CRLF", crlf), ("CR", cr)) if n]
    if not kinds:
        return "none"
    return kinds[0] if len(kinds) == 1 and kinds[0] != "CR" else "mixed"


def convert(text: str, policy: Policy | None = None, exe: Path | None = None,
            source: str | None = None) -> Result:
    """``text`` is the decoded input.  One rule for the hash: SHA-256 of the exact input
    bytes, i.e. ``text.encode("utf-8")`` (a leading U+FEFF is the BOM bytes).  The BOM is
    then removed; every offset is a code point into the text that remains, CRs included."""
    sha256 = hashlib.sha256(text.encode("utf-8")).hexdigest()
    bom = text.startswith(BOM)
    if bom:
        text = text[len(BOM):]
    check_markers(text)                      # raises MarkerCollisionError before anything else
    policy = policy or load_policy()
    if exe is None:
        exe = pandoc.find_pandoc()          # verified against tools/pandoc.lock.toml
    else:
        pandoc.ensure_verified(exe)         # round 3, REVIEW-3: an explicit exe is verified too
    info = analyze(text, policy)
    prep = preprocess(info)
    ast, warnings = pandoc.latex_to_ast(exe, prep.text)

    builder = Builder(info, prep, policy)
    body = builder.build(ast)
    doc = {"texcanon": body["texcanon"], "lang": body["lang"],
           "source": {"file": source, "sha256": sha256, "chars": len(text), "bom": bom,
                      "newline": newline_kind(text), "position_unit": "codepoint",
                      "pandoc": pandoc.pandoc_version(exe)},
           "blocks": body["blocks"]}

    fidelity = check(info, prep, doc)
    issues = [{"level": "error", "code": "LATEX", "line": line, "msg": msg} for msg, line in info.errors]
    issues += [{"level": "error", "code": "UNKNOWN_COMMAND", "line": line, "msg": f"\\{name}"}
               for cls, name, line in info.commands if cls in ("unknown", "env:unknown")]
    findings = qa.check(info, doc, policy, file=source)
    issues += builder.issues + findings
    issues += [{"level": "warning", "code": "PANDOC", "line": 0, "msg": w} for w in warnings]
    schema_errors = [f"{'/'.join(map(str, e.absolute_path))}: {e.message[:200]}"
                     for e in jsonschema.Draft202012Validator(SCHEMA).iter_errors(doc)]

    errors = [i for i in issues if i["level"] == "error"]
    ok = fidelity["ok"] and not errors and not schema_errors
    report = {
        "ok": ok,
        "source": doc["source"],
        "fidelity": fidelity,
        "schema_errors": schema_errors[:50],
        "issues": issues,
        "qa": qa.summary(findings),
        "stats": {
            "errors": len(errors),
            "warnings": sum(i["level"] == "warning" for i in issues),
            "ligatures": dict(info.ligatures),
            "layout_dropped": dict(builder.layout),
            "empty_formatting_dropped": builder.empty_formats,
            "index_entries": len(info.indexes),
            "unmarked_lines": len(prep.unmarked_lines),
            "comment_joins": len(prep.comment_joins),
            "verbs": len(info.verbs),
        },
        "comment_joins": prep.comment_joins,
    }
    return Result(doc, report, ok, info, prep)


def convert_file(path: str | Path, policy: Policy | None = None, exe: Path | None = None) -> Result:
    path = Path(path)
    # decode without dropping the BOM: convert() hashes these exact bytes and strips it itself
    return convert(path.read_bytes().decode("utf-8"), policy, exe, source=path.name)
