"""Unified PyTorch trainer for `M2` (BiLSTM-CRF from scratch) and `M3` (CamemBERT-MTL).

Supports:
- Deterministic seeding (`random`, `numpy`, `torch`, `torch.cuda`)
- Stochastic word dropout (for `M2` OOV robustness)
- Mixed precision FP16 + gradient accumulation + optional gradient checkpointing (for 4 GB VRAM)
- Differential learning rates (`lr_encoder` vs `lr_head`) + linear warmup & decay
- Early stopping on `dev_synth` strict BIOES span micro-F1
- Automatic ONNX export (FP32 + INT8) + parity check when training completes

Usage:
    python -m ml.training.train_ner --config ml/configs/m2_bilstm_crf.yaml
    python -m ml.training.train_ner --config ml/configs/m3_camembert_mtl.yaml --max-train 500
"""

from __future__ import annotations

import argparse
import hashlib
import json
import random
import subprocess
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import numpy as np
import torch
import yaml
from seqeval.metrics import f1_score as seq_f1
from seqeval.scheme import IOBES
from torch.utils.data import DataLoader, Dataset, Sampler

from ml.models.m2_bilstm_crf import BiLstmCrfMultiTaskModel, Vocab
from ml.models.m3_transformer_mtl import TransformerMtlModel
from ml.models.onnx_runtime import align_first_subwords
from ml.schema import (
    GRADE2ID,
    HEAD2ID,
    ID2LABEL,
    LABEL2ID,
    SCHEMA_VERSION,
    UNIT2ID,
    RfqExample,
    read_jsonl,
    spans_to_bioes,
    unicode_pretokenize,
)

REPO_ROOT = Path(__file__).resolve().parents[2]


def seed_everything(seed: int) -> None:
    random.seed(seed)
    np.random.seed(seed)
    torch.manual_seed(seed)
    if torch.cuda.is_available():
        torch.cuda.manual_seed_all(seed)


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def _git_short() -> str:
    try:
        return subprocess.check_output(
            ["git", "rev-parse", "--short", "HEAD"], cwd=REPO_ROOT, text=True
        ).strip()
    except Exception:
        return "unknown"


def _extract_span_targets(
    ex: RfqExample, active_words: int
) -> tuple[list[int], dict[str, list[tuple[int, int, int]]]]:
    tokens = unicode_pretokenize(ex.text)
    full_tags = spans_to_bioes(tokens, ex.spans)
    tag_ids = [LABEL2ID[t] for t in full_tags[:active_words]]

    start_to_idx = {tok.start: i for i, tok in enumerate(tokens[:active_words])}
    end_to_idx = {tok.end: i for i, tok in enumerate(tokens[:active_words])}
    targets: dict[str, list[tuple[int, int, int]]] = {"HEAD": [], "GRADE": [], "UNIT": []}

    for sp in ex.spans:
        if sp.start not in start_to_idx or sp.end not in end_to_idx:
            continue
        i0, i1 = start_to_idx[sp.start], end_to_idx[sp.end]
        if sp.label == "HEAD" and sp.canonical in HEAD2ID:
            targets["HEAD"].append((i0, i1, HEAD2ID[str(sp.canonical)]))
        elif sp.label == "GRADE" and sp.canonical in GRADE2ID:
            targets["GRADE"].append((i0, i1, GRADE2ID[str(sp.canonical)]))
        elif sp.label == "MATERIAL_AMBIG":
            # Explicitly train the grade head to emit NONE on bare "inox" spans!
            targets["GRADE"].append((i0, i1, GRADE2ID["NONE"]))
        elif sp.label == "UNIT" and sp.canonical in UNIT2ID:
            targets["UNIT"].append((i0, i1, UNIT2ID[str(sp.canonical)]))
    return tag_ids, targets


