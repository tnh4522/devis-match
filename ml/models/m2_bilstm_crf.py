"""M2: Custom PyTorch `Char-CNN + BiLSTM-CRF` + Span-Pooling Multi-Task Heads.

Built and trained 100% from scratch (ZERO pretrained weights):
- Multi-kernel 1D Char-CNN (`k = 2, 3, 4`) + max-over-time pooling for typo & OOV resilience.
- Learned lowercase/accent-preserved word embeddings with stochastic UNK word-dropout.
- 2-layer Bidirectional LSTM producing contextual word hidden states `H: (B, W, 2*hidden_dim)`.
- Custom log-space `LinearChainCRF` with hard BIOES transition constraints (45 tags).
- Span-level mean-pooling linear heads for `head_norm` (4), `grade_norm` (3), `unit_norm` (3).
"""

from __future__ import annotations

import json
import unicodedata
from collections import Counter
from pathlib import Path
from typing import Any

import numpy as np
import torch
import torch.nn as nn
import torch.nn.functional as F

from ml.models.crf_layer import make_torch_crf_class
from ml.schema import (
    BIOES_LABELS,
    GRADE_CLASSES,
    HEAD_CLASSES,
    UNIT_CLASSES,
    unicode_pretokenize,
)

LinearChainCRF = make_torch_crf_class()

PAD_TOKEN = "<PAD>"
UNK_TOKEN = "<UNK>"
PAD_CHAR = "<CPAD>"
UNK_CHAR = "<CUNK>"


def _norm_word(text: str) -> str:
    nfkd = unicodedata.normalize("NFKD", text)
    return "".join(ch for ch in nfkd if not unicodedata.combining(ch)).lower()


class Vocab:
    """Deterministic word + character vocabulary with JSON serialization."""

    def __init__(self, word2id: dict[str, int], char2id: dict[str, int], max_word_len: int = 20):
        self.word2id = word2id
        self.char2id = char2id
        self.max_word_len = max_word_len
        self.pad_word_id = word2id[PAD_TOKEN]
        self.unk_word_id = word2id[UNK_TOKEN]
        self.pad_char_id = char2id[PAD_CHAR]
        self.unk_char_id = char2id[UNK_CHAR]

    @classmethod
    def build(
        cls,
        texts: list[str],
        *,
        min_word_freq: int = 2,
        min_char_freq: int = 2,
        max_word_len: int = 20,
    ) -> Vocab:
        w_cnt: Counter[str] = Counter()
        c_cnt: Counter[str] = Counter()
        for txt in texts:
            for tok in unicode_pretokenize(txt):
                w_cnt[_norm_word(tok.text)] += 1
                for ch in tok.text:
                    c_cnt[ch] += 1

        word2id = {PAD_TOKEN: 0, UNK_TOKEN: 1}
        for w, freq in sorted(w_cnt.items()):
            if freq >= min_word_freq and w not in word2id:
                word2id[w] = len(word2id)

        char2id = {PAD_CHAR: 0, UNK_CHAR: 1}
        for ch, freq in sorted(c_cnt.items()):
            if freq >= min_char_freq and ch not in char2id:
                char2id[ch] = len(char2id)

        return cls(word2id, char2id, max_word_len=max_word_len)

    def encode_tokens(
        self, token_texts: list[str], *, max_seq_len: int = 128
    ) -> tuple[list[int], list[list[int]]]:
        trimmed = token_texts[:max_seq_len]
        w_ids: list[int] = []
        c_ids: list[list[int]] = []
        for raw in trimmed:
            w_ids.append(self.word2id.get(_norm_word(raw), self.unk_word_id))
            chars = [self.char2id.get(ch, self.unk_char_id) for ch in raw[: self.max_word_len]]
            if len(chars) < self.max_word_len:
                chars.extend([self.pad_char_id] * (self.max_word_len - len(chars)))
            c_ids.append(chars)
        return w_ids, c_ids

    def save(self, path: Path) -> None:
        payload = {
            "max_word_len": self.max_word_len,
            "word2id": self.word2id,
            "char2id": self.char2id,
        }
        path.write_text(json.dumps(payload, ensure_ascii=False) + "\n", encoding="utf-8")

    @classmethod
    def load(cls, path: Path) -> Vocab:
        raw = json.loads(path.read_text(encoding="utf-8"))
        return cls(raw["word2id"], raw["char2id"], max_word_len=int(raw["max_word_len"]))


