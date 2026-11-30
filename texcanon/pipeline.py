"""One LaTeX file → canonical document + report (analyze → mark → Pandoc → build → prove)."""
from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from pathlib import Path

import jsonschema

from . import pandoc
from .builder import Builder
from .fidelity import check
from .latex import SourceInfo, analyze
from .policy import Policy, load_policy
from .preprocess import Prepared, preprocess

SCHEMA = json.loads(Path(__file__).with_name("canonical.schema.json").read_text(encoding="utf-8"))


@dataclass
class Result:
    doc: dict
    report: dict
    ok: bool
    info: SourceInfo
    prepared: Prepared


def _walk_text(node, out):
    if isinstance(node, dict):
        if node.get("t") == "text":
            out.append(node)
        for v in node.values():
            _walk_text(v, out)
    elif isinstance(node, list):
        for v in node:
            _walk_text(v, out)


def _qa(doc: dict, policy: Policy) -> list[dict]:
    """Text that must never reach print: reported, never changed."""
    runs: list[dict] = []
    _walk_text(doc["blocks"], runs)
    issues = []
    for n in runs:
        for ph in policy.placeholders:
            if ph.lower() in n["v"].lower():
                issues.append({"level": "error", "code": "PLACEHOLDER", "line": n["src"]["line"],
                               "msg": f"Κείμενο-placeholder στην πηγή: {n['v'].strip()!r}"})
                break
    return issues


def convert(text: str, policy: Policy | None = None, exe: Path | None = None,
            source: str | None = None, sha256: str | None = None) -> Result:
    policy = policy or load_policy()
    exe = exe or pandoc.find_pandoc()
    info = analyze(text, policy)
    prep = preprocess(info)
    ast, warnings = pandoc.latex_to_ast(exe, prep.text)

    builder = Builder(info, prep, policy)
    body = builder.build(ast)
    doc = {"texcanon": body["texcanon"], "lang": body["lang"],
           "source": {"file": source,
                      "sha256": sha256 or hashlib.sha256(text.encode("utf-8")).hexdigest(),
                      "chars": len(text), "pandoc": pandoc.pandoc_version(exe)},
           "blocks": body["blocks"]}

    fidelity = check(info, prep, doc)
    issues = [{"level": "error", "code": "LATEX", "line": line, "msg": msg} for msg, line in info.errors]
    issues += [{"level": "error", "code": "UNKNOWN_COMMAND", "line": line, "msg": f"\\{name}"}
               for cls, name, line in info.commands if cls in ("unknown", "env:unknown")]
    issues += builder.issues + _qa(doc, policy)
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
        "stats": {
            "errors": len(errors),
            "warnings": sum(i["level"] == "warning" for i in issues),
            "ligatures": dict(info.ligatures),
            "layout_dropped": dict(builder.layout),
            "empty_formatting_dropped": builder.empty_formats,
            "index_entries": len(info.indexes),
            "unmarked_lines": len(prep.unmarked_lines),
        },
    }
    return Result(doc, report, ok, info, prep)


def convert_file(path: str | Path, policy: Policy | None = None, exe: Path | None = None) -> Result:
    path = Path(path)
    raw = path.read_bytes()
    text = raw.decode("utf-8-sig")
    return convert(text, policy, exe, source=path.name, sha256=hashlib.sha256(raw).hexdigest())
