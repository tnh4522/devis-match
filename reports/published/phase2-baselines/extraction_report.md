# DevisMatch AI v2.0 — Extraction Evaluation Report (`phase2-baselines`)

- **Generated (UTC):** `2026-12-16T11:41:12.743941+00:00`
- **Git commit:** `47602ce` (dirty: `True`)
- **External LLM API calls:** `0` (`$0.00`)
- **Splits evaluated:** `dev_synth`, `legacy_v1_dev`, `legacy_v1_challenge`

---

## Split: `dev_synth` (`n = 2000`)

| Model | Strict Span F1 | Relaxed F1 | Slot Macro-F1 | Slot Micro-F1 | Line Exact | Null Halluc. | Inox Halluc. | Neg. Safety | Wrong Drafts | Draft Recall | ECE | p95 (ms) | Size (MB) |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| **M0 Regex (v1.0)** | 0.7180 | 0.7291 | 0.6673 | 0.7852 | 0.1895 | 1.78% | 15.79% | 53.16% | **12** | 17.45% | 0.0384 | 0.45 | 0.0 |
| **M1 CRF** | 0.9972 | 0.9983 | 0.9852 | 0.9979 | 0.9825 | 0.06% | 0.00% | 98.73% | **0** | 99.69% | 0.0034 | 6.20 | 0.5 |

### Paired Bootstrap 95% CI vs `M0 Regex` (`n = 1000`)

| Model | Slot Micro-F1 Delta | 95% CI | Line Exact Delta | 95% CI |
|---|---:|---|---:|---|
| M1 CRF | +0.2128 | `[+0.2054, +0.2209]` | +0.7930 | `[+0.7750, +0.8105]` |

### Per-Field Canonical Slot F1

| Slot | M0 Regex (v1.0) | M1 CRF |
|---|---:|---:|
| `client_ref` | 0.8052 | 0.8720 |
| `head` | 0.6887 | 0.9989 |
| `thread_mm` | 0.9992 | 1.0000 |
| `length_mm` | 0.9229 | 1.0000 |
| `grade` | 0.8404 | 0.9997 |
| `requested` | 0.6052 | 0.9995 |
| `boxes_requested` | 0.3066 | 1.0000 |
| `units_per_box` | 0.1891 | 0.9973 |
| `unit` | 0.6481 | 0.9995 |

### Slice Breakdown (Canonical Slot Micro-F1)

| Slice | Count | M0 Regex (v1.0) | M1 CRF |
|---|---:|---:|---:|
| `ambiguous_missing` | 283 | 0.7823 | 1.0000 |
| `clean` | 381 | 0.8475 | 0.9961 |
| `distractor_numbers` | 448 | 0.7871 | 0.9989 |
| `negation_and_conflict` | 195 | 0.7091 | 0.9996 |
| `reordered_prose` | 189 | 0.8367 | 0.9986 |
| `synonyms_norms` | 913 | 0.6956 | 0.9980 |
| `typos_ocr` | 647 | 0.7806 | 0.9985 |

![dev_synth_slice_f1.png](assets/dev_synth_slice_f1.png)

![dev_synth_per_field_heatmap.png](assets/dev_synth_per_field_heatmap.png)

![dev_synth_confusion_matrices.png](assets/dev_synth_confusion_matrices.png)

![dev_synth_reliability.png](assets/dev_synth_reliability.png)

![dev_synth_risk_coverage.png](assets/dev_synth_risk_coverage.png)

![dev_synth_latency_pareto.png](assets/dev_synth_latency_pareto.png)

---

## Split: `legacy_v1_dev` (`n = 40`)

| Model | Strict Span F1 | Relaxed F1 | Slot Macro-F1 | Slot Micro-F1 | Line Exact | Null Halluc. | Inox Halluc. | Neg. Safety | Wrong Drafts | Draft Recall | ECE | p95 (ms) | Size (MB) |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| **M0 Regex (v1.0)** | 1.0000 | 1.0000 | 1.0000 | 1.0000 | 1.0000 | 0.00% | 0.00% | 100.00% | **0** | 100.00% | 0.0000 | 0.38 | 0.0 |
| **M1 CRF** | 0.9904 | 0.9952 | 0.9972 | 0.9952 | 0.9500 | 0.00% | 0.00% | 100.00% | **0** | 100.00% | 0.0090 | 7.05 | 0.5 |

### Paired Bootstrap 95% CI vs `M0 Regex` (`n = 1000`)

| Model | Slot Micro-F1 Delta | 95% CI | Line Exact Delta | 95% CI |
|---|---:|---|---:|---|
| M1 CRF | -0.0048 | `[-0.0122, +0.0000]` | -0.0500 | `[-0.1250, +0.0000]` |

### Per-Field Canonical Slot F1

