"""The eval's result comparison: strict enough to fail wrong answers, loose enough for format."""

import pytest

from evals.compare import compare, compare_any, values_equal


@pytest.mark.parametrize(
    ("gold", "got"),
    [
        (10000, 10000.0),  # count as int vs float
        (2024, 2024.0),  # extract(year) without a cast
        (973.3051803721362, 973.31),  # ROUND(x, 2)
        (52.49245780763151, 52.5),  # ROUND(x, 1)
        (52.49245780763151, 52.0),  # rounded to whole days: 0.9% drift
        (16.428261811876897, 16.43),
        ("2024-01-01", "2024-01-01T00:00:00+00:00"),  # date_trunc without ::date
        ("electronics", " Electronics "),
    ],
)
def test_equal_forms(gold, got) -> None:
    assert values_equal(gold, got)


@pytest.mark.parametrize(
    ("gold", "got"),
    [
        (4844, 4911),  # a different count
        (2.4, 2.0),  # rounding may not hide a 17% difference
        (0.164, 0.2),
        (16.428, 0.16428),  # percent vs fraction are different answers
        (973.3051803721362, 973.4),
        ("2024-01-01", "2024-01-01T10:30:00+00:00"),  # not midnight: not a date
        ("electronics", "books"),
    ],
)
def test_unequal_forms(gold, got) -> None:
    assert not values_equal(gold, got)


def test_extra_columns_and_column_order_are_fine() -> None:
    gold = [["books", 120.5], ["toys", 80.0]]
    got = [[2, 80.0, "toys"], [1, 120.5, "books"]]
    assert compare(gold, got).passed


def test_row_count_must_match() -> None:
    m = compare([["a"], ["b"]], [["a"]])
    assert not m.passed and "1 rows, expected 2" in m.reason


def test_values_must_line_up_as_rows_not_just_columns() -> None:
    m = compare([["a", 1], ["b", 2]], [["a", 2], ["b", 1]])
    assert not m.passed and "not as rows" in m.reason


def test_order_counts_only_when_ordered() -> None:
    gold, got = [["x"], ["y"]], [["y"], ["x"]]
    assert compare(gold, got).passed
    assert not compare(gold, got, ordered=True).passed


def test_empty_results() -> None:
    assert compare([], []).passed
    assert not compare([[1]], []).passed


def test_null_baseline_fails() -> None:
    assert not compare([[10000]], [[1]]).passed


def test_compare_any_reports_which_alternative_matched() -> None:
    percent, fraction = [["BR", 16.43]], [["BR", 0.1643]]
    match, alt = compare_any([percent, fraction], [["BR", 0.16]], ordered=False)
    assert match.passed and alt == 1
    match, alt = compare_any([percent, fraction], [["BR", 50.0]], ordered=False)
    assert not match.passed and alt is None
