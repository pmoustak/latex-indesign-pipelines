r"""Seeded, stdlib-only mutation tests of the fidelity check (always run).

Every operator of ``fidelity_mutations`` is applied to deep copies of real converted documents
with ``random.Random(seed)``.  When the independent oracle says the printed text changed, the
checker MUST say ok=False; benign rewrites MUST keep ok=True.  Each effective operator must
occur at least once, so a silent generator cannot make the suite vacuous.
"""
import copy
import random
from pathlib import Path

import pytest

from fidelity_mutations import BENIGN, EFFECTIVE, build_bases, oracle
from texcanon import pandoc
from texcanon.fidelity import check

try:
    EXE = pandoc.find_pandoc()
except pandoc.PandocError:          # pragma: no cover
    EXE = None
pytestmark = pytest.mark.skipif(EXE is None, reason="Pandoc not available")


@pytest.fixture(scope="module")
def bases():
    b = build_bases(EXE, Path(__file__).resolve().parent)
    for name, (res, _) in b.items():
        assert res.report["fidelity"]["ok"], (name, res.report["fidelity"]["mismatches"][:3])
    return b


def test_oracle_is_stable_and_base_documents_pass(bases):
    for name, (res, _) in bases.items():
        assert check(res.info, res.prepared, res.doc)["ok"], name
        assert oracle(res.doc) == oracle(copy.deepcopy(res.doc))


def _run(bases, table, expect_ok):
    seen = {k: 0 for k in table}
    bad = []
    for name, (res, seeds) in bases.items():
        base_oracle = oracle(res.doc)
        for kind, fn in table.items():
            for seed in range(seeds):
                d = copy.deepcopy(res.doc)
                if not fn(d, random.Random(seed)):
                    continue
                effective = oracle(d) != base_oracle
                if expect_ok:
                    assert not effective, (name, kind, seed, "benign rewrite changed the oracle")
                elif not effective:
                    continue
                seen[kind] += 1
                f = check(res.info, res.prepared, d)
                if f["ok"] != expect_ok:
                    bad.append((name, kind, seed))
    return seen, bad


def test_effective_mutations_are_rejected(bases):
    seen, bad = _run(bases, EFFECTIVE, expect_ok=False)
    assert not bad, bad[:10]
    missing = [k for k, n in seen.items() if n == 0]
    assert not missing, f"operators that never produced an effective mutation: {missing}"


def test_benign_rewrites_are_accepted(bases):
    seen, bad = _run(bases, BENIGN, expect_ok=True)
    assert not bad, bad[:10]
    missing = [k for k, n in seen.items() if n == 0]
    assert not missing, f"benign kinds that never applied: {missing}"