class BucketBatchSampler(Sampler[list[int]]):
    """Groups sequences of similar length into batches to minimize CRF padding overhead."""

    def __init__(self, lengths: list[int], batch_size: int, *, shuffle: bool = True) -> None:
        self.lengths = lengths
        self.batch_size = batch_size
        self.shuffle = shuffle

    def __iter__(self) -> Any:
        indices = list(range(len(self.lengths)))
        if self.shuffle:
            random.shuffle(indices)
            # Sort within megabatches of 16 * batch_size so ordering stays randomized each epoch.
            mega = self.batch_size * 16
            batches: list[list[int]] = []
            for i in range(0, len(indices), mega):
                chunk = sorted(indices[i : i + mega], key=lambda idx: self.lengths[idx])
                for j in range(0, len(chunk), self.batch_size):
                    batches.append(chunk[j : j + self.batch_size])
            random.shuffle(batches)
            yield from batches
        else:
            indices.sort(key=lambda idx: self.lengths[idx])
            for j in range(0, len(indices), self.batch_size):
                yield indices[j : j + self.batch_size]

    def __len__(self) -> int:
        return (len(self.lengths) + self.batch_size - 1) // self.batch_size


class BiLstmDataset(Dataset[dict[str, Any]]):
    def __init__(self, rows: list[RfqExample], vocab: Vocab, max_seq_len: int = 128) -> None:
        self.items: list[dict[str, Any]] = []
        for ex in rows:
            toks = unicode_pretokenize(ex.text)[:max_seq_len]
            if not toks:
                continue
            w_ids, c_ids = vocab.encode_tokens([t.text for t in toks], max_seq_len=max_seq_len)
            tag_ids, span_targets = _extract_span_targets(ex, len(toks))
            self.items.append(
                {
                    "word_ids": w_ids,
                    "char_ids": c_ids,
                    "tags": tag_ids,
                    "span_targets": span_targets,
                }
            )

    def __len__(self) -> int:
        return len(self.items)

    def __getitem__(self, idx: int) -> dict[str, Any]:
        return self.items[idx]


def make_bilstm_collate(vocab: Vocab, *, word_dropout: float = 0.0) -> Any:
    def _collate(batch: list[dict[str, Any]]) -> dict[str, Any]:
        bsz = len(batch)
        max_w = max(len(it["word_ids"]) for it in batch)
        max_c = vocab.max_word_len
        w_t = torch.full((bsz, max_w), vocab.pad_word_id, dtype=torch.long)
        c_t = torch.full((bsz, max_w, max_c), vocab.pad_char_id, dtype=torch.long)
        tags_t = torch.zeros((bsz, max_w), dtype=torch.long)
        mask_t = torch.zeros((bsz, max_w), dtype=torch.bool)
        span_targets: dict[str, list[tuple[int, int, int, int]]] = {
            "HEAD": [],
            "GRADE": [],
            "UNIT": [],
        }
        for b, it in enumerate(batch):
            ln = len(it["word_ids"])
            w_row = list(it["word_ids"])
            if word_dropout > 0:
                w_row = [
                    vocab.unk_word_id
                    if (wid != vocab.pad_word_id and random.random() < word_dropout)
                    else wid
                    for wid in w_row
                ]
            w_t[b, :ln] = torch.tensor(w_row, dtype=torch.long)
            c_t[b, :ln] = torch.tensor(it["char_ids"], dtype=torch.long)
            tags_t[b, :ln] = torch.tensor(it["tags"], dtype=torch.long)
            mask_t[b, :ln] = True
            for task in ("HEAD", "GRADE", "UNIT"):
                for i0, i1, cls_id in it["span_targets"][task]:
                    span_targets[task].append((b, i0, i1, cls_id))
        return {
            "word_ids": w_t,
            "char_ids": c_t,
            "tags": tags_t,
            "mask": mask_t,
            "span_targets": span_targets,
        }

    return _collate