| Slot | M0 Regex (v1.0) | M1 CRF |
|---|---:|---:|
| `client_ref` | 1.0000 | 1.0000 |
| `head` | 1.0000 | 1.0000 |
| `thread_mm` | 1.0000 | 1.0000 |
| `length_mm` | 1.0000 | 1.0000 |
| `grade` | 1.0000 | 1.0000 |
| `requested` | 1.0000 | 1.0000 |
| `boxes_requested` | 1.0000 | 1.0000 |
| `units_per_box` | 1.0000 | 1.0000 |
| `unit` | 1.0000 | 0.9744 |

### Slice Breakdown (Canonical Slot Micro-F1)

| Slice | Count | M0 Regex (v1.0) | M1 CRF |
|---|---:|---:|---:|
| `ambiguous_missing` | 3 | 1.0000 | 1.0000 |
| `clean` | 37 | 1.0000 | 0.9949 |

![legacy_v1_dev_slice_f1.png](assets/legacy_v1_dev_slice_f1.png)

![legacy_v1_dev_per_field_heatmap.png](assets/legacy_v1_dev_per_field_heatmap.png)

![legacy_v1_dev_confusion_matrices.png](assets/legacy_v1_dev_confusion_matrices.png)

![legacy_v1_dev_reliability.png](assets/legacy_v1_dev_reliability.png)

![legacy_v1_dev_risk_coverage.png](assets/legacy_v1_dev_risk_coverage.png)

![legacy_v1_dev_latency_pareto.png](assets/legacy_v1_dev_latency_pareto.png)

---

## Split: `legacy_v1_challenge` (`n = 12`)

| Model | Strict Span F1 | Relaxed F1 | Slot Macro-F1 | Slot Micro-F1 | Line Exact | Null Halluc. | Inox Halluc. | Neg. Safety | Wrong Drafts | Draft Recall | ECE | p95 (ms) | Size (MB) |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| **M0 Regex (v1.0)** | 0.9624 | 0.9624 | 0.9778 | 0.9771 | 0.7500 | 0.00% | 0.00% | 100.00% | **0** | 25.00% | 0.0000 | 0.21 | 0.0 |
| **M1 CRF** | 1.0000 | 1.0000 | 1.0000 | 1.0000 | 1.0000 | 0.00% | 0.00% | 100.00% | **0** | 100.00% | 0.0035 | 4.15 | 0.5 |

### Paired Bootstrap 95% CI vs `M0 Regex` (`n = 1000`)

| Model | Slot Micro-F1 Delta | 95% CI | Line Exact Delta | 95% CI |
|---|---:|---|---:|---|
| M1 CRF | +0.0229 | `[+0.0000, +0.0476]` | +0.2500 | `[+0.0000, +0.5000]` |

### Per-Field Canonical Slot F1

| Slot | M0 Regex (v1.0) | M1 CRF |
|---|---:|---:|
| `client_ref` | 1.0000 | 1.0000 |
| `head` | 0.8000 | 1.0000 |
| `thread_mm` | 1.0000 | 1.0000 |
| `length_mm` | 1.0000 | 1.0000 |
| `grade` | 1.0000 | 1.0000 |
| `requested` | 1.0000 | 1.0000 |
| `boxes_requested` | 1.0000 | 1.0000 |
| `units_per_box` | 1.0000 | 1.0000 |
| `unit` | 1.0000 | 1.0000 |

### Slice Breakdown (Canonical Slot Micro-F1)

| Slice | Count | M0 Regex (v1.0) | M1 CRF |
|---|---:|---:|---:|
| `clean` | 7 | 1.0000 | 1.0000 |
| `distractor_numbers` | 1 | 1.0000 | 1.0000 |
| `negation_and_conflict` | 1 | 1.0000 | 1.0000 |
| `reordered_prose` | 1 | 0.9091 | 1.0000 |
| `synonyms_norms` | 2 | 0.9091 | 1.0000 |
| `typos_ocr` | 1 | 0.9091 | 1.0000 |

![legacy_v1_challenge_slice_f1.png](assets/legacy_v1_challenge_slice_f1.png)

![legacy_v1_challenge_per_field_heatmap.png](assets/legacy_v1_challenge_per_field_heatmap.png)

![legacy_v1_challenge_confusion_matrices.png](assets/legacy_v1_challenge_confusion_matrices.png)

![legacy_v1_challenge_reliability.png](assets/legacy_v1_challenge_reliability.png)

![legacy_v1_challenge_risk_coverage.png](assets/legacy_v1_challenge_risk_coverage.png)

![legacy_v1_challenge_latency_pareto.png](assets/legacy_v1_challenge_latency_pareto.png)

---

## Stage 1: Email Line Intent Classification

| Split | Model | Macro-F1 | ITEM Precision | ITEM Recall | ITEM F1 | p95 ms/email |
|---|---|---:|---:|---:|---:|---:|
| `dev_synth` | `intent_naive` | 0.1797 | 0.3691 | 1.0000 | 0.5391 | 0.00 |
| `dev_synth` | `intent_tfidf_lr` | 0.9461 | 1.0000 | 0.9986 | 0.9993 | 5.46 |
