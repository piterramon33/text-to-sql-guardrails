"""Decide whether a returned result set answers the question the same way a gold query does.

Rules (execution accuracy, kept deliberately small):

* Row counts must be equal.
* Each gold column must map to a different returned column; extra returned columns are fine
  (a query that adds ``name`` next to ``id`` is not wrong). Column names are ignored.
* One mapping is chosen for the whole result, then rows are compared through it: as a
  multiset, or in order when the case says ``ordered``.
* Numbers are compared at the precision the returned value shows: ``ROUND(x, 2)`` matches
  the unrounded gold, but a different number does not, and rounding may move the value by at
  most 5% (so ``2`` is not accepted for ``2.4``). Integers and ``2024.0`` are equal.
* Strings are compared trimmed and case-insensitively; a midnight timestamp equals its date.
"""

from __future__ import annotations

import itertools
import math
import re
from collections.abc import Sequence
from dataclasses import dataclass

MAX_MAPPINGS = 5000  # column assignments to try before giving up
REL_EPS = 1e-6
MAX_ROUNDING_DRIFT = 0.05  # a rounded value may differ from gold by at most 5%

_MIDNIGHT = re.compile(r"^(\d{4}-\d{2}-\d{2})[T ]00:00:00(\.0+)?([+-]\d{2}(:?\d{2})?|Z)?$")


@dataclass(frozen=True)
class Match:
    passed: bool
    reason: str


def normalize(value: object) -> object:
    if isinstance(value, bool):
        return float(value)
    if isinstance(value, int | float):
        return float(value)
    if isinstance(value, str):
        text = value.strip()
        if m := _MIDNIGHT.match(text):
            return m[1]
        return text.lower()
    return value  # None, or anything the executor left as-is


def _decimals(x: float) -> int:
    """Digits after the point in the shortest repr, e.g. 973.31 -> 2, 2024.0 -> 0."""
    text = repr(x)
    if "e" in text or "E" in text:
        return 15
    _, _, frac = text.partition(".")
    return 0 if frac in ("", "0") else len(frac)


def values_equal(gold: object, got: object) -> bool:
    g, r = normalize(gold), normalize(got)
    if isinstance(g, float) and isinstance(r, float):
        if math.isnan(g) or math.isnan(r):
            return math.isnan(g) and math.isnan(r)
        if math.isclose(g, r, rel_tol=REL_EPS, abs_tol=1e-9):
            return True
        # Rounded on the way out (ROUND(x, 2), ::int): equal at the shown precision, and the
        # rounding itself may not move the value much, so 2 does not stand in for 2.4.
        rounded = round(g, _decimals(r))
        return math.isclose(rounded, r, rel_tol=REL_EPS, abs_tol=1e-9) and abs(g - r) <= (
            MAX_ROUNDING_DRIFT * abs(g)
        )
    return g == r


def _sort_key(v: object) -> tuple:
    n = normalize(v)
    if n is None:
        return (0, 0.0, "")
    if isinstance(n, float):
        return (1, n, "")
    return (2, 0.0, str(n))


def _column_compatible(gold_col: list, got_col: list) -> bool:
    if len(gold_col) != len(got_col):
        return False
    g = sorted(gold_col, key=_sort_key)
    r = sorted(got_col, key=_sort_key)
    return all(values_equal(a, b) for a, b in zip(g, r, strict=True))


def _rows_match(gold_rows: list[list], got_rows: list[list], ordered: bool) -> bool:
    if ordered:
        return all(
            all(values_equal(a, b) for a, b in zip(gr, rr, strict=True))
            for gr, rr in zip(gold_rows, got_rows, strict=True)
        )
    unused = list(range(len(got_rows)))
    for gr in gold_rows:
        hit = next(
            (
                i
                for i in unused
                if all(values_equal(a, b) for a, b in zip(gr, got_rows[i], strict=True))
            ),
            None,
        )
        if hit is None:
            return False
        unused.remove(hit)
    return True


def compare(
    gold_rows: Sequence[Sequence], got_rows: Sequence[Sequence], *, ordered: bool = False
) -> Match:
    gold = [list(r) for r in gold_rows]
    got = [list(r) for r in got_rows]
    if len(gold) != len(got):
        return Match(False, f"returned {len(got)} rows, expected {len(gold)}")
    if not gold:
        return Match(True, "both empty")

    n_gold, n_got = len(gold[0]), len(got[0])
    gold_cols = [[r[j] for r in gold] for j in range(n_gold)]
    got_cols = [[r[k] for r in got] for k in range(n_got)]
    candidates = [
        [k for k in range(n_got) if _column_compatible(gold_cols[j], got_cols[k])]
        for j in range(n_gold)
    ]
    if missing := [j for j, c in enumerate(candidates) if not c]:
        return Match(False, f"no returned column matches gold column(s) {missing}")

    for tried, mapping in enumerate(itertools.product(*candidates)):
        if tried >= MAX_MAPPINGS:
            return Match(False, "too many possible column mappings to check")
        if len(set(mapping)) != len(mapping):
            continue
        projected = [[row[k] for k in mapping] for row in got]
        if _rows_match(gold, projected, ordered):
            return Match(True, "rows match" + (" in order" if ordered else ""))
    suffix = " in order" if ordered else ""
    return Match(False, f"columns match one by one, but not as rows{suffix}")


def compare_any(
    gold_results: Sequence[Sequence[Sequence]], got_rows: Sequence[Sequence], *, ordered: bool
) -> tuple[Match, int | None]:
    """Match against each gold alternative; return the first pass (and its index)."""
    first: Match | None = None
    for i, gold in enumerate(gold_results):
        m = compare(gold, got_rows, ordered=ordered)
        if m.passed:
            return m, i
        first = first or m
    return first or Match(False, "no gold alternatives"), None
