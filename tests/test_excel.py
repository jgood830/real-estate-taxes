"""The workbook is the deliverable, so its shape is worth pinning down."""

import io

import pandas as pd
import pytest
from openpyxl import load_workbook

from taxbills import excel
from taxbills.excel import needs_review
from taxbills.pipeline import Result, Settings
from taxbills.registry import get


@pytest.fixture
def result():
    df = pd.DataFrame([
        {"PIN": "1745438299000", "Description": "LOT 12", "Location": "4820 GLENWOOD AVE",
         "Billed To": "HARBOR POINT LLC", "Total Value": 1425000.0,
         "Account Number": "0000529006", "Total Due": 9832.41, "Tax Year": "2024/2025",
         "Source Page": 1, "OCR Confidence": 93.1, "Review Notes": ""},
        {"PIN": "0793221187000", "Description": "LOT 7", "Location": "119 FAYETTEVILLE ST",
         "Billed To": "CARDINAL RIDGE LP", "Total Value": 875500.0,
         "Account Number": "0000731554", "Total Due": 6041.77, "Tax Year": "2024/2025",
         "Source Page": 2, "OCR Confidence": 91.0,
         "Review Notes": "Total Value not found"},
    ], columns=get("wake-nc").columns)
    log = pd.DataFrame([{"Page": 1, "Status": "bill extracted", "OCR Confidence": 93.1,
                         "Notes": ""}])
    return Result(df=df, log_df=log, page_count=2, pages_read=2)


def sheet(result, **kw):
    spec = get("wake-nc")
    data = excel.build(result, spec, Settings(**kw), "batch_july.pdf")
    return load_workbook(io.BytesIO(data))


def test_workbook_has_both_tabs_and_a_title_from_the_filename(result):
    wb = sheet(result)
    assert wb.sheetnames == ["Tax Bills", "Extraction Log"]
    assert wb["Tax Bills"]["A1"].value == "batch_july - Property Tax Bill Summary"


def test_report_title_can_be_overridden(result):
    assert sheet(result, report_title="Q3 Portfolio")["Tax Bills"]["A1"].value \
        == "Q3 Portfolio"


def test_base_columns_only_unless_extras_are_asked_for(result):
    ws = sheet(result)["Tax Bills"]
    assert [c.value for c in ws[5]] == ["Account Number", "Description", "Location",
                                        "Total Value", "Total Due"]
    ws2 = sheet(result, include_extra_cols=True)["Tax Bills"]
    assert "Review Notes" in [c.value for c in ws2[5]]


def test_totals_are_live_formulas_not_pasted_numbers(result):
    ws = sheet(result)["Tax Bills"]
    assert ws.cell(row=8, column=5).value == "=SUM(E6:E7)"
    assert ws.cell(row=8, column=1).value == "TOTAL - 2 bill(s)"


def test_account_numbers_keep_their_leading_zeros(result):
    ws = sheet(result)["Tax Bills"]
    assert ws.cell(row=6, column=1).value == "0000529006"
    assert ws.cell(row=6, column=1).number_format == "@"


def test_date_due_is_left_blank_and_highlighted_for_typing(result):
    ws = sheet(result)["Tax Bills"]
    assert ws["A2"].value == "Date Due:"
    assert ws["B2"].value is None
    assert ws["B2"].fill.fgColor.rgb.endswith("FFF04A")


def test_flagged_rows_are_shaded_and_clean_rows_are_not(result):
    ws = sheet(result)["Tax Bills"]
    assert ws.cell(row=7, column=1).fill.fgColor.rgb.endswith("FFF2CC")   # flagged
    assert not ws.cell(row=6, column=1).fill.fgColor.rgb.endswith("FFF2CC")


def test_currency_format_can_be_switched_off(result):
    assert sheet(result)["Tax Bills"].cell(row=6, column=5).number_format \
        == "$#,##0.00"
    assert sheet(result, currency_format=False)["Tax Bills"].cell(
        row=6, column=5).number_format == "#,##0.00"


@pytest.mark.parametrize("note,flagged", [
    ("", False),
    ("verified", False),
    ("manually corrected", False),
    ("re-read at 400 dpi: Description", False),          # a repair that worked
    ("Assessment read as 1 but the charge lines imply 2 - derived value used", False),
    ("Total Due not found", True),
    ("re-read at 400 dpi: Description; Total Due not found", True),
])
def test_only_open_problems_count_as_needing_review(note, flagged):
    assert needs_review(note) is flagged


def test_csv_carries_the_same_columns(result):
    text = excel.build_csv(result, get("wake-nc"), Settings()).decode()
    assert text.splitlines()[0] == "Account Number,Description,Location,Total Value,Total Due"
