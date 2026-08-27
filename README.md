# Tax Bill Processor

A web app that reads a batch of scanned county real estate tax bills and produces the
formatted Excel workbook used for tracking and reporting - one row per bill.

Pick a county, upload the PDF, watch it read, correct anything it flagged, download the
workbook. It is the three Colab notebooks (Frederick, Montgomery, Wake) turned into one
tool, with the county-specific parsing kept intact and everything they had in common
factored out.

## Running it

Needs Tesseract and Poppler, which are system packages rather than pip ones:

```bash
sudo apt-get install -y tesseract-ocr poppler-utils     # macOS: brew install tesseract poppler
pip install -r requirements.txt
./run.sh                                                # http://127.0.0.1:8000
```

Or with Docker, which brings its own:

```bash
docker build -t tax-bill-processor .
docker run -p 8000:8000 tax-bill-processor
```

```bash
python3 -m pytest tests -q     # 79 tests; the pipeline ones render PDFs and run real OCR
```

## Counties

| County | Form | Columns in the workbook |
|---|---|---|
| Frederick County, MD | Real estate tax bill | Bill No., Parcel ID, three description lines, Property Location, Assessment, Total Due |
| Montgomery County, MD | Real property consolidated tax bill | Bill #, Account #, Lot, Block, Property Address, Property Description, Taxable Assessment, Total Annual Amount Due |
| Wake County, NC | Property tax notice | Account Number, Description, Location, Total Value, Total Due |

The three forms have nothing structurally in common, which is why each has its own
parser. The picker shows what each one produces and how every field is found.

## How a run works

OCR takes seconds per page, far too long to answer an HTTP request, so an upload starts a
background job and the page polls it. Progress is live, and a long run can be cancelled.

1. **Read** - each page is rendered at 300 dpi, greyscaled and contrast-stretched, then
   read once with Tesseract. The parsers work from the word boxes of that single pass
   wherever they can, and re-read a specific region only where the layout demands it.
2. **Cross-check** - values that appear twice on a bill are compared: the coupon against
   the header, the grid against the payment stubs, the printed assessment against
   charge / rate * 100. Where they disagree, the more reliable source wins and the row
   carries a note saying so.
3. **Re-read** - a page whose free-text fields show OCR damage is read again at 400 dpi,
   and the cleaner reading of each field is kept, token by token. Only the damaged pages
   pay the extra time.
4. **Review** - rows the parser was not confident about are listed first and shaded. Any
   cell can be edited in the browser; saved corrections go into the workbook.
5. **Deliver** - a formatted `.xlsx` with a blank highlighted **Date Due** field to fill
   in, banded rows, live `SUM` totals, an autofilter, landscape print setup, and an
   Extraction Log tab recording what happened on every page. CSV is there too.

Uploads live in a temp directory and are deleted an hour after the run finishes.

## Adding a county

One module in `taxbills/counties/`, exporting a `SPEC`:

```python
def extract(img):
    ...
    return record, flags, raw_text, confidence

SPEC = CountySpec(key="…", name="…", extract=extract, columns=[…], base_cols=[…], …)
```

`extract` reads one page image and returns the fields it found, a list of notes for
anything that needs a person's eye, the raw OCR text, and a confidence score. The
`CountySpec` around it says which columns exist, which identify a bill, how each is
formatted, and how wide it should be. Add it to `SPECS` in
`taxbills/counties/__init__.py` and it appears in the dropdown - the pipeline, the
workbook builder, the API and the page all read from the spec.

The shared machinery is worth reusing before writing anything new:

| Module | What is in it |
|---|---|
| `taxbills/ocr.py` | page reads, label lookup, region and zoomed reads, grid rule detection, money parsing, scan-resolution advice |
| `taxbills/text.py` | payee-name resolution across repeated blocks, entity-suffix repair, OCR damage scoring, two-pass merging |
| `taxbills/pipeline.py` | page loop, the high-dpi re-read, duplicate collapsing, progress |
| `taxbills/excel.py` | the workbook, driven entirely by the spec |

## Layout

```
taxbills/            the reading engine, usable without the web app
  ocr.py  text.py  spec.py  registry.py  pipeline.py  excel.py
  counties/          frederick.py  montgomery.py  wake.py
web/                 FastAPI app, background jobs, and the page
  main.py  jobs.py  static/
tests/               unit tests plus end-to-end runs over rendered PDFs
```

## What has been checked against real scans

| County | Batch | Result |
|---|---|---|
| Wake, NC | 26 pages | 26/26 bills, no rows flagged. Every Total Due matches value x combined rate; all PINs 13 digits; 181 of 182 fields identical when re-read at 400 dpi. |
| Frederick, MD | 14 pages | 14/14 bills. Every Total Due matches assessment x combined rate. One payee misread corrected against the batch. |
| Montgomery, MD | 16 pages | 16/16 bills, every Lot and amount matching the bill. Block is unreadable on this form (see below) and every row is flagged for it. |

**Montgomery's Block column.** On the sample batch the value is a single narrow vertical
stroke, which OCR will not resolve at any resolution or segmentation mode tried. The rows
are flagged and the column left blank rather than guessed at, so it needs filling in by
hand in the review step. Everything else on that form reads.

## Notes on accuracy

The parsers are tuned for 300 ppi greyscale scans. Below 200 ppi the small print suffers
and the app says so before you spend time on a run. Highlighter over a figure lowers
contrast, which is why Total Due is read from the payment coupon and confirmed against the
box rather than the other way round. A wrong character that still looks like clean text -
C read as G - cannot be detected automatically and will pass without a flag, so the
flagged rows are a floor on what to check, not a ceiling.
