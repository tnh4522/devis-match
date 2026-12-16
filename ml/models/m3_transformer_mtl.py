"""M3: Fine-Tuned French Transformer (`camembert-base`) + CRF + Span Multi-Task Heads.

Operates on *pre-tokenized* `unicode_pretokenize` word sequences via first-subword
gathering (`torch.gather`), guaranteeing 100.0% character-offset alignment on
compound strings like `M6x20`, `250pcs`, and `316L` without relying on fragile
SentencePiece offset heuristics.
"""

from __future__ import annotations

from typing import Any

import torch
import torch.nn as nn
from transformers import AutoConfig, AutoModel

from ml.models.crf_layer import make_torch_crf_class
from ml.models.m2_bilstm_crf import SpanMultiTaskHeads
from ml.schema import BIOES_LABELS

LinearChainCRF = make_torch_crf_class()


class TransformerWordEncoder(nn.Module):
    """ONNX-exportable Transformer encoder gathering first-subword hidden states per word."""

    def __init__(
        self,
        backbone_name: str,
        *,
        dropout: float = 0.2,
        num_tags: int = len(BIOES_LABELS),
        from_scratch_config: AutoConfig | None = None,
    ) -> None:
        super().__init__()
        if from_scratch_config is not None:
            self.backbone = AutoModel.from_config(from_scratch_config)
        else:
            self.backbone = AutoModel.from_pretrained(backbone_name)
        self.out_dim = int(self.backbone.config.hidden_size)
        self.drop = nn.Dropout(dropout)
        self.emission = nn.Linear(self.out_dim, num_tags)

    def forward(
        self,
        input_ids: torch.Tensor,
        attention_mask: torch.Tensor,
        first_subword_idx: torch.Tensor,
    ) -> tuple[torch.Tensor, torch.Tensor]:
        """Return word-level `(emissions: [B, W, C], hidden: [B, W, D])`.

        Args:
            input_ids: `(B, S)` subword token IDs.
            attention_mask: `(B, S)` 1 for real subwords, 0 for padding.
            first_subword_idx: `(B, W)` subword index (`0..S-1`) for each word's
                first subword (padded word slots point safely to index `0`).
        """
        out = self.backbone(input_ids=input_ids, attention_mask=attention_mask)
        seq_hidden = out.last_hidden_state  # (B, S, D)
        gather_idx = first_subword_idx.unsqueeze(-1).expand(-1, -1, seq_hidden.size(-1))
        word_hidden = torch.gather(seq_hidden, dim=1, index=gather_idx)  # (B, W, D)
        emissions = self.emission(self.drop(word_hidden))
        return emissions, word_hidden


class TransformerMtlModel(nn.Module):
    """Full trainable `M3` model wrapping `TransformerWordEncoder`, CRF, and span heads."""

    def __init__(
        self,
        backbone_name: str,
        arch_cfg: dict[str, Any],
        *,
        from_scratch_config: AutoConfig | None = None,
    ) -> None:
        super().__init__()
        dropout = float(arch_cfg.get("dropout", 0.2))
        self.encoder = TransformerWordEncoder(
            backbone_name, dropout=dropout, from_scratch_config=from_scratch_config
        )
        self.crf = LinearChainCRF(len(BIOES_LABELS), constrain_bioes=True)
        self.span_heads = SpanMultiTaskHeads(self.encoder.out_dim, dropout=dropout)

    def encode(
        self,
        input_ids: torch.Tensor,
        attention_mask: torch.Tensor,
        first_subword_idx: torch.Tensor,
    ) -> tuple[torch.Tensor, torch.Tensor]:
        return self.encoder(input_ids, attention_mask, first_subword_idx)

    def forward(
        self,
        input_ids: torch.Tensor,
        attention_mask: torch.Tensor,
        first_subword_idx: torch.Tensor,
        tags: torch.Tensor,
        mask: torch.Tensor,
        span_targets: dict[str, list[tuple[int, int, int, int]]],
        *,
        label_smoothing: float = 0.05,
        task_weights: tuple[float, float, float] = (0.5, 0.5, 0.25),
    ) -> torch.Tensor:
        emissions, word_hidden = self.encoder(input_ids, attention_mask, first_subword_idx)
        crf_loss = self.crf(emissions, tags, mask)
        span_loss = self.span_heads.compute_loss(
            word_hidden, span_targets, label_smoothing=label_smoothing, weights=task_weights
        )
        return crf_loss + span_loss
