"""CLI to generate synthetic splits, enforce zero leakage, and write a manifest.

Usage:
    python -m ml.data.split_and_validate --config ml/configs/data_gen.yaml
"""

from __future__ import annotations

import argparse
import hashlib
import json
from collections import Counter
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import yaml

from ml.data.email_composer import compose_emails
from ml.data.generator import generate_split
from ml.schema import CANONICAL_SLOTS, SCHEMA_VERSION, EmailExample, RfqExample, write_jsonl

REPO_ROOT = Path(__file__).resolve().parents[2]


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def _summarize_examples(examples: list[RfqExample]) -> dict[str, Any]:
    span_counts: Counter[str] = Counter()
    slice_counts: Counter[str] = Counter()
    slot_non_null: Counter[str] = Counter()
    scenario_counts: Counter[str] = Counter()
    families: set[str] = set()

    for ex in examples:
        families.add(ex.template_family_id)
        scenario_counts[str(ex.meta.get("scenario", "unknown"))] += 1
        for sp in ex.spans:
            span_counts[sp.label] += 1
        for sl in ex.slices:
            slice_counts[sl] += 1
        for slot in CANONICAL_SLOTS:
            if ex.slots.get(slot) is not None:
                slot_non_null[slot] += 1

    return {
        "count": len(examples),
        "unique_template_families": len(families),
        "template_families": sorted(families),
        "spans": dict(sorted(span_counts.items())),
        "slices": dict(sorted(slice_counts.items())),
        "slot_non_null": dict(sorted(slot_non_null.items())),
        "scenarios": dict(sorted(scenario_counts.items())),
    }


def _summarize_emails(emails: list[EmailExample]) -> dict[str, Any]:
    intents: Counter[str] = Counter()
    for em in emails:
        for ln in em.lines:
            intents[ln.intent] += 1
    return {
        "email_count": len(emails),
        "total_lines": sum(intents.values()),
        "intents": dict(sorted(intents.items())),
    }


def verify_no_leakage(splits: dict[str, list[RfqExample]]) -> None:
    names = list(splits.keys())
    for i in range(len(names)):
        for j in range(i + 1, len(names)):
            a, b = names[i], names[j]
            fam_a = {ex.template_family_id for ex in splits[a]}
            fam_b = {ex.template_family_id for ex in splits[b]}
            overlap_fam = fam_a & fam_b
            if overlap_fam:
                raise AssertionError(
                    f"Template family leakage between {a} and {b}: {sorted(overlap_fam)}"
                )
            txt_a = {" ".join(ex.text.lower().split()) for ex in splits[a]}
            txt_b = {" ".join(ex.text.lower().split()) for ex in splits[b]}
            overlap_txt = txt_a & txt_b
            if overlap_txt:
                raise AssertionError(
                    f"Text leakage between {a} and {b}: {len(overlap_txt)} duplicate lines"
                )


def _check_subword_alignment(
    splits: dict[str, list[RfqExample]], model_name: str
) -> dict[str, Any]:
    from tokenizers import Tokenizer  # optional check when tokenizers installed

    tok = Tokenizer.from_pretrained(model_name)
    total_spans = 0
    aligned_spans = 0
    mismatches: list[str] = []

    for split_name, rows in splits.items():
        for ex in rows:
            enc = tok.encode(ex.text, add_special_tokens=False)
            offsets = enc.offsets
            # Normalize leading SentencePiece spaces included inside offsets.
            trimmed: list[tuple[int, int]] = []
            for s, e in offsets:
                if s >= e:
                    continue
                while s < e and ex.text[s].isspace():
                    s += 1
                while e > s and ex.text[e - 1].isspace():
                    e -= 1
                if s < e:
                    trimmed.append((s, e))
            starts = {s for s, _ in trimmed}
            ends = {e for _, e in trimmed}
            for sp in ex.spans:
                total_spans += 1
                if sp.start in starts and sp.end in ends:
                    aligned_spans += 1
                elif len(mismatches) < 10:
                    mismatches.append(
                        f"{split_name}/{ex.id}: {sp.label}[{sp.start}:{sp.end}]={sp.text!r}"
                    )

    return {
        "tokenizer": model_name,
        "total_spans": total_spans,
        "aligned_spans": aligned_spans,
        "alignment_rate": round(aligned_spans / total_spans, 6) if total_spans else 1.0,
        "sample_mismatches": mismatches,
    }


