import os
import sys

import pytest
from PIL import Image, ImageDraw, ImageFont

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

W, H = 2550, 3300      # 8.5 x 11 at 300 dpi


def _font(size, bold=False):
    path = "/usr/share/fonts/truetype/dejavu/DejaVuSans%s.ttf" % ("-Bold" if bold else "")
    try:
        return ImageFont.truetype(path, size)
    except OSError:
        return ImageFont.load_default()


def _wake_page(acct, pin, desc, loc, name, value, due, noisy_top=False):
    """A stand-in for a Wake County notice: the same labels in the same places, which is
    what the parser anchors on."""
    img = Image.new("L", (W, H), 255)
    d = ImageDraw.Draw(img)
    f, fb, fs = _font(34), _font(38, True), _font(28)
    d.text((150, 150), "WAKE COUNTY, NORTH CAROLINA", font=fb, fill=0)
    d.text((150, 205), "2024/2025 PROPERTY TAX NOTICE", font=f, fill=0)
    d.text((1700, 160), "Account Number", font=fs, fill=0)
    d.text((1700, 205), acct, font=fb, fill=0)
    d.text((330, 620), name, font=f, fill=0)
    d.text((330, 670), "1200 MAIN STREET SUITE 400", font=f, fill=0)
    d.text((330, 720), "RALEIGH NC 27601-1234", font=f, fill=0)
    if noisy_top:
        # Pages are not all registered identically. On one shifted right, the postal
        # datamatrix drifts into the mailing-block crop and that whole region reads as
        # debris - the remittance block at the bottom is then the only clean copy.
        for gx in range(300, 640, 12):
            for gy in range(600, 745, 12):
                if (gx // 12 + gy // 12) % 3:
                    d.rectangle((gx, gy, gx + 9, gy + 9), fill=0)
    y = 1180
    for lbl, val in (("Description:", desc), ("Location:", loc),
                     ("Acreage:", "0.4500"), ("PIN:", pin)):
        d.text((200, y), lbl, font=f, fill=0)
        d.text((560, y), val, font=f, fill=0)
        y += 70
    y = 1180
    for lbl, val in (("Real Value:", f"{value:,}"), ("Deferred Value:", "0"),
                     ("Excluded Value:", "0"), ("Total Value:", f"{value:,}")):
        d.text((1500, y), lbl, font=f, fill=0)
        d.text((1950, y), val, font=f, fill=0)
        y += 70
    d.rectangle((1450, 1860, 2350, 1940), outline=0, width=3)
    d.text((1480, 1875), "TOTAL DUE", font=fb, fill=0)
    d.text((2050, 1875), f"${due:,.2f}", font=fb, fill=0)
    d.text((250, 2700), name, font=f, fill=0)
    d.text((250, 2750), "1200 MAIN STREET SUITE 400", font=f, fill=0)
    d.text((200, 3050), f"{acct}   07/15/2024   09/01/2024   01/06/2025   ${due:,.2f}",
           font=fs, fill=0)
    return img


def _blank_page():
    img = Image.new("L", (W, H), 255)
    ImageDraw.Draw(img).text((200, 200), "This page intentionally left blank",
                             font=_font(34), fill=0)
    return img


WAKE_BILLS = [
    ("0000529006", "1745438299000", "LOT 12 OAKWOOD SUBDIVISION", "4820 GLENWOOD AVE",
     "HARBOR POINT HOLDINGS LLC", 1425000, 9832.41),
    ("0000731554", "0793221187000", "LOT 7 BLK C WESTGATE PARK", "119 FAYETTEVILLE ST",
     "CARDINAL RIDGE PARTNERS LP", 875500, 6041.77),
]


def _write(pages, path):
    pages[0].save(path, "PDF", resolution=300.0, save_all=True, append_images=pages[1:])
    return str(path)


@pytest.fixture(scope="session")
def wake_pdf(tmp_path_factory):
    pages = [_wake_page(*b) for b in WAKE_BILLS]
    return _write(pages, tmp_path_factory.mktemp("pdf") / "wake.pdf")


@pytest.fixture(scope="session")
def wake_pdf_obscured_mailing_block(tmp_path_factory):
    pages = [_wake_page(*WAKE_BILLS[0], noisy_top=True)]
    return _write(pages, tmp_path_factory.mktemp("pdf") / "wake_obscured.pdf")


@pytest.fixture(scope="session")
def wake_pdf_with_blank(tmp_path_factory):
    """A cover sheet, then the bills, then a repeat of the first - what a double-sided
    scan of a real batch looks like."""
    pages = [_blank_page()] + [_wake_page(*b) for b in WAKE_BILLS] \
        + [_wake_page(*WAKE_BILLS[0])]
    return _write(pages, tmp_path_factory.mktemp("pdf") / "wake_messy.pdf")
