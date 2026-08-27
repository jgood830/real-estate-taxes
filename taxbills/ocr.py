"""Image and OCR primitives shared by every county parser.

These are lifted from the notebooks unchanged: the parsers depend on their exact
behaviour, so the place to change one is here rather than in a county module.
"""

import re
import subprocess

import numpy as np
import pytesseract
from PIL import Image, ImageOps


def preprocess(img):
    # Grayscale + contrast stretch: meaningfully improves OCR on faxed or faded scans.
    return ImageOps.autocontrast(img.convert("L"))


def page_words(img, psm=6):
    """One OCR pass per page. The page text is rebuilt from the word boxes instead of
    calling Tesseract a second time, which roughly halves the time spent per page."""
    d = pytesseract.image_to_data(img, config=f"--psm {psm}",
                                  output_type=pytesseract.Output.DICT)
    words, groups = [], {}
    for i, t in enumerate(d["text"]):
        t = t.strip()
        if not t:
            continue
        w = {"t": t, "l": d["left"][i], "top": d["top"][i], "w": d["width"][i],
             "h": d["height"][i], "conf": float(d["conf"][i])}
        words.append(w)
        groups.setdefault((d["block_num"][i], d["par_num"][i], d["line_num"][i]), []).append(w)
    ordered = []
    for ws in groups.values():
        ws.sort(key=lambda x: x["l"])
        ordered.append((min(x["top"] for x in ws), " ".join(x["t"] for x in ws)))
    ordered.sort()
    return words, "\n".join(t for _, t in ordered)


def find(words, target, after=None, ymin=0, ymax=10 ** 9, strip=":."):
    """Locate a printed label. `after` requires the previous word to match, so
    "Description" only counts when it follows "Property"."""
    tl = target.lower()
    for i, w in enumerate(words):
        if w["t"].lower().strip(strip) != tl:
            continue
        if not (ymin <= w["top"] <= ymax):
            continue
        if after and (i == 0 or words[i - 1]["t"].lower().strip(strip) != after.lower()):
            continue
        # block_left = left edge of the full label, so region crops start at the true
        # left edge of the column rather than mid-label.
        return dict(w, block_left=words[i - 1]["l"] if after and i else w["l"])
    return None


def _clean_lines(raw):
    out = []
    for ln in raw.splitlines():
        ln = re.sub(r"[^A-Za-z0-9,.'&/#()\- ]", " ", ln)
        ln = re.sub(r"\s{2,}", " ", ln).strip(" -.,|")
        if len(ln) > 1:
            out.append(ln)
    return out


def _crop(img, box):
    x0, y0, x1, y1 = [int(v) for v in box]
    x0, y0 = max(x0, 0), max(y0, 0)
    x1, y1 = min(x1, img.size[0]), min(y1, img.size[1])
    return (x0, y0, x1, y1)


def ocr_box(img, box, psm=6):
    """OCR one rectangular region and return its cleaned lines."""
    x0, y0, x1, y1 = _crop(img, box)
    if x1 - x0 < 20 or y1 - y0 < 10:
        return []
    raw = pytesseract.image_to_string(img.crop((x0, y0, x1, y1)), config=f"--psm {psm}")
    return _clean_lines(raw)


def zoom_ocr(img, box, psm=6, up=2, data=False):
    """OCR a region after enlarging it, for small ruled type a page pass drops."""
    x0, y0, x1, y1 = _crop(img, box)
    if x1 - x0 < 20 or y1 - y0 < 8:
        return []
    c = img.crop((x0, y0, x1, y1))
    c = ImageOps.autocontrast(c.resize((c.width * up, c.height * up), Image.LANCZOS))
    if data:
        d = pytesseract.image_to_data(c, config=f"--psm {psm}",
                                      output_type=pytesseract.Output.DICT)
        return [{"t": t.strip(), "x": x0 + d["left"][i] / up + d["width"][i] / (2 * up)}
                for i, t in enumerate(d["text"]) if t.strip()]
    return _clean_lines(pytesseract.image_to_string(c, config=f"--psm {psm}"))


