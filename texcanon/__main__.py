"""texcanon CLI.

    python -m texcanon build c01.tex -o c01.json [--report c01.report.json]

Exit code 0 only when the document passed every check (fidelity, schema, errors).
"""
from __future__ import annotations

import argparse
import json
import sys
from collections import Counter
from pathlib import Path

from .pipeline import convert_file
from .policy import load_policy


def _summary(report: dict) -> str:
    f = report["fidelity"]
    lines = [
        f"Πηγή: {report['source']['file']}  ({report['source']['chars']} χαρακτήρες, "
        f"Pandoc {report['source']['pandoc']})",
        f"Πιστότητα: {'OK' if f['ok'] else 'ΑΠΟΤΥΧΙΑ'} — {f['chars']} τυπωμένοι χαρακτήρες πηγής, "
        f"{f['doc_chars']} στο έγγραφο, {f['segments']} τμήματα",
        f"  διαφορές χαρακτήρων: {f['mismatch_count']}, διαφορές κενών: {f['whitespace_count']}, "
        f"διαφορές λιστών (ευρετήριο/παραπομπές/εικόνες): {len(f['sequences'])}",
        f"Schema: {'OK' if not report['schema_errors'] else str(len(report['schema_errors'])) + ' σφάλματα'}",
    ]
    by = Counter((i["level"], i["code"]) for i in report["issues"])
    if by:
        lines.append("Ευρήματα: " + ", ".join(f"{lvl}:{code}×{n}" for (lvl, code), n in sorted(by.items())))
    lines.append("ΑΠΟΤΕΛΕΣΜΑ: " + ("ΠΕΡΝΑ" if report["ok"] else "ΔΕΝ ΠΕΡΝΑ"))
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="texcanon")
    sub = ap.add_subparsers(dest="cmd", required=True)
    b = sub.add_parser("build", help="LaTeX → canonical JSON + report")
    b.add_argument("source")
    b.add_argument("-o", "--output", required=True)
    b.add_argument("--report")
    b.add_argument("--policy")
    args = ap.parse_args(argv)

    res = convert_file(args.source, load_policy(args.policy) if args.policy else None)
    Path(args.output).write_text(json.dumps(res.doc, ensure_ascii=False, indent=1), encoding="utf-8")
    report_path = args.report or str(Path(args.output).with_suffix(".report.json"))
    Path(report_path).write_text(json.dumps(res.report, ensure_ascii=False, indent=1), encoding="utf-8")
    sys.stdout.reconfigure(encoding="utf-8")
    print(_summary(res.report))
    return 0 if res.ok else 1


if __name__ == "__main__":
    sys.exit(main())