class TransformerDataset(Dataset[dict[str, Any]]):
    def __init__(
        self,
        rows: list[RfqExample],
        fast_tokenizer: Any,
        *,
        max_subword_len: int = 160,
        max_word_len: int = 128,
    ) -> None:
        self.items: list[dict[str, Any]] = []
        for ex in rows:
            toks = unicode_pretokenize(ex.text)[:max_word_len]
            if not toks:
                continue
            enc = fast_tokenizer.encode([t.text for t in toks], is_pretokenized=True)
            first_idx, active = align_first_subwords(enc.word_ids, len(toks), max_word_len)
            if active == 0:
                continue
            tag_ids, span_targets = _extract_span_targets(ex, active)
            self.items.append(
                {
                    "input_ids": enc.ids,
                    "attention_mask": enc.attention_mask,
                    "first_subword_idx": first_idx,
                    "tags": tag_ids,
                    "span_targets": span_targets,
                }
            )

    def __len__(self) -> int:
        return len(self.items)

    def __getitem__(self, idx: int) -> dict[str, Any]:
        return self.items[idx]


def make_transformer_collate(pad_token_id: int) -> Any:
    def _collate(batch: list[dict[str, Any]]) -> dict[str, Any]:
        bsz = len(batch)
        max_s = max(len(it["input_ids"]) for it in batch)
        max_w = max(len(it["first_subword_idx"]) for it in batch)
        ids_t = torch.full((bsz, max_s), pad_token_id, dtype=torch.long)
        am_t = torch.zeros((bsz, max_s), dtype=torch.long)
        fsw_t = torch.zeros((bsz, max_w), dtype=torch.long)
        tags_t = torch.zeros((bsz, max_w), dtype=torch.long)
        mask_t = torch.zeros((bsz, max_w), dtype=torch.bool)
        span_targets: dict[str, list[tuple[int, int, int, int]]] = {
            "HEAD": [],
            "GRADE": [],
            "UNIT": [],
        }
        for b, it in enumerate(batch):
            sn = len(it["input_ids"])
            wn = len(it["first_subword_idx"])
            ids_t[b, :sn] = torch.tensor(it["input_ids"], dtype=torch.long)
            am_t[b, :sn] = torch.tensor(it["attention_mask"], dtype=torch.long)
            fsw_t[b, :wn] = torch.tensor(it["first_subword_idx"], dtype=torch.long)
            tags_t[b, :wn] = torch.tensor(it["tags"], dtype=torch.long)
            mask_t[b, :wn] = True
            for task in ("HEAD", "GRADE", "UNIT"):
                for i0, i1, cls_id in it["span_targets"][task]:
                    span_targets[task].append((b, i0, i1, cls_id))
        return {
            "input_ids": ids_t,
            "attention_mask": am_t,
            "first_subword_idx": fsw_t,
            "tags": tags_t,
            "mask": mask_t,
            "span_targets": span_targets,
        }

    return _collate


