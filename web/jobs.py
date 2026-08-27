"""In-process job store.

OCR runs at seconds per page, which is far too slow to answer an HTTP request, so an
upload starts a background job and the page polls it. Jobs live in memory and their
uploads in a temp directory: nothing survives a restart, which is what you want for
documents that carry account numbers.
"""

import shutil
import tempfile
import threading
import time
import traceback
import uuid
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from typing import Dict, Optional

import pandas as pd

from taxbills import excel, pipeline
from taxbills.pipeline import Settings

# OCR is CPU-bound, so more workers than cores just makes every job slower.
POOL = ThreadPoolExecutor(max_workers=2)

# A job is dropped this long after it finishes, taking its uploaded PDF with it.
TTL_SECONDS = 60 * 60


@dataclass
class Job:
    id: str
    county_key: str
    county_name: str
    filename: str
    pdf_path: str
    workdir: str
    settings: Settings
    status: str = "queued"          # queued | running | done | error | cancelled
    page: int = 0
    pages: int = 0
    bills: int = 0
    message: str = ""
    error: str = ""
    created: float = field(default_factory=time.time)
    finished: Optional[float] = None
    result: object = None
    cancel: threading.Event = field(default_factory=threading.Event)
    lock: threading.Lock = field(default_factory=threading.Lock)

    def progress_pct(self):
        if self.status == "done":
            return 100
        return int(self.page / self.pages * 100) if self.pages else 0


class Cancelled(Exception):
    pass


class JobStore:
    def __init__(self):
        self._jobs: Dict[str, Job] = {}
        self._lock = threading.Lock()

    def create(self, county, filename, pdf_path, workdir, settings):
        job = Job(id=uuid.uuid4().hex, county_key=county.key, county_name=county.name,
                  filename=filename, pdf_path=pdf_path, workdir=workdir,
                  settings=settings)
        with self._lock:
            self._jobs[job.id] = job
        POOL.submit(self._run, job, county)
        return job

    def get(self, job_id) -> Optional[Job]:
        self._sweep()
        with self._lock:
            return self._jobs.get(job_id)

    def cancel(self, job_id):
        job = self.get(job_id)
        if job and job.status in ("queued", "running"):
            job.cancel.set()
            return True
        return False

    def _run(self, job, county):
        try:
            job.status = "running"
            job.pages = pipeline.page_count(job.pdf_path)
            if job.settings.page_limit:
                job.pages = min(job.pages, job.settings.page_limit)

            def progress(page, last, rec, flags):
                if job.cancel.is_set():
                    raise Cancelled()
                job.page, job.pages = page, last
                if rec is not None:
                    job.bills += 1
                    job.message = f"Page {page} of {last} - {job.bills} bill(s) so far"
                else:
                    job.message = f"Page {page} of {last} - no bill on this page"

            job.result = pipeline.run(job.pdf_path, county, job.settings, progress)
            job.bills = len(job.result.df)
            job.status = "done"
            job.message = f"{job.bills} bill(s) extracted"
        except Cancelled:
            job.status = "cancelled"
            job.message = "Cancelled"
            self._discard_upload(job)
        except Exception as exc:                       # surfaced to the page as-is
            job.status = "error"
            job.error = f"{type(exc).__name__}: {exc}"
            job.message = "Extraction failed"
            traceback.print_exc()
        finally:
            job.finished = time.time()

    def apply_corrections(self, job, corrections):
        """corrections: [{"row": int, "fields": {col: value}}]. Returns rows changed.

        Mirrors the notebooks' corrections step: values are replaced and the row is
        re-labelled 'manually corrected', which clears its amber shading.
        """
        df = job.result.df
        spec_cols = set(df.columns)
        changed = 0
        with job.lock:
            for item in corrections:
                i = item.get("row")
                if not isinstance(i, int) or not (0 <= i < len(df)):
                    continue
                fields = item.get("fields") or {}
                touched = False
                for col, val in fields.items():
                    if col not in spec_cols or col in ("Review Notes", "Source Page",
                                                       "OCR Confidence"):
                        continue
                    df.at[df.index[i], col] = _coerce(df[col], val)
                    touched = True
                if item.get("verified") and not touched:
                    df.at[df.index[i], "Review Notes"] = "verified"
                    changed += 1
                elif touched:
                    df.at[df.index[i], "Review Notes"] = "manually corrected"
                    changed += 1
        return changed

    def workbook(self, job):
        return excel.build(job.result, _county(job), job.settings, job.filename)

    def csv(self, job):
        return excel.build_csv(job.result, _county(job), job.settings)

    def _discard_upload(self, job):
        shutil.rmtree(job.workdir, ignore_errors=True)

    def _sweep(self):
        cutoff = time.time() - TTL_SECONDS
        with self._lock:
            stale = [j for j in self._jobs.values()
                     if j.finished and j.finished < cutoff]
            for j in stale:
                self._jobs.pop(j.id, None)
        for j in stale:
            self._discard_upload(j)


def _coerce(series, val):
    """Keep a corrected value in the column's own type, so a money column stays numeric
    and an account number keeps its leading zeros."""
    if val is None:
        return val
    if pd.api.types.is_numeric_dtype(series):
        try:
            return float(str(val).replace(",", "").replace("$", "").strip())
        except ValueError:
            return val
    return str(val)


def _county(job):
    from taxbills.registry import get
    return get(job.county_key)


STORE = JobStore()
