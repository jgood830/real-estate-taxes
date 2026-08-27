"""The geometry helpers, which is where a page that is scanned slightly differently
turns into a wrong value rather than an obvious failure."""

from taxbills.ocr import band_lines, value_beside, whole


def word(t, l, top, w=40, h=22):
    return {"t": t, "l": l, "top": top, "w": w, "h": h, "conf": 90.0}


def test_value_beside_reads_the_words_on_the_label_line():
    words = [word("PIN:", 155, 1233, w=53), word("0684", 327, 1233),
             word("47", 400, 1233), word("5982", 442, 1233), word("000", 515, 1233)]
    assert value_beside(words, words[0], right=900) == "0684 47 5982 000"


def test_an_over_tall_label_box_does_not_drag_in_the_line_above():
    # OCR reported `PIN:` as 49px tall where a line on this page measures 22px. Scaling
    # the band by that height reached a whole line up and pulled the acreage into the PIN.
    words = [
        word("Acreage:", 153, 1194, w=117), word("0.17", 328, 1195),
        word("PIN:", 155, 1218, w=53, h=49),
        word("0684", 327, 1233), word("47", 400, 1233),
        word("5982", 442, 1233), word("000", 515, 1233),
    ]
    pin_label = next(w for w in words if w["t"] == "PIN:")
    assert value_beside(words, pin_label, right=900) == "0684 47 5982 000"


def test_a_sensibly_boxed_label_still_reaches_its_whole_value():
    words = [word("Location:", 155, 1157, w=110),
             word("1185", 329, 1157), word("BRANNAN", 400, 1157),
             word("HILL", 550, 1157), word("AVE", 617, 1157)]
    assert value_beside(words, words[0], right=900) == "1185 BRANNAN HILL AVE"


def test_value_beside_stops_at_the_right_edge_given():
    words = [word("Location:", 155, 1157, w=110), word("1185", 329, 1157),
             word("Real", 1322, 1157), word("Value:", 1400, 1157)]
    assert value_beside(words, words[0], right=900) == "1185"


def test_value_beside_with_no_label_returns_nothing():
    assert value_beside([word("x", 1, 1)], None, right=900) == ""


def test_band_lines_groups_words_into_printed_lines():
    words = [word("HIGHLAND", 250, 900), word("RIDGE", 400, 900), word("LLC", 500, 900),
             word("506", 250, 1000), word("MAIN", 320, 1000), word("ST", 420, 1000)]
    assert band_lines(words, 850, 1100) == ["HIGHLAND RIDGE LLC", "506 MAIN ST"]


def test_whole_treats_a_misread_thousands_comma_as_thousands():
    # OCR reads the comma in 3,391,100 as a period often enough to matter.
    assert whole("3.391.100") == 3391100
    assert whole("$90,000") == 90000
