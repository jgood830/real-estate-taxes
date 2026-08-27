"""Reconciling a reading against the rest of the batch.

Some OCR damage is invisible on the page it happened on - BLOOMFTELDS LLC is a clean,
plausible-looking string - and only shows up as the odd one out across a batch.
"""

import pytest

from taxbills.text import edit_distance, reconcile_batch


def values(result):
    return [v for v, _ in result]


def notes(result):
    return [n for _, n in result]


def test_a_one_character_misread_is_corrected_to_the_batch():
    out = reconcile_batch(["BLOOMFIELDS LLC"] * 13 + ["BLOOMFTELDS LLC"])
    assert values(out)[-1] == "BLOOMFIELDS LLC"
    assert "batch value used" in notes(out)[-1]


def test_the_rows_that_already_agree_are_left_alone():
    out = reconcile_batch(["BLOOMFIELDS LLC"] * 13 + ["BLOOMFTELDS LLC"])
    assert notes(out)[:13] == [None] * 13


def test_a_reading_far_from_the_batch_is_reported_not_rewritten():
    # Debris, or a genuinely different owner - either way it is not ours to overwrite.
    out = reconcile_batch(["ASHFORD WOODS LLC"] * 15 + ["eee ETE TEA"])
    assert values(out)[-1] == "eee ETE TEA"
    assert "verify" in notes(out)[-1]


def test_a_batch_spanning_several_owners_is_left_alone():
    out = reconcile_batch(["A HOLDINGS LLC"] * 6 + ["B VENTURES LLC"] * 4)
    assert notes(out) == [None] * 10


def test_too_small_a_batch_proves_nothing():
    out = reconcile_batch(["ONE LLC", "0NE LLC"])
    assert notes(out) == [None, None]


def test_empty_readings_are_not_filled_in():
    out = reconcile_batch(["A LLC"] * 5 + [""])
    assert values(out)[-1] == ""
    assert notes(out)[-1] is None


@pytest.mark.parametrize("a,b,d", [
    ("LLC", "LLC", 0), ("BLOOMFIELDS", "BLOOMFTELDS", 1), ("ABC", "ABD", 1),
    ("kitten", "sitting", 3), ("", "abc", 3),
])
def test_edit_distance(a, b, d):
    assert edit_distance(a, b) == d
