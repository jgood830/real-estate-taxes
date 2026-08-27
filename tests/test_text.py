"""The repair and quality heuristics, which are the parts that decide whether a row gets
flagged for a person to look at."""

import pytest

from taxbills.text import (best_name, damage, fix_suffix, merge_cleaner, plausible_name,
                           strip_lead_junk, text_quality)


@pytest.mark.parametrize("read,expected", [
    ("MERIDIAN CROSSING LLG", "MERIDIAN CROSSING LLC"),   # G for C
    ("STONEGATE VENTURES ING", "STONEGATE VENTURES INC"),
    ("HARBOR POINT LLC", "HARBOR POINT LLC"),             # already right
])
def test_fix_suffix_repairs_one_character_misreads(read, expected):
    assert fix_suffix(read)[0] == expected


def test_fix_suffix_leaves_real_words_alone():
    # BAY is not a near-miss of any suffix through a known OCR confusion.
    assert fix_suffix("CHESAPEAKE BAY")[0] == "CHESAPEAKE BAY"


def test_best_name_prefers_the_reading_with_a_real_suffix():
    name, alt = best_name(["MERIDIAN CROSSING LLG", "MERIDIAN CROSSING LLC",
                           "MERIDIAN CROSSING LLC"])
    assert name == "MERIDIAN CROSSING LLC"
    assert alt == "MERIDIAN CROSSING LLG"


def test_best_name_discards_street_lines():
    assert best_name(["8300 BOONE BLVD STE 500"])[0] == ""


def test_best_name_repairs_when_every_reading_is_damaged():
    name, alt = best_name(["LAUREL BROOK LLG", "LAUREL BROOK LLG"])
    assert name == "LAUREL BROOK LLC"
    assert alt == "SUFFIX_REPAIRED"


def test_strip_lead_junk_drops_presort_marks():
    assert strip_lead_junk("*| MERIDIAN CROSSING LLC") == "MERIDIAN CROSSING LLC"


def test_text_quality_flags_debris_and_passes_clean_text():
    assert text_quality("Location", "1450 KEY PKWY") is None
    assert "unexpected character" in text_quality("Location", "1450 KEY PKW¥")
    assert "stray lower-case" in text_quality("Description", "LOT 14 BLOcK B")


def test_damage_scores_debris_higher_than_clean_text():
    assert damage("LOT 14 BLOCK B") < damage("LOT 14 BL0cK B~")


def test_merge_cleaner_takes_the_better_token_from_each_pass():
    # First pass got the lot right and the phase wrong; second pass the reverse.
    a = {"Desc": "LOT 14 PHASe 2"}
    b = {"Desc": "L0T 14 PHASE 2"}
    swapped = merge_cleaner(a, b, ["Desc"])
    assert a["Desc"] == "LOT 14 PHASE 2"
    assert swapped == ["Desc"]


def test_plausible_name_rejects_barcode_debris():
    assert plausible_name("LAUREL BROOK LLC")
    assert not plausible_name("*|1|4 923AUTO SCH 5-DIGIT")
