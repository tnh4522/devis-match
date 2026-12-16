"""Strict Excel (.xlsx) RFQ intake parser and template generator.

Security and demo-scope guardrails:
- Max file size: 1 MB (1,048,576 bytes).
- Max data rows: 50 (`MAX_DEMO_LINES`).
- Required row-1 headers: `line_no` and `request_fr` (exact set, no extra/missing columns).
- Rejects Excel formulas (`data_type == "f"`) and formula-like leading characters
  (`=`, `+`, `-`, `@`, `\\t`, `\\r`, even after whitespace) in any cell.
- Rejects duplicate `line_no`, non-positive/non-integer `line_no`, and blank product rows.
- Preserves the caller's original `line_no` values and verbatim `request_fr` strings.
"""

from __future__ import annotations

import io
import zipfile
from dataclasses import dataclass
from typing import Any

from openpyxl import Workbook, load_workbook
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils.exceptions import InvalidFileException

from app.intake.splitter import MAX_DEMO_LINES

MAX_XLSX_BYTES = 1_048_576  # 1 MB
EXPECTED_HEADERS = ("line_no", "request_fr")
_FORMULA_PREFIXES = ("=", "+", "-", "@", "\t", "\r")


@dataclass(frozen=True)
class ParsedXlsxLine:
    line_no: int
    request_fr: str
    excel_row: int


class XlsxValidationError(ValueError):
    """Structured validation error carrying exact row/column failure details."""

    def __init__(self, message: str, errors: list[dict[str, Any]]) -> None:
        super().__init__(message)
        self.errors = errors


def _is_formula_like(value: Any, data_type: str | None) -> bool:
    if data_type == "f":
        return True
    if isinstance(value, str):
        return value.startswith(_FORMULA_PREFIXES) or value.lstrip().startswith(_FORMULA_PREFIXES)
    return False


def _parse_line_no(value: Any) -> int | None:
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, int):
        return value if value >= 1 else None
    if isinstance(value, float):
        if value.is_integer() and value >= 1:
            return int(value)
        return None
    if isinstance(value, str):
        cleaned = value.strip()
        if cleaned.isdigit():
            parsed = int(cleaned)
            return parsed if parsed >= 1 else None
    return None


