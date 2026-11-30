"""texcanon CLI.

    python -m texcanon build c01.tex -o c01.json [--report c01.report.json]

Exit code 0 only when the document passed every check (fidelity, schema, errors).

    python -m texcanon qa c01.tex [c02.tex ...] -o qa.json [--csv qa.csv]

QA findings only (see qa.py).  Exit code 0 unless there is an error-level finding or a
file could not be processed.
"""
from __future__ import annotations

import argparse
import csv
import json
import sys
from collections import Counter
from pathlib import Path

from . import qa
from .latex import analyze
from .pipeline import convert_file
from .policy import load_policy
from .preprocess import MarkerCollisionError

CSV_COLUMNS = ["file", "line", "col", "code", "kind", "level", "text", "proposal", "msg"]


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


def _qa_file(path: str, policy) -> dict:
    """Full convert (Pandoc needed for GREEK_IN_ENGLISH); if that fails, source-only rules."""
    p = Path(path)
    out: dict = {"file": p.name, "path": str(p), "failed": None, "convert_ok": None,
                 "convert_errors": 0, "first_error": None, "findings": []}
    try:
        res = convert_file(p, policy)
    except Exception as e:                                  # noqa: BLE001 - recorded, not hidden
        out["failed"] = f"{type(e).__name__}: {str(e).strip().splitlines()[0] if str(e).strip() else ''}"
        try:
            info = analyze(p.read_bytes().decode("utf-8-sig"), policy)
            out["findings"] = qa.check(info, None, policy, file=p.name)
        except Exception as e2:                             # noqa: BLE001
            out["failed"] += f" | source-only: {type(e2).__name__}: {e2}"
        return out
    errors = [i for i in res.report["issues"] if i["level"] == "error"]
    out["convert_ok"] = res.ok
    out["convert_errors"] = len(errors)
    if errors:
        out["first_error"] = f"{errors[0]['code']} (γραμμή {errors[0]['line']}): {errors[0]['msg']}"
    out["findings"] = qa.check(res.info, res.doc, policy, file=p.name)
    return out


def _run_qa(args) -> int:
    policy = load_policy(args.policy) if args.policy else load_policy()
    files = [_qa_file(f, policy) for f in args.sources]
    totals: Counter = Counter()
    for f in files:
        f["counts"] = qa.summary(f["findings"])
        totals.update(f["counts"])
    findings = [x for f in files for x in f["findings"]]
    levels = Counter(x["level"] for x in findings)
    data = {"totals": dict(totals), "levels": dict(levels), "files": files}
    Path(args.output).write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
    if args.csv:
        with open(args.csv, "w", encoding="utf-8-sig", newline="") as fh:
            w = csv.writer(fh)
            w.writerow(CSV_COLUMNS)
            for x in findings:
                w.writerow([x.get(c, "") if x.get(c) is not None else "" for c in CSV_COLUMNS])
    sys.stdout.reconfigure(encoding="utf-8")
    for f in files:
        status = f"ΑΠΟΤΥΧΙΑ: {f['failed']}" if f["failed"] else f"{sum(f['counts'].values())} ευρήματα"
        print(f"{f['file']}: {status}  {dict(f['counts'])}")
    print(f"Σύνολο: {sum(totals.values())} ευρήματα  {dict(totals)}")
    failed = any(f["failed"] for f in files)
    return 1 if failed or levels.get("error") else 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="texcanon")
    sub = ap.add_subparsers(dest="cmd", required=True)
    b = sub.add_parser("build", help="LaTeX → canonical JSON + report")
    b.add_argument("source")
    b.add_argument("-o", "--output", required=True)
    b.add_argument("--report")
    b.add_argument("--policy")
    q = sub.add_parser("qa", help="ευρήματα QA (μόνο αναφορά) για ένα ή περισσότερα αρχεία")
    q.add_argument("sources", nargs="+", metavar="FILE")
    q.add_argument("-o", "--output", required=True)
    q.add_argument("--csv")
    q.add_argument("--policy")
    args = ap.parse_args(argv)
    if args.cmd == "qa":
        return _run_qa(args)

    try:
        res = convert_file(args.source, load_policy(args.policy) if args.policy else None)
    except MarkerCollisionError as e:
        sys.stdout.reconfigure(encoding="utf-8")
        print(f"ΑΠΟΤΥΧΙΑ: {e}")
        return 2
    Path(args.output).write_text(json.dumps(res.doc, ensure_ascii=False, indent=1), encoding="utf-8")
    report_path = args.report or str(Path(args.output).with_suffix(".report.json"))
    Path(report_path).write_text(json.dumps(res.report, ensure_ascii=False, indent=1), encoding="utf-8")
    sys.stdout.reconfigure(encoding="utf-8")
    print(_summary(res.report))
    return 0 if res.ok else 1


if __name__ == "__main__":
    sys.exit(main())
