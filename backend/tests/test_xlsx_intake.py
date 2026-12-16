from __future__ import annotations

import io
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from openpyxl import Workbook, load_workbook
from sqlalchemy import Engine

from app.catalog.ingest import ingest_catalog
from app.db.session import build_session_factory
from app.intake.xlsx_import import EXPECTED_HEADERS, MAX_XLSX_BYTES

REPO_ROOT = Path(__file__).resolve().parents[2]
REAL_CATALOG_DIR = REPO_ROOT / "data" / "catalog"
XLSX_MIME = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"


@pytest.fixture()
def seeded_client(client: TestClient, db_engine: Engine) -> TestClient:
    ingest_catalog(build_session_factory(db_engine), REAL_CATALOG_DIR)
    return client


def _make_xlsx(rows: list[list[Any]]) -> bytes:
    wb = Workbook()
    ws = wb.active
    assert ws is not None
    for row in rows:
        ws.append(row)
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def test_download_template_and_round_trip_import(seeded_client: TestClient) -> None:
    tpl = seeded_client.get("/rfqs/xlsx-template")
    assert tpl.status_code == 200
    assert tpl.headers["content-type"] == XLSX_MIME

    wb = load_workbook(io.BytesIO(tpl.content), data_only=False)
    ws = wb.active
    assert ws is not None
    assert (ws["A1"].value, ws["B1"].value) == EXPECTED_HEADERS

    # Dry-run preview does not persist an RFQ.
    preview = seeded_client.post(
        "/rfqs/import-xlsx",
        data={"customer_id": "cust_atelier_nord", "dry_run": "true"},
        files={"file": ("template.xlsx", tpl.content, XLSX_MIME)},
    )
    assert preview.status_code == 200
    assert preview.json()["dry_run"] is True
    assert preview.json()["lines_count"] == 2
    assert seeded_client.get("/rfqs").json() == []

    # Real import preserves source='xlsx', internal notes, and line numbers.
    created = seeded_client.post(
        "/rfqs/import-xlsx",
        data={"customer_id": "cust_atelier_nord", "notes": "Uploaded from buyer sheet"},
        files={"file": ("template.xlsx", tpl.content, XLSX_MIME)},
    )
    assert created.status_code == 201
    rfq = created.json()
    assert rfq["source"] == "xlsx"
    assert [ln["line_no"] for ln in rfq["lines"]] == [1, 2]
    assert len(seeded_client.get("/rfqs").json()) == 1


def test_preserves_original_non_sequential_line_numbers(seeded_client: TestClient) -> None:
    content = _make_xlsx(
        [
            ["line_no", "request_fr"],
            [20, "Merci de chiffrer 200 vis CHC M6 × 20 en inox A2."],
            [10, "Bonjour, merci de chiffrer 250 vis réf. V-17."],
            [None, None],  # trailing blank row ignored
        ]
    )
    resp = seeded_client.post(
        "/rfqs/import-xlsx",
        data={"customer_id": "cust_atelier_nord"},
        files={"file": ("custom.xlsx", content, XLSX_MIME)},
    )
    assert resp.status_code == 201
    assert [ln["line_no"] for ln in resp.json()["lines"]] == [10, 20]


def test_rejects_wrong_and_extra_columns(seeded_client: TestClient) -> None:
    bad_cols = _make_xlsx([["line", "description", "extra"], [1, "200 vis CHC M6x20 A2", "x"]])
    resp = seeded_client.post(
        "/rfqs/import-xlsx",
        data={"customer_id": "cust_atelier_nord"},
        files={"file": ("bad_cols.xlsx", bad_cols, XLSX_MIME)},
    )
    assert resp.status_code == 422
    body = resp.json()
    assert body["code"] == "XLSX_VALIDATION_ERROR"
    msgs = " ".join(e["message"] for e in body["errors"])
    assert "line_no" in msgs and "request_fr" in msgs
    assert "extra" in msgs


@pytest.mark.parametrize(
    "formula_value",
    [
        "=SUM(A1:A5)",
        '=HYPERLINK("http://evil.example","click")',
        "+1+2",
        "-200 vis",
        "@CMD",
        "  =IMPORTXML()",
        "\t=1",
    ],
)
def test_rejects_formula_cells_in_request_or_line_no(
    seeded_client: TestClient, formula_value: str
) -> None:
    content = _make_xlsx([["line_no", "request_fr"], [1, formula_value]])
    resp = seeded_client.post(
        "/rfqs/import-xlsx",
        data={"customer_id": "cust_atelier_nord"},
        files={"file": ("formula.xlsx", content, XLSX_MIME)},
    )
    assert resp.status_code == 422
    errors = resp.json()["errors"]
    assert any(e["row"] == 2 and e["column"] == "request_fr" for e in errors)


def test_rejects_duplicate_line_no_invalid_line_no_and_blank_request(
    seeded_client: TestClient,
) -> None:
    content = _make_xlsx(
        [
            ["line_no", "request_fr"],
            [1, "200 vis CHC M6x20 A2"],
            [1, "250 vis réf. V-17"],
            [0, "100 vis TH M6x20 A2"],
            [3, "   "],
            ["abc", "100 vis TH M6x20 A2"],
        ]
    )
    resp = seeded_client.post(
        "/rfqs/import-xlsx",
        data={"customer_id": "cust_atelier_nord"},
        files={"file": ("row_errs.xlsx", content, XLSX_MIME)},
    )
    assert resp.status_code == 422
    rows_flagged = {e["row"] for e in resp.json()["errors"]}
    assert {3, 4, 5, 6}.issubset(rows_flagged)


def test_rejects_over_50_rows_oversized_and_corrupt_files(seeded_client: TestClient) -> None:
    too_many = _make_xlsx(
        [["line_no", "request_fr"]]
        + [[i, "200 vis CHC M6x20 A2"] for i in range(1, 52)]
    )
    r_many = seeded_client.post(
        "/rfqs/import-xlsx",
        data={"customer_id": "cust_atelier_nord"},
        files={"file": ("51rows.xlsx", too_many, XLSX_MIME)},
    )
    assert r_many.status_code == 422
    assert any("50" in e["message"] for e in r_many.json()["errors"])

    r_big = seeded_client.post(
        "/rfqs/import-xlsx",
        data={"customer_id": "cust_atelier_nord"},
        files={"file": ("big.xlsx", b"X" * (MAX_XLSX_BYTES + 10), XLSX_MIME)},
    )
    assert r_big.status_code == 422
    assert "1 MB" in r_big.json()["detail"]

    r_bad = seeded_client.post(
        "/rfqs/import-xlsx",
        data={"customer_id": "cust_atelier_nord"},
        files={"file": ("not_xlsx.xlsx", b"plain text not a zip", XLSX_MIME)},
    )
    assert r_bad.status_code == 422


def test_products_endpoint_lists_and_filters_active_catalog(seeded_client: TestClient) -> None:
    all_prods = seeded_client.get("/products")
    assert all_prods.status_code == 200
    assert len(all_prods.json()) == 120

    filtered = seeded_client.get("/products", params={"q": "CHC-06-020"})
    assert filtered.status_code == 200
    skus = [p["sku"] for p in filtered.json()]
    assert skus == ["CHC-06-020-A2", "CHC-06-020-A4"]
