"""Wake County, NC property tax notices.

This form labels its fields in print - Description:, Location:, PIN:, Total Value: - so
the parser finds each label and reads the words sitting on that same line, from the
page-level OCR pass rather than re-scanning each region. That detail matters: the
highlighter boxes on these bills leave a border stroke that fuses with the digit next to
it, and a fresh crop turned the PIN's leading 1 into a 4.
"""

import re

from ..ocr import band_lines, find, money, ocr_box, page_words, value_beside
from ..spec import CountySpec
from ..text import best_name, plausible_name, strip_lead_junk, text_flags

TEXT_FIELDS = ["Description", "Location", "Billed To"]

# "compact" = 1745438299000, "spaced" = 1745 43 8299 000
PIN_FORMAT = "compact"


def extract(img, pin_format=None):
    pin_format = pin_format or PIN_FORMAT
    W, H = img.size
    words, text = page_words(img)
    rec = {"PIN": "", "Description": "", "Location": "", "Billed To": "",
           "Total Value": None, "Account Number": "", "Total Due": None, "Tax Year": ""}
    flags = []

    # ---- account number: the header row and the coupon carry the same value ----
    accts = re.findall(r"\b(\d{10})\b", text)
    if accts:
        rec["Account Number"] = max(set(accts), key=accts.count)
        if len(set(accts)) > 1:
            flags.append("Account Number differs between the bill and the coupon - verify")
    else:
        flags.append("Account Number not found")

    ym = re.search(r"\b(\d{4})/(\d{4})\b", text)
    if ym:
        rec["Tax Year"] = f"{ym.group(1)}/{ym.group(2)}"

    # ---- labelled left-hand block ----
    desc_lbl = find(words, "Description", ymax=H * 0.55)
    loc_lbl = find(words, "Location", ymax=H * 0.55)
    pin_lbl = find(words, "PIN", ymax=H * 0.55)
    tv_lbl = find(words, "Value", after="Total", ymax=H * 0.55)

    # The valuation block sits to the right; stop before it so the two do not run together.
    right_cut = (tv_lbl["block_left"] - 30) if tv_lbl else W * 0.50

    rec["Description"] = value_beside(words, desc_lbl, right_cut)
    rec["Location"] = value_beside(words, loc_lbl, right_cut)
    pin = re.sub(r"^[^0-9A-Za-z]+", "", value_beside(words, pin_lbl, right_cut))
    if pin_format == "compact":
        pin = re.sub(r"\s+", "", pin)
    rec["PIN"] = pin

    # A label that OCR fails to read leaves its value stranded. The labels sit in a fixed
    # order down the left block, so a missing one can be bracketed by its neighbours and
    # the region read directly.
    order = [("Description", desc_lbl), ("Location", loc_lbl), ("PIN", pin_lbl)]
    for k, lbl in order:
        if rec[k] or lbl is not None:
            continue
        if k == "Location" and desc_lbl is not None:
            acre = find(words, "Acreage", ymax=H * 0.55)
            bottom = acre["top"] - 5 if acre else desc_lbl["top"] + 110
            got = ocr_box(img, (desc_lbl["l"], desc_lbl["top"] + 30, right_cut, bottom))
            if got:
                val = re.sub(r"^\s*Locat[a-z]*\s*:?\s*", "", " ".join(got), flags=re.I)
                val = re.sub(r"\s+[a-z]{1,2}$", "", val).strip(" -.,|")
                if val:
                    rec[k] = val
                    flags.append("Location read by position - its label was unreadable")

    for k in ("Description", "Location", "PIN"):
        if not rec[k]:
            flags.append(f"{k} not found")
    if rec["PIN"] and not re.fullmatch(r"[\d ]{10,20}", rec["PIN"].strip()):
        flags.append("PIN is not the expected all-digit format - verify")

    # ---- total value, from the valuation block ----
    # "Total Value:" is two words and OCR sometimes drops the second one, so the row is
    # located by the "Total" label sitting in the same column as the other value labels
    # rather than by requiring the pair.
    if tv_lbl is None:
        col = None
        for nm in ("Real", "Excluded", "Deferred", "Use"):
            lb = find(words, nm, ymax=H * 0.55)
            if lb and lb["l"] > W * 0.45:
                col = lb["l"]
                break
        if col is not None:
            for w in words:
                if w["t"].lower().strip(":.") == "total" and abs(w["l"] - col) < 70 \
                        and w["top"] < H * 0.55:
                    tv_lbl = dict(w, block_left=w["l"])
                    break
    if tv_lbl:
        band = value_beside(words, tv_lbl, min(tv_lbl["l"] + 700, W))
        found = re.findall(r"[\d,]+(?:\.\d{2})?", band.replace("$", ""))
        found = [m for m in found if money(m) and money(m) >= 100]
        if found:
            rec["Total Value"] = money(found[-1])
    if rec["Total Value"] is None:
        m = re.search(r"Total\s+Value:?\s*\$?([\d,]+(?:\.\d{2})?)", text, re.I)
        if m:
            rec["Total Value"] = money(m.group(1))
            flags.append("Total Value read from fallback pattern")

    # Real Value and Total Value agree on these bills unless part of the value is
    # deferred or excluded, so it is a useful confirmation of the figure.
    rv = re.search(r"Real\s+Value:?\s*\$?([\d,]+)", text, re.I)
    if rv and rec["Total Value"] is not None:
        r = money(rv.group(1))
        if r and abs(r - rec["Total Value"]) > max(2, r * 0.005) \
                and not re.search(r"(Deferred|Excluded)\s+Value:?\s*\$?[\d,]*[1-9]",
                                  text, re.I):
            flags.append(f"Total Value {rec['Total Value']:,.0f} differs from Real Value "
                         f"{r:,.0f} - verify")
    elif rec["Total Value"] is None and rv:
        rec["Total Value"] = money(rv.group(1))
        flags.append("Total Value taken from Real Value")
    if rec["Total Value"] is None:
        flags.append("Total Value not found")

    # ---- billed to: the mailing block near the top; no printed label to anchor on ----
    def name_candidate(line):
        cand = strip_lead_junk(re.sub(r"^[^A-Za-z]+", "", line).strip())
        if len(cand) < 4 or cand[0].isdigit():
            return None
        if re.search(r"^(PO BOX|BOX)\b|TAX ADMIN|COUNTY|TOWN OF|RALEIGH NC|"
                     r"CHARLOTTE NC|MAKE CHECK|CITY/STATE|^ADDRESS\b|RETURN THIS|"
                     r"AMOUNT PAID", cand, re.I):
            return None
        return cand

    cands = []
    if desc_lbl:
        blocks = [(W * 0.11, H * 0.17, W * 0.52, desc_lbl["top"] - 300),   # top block
                  (W * 0.05, H * 0.80, W * 0.50, H * 0.92)]                # remittance block
        for box in blocks:
            for ln in ocr_box(img, box):
                cand = name_candidate(ln)
                if cand:
                    cands.append(cand)
                    break
        # A third reading, from the page-level word boxes rather than a fresh crop. Pages
        # are not all registered identically: on a page shifted right, the postal
        # datamatrix drifts into the mailing-block crop and psm 6 returns debris for the
        # whole region. The word boxes are unaffected there, and best_name settles which
        # reading to trust.
        for ln in band_lines(words, H * 0.80, H * 0.93, xmin=W * 0.05, xmax=W * 0.50):
            cand = name_candidate(ln)
            if cand:
                cands.append(cand)
                break
    rec["Billed To"], alt = best_name(cands)
    if alt == "SUFFIX_REPAIRED":
        flags.append("Billed To entity suffix repaired from a near-miss OCR read - verify")
    elif alt:
        flags.append(f"Billed To also read as '{alt}' elsewhere on the page - verify")
    if not rec["Billed To"]:
        flags.append("Billed To not found")
    elif not plausible_name(rec["Billed To"]):
        # Every reading was debris. Better to say so than to put it in the sheet quietly.
        flags.append(f"Billed To read as '{rec['Billed To']}', which does not look like a "
                     f"name - verify")

    # ---- total due: the coupon reads cleanest; the TOTAL DUE box cross-checks it ----
    SEP = r"[\s|:]+"
    coupon = re.search(r"\d{10}" + SEP + r"\d{2}/\d{2}/\d{4}" + SEP + r"\d{2}/\d{2}/\d{4}"
                       + SEP + r"\d{2}/\d{2}/\d{4}" + SEP + r"\$?([\d,]+\.\d{2})", text)
    box = re.search(r"TOTAL\s+DUE\s*\|?\s*\$?([\d,]+\.\d{2})", text, re.I)
    if coupon:
        rec["Total Due"] = money(coupon.group(1))
    elif box:
        rec["Total Due"] = money(box.group(1))
        flags.append("Total Due read from the TOTAL DUE box")
    else:
        alt = re.findall(r"\$([\d,]+\.\d{2})", text)
        if alt:
            rec["Total Due"] = money(alt[-1])
            flags.append("Total Due inferred - verify")
        else:
            flags.append("Total Due not found")

    if coupon and box and abs(money(box.group(1)) - money(coupon.group(1))) > 0.01:
        flags.append("Total Due disagrees between the coupon and the TOTAL DUE box - verify")

    flags += text_flags(rec, TEXT_FIELDS)

    conf = sum(w["conf"] for w in words) / max(len(words), 1)
    return rec, flags, text, round(conf, 1)


