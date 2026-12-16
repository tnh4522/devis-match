from __future__ import annotations

import json
import sys
from collections.abc import Generator
from pathlib import Path

from fastapi.testclient import TestClient
from sqlalchemy import Engine
from sqlalchemy.orm import Session

from app.catalog.ingest import ingest_catalog
from app.core.config import Settings
from app.db.session import build_session_factory, get_db
from app.extraction.local_runtime import (
    RawSpan,
    parse_french_int,
    spans_to_extraction_result,
    unicode_pretokenize,
)
from app.main import create_app

REPO_ROOT = Path(__file__).resolve().parents[2]
REAL_CATALOG_DIR = REPO_ROOT / "data" / "catalog"
MODELS_DIR = REPO_ROOT / "artifacts" / "models"


def _make_client(
    db_engine: Engine,
    *,
    model_bundle_dir: str = "",
    published_reports_dir: str = "",
    ai_mode: str = "off",
    default_match_config: str = "config_b",
) -> TestClient:
    factory = build_session_factory(db_engine)
    ingest_catalog(factory, REAL_CATALOG_DIR)
    app = create_app(
        settings=Settings(
            _env_file=None,
            app_env="test",
            database_url=str(db_engine.url),
            erp_mode="mock",
            ai_mode=ai_mode,  # type: ignore[arg-type]
            default_match_config=default_match_config,  # type: ignore[arg-type]
            model_bundle_dir=model_bundle_dir,
            published_reports_dir=published_reports_dir,
        )
    )

    def _override_db() -> Generator[Session, None, None]:
        s = factory()
        try:
            yield s
        finally:
            s.close()

    app.dependency_overrides[get_db] = _override_db
    return TestClient(app)


def test_pretokenizer_parity_with_ml_schema() -> None:
    if str(REPO_ROOT) not in sys.path:
        sys.path.insert(0, str(REPO_ROOT))
    from ml.schema import unicode_pretokenize as ml_pretok

    samples = [
        "250pcs vis BTR M6×20mm en 316L (pas de A2), réf. V-17.",
        "4 boîtes de 50 DIN 933 M8-30 A2 — 1 000 pièces",
        "te\u0302te cylindriqe Ø6 l'inox C.558B",
    ]
    for txt in samples:
        be = [(t.text, t.start, t.end, t.kind) for t in unicode_pretokenize(txt)]
        ml = [(t.text, t.start, t.end, t.kind) for t in ml_pretok(txt)]
        assert be == ml


def test_parse_french_int_and_abstention_safety() -> None:
    assert parse_french_int("deux cent cinquante") == 250
    assert parse_french_int("1 000") == 1000
    assert parse_french_int("M8") == 8

    res, sugg, abst = spans_to_extraction_result(
        "100 vis BTR M6x20 inox (pas de A2)",
        [
            RawSpan("QTY", 0, 3, "100", None, 0.99),
            RawSpan("HEAD", 8, 11, "BTR", "CHC", 0.65),
            RawSpan("THREAD", 12, 14, "M6", None, 0.99),
            RawSpan("LENGTH", 15, 17, "20", None, 0.99),
            RawSpan("MATERIAL_AMBIG", 18, 22, "inox", None, 0.99),
            RawSpan("NEGATED_ATTR", 24, 33, "pas de A2", None, 0.98),
        ],
        method="transformer_mtl",
        thresholds={"head": 0.90},
    )
    assert res.head is None
    assert "head" in abst
    assert len(sugg) == 1
    assert sugg[0]["rejection_reason"] == "low_calibrated_confidence"
    assert res.grade is None
    assert res.stainless_mentioned is True
    assert len(res.negated_spans) == 1


def test_missing_local_model_fails_closed_and_compare_works(db_engine: Engine) -> None:
    with _make_client(db_engine, model_bundle_dir="", ai_mode="local") as tc:
        models_resp = tc.get("/models")
        assert models_resp.status_code == 200
        body = models_resp.json()
        by_cfg = {m["config_name"]: m for m in body["models"]}
        assert by_cfg["baseline_regex"]["available"] is True
        assert by_cfg["ai_camembert_calibrated"]["available"] is False

        rfq = tc.post(
            "/rfqs",
            json={"customer_id": "cust_atelier_nord", "lines": ["200 vis CHC M6x20 A2"]},
        ).json()
        run = tc.post(
            f"/rfqs/{rfq['id']}/analyze", json={"config_name": "ai_camembert_calibrated"}
        ).json()
        assert run["decisions"][0]["route"] == "CLARIFY"
        assert run["decisions"][0]["reason_code"] == "MODEL_NOT_LOADED"
        assert run["decisions"][0]["sku"] is None

        cmp_resp = tc.post(
            "/extract/compare",
            json={
                "text": "200 vis CHC M6x20 inox A2",
                "models": ["baseline_regex", "ai_crf"],
                "customer_id": "cust_atelier_nord",
            },
        )
        assert cmp_resp.status_code == 200
        items = cmp_resp.json()["results"]
        assert items[0]["available"] is True
        assert items[0]["route_preview"]["sku"] == "CHC-06-020-A2"
        assert items[1]["available"] is False


def test_rfq_extraction_report_and_benchmark_endpoints(db_engine: Engine, tmp_path: Path) -> None:
    run_dir = tmp_path / "demo-run"
    (run_dir / "assets").mkdir(parents=True)
    (run_dir / "summary.json").write_text(
        json.dumps(
            {
                "run_id": "demo-run",
                "generated_at_utc": "2026-12-16T00:00:00Z",
                "git": {"commit": "abc1234", "dirty": False},
                "models": ["m0_regex"],
                "splits": {"dev_synth": {"count": 10, "models": {}}},
            }
        ),
        encoding="utf-8",
    )
    (run_dir / "extraction_report.md").write_text("# Demo\n", encoding="utf-8")
    (run_dir / "assets" / "chart.png").write_bytes(b"\x89PNG\r\n\x1a\n")

    with _make_client(db_engine, published_reports_dir=str(tmp_path)) as tc:
        rfq = tc.post(
            "/rfqs",
            json={"customer_id": "cust_atelier_nord", "lines": ["200 vis CHC M6x20 inox A2"]},
        ).json()
        tc.post(f"/rfqs/{rfq['id']}/analyze", json={"config_name": "baseline_regex"})

        rep_json = tc.get(f"/rfqs/{rfq['id']}/extraction-report?format=json")
        assert rep_json.status_code == 200
        assert len(rep_json.json()["rows"]) >= 4

        rep_csv = tc.get(f"/rfqs/{rfq['id']}/extraction-report?format=csv")
        assert rep_csv.status_code == 200
        assert "line_no,line_intent" in rep_csv.text

        bench_list = tc.get("/reports/benchmarks").json()
        assert [r["run_id"] for r in bench_list["runs"]] == ["demo-run"]
        assert tc.get("/reports/benchmarks/demo-run").status_code == 200
        assert tc.get("/reports/benchmarks/demo-run/download/md").status_code == 200
        assert tc.get("/reports/benchmarks/demo-run/assets/chart.png").status_code == 200
        # Path traversal & invalid extension must be rejected.
        assert tc.get("/reports/benchmarks/demo-run/assets/../../etc/passwd").status_code in (
            400,
            404,
        )
        assert tc.get("/reports/benchmarks/demo-run/assets/secret.json").status_code == 400
