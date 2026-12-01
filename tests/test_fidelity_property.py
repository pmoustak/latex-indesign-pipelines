r"""Hypothesis property tests of the fidelity check.

Property 1: a random effective mutation (the independent oracle's output changes) is
rejected.  Property 2: benign rewrites are accepted.  The mutation operators live in
``fidelity_mutations`` and are driven by ``random.Random(seed)`` with a seed drawn by
Hypothesis, so a failing example reproduces from the seed alone.  The same operators run
with fixed seeds in ``test_fidelity_property_seeded.py`` (no extra dependency).

NOTE: ``hypothesis`` is a dev dependency (pyproject, uv.lock, requirements-lock.txt).  Until it
is installed in an environment this module is skipped, not failed; install it with
``uv sync --frozen --extra dev`` (3.14) or ``uv pip install hypothesis==<uv.lock version>``.
"""
import copy
import random
from pathlib import Path

import pytest

hypothesis = pytest.importorskip("hypothesis")
from hypothesis import assume, given, settings            # noqa: E402
from hypothesis import strategies as st                    # noqa: E402

from fidelity_mutations import BENIGN, EFFECTIVE, build_bases, oracle   # noqa: E402
from texcanon import pandoc                                # noqa: E402
from texcanon.fidelity import check                        # noqa: E402

try:
    EXE = pandoc.find_pandoc()
except pandoc.PandocError:          # pragma: no cover
    EXE = None
pytestmark = pytest.mark.skipif(EXE is None, reason="Pandoc not available")

SETTINGS = settings(max_examples=300, deadline=None, derandomize=True)
SETTINGS_C01 = settings(max_examples=40, deadline=None, derandomize=True)

_BASES = None


def bases():
    global _BASES
    if _BASES is None:
        _BASES = build_bases(EXE, Path(__file__).resolve().parent)
    return _BASES


def _prop1(name, kind, seed):
    res, _ = bases()[name]
    d = copy.deepcopy(res.doc)
    assume(EFFECTIVE[kind](d, random.Random(seed)))
    assume(oracle(d) != oracle(res.doc))
    assert check(res.info, res.prepared, d)["ok"] is False, (name, kind, seed)


def _prop2(name, kind, seed):
    res, _ = bases()[name]
    d = copy.deepcopy(res.doc)
    assume(BENIGN[kind](d, random.Random(seed)))
    assert oracle(d) == oracle(res.doc)
    assert check(res.info, res.prepared, d)["ok"] is True, (name, kind, seed)


KINDS = st.sampled_from(sorted(EFFECTIVE))
BENIGN_KINDS = st.sampled_from(sorted(BENIGN))
SEEDS = st.integers(0, 2 ** 32 - 1)


@SETTINGS
@given(st.sampled_from(["synthetic", "fixture"]), KINDS, SEEDS)
def test_effective_mutation_is_rejected(name, kind, seed):
    _prop1(name, kind, seed)


@SETTINGS
@given(st.sampled_from(["synthetic", "fixture"]), BENIGN_KINDS, SEEDS)
def test_benign_rewrite_is_accepted(name, kind, seed):
    _prop2(name, kind, seed)


@SETTINGS_C01
@given(KINDS, SEEDS)
def test_effective_mutation_is_rejected_c01_slice(kind, seed):
    if "c01_slice" not in bases():
        pytest.skip("c01.tex not available")
    _prop1("c01_slice", kind, seed)


@SETTINGS_C01
@given(BENIGN_KINDS, SEEDS)
def test_benign_rewrite_is_accepted_c01_slice(kind, seed):
    if "c01_slice" not in bases():
        pytest.skip("c01.tex not available")
    _prop2("c01_slice", kind, seed)