def value_beside(words, lbl, right):
    """The value printed to the right of a label, taken from the words on its line.

    The band that counts as "the same line" is scaled by the label's height, which OCR
    sometimes reports far too tall - a colon fused with ink from the row above turned a
    22px `PIN:` into a 49px box, and the band then reached a whole line up and swallowed
    the Acreage value. So the label's height is capped against what a line on this page
    actually measures. A label boxed sensibly is unaffected.
    """
    if not lbl:
        return ""
    heights = sorted(w["h"] for w in words)
    line_h = heights[len(heights) // 2] if heights else lbl["h"]
    height = min(lbl["h"], line_h * 1.4)
    cy = lbl["top"] + lbl["h"] / 2
    band = [w for w in words
            if lbl["l"] + lbl["w"] - 5 < w["l"] < right
            and abs(w["top"] + w["h"] / 2 - cy) < height * 0.8]
    v = " ".join(w["t"] for w in sorted(band, key=lambda x: x["l"]))
    return re.sub(r"\s{2,}", " ", v).strip(" -:|")


def band_lines(words, y0, y1, xmin=0, xmax=10 ** 9, gap=26):
    """Group already-OCR'd words into printed lines within a region. Reuses the page pass
    instead of paying for another crop-and-read."""
    band = [w for w in words if y0 < w["top"] < y1 and xmin <= w["l"] <= xmax]
    rows, cur, last = [], [], None
    for w in sorted(band, key=lambda x: x["top"]):
        if last is not None and w["top"] - last > gap:
            rows.append(cur)
            cur = []
        cur.append(w)
        last = w["top"]
    if cur:
        rows.append(cur)
    out = []
    for r in rows:
        t = " ".join(x["t"] for x in sorted(r, key=lambda y: y["l"]))
        t = re.sub(r"\s{2,}", " ", t).strip(" -.,|")
        if len(t) > 1:
            out.append(t)
    return out


def rule_rows(arr, y0, y1, x0, x1, thresh):
    """Rows where ink runs most of the way across - the horizontal rules of a grid."""
    dark = (arr[y0:y1, x0:x1] < 160).sum(axis=1)
    rows = np.where(dark > thresh * (x1 - x0))[0]
    rules, prev = [], -99
    for r in rows:
        if r - prev > 6:
            rules.append(y0 + int(r))
        prev = r
    return rules


def money(s):
    try:
        return float(str(s).replace(",", "").replace("$", "").strip())
    except Exception:
        return None


def whole(s):
    """Parse a whole-dollar figure. OCR frequently reads the thousands comma as a period,
    so `5,000` arrives as `5.000` and would otherwise parse as five dollars. Any group of
    exactly three digits after a separator is treated as a thousands group."""
    s = re.sub(r"[^0-9,.]", "", str(s))
    s = re.sub(r"[.,](\d{3})\b", r"\1", s)
    return money(s)


def embedded_ppi(path, pages=3):
    """What resolution is actually in the PDF, which is not always what the scanner was
    set to - a file-size cap or a later "reduce file size" step can silently halve it."""
    found = []
    try:
        out = subprocess.run(["pdfimages", "-list", path], capture_output=True,
                             text=True, timeout=120).stdout.splitlines()
    except Exception:
        return found
    for ln in out[2:]:
        f = ln.split()
        if len(f) > 13 and f[2] == "image" and int(f[0]) <= pages:
            try:
                found.append((int(f[0]), int(f[12]), f[5]))   # page, x-ppi, colour
            except ValueError:
                pass
    return found


def scan_warnings(path, dpi):
    """Plain-language notes about the scan quality, shown to the user before the run."""
    scan = embedded_ppi(path)
    if not scan:
        return []
    ppi = min(s[1] for s in scan)
    mode = scan[0][2]
    notes = []
    if ppi < 200:
        notes.append(f"Scanned at {ppi} ppi, well below what these bills need. Expect OCR "
                     f"errors in the small print; re-scanning at 300 ppi will help more "
                     f"than any setting here.")
    elif ppi < 300:
        notes.append(f"Scanned at {ppi} ppi - workable, but below the 300 ppi these "
                     f"parsers are tuned for. Check the flagged rows carefully.")
    if mode == "rgb":
        notes.append("Scanned in colour. Greyscale at the same resolution gives cleaner "
                     "text and smaller files.")
    if ppi > dpi:
        notes.append(f"The file holds {ppi} ppi but this run reads at {dpi}. Raising the "
                     f"resolution would use detail that is already there.")
    return notes
