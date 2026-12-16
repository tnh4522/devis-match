"""Independent evaluation runner for DevisMatch.

Sends ONLY `(customer_id, lines=[request_fr])` to the API — never `rfq_id`,
`split`, or reference labels — and records one JSONL prediction line per input
ID (including errors) plus a metadata JSON file.

Usage:
    python evaluation/run_eval.py --split dev --config baseline_a \
        --base-url http://localhost:8000 \
        --output evaluation/runs/baseline-dev.jsonl
"""

from __future__ import annotations

import argparse
import csv
import json
import statistics
import subprocess
import sys
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import httpx

REPO_ROOT = Path(__file__).resolve().parents[1]
BACKEND_DIR = REPO_ROOT / "backend"
DATA_DIR = REPO_ROOT / "data"


def _git_info() -> dict[str, Any]:
    try:
        commit = subprocess.check_output(
            ["git", "rev-parse", "--short", "HEAD"], cwd=REPO_ROOT, text=True
        ).strip()
        dirty = bool(
            subprocess.check_output(
                ["git", "status", "--porcelain"], cwd=REPO_ROOT, text=True
            ).strip()
        )
        return {"commit": commit, "dirty": dirty}
    except Exception:
        return {"commit": "unknown", "dirty": True}


def _percentile(sorted_values: list[float], pct: float) -> float | None:
    if not sorted_values:
        return None
    if len(sorted_values) == 1:
        return round(sorted_values[0], 3)
    k = (len(sorted_values) - 1) * (pct / 100.0)
    f = int(k)
    c = min(f + 1, len(sorted_values) - 1)
    if f == c:
        return round(sorted_values[f], 3)
    return round(sorted_values[f] + (k - f) * (sorted_values[c] - sorted_values[f]), 3)


def _load_rfq_rows(split: str) -> list[dict[str, str]]:
    path = DATA_DIR / "rfq" / f"rfq_{split}.csv"
    if not path.is_file():
        raise FileNotFoundError(f"RFQ split file not found: {path}")
    rows: list[dict[str, str]] = []
    seen_ids: set[str] = set()
    with path.open("r", encoding="utf-8", newline="") as handle:
        for row in csv.DictReader(handle):
            rfq_id = row["rfq_id"].strip()
            if rfq_id in seen_ids:
                raise ValueError(f"Duplicate rfq_id in {path.name}: {rfq_id}")
            seen_ids.add(rfq_id)
            rows.append(row)
    return rows


def _read_catalog_manifest() -> dict[str, Any]:
    manifest_path = DATA_DIR / "catalog" / "manifest.json"
    if manifest_path.is_file():
        return json.loads(manifest_path.read_text(encoding="utf-8"))
    return {}


def _run_one(
    client: httpx.Client,
    *,
    base_url: str,
    rfq_id: str,
    customer_id: str,
    request_fr: str,
) -> tuple[dict[str, Any], float, str | None, str | None]:
    """Call POST /rfqs then POST /rfqs/{id}/analyze with zero ID/label leakage."""
    t0 = time.perf_counter()
    # Deliberately omit rfq_id and split from payload sent to the service.
    create_payload = {
        "customer_id": customer_id,
        "lines": [request_fr],
        "source": "api",
    }
    try:
        create_resp = client.post(f"{base_url}/rfqs", json=create_payload, timeout=15.0)
        if create_resp.status_code != 201:
            elapsed_ms = (time.perf_counter() - t0) * 1000.0
            return (
                {
                    "rfq_id": rfq_id,
                    "route": None,
                    "sku": None,
                    "requested": None,
                    "proposed": None,
                    "total_cents": None,
                    "candidate_skus": [],
                    "reason_code": None,
                    "error": (
                        f"POST /rfqs returned HTTP {create_resp.status_code}: {create_resp.text}"
                    ),
                    "latency_ms": round(elapsed_ms, 3),
                },
                elapsed_ms,
                None,
                None,
            )
        server_rfq_id = create_resp.json()["id"]
        analyze_resp = client.post(f"{base_url}/rfqs/{server_rfq_id}/analyze", timeout=15.0)
        elapsed_ms = (time.perf_counter() - t0) * 1000.0
        if analyze_resp.status_code != 200:
            return (
                {
                    "rfq_id": rfq_id,
                    "route": None,
                    "sku": None,
                    "requested": None,
                    "proposed": None,
                    "total_cents": None,
                    "candidate_skus": [],
                    "reason_code": None,
                    "error": (
                        f"POST /rfqs/{server_rfq_id}/analyze returned HTTP "
                        f"{analyze_resp.status_code}: {analyze_resp.text}"
                    ),
                    "latency_ms": round(elapsed_ms, 3),
                },
                elapsed_ms,
                None,
                None,
            )

        body = analyze_resp.json()
        dec = body["decisions"][0]
        record = {
            "rfq_id": rfq_id,
            "route": dec["route"],
            "reason_code": dec["reason_code"],
            "sku": dec["sku"],
            "requested": dec["requested"],
            "pack_qty": dec["pack_qty"],
            "boxes": dec["boxes"],
            "proposed": dec["proposed"],
            "extra": dec["extra"],
            "price_cents_box": dec["price_cents_box"],
            "total_cents": dec["total_cents"],
            "candidate_skus": [c["sku"] for c in dec.get("candidates", [])[:5]],
            "clarification_question_fr": dec.get("clarification_question_fr"),
            "error": None,
            "latency_ms": round(elapsed_ms, 3),
        }
        return record, elapsed_ms, body.get("catalog_version"), body.get("config_version")
    except Exception as exc:
        elapsed_ms = (time.perf_counter() - t0) * 1000.0
        return (
            {
                "rfq_id": rfq_id,
                "route": None,
                "sku": None,
                "requested": None,
                "proposed": None,
                "total_cents": None,
                "candidate_skus": [],
                "reason_code": None,
                "error": f"{type(exc).__name__}: {exc}",
                "latency_ms": round(elapsed_ms, 3),
            },
            elapsed_ms,
            None,
            None,
        )


