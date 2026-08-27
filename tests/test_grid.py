"""Reading one cell of Montgomery's ruled grid.

Both failures here produced a wrong value rather than an obvious miss, so both are worth
holding down: a margin that did not scale let the cell border fuse with a digit, and a
blank cell read as debris rather than as blank.
"""

import numpy as np
from PIL import Image, ImageDraw, ImageFont

from taxbills.counties.montgomery import cell_margin, cell_read


def _font(size):
    try:
        return ImageFont.truetype("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf", size)
    except OSError:
        return ImageFont.load_default()


def grid(value, cell_width=373):
    """One ruled row with `value` centred in the LOT cell, drawn as the form draws it."""
    W, H = 2550, 200
    img = Image.new("L", (W, H), 255)
    d = ImageDraw.Draw(img)
    x0, x1 = 153, 153 + cell_width
    d.line((0, 20, W, 20), fill=0, width=4)          # rules above and below the row
    d.line((0, 120, W, 120), fill=0, width=4)
    d.line((x0, 20, x0, 120), fill=0, width=4)
    d.line((x1, 20, x1, 120), fill=0, width=4)
    # The scan carries a faint stray rule a little inside the cell's left edge. This is
    # what a margin that does not scale leaves in the crop, and tesseract reads it as a
    # character: Lot 11 came back as 14, and 44.
    d.line((x0 + 25, 22, x0 + 25, 118), fill=150, width=5)
    if value:
        f = _font(46)
        w = d.textlength(value, font=f)
        d.text(((x0 + x1) / 2 - w / 2, 40), value, font=f, fill=0)
    cols = {"LOT": (x0 + x1) / 2, "BLOCK": x1 + 160}
    return img, np.array(img), cols, sorted(cols.values()), x0, x1 + 320


def read_lot(value, **kw):
    img, arr, cols, xs, x0, x1 = grid(value, **kw)
    return cell_read(img, arr, cols, xs, x0, x1, "LOT", 25, 118, 7, 18)


def test_the_margin_scales_with_the_cell_rather_than_being_a_fixed_pad():
    # The fault this holds down: an 18px pad tuned on one form left the neighbouring rule
    # inside the crop on a form whose cells are more than twice as wide, and tesseract
    # read that stroke as a digit.
    assert cell_margin(373, 18) == 59        # wide cell: the share wins
    assert cell_margin(180, 18) == 28
    assert cell_margin(90, 18) == 18         # narrow cell: the floor wins
    assert cell_margin(373, 18) > cell_margin(180, 18) > cell_margin(90, 18)


def test_a_digit_pair_reads_off_a_wide_cell():
    assert read_lot("11")[0] == "11"


def test_the_same_value_reads_off_a_narrow_cell():
    assert read_lot("11", cell_width=180)[0] == "11"


def test_a_three_digit_lot_reads():
    assert read_lot("203")[0] == "203"


def test_an_empty_cell_reads_as_empty_rather_than_debris():
    value, ink = read_lot("")
    assert value == ""
    assert ink < 10


def test_a_cell_that_is_not_in_the_grid_returns_nothing():
    img, arr, cols, xs, x0, x1 = grid("11")
    assert cell_read(img, arr, cols, xs, x0, x1, "DISTRICT", 25, 118, 7, 18) == ("", 0)
