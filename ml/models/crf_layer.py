"""Custom log-space Linear-Chain CRF (PyTorch) and NumPy Forward-Backward decoder.

Exporting encoder + emission logits to ONNX and keeping CRF decoding in pure
NumPy (`crf_transitions.npy`) avoids custom ONNX operators *and* gives exact
marginal probabilities `P(y_t = k | x)` via Forward-Backward for calibration.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

import numpy as np

from ml.schema import build_bioes_transition_constraints

if TYPE_CHECKING:
    import torch

NEG_INF = -1e4


def _logsumexp_np(arr: np.ndarray, axis: int = -1) -> np.ndarray:
    max_v = np.max(arr, axis=axis, keepdims=True)
    # Guard against all -inf slices.
    safe_max = np.where(np.isfinite(max_v), max_v, 0.0)
    out = safe_max + np.log(np.sum(np.exp(arr - safe_max), axis=axis, keepdims=True))
    return np.squeeze(out, axis=axis)


def crf_viterbi_and_marginals_np(
    emissions: np.ndarray,
    transitions: np.ndarray,
    start_transitions: np.ndarray,
    end_transitions: np.ndarray,
    *,
    temperature: float = 1.0,
) -> tuple[list[int], np.ndarray]:
    """Decode one sequence `(T, C)` in pure NumPy.

    Returns:
        `best_path`: length-`T` integer tag indices via Viterbi.
        `marginals`: `(T, C)` exact posterior marginals `P(y_t = c | x)` via
            Forward-Backward after optional temperature scaling on emissions/transitions.
    """
    t_len, num_tags = emissions.shape
    if t_len == 0:
        return [], np.zeros((0, num_tags), dtype=np.float64)

    inv_t = 1.0 / max(float(temperature), 1e-4)
    em = emissions.astype(np.float64) * inv_t
    tr = np.where(transitions <= NEG_INF * 0.5, -1e9, transitions.astype(np.float64) * inv_t)
    st = np.where(
        start_transitions <= NEG_INF * 0.5, -1e9, start_transitions.astype(np.float64) * inv_t
    )
    en = np.where(
        end_transitions <= NEG_INF * 0.5, -1e9, end_transitions.astype(np.float64) * inv_t
    )

    # --- Viterbi ---
    score = st + em[0]  # (C,)
    backpointers: list[np.ndarray] = []
    for t in range(1, t_len):
        # next_score[i, j] = score[i] + tr[i, j] + em[t, j]
        cand = score[:, None] + tr
        best_prev = np.argmax(cand, axis=0)
        score = cand[best_prev, np.arange(num_tags)] + em[t]
        backpointers.append(best_prev)
    score = score + en
    last_tag = int(np.argmax(score))
    best_path = [last_tag]
    for bp in reversed(backpointers):
        last_tag = int(bp[last_tag])
        best_path.append(last_tag)
    best_path.reverse()

    # --- Forward (alpha) ---
    alpha = np.empty((t_len, num_tags), dtype=np.float64)
    alpha[0] = st + em[0]
    for t in range(1, t_len):
        alpha[t] = _logsumexp_np(alpha[t - 1, :, None] + tr, axis=0) + em[t]
    log_z = float(_logsumexp_np(alpha[-1] + en, axis=0))

    # --- Backward (beta) ---
    beta = np.empty((t_len, num_tags), dtype=np.float64)
    beta[-1] = en
    for t in range(t_len - 2, -1, -1):
        beta[t] = _logsumexp_np(tr + em[t + 1, None, :] + beta[t + 1, None, :], axis=1)

    log_marg = alpha + beta - log_z
    marginals = np.exp(np.clip(log_marg, -40.0, 0.0))
    # Normalize rows defensively to sum to 1.0.
    row_sums = marginals.sum(axis=1, keepdims=True)
    marginals = np.where(row_sums > 0, marginals / row_sums, 1.0 / num_tags)
    return best_path, marginals


def make_torch_crf_class():  # type: ignore[no-untyped-def]
    """Lazy factory returning the `LinearChainCRF(nn.Module)` class (keeps file torch-optional)."""
    import torch
    import torch.nn as nn

    class LinearChainCRF(nn.Module):
        """Log-space Linear-Chain CRF with optional hard BIOES transition constraints."""

        def __init__(self, num_tags: int, *, constrain_bioes: bool = True) -> None:
            super().__init__()
            self.num_tags = num_tags
            self.start_transitions = nn.Parameter(torch.empty(num_tags))
            self.end_transitions = nn.Parameter(torch.empty(num_tags))
            self.transitions = nn.Parameter(torch.empty(num_tags, num_tags))
            nn.init.uniform_(self.start_transitions, -0.1, 0.1)
            nn.init.uniform_(self.end_transitions, -0.1, 0.1)
            nn.init.uniform_(self.transitions, -0.1, 0.1)

            if constrain_bioes:
                a_start, a_end, a_trans = build_bioes_transition_constraints()
                self.register_buffer("start_mask", torch.tensor(a_start, dtype=torch.bool))
                self.register_buffer("end_mask", torch.tensor(a_end, dtype=torch.bool))
                self.register_buffer("trans_mask", torch.tensor(a_trans, dtype=torch.bool))
            else:
                self.register_buffer("start_mask", torch.ones(num_tags, dtype=torch.bool))
                self.register_buffer("end_mask", torch.ones(num_tags, dtype=torch.bool))
                self.register_buffer("trans_mask", torch.ones(num_tags, num_tags, dtype=torch.bool))

        def effective_params(self) -> tuple[torch.Tensor, torch.Tensor, torch.Tensor]:
            # Mask illegal BIOES transitions to NEG_INF in float32 for FP16-safe stability.
            st = self.start_transitions.float().masked_fill(~self.start_mask, NEG_INF)
            en = self.end_transitions.float().masked_fill(~self.end_mask, NEG_INF)
            tr = self.transitions.float().masked_fill(~self.trans_mask, NEG_INF)
            return tr, st, en

        def forward(
            self,
            emissions: torch.Tensor,
            tags: torch.Tensor,
            mask: torch.Tensor,
        ) -> torch.Tensor:
            """Return mean negative log-likelihood over the batch.

            Args:
                emissions: `(B, T, C)` float tensor.
                tags: `(B, T)` long tensor (valid at positions where `mask == True`).
                mask: `(B, T)` bool tensor (`mask[:, 0]` must be True for every active row).
            """
            em = emissions.float()
            tr, st, en = self.effective_params()
            bsz, seq_len, _ = em.shape

            # --- Partition function log Z(x) ---
            alpha = st.unsqueeze(0) + em[:, 0]  # (B, C)
            tr_exp = tr.unsqueeze(0)
            for t in range(1, seq_len):
                # logsumexp_i(alpha_i + T_{i,j} + e_j) == logsumexp_i(alpha_i + T_{i,j}) + e_j
                next_alpha = torch.logsumexp(alpha.unsqueeze(2) + tr_exp, dim=1) + em[:, t]
                m_t = mask[:, t].unsqueeze(1)
                alpha = torch.where(m_t, next_alpha, alpha)
            log_z = torch.logsumexp(alpha + en.unsqueeze(0), dim=1)  # (B,)

            # --- Gold sequence score s(x, y) ---
            batch_idx = torch.arange(bsz, device=em.device)
            gold = st[tags[:, 0]] + em[batch_idx, 0, tags[:, 0]]
            for t in range(1, seq_len):
                step = tr[tags[:, t - 1], tags[:, t]] + em[batch_idx, t, tags[:, t]]
                gold = gold + step * mask[:, t].float()
            last_idx = mask.long().sum(dim=1) - 1
            last_tags = tags[batch_idx, last_idx]
            gold = gold + en[last_tags]

            nll = log_z - gold
            # Normalize by total valid tokens for consistent gradient scale across batch lengths.
            return nll.sum() / mask.float().sum().clamp_min(1.0)

        @torch.no_grad()
        def decode(self, emissions: torch.Tensor, mask: torch.Tensor) -> list[list[int]]:
            em = emissions.float()
            tr, st, en = self.effective_params()
            bsz, seq_len, num_tags = em.shape

            score = st.unsqueeze(0) + em[:, 0]  # (B, C)
            backpointers: list[torch.Tensor] = []
            for t in range(1, seq_len):
                cand = score.unsqueeze(2) + tr.unsqueeze(0)  # (B, C_prev, C_next)
                best_val, best_prev = cand.max(dim=1)
                next_score = best_val + em[:, t]
                m_t = mask[:, t].unsqueeze(1)
                score = torch.where(m_t, next_score, score)
                backpointers.append(best_prev)

            lengths = mask.long().sum(dim=1).tolist()
            score = score + en.unsqueeze(0)
            last_tags = score.argmax(dim=1).tolist()

            paths: list[list[int]] = []
            for b in range(bsz):
                t_len = int(lengths[b])
                best = int(last_tags[b])
                path = [best]
                for t in range(seq_len - 2, -1, -1):
                    if t < t_len - 1:
                        best = int(backpointers[t][b, best].item())
                        path.append(best)
                path.reverse()
                paths.append(path)
            return paths

        def export_numpy(self) -> dict[str, np.ndarray]:
            with torch.no_grad():
                tr, st, en = self.effective_params()
                return {
                    "transitions": tr.cpu().numpy().astype(np.float32),
                    "start_transitions": st.cpu().numpy().astype(np.float32),
                    "end_transitions": en.cpu().numpy().astype(np.float32),
                }

    return LinearChainCRF
