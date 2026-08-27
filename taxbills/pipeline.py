"""Read every page of a PDF with a county's parser and assemble the result table."""

from dataclasses import dataclass, field
from typing import Callable, List, Optional

import pandas as pd
from pdf2image import convert_from_path, pdfinfo_from_path

from .ocr import preprocess, scan_warnings
from .text import merge_cleaner, reconcile_batch, text_flags


@dataclass
class Settings:
    dpi: int = 300              # 300 is the sweet spot; 400 helps on poor scans
    rescan_dpi: Optional[int] = 400   # re-read only pages that flag OCR damage
    page_limit: Optional[int] = None  # e.g. 5 to test on the first few pages
    drop_duplicates: bool = True      # collapse repeats from double-sided scans
    include_extra_cols: bool = False  # add Billed To / year / page / notes to the sheet
    currency_format: bool = True
    report_title: Optional[str] = None   # None names the report after the uploaded file


@dataclass
class Result:
    df: pd.DataFrame
    log_df: pd.DataFrame
    page_count: int
    pages_read: int
    duplicates_dropped: int = 0
    scan_notes: List[str] = field(default_factory=list)

    @property
    def flagged(self):
        if self.df.empty:
            return self.df
        return self.df[self.df["Review Notes"] != ""]


def page_count(pdf_path):
    return pdfinfo_from_path(pdf_path)["Pages"]


def run(pdf_path, spec, settings=None, progress: Callable = None):
    """Extract every bill in `pdf_path` using `spec`.

    `progress(page, last, rec, flags)` is called after each page so a caller can report
    where the run has got to; it is optional.
    """
    settings = settings or Settings()
    total = page_count(pdf_path)
    last = total if settings.page_limit is None else min(settings.page_limit, total)

    records, log = [], []
    for p in range(1, last + 1):
        img = preprocess(convert_from_path(pdf_path, dpi=settings.dpi,
                                           first_page=p, last_page=p)[0])
        rec, flags, text, conf = spec.extract(img)

        # A page whose free-text fields show OCR damage is re-read at higher resolution.
        # Only the flagged pages pay the extra time.
        if settings.rescan_dpi and settings.rescan_dpi > settings.dpi \
                and text_flags(rec, spec.text_fields):
            img2 = preprocess(convert_from_path(pdf_path, dpi=settings.rescan_dpi,
                                                first_page=p, last_page=p)[0])
            rec2 = spec.extract(img2)[0]
            swapped = merge_cleaner(rec, rec2, spec.text_fields)
            flags = [f for f in flags if f not in text_flags(rec2, spec.text_fields)]
            flags = [f for f in flags if "unexpected character" not in f
                     and "stray lower-case" not in f] + text_flags(rec, spec.text_fields)
            if swapped:
                flags.append(f"re-read at {settings.rescan_dpi} dpi: {', '.join(swapped)}")

        if not any(rec.get(f) for f in spec.id_fields):
            log.append({"Page": p, "Status": "skipped - no bill detected",
                        "OCR Confidence": conf, "Notes": ""})
            if progress:
                progress(p, last, None, [])
            continue

        rec["Source Page"] = p
        rec["OCR Confidence"] = conf
        rec["Review Notes"] = "; ".join(flags)
        records.append(rec)
        log.append({"Page": p, "Status": "bill extracted", "OCR Confidence": conf,
                    "Notes": rec["Review Notes"]})
        if progress:
            progress(p, last, rec, flags)

    df = pd.DataFrame(records, columns=spec.columns)

    # Some readings can only be judged against the rest of the batch, not the page they
    # came from. Done here rather than per page because it needs every page first.
    if spec.payee_col and not df.empty:
        for i, (value, note) in enumerate(reconcile_batch(list(df[spec.payee_col]))):
            if note is None:
                continue
            df.at[df.index[i], spec.payee_col] = value
            existing = df.at[df.index[i], "Review Notes"]
            note = f"{spec.payee_col} {note}"
            df.at[df.index[i], "Review Notes"] = f"{existing}; {note}" if existing else note

    dropped = 0
    if settings.drop_duplicates and not df.empty:
        before = len(df)
        df = df.drop_duplicates(subset=spec.dedupe_on, keep="first").reset_index(drop=True)
        dropped = before - len(df)

    return Result(df=df, log_df=pd.DataFrame(log), page_count=total, pages_read=last,
                  duplicates_dropped=dropped,
                  scan_notes=scan_warnings(pdf_path, settings.dpi))