def run_generation(
    config_path: Path,
    *,
    output_dir_override: Path | None = None,
    check_tokenizer: str | None = None,
) -> dict[str, Any]:
    cfg = yaml.safe_load(config_path.read_text(encoding="utf-8"))
    seed = int(cfg.get("seed", 42))
    counts: dict[str, int] = cfg["counts"]
    email_counts: dict[str, int] = cfg.get("email_counts", {})
    weights: dict[str, float] = cfg["scenario_weights"]

    out_dir = output_dir_override or (REPO_ROOT / cfg["output_dir"])
    out_dir.mkdir(parents=True, exist_ok=True)

    # Also avoid exact duplicates with legacy v1 dev/challenge/test texts.
    blocked: set[str] = set()
    for rel in (
        "data/rfq/rfq_dev.csv",
        "evaluation/challenge/challenge_rfq.csv",
        "data/rfq/rfq_test.csv",
    ):
        p = REPO_ROOT / rel
        if p.is_file():
            import csv

            with p.open("r", encoding="utf-8", newline="") as handle:
                for row in csv.DictReader(handle):
                    txt = (row.get("request_fr") or "").strip()
                    if txt:
                        blocked.add(" ".join(txt.lower().split()))

    splits: dict[str, list[RfqExample]] = {}
    emails_by_split: dict[str, list[EmailExample]] = {}
    files_meta: dict[str, dict[str, Any]] = {}

    for offset, split_name in enumerate(("train_synth", "dev_synth", "test_synth_ood")):
        n = int(counts.get(split_name, 0))
        if n <= 0:
            continue
        rows = generate_split(
            split_name,
            n,
            seed=seed + offset * 1009,
            scenario_weights=weights,
            forbidden_texts=blocked,
        )
        for ex in rows:
            blocked.add(" ".join(ex.text.lower().split()))
        splits[split_name] = rows

        out_file = out_dir / f"{split_name}.jsonl"
        write_jsonl(out_file, [ex.to_dict() for ex in rows])
        files_meta[out_file.name] = {
            "sha256": _sha256_file(out_file),
            "bytes": out_file.stat().st_size,
            "stats": _summarize_examples(rows),
        }

        en = int(email_counts.get(split_name, 0))
        if en > 0:
            emails = compose_emails(split_name, en, seed=seed + 9001 + offset * 331, item_pool=rows)
            emails_by_split[split_name] = emails
            em_file = out_dir / f"emails_{split_name}.jsonl"
            write_jsonl(em_file, [em.to_dict() for em in emails])
            files_meta[em_file.name] = {
                "sha256": _sha256_file(em_file),
                "bytes": em_file.stat().st_size,
                "stats": _summarize_emails(emails),
            }

    verify_no_leakage(splits)

    manifest: dict[str, Any] = {
        "schema_version": SCHEMA_VERSION,
        "generated_at_utc": datetime.now(UTC).isoformat(),
        "seed": seed,
        "generator_uses_llm_api": False,
        "leakage_check": "passed",
        "files": files_meta,
    }
    if check_tokenizer:
        manifest["subword_alignment"] = _check_subword_alignment(splits, check_tokenizer)

    manifest_path = out_dir / "manifest.json"
    manifest_path.write_text(
        json.dumps(manifest, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
    )
    return manifest


def main() -> int:
    parser = argparse.ArgumentParser(description="Generate and validate DevisMatch AI v2 datasets.")
    parser.add_argument("--config", type=Path, default=REPO_ROOT / "ml/configs/data_gen.yaml")
    parser.add_argument("--output-dir", type=Path, default=None)
    parser.add_argument("--check-tokenizer", type=str, default=None)
    args = parser.parse_args()

    manifest = run_generation(
        args.config.resolve(),
        output_dir_override=args.output_dir.resolve() if args.output_dir else None,
        check_tokenizer=args.check_tokenizer,
    )
    print(json.dumps(manifest, indent=2, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
