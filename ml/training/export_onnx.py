"""Export trained PyTorch `M2` / `M3` checkpoints to ONNX (FP32 + INT8) and verify parity.

Saves alongside `model.onnx` / `model_int8.onnx`:
- `crf_params.npz` (`transitions`, `start_transitions`, `end_transitions`)
- `span_heads.npz` (`head_w/b`, `grade_w/b`, `unit_w/b`)
- `labels.json` (`BIOES_LABELS`, `HEAD_CLASSES`, `GRADE_CLASSES`, `UNIT_CLASSES`)
- Updated `manifest.json` with SHA-256 checksums and PyTorch-vs-ONNX parity rate.
"""

from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
from typing import Any

import numpy as np
import torch
from onnxruntime.quantization import QuantType, quantize_dynamic

from ml.models.m2_bilstm_crf import BiLstmCrfMultiTaskModel, Vocab
from ml.models.m3_transformer_mtl import TransformerMtlModel
from ml.models.onnx_runtime import (
    OnnxBiLstmCrfPredictor,
    OnnxTransformerMtlPredictor,
    align_first_subwords,
)
from ml.schema import (
    BIOES_LABELS,
    GRADE_CLASSES,
    HEAD_CLASSES,
    UNIT_CLASSES,
    RfqExample,
    read_jsonl,
    unicode_pretokenize,
)

