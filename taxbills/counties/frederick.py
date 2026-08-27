"""Frederick County, MD real estate tax bills.

This form places the mailing address, the property location, and the legal description
side by side, so reading the page as one block of text scrambles the columns. Instead the
parser locates the printed labels - Property Location, Property Description, Liber,
Charges - and re-reads each region on its own. That is why the three description lines
come out cleanly separated.
"""

import re

from ..ocr import find, money, ocr_box, page_words
from ..spec import CountySpec
from ..text import best_name, strip_lead_junk, text_flags

MONTHS = r"(?:JAN|FEB|MAR|APR|MAY|JUN|JUL|AUG|SEPT?|OCT|NOV|DEC)"

TEXT_FIELDS = ["Property Description 1", "Property Description 2",
               "Property Description 3", "Property Location", "Billed To"]


def extract(img):
    W, H = img.size
    words, text = page_words(img)
    rec = {"Parcel ID": "", "Property Description 1": "", "Property Description 2": "",
           "Property Description 3": "", "Property Location": "", "Billed To": "",
           "Assessment": None, "Bill No.": "", "Total Due": None, "Bill Year": ""}
    flags = []

    # ---- identifiers: the header row and the payment coupon carry the same values ----
    coupon = re.search(r"(\d{2}-\d{6})\s+(\d{4})\s+([A-Z]{2})\s+(\d{6,8})", text)
    header = re.search(
        r"(\d{2}-\d{6})\s+(\d{4})\s+([A-Z]{2})\s+.*?\s(\d{6,8})\s+\d{2}/\d{2}/\d{2}", text)
    src = coupon or header
    if src:
        rec["Parcel ID"], rec["Bill Year"], rec["Bill No."] = (src.group(1), src.group(2),
                                                               src.group(4))
        if coupon and header and coupon.group(4) != header.group(4):
            flags.append("Bill No. differs between the bill and the coupon - verify")
    else:
        pm = re.search(r"\b\d{2}-\d{6}\b", text)
        if pm:
            rec["Parcel ID"] = pm.group(0)
            flags.append("Parcel ID read from fallback pattern")
        else:
            flags.append("Parcel ID not found")
        bm = re.search(r"Bill\s*No\.?\s*[|: ]*(\d{6,8})", text, re.I)
        if bm:
            rec["Bill No."] = bm.group(1)
        else:
            flags.append("Bill No. not found")

    # ---- label anchors ----
    loc_lbl = find(words, "Location", after="Property", ymax=H * 0.45)
    desc_lbl = find(words, "Description", after="Property", ymax=H * 0.45)
    liber = find(words, "Liber", ymax=H * 0.45)
    charges = find(words, "Charges", ymax=H * 0.6)

    right = W - 150
    desc_left = (desc_lbl["block_left"] - 40) if desc_lbl else (
        loc_lbl["block_left"] - 40 if loc_lbl else W * 0.62)

    # ---- property location: between its label and the description label ----
    if loc_lbl:
        bottom = desc_lbl["top"] - 10 if desc_lbl else loc_lbl["top"] + 120
        lines = ocr_box(img, (desc_left, loc_lbl["top"] + loc_lbl["h"] + 5, right, bottom))
        rec["Property Location"] = " ".join(lines).strip()
    if not rec["Property Location"]:
        flags.append("Property Location not found")

    # ---- property description: between its label and the Liber/Folio line ----
    if desc_lbl:
        bottom = liber["top"] - 8 if liber else desc_lbl["top"] + 200
        lines = ocr_box(img, (desc_left, desc_lbl["top"] + desc_lbl["h"] + 5, right, bottom))
        lines = [l for l in lines if not re.fullmatch(r"(?i)liber\s*folio", l)]
        for i in range(min(len(lines), 3)):
            rec[f"Property Description {i + 1}"] = lines[i]
        if len(lines) > 3:
            rec["Property Description 3"] += " " + " ".join(lines[3:])
            flags.append(f"{len(lines)} description lines found - extras merged into column 3")
        if not lines:
            flags.append("Property Description not found")
    elif loc_lbl is not None and liber is not None:
        # The heading itself is sometimes unreadable on bitonal scans, but the Location
        # and Liber labels bracket the description block, so read between them instead.
        lines = ocr_box(img, (desc_left, loc_lbl["top"] + 100, right, liber["top"] - 8))
        lines = [l for l in lines
                 if not re.search(r"^\s*(property\s+)?description\s*$|liber|folio",
                                  l, re.I)]
        for i in range(min(len(lines), 3)):
            rec[f"Property Description {i + 1}"] = lines[i]
        if len(lines) > 3:
            rec["Property Description 3"] += " " + " ".join(lines[3:])
            flags.append(f"{len(lines)} description lines found - extras merged into column 3")
        if not lines:
            flags.append("Property Description not found")
    else:
        flags.append("Property Description label not found")

    # ---- billed to: the mailing block to the left of the description column ----
    cands = []
    if loc_lbl:
        top = loc_lbl["top"] + 20
        bottom = (liber["top"] - 30) if liber else top + 260
        blocks = [(W * 0.10, top, desc_left - 60, bottom),          # block beside the bill
                  (W * 0.05, H * 0.72, W * 0.45, H * 0.86)]         # block on the coupon
        for box in blocks:
            for ln in ocr_box(img, box):
                cand = strip_lead_junk(re.sub(r"^[^A-Za-z]+", "", ln).strip())
                if len(cand) < 4 or cand[0].isdigit():
                    continue
                if re.search(r"^(PO BOX|BOX)\b|FREDERICK COUNTY|TREASURER|MARYLAND",
                             cand, re.I):
                    continue
                cands.append(cand)
                break
    rec["Billed To"], alt = best_name(cands)
    if alt == "SUFFIX_REPAIRED":
        flags.append("Billed To entity suffix repaired from a near-miss OCR read - verify")
    elif alt:
        flags.append(f"Billed To also read as '{alt}' elsewhere on the page - verify")
    if not rec["Billed To"]:
        flags.append("Billed To not found")

    # ---- charges box: assessment and total due ----
    block = ""
    if charges:
        block = "\n".join(ocr_box(img, (charges["l"] - 40, charges["top"] - 10,
                                        charges["l"] + W * 0.55, charges["top"] + 380)))
    hay = block if block else text

    rates = re.findall(r"([\d,]{3,12})\s+\d?\.\d{4,6}\s+[\d,]+\.\d{2}", hay)
    vals = [v for v in (money(r) for r in rates) if v]
    if vals:
        rec["Assessment"] = max(vals)
        if len(set(vals)) > 1:
            flags.append(f"Charge lines show different assessments ({sorted(set(vals))}) "
                         f"- largest used")
    # The charge lines give an independent read: amount / rate * 100 is the assessment the
    # county actually billed on, which beats any single OCR read of the assessment column.
    derived = []
    for _a, _r, _m in re.findall(r"([\d,]{3,12})\s+(\d?\.\d{4,6})\*?\s+([\d,]+\.\d{2})",
                                 hay):
        r, m = money(_r), money(_m)
        if r and m:
            derived.append(round(m / r * 100))
    if derived:
        best = max(set(derived), key=derived.count)
        if rec["Assessment"] is None:
            rec["Assessment"] = float(best)
            flags.append("Assessment derived from the charge lines")
        elif abs(rec["Assessment"] - best) > max(2, best * 0.005):
            flags.append(f"Assessment read as {rec['Assessment']:,.0f} but the charge lines imply "
                         f"{best:,.0f} - derived value used")
            rec["Assessment"] = float(best)
    else:
        alt = re.search(r"Assessment[^\n]*\n[^\n]*?(\d{1,3}(?:,\d{3})+)", hay, re.I)
        if alt:
            rec["Assessment"] = money(alt.group(1))
            flags.append("Assessment read from fallback pattern")
        else:
            flags.append("Assessment not found")

    td = re.search(r"TOTAL\s+DUE\s+\$?([\d,]+\.\d{2})", hay, re.I)
    tt = re.findall(r"TOTAL\s+\$?([\d,]+\.\d{2})", hay, re.I)
    sched = re.search(MONTHS + r"\s+0\.00\s+([\d,]+\.\d{2})", text)
    if td:
        rec["Total Due"] = money(td.group(1))
    elif tt:
        rec["Total Due"] = money(tt[-1])
        flags.append("Total Due read from the TOTAL line")
    elif sched:
        rec["Total Due"] = money(sched.group(1))
        flags.append("Total Due taken from the payment schedule")
    else:
        flags.append("Total Due not found")

    if sched and rec["Total Due"] is not None and \
            abs(money(sched.group(1)) - rec["Total Due"]) > 0.01:
        flags.append("Total Due disagrees with the payment schedule - verify")

    flags += text_flags(rec, TEXT_FIELDS)

    conf = sum(w["conf"] for w in words) / max(len(words), 1)
    return rec, flags, text, round(conf, 1)


