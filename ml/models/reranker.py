"""Stage 3: Semantic Bi-Encoder candidate reranker replacing RapidFuzz.

Fine-tunes a compact multilingual MiniLM encoder using in-batch InfoNCE
(MultipleNegativesRankingLoss) over `(noisy_rfq_line, canonical_product_text)`
pairs — strictly using pure PyTorch + `transformers` (no extra dependency) —
then exports ONNX INT8 and precomputes normalized `catalog_embeddings.npz`.

Evaluated strictly on `MRR@5`, `Recall@1`, `Recall@3`, `Recall@5`, and `NDCG@5`
against RapidFuzz on hard synonym/typo/reordered lines where multiple catalog
candidates share the same dimensions (mirroring `CH-001`..`CH-003`).
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import json
import math
import random
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import numpy as np
import onnxruntime as ort
import yaml
from rapidfuzz import fuzz

from ml.schema import SCHEMA_VERSION, RfqExample, read_jsonl

REPO_ROOT = Path(__file__).resolve().parents[2]


def load_catalog_rows(catalog_csv: Path) -> list[dict[str, str]]:
    with catalog_csv.open("r", encoding="utf-8", newline="") as handle:
        return list(csv.DictReader(handle))


def product_text(row: dict[str, str]) -> str:
    return (
        f"{row['sku']} {row['name_fr']} | tête {row['head']} | "
        f"M{row['thread_mm']}x{row['length_mm']} | inox {row['grade']}"
    )


def _mean_pool_np(last_hidden: np.ndarray, attention_mask: np.ndarray) -> np.ndarray:
    mask = attention_mask[:, :, None].astype(np.float32)
    summed = np.sum(last_hidden * mask, axis=1)
    denom = np.clip(np.sum(mask, axis=1), 1e-6, None)
    emb = summed / denom
    norms = np.clip(np.linalg.norm(emb, axis=1, keepdims=True), 1e-6, None)
    return emb / norms


def _dcg_at_k(rels: list[int], k: int) -> float:
    return sum(r / math.log2(idx + 2) for idx, r in enumerate(rels[:k]))


def evaluate_ranking(
    queries: list[tuple[str, str, list[dict[str, str]]]],
    scorer: Any,
    name: str,
) -> dict[str, Any]:
    """Score `(query_text, target_sku, candidate_rows)` using `scorer(query, candidates)`."""
    r1 = r3 = r5 = 0
    mrr_sum = 0.0
    ndcg_sum = 0.0
    lats: list[float] = []

    for q_text, target_sku, cands in queries:
        t0 = time.perf_counter()
        scores = scorer(q_text, cands)
        lats.append((time.perf_counter() - t0) * 1000.0)
        order = sorted(range(len(cands)), key=lambda i: (-scores[i], cands[i]["sku"]))
        ranked_skus = [cands[i]["sku"] for i in order]
        if target_sku not in ranked_skus:
            continue
        rank = ranked_skus.index(target_sku) + 1
        if rank == 1:
            r1 += 1
        if rank <= 3:
            r3 += 1
        if rank <= 5:
            r5 += 1
            mrr_sum += 1.0 / rank
        rels = [1 if sku == target_sku else 0 for sku in ranked_skus[:5]]
        ndcg_sum += _dcg_at_k(rels, 5) / 1.0

    n = max(len(queries), 1)
    lats.sort()
    return {
        "model": name,
        "queries": len(queries),
        "recall_at_1": round(r1 / n, 4),
        "recall_at_3": round(r3 / n, 4),
        "recall_at_5": round(r5 / n, 4),
        "mrr_at_5": round(mrr_sum / n, 4),
        "ndcg_at_5": round(ndcg_sum / n, 4),
        "latency_ms_p95": round(lats[int(0.95 * (len(lats) - 1))], 3) if lats else 0.0,
    }


def rapidfuzz_scorer(query: str, cands: list[dict[str, str]]) -> list[float]:
    ql = query.lower()
    out = []
    for row in cands:
        ct = f"{row['sku']} {row['name_fr']}".lower()
        out.append(0.5 * fuzz.token_set_ratio(ql, ct) + 0.5 * fuzz.token_sort_ratio(ql, ct))
    return out


def build_hard_ranking_queries(
    rows: list[RfqExample], catalog: list[dict[str, str]], *, limit: int = 400
) -> list[tuple[str, str, list[dict[str, str]]]]:
    """Simulate `CLARIFY` with missing `head` (3 candidates per dim+grade, like CH-001..CH-003)."""
    by_key = {
        (r["head"], int(r["thread_mm"]), int(r["length_mm"]), r["grade"]): r["sku"] for r in catalog
    }
    by_dim_grade: dict[tuple[int, int, str], list[dict[str, str]]] = {}
    for r in catalog:
        by_dim_grade.setdefault((int(r["thread_mm"]), int(r["length_mm"]), r["grade"]), []).append(
            r
        )

    queries: list[tuple[str, str, list[dict[str, str]]]] = []
    for ex in rows:
        if ex.has_conflict or ex.has_negation or ex.slots.get("client_ref") is not None:
            continue
        if not (set(ex.slices) & {"synonyms_norms", "typos_ocr", "reordered_prose"}):
            continue
        h = ex.slots.get("head")
        t = ex.slots.get("thread_mm")
        l_mm = ex.slots.get("length_mm")
        g = ex.slots.get("grade")
        if None in (h, t, l_mm, g):
            continue
        sku = by_key.get((str(h), int(t), int(l_mm), str(g)))
        if sku is None:
            continue
        cands = by_dim_grade[(int(t), int(l_mm), str(g))]
        if len(cands) >= 2:
            queries.append((ex.text, sku, cands))
        if len(queries) >= limit:
            break
    return queries


class OnnxBiEncoderReranker:
    """CPU ONNX bi-encoder with precomputed catalog embeddings."""

    def __init__(
        self, bundle_dir: Path, *, prefer_int8: bool = True, intra_threads: int = 4
    ) -> None:
        from tokenizers import Tokenizer

        self.bundle_dir = bundle_dir
        self.manifest = json.loads((bundle_dir / "manifest.json").read_text(encoding="utf-8"))
        self.max_len = int(self.manifest.get("max_len", 96))
        self.tokenizer = Tokenizer.from_file(str(bundle_dir / "tokenizer.json"))
        self.tokenizer.enable_truncation(max_length=self.max_len)
        self.tokenizer.enable_padding(pad_id=int(self.manifest.get("pad_token_id", 0)))

        int8 = bundle_dir / "model_int8.onnx"
        fp32 = bundle_dir / "model.onnx"
        onnx_path = int8 if (prefer_int8 and int8.is_file()) else fp32
        opts = ort.SessionOptions()
        opts.intra_op_num_threads = intra_threads
        opts.inter_op_num_threads = 1
        self.session = ort.InferenceSession(
            str(onnx_path), sess_options=opts, providers=["CPUExecutionProvider"]
        )

        emb_npz = np.load(bundle_dir / "catalog_embeddings.npz", allow_pickle=False)
        skus = [str(s) for s in emb_npz["skus"].tolist()]
        mat = emb_npz["embeddings"].astype(np.float32)
        self.sku_to_idx = {sku: i for i, sku in enumerate(skus)}
        self.catalog_emb = mat

    def encode(self, texts: list[str]) -> np.ndarray:
        encs = self.tokenizer.encode_batch(texts)
        ids = np.asarray([e.ids for e in encs], dtype=np.int64)
        am = np.asarray([e.attention_mask for e in encs], dtype=np.int64)
        (emb,) = self.session.run(None, {"input_ids": ids, "attention_mask": am})
        return emb

    def score_candidates(self, query: str, cands: list[dict[str, str]]) -> list[float]:
        q_emb = self.encode([query])[0]  # (D,)
        scores: list[float] = []
        for row in cands:
            idx = self.sku_to_idx.get(row["sku"])
            if idx is not None:
                c_emb = self.catalog_emb[idx]
            else:
                c_emb = self.encode([product_text(row)])[0]
            scores.append(float(np.dot(q_emb, c_emb)))
        return scores


def train_reranker(config_path: Path, *, max_pairs_override: int | None = None) -> dict[str, Any]:
    import torch
    import torch.nn as nn
    import torch.nn.functional as F
    from onnxruntime.quantization import QuantType, quantize_dynamic
    from tokenizers import Tokenizer
    from transformers import AutoModel, AutoTokenizer

    cfg = yaml.safe_load(config_path.read_text(encoding="utf-8"))
    seed = int(cfg.get("seed", 42))
    random.seed(seed)
    np.random.seed(seed)
    torch.manual_seed(seed)

    catalog = load_catalog_rows(REPO_ROOT / cfg["catalog_path"])
    by_key = {(r["head"], int(r["thread_mm"]), int(r["length_mm"]), r["grade"]): r for r in catalog}
    train_rows = [RfqExample.from_dict(r) for r in read_jsonl(REPO_ROOT / cfg["train_path"])]
    dev_rows = [RfqExample.from_dict(r) for r in read_jsonl(REPO_ROOT / cfg["dev_path"])]

    pairs: list[tuple[str, str]] = []
    for ex in train_rows:
        if ex.has_conflict or ex.has_negation or ex.slots.get("client_ref") is not None:
            continue
        h, t, l_mm, g = (
            ex.slots.get("head"),
            ex.slots.get("thread_mm"),
            ex.slots.get("length_mm"),
            ex.slots.get("grade"),
        )
        if None in (h, t, l_mm, g):
            continue
        prod = by_key.get((str(h), int(t), int(l_mm), str(g)))
        if prod is not None:
            pairs.append((ex.text, product_text(prod)))

    t_cfg = cfg.get("train", {})
    max_pairs = int(max_pairs_override or t_cfg.get("max_pairs", 6000))
    random.shuffle(pairs)
    pairs = pairs[:max_pairs]

    out_dir = REPO_ROOT / cfg["output_dir"]
    out_dir.mkdir(parents=True, exist_ok=True)
    backbone = str(cfg["backbone"])
    max_len = int(cfg.get("max_len", 96))

    hf_tok = AutoTokenizer.from_pretrained(backbone, use_fast=True)
    tok_path = out_dir / "tokenizer.json"
    hf_tok.backend_tokenizer.save(str(tok_path))
    pad_id = int(hf_tok.pad_token_id if hf_tok.pad_token_id is not None else 0)

    class _BiEncoder(nn.Module):
        def __init__(self, name: str) -> None:
            super().__init__()
            self.enc = AutoModel.from_pretrained(name)

        def forward(self, input_ids: torch.Tensor, attention_mask: torch.Tensor) -> torch.Tensor:
            out = self.enc(input_ids=input_ids, attention_mask=attention_mask).last_hidden_state
            mask = attention_mask.unsqueeze(-1).float()
            pooled = (out * mask).sum(dim=1) / mask.sum(dim=1).clamp_min(1e-6)
            return F.normalize(pooled, p=2, dim=-1)

    device = torch.device("cuda" if torch.cuda.is_available() else "cpu")
    model = _BiEncoder(backbone).to(device)
    if hasattr(model.enc, "embeddings"):
        for p in model.enc.embeddings.parameters():
            p.requires_grad = False
    epochs = int(t_cfg.get("epochs", 3))
    bsz = int(t_cfg.get("batch_size", 32))
    temp = float(t_cfg.get("temperature", 0.05))
    use_fp16 = bool(t_cfg.get("fp16", True)) and device.type == "cuda"
    trainable = [p for p in model.parameters() if p.requires_grad]
    opt = torch.optim.AdamW(trainable, lr=float(t_cfg.get("lr", 3e-5)), weight_decay=0.01)
    scaler = torch.amp.GradScaler("cuda", enabled=use_fp16)

    fast_tok = Tokenizer.from_file(str(tok_path))
    fast_tok.enable_truncation(max_length=max_len)
    fast_tok.enable_padding(pad_id=pad_id)

    t0 = time.perf_counter()
    print(f"[reranker] {backbone} on {device} | pairs={len(pairs)} | epochs={epochs}", flush=True)
    for ep in range(1, epochs + 1):
        model.train()
        random.shuffle(pairs)
        losses = []
        for i in range(0, len(pairs), bsz):
            batch = pairs[i : i + bsz]
            if len(batch) < 2:
                continue
            q_enc = fast_tok.encode_batch([p[0] for p in batch])
            p_enc = fast_tok.encode_batch([p[1] for p in batch])
            q_ids = torch.tensor([e.ids for e in q_enc], dtype=torch.long, device=device)
            q_am = torch.tensor([e.attention_mask for e in q_enc], dtype=torch.long, device=device)
            p_ids = torch.tensor([e.ids for e in p_enc], dtype=torch.long, device=device)
            p_am = torch.tensor([e.attention_mask for e in p_enc], dtype=torch.long, device=device)

            opt.zero_grad(set_to_none=True)
            with torch.amp.autocast("cuda", enabled=use_fp16):
                qe = model(q_ids, q_am)
                pe = model(p_ids, p_am)
                logits = (qe @ pe.T) / temp
                targets = torch.arange(len(batch), device=device)
                loss = 0.5 * (F.cross_entropy(logits, targets) + F.cross_entropy(logits.T, targets))
            scaler.scale(loss).backward()
            scaler.step(opt)
            scaler.update()
            losses.append(float(loss.item()))
        print(f"  epoch {ep}/{epochs} | loss={sum(losses) / max(len(losses), 1):.4f}", flush=True)

    # Export ONNX FP32 + INT8
    model.cpu().eval()
    fp32_path = out_dir / "model.onnx"
    int8_path = out_dir / "model_int8.onnx"
    d_ids = torch.ones((1, 16), dtype=torch.long)
    d_am = torch.ones((1, 16), dtype=torch.long)
    torch.onnx.export(
        model,
        (d_ids, d_am),
        str(fp32_path),
        input_names=["input_ids", "attention_mask"],
        output_names=["embeddings"],
        dynamic_axes={
            "input_ids": {0: "batch", 1: "seq"},
            "attention_mask": {0: "batch", 1: "seq"},
            "embeddings": {0: "batch"},
        },
        opset_version=17,
        dynamo=False,
    )
    from onnxruntime.quantization.shape_inference import quant_pre_process

    prep_path = out_dir / "_prep.onnx"
    quant_pre_process(str(fp32_path), str(prep_path), skip_symbolic_shape=True)
    quantize_dynamic(
        str(prep_path),
        str(int8_path),
        weight_type=QuantType.QUInt8,
        per_channel=True,
        reduce_range=True,
    )
    prep_path.unlink(missing_ok=True)

    # Precompute catalog embeddings using INT8 session
    sess = ort.InferenceSession(str(int8_path), providers=["CPUExecutionProvider"])
    cat_texts = [product_text(r) for r in catalog]
    cat_encs = fast_tok.encode_batch(cat_texts)
    (cat_embs,) = sess.run(
        None,
        {
            "input_ids": np.asarray([e.ids for e in cat_encs], dtype=np.int64),
            "attention_mask": np.asarray([e.attention_mask for e in cat_encs], dtype=np.int64),
        },
    )
    emb_path = out_dir / "catalog_embeddings.npz"
    np.savez(
        emb_path,
        skus=np.asarray([r["sku"] for r in catalog]),
        embeddings=cat_embs.astype(np.float32),
    )

    manifest = {
        "schema_version": SCHEMA_VERSION,
        "model_name": cfg.get("model_name", "reranker_biencoder_v2"),
        "model_family": "biencoder_reranker",
        "backbone": backbone,
        "trained_at_utc": datetime.now(UTC).isoformat(),
        "max_len": max_len,
        "pad_token_id": pad_id,
        "train_pairs": len(pairs),
        "train_seconds": round(time.perf_counter() - t0, 2),
        "files": {
            "model_int8.onnx": hashlib.sha256(int8_path.read_bytes()).hexdigest(),
            "tokenizer.json": hashlib.sha256(tok_path.read_bytes()).hexdigest(),
            "catalog_embeddings.npz": hashlib.sha256(emb_path.read_bytes()).hexdigest(),
        },
    }
    (out_dir / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")

    # Quick dev ranking evaluation vs RapidFuzz
    reranker = OnnxBiEncoderReranker(out_dir, prefer_int8=True)
    dev_q = build_hard_ranking_queries(dev_rows, catalog, limit=400)
    rf_m = evaluate_ranking(dev_q, rapidfuzz_scorer, "rapidfuzz")
    bi_m = evaluate_ranking(dev_q, reranker.score_candidates, "biencoder_int8")
    manifest["dev_ranking"] = {"rapidfuzz": rf_m, "biencoder_int8": bi_m}
    (out_dir / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
    return manifest


def main() -> int:
    parser = argparse.ArgumentParser(description="Train Stage 3 Bi-Encoder semantic reranker.")
    parser.add_argument(
        "--config", type=Path, default=REPO_ROOT / "ml/configs/reranker_biencoder.yaml"
    )
    parser.add_argument("--max-pairs", type=int, default=None)
    args = parser.parse_args()
    print(
        json.dumps(
            train_reranker(args.config.resolve(), max_pairs_override=args.max_pairs), indent=2
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