@torch.no_grad()
def evaluate_dev_f1(
    model: BiLstmCrfMultiTaskModel | TransformerMtlModel,
    loader: DataLoader[dict[str, Any]],
    device: torch.device,
    *,
    is_transformer: bool,
    use_fp16: bool,
) -> tuple[float, dict[str, float]]:
    model.eval()
    y_true: list[list[str]] = []
    y_pred: list[list[str]] = []
    head_correct = {t: 0 for t in ("HEAD", "GRADE", "UNIT")}
    head_total = {t: 0 for t in ("HEAD", "GRADE", "UNIT")}

    for batch in loader:
        mask = batch["mask"].to(device)
        tags = batch["tags"]
        with torch.amp.autocast("cuda", enabled=use_fp16 and device.type == "cuda"):
            if is_transformer:
                assert isinstance(model, TransformerMtlModel)
                emissions, hidden = model.encode(
                    batch["input_ids"].to(device),
                    batch["attention_mask"].to(device),
                    batch["first_subword_idx"].to(device),
                )
            else:
                assert isinstance(model, BiLstmCrfMultiTaskModel)
                emissions, hidden = model.encode(
                    batch["word_ids"].to(device),
                    batch["char_ids"].to(device),
                )
        paths = model.crf.decode(emissions, mask)
        lengths = mask.long().sum(dim=1).tolist()
        for b, ln in enumerate(lengths):
            y_true.append([ID2LABEL[int(t)] for t in tags[b, :ln].tolist()])
            y_pred.append([ID2LABEL[int(t)] for t in paths[b]])

        for task in ("HEAD", "GRADE", "UNIT"):
            items = batch["span_targets"][task]
            if not items:
                continue
            vecs = torch.stack(
                [hidden[b, i0 : i1 + 1].float().mean(dim=0) for b, i0, i1, _ in items]
            )
            logits = model.span_heads.forward_pooled(vecs, task)
            preds = logits.argmax(dim=-1).cpu().tolist()
            for pred_c, (_, _, _, gold_c) in zip(preds, items, strict=True):
                head_total[task] += 1
                if pred_c == gold_c:
                    head_correct[task] += 1

    f1 = float(seq_f1(y_true, y_pred, mode="strict", scheme=IOBES, zero_division=0))
    accs = {
        t: round(head_correct[t] / head_total[t], 4) if head_total[t] else 1.0
        for t in ("HEAD", "GRADE", "UNIT")
    }
    return f1, accs


def _linear_warmup_decay(step: int, warmup_steps: int, total_steps: int) -> float:
    if total_steps <= 0:
        return 1.0
    if step < warmup_steps:
        return float(step + 1) / float(max(1, warmup_steps))
    rem = max(0, total_steps - step)
    return max(0.05, float(rem) / float(max(1, total_steps - warmup_steps)))


