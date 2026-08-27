"""End-to-end reads of a rendered PDF. Slower than the unit tests - these actually run
OCR - but they are what proves a parser still reads a page."""

import pytest

from taxbills.pipeline import Settings, run
from taxbills.registry import all_counties, get


@pytest.fixture(scope="module")
def wake(wake_pdf):
    return run(wake_pdf, get("wake-nc"), Settings(rescan_dpi=None))


def test_every_bill_becomes_a_row(wake):
    assert len(wake.df) == 2
    assert wake.pages_read == 2


def test_fields_come_off_the_page_intact(wake):
    row = wake.df.iloc[0]
    assert row["Account Number"] == "0000529006"
    assert row["PIN"] == "1745438299000"
    assert row["Description"] == "LOT 12 OAKWOOD SUBDIVISION"
    assert row["Location"] == "4820 GLENWOOD AVE"
    assert row["Billed To"] == "HARBOR POINT HOLDINGS LLC"
    assert row["Total Value"] == 1425000
    assert row["Total Due"] == 9832.41
    assert row["Tax Year"] == "2024/2025"


def test_a_clean_page_raises_no_flags(wake):
    assert list(wake.df["Review Notes"]) == ["", ""]
    assert wake.flagged.empty


def test_pages_with_no_bill_are_skipped_and_logged(wake_pdf_with_blank):
    res = run(wake_pdf_with_blank, get("wake-nc"), Settings(rescan_dpi=None))
    statuses = list(res.log_df["Status"])
    assert statuses[0] == "skipped - no bill detected"
    assert statuses.count("bill extracted") == 3


def test_repeated_pages_collapse_to_one_row(wake_pdf_with_blank):
    res = run(wake_pdf_with_blank, get("wake-nc"), Settings(rescan_dpi=None))
    assert len(res.df) == 2
    assert res.duplicates_dropped == 1

    kept = run(wake_pdf_with_blank, get("wake-nc"),
               Settings(rescan_dpi=None, drop_duplicates=False))
    assert len(kept.df) == 3


def test_the_payee_survives_an_unreadable_mailing_block(wake_pdf_obscured_mailing_block):
    # The name is printed more than once; a block that reads as debris should not decide
    # the answer when a clean copy exists elsewhere on the page.
    res = run(wake_pdf_obscured_mailing_block, get("wake-nc"), Settings(rescan_dpi=None))
    assert res.df.iloc[0]["Billed To"] == "HARBOR POINT HOLDINGS LLC"


def test_a_payee_that_reads_as_debris_everywhere_is_flagged(monkeypatch):
    # Nothing can be recovered here, so the row must say so rather than carry the debris
    # into the sheet quietly.
    import taxbills.counties.wake as wk
    monkeypatch.setattr(wk, "best_name", lambda cands: ("SEAT IIILO OF LUDO YL L 190", None))
    from PIL import Image
    rec, flags, _, _ = wk.extract(Image.new("L", (2550, 3300), 255))
    assert any("does not look like a name" in f for f in flags)


def test_page_limit_stops_early(wake_pdf):
    res = run(wake_pdf, get("wake-nc"), Settings(rescan_dpi=None, page_limit=1))
    assert res.pages_read == 1 and res.page_count == 2
    assert len(res.df) == 1


def test_progress_is_reported_for_every_page(wake_pdf):
    seen = []
    run(wake_pdf, get("wake-nc"), Settings(rescan_dpi=None),
        progress=lambda p, last, rec, flags: seen.append((p, last)))
    assert seen == [(1, 2), (2, 2)]


def test_detail_already_in_the_file_but_not_being_read_is_pointed_out(wake_pdf):
    # The file holds 300 ppi; reading at 200 throws away detail that is already there.
    res = run(wake_pdf, get("wake-nc"), Settings(dpi=200, rescan_dpi=None, page_limit=1))
    assert any("300 ppi" in n and "200" in n for n in res.scan_notes)


def test_no_scan_advice_when_the_file_matches_how_it_is_read(wake_pdf):
    res = run(wake_pdf, get("wake-nc"), Settings(dpi=300, rescan_dpi=None, page_limit=1))
    assert res.scan_notes == []


@pytest.mark.parametrize("spec", all_counties(), ids=lambda s: s.key)
def test_every_county_spec_is_internally_consistent(spec):
    known = set(spec.columns)
    assert set(spec.base_cols) <= known
    assert set(spec.extra_cols) <= known
    assert set(spec.number_formats) <= known
    assert set(spec.total_cols) <= set(spec.base_cols)
    assert set(spec.dedupe_on) <= known
    assert set(spec.id_fields) <= known
    assert set(spec.text_fields) <= known
    assert set(spec.ai_map.values()) <= known
    assert set(spec.base_cols + spec.extra_cols) <= set(spec.widths)
    assert spec.summary_col in spec.base_cols
    assert {"Source Page", "OCR Confidence", "Review Notes"} <= known
