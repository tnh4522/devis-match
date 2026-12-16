"""Active-learning feedback loop: export human `review_events` overrides to JSONL.

Reads override events logged when reviewers correct an extracted attribute in the
DevisMatch workbench, pairs them with the original French RFQ line, and writes a
deduplicated retraining queue for human span verification before the next release.

Usage:
    python -m ml.data.export_feedback \
      --database-url postgresql+psycopg://devismatch:devismatch_local@localhost:5432/devismatch \
      --output ml/data/datasets/feedback/pending_overrides.jsonl
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

from sqlalchemy import select

REPO_ROOT = Path(__file__).resolve().parents[2]
BACKEND_DIR = REPO_ROOT / "backend"
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app.db.session import build_engine, build_session_factory  # noqa: E402
from app.intake.models import RfqLine  # noqa: E402
from app.quotes.models import ReviewEvent  # noqa: E402
from ml.schema import SCHEMA_VERSION, write_jsonl  # noqa: E402


def export_override_feedback(database_url: str, output_path: Path) -> dict[str, Any]:
    engine = build_engine(database_url)
    factory = build_session_factory(engine)
    seen: set[tuple[str, str]] = set()
    records: list[dict[str, Any]] = []

    try:
        with factory() as session:
            stmt = (
                select(ReviewEvent, RfqLine)
                .join(RfqLine, ReviewEvent.rfq_line_id == RfqLine.id)
                .where(ReviewEvent.event_type.in_(("LINE_REVIEW_UPDATED", "LINE_SKU_OVERRIDDEN")))
                .order_by(ReviewEvent.created_at.asc())
            )
            for event, line in session.execute(stmt).all():
                after = event.after_json or {}
                overrides = after.get("overrides") or after
                if not overrides:
                    continue
                key = (line.request_fr.strip().lower(), json.dumps(overrides, sort_keys=True))
                if key in seen:
                    continue
                seen.add(key)
                records.append(
                    {
                        "schema_version": SCHEMA_VERSION,
                        "source": "human_review_override",
                        "event_id": event.id,
                        "event_type": event.event_type,
                        "rfq_line_id": line.id,
                        "actor": event.actor,
                        "reason": event.reason,
                        "created_at": event.created_at.isoformat() if event.created_at else None,
                        "text": line.request_fr,
                        "before": event.before_json,
                        "corrected_after": after,
                        "status": "pending_span_annotation",
                    }
                )
    finally:
        engine.dispose()

    write_jsonl(output_path, records)
    return {"output": str(output_path), "exported_records": len(records)}


def main() -> int:
    parser = argparse.ArgumentParser(description="Export human override feedback for retraining.")
    parser.add_argument("--database-url", type=str, required=True)
    parser.add_argument(
        "--output",
        type=Path,
        default=REPO_ROOT / "ml/data/datasets/feedback/pending_overrides.jsonl",
    )
    args = parser.parse_args()
    print(json.dumps(export_override_feedback(args.database_url, args.output.resolve()), indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