class SpanMultiTaskHeads(nn.Module):
    """Shared linear span-classification heads for `HEAD`, `GRADE`, and `UNIT`."""

    def __init__(self, hidden_dim: int, dropout: float = 0.2) -> None:
        super().__init__()
        self.drop = nn.Dropout(dropout)
        self.head_clf = nn.Linear(hidden_dim, len(HEAD_CLASSES))
        self.grade_clf = nn.Linear(hidden_dim, len(GRADE_CLASSES))
        self.unit_clf = nn.Linear(hidden_dim, len(UNIT_CLASSES))

    def forward_pooled(self, pooled: torch.Tensor, task: str) -> torch.Tensor:
        x = self.drop(pooled)
        if task == "HEAD":
            return self.head_clf(x)
        if task == "GRADE":
            return self.grade_clf(x)
        if task == "UNIT":
            return self.unit_clf(x)
        raise ValueError(f"Unknown span task: {task!r}")

    def compute_loss(
        self,
        hidden: torch.Tensor,
        span_targets: dict[str, list[tuple[int, int, int, int]]],
        *,
        label_smoothing: float = 0.05,
        weights: tuple[float, float, float] = (0.5, 0.5, 0.25),
    ) -> torch.Tensor:
        """Pool contextual word vectors over gold spans `(b, i0, i1, cls_id)`."""
        device = hidden.device
        total = torch.zeros((), device=device, dtype=torch.float32)
        for task, w in zip(("HEAD", "GRADE", "UNIT"), weights, strict=True):
            items = span_targets.get(task)
            if not items or w <= 0:
                continue
            vecs = []
            labels = []
            for b_idx, i0, i1, cls_id in items:
                vecs.append(hidden[b_idx, i0 : i1 + 1].float().mean(dim=0))
                labels.append(cls_id)
            pooled = torch.stack(vecs, dim=0)
            y = torch.tensor(labels, dtype=torch.long, device=device)
            logits = self.forward_pooled(pooled, task)
            total = total + w * F.cross_entropy(logits, y, label_smoothing=label_smoothing)
        return total

    def export_numpy(self) -> dict[str, np.ndarray]:
        with torch.no_grad():
            return {
                "head_w": self.head_clf.weight.cpu().numpy().astype(np.float32),
                "head_b": self.head_clf.bias.cpu().numpy().astype(np.float32),
                "grade_w": self.grade_clf.weight.cpu().numpy().astype(np.float32),
                "grade_b": self.grade_clf.bias.cpu().numpy().astype(np.float32),
                "unit_w": self.unit_clf.weight.cpu().numpy().astype(np.float32),
                "unit_b": self.unit_clf.bias.cpu().numpy().astype(np.float32),
            }


class CharCNN(nn.Module):
    """Multi-kernel 1D CNN over character embeddings with global max pooling."""

    def __init__(
        self,
        num_chars: int,
        char_emb_dim: int = 48,
        num_filters: int = 48,
        kernel_sizes: tuple[int, ...] = (2, 3, 4),
    ) -> None:
        super().__init__()
        self.emb = nn.Embedding(num_chars, char_emb_dim, padding_idx=0)
        self.convs = nn.ModuleList(
            [
                nn.Conv1d(
                    in_channels=char_emb_dim,
                    out_channels=num_filters,
                    kernel_size=k,
                    padding=k // 2,
                )
                for k in kernel_sizes
            ]
        )
        self.out_dim = num_filters * len(kernel_sizes)

    def forward(self, char_ids: torch.Tensor) -> torch.Tensor:
        # char_ids: (B, W, L)
        bsz, seq_len, word_len = char_ids.shape
        x = self.emb(char_ids.view(bsz * seq_len, word_len))  # (B*W, L, E_c)
        x = x.transpose(1, 2)  # (B*W, E_c, L)
        pooled = [torch.amax(F.relu(conv(x)), dim=2) for conv in self.convs]
        return torch.cat(pooled, dim=1).view(bsz, seq_len, self.out_dim)


