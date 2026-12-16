"""Safe French Excel (.xlsx) quote exporter for approved quote snapshots.

Security and accuracy guarantees:
- Writes exact Decimal EUR values computed from integer cents so `openpyxl`
  `data_only=True` reads exact totals to the cent without needing recalculation.
- Neutralizes spreadsheet formula injection (leading `=`, `+`, `-`, `@`, `\\t`,
  `\\r` after optional whitespace) by prefixing `'` and forcing string cell type.
- Preserves each source quote line separately (never merges duplicate SKUs).
- Excludes all internal fields (notes, cost prices, audit reasons, AI scores).
"""

from __future__ import annotations

import io
from decimal import Decimal

from openpyxl import Workbook
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side

from app.quotes.models import Quote

_FORMULA_PREFIXES = ("=", "+", "-", "@", "\t", "\r")

QUOTE_HEADERS_FR = (
    "Référence",
    "Désignation",
    "Conditionnement",
    "Nb de boîtes",
    "Quantité livrée",
    "Prix HT / boîte",
    "Total HT",
)


def safe_excel_text(value: str | None) -> str:
    """Prefix dangerous spreadsheet-formula trigger characters with an apostrophe."""
    if value is None:
        return ""
    text = str(value)
    if text.startswith(_FORMULA_PREFIXES) or text.lstrip().startswith(_FORMULA_PREFIXES):
        return "'" + text
    return text


def _cents_to_eur_decimal(cents: int) -> Decimal:
    return (Decimal(cents) / Decimal(100)).quantize(Decimal("0.01"))


def _set_text_cell(ws, row: int, col: int, value: str | None) -> None:
    cell = ws.cell(row=row, column=col)
    cell.value = safe_excel_text(value)
    cell.data_type = "s"