def run_eval(
    *,
    split: str,
    config_name: str,
    output_path: Path,
    base_url: str | None,
    database_url: str | None,
) -> dict[str, Any]:
    rows = _load_rfq_rows(split)
    manifest = _read_catalog_manifest()

    records: list[dict[str, Any]] = []
    latencies: list[float] = []
    catalog_version: str | None = None
    config_version: str | None = None
    errors_count = 0

    if base_url is not None:
        normalized_base = base_url.rstrip("/")
        with httpx.Client() as client:
            health = client.get(f"{normalized_base}/health", timeout=5.0)
            if health.status_code != 200:
                raise RuntimeError(f"API health check failed: HTTP {health.status_code}")
            for row in rows:
                rec, ms, cv, cfgv = _run_one(
                    client,
                    base_url=normalized_base,
                    rfq_id=row["rfq_id"],
                    customer_id=row["customer_id"],
                    request_fr=row["request_fr"],
                )
                records.append(rec)
                latencies.append(ms)
                catalog_version = catalog_version or cv
                config_version = config_version or cfgv
                if rec["error"] is not None:
                    errors_count += 1
        transport_mode = "http"
    else:
        if str(BACKEND_DIR) not in sys.path:
            sys.path.insert(0, str(BACKEND_DIR))
        from app.core.config import Settings
        from app.db.session import build_engine, build_session_factory, get_db
        from app.main import create_app

        db_url = database_url or Settings().database_url
        engine = build_engine(db_url)
        factory = build_session_factory(engine)
        app = create_app(
            settings=Settings(app_env="eval", database_url=db_url, erp_mode="mock", ai_mode="off")
        )

        def _override_db():
            session = factory()
            try:
                yield session
            finally:
                session.close()

        app.dependency_overrides[get_db] = _override_db
        transport = httpx.ASGITransport(app=app)
        try:
            with httpx.Client(transport=transport, base_url="http://testserver") as client:
                for row in rows:
                    rec, ms, cv, cfgv = _run_one(
                        client,
                        base_url="http://testserver",
                        rfq_id=row["rfq_id"],
                        customer_id=row["customer_id"],
                        request_fr=row["request_fr"],
                    )
                    records.append(rec)
                    latencies.append(ms)
                    catalog_version = catalog_version or cv
                    config_version = config_version or cfgv
                    if rec["error"] is not None:
                        errors_count += 1
        finally:
            engine.dispose()
        transport_mode = "asgi_inprocess"

    output_path.parent.mkdir(parents=True, exist_ok=True)
    with output_path.open("w", encoding="utf-8", newline="\n") as handle:
        for rec in records:
            handle.write(json.dumps(rec, ensure_ascii=False) + "\n")

    sorted_lat = sorted(latencies)
    meta = {
        "timestamp_utc": datetime.now(UTC).isoformat(),
        "split": split,
        "config_name": config_name,
        "config_version": config_version,
        "catalog_version": catalog_version,
        "source_workbook_sha256": manifest.get("source_workbook_sha256"),
        "transport_mode": transport_mode,
        "ai_mode": "off",
        "real_ai_calls": 0,
        "total_tokens": 0,
        "cost_usd": None,
        "git": _git_info(),
        "total_rows": len(records),
        "unique_ids": len({r["rfq_id"] for r in records}),
        "errors_count": errors_count,
        "latency_ms_p50": round(statistics.median(sorted_lat), 3) if sorted_lat else None,
        "latency_ms_p95": _percentile(sorted_lat, 95.0),
        "output_jsonl": str(output_path.relative_to(REPO_ROOT)),
    }
    meta_path = output_path.with_suffix(".meta.json")
    meta_path.write_text(json.dumps(meta, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return meta


def main() -> int:
    parser = argparse.ArgumentParser(description="Run DevisMatch evaluation without label leakage.")
    parser.add_argument("--split", choices=("dev", "test"), default="dev")
    parser.add_argument(
        "--allow-test",
        action="store_true",
        help="Required guard before running on the blind test split (frozen at S32).",
    )
    parser.add_argument("--config", default="baseline_a")
    parser.add_argument(
        "--output", type=Path, default=REPO_ROOT / "evaluation/runs/baseline-dev.jsonl"
    )
    parser.add_argument("--base-url", type=str, default=None)
    parser.add_argument("--database-url", type=str, default=None)
    args = parser.parse_args()

    if args.split == "test" and not args.allow_test:
        print(
            "Refusing to run on blind test split without --allow-test (freeze config at S32).",
            file=sys.stderr,
        )
        return 2

    meta = run_eval(
        split=args.split,
        config_name=args.config,
        output_path=args.output.resolve(),
        base_url=args.base_url,
        database_url=args.database_url,
    )
    print(json.dumps(meta, indent=2, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
