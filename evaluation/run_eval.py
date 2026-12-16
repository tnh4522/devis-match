"""Independent evaluation runner for DevisMatch (Config A, B, and C).

Sends ONLY `(customer_id, lines=[request_fr])` to the API — never `rfq_id`,
`split`, or reference labels — and records one JSONL prediction line per input
ID (including errors) plus a metadata JSON file (mode, tokens, latency, cost).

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
CHALLENGE_DIR = REPO_ROOT / "evaluation" / "challenge"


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
    if split == "challenge":
        path = CHALLENGE_DIR / "challenge_rfq.csv"
    else:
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
    client: Any,
    *,
    base_url: str,
    rfq_id: str,
    customer_id: str,
    request_fr: str,
    config_name: str,
) -> tuple[dict[str, Any], float, dict[str, Any] | None]:
    """Call POST /rfqs then POST /rfqs/{id}/analyze with zero ID/label leakage."""
    t0 = time.perf_counter()
    create_payload = {
        "customer_id": customer_id,
        "lines": [request_fr],
        "source": "api",
    }
    try:
        create_resp = client.post(f"{base_url}/rfqs", json=create_payload, timeout=20.0)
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
            )
        server_rfq_id = create_resp.json()["id"]
        analyze_resp = client.post(
            f"{base_url}/rfqs/{server_rfq_id}/analyze",
            json={"config_name": config_name},
            timeout=30.0,
        )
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
            "candidate_scores": [
                {
                    "sku": c["sku"],
                    "score": c.get("score"),
                    "score_source": c.get("score_source"),
                }
                for c in dec.get("candidates", [])[:5]
            ],
            "clarification_question_fr": dec.get("clarification_question_fr"),
            "ai_suggestions": dec.get("ai_suggestions", []),
            "ai_trace": dec.get("ai_trace"),
            "error": None,
            "latency_ms": round(elapsed_ms, 3),
        }
        return record, elapsed_ms, body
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
        )


def run_eval(
    *,
    split: str,
    config_name: str,
    output_path: Path,
    base_url: str | None,
    database_url: str | None,
    ai_mode: str = "off",
    gemini_model: str | None = None,
) -> dict[str, Any]:
    # Capture git state BEFORE writing output files so dirty flag reflects code state accurately.
    git_state = _git_info()
    rows = _load_rfq_rows(split)
    manifest = _read_catalog_manifest()

    records: list[dict[str, Any]] = []
    latencies: list[float] = []
    catalog_version: str | None = None
    config_version: str | None = None
    effective_ai_mode = ai_mode if config_name == "config_c" else "off"
    model_name: str | None = None
    prompt_version: str | None = None
    http_errors_count = 0
    ai_calls = 0
    real_ai_calls = 0
    ai_errors = 0
    input_tokens = 0
    output_tokens = 0
    total_tokens = 0
    cost_sum = 0.0
    has_cost = False

    def _accumulate(rec: dict[str, Any], ms: float, body: dict[str, Any] | None) -> None:
        nonlocal catalog_version, config_version, effective_ai_mode, model_name, prompt_version
        nonlocal http_errors_count, ai_calls, real_ai_calls, ai_errors
        nonlocal input_tokens, output_tokens, total_tokens, cost_sum, has_cost

        records.append(rec)
        latencies.append(ms)
        if rec["error"] is not None:
            http_errors_count += 1
        if body is None:
            return
        catalog_version = catalog_version or body.get("catalog_version")
        config_version = config_version or body.get("config_version")
        if body.get("ai_mode"):
            effective_ai_mode = body["ai_mode"]
        if body.get("model_name"):
            model_name = body["model_name"]
        if body.get("prompt_version"):
            prompt_version = body["prompt_version"]
        ai_calls += int(body.get("ai_calls_count") or 0)
        real_ai_calls += int(body.get("ai_real_calls_count") or 0)
        ai_errors += int(body.get("ai_errors_count") or 0)
        input_tokens += int(body.get("ai_input_tokens") or 0)
        output_tokens += int(body.get("ai_output_tokens") or 0)
        total_tokens += int(body.get("ai_total_tokens") or 0)
        if body.get("ai_estimated_cost_usd") is not None:
            cost_sum += float(body["ai_estimated_cost_usd"])
            has_cost = True

    if base_url is not None:
        normalized_base = base_url.rstrip("/")
        with httpx.Client() as client:
            health = client.get(f"{normalized_base}/health", timeout=5.0)
            if health.status_code != 200:
                raise RuntimeError(f"API health check failed: HTTP {health.status_code}")
            for row in rows:
                rec, ms, body = _run_one(
                    client,
                    base_url=normalized_base,
                    rfq_id=row["rfq_id"],
                    customer_id=row["customer_id"],
                    request_fr=row["request_fr"],
                    config_name=config_name,
                )
                _accumulate(rec, ms, body)
        transport_mode = "http"
    else:
        if str(BACKEND_DIR) not in sys.path:
            sys.path.insert(0, str(BACKEND_DIR))
        from fastapi.testclient import TestClient

        from app.core.config import Settings
        from app.db.session import build_engine, build_session_factory, get_db
        from app.extraction.ai_extractor import build_ai_extractor
        from app.main import create_app

        env_file = REPO_ROOT / ".env"
        base_settings = Settings(_env_file=env_file if env_file.is_file() else None)
        db_url = database_url or base_settings.database_url
        overrides: dict[str, Any] = {
            "app_env": "eval",
            "database_url": db_url,
            "erp_mode": "mock",
            "ai_mode": ai_mode,
        }
        if gemini_model:
            overrides["gemini_model"] = gemini_model
        eval_settings = base_settings.model_copy(update=overrides)

        engine = build_engine(db_url)
        factory = build_session_factory(engine)
        app = create_app(settings=eval_settings)
        # Share one extractor instance across the entire run so call & cost budgets apply globally.
        if config_name == "config_c":
            app.state.ai_extractor = build_ai_extractor(eval_settings)

        def _override_db():
            session = factory()
            try:
                yield session
            finally:
                session.close()

        app.dependency_overrides[get_db] = _override_db
        try:
            with TestClient(app) as client:
                for row in rows:
                    rec, ms, body = _run_one(
                        client,
                        base_url="",
                        rfq_id=row["rfq_id"],
                        customer_id=row["customer_id"],
                        request_fr=row["request_fr"],
                        config_name=config_name,
                    )
                    _accumulate(rec, ms, body)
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
        "ai_mode": effective_ai_mode,
        "model_name": model_name,
        "prompt_version": prompt_version,
        "ai_calls": ai_calls,
        "real_ai_calls": real_ai_calls,
        "ai_errors": ai_errors,
        "input_tokens": input_tokens,
        "output_tokens": output_tokens,
        "total_tokens": total_tokens,
        "estimated_cost_usd": round(cost_sum, 8) if has_cost else None,
        "git": git_state,
        "total_rows": len(records),
        "unique_ids": len({r["rfq_id"] for r in records}),
        "errors_count": http_errors_count,
        "latency_ms_p50": round(statistics.median(sorted_lat), 3) if sorted_lat else None,
        "latency_ms_p95": _percentile(sorted_lat, 95.0),
        "output_jsonl": str(output_path.relative_to(REPO_ROOT)),
    }
    meta_path = output_path.with_suffix(".meta.json")
    meta_path.write_text(json.dumps(meta, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return meta


def main() -> int:
    parser = argparse.ArgumentParser(description="Run DevisMatch evaluation without label leakage.")
    parser.add_argument("--split", choices=("dev", "challenge", "test"), default="dev")
    parser.add_argument(
        "--allow-test",
        action="store_true",
        help="Required guard before running on the blind test split (frozen at S32).",
    )
    parser.add_argument(
        "--config", choices=("baseline_a", "config_b", "config_c"), default="baseline_a"
    )
    parser.add_argument("--ai-mode", choices=("off", "mock", "gemini"), default="off")
    parser.add_argument("--gemini-model", type=str, default=None)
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
        ai_mode=args.ai_mode,
        gemini_model=args.gemini_model,
    )
    print(json.dumps(meta, indent=2, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
