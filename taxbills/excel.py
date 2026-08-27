"""Build the deliverable workbook from an extraction result.

The layout is the one the notebooks produced - title, a highlighted Date Due field to fill
in once the workbook is open, a banded table with live SUM formulas, and an Extraction Log
tab - driven by the county's column metadata rather than hard-coded per county.
"""

import io
from datetime import datetime

import pandas as pd
from openpyxl import Workbook
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter
from openpyxl.worksheet.page import PageMargins
from openpyxl.worksheet.properties import PageSetupProperties

NAVY = "1F3864"
SLATE = "44546A"
BAND = "F2F6FA"
AMBER = "FFF2CC"
RULE = "BFBFBF"
HIGHLIGHT = "FFF04A"   # manual-entry field

BENIGN_NOTES = ("", "verified", "manually corrected")
# Notes that record a repair which succeeded rather than a problem left open.
REPAIR_PREFIXES = ("re-read at", "derived value used", "stub value used",
                   "table value used", "cell value used")
REPAIR_SUFFIXES = ("- derived value used", "- stub value used", "- table value used",
                   "- cell value used", "- batch value used")


def needs_review(note):
    note = str(note or "")
    if note in BENIGN_NOTES:
        return False
    parts = [p.strip() for p in note.split(";") if p.strip()]
    return not all(p.startswith(REPAIR_PREFIXES) or p.endswith(REPAIR_SUFFIXES)
                   for p in parts)