def build_quote_xlsx(quote: Quote) -> bytes:
    """Serialize an approved Quote snapshot into XLSX bytes."""
    if quote.status != "APPROVED":
        raise ValueError(f"Only APPROVED quotes can be exported (got {quote.status!r}).")

    # Sanity-check exact cent invariants before writing any output.
    lines_sorted = sorted(quote.lines, key=lambda ln: ln.line_no)
    sum_boxes = 0
    sum_pieces = 0
    sum_cents = 0
    for ln in lines_sorted:
        expected_line_cents = ln.boxes * ln.price_cents_box
        if ln.total_cents != expected_line_cents:
            raise ValueError(
                f"Quote line {ln.line_no} total mismatch: {ln.total_cents} != {expected_line_cents}"
            )
        if ln.delivered_qty != ln.boxes * ln.pack_qty:
            raise ValueError(f"Quote line {ln.line_no} delivered_qty mismatch.")
        sum_boxes += ln.boxes
        sum_pieces += ln.delivered_qty
        sum_cents += ln.total_cents

    if (
        sum_boxes != quote.total_boxes
        or sum_pieces != quote.total_pieces
        or sum_cents != quote.total_cents
    ):
        raise ValueError("Quote snapshot totals do not match the sum of its lines.")

    wb = Workbook()
    ws = wb.active
    assert ws is not None
    ws.title = "Devis"

    title_font = Font(name="Calibri", size=14, bold=True, color="1F2937")
    label_font = Font(name="Calibri", size=10, bold=True, color="374151")
    header_font = Font(name="Calibri", size=10, bold=True, color="FFFFFF")
    header_fill = PatternFill(start_color="1E3A5F", end_color="1E3A5F", fill_type="solid")
    total_font = Font(name="Calibri", size=11, bold=True, color="111827")
    total_fill = PatternFill(start_color="E5E7EB", end_color="E5E7EB", fill_type="solid")
    thin_side = Side(style="thin", color="D1D5DB")
    cell_border = Border(left=thin_side, right=thin_side, top=thin_side, bottom=thin_side)

    _set_text_cell(ws, 1, 1, f"Devis — {quote.quote_number}")
    ws.cell(row=1, column=1).font = title_font

    approved_date = (
        quote.approved_at.strftime("%Y-%m-%d %H:%M UTC") if quote.approved_at else ""
    )
    meta_rows = (
        ("Client", quote.customer_display_name),
        ("Numéro de devis", quote.quote_number),
        ("Date d'approbation", approved_date),
        ("Catalogue", quote.catalog_version_code),
        ("Devise", f"{quote.currency} HT"),
    )
    for idx, (label, val) in enumerate(meta_rows, start=3):
        _set_text_cell(ws, idx, 1, label)
        ws.cell(row=idx, column=1).font = label_font
        _set_text_cell(ws, idx, 2, val)

    header_row = 9
    for col_idx, heading in enumerate(QUOTE_HEADERS_FR, start=1):
        _set_text_cell(ws, header_row, col_idx, heading)
        c = ws.cell(row=header_row, column=col_idx)
        c.font = header_font
        c.fill = header_fill
        c.border = cell_border
        c.alignment = Alignment(horizontal="center" if col_idx >= 3 else "left", vertical="center")

    eur_fmt = '#,##0.00" €"'
    int_fmt = "#,##0"

    row_cursor = header_row + 1
    for ln in lines_sorted:
        _set_text_cell(ws, row_cursor, 1, ln.sku)
        _set_text_cell(ws, row_cursor, 2, ln.name_fr)

        c_pack = ws.cell(row=row_cursor, column=3, value=int(ln.pack_qty))
        c_pack.number_format = int_fmt
        c_pack.alignment = Alignment(horizontal="right")

        c_boxes = ws.cell(row=row_cursor, column=4, value=int(ln.boxes))
        c_boxes.number_format = int_fmt
        c_boxes.alignment = Alignment(horizontal="right")

        c_qty = ws.cell(row=row_cursor, column=5, value=int(ln.delivered_qty))
        c_qty.number_format = int_fmt
        c_qty.alignment = Alignment(horizontal="right")

        c_unit = ws.cell(row=row_cursor, column=6, value=_cents_to_eur_decimal(ln.price_cents_box))
        c_unit.number_format = eur_fmt
        c_unit.alignment = Alignment(horizontal="right")

        c_tot = ws.cell(row=row_cursor, column=7, value=_cents_to_eur_decimal(ln.total_cents))
        c_tot.number_format = eur_fmt
        c_tot.alignment = Alignment(horizontal="right")

        for col_idx in range(1, 8):
            ws.cell(row=row_cursor, column=col_idx).border = cell_border
        row_cursor += 1

    # Totals row (exact integer-cent sum written as Decimal).
    _set_text_cell(ws, row_cursor, 1, "Total général")
    _set_text_cell(ws, row_cursor, 2, f"{quote.currency} HT")
    c_tb = ws.cell(row=row_cursor, column=4, value=int(quote.total_boxes))
    c_tb.number_format = int_fmt
    c_tb.alignment = Alignment(horizontal="right")

    c_tp = ws.cell(row=row_cursor, column=5, value=int(quote.total_pieces))
    c_tp.number_format = int_fmt
    c_tp.alignment = Alignment(horizontal="right")

    c_tc = ws.cell(row=row_cursor, column=7, value=_cents_to_eur_decimal(quote.total_cents))
    c_tc.number_format = eur_fmt
    c_tc.alignment = Alignment(horizontal="right")

    for col_idx in range(1, 8):
        cell = ws.cell(row=row_cursor, column=col_idx)
        cell.font = total_font
        cell.fill = total_fill
        cell.border = cell_border

    widths = {1: 20, 2: 52, 3: 18, 4: 15, 5: 17, 6: 18, 7: 18}
    for col_idx, width in widths.items():
        col_letter = ws.cell(row=1, column=col_idx).column_letter
        ws.column_dimensions[col_letter].width = width

    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()