def train_ner(
    config_path: Path,
    *,
    max_train: int | None = None,
    max_dev: int | None = None,
    epochs_override: int | None = None,
    output_dir_override: Path | None = None,
    seed_override: int | None = None,
    skip_export: bool = False,
) -> dict[str, Any]:
    cfg = yaml.safe_load(config_path.read_text(encoding="utf-8"))
    seed = int(seed_override if seed_override is not None else cfg.get("seed", 42))
    seed_everything(seed)

    model_name = str(cfg["model_name"])
    is_transformer = "backbone" in cfg
    train_path = REPO_ROOT / cfg["train_path"]
    dev_path = REPO_ROOT / cfg["dev_path"]
    out_dir = output_dir_override or (REPO_ROOT / cfg["output_dir"])
    out_dir.mkdir(parents=True, exist_ok=True)

    train_rows = [RfqExample.from_dict(r) for r in read_jsonl(train_path)]
    dev_rows = [RfqExample.from_dict(r) for r in read_jsonl(dev_path)]
    if max_train is not None:
        train_rows = train_rows[:max_train]
    if max_dev is not None:
        dev_rows = dev_rows[:max_dev]

    device = torch.device("cuda" if torch.cuda.is_available() else "cpu")
    t_cfg = cfg.get("train", {})
    arch_cfg = cfg.get("arch", {})
    epochs = int(epochs_override if epochs_override is not None else t_cfg.get("epochs", 10))
    batch_size = int(t_cfg.get("batch_size", 32))
    grad_accum = int(t_cfg.get("grad_accum", 1))
    patience = int(t_cfg.get("patience", 4))
    grad_clip = float(t_cfg.get("grad_clip", 5.0))
    label_smoothing = float(t_cfg.get("label_smoothing", 0.05))
    task_weights = (
        float(t_cfg.get("lambda_head", 0.5)),
        float(t_cfg.get("lambda_grade", 0.5)),
        float(t_cfg.get("lambda_unit", 0.25)),
    )
    use_fp16 = bool(t_cfg.get("fp16", False)) and device.type == "cuda"

    vocab: Vocab | None = None
    hf_tok = None
    max_seq_len = int(cfg.get("max_seq_len", 128))
    max_subword_len = int(cfg.get("max_subword_len", 160))
    max_word_len_t = int(cfg.get("max_word_len", 128 if is_transformer else 20))

    if is_transformer:
        from tokenizers import Tokenizer
        from transformers import AutoTokenizer

        backbone = str(cfg["backbone"])
        hf_tok = AutoTokenizer.from_pretrained(backbone, use_fast=True)
        tok_json_path = out_dir / "tokenizer.json"
        hf_tok.backend_tokenizer.save(str(tok_json_path))
        fast_tok = Tokenizer.from_file(str(tok_json_path))
        fast_tok.enable_truncation(max_length=max_subword_len)
        fast_tok.no_padding()
        pad_id = int(hf_tok.pad_token_id if hf_tok.pad_token_id is not None else 1)

        train_ds: Dataset[Any] = TransformerDataset(
            train_rows, fast_tok, max_subword_len=max_subword_len, max_word_len=max_word_len_t
        )
        dev_ds: Dataset[Any] = TransformerDataset(
            dev_rows, fast_tok, max_subword_len=max_subword_len, max_word_len=max_word_len_t
        )
        train_loader = DataLoader(
            train_ds,
            batch_sampler=BucketBatchSampler(
                [len(it["input_ids"]) for it in train_ds.items], batch_size, shuffle=True
            ),
            collate_fn=make_transformer_collate(pad_id),
        )
        dev_loader = DataLoader(
            dev_ds,
            batch_sampler=BucketBatchSampler(
                [len(it["input_ids"]) for it in dev_ds.items], max(batch_size, 32), shuffle=False
            ),
            collate_fn=make_transformer_collate(pad_id),
        )
        model: BiLstmCrfMultiTaskModel | TransformerMtlModel = TransformerMtlModel(
            backbone, arch_cfg
        ).to(device)
        if bool(t_cfg.get("freeze_embeddings", False)) and hasattr(
            model.encoder.backbone, "embeddings"
        ):
            for p in model.encoder.backbone.embeddings.parameters():
                p.requires_grad = False
        freeze_layers = int(t_cfg.get("freeze_bottom_layers", 0))
        if (
            freeze_layers > 0
            and hasattr(model.encoder.backbone, "encoder")
            and hasattr(model.encoder.backbone.encoder, "layer")
        ):
            for layer in model.encoder.backbone.encoder.layer[:freeze_layers]:
                for p in layer.parameters():
                    p.requires_grad = False
        if bool(t_cfg.get("gradient_checkpointing", False)):
            model.encoder.backbone.gradient_checkpointing_enable()

        lr_enc = float(t_cfg.get("lr_encoder", 3e-5))
        lr_head = float(t_cfg.get("lr_head", 1e-3))
        wd = float(t_cfg.get("weight_decay", 0.01))
        enc_params = [p for p in model.encoder.backbone.parameters() if p.requires_grad]
        optimizer = torch.optim.AdamW(
            [
                {"params": enc_params, "lr": lr_enc, "weight_decay": wd},
                {"params": model.encoder.emission.parameters(), "lr": lr_head, "weight_decay": wd},
                {"params": model.crf.parameters(), "lr": lr_head, "weight_decay": 0.0},
                {"params": model.span_heads.parameters(), "lr": lr_head, "weight_decay": wd},
            ]
        )
        steps_per_epoch = max(1, (len(train_loader) + grad_accum - 1) // grad_accum)
        total_steps = steps_per_epoch * epochs
        warmup_steps = int(total_steps * float(t_cfg.get("warmup_ratio", 0.1)))
        scheduler = torch.optim.lr_scheduler.LambdaLR(
            optimizer, lr_lambda=lambda s: _linear_warmup_decay(s, warmup_steps, total_steps)
        )
    else:
        vocab = Vocab.build(
            [r.text for r in train_rows],
            min_word_freq=int(cfg.get("min_word_freq", 2)),
            max_word_len=max_word_len_t,
        )
        vocab.save(out_dir / "vocab.json")
        train_ds = BiLstmDataset(train_rows, vocab, max_seq_len=max_seq_len)
        dev_ds = BiLstmDataset(dev_rows, vocab, max_seq_len=max_seq_len)
        train_loader = DataLoader(
            train_ds,
            batch_sampler=BucketBatchSampler(
                [len(it["word_ids"]) for it in train_ds.items], batch_size, shuffle=True
            ),
            collate_fn=make_bilstm_collate(
                vocab, word_dropout=float(cfg.get("word_dropout", 0.15))
            ),
        )
        dev_loader = DataLoader(
            dev_ds,
            batch_sampler=BucketBatchSampler(
                [len(it["word_ids"]) for it in dev_ds.items], max(batch_size, 128), shuffle=False
            ),
            collate_fn=make_bilstm_collate(vocab, word_dropout=0.0),
        )
        model = BiLstmCrfMultiTaskModel(len(vocab.word2id), len(vocab.char2id), arch_cfg).to(device)
        optimizer = torch.optim.AdamW(
            model.parameters(),
            lr=float(t_cfg.get("lr", 2.5e-3)),
            weight_decay=float(t_cfg.get("weight_decay", 1e-4)),
        )
        steps_per_epoch = max(1, (len(train_loader) + grad_accum - 1) // grad_accum)
        total_steps = steps_per_epoch * epochs
        scheduler = torch.optim.lr_scheduler.CosineAnnealingLR(
            optimizer, T_max=total_steps, eta_min=1e-4
        )

    scaler = torch.amp.GradScaler("cuda", enabled=use_fp16)
    best_f1 = -1.0
    best_epoch = 0
    bad_epochs = 0
    history: list[dict[str, Any]] = []
    ckpt_path = out_dir / "best_model.pt"

    total_params = sum(p.numel() for p in model.parameters())
    trainable_params = sum(p.numel() for p in model.parameters() if p.requires_grad)
    print(
        f"[train_ner] {model_name} on {device} | fp16={use_fp16} | "
        f"train={len(train_ds)} dev={len(dev_ds)} | epochs={epochs} | "
        f"params={total_params:,} (trainable={trainable_params:,})",
        flush=True,
    )
    t_start = time.perf_counter()

    for epoch in range(1, epochs + 1):
        model.train()
        ep_t0 = time.perf_counter()
        loss_sum = 0.0
        n_batches = 0
        optimizer.zero_grad(set_to_none=True)

        for step_idx, batch in enumerate(train_loader, start=1):
            tags = batch["tags"].to(device)
            mask = batch["mask"].to(device)
            with torch.amp.autocast("cuda", enabled=use_fp16):
                if is_transformer:
                    assert isinstance(model, TransformerMtlModel)
                    loss = model(
                        batch["input_ids"].to(device),
                        batch["attention_mask"].to(device),
                        batch["first_subword_idx"].to(device),
                        tags,
                        mask,
                        batch["span_targets"],
                        label_smoothing=label_smoothing,
                        task_weights=task_weights,
                    )
                else:
                    assert isinstance(model, BiLstmCrfMultiTaskModel)
                    loss = model(
                        batch["word_ids"].to(device),
                        batch["char_ids"].to(device),
                        tags,
                        mask,
                        batch["span_targets"],
                        label_smoothing=label_smoothing,
                        task_weights=task_weights,
                    )
                scaled_loss = loss / grad_accum

            scaler.scale(scaled_loss).backward()
            loss_sum += float(loss.detach().item())
            n_batches += 1

            if step_idx % grad_accum == 0 or step_idx == len(train_loader):
                scaler.unscale_(optimizer)
                torch.nn.utils.clip_grad_norm_(model.parameters(), grad_clip)
                scaler.step(optimizer)
                scaler.update()
                optimizer.zero_grad(set_to_none=True)
                scheduler.step()

        dev_f1, head_accs = evaluate_dev_f1(
            model, dev_loader, device, is_transformer=is_transformer, use_fp16=use_fp16
        )
        ep_sec = round(time.perf_counter() - ep_t0, 2)
        avg_loss = round(loss_sum / max(n_batches, 1), 4)
        rec = {
            "epoch": epoch,
            "train_loss": avg_loss,
            "dev_strict_span_f1": round(dev_f1, 4),
            "dev_head_acc": head_accs,
            "seconds": ep_sec,
        }
        history.append(rec)
        marker = ""
        if dev_f1 > best_f1:
            best_f1 = dev_f1
            best_epoch = epoch
            bad_epochs = 0
            torch.save(
                {
                    "model_state": model.state_dict(),
                    "config": cfg,
                    "is_transformer": is_transformer,
                    "seed": seed,
                    "best_epoch": best_epoch,
                    "best_dev_strict_span_f1": round(best_f1, 4),
                    "vocab_size": len(vocab.word2id) if vocab else None,
                    "char_vocab_size": len(vocab.char2id) if vocab else None,
                },
                ckpt_path,
            )
            marker = " *best*"
        else:
            bad_epochs += 1

        print(
            f"  epoch {epoch:02d}/{epochs} | loss={avg_loss:.4f} | "
            f"dev_f1={dev_f1:.4f} | heads={head_accs} | {ep_sec:.1f}s{marker}",
            flush=True,
        )
        if bad_epochs >= patience:
            print(f"  early stopping at epoch {epoch} (patience={patience})", flush=True)
            break

    total_sec = round(time.perf_counter() - t_start, 2)
    (out_dir / "training_history.json").write_text(
        json.dumps(history, indent=2) + "\n", encoding="utf-8"
    )

    manifest: dict[str, Any] = {
        "schema_version": SCHEMA_VERSION,
        "model_name": model_name,
        "model_family": "transformer_mtl" if is_transformer else "bilstm_crf",
        "backbone": cfg.get("backbone") if is_transformer else "scratch_char_cnn_bilstm_crf",
        "pretrained": is_transformer,
        "seed": seed,
        "git_commit": _git_short(),
        "trained_at_utc": datetime.now(UTC).isoformat(),
        "device": str(device),
        "gpu_name": torch.cuda.get_device_name(0) if device.type == "cuda" else None,
        "train_examples": len(train_ds),
        "dev_examples": len(dev_ds),
        "train_dataset_sha256": _sha256(train_path),
        "best_epoch": best_epoch,
        "best_dev_strict_span_f1": round(best_f1, 4),
        "total_params": total_params,
        "trainable_params": trainable_params,
        "train_seconds": total_sec,
        "max_seq_len": max_seq_len,
        "max_subword_len": max_subword_len,
        "max_word_len": max_word_len_t,
        "files": {},
    }
    (out_dir / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")

    if not skip_export:
        from ml.training.export_onnx import export_bundle

        export_info = export_bundle(out_dir, dev_rows=dev_rows[:120], quantize_int8=True)
        manifest["export"] = export_info

    return manifest


def main() -> int:
    parser = argparse.ArgumentParser(description="Train M2 (BiLSTM-CRF) or M3 (CamemBERT-MTL).")
    parser.add_argument("--config", type=Path, required=True)
    parser.add_argument("--max-train", type=int, default=None)
    parser.add_argument("--max-dev", type=int, default=None)
    parser.add_argument("--epochs", type=int, default=None)
    parser.add_argument("--output-dir", type=Path, default=None)
    parser.add_argument("--seed", type=int, default=None)
    parser.add_argument("--skip-export", action="store_true")
    args = parser.parse_args()

    res = train_ner(
        args.config.resolve(),
        max_train=args.max_train,
        max_dev=args.max_dev,
        epochs_override=args.epochs,
        output_dir_override=args.output_dir.resolve() if args.output_dir else None,
        seed_override=args.seed,
        skip_export=args.skip_export,
    )
    print(json.dumps(res, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
