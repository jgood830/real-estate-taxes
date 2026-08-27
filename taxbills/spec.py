"""What the pipeline and the workbook builder need to know about a county.

Adding a county means writing one module that builds a CountySpec: an `extract`
function that reads a page image, and the column metadata that shapes the workbook.
Nothing else in the app needs to change.
"""

from dataclasses import dataclass, field
from typing import Callable, Dict, List, Optional

# How a column is written to the sheet.
#   money -> $#,##0.00      value -> $#,##0      int -> #,##0      text -> @ (keeps
#   leading zeros)
FORMATS = ("money", "value", "int", "text")


@dataclass
class CountySpec:
    key: str                       # url-safe id, e.g. "frederick-md"
    name: str                      # "Frederick County, MD"
    blurb: str                     # one line describing the form, shown in the picker

    extract: Callable              # (PIL image) -> (rec, flags, text, confidence)

    columns: List[str]             # every field the parser produces, in dataframe order
    base_cols: List[str]           # columns always written to the sheet
    extra_cols: List[str]          # columns added when "include extra columns" is on

    id_fields: List[str]           # a page with all of these empty holds no bill
    dedupe_on: List[str]           # duplicate pages collapse on these
    text_fields: List[str]         # free-text fields eligible for the high-dpi re-read

    number_formats: Dict[str, str]  # column -> one of FORMATS
    total_cols: List[str]          # columns that get a SUM row
    widths: Dict[str, int]

    output_name: str               # download filename stem
    summary_col: str               # the money column quoted in the run summary

    payee_col: Optional[str] = None    # reconciled across the batch after every page
    headers: Dict[str, str] = field(default_factory=dict)   # column -> sheet heading
    center_cols: List[str] = field(default_factory=list)
    right_cols: List[str] = field(default_factory=list)
    notes: List[str] = field(default_factory=list)          # "how each field is found"
    ai_prompt: Optional[str] = None                         # Appendix B re-read prompt
    ai_map: Dict[str, str] = field(default_factory=dict)    # json key -> column

    def out_cols(self, include_extra: bool) -> List[str]:
        return self.base_cols + (self.extra_cols if include_extra else [])

    def heading(self, col: str) -> str:
        return self.headers.get(col, col)
