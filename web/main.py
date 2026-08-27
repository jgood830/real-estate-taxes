"""Tax Bill Processor - pick a county, upload a PDF of scanned bills, get a workbook."""

import math
import os
import shutil
import tempfile

import pandas as pd
from fastapi import Body, FastAPI, File, Form, HTTPException, UploadFile
from fastapi.responses import FileResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles

from taxbills.pipeline import Settings
from taxbills.registry import all_counties, get as get_county

from .jobs import STORE

MAX_UPLOAD_MB = int(os.environ.get("MAX_UPLOAD_MB", "80"))
STATIC = os.path.join(os.path.dirname(__file__), "static")

app = FastAPI(title="Tax Bill Processor")


@app.get("/api/counties")
def counties():
    return [{"key": c.key, "name": c.name, "blurb": c.blurb,
             "columns": c.base_cols, "extra_columns": c.extra_cols,
             "notes": c.notes}
            for c in all_counties()]


@app.post("/api/jobs")
async def create_job(
    county: str = Form(...),
    file: UploadFile = File(...),
    dpi: int = Form(300),
    rescan: bool = Form(True),
    page_limit: int = Form(0),
    drop_duplicates: bool = Form(True),
    include_extra_cols: bool = Form(False),
    report_title: str = Form(""),
):
    spec = get_county(county)
    if spec is None:
        raise HTTPException(400, "Unknown county.")
    if not (file.filename or "").lower().endswith(".pdf"):
        raise HTTPException(400, "Please upload a PDF.")

    workdir = tempfile.mkdtemp(prefix="taxbills-")
    safe = os.path.basename(file.filename).replace("/", "_")
    pdf_path = os.path.join(workdir, safe)
    size = 0
    limit = MAX_UPLOAD_MB * 1024 * 1024
    try:
        with open(pdf_path, "wb") as out:
            while chunk := await file.read(1024 * 1024):
                size += len(chunk)
                if size > limit:
                    raise HTTPException(413, f"That PDF is over the {MAX_UPLOAD_MB} MB "
                                             f"limit. Split it and run the parts.")
                out.write(chunk)
        with open(pdf_path, "rb") as fh:
            if fh.read(5) != b"%PDF-":
                raise HTTPException(400, "That file is not a PDF.")
    except HTTPException:
        shutil.rmtree(workdir, ignore_errors=True)
        raise

    settings = Settings(
        dpi=max(150, min(int(dpi), 600)),
        rescan_dpi=max(int(dpi) + 100, 400) if rescan else None,
        page_limit=int(page_limit) or None,
        drop_duplicates=drop_duplicates,
        include_extra_cols=include_extra_cols,
        report_title=report_title.strip() or None,
    )
    job = STORE.create(spec, safe, pdf_path, workdir, settings)
    return {"job": job.id}


@app.get("/api/jobs/{job_id}")
def job_status(job_id: str, rows: bool = False):
    job = _job(job_id)
    spec = get_county(job.county_key)
    body = {
        "id": job.id, "status": job.status, "message": job.message,
        "error": job.error, "page": job.page, "pages": job.pages,
        "bills": job.bills, "percent": job.progress_pct(),
        "county": job.county_name, "filename": job.filename,
    }
    if job.status == "done" and job.result is not None:
        res = job.result
        body.update({
            "summary": {
                "bills": len(res.df),
                "pages_read": res.pages_read,
                "page_count": res.page_count,
                "flagged": len(res.flagged),
                "duplicates_dropped": res.duplicates_dropped,
                "total_label": spec.summary_col,
                "total": _num(res.df[spec.summary_col].sum()) if not res.df.empty else 0,
                "scan_notes": res.scan_notes,
            },
            "columns": spec.out_cols(job.settings.include_extra_cols),
            "editable": [c for c in spec.columns
                         if c not in ("Source Page", "OCR Confidence", "Review Notes")],
            "headers": {c: spec.heading(c) for c in spec.columns},
            "formats": {c: k for c, k in spec.number_formats.items()
                        if k in ("money", "value", "int")},
            "formats_text": [c for c, k in spec.number_formats.items() if k == "text"],
        })
        if rows:
            body["rows"] = _rows(res.df)
            body["log"] = _records(res.log_df)
    return body


@app.post("/api/jobs/{job_id}/corrections")
def corrections(job_id: str, payload: dict = Body(...)):
    job = _job(job_id)
    if job.status != "done":
        raise HTTPException(409, "That run has not finished.")
    changed = STORE.apply_corrections(job, payload.get("corrections") or [])
    return {"changed": changed, "rows": _rows(job.result.df)}


@app.post("/api/jobs/{job_id}/cancel")
def cancel(job_id: str):
    return {"cancelled": STORE.cancel(job_id)}


@app.get("/api/jobs/{job_id}/download")
def download(job_id: str, fmt: str = "xlsx"):
    job = _job(job_id)
    if job.status != "done":
        raise HTTPException(409, "That run has not finished.")
    spec = get_county(job.county_key)
    stem = spec.output_name
    if fmt == "csv":
        return Response(STORE.csv(job), media_type="text/csv",
                        headers={"Content-Disposition":
                                 f'attachment; filename="{stem}.csv"'})
    return Response(
        STORE.workbook(job),
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": f'attachment; filename="{stem}.xlsx"'})


@app.get("/")
def index():
    return FileResponse(os.path.join(STATIC, "index.html"))


app.mount("/static", StaticFiles(directory=STATIC), name="static")


# ---------------------------------------------------------------- helpers ---

def _job(job_id):
    job = STORE.get(job_id)
    if job is None:
        raise HTTPException(404, "That run has expired - uploads are held for an hour.")
    return job


def _num(v):
    try:
        f = float(v)
        return 0 if math.isnan(f) else f
    except (TypeError, ValueError):
        return 0


def _records(df):
    return [] if df.empty else df.where(pd.notna(df), None).to_dict("records")


def _rows(df):
    if df.empty:
        return []
    out = []
    for i, (_, r) in enumerate(df.iterrows()):
        rec = {k: (None if pd.isna(v) else v) for k, v in r.items()}
        rec["_row"] = i
        out.append(rec)
    return out