REPO_ROOT = Path(__file__).resolve().parents[2]


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def export_bundle(
    bundle_dir: Path,
    *,
    dev_rows: list[RfqExample] | None = None,
    quantize_int8: bool = True,
) -> dict[str, Any]:
    ckpt_path = bundle_dir / "best_model.pt"
    ckpt = torch.load(ckpt_path, map_location="cpu", weights_only=False)
    cfg: dict[str, Any] = ckpt["config"]
    is_transformer = bool(ckpt["is_transformer"])
    arch_cfg = cfg.get("arch", {})

    if is_transformer:
        from transformers import AutoConfig

        backbone = str(cfg["backbone"])
        hf_cfg = AutoConfig.from_pretrained(backbone)
        model: BiLstmCrfMultiTaskModel | TransformerMtlModel = TransformerMtlModel(
            backbone, arch_cfg, from_scratch_config=hf_cfg
        )
    else:
        model = BiLstmCrfMultiTaskModel(
            int(ckpt["vocab_size"]), int(ckpt["char_vocab_size"]), arch_cfg
        )

    model.load_state_dict(ckpt["model_state"])
    model.eval()
    encoder = model.encoder.eval()

    fp32_path = bundle_dir / "model.onnx"
    if is_transformer:
        dummy_ids = torch.ones((1, 12), dtype=torch.long)
        dummy_am = torch.ones((1, 12), dtype=torch.long)
        dummy_fsw = torch.arange(8, dtype=torch.long).unsqueeze(0)
        torch.onnx.export(
            encoder,
            (dummy_ids, dummy_am, dummy_fsw),
            str(fp32_path),
            input_names=["input_ids", "attention_mask", "first_subword_idx"],
            output_names=["emissions", "hidden"],
            dynamic_axes={
                "input_ids": {0: "batch", 1: "subword_len"},
                "attention_mask": {0: "batch", 1: "subword_len"},
                "first_subword_idx": {0: "batch", 1: "word_len"},
                "emissions": {0: "batch", 1: "word_len"},
                "hidden": {0: "batch", 1: "word_len"},
            },
            opset_version=17,
            dynamo=False,
        )
    else:
        max_c = int(cfg.get("max_word_len", 20))
        dummy_w = torch.ones((1, 10), dtype=torch.long)
        dummy_c = torch.ones((1, 10, max_c), dtype=torch.long)
        torch.onnx.export(
            encoder,
            (dummy_w, dummy_c),
            str(fp32_path),
            input_names=["word_ids", "char_ids"],
            output_names=["emissions", "hidden"],
            dynamic_axes={
                "word_ids": {0: "batch", 1: "word_len"},
                "char_ids": {0: "batch", 1: "word_len"},
                "emissions": {0: "batch", 1: "word_len"},
                "hidden": {0: "batch", 1: "word_len"},
            },
            opset_version=17,
            dynamo=False,
        )

    crf_path = bundle_dir / "crf_params.npz"
    np.savez(crf_path, **model.crf.export_numpy())

    heads_path = bundle_dir / "span_heads.npz"
    np.savez(heads_path, **model.span_heads.export_numpy())

    labels_path = bundle_dir / "labels.json"
    labels_path.write_text(
        json.dumps(
            {
                "bioes": list(BIOES_LABELS),
                "head": list(HEAD_CLASSES),
                "grade": list(GRADE_CLASSES),
                "unit": list(UNIT_CLASSES),
            },
            indent=2,
        )
        + "\n",
        encoding="utf-8",
    )

    int8_path = bundle_dir / "model_int8.onnx"
    if quantize_int8:
        if is_transformer:
            import onnx
            from onnxruntime.quantization.shape_inference import quant_pre_process

            prep_path = bundle_dir / "_prep.onnx"
            quant_pre_process(str(fp32_path), str(prep_path), skip_symbolic_shape=False)
            graph_model = onnx.load(str(prep_path))
            # Sensitivity-guided mixed precision: keep top-2 outlier layers + emission in FP32
            # and use per-channel QUInt8 + reduce_range to avoid AVX2 int16 saturation.
            excl = [
                n.name
                for n in graph_model.graph.node
                if any(k in n.name.lower() for k in ("emission", "layer.10", "layer.11"))
            ]
            quantize_dynamic(
                model_input=str(prep_path),
                model_output=str(int8_path),
                weight_type=QuantType.QUInt8,
                per_channel=True,
                reduce_range=True,
                nodes_to_exclude=excl,
            )
            prep_path.unlink(missing_ok=True)
        else:
            quantize_dynamic(
                model_input=str(fp32_path),
                model_output=str(int8_path),
                weight_type=QuantType.QInt8,
            )

    # Verify PyTorch vs ONNX FP32 numerical & Viterbi parity.
    parity: dict[str, Any] = {"checked": 0, "exact_tag_match": 0, "max_emission_diff": 0.0}
    if dev_rows:
        fp32_pred: OnnxBiLstmCrfPredictor | OnnxTransformerMtlPredictor
        if is_transformer:
            from tokenizers import Tokenizer

            fp32_pred = OnnxTransformerMtlPredictor(bundle_dir, prefer_int8=False)
            fast_tok = Tokenizer.from_file(str(bundle_dir / "tokenizer.json"))
            fast_tok.enable_truncation(max_length=int(cfg.get("max_subword_len", 160)))
            fast_tok.no_padding()
            max_wl = int(cfg.get("max_word_len", 128))
        else:
            fp32_pred = OnnxBiLstmCrfPredictor(bundle_dir, prefer_int8=False)
            vocab = Vocab.load(bundle_dir / "vocab.json")
            max_sl = int(cfg.get("max_seq_len", 128))

        max_diff = 0.0
        exact = 0
        checked = 0
        with torch.no_grad():
            for ex in dev_rows[:100]:
                toks = unicode_pretokenize(ex.text)
                if not toks:
                    continue
                if is_transformer:
                    toks = toks[:max_wl]
                    enc = fast_tok.encode([t.text for t in toks], is_pretokenized=True)
                    fsw, active = align_first_subwords(enc.word_ids, len(toks), max_wl)
                    if active == 0:
                        continue
                    pt_em, _ = encoder(
                        torch.tensor([enc.ids], dtype=torch.long),
                        torch.tensor([enc.attention_mask], dtype=torch.long),
                        torch.tensor([fsw], dtype=torch.long),
                    )
                    pt_path = model.crf.decode(pt_em, torch.ones((1, active), dtype=torch.bool))[0]
                else:
                    toks = toks[:max_sl]
                    w_ids, c_ids = vocab.encode_tokens([t.text for t in toks], max_seq_len=max_sl)
                    pt_em, _ = encoder(
                        torch.tensor([w_ids], dtype=torch.long),
                        torch.tensor([c_ids], dtype=torch.long),
                    )
                    pt_path = model.crf.decode(
                        pt_em, torch.ones((1, len(w_ids)), dtype=torch.bool)
                    )[0]

                _, onnx_em, _ = fp32_pred.forward_raw(ex.text)
                diff = float(np.max(np.abs(pt_em[0].numpy() - onnx_em)))
                max_diff = max(max_diff, diff)

                from ml.models.crf_layer import crf_viterbi_and_marginals_np

                onnx_path, _ = crf_viterbi_and_marginals_np(
                    onnx_em,
                    fp32_pred.crf_params["transitions"],
                    fp32_pred.crf_params["start_transitions"],
                    fp32_pred.crf_params["end_transitions"],
                )
                if onnx_path == pt_path:
                    exact += 1
                checked += 1

        parity = {
            "checked": checked,
            "exact_tag_match": exact,
            "exact_tag_match_rate": round(exact / checked, 6) if checked else 1.0,
            "max_emission_diff": round(max_diff, 6),
        }

    # Update manifest with SHA-256 of serving files (excluding heavy best_model.pt).
    manifest_path = bundle_dir / "manifest.json"
    manifest = (
        json.loads(manifest_path.read_text(encoding="utf-8")) if manifest_path.is_file() else {}
    )
    tracked = [
        "model.onnx",
        "model_int8.onnx",
        "crf_params.npz",
        "span_heads.npz",
        "labels.json",
        "vocab.json",
        "tokenizer.json",
    ]
    files_map: dict[str, str] = {}
    for fname in tracked:
        fp = bundle_dir / fname
        if fp.is_file():
            files_map[fname] = _sha256(fp)
    manifest["files"] = files_map
    manifest["fp32_size_mb"] = round(fp32_path.stat().st_size / (1024 * 1024), 3)
    if int8_path.is_file():
        manifest["int8_size_mb"] = round(int8_path.stat().st_size / (1024 * 1024), 3)
    manifest["onnx_parity"] = parity
    manifest_path.write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")

    return {
        "fp32_size_mb": manifest["fp32_size_mb"],
        "int8_size_mb": manifest.get("int8_size_mb"),
        "onnx_parity": parity,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="Export trained M2/M3 checkpoint to ONNX.")
    parser.add_argument("--bundle-dir", type=Path, required=True)
    parser.add_argument(
        "--dev-path", type=Path, default=REPO_ROOT / "ml/data/datasets/generated/dev_synth.jsonl"
    )
    parser.add_argument("--no-int8", action="store_true")
    args = parser.parse_args()

    dev_rows = (
        [RfqExample.from_dict(r) for r in read_jsonl(args.dev_path)]
        if args.dev_path.is_file()
        else None
    )
    info = export_bundle(
        args.bundle_dir.resolve(), dev_rows=dev_rows, quantize_int8=not args.no_int8
    )
    print(json.dumps(info, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