class BiLstmCrfEncoder(nn.Module):
    """ONNX-exportable encoder body returning `(emissions, hidden)` over `(word_ids, char_ids)`."""

    def __init__(
        self,
        vocab_size: int,
        char_vocab_size: int,
        *,
        word_emb_dim: int = 128,
        char_emb_dim: int = 48,
        char_filters: int = 48,
        char_kernels: tuple[int, ...] = (2, 3, 4),
        hidden_dim: int = 256,
        num_layers: int = 2,
        dropout: float = 0.35,
        num_tags: int = len(BIOES_LABELS),
    ) -> None:
        super().__init__()
        self.word_emb = nn.Embedding(vocab_size, word_emb_dim, padding_idx=0)
        self.char_cnn = CharCNN(char_vocab_size, char_emb_dim, char_filters, char_kernels)
        in_dim = word_emb_dim + self.char_cnn.out_dim
        self.in_drop = nn.Dropout(dropout)
        self.lstm = nn.LSTM(
            input_size=in_dim,
            hidden_size=hidden_dim,
            num_layers=num_layers,
            batch_first=True,
            bidirectional=True,
            dropout=dropout if num_layers > 1 else 0.0,
        )
        self.out_dim = hidden_dim * 2
        self.out_drop = nn.Dropout(dropout)
        self.emission = nn.Linear(self.out_dim, num_tags)

    def forward(
        self, word_ids: torch.Tensor, char_ids: torch.Tensor
    ) -> tuple[torch.Tensor, torch.Tensor]:
        w_vec = self.word_emb(word_ids)
        c_vec = self.char_cnn(char_ids)
        x = self.in_drop(torch.cat([w_vec, c_vec], dim=-1))
        hidden, _ = self.lstm(x)
        hidden_d = self.out_drop(hidden)
        emissions = self.emission(hidden_d)
        return emissions, hidden


class BiLstmCrfMultiTaskModel(nn.Module):
    """Full trainable `M2` model wrapping `BiLstmCrfEncoder`, `LinearChainCRF`, and span heads."""

    def __init__(self, vocab_size: int, char_vocab_size: int, arch_cfg: dict[str, Any]) -> None:
        super().__init__()
        self.encoder = BiLstmCrfEncoder(
            vocab_size=vocab_size,
            char_vocab_size=char_vocab_size,
            word_emb_dim=int(arch_cfg.get("word_emb_dim", 128)),
            char_emb_dim=int(arch_cfg.get("char_emb_dim", 48)),
            char_filters=int(arch_cfg.get("char_filters", 48)),
            char_kernels=tuple(int(k) for k in arch_cfg.get("char_kernels", [2, 3, 4])),
            hidden_dim=int(arch_cfg.get("hidden_dim", 256)),
            num_layers=int(arch_cfg.get("num_layers", 2)),
            dropout=float(arch_cfg.get("dropout", 0.35)),
        )
        self.crf = LinearChainCRF(len(BIOES_LABELS), constrain_bioes=True)
        self.span_heads = SpanMultiTaskHeads(
            self.encoder.out_dim, dropout=float(arch_cfg.get("dropout", 0.35))
        )

    def encode(
        self, word_ids: torch.Tensor, char_ids: torch.Tensor
    ) -> tuple[torch.Tensor, torch.Tensor]:
        return self.encoder(word_ids, char_ids)

    def forward(
        self,
        word_ids: torch.Tensor,
        char_ids: torch.Tensor,
        tags: torch.Tensor,
        mask: torch.Tensor,
        span_targets: dict[str, list[tuple[int, int, int, int]]],
        *,
        label_smoothing: float = 0.05,
        task_weights: tuple[float, float, float] = (0.5, 0.5, 0.25),
    ) -> torch.Tensor:
        emissions, hidden = self.encoder(word_ids, char_ids)
        crf_loss = self.crf(emissions, tags, mask)
        span_loss = self.span_heads.compute_loss(
            hidden, span_targets, label_smoothing=label_smoothing, weights=task_weights
        )
        return crf_loss + span_loss
