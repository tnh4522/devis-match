"""Generate Week 2 acceptance evidence (Q03–Q07) from Baseline A API & scorer.

Usage:
    python scripts/verify_week2.py \
        --base-url http://localhost:8000 \
        --predictions evaluation/runs/baseline-dev.jsonl \
        --report evaluation/reports/baseline-dev-report.json
"""

from __future__ import annotations

import argparse
import json
import subprocess
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import httpx

REPO_ROOT = Path(__file__).resolve().parents[1]
EVIDENCE_DIR = REPO_ROOT / "evidence"


def _git_info() -> dict[str, Any]:
    commit = subprocess.check_output(
        ["git", "rev-parse", "--short", "HEAD"], cwd=REPO_ROOT, text=True
    ).strip()
    dirty = bool(
        subprocess.check_output(["git", "status", "--porcelain"], cwd=REPO_ROOT, text=True).strip()
    )
    return {"commit": commit, "dirty": dirty}


def _load_jsonl(path: Path) -> dict[str, dict[str, Any]]:
    out: dict[str, dict[str, Any]] = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        if line.strip():
            obj = json.loads(line)
            out[obj["rfq_id"]] = obj
    return out


def _write_case(code: str, title: str, payload: dict[str, Any], bullets: list[str]) -> None:
    out_dir = EVIDENCE_DIR / code
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "result.json").write_text(
        json.dumps(payload, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
    )
    status_str = "PASSED" if payload["passed"] else "FAILED"
    env = payload["environment"]
    lines = [
        f"# Acceptance Evidence {code} · {title}",
        "",
        f"- **Result:** {status_str}",
        f"- **Timestamp (UTC):** `{env['timestamp_utc']}`",
        f"- **Git commit:** `{env['git']['commit']}` (dirty: `{env['git']['dirty']}`)",
        f"- **Configuration:** `{env['config_name']}` (`{env['config_version']}`) · "
        f"Catalog: `{env['catalog_version']}`",
        f"- **Endpoint:** `{env['base_url']}`",
        "",
        "## Summary",
        *bullets,
        "",
        "Full JSON details are stored in `result.json`.",
    ]
    (out_dir / "summary.md").write_text("\n".join(lines) + "\n", encoding="utf-8")


def main() -> int:
    parser = argparse.ArgumentParser(description="Verify Week 2 acceptance cases Q03–Q07.")
    parser.add_argument("--base-url", default="http://localhost:8000")
    parser.add_argument(
        "--predictions", type=Path, default=REPO_ROOT / "evaluation/runs/baseline-dev.jsonl"
    )
    parser.add_argument(
        "--report", type=Path, default=REPO_ROOT / "evaluation/reports/baseline-dev-report.json"
    )
    args = parser.parse_args()

    preds = _load_jsonl(args.predictions.resolve())
    report = json.loads(args.report.resolve().read_text(encoding="utf-8"))
    meta = report.get("meta") or {}
    base_url = args.base_url.rstrip("/")

    env = {
        "timestamp_utc": datetime.now(UTC).isoformat(),
        "git": _git_info(),
        "base_url": base_url,
        "config_name": meta.get("config_name", "baseline_a"),
        "config_version": meta.get("config_version"),
        "catalog_version": meta.get("catalog_version"),
        "predictions_file": str(args.predictions.resolve().relative_to(REPO_ROOT)),
        "report_file": str(args.report.resolve().relative_to(REPO_ROOT)),
    }

    # Test zero and negative quantity rejection directly against the live API.
    invalid_checks: list[dict[str, Any]] = []
    with httpx.Client(timeout=10.0) as client:
        for text in ("0 vis réf. V-17.", "-50 pièces réf. V-17.", "B-04, quantité 0."):
            c_resp = client.post(
                f"{base_url}/rfqs",
                json={"customer_id": "cust_atelier_nord", "lines": [text]},
            )
            rfq_id = c_resp.json()["id"]
            a_resp = client.post(f"{base_url}/rfqs/{rfq_id}/analyze")
            invalid_checks.append(
                {
                    "input": text,
                    "create_status": c_resp.status_code,
                    "analyze_status": a_resp.status_code,
                    "body": a_resp.json(),
                }
            )

    # Q03: Quantity conversion (DM-017=200, DM-018=200, DM-031=1000) + reject 0 / negative.
    q03_ok = (
        preds["DM-017"]["requested"] == 200
        and preds["DM-018"]["requested"] == 200
        and preds["DM-031"]["requested"] == 1000
        and all(ic["analyze_status"] == 422 for ic in invalid_checks)
    )
    _write_case(
        "Q03",
        "Quantity conversion and invalid quantity rejection",
        {
            "case": "Q03",
            "passed": q03_ok,
            "environment": env,
            "actual": {
                "DM-017": preds["DM-017"],
                "DM-018": preds["DM-018"],
                "DM-031": preds["DM-031"],
                "invalid_quantity_checks": invalid_checks,
            },
        },
        [
            f"- `DM-017` (`4 boîtes de 50`): requested=`{preds['DM-017']['requested']}`",
            f"- `DM-018` (`2 boîtes de 100`): requested=`{preds['DM-018']['requested']}`",
            f"- `DM-031` (`1 000 pièces`): requested=`{preds['DM-031']['requested']}`",
            "- Zero and negative cases: "
            + ", ".join(
                f"`{ic['input']}` -> HTTP `{ic['analyze_status']}`" for ic in invalid_checks
            ),
        ],
    )

    # Q04: Alias conflict (DM-003 vs DM-004).
    dm3, dm4 = preds["DM-003"], preds["DM-004"]
    q04_ok = (
        dm3["route"] == "CONFLICT"
        and dm3["sku"] is None
        and dm3["total_cents"] is None
        and dm3["requested"] == 250
        and dm4["route"] == "DRAFT"
        and dm4["sku"] == "CHC-06-020-A4"
        and dm4["total_cents"] == 4500
    )
    _write_case(
        "Q04",
        "Customer-scoped alias conflict detection",
        {
            "case": "Q04",
            "passed": q04_ok,
            "environment": env,
            "actual": {"DM-003": dm3, "DM-004": dm4},
        },
        [
            f"- `DM-003` (Atelier Nord, V-17 + A4): `{dm3['route']}`, "
            f"sku=`{dm3['sku']}`, total_cents=`{dm3['total_cents']}`",
            f"- `DM-004` (Atelier Sud, V-17 + A4): `{dm4['route']}`, "
            f"sku=`{dm4['sku']}`, total_cents=`{dm4['total_cents']}`",
        ],
    )

    # Q05: Missing attributes (DM-005 missing grade, DM-024 missing length).
    dm5, dm24 = preds["DM-005"], preds["DM-024"]
    q05_ok = (
        dm5["route"] == "CLARIFY"
        and dm5["sku"] is None
        and dm5["total_cents"] is None
        and "A2" in (dm5.get("clarification_question_fr") or "")
        and dm24["route"] == "CLARIFY"
        and dm24["sku"] is None
        and dm24["total_cents"] is None
        and "longueur" in (dm24.get("clarification_question_fr") or "").lower()
    )
    _write_case(
        "Q05",
        "Missing attribute clarification questions",
        {
            "case": "Q05",
            "passed": q05_ok,
            "environment": env,
            "actual": {"DM-005": dm5, "DM-024": dm24},
        },
        [
            f"- `DM-005` (missing grade): `{dm5['route']}` (`{dm5['reason_code']}`) — "
            f"\"{dm5.get('clarification_question_fr')}\"",
            f"- `DM-024` (missing length): `{dm24['route']}` (`{dm24['reason_code']}`) — "
            f"\"{dm24.get('clarification_question_fr')}\"",
        ],
    )

    # Q06: No match (DM-007 22 mm, DM-026 Z-91).
    dm7, dm26 = preds["DM-007"], preds["DM-026"]
    q06_ok = (
        dm7["route"] == "NO_MATCH"
        and dm7["sku"] is None
        and dm7["total_cents"] is None
        and dm26["route"] == "NO_MATCH"
        and dm26["sku"] is None
        and dm26["total_cents"] is None
    )
    _write_case(
        "Q06",
        "No matching product / unknown client reference",
        {
            "case": "Q06",
            "passed": q06_ok,
            "environment": env,
            "actual": {"DM-007": dm7, "DM-026": dm26},
        },
        [
            f"- `DM-007` (22 mm): `{dm7['route']}` (`{dm7['reason_code']}`), "
            f"sku=`{dm7['sku']}`, total_cents=`{dm7['total_cents']}`",
            f"- `DM-026` (ref Z-91): `{dm26['route']}` (`{dm26['reason_code']}`), "
            f"sku=`{dm26['sku']}`, total_cents=`{dm26['total_cents']}`",
        ],
    )

    # Q07: Whole-box quantity and pricing on DM-001, DM-002, DM-009 + all 24 priced dev rows.
    dm1, dm2, dm9 = preds["DM-001"], preds["DM-002"], preds["DM-009"]
    arith = report["arithmetic_check"]
    q07_ok = (
        dm1["route"] == "PACK_REVIEW"
        and dm1["total_cents"] == 3600
        and dm2["route"] == "DRAFT"
        and dm2["total_cents"] == 4500
        and dm9["route"] == "DRAFT"
        and dm9["total_cents"] == 2400
        and arith["checked"] == 24
        and arith["passed"] == 24
        and report["metrics"]["wrong_drafts"] == 0
    )
    _write_case(
        "Q07",
        "Whole-box quantity and pricing (all 24 priced dev rows)",
        {
            "case": "Q07",
            "passed": q07_ok,
            "environment": env,
            "actual": {
                "DM-001": dm1,
                "DM-002": dm2,
                "DM-009": dm9,
                "arithmetic_check": arith,
                "dev_metrics": report["metrics"],
            },
        },
        [
            f"- `DM-001`: `{dm1['route']}` · `{dm1['total_cents']}` cents (`36.00 EUR HT`)",
            f"- `DM-002`: `{dm2['route']}` · `{dm2['total_cents']}` cents (`45.00 EUR HT`)",
            f"- `DM-009`: `{dm9['route']}` · `{dm9['total_cents']}` cents (`24.00 EUR HT`)",
            f"- Standalone arithmetic check: `{arith['passed']}/{arith['checked']}` "
            "priced dev rows passed.",
            f"- Full `dev` (40 rows): wrong drafts = `{report['metrics']['wrong_drafts']}`, "
            f"exact row match = `{report['metrics']['exact_matches']}/{report['total']}`.",
        ],
    )

    summary = {"Q03": q03_ok, "Q04": q04_ok, "Q05": q05_ok, "Q06": q06_ok, "Q07": q07_ok}
    print(json.dumps(summary, indent=2))
    return 0 if all(summary.values()) else 1


if __name__ == "__main__":
    raise SystemExit(main())
