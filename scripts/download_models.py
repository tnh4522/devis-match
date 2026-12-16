"""Verify (or download) self-hosted DevisMatch AI v2.0 model bundles with SHA-256.

Usage:
    # Verify local bundles under artifacts/models/:
    python scripts/download_models.py --verify-only

    # Download a published release archive and verify checksums:
    python scripts/download_models.py --url <release-tar-gz-url> --sha256 <hex>
"""

from __future__ import annotations

import argparse
import hashlib
import json
import tarfile
import urllib.request
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[1]


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def verify_bundles(models_dir: Path) -> dict[str, Any]:
    if not models_dir.is_dir():
        return {"models_dir": str(models_dir), "ok": False, "bundles": {}, "error": "missing dir"}

    report: dict[str, Any] = {}
    all_ok = True
    for sub in sorted(models_dir.iterdir()):
        manifest_path = sub / "manifest.json"
        if not sub.is_dir() or not manifest_path.is_file():
            continue
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        files = manifest.get("files") or {}
        mismatches: list[str] = []
        missing: list[str] = []
        for fname, expected in files.items():
            # Allow stripping FP32 model.onnx when INT8 bundle is distributed alone.
            fp = sub / fname
            if not fp.is_file():
                if fname == "model.onnx" and (sub / "model_int8.onnx").is_file():
                    continue
                missing.append(fname)
                continue
            actual = sha256_file(fp)
            if actual != expected:
                mismatches.append(f"{fname}: expected {expected[:12]}, got {actual[:12]}")
        ok = not mismatches and not missing
        if not ok:
            all_ok = False
        report[sub.name] = {"ok": ok, "missing": missing, "mismatches": mismatches}

    return {"models_dir": str(models_dir), "ok": all_ok and bool(report), "bundles": report}


def main() -> int:
    parser = argparse.ArgumentParser(description="Download or verify DevisMatch AI v2.0 models.")
    parser.add_argument("--models-dir", type=Path, default=REPO_ROOT / "artifacts/models")
    parser.add_argument("--url", type=str, default=None)
    parser.add_argument("--sha256", type=str, default=None)
    parser.add_argument("--verify-only", action="store_true")
    args = parser.parse_args()

    models_dir = args.models_dir.resolve()
    if args.url and not args.verify_only:
        models_dir.parent.mkdir(parents=True, exist_ok=True)
        archive = models_dir.parent / "devismatch_v2_models.tar.gz"
        print(f"Downloading {args.url} -> {archive} ...")
        urllib.request.urlretrieve(args.url, archive)
        if args.sha256:
            actual = sha256_file(archive)
            if actual.lower() != args.sha256.lower():
                archive.unlink(missing_ok=True)
                raise SystemExit(f"Archive SHA-256 mismatch: {actual} != {args.sha256}")
        with tarfile.open(archive, "r:gz") as tf:
            tf.extractall(path=models_dir.parent, filter="data")
        archive.unlink(missing_ok=True)

    res = verify_bundles(models_dir)
    print(json.dumps(res, indent=2))
    return 0 if res["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
