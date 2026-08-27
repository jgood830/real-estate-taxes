"""Montgomery County, MD real property consolidated tax bills.

The Lot / Block / District / Sub / Tax Class / Bill # / Account # strip is a ruled grid in
small type, and a plain page-level OCR pass misses that whole row. So the parser finds the
horizontal rules that frame the grid by looking at where the ink runs all the way across
the page, crops each band between rules, enlarges it, and reads the header and value rows
separately. Values are then matched to columns by horizontal position, which is what keeps
Lot and Block from swapping when a cell is blank.
"""

import re

import numpy as np
import pytesseract
from PIL import Image, ImageOps

from ..ocr import band_lines, find, money, page_words, rule_rows, whole, zoom_ocr
from ..spec import CountySpec
from ..text import (best_name, clean_name, damage, looks_like_text, plausible_name,
                    strip_lead_junk, text_flags)

TEXT_FIELDS = ["Property Address", "Property Description", "Billed To"]

CELL_WL = "ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789"

# Share of a grid cell's width treated as border rather than character.
CELL_MARGIN = 0.16

# Below this much ink a cell is empty, not unreadable.
CELL_MIN_INK = 10


def cell_margin(width, floor):
    """How much of a cell's width to trim before reading it.

    A pad tuned on one form leaves the neighbouring rule inside the crop on a form whose
    cells are wider, and tesseract reads that stroke as a character - Lot 11 came back as
    14, and as 44. How much of a cell is border rather than character scales with the
    cell, so the trim is taken as a share of its width, with the tuned value as a floor.
    """
    return max(floor, int(width * CELL_MARGIN))


def locate_grid(img, arr):
    """Find the Lot/Block grid by looking for the pair of rules whose band actually
    contains the LOT and BLOCK headings. Rule contrast varies page to page, so several
    thresholds are tried and the result is validated rather than assumed."""
    H, W = arr.shape
    x0, x1 = int(W * 0.06), int(W * 0.95)
    for thresh in (0.70, 0.60, 0.50, 0.40, 0.30):
        rules = rule_rows(arr, int(H * 0.15), int(H * 0.45), x0, x1, thresh)
        for i in range(len(rules) - 1):
            if not (25 < rules[i + 1] - rules[i] < 120):
                continue
            hdr = zoom_ocr(img, (x0, rules[i] + 12, x1, rules[i + 1] - 8), data=True)
            joined = " ".join(w["t"] for w in hdr).upper()
            if "LOT" in joined and "BLOCK" in joined:
                # The threshold that proved the grid may be too strict to pick up the
                # fainter rules below it, which is where the address band lives. Re-detect
                # at a permissive threshold and re-anchor on the rule just validated.
                full = rule_rows(arr, int(H * 0.15), int(H * 0.45), x0, x1, 0.40)
                if len(full) > len(rules):
                    j = min(range(len(full)), key=lambda k: abs(full[k] - rules[i]))
                    return full, j, hdr, (x0, x1)
                return rules, i, hdr, (x0, x1)
    return [], -1, [], (x0, x1)


def cell_read(img, arr, cols, xs, x0, x1, name, y0, y1, psm, pad):
    """Read one cell of the ruled grid on its own.

    Reading the whole row at once lets a neighbouring cell's border fuse with a character
    (B became OB, 8, or a colon). Bounding each cell by the midpoints between column
    headings and restricting the character set fixes that. Also reports whether the cell
    holds ink, so a mark that cannot be resolved is distinguishable from an empty cell -
    a blank Lot is a real value on common-area bills, not a failure.

    `pad` is a floor, not the margin itself. How much of a cell is border rather than
    character scales with the cell, and a pad tuned on one form leaves the rules inside
    the crop on a wider one - a Lot of 11 read as 14 or 44 because the cell border fused
    with the first digit. The margin is taken as a share of the cell width instead.

    Several page segmentation modes are tried: a cell holding a single character is one
    tesseract often declines at psm 6 but reads at 7, 10 or 13.
    """
    if name not in cols:
        return "", 0
    cx = cols[name]
    i = xs.index(cx)
    lo = (xs[i - 1] + cx) / 2 if i > 0 else x0
    hi = (cx + xs[i + 1]) / 2 if i < len(xs) - 1 else x1
    margin = cell_margin(hi - lo, pad)
    left, right = int(lo) + margin, int(hi) - margin
    if right - left < 15 or y1 - y0 < 10:
        return "", 0
    ink = int((arr[y0:y1, left:right] < 128).sum())
    # A cell with no ink has nothing to read, and tesseract asked to read one anyway
    # answers with debris (BS, 7S, OO) rather than nothing. An empty Lot is a real value
    # on the common-area parcels, so that debris would become a wrong value.
    if ink < CELL_MIN_INK:
        return "", ink
    c = img.crop((left, y0, right, y1))
    c = ImageOps.autocontrast(c.resize((c.width * 4, c.height * 4), Image.LANCZOS))
    for mode in (psm, 7, 10, 13):
        txt = pytesseract.image_to_string(
            c, config=f"--psm {mode} -c tessedit_char_whitelist={CELL_WL}").strip()
        txt = re.sub(r"\s+", "", txt)
        if txt:
            return txt, ink
    return "", ink


