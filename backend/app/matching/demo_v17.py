"""Run the Week 1 (S05) structured V-17 verification cases against the database.

Usage:
    python -m app.matching.demo_v17 [--database-url ...] [--all]
"""

from __future__ import annotations

import argparse
import json

from app.core.config import get_settings
from app.db.session import build_engine, build_session_factory
from app.matching.structured import StructuredLineInput, evaluate_structured_line

V17_CORE_CASES: list[tuple[str, StructuredLineInput]] = [
    (
        "DM-001",
        StructuredLineInput(
            customer_id="cust_atelier_nord",
            line_no=1,
            requested=250,
            client_ref="V-17",
        ),
    ),
    (
        "DM-002",
        StructuredLineInput(
            customer_id="cust_atelier_sud",
            line_no=1,
            requested=250,
            client_ref="V-17",
        ),
    ),
]

EXTENDED_CASES: list[tuple[str, StructuredLineInput]] = [
    *V17_CORE_CASES,
    (
        "DM-003",
        StructuredLineInput(
            customer_id="cust_atelier_nord",
            line_no=1,
            requested=250,
            client_ref="V-17",
            grade="A4",
        ),
    ),
    (
        "DM-004",
        StructuredLineInput(
            customer_id="cust_atelier_sud",
            line_no=1,
            requested=250,
            client_ref="V-17",
            grade="A4",
        ),
    ),
    (
        "DM-005",
        StructuredLineInput(
            customer_id="cust_atelier_nord",
            line_no=1,
            requested=250,
            head="CHC",
            thread_mm=6,
            length_mm=20,
        ),
    ),
    (
        "DM-007",
        StructuredLineInput(
            customer_id="cust_atelier_nord",
            line_no=1,
            requested=250,
            head="CHC",
            thread_mm=6,
            length_mm=22,
            grade="A2",
        ),
    ),
    (
        "DM-009",
        StructuredLineInput(
            customer_id="cust_atelier_nord",
            line_no=1,
            requested=200,
            head="CHC",
            thread_mm=6,
            length_mm=20,
            grade="A2",
        ),
    ),
]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Run Week 1 structured V-17 demo cases.")
    parser.add_argument("--database-url", type=str, default=None)
    parser.add_argument(
        "--all",
        action="store_true",
        help="Include DM-003, DM-004, DM-005, DM-007, and DM-009 in addition to DM-001/DM-002",
    )
    args = parser.parse_args(argv)

    cases = EXTENDED_CASES if args.all else V17_CORE_CASES
    engine = build_engine(args.database_url or get_settings().database_url)
    try:
        session = build_session_factory(engine)()
        try:
            output = []
            for label, payload in cases:
                decision = evaluate_structured_line(session, payload)
                output.append({"case_label": label, "decision": decision.model_dump()})
        finally:
            session.close()
    finally:
        engine.dispose()

    print(json.dumps(output, indent=2, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