def parse_rfq_xlsx(content: bytes, *, filename: str = "upload.xlsx") -> list[ParsedXlsxLine]:
    """Parse and validate an uploaded RFQ `.xlsx` workbook into numbered lines."""
    if not content:
        raise XlsxValidationError(
            "Uploaded file is empty.",
            [{"row": None, "column": None, "message": "Uploaded file contains 0 bytes."}],
        )
    if len(content) > MAX_XLSX_BYTES:
        raise XlsxValidationError(
            f"Uploaded file exceeds the 1 MB limit ({len(content)} bytes).",
            [
                {
                    "row": None,
                    "column": None,
                    "message": (
                        f"File '{filename}' is {len(content)} bytes; "
                        f"maximum allowed size is {MAX_XLSX_BYTES} bytes (1 MB)."
                    ),
                }
            ],
        )

    try:
        wb = load_workbook(io.BytesIO(content), data_only=False, read_only=False)
    except (zipfile.BadZipFile, InvalidFileException, OSError, KeyError, ValueError) as exc:
        raise XlsxValidationError(
            "File is not a valid .xlsx workbook.",
            [{"row": None, "column": None, "message": f"Unable to open workbook: {exc}"}],
        ) from exc

    ws = wb.active
    if ws is None:
        raise XlsxValidationError(
            "Workbook contains no active worksheet.",
            [{"row": None, "column": None, "message": "Workbook has no active worksheet."}],
        )

    # Read row 1 headers, trimming trailing blank columns.
    raw_headers: list[tuple[int, Any, str | None]] = [
        (col_idx, ws.cell(row=1, column=col_idx).value, ws.cell(row=1, column=col_idx).data_type)
        for col_idx in range(1, max(ws.max_column, 2) + 1)
    ]
    while raw_headers and (
        raw_headers[-1][1] is None or str(raw_headers[-1][1]).strip() == ""
    ):
        raw_headers.pop()

    header_errors: list[dict[str, Any]] = []
    col_map: dict[str, int] = {}
    seen_headers: set[str] = set()
    for col_idx, val, dtype in raw_headers:
        if _is_formula_like(val, dtype):
            header_errors.append(
                {
                    "row": 1,
                    "column": f"col {col_idx}",
                    "message": "Header cell must not contain a formula.",
                }
            )
            continue
        name = str(val).strip().lower() if val is not None else ""
        if not name:
            header_errors.append(
                {
                    "row": 1,
                    "column": f"col {col_idx}",
                    "message": "Blank header cell between populated columns.",
                }
            )
            continue
        if name in seen_headers:
            header_errors.append(
                {"row": 1, "column": name, "message": f"Duplicate header column '{name}'."}
            )
            continue
        seen_headers.add(name)
        col_map[name] = col_idx

    missing_cols = [h for h in EXPECTED_HEADERS if h not in col_map]
    extra_cols = [h for h in col_map if h not in EXPECTED_HEADERS]
    if missing_cols:
        header_errors.append(
            {
                "row": 1,
                "column": ", ".join(missing_cols),
                "message": (
                    f"Missing required column(s): {', '.join(missing_cols)}. "
                    "Expected exactly: line_no, request_fr."
                ),
            }
        )
    if extra_cols:
        header_errors.append(
            {
                "row": 1,
                "column": ", ".join(extra_cols),
                "message": (
                    f"Unexpected column(s): {', '.join(extra_cols)}. "
                    "Expected exactly: line_no, request_fr."
                ),
            }
        )
    if header_errors:
        raise XlsxValidationError(
            "Invalid template columns in row 1. Expected exactly: line_no, request_fr.",
            header_errors,
        )

    line_no_col = col_map["line_no"]
    req_col = col_map["request_fr"]

    errors: list[dict[str, Any]] = []
    parsed: list[ParsedXlsxLine] = []
    seen_line_nos: dict[int, int] = {}
    non_empty_rows = 0

    for row_idx in range(2, ws.max_row + 1):
        c_no = ws.cell(row=row_idx, column=line_no_col)
        c_req = ws.cell(row=row_idx, column=req_col)

        no_blank = c_no.value is None or (isinstance(c_no.value, str) and not c_no.value.strip())
        req_blank = c_req.value is None or (
            isinstance(c_req.value, str) and not c_req.value.strip()
        )
        # Skip completely empty trailing/spacer rows only if no extra cells hold content.
        if no_blank and req_blank:
            extra_vals = [
                ws.cell(row=row_idx, column=c)
                for c in range(1, ws.max_column + 1)
                if c not in (line_no_col, req_col)
            ]
            if all(
                cell.value is None or (isinstance(cell.value, str) and not cell.value.strip())
                for cell in extra_vals
            ):
                continue
            errors.append(
                {
                    "row": row_idx,
                    "column": "line_no / request_fr",
                    "message": "Row contains data outside the expected template columns.",
                }
            )
            continue

        non_empty_rows += 1
        row_has_error = False

        if _is_formula_like(c_no.value, c_no.data_type):
            errors.append(
                {
                    "row": row_idx,
                    "column": "line_no",
                    "message": "Formula or formula-like string is not allowed in 'line_no'.",
                }
            )
            row_has_error = True
        if _is_formula_like(c_req.value, c_req.data_type):
            errors.append(
                {
                    "row": row_idx,
                    "column": "request_fr",
                    "message": "Formula or formula-like string is not allowed in 'request_fr'.",
                }
            )
            row_has_error = True

        # Also guard against formulas hiding in stray unheaded columns.
        for c_idx in range(1, ws.max_column + 1):
            if c_idx in (line_no_col, req_col):
                continue
            stray = ws.cell(row=row_idx, column=c_idx)
            if _is_formula_like(stray.value, stray.data_type):
                errors.append(
                    {
                        "row": row_idx,
                        "column": f"col {c_idx}",
                        "message": "Formula is not allowed anywhere in the uploaded sheet.",
                    }
                )
                row_has_error = True

        if row_has_error:
            continue

        line_no = _parse_line_no(c_no.value)
        if line_no is None:
            errors.append(
                {
                    "row": row_idx,
                    "column": "line_no",
                    "message": (
                        f"Invalid line_no {c_no.value!r}; "
                        "must be a strictly positive whole integer."
                    ),
                }
            )
            row_has_error = True
        elif line_no in seen_line_nos:
            errors.append(
                {
                    "row": row_idx,
                    "column": "line_no",
                    "message": (
                        f"Duplicate line_no {line_no} "
                        f"(already used on Excel row {seen_line_nos[line_no]})."
                    ),
                }
            )
            row_has_error = True

        if req_blank or isinstance(c_req.value, bool):
            errors.append(
                {
                    "row": row_idx,
                    "column": "request_fr",
                    "message": "Empty 'request_fr' product line is not allowed.",
                }
            )
            row_has_error = True

        if row_has_error or line_no is None:
            continue

        seen_line_nos[line_no] = row_idx
        parsed.append(
            ParsedXlsxLine(
                line_no=line_no,
                request_fr=str(c_req.value).strip(),
                excel_row=row_idx,
            )
        )

    if non_empty_rows > MAX_DEMO_LINES:
        errors.append(
            {
                "row": None,
                "column": None,
                "message": (
                    f"Workbook contains {non_empty_rows} rows; "
                    f"maximum allowed is {MAX_DEMO_LINES} lines."
                ),
            }
        )

    if not errors and not parsed:
        errors.append(
            {
                "row": None,
                "column": None,
                "message": "Workbook contains no non-empty product rows.",
            }
        )

    if errors:
        raise XlsxValidationError(
            f"XLSX validation failed with {len(errors)} error(s).",
            errors,
        )

    return sorted(parsed, key=lambda item: item.line_no)


def build_rfq_template_xlsx() -> bytes:
    """Generate a clean two-column RFQ import template (`line_no`, `request_fr`)."""
    wb = Workbook()
    ws = wb.active
    assert ws is not None
    ws.title = "RFQ"

    header_font = Font(name="Calibri", size=10, bold=True, color="FFFFFF")
    header_fill = PatternFill(start_color="1E3A5F", end_color="1E3A5F", fill_type="solid")
    thin = Side(style="thin", color="D1D5DB")
    border = Border(left=thin, right=thin, top=thin, bottom=thin)

    for col_idx, heading in enumerate(EXPECTED_HEADERS, start=1):
        cell = ws.cell(row=1, column=col_idx, value=heading)
        cell.font = header_font
        cell.fill = header_fill
        cell.border = border
        cell.alignment = Alignment(horizontal="center" if col_idx == 1 else "left")

    samples = (
        (1, "Bonjour, merci de chiffrer 250 vis réf. V-17."),
        (2, "Merci de chiffrer 200 vis CHC M6 × 20 en inox A2."),
    )
    for row_idx, (line_no, text_fr) in enumerate(samples, start=2):
        c_no = ws.cell(row=row_idx, column=1, value=line_no)
        c_no.alignment = Alignment(horizontal="center")
        c_no.border = border
        c_req = ws.cell(row=row_idx, column=2, value=text_fr)
        c_req.data_type = "s"
        c_req.border = border

    ws.column_dimensions["A"].width = 12
    ws.column_dimensions["B"].width = 64

    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()