def extract(img):
    W, H = img.size
    arr = np.array(img)
    words, text = page_words(img)
    rec = {"Lot": "", "Block": "", "Property Address": "", "Property Description": "",
           "Bill #": "", "Account #": "", "Taxable Assessment": None,
           "Total Annual Amount Due": None, "Billed To": "", "Levy Year": ""}
    flags = []

    ly = re.search(r"LEVY\s+YEAR\s+(\d{4})", text, re.I)
    if ly:
        rec["Levy Year"] = ly.group(1)

    rules, gi, hdr, (x0, x1) = locate_grid(img, arr)

    # ---- the grid: lot, block, bill #, account # ----
    if gi >= 0:
        val = zoom_ocr(img, (x0, rules[gi + 1] + 12, x1,
                             (rules[gi + 2] - 8) if len(rules) > gi + 2
                             else rules[gi + 1] + 66), data=True)
        cols = {}
        for w in hdr:
            k = w["t"].strip(":#|").upper()
            if k in ("LOT", "BLOCK", "DISTRICT", "SUB", "BILL", "ACCOUNT", "CLASS"):
                cols.setdefault(k, w["x"])
        assigned = {}
        for w in val:
            t = w["t"].strip("|=~_-. ")
            if not t or not cols:
                continue
            k = min(cols, key=lambda c: abs(cols[c] - w["x"]))
            assigned.setdefault(k, []).append(t)
        # Stray specks in a ruled cell OCR as extra one-character tokens. Lot is numeric
        # and Block is a short code, so pick the token that fits rather than joining all.
        lot_toks = assigned.get("LOT", [])
        num = [t for t in lot_toks if re.fullmatch(r"\d{1,5}[A-Z]?", t)]
        rec["Lot"] = (num[0] if num else " ".join(lot_toks)).strip()
        blk_toks = [t for t in assigned.get("BLOCK", []) if re.fullmatch(r"[A-Z0-9]{1,4}", t)]
        rec["Block"] = (blk_toks[-1] if blk_toks else
                        " ".join(assigned.get("BLOCK", []))).strip()

        # Re-read Lot and Block cell by cell; that is far more reliable than splitting the
        # whole row, so it overrides the row read whenever it returns something.
        xs = sorted(cols.values())
        vy0, vy1 = rules[gi + 1] + 12, (rules[gi + 2] - 8 if len(rules) > gi + 2
                                        else rules[gi + 1] + 66)
        # Block is the cell that a whole-row read corrupts, because its single character
        # sits between two rules; reading it alone is markedly better. Lot reads correctly
        # from the row, so the isolated read is used only to cross-check it.
        blk, blk_ink = cell_read(img, arr, cols, xs, x0, x1, "BLOCK", vy0, vy1, 6, 30)
        if blk:
            rec["Block"] = blk
        elif blk_ink > 60:
            flags.append("Block cell holds a mark that could not be read - verify")
        else:
            rec["Block"] = ""      # genuinely blank on the bill, which is a real value

        # The isolated read wins for Lot too, on the same reasoning as Block: the row read
        # is what a cell border corrupts, turning 11 into 44. It is only trusted when it
        # comes out Lot-shaped, because a genuinely empty cell has nothing to read and
        # tesseract answers with debris (BS, THSZ) rather than nothing - and an empty Lot
        # is a real value on the common-area parcels.
        lot_cell, _ = cell_read(img, arr, cols, xs, x0, x1, "LOT", vy0, vy1, 7, 18)
        if not re.fullmatch(r"\d{1,5}[A-Z]?", lot_cell or ""):
            lot_cell = ""
        if lot_cell and rec["Lot"] and lot_cell != rec["Lot"]:
            flags.append(f"Lot read as {rec['Lot']} from the row but {lot_cell} from the "
                         f"cell - cell value used")
            rec["Lot"] = lot_cell
        elif lot_cell and not rec["Lot"]:
            rec["Lot"] = lot_cell
        rec["Bill #"] = re.sub(r"\D", "", " ".join(assigned.get("BILL", [])))
        rec["Account #"] = re.sub(r"\D", "", " ".join(assigned.get("ACCOUNT", [])))

        # property address sits two bands below the values row
        if len(rules) > gi + 4:
            addr = zoom_ocr(img, (x0, rules[gi + 3] + 12, x1, rules[gi + 4] - 8))
            if not addr:
                addr = band_lines(words, rules[gi + 3] + 4, rules[gi + 4] - 2,
                                  xmin=x0, xmax=x1)
            rec["Property Address"] = " ".join(addr).strip()
    else:
        flags.append("Lot/Block grid not located")

    if rec["Property Address"]:
        # drop a leading speck token before the house number
        a = re.sub(r"^\s*[A-Za-z]{1,2}\d?\s+(?=\d)", "", rec["Property Address"])
        # a trailing speck looks like a short token; real street suffixes are not specks
        a = re.sub(r"\s+(?!(?:LN|DR|ST|CT|RD|AV|PL|WY|PK|SQ|TR)$)[A-Za-z]{1,2}$", "", a,
                   flags=re.I)
        rec["Property Address"] = a.strip(" -.,|")
    if not rec["Property Address"]:
        m = re.search(r"PROPERTY\s+ADDRESS\s*\n\s*(.{5,60})", text, re.I)
        if m:
            rec["Property Address"] = m.group(1).strip()
            flags.append("Property Address read from fallback pattern")
        else:
            flags.append("Property Address not found")

    # ---- bill # and account # confirmed against the two payment stubs ----
    stub_bill = re.findall(r"\b(\d{8})\b", text)
    stub_acct = [a for a in re.findall(r"\b(0\d{7})\b", text)]
    stub_bill = [b for b in stub_bill if b not in stub_acct]

    if stub_bill:
        common = max(set(stub_bill), key=stub_bill.count)
        if not rec["Bill #"]:
            rec["Bill #"] = common
            flags.append("Bill # taken from the payment stubs")
        elif rec["Bill #"] != common:
            flags.append(f"Bill # from the grid ({rec['Bill #']}) disagrees with the "
                         f"stubs ({common}) - stub value used")
            rec["Bill #"] = common
    if stub_acct:
        common = max(set(stub_acct), key=stub_acct.count)
        if not rec["Account #"]:
            rec["Account #"] = common
            flags.append("Account # taken from the payment stubs")
        elif rec["Account #"] != common:
            flags.append(f"Account # from the grid ({rec['Account #']}) disagrees with the "
                         f"stubs ({common}) - stub value used")
            rec["Account #"] = common

    # ---- property description: the box above the grid ----
    # The value sits in the right-hand column between the DESCRIPTION heading and the grid.
    pd_lbl = find(words, "DESCRIPTION", after="PROPERTY", ymax=H * 0.30, strip=":.#")
    top = (pd_lbl["top"] + pd_lbl["h"] + 5) if pd_lbl else (rules[gi] - 200 if gi >= 0 else 0)
    bottom = (rules[gi] - 15) if gi >= 0 else top + 110
    if bottom > top:
        cand = [l for l in band_lines(words, top, bottom, xmin=W * 0.66)
                if plausible_name(l) and not re.search(r"DESCRIPTION|REFUSE|BILL|ACCOUNT",
                                                       l, re.I)]
        if cand:
            rec["Property Description"] = cand[-1]
        if damage(rec["Property Description"]) or not looks_like_text(
                rec["Property Description"]):
            # word boxes gave debris; read the box directly instead
            direct = [l for l in zoom_ocr(img, (W * 0.66, top, W * 0.99, bottom), psm=6)
                      if plausible_name(l)
                      and not re.search(r"DESCRIPTION|REFUSE|BILL|ACCOUNT", l, re.I)]
            best = [d for d in direct if looks_like_text(d)]
            if best:
                rec["Property Description"] = best[-1]
            elif direct and damage(direct[-1]) < damage(rec["Property Description"]):
                rec["Property Description"] = direct[-1]
    if not rec["Property Description"]:
        flags.append("Property Description not found")

    # ---- charges table: rate and charge give an independent read of the assessment ----
    charge_rows = re.findall(r"([\d,]{3,12})\s+(\d?\.\d{4})\*?\s+([\d,]+\.\d{2})", text)
    derived = []
    for a, rate, amt in charge_rows:
        r, m = money(rate), money(amt)
        if r and m:
            derived.append(round(m / r * 100))

    ta_lbl = find(words, "ASSESSMENT", after="TAXABLE", ymax=H * 0.45, strip=":.#")
    if ta_lbl:
        for ln in reversed(zoom_ocr(img, (ta_lbl["block_left"] - 90, ta_lbl["top"] - 20,
                                          min(ta_lbl["l"] + 320, W), ta_lbl["top"] + 130))):
            v = whole(ln)
            if v:
                rec["Taxable Assessment"] = v
                break
    if rec["Taxable Assessment"] is None:
        m = re.search(r"TAXABLE\s+ASSESSMENT\s*\n\s*\$?([\d,]+)", text, re.I)
        if m:
            rec["Taxable Assessment"] = whole(m.group(1))

    # Reconcile against the arithmetic. charge / rate * 100 is the assessment the county
    # actually billed on, so it beats any single OCR read of the box.
    # A fee-only bill carries a printed assessment of 0 with no rate lines to derive from.
    if rec["Taxable Assessment"] is None and re.search(
            r"TAXABLE\s+ASSESSMENT\s*\n\s*0\s*$", text, re.I | re.M):
        rec["Taxable Assessment"] = 0.0
    if derived:
        best = max(set(derived), key=derived.count)
        if rec["Taxable Assessment"] is None:
            rec["Taxable Assessment"] = float(best)
            flags.append("Taxable Assessment derived from the charge lines")
        elif abs(rec["Taxable Assessment"] - best) > max(2, best * 0.005):
            flags.append(f"Taxable Assessment read as {rec['Taxable Assessment']:,.0f} but the "
                         f"charge lines imply {best:,.0f} - derived value used")
            rec["Taxable Assessment"] = float(best)
    if rec["Taxable Assessment"] is None:
        # No assessment box and no rate lines: on a fee-only bill that is genuinely zero.
        if re.search(r"WATER\s+QUAL|BAY\s+RESTORATION|PROTECT\s+CHG", text, re.I):
            rec["Taxable Assessment"] = 0.0
            flags.append("Fee-only bill: assessment recorded as 0")
        else:
            flags.append("Taxable Assessment not found")

    # ---- total annual amount due ----
    due_lbl = find(words, "Due", after="Amount", ymax=H * 0.60, strip=":.#")
    if due_lbl:
        for ln in zoom_ocr(img, (due_lbl["l"] + due_lbl["w"], due_lbl["top"] - 12,
                                 due_lbl["l"] + due_lbl["w"] + 500,
                                 due_lbl["top"] + due_lbl["h"] + 12)):
            # A printed amount has exactly two decimals. Taking every digit in the line
            # instead lets a speck past the cents become a third one, and 1,382.52 is
            # then read as 1,382.521 - close enough to survive the cross-check below.
            m = re.search(r"[\d,]+\.\d{2}", ln)
            v = money(m.group(0)) if m else None
            if v:
                rec["Total Annual Amount Due"] = v
                break
    if rec["Total Annual Amount Due"] is None:
        m = re.search(r"Total\s+Annual\s+Amount\s+Due:?\s*\$?([\d,]+\.\d{2})", text, re.I)
        if m:
            rec["Total Annual Amount Due"] = money(m.group(1))

    # The charges table TOTAL is the same figure; use it to confirm or repair.
    tot = [money(m) for m in re.findall(r"\bTOTAL\s+([\d,]+\.\d{2})", text)]
    tot = [t for t in tot if t]
    if tot:
        if rec["Total Annual Amount Due"] is None:
            rec["Total Annual Amount Due"] = tot[0]
        elif abs(tot[0] - rec["Total Annual Amount Due"]) > 0.005:
            flags.append(f"Total Annual Amount Due read as {rec['Total Annual Amount Due']} "
                         f"but the charges table shows {tot[0]:.2f} - table value used")
            rec["Total Annual Amount Due"] = tot[0]
    if rec["Total Annual Amount Due"] is None:
        flags.append("Total Annual Amount Due not found")

    # ---- billed to ----
    top = int(H * 0.13)
    bottom = (rules[gi] - 120) if gi >= 0 else int(H * 0.24)
    cands = []
    blocks = [(W * 0.05, top, W * 0.45, max(bottom, top + 60)),   # block beside the bill
              (W * 0.05, H * 0.63, W * 0.42, H * 0.73),           # second payment stub
              (W * 0.05, H * 0.88, W * 0.42, H * 0.97)]           # first payment stub
    for box in blocks:
        for ln in zoom_ocr(img, box):
            cand = strip_lead_junk(clean_name(ln))
            if re.search(r"AUTO|SCH|DIGIT|Department|Division|Rockville|Finance|"
                         r"Treasury|MONTGOMERY|BINGHAMTON|BOX", cand, re.I):
                continue
            if plausible_name(cand):
                cands.append(cand)
                break
    rec["Billed To"], alt = best_name(cands)
    if alt == "SUFFIX_REPAIRED":
        flags.append("Billed To entity suffix repaired from a near-miss OCR read - verify")
    elif alt:
        flags.append(f"Billed To also read as '{alt}' elsewhere on the page - verify")
    if not rec["Billed To"]:
        flags.append("Billed To not found")

    flags += text_flags(rec, TEXT_FIELDS)
    conf = sum(w["conf"] for w in words) / max(len(words), 1)
    return rec, flags, text, round(conf, 1)