SPEC = CountySpec(
    key="wake-nc",
    name="Wake County, NC",
    blurb="Property tax notice - PIN, valuation block, combined county + town total.",
    extract=extract,
    columns=["PIN", "Description", "Location", "Billed To", "Total Value",
             "Account Number", "Total Due", "Tax Year", "Source Page", "OCR Confidence",
             "Review Notes"],
    base_cols=["Account Number", "Description", "Location", "Total Value", "Total Due"],
    extra_cols=["PIN", "Billed To", "Tax Year", "Source Page", "Review Notes"],
    id_fields=["Account Number", "PIN"],
    dedupe_on=["Account Number", "PIN"],
    text_fields=TEXT_FIELDS,
    number_formats={"Total Value": "value", "Total Due": "money", "PIN": "text",
                    "Account Number": "text", "Tax Year": "text", "Source Page": "text"},
    total_cols=["Total Value", "Total Due"],
    widths={"PIN": 20, "Description": 38, "Location": 40, "Billed To": 30,
            "Total Value": 14, "Account Number": 16, "Total Due": 14, "Tax Year": 12,
            "Source Page": 8, "Review Notes": 38},
    payee_col="Billed To",
    output_name="Wake_Tax_Bill_Summary",
    summary_col="Total Due",
    center_cols=["Account Number", "Tax Year", "Source Page"],
    right_cols=["Total Value", "Total Due"],
    notes=[
        "Account Number - the ten-digit value in the header row, cross-checked against "
        "the payment coupon.",
        "PIN - the words beside the PIN: label, spaces removed; flagged if it is not the "
        "expected all-digit format.",
        "Description, Location - the words beside those labels.",
        "Total Value - the valuation block on the right, confirmed against Real Value "
        "unless part of the value is deferred or excluded.",
        "Total Due - the payment coupon, which reads cleanest under highlighter, "
        "cross-checked against the TOTAL DUE box. Municipal districts are already "
        "included in that combined figure.",
    ],
    ai_prompt=(
        "This image is a Wake County, North Carolina property tax notice. Return ONLY a "
        "JSON object with keys: pin, description, location, billed_to, total_value, "
        "account_number, total_due. pin, description and location are the values printed "
        "beside those labels. billed_to is the name the notice is addressed to. "
        "total_value is the Total Value figure in the valuation block. total_due is the "
        "TOTAL DUE figure. total_value and total_due are numbers without commas or "
        "currency symbols. account_number keeps its leading zeros as a string. Use null "
        "for anything not visible. No markdown, no explanation."),
    ai_map={"pin": "PIN", "description": "Description", "location": "Location",
            "billed_to": "Billed To", "total_value": "Total Value",
            "account_number": "Account Number", "total_due": "Total Due"},
)