SPEC = CountySpec(
    key="frederick-md",
    name="Frederick County, MD",
    blurb="Real estate tax bill - parcel ID, three description lines, assessment.",
    extract=extract,
    columns=["Parcel ID", "Property Description 1", "Property Description 2",
             "Property Description 3", "Property Location", "Billed To", "Assessment",
             "Bill No.", "Total Due", "Bill Year", "Source Page", "OCR Confidence",
             "Review Notes"],
    base_cols=["Bill No.", "Parcel ID", "Property Description 1",
               "Property Description 2", "Property Description 3",
               "Property Location", "Assessment", "Total Due"],
    extra_cols=["Billed To", "Bill Year", "Source Page", "Review Notes"],
    id_fields=["Parcel ID", "Bill No."],
    dedupe_on=["Parcel ID", "Bill No."],
    text_fields=TEXT_FIELDS,
    number_formats={"Assessment": "int", "Total Due": "money", "Parcel ID": "text",
                    "Bill No.": "text", "Bill Year": "text", "Source Page": "text"},
    total_cols=["Assessment", "Total Due"],
    widths={"Parcel ID": 13, "Property Description 1": 24, "Property Description 2": 20,
            "Property Description 3": 26, "Property Location": 26, "Billed To": 30,
            "Assessment": 14, "Bill No.": 12, "Total Due": 14, "Bill Year": 10,
            "Source Page": 8, "Review Notes": 38},
    payee_col="Billed To",
    output_name="Frederick_Tax_Bill_Summary",
    summary_col="Total Due",
    headers={"Property Description 2": "Description 2",
             "Property Description 3": "Description 3"},
    center_cols=["Bill No.", "Bill Year", "Source Page"],
    right_cols=["Assessment", "Total Due"],
    notes=[
        "Parcel ID - the payment coupon row, cross-checked against the header row.",
        "Bill No. - the same row; flagged if the bill and the coupon disagree.",
        "Property Location - between the Property Location and Property Description labels.",
        "Property Description 1-3 - between the description label and the Liber / Folio "
        "line, split by printed line. Extra lines are merged into column 3 and flagged.",
        "Assessment - the Assessment/Units column of the charges box, reconciled against "
        "charge / rate * 100.",
        "Total Due - the TOTAL DUE line, cross-checked against the no-discount month of "
        "the payment schedule.",
    ],
    ai_prompt=(
        "This image is a Frederick County, Maryland real estate tax bill. Return ONLY a JSON "
        "object with keys: parcel_id, description_1, description_2, description_3, "
        "property_location, billed_to, assessment, bill_no, total_due. "
        "description_1/2/3 are the three lines printed under the Property Description "
        "heading, in order. property_location is the line under Property Location. "
        "billed_to is the name the bill is addressed to. assessment is the value in the "
        "Assessment/Units column. total_due is the TOTAL DUE figure. assessment and "
        "total_due are numbers without commas or currency symbols. Use null for anything "
        "not visible. No markdown, no explanation."),
    ai_map={"parcel_id": "Parcel ID", "description_1": "Property Description 1",
            "description_2": "Property Description 2",
            "description_3": "Property Description 3",
            "property_location": "Property Location", "billed_to": "Billed To",
            "assessment": "Assessment", "bill_no": "Bill No.", "total_due": "Total Due"},
)