SPEC = CountySpec(
    key="montgomery-md",
    name="Montgomery County, MD",
    blurb="Real property consolidated tax bill - ruled Lot/Block grid, levy year.",
    extract=extract,
    columns=["Lot", "Block", "Property Address", "Property Description", "Bill #",
             "Account #", "Taxable Assessment", "Total Annual Amount Due", "Billed To",
             "Levy Year", "Source Page", "OCR Confidence", "Review Notes"],
    base_cols=["Bill #", "Account #", "Lot", "Block", "Property Address",
               "Property Description", "Taxable Assessment", "Total Annual Amount Due"],
    extra_cols=["Billed To", "Levy Year", "Source Page", "Review Notes"],
    id_fields=["Account #", "Bill #"],
    dedupe_on=["Account #", "Bill #"],
    text_fields=TEXT_FIELDS,
    number_formats={"Taxable Assessment": "int", "Total Annual Amount Due": "money",
                    "Lot": "text", "Block": "text", "Bill #": "text", "Account #": "text",
                    "Levy Year": "text", "Source Page": "text"},
    total_cols=["Taxable Assessment", "Total Annual Amount Due"],
    widths={"Lot": 8, "Block": 8, "Property Address": 34, "Property Description": 30,
            "Bill #": 13, "Account #": 13, "Taxable Assessment": 16,
            "Total Annual Amount Due": 20, "Billed To": 30, "Levy Year": 10,
            "Source Page": 8, "Review Notes": 38},
    payee_col="Billed To",
    output_name="Montgomery_Tax_Bill_Summary",
    summary_col="Total Annual Amount Due",
    center_cols=["Lot", "Block", "Bill #", "Account #", "Levy Year", "Source Page"],
    right_cols=["Taxable Assessment", "Total Annual Amount Due"],
    notes=[
        "Lot - the ruled grid below the property description, read cell by cell; a blank "
        "Lot is a real value on common-area bills, not a failure.",
        "Block - the same grid. Where the value is a single narrow stroke (a letter I, "
        "say) OCR cannot resolve it and the row is flagged for you to read off the bill; "
        "the column is left blank rather than guessed at.",
        "Bill #, Account # - the same grid, cross-checked against the two payment stubs.",
        "Property Address - the band two rules below the grid.",
        "Property Description - the value under the PROPERTY DESCRIPTION heading.",
        "Taxable Assessment - the CURRENT YEAR FULL CASH VALUE box, reconciled against "
        "charge / rate * 100. The thousands comma often reads as a period, so any group "
        "of exactly three digits after a separator is treated as thousands.",
        "Total Annual Amount Due - the value beside that label, cross-checked against the "
        "TOTAL line of the charges table. Only the annual total is captured; the two "
        "semi-annual stubs are used to confirm the bill and account numbers.",
    ],
    ai_prompt=(
        "This image is a Montgomery County, Maryland real property consolidated tax bill. "
        "Return ONLY a JSON object with keys: lot, block, property_address, "
        "property_description, bill_number, account_number, taxable_assessment, "
        "total_annual_amount_due, billed_to. lot and block come from the ruled grid near "
        "the top. property_description is the value under the PROPERTY DESCRIPTION "
        "heading. taxable_assessment is the CURRENT YEAR FULL CASH VALUE TAXABLE "
        "ASSESSMENT figure. total_annual_amount_due is the Total Annual Amount Due. "
        "billed_to is the name the bill is addressed to. taxable_assessment and "
        "total_annual_amount_due are numbers without commas or currency symbols. "
        "bill_number and account_number keep any leading zeros as strings. Use null for "
        "anything not visible. No markdown, no explanation."),
    ai_map={"lot": "Lot", "block": "Block", "property_address": "Property Address",
            "property_description": "Property Description", "bill_number": "Bill #",
            "account_number": "Account #", "taxable_assessment": "Taxable Assessment",
            "total_annual_amount_due": "Total Annual Amount Due", "billed_to": "Billed To"},
)
