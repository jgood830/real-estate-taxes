"""The HTTP surface the page talks to."""

import io
import time

import pytest
from fastapi.testclient import TestClient
from openpyxl import load_workbook

from web.main import app


@pytest.fixture(scope="module")
def client():
    return TestClient(app)


@pytest.fixture(scope="module")
def finished(client, wake_pdf):
    with open(wake_pdf, "rb") as fh:
        res = client.post("/api/jobs", data={"county": "wake-nc", "rescan": "false"},
                          files={"file": ("batch_july.pdf", fh, "application/pdf")})
    assert res.status_code == 200
    job = res.json()["job"]
    for _ in range(120):
        body = client.get(f"/api/jobs/{job}").json()
        if body["status"] in ("done", "error"):
            break
        time.sleep(0.5)
    assert body["status"] == "done", body.get("error")
    return job


def test_the_picker_is_offered_every_county(client):
    keys = [c["key"] for c in client.get("/api/counties").json()]
    assert keys == ["frederick-md", "montgomery-md", "wake-nc"]


def test_each_county_advertises_its_columns_and_how_fields_are_found(client):
    wake = next(c for c in client.get("/api/counties").json() if c["key"] == "wake-nc")
    assert "Total Due" in wake["columns"]
    assert wake["notes"]


def test_the_landing_page_is_served(client):
    assert "Tax Bill Processor" in client.get("/").text


def test_an_unknown_county_is_refused(client, wake_pdf):
    with open(wake_pdf, "rb") as fh:
        res = client.post("/api/jobs", data={"county": "atlantis"},
                          files={"file": ("b.pdf", fh, "application/pdf")})
    assert res.status_code == 400


def test_a_file_that_is_not_a_pdf_is_refused(client):
    res = client.post("/api/jobs", data={"county": "wake-nc"},
                      files={"file": ("notes.pdf", io.BytesIO(b"hello"), "application/pdf")})
    assert res.status_code == 400
    assert "not a PDF" in res.json()["detail"]


def test_an_expired_job_says_so_rather_than_500ing(client):
    assert client.get("/api/jobs/deadbeef").status_code == 404


def test_a_finished_run_reports_its_summary(client, finished):
    body = client.get(f"/api/jobs/{finished}").json()
    assert body["summary"]["bills"] == 2
    assert body["summary"]["flagged"] == 0
    assert body["summary"]["total"] == pytest.approx(15874.18)
    assert body["summary"]["total_label"] == "Total Due"


def test_rows_are_only_sent_when_asked_for(client, finished):
    assert "rows" not in client.get(f"/api/jobs/{finished}").json()
    body = client.get(f"/api/jobs/{finished}", params={"rows": True}).json()
    assert len(body["rows"]) == 2
    assert body["rows"][0]["_row"] == 0
    assert body["log"]


def test_corrections_reach_the_workbook(client, finished):
    res = client.post(f"/api/jobs/{finished}/corrections", json={"corrections": [
        {"row": 0, "fields": {"Description": "LOT 12 OAKWOOD SUB PH 2",
                              "Total Due": "9,900.00"}}]})
    assert res.status_code == 200
    row = res.json()["rows"][0]
    assert row["Description"] == "LOT 12 OAKWOOD SUB PH 2"
    assert row["Total Due"] == 9900.0             # kept numeric, comma stripped
    assert row["Review Notes"] == "manually corrected"

    dl = client.get(f"/api/jobs/{finished}/download")
    ws = load_workbook(io.BytesIO(dl.content))["Tax Bills"]
    assert ws.cell(row=6, column=2).value == "LOT 12 OAKWOOD SUB PH 2"
    assert ws.cell(row=6, column=5).value == 9900.0


def test_corrections_cannot_reach_columns_the_parser_owns(client, finished):
    client.post(f"/api/jobs/{finished}/corrections", json={"corrections": [
        {"row": 1, "fields": {"Source Page": 99, "OCR Confidence": 0}}]})
    row = client.get(f"/api/jobs/{finished}",
                     params={"rows": True}).json()["rows"][1]
    assert row["Source Page"] == 2


def test_a_correction_for_a_row_that_is_not_there_is_ignored(client, finished):
    res = client.post(f"/api/jobs/{finished}/corrections", json={"corrections": [
        {"row": 99, "fields": {"Description": "nope"}}]})
    assert res.json()["changed"] == 0


def test_the_workbook_downloads_under_the_county_name(client, finished):
    res = client.get(f"/api/jobs/{finished}/download")
    assert res.status_code == 200
    assert "Wake_Tax_Bill_Summary.xlsx" in res.headers["content-disposition"]
    assert res.headers["content-type"].endswith("spreadsheetml.sheet")


def test_the_csv_downloads_too(client, finished):
    res = client.get(f"/api/jobs/{finished}/download", params={"fmt": "csv"})
    assert res.status_code == 200
    assert res.text.splitlines()[0].startswith("Account Number,")
