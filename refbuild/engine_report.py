"""Summarise what the engine could NOT print as written, from a pdfLaTeX log.

Usage: python engine_report.py <build dir> <jobname>
Reports: errors per source file:line, lost characters, undefined references,
makeindex problems. Read-only; prints a plain-text report.
"""
import collections
import pathlib
import re
import sys

sys.stdout.reconfigure(encoding="utf-8")
d, job = pathlib.Path(sys.argv[1]), sys.argv[2]
log = (d / f"{job}.log").read_text(encoding="utf-8", errors="replace")

# file:line:error lines (-file-line-error); the message may wrap onto the next line
errors = collections.Counter()
for m in re.finditer(r"([^\s()]+\.tex):(\d+): ?\n?([^\n]*)", log):
    f = m.group(1).replace("\\", "/").split("book-src/")[-1]
    errors[(f, int(m.group(2)), m.group(3).strip())] += 1
lost = collections.Counter(re.findall(r"Missing character: There is no (.+?) in font (\S+?)!", log))
undef = sorted(set(re.findall(r"Reference `([^']+)' on page \d+ undefined", log)))
undef_cit = sorted(set(re.findall(r"Citation `([^']+)' on page \d+ undefined", log)))
pages = re.search(r"Output written on \S+ \((\d+) pages", log)

print("pages:", pages.group(1) if pages else "NO PDF")
print(f"engine errors: {sum(errors.values())} at {len(errors)} distinct file:line")
by_msg = collections.Counter()
for (f, l, msg), n in errors.items():
    by_msg[msg] += n
for msg, n in by_msg.most_common():
    print(f"  {n:4d}x {msg}")
print("errors by location:")
for (f, l, msg), n in sorted(errors.items()):
    print(f"  {f}:{l}  {n}x  {msg}")
print(f"lost characters: {sum(lost.values())}")
for (ch, font), n in lost.most_common(30):
    print(f"  {n:4d}x {ch!r} in {font}")
print(f"undefined references ({len(undef)}):", undef)
print(f"undefined citations ({len(undef_cit)}):", undef_cit)
for ilg in ("s.ilg", "e.ilg"):
    p = d / ilg
    if p.exists():
        t = p.read_text(encoding="utf-8", errors="replace")
        print(f"{ilg}:", " | ".join(l.strip() for l in t.splitlines() if re.search(r"error|warning|reject|accepted", l, re.I)))