def build(result, spec, settings, source_name):
    """Return the .xlsx bytes for this run."""
    df = result.df
    out_cols = spec.out_cols(settings.include_extra_cols)
    data = df[out_cols].copy() if not df.empty else pd.DataFrame(columns=out_cols)
    notes_shown = "Review Notes" in out_cols

    money_fmt = '$#,##0.00' if settings.currency_format else '#,##0.00'
    value_fmt = '$#,##0' if settings.currency_format else '#,##0'
    fmt_for = {"money": money_fmt, "value": value_fmt, "int": '#,##0', "text": '@'}

    wb = Workbook()
    ws = wb.active
    ws.title = "Tax Bills"
    n_cols, n_rows = len(out_cols), len(data)
    HEADER_ROW, FIRST_DATA = 5, 6
    thin = Side(style="thin", color=RULE)

    # ---- title, taken from the uploaded file's name ----
    stem = source_name.rsplit(".", 1)[0]
    title = settings.report_title or f"{stem} - Property Tax Bill Summary"

    ws.merge_cells(start_row=1, start_column=1, end_row=1, end_column=n_cols)
    c = ws.cell(row=1, column=1, value=title)
    c.font = Font(name="Arial", size=16, bold=True, color=NAVY)
    c.alignment = Alignment(vertical="center")
    ws.row_dimensions[1].height = 26

    # ---- Date Due: left blank on purpose, to be typed in once the workbook is open ----
    c = ws.cell(row=2, column=1, value="Date Due:")
    c.font = Font(name="Arial", size=11, bold=True, color=NAVY)
    c.alignment = Alignment(horizontal="left", vertical="center")
    entry = ws.cell(row=2, column=2)
    entry.fill = PatternFill("solid", fgColor=HIGHLIGHT)
    entry.border = Border(left=thin, right=thin, top=thin, bottom=thin)
    entry.alignment = Alignment(horizontal="left", vertical="center")
    entry.number_format = "@"
    if n_cols > 2:
        ws.merge_cells(start_row=2, start_column=2, end_row=2, end_column=min(3, n_cols))
    ws.row_dimensions[2].height = 20

    ws.merge_cells(start_row=3, start_column=1, end_row=3, end_column=n_cols)
    sub = (f"Source: {source_name}   |   {spec.name}   |   {n_rows} bill(s)   |   "
           f"Generated {datetime.now():%B %d, %Y at %I:%M %p}")
    c = ws.cell(row=3, column=1, value=sub)
    c.font = Font(name="Arial", size=9, italic=True, color=SLATE)

    # ---- header ----
    for j, name in enumerate(out_cols, start=1):
        c = ws.cell(row=HEADER_ROW, column=j, value=spec.heading(name))
        c.font = Font(name="Arial", size=10, bold=True, color="FFFFFF")
        c.fill = PatternFill("solid", fgColor=NAVY)
        c.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
        c.border = Border(left=thin, right=thin, top=thin, bottom=thin)
    ws.row_dimensions[HEADER_ROW].height = 30

    # ---- data ----
    for i, (_, row) in enumerate(data.iterrows()):
        r = FIRST_DATA + i
        banded = (i % 2 == 1)
        review = needs_review(df.iloc[i].get("Review Notes", ""))
        for j, name in enumerate(out_cols, start=1):
            v = row[name]
            if pd.isna(v):
                v = ""
            c = ws.cell(row=r, column=j, value=v)
            c.font = Font(name="Arial", size=10)
            c.border = Border(left=thin, right=thin, top=thin, bottom=thin)
            kind = spec.number_formats.get(name)
            if kind:
                c.number_format = fmt_for[kind]
            if name in spec.right_cols:
                c.alignment = Alignment(horizontal="right")
            elif name in spec.center_cols:
                c.alignment = Alignment(horizontal="center")
            else:
                c.alignment = Alignment(horizontal="left", vertical="top", wrap_text=True)
            if review and notes_shown and name == "Review Notes":
                c.fill = PatternFill("solid", fgColor=AMBER)
                c.font = Font(name="Arial", size=9, color="7F6000")
            elif review and not notes_shown:
                c.fill = PatternFill("solid", fgColor=AMBER)
            elif banded:
                c.fill = PatternFill("solid", fgColor=BAND)

    # ---- total row (live formulas, not pasted numbers) ----
    if n_rows:
        tr = FIRST_DATA + n_rows
        dbl = Side(style="double", color=NAVY)
        for j, name in enumerate(out_cols, start=1):
            c = ws.cell(row=tr, column=j)
            c.font = Font(name="Arial", size=10, bold=True, color=NAVY)
            c.border = Border(top=dbl)
            if j == 1:
                c.value = f"TOTAL - {n_rows} bill(s)"
            elif name in spec.total_cols:
                col = get_column_letter(j)
                c.value = f"=SUM({col}{FIRST_DATA}:{col}{tr - 1})"
                c.number_format = fmt_for[spec.number_formats.get(name, "money")]
                c.alignment = Alignment(horizontal="right")

    # ---- legend for amber rows when the notes column is hidden ----
    if n_rows and not notes_shown and df["Review Notes"].map(needs_review).any():
        lr = FIRST_DATA + n_rows + 1
        c = ws.cell(row=lr, column=1,
                    value="Rows shaded amber need review - see the Extraction Log tab "
                          "for details.")
        c.font = Font(name="Arial", size=9, italic=True, color="7F6000")
        ws.merge_cells(start_row=lr, start_column=1, end_row=lr, end_column=n_cols)

    # ---- widths, panes, filter, print setup ----
    for j, name in enumerate(out_cols, start=1):
        ws.column_dimensions[get_column_letter(j)].width = spec.widths.get(name, 16)

    ws.freeze_panes = ws.cell(row=FIRST_DATA, column=1)
    if n_rows:
        ws.auto_filter.ref = (f"A{HEADER_ROW}:{get_column_letter(n_cols)}"
                              f"{FIRST_DATA + n_rows - 1}")
    ws.print_title_rows = f"{HEADER_ROW}:{HEADER_ROW}"
    ws.page_setup.orientation = "landscape"
    ws.page_setup.fitToWidth = 1
    ws.page_setup.fitToHeight = 0
    ws.sheet_properties.pageSetUpPr = PageSetupProperties(fitToPage=True)
    ws.page_margins = PageMargins(left=0.4, right=0.4, top=0.6, bottom=0.5)
    ws.sheet_view.showGridLines = False

    # ---- extraction log sheet ----
    ws2 = wb.create_sheet("Extraction Log")
    log_cols = ["Page", "Status", "OCR Confidence", "Notes"]
    for j, name in enumerate(log_cols, start=1):
        c = ws2.cell(row=1, column=j, value=name)
        c.font = Font(name="Arial", size=10, bold=True, color="FFFFFF")
        c.fill = PatternFill("solid", fgColor=SLATE)
        c.alignment = Alignment(horizontal="center")
    for i, (_, row) in enumerate(result.log_df.iterrows(), start=2):
        for j, name in enumerate(log_cols, start=1):
            c = ws2.cell(row=i, column=j, value=row[name])
            c.font = Font(name="Arial", size=10)
            if name == "Notes":
                c.alignment = Alignment(wrap_text=True)
    for col, w in zip("ABCD", (8, 26, 16, 70)):
        ws2.column_dimensions[col].width = w
    ws2.freeze_panes = "A2"
    ws2.sheet_view.showGridLines = False

    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def build_csv(result, spec, settings):
    out_cols = spec.out_cols(settings.include_extra_cols)
    df = result.df
    data = df[out_cols].copy() if not df.empty else pd.DataFrame(columns=out_cols)
    return data.to_csv(index=False).encode("utf-8")
