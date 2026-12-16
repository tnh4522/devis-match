# DevisMatch AI v2.0 — Extraction Evaluation Report (`v2.0.0-final`)

- **Generated (UTC):** `2026-12-16T14:56:08.062187+00:00`
- **Git commit:** `0f9ea2f` (dirty: `False`)
- **External LLM API calls:** `0` (`$0.00`)
- **Splits evaluated:** `dev_synth`, `test_synth_ood`, `gold_test_manual`, `legacy_v1_dev`, `legacy_v1_challenge`, `legacy_v1_test`

---

## Split: `dev_synth` (`n = 2000`)

| Model | Strict Span F1 | Relaxed F1 | Slot Macro-F1 | Slot Micro-F1 | Line Exact | Null Halluc. | Inox Halluc. | Neg. Safety | Wrong Drafts | Draft Recall | ECE | p95 (ms) | Size (MB) |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| **M0 Regex (v1.0)** | 0.7180 | 0.7291 | 0.6673 | 0.7852 | 0.1895 | 1.78% | 15.79% | 53.16% | **12** | 17.45% | 0.0384 | 0.29 | 0.0 |
| **M1 CRF** | 0.9972 | 0.9983 | 0.9852 | 0.9979 | 0.9825 | 0.06% | 0.00% | 98.73% | **0** | 99.69% | 0.0034 | 3.84 | 0.5 |
| **M2 BiLSTM-CRF (scratch)** | 0.9885 | 0.9911 | 0.9795 | 0.9969 | 0.9815 | 0.18% | 0.00% | 100.00% | **0** | 100.00% | 0.0127 | 11.63 | 2.7 |
| **M3 CamemBERT-MTL** | 0.9954 | 0.9978 | 0.9861 | 0.9971 | 0.9825 | 0.38% | 1.32% | 100.00% | **1** | 99.21% | 0.0169 | 44.71 | 146.6 |
| **M4 CamemBERT Calibrated** | 0.9954 | 0.9978 | 0.9844 | 0.9950 | 0.9570 | 0.23% | 0.00% | 100.00% | **0** | 96.70% | 0.0013 | 44.59 | 146.6 |

### Paired Bootstrap 95% CI vs `M0 Regex` (`n = 1000`)

| Model | Slot Micro-F1 Delta | 95% CI | Line Exact Delta | 95% CI |
|---|---:|---|---:|---|
| M1 CRF | +0.2128 | `[+0.2054, +0.2209]` | +0.7930 | `[+0.7750, +0.8105]` |
| M2 BiLSTM-CRF (scratch) | +0.2117 | `[+0.2043, +0.2197]` | +0.7920 | `[+0.7740, +0.8090]` |
| M3 CamemBERT-MTL | +0.2119 | `[+0.2047, +0.2200]` | +0.7930 | `[+0.7750, +0.8105]` |
| M4 CamemBERT Calibrated | +0.2098 | `[+0.2025, +0.2176]` | +0.7675 | `[+0.7495, +0.7860]` |

### Per-Field Canonical Slot F1

| Slot | M0 Regex (v1.0) | M1 CRF | M2 BiLSTM-CRF (scratch) | M3 CamemBERT-MTL | M4 CamemBERT Calibrated |
|---|---:|---:|---:|---:|---:|
| `client_ref` | 0.8052 | 0.8720 | 0.8194 | 0.8875 | 0.8867 |
| `head` | 0.6887 | 0.9989 | 0.9989 | 0.9956 | 0.9970 |
| `thread_mm` | 0.9992 | 1.0000 | 1.0000 | 1.0000 | 1.0000 |
| `length_mm` | 0.9229 | 1.0000 | 1.0000 | 1.0000 | 1.0000 |
| `grade` | 0.8404 | 0.9997 | 0.9997 | 0.9988 | 0.9825 |
| `requested` | 0.6052 | 0.9995 | 0.9995 | 0.9987 | 0.9989 |
| `boxes_requested` | 0.3066 | 1.0000 | 1.0000 | 0.9959 | 0.9959 |
| `units_per_box` | 0.1891 | 0.9973 | 1.0000 | 1.0000 | 1.0000 |
| `unit` | 0.6481 | 0.9995 | 0.9978 | 0.9986 | 0.9986 |

### Slice Breakdown (Canonical Slot Micro-F1)

| Slice | Count | M0 Regex (v1.0) | M1 CRF | M2 BiLSTM-CRF (scratch) | M3 CamemBERT-MTL | M4 CamemBERT Calibrated |
|---|---:|---:|---:|---:|---:|---:|
| `ambiguous_missing` | 283 | 0.7823 | 1.0000 | 1.0000 | 0.9986 | 0.9958 |
| `clean` | 381 | 0.8475 | 0.9961 | 0.9939 | 0.9973 | 0.9970 |
| `distractor_numbers` | 448 | 0.7871 | 0.9989 | 0.9983 | 0.9960 | 0.9935 |
| `negation_and_conflict` | 195 | 0.7091 | 0.9996 | 1.0000 | 0.9991 | 0.9969 |
| `reordered_prose` | 189 | 0.8367 | 0.9986 | 0.9986 | 0.9977 | 0.9950 |
| `synonyms_norms` | 913 | 0.6956 | 0.9980 | 0.9969 | 0.9965 | 0.9925 |
| `typos_ocr` | 647 | 0.7806 | 0.9985 | 0.9980 | 0.9973 | 0.9948 |

![dev_synth_slice_f1.png](assets/dev_synth_slice_f1.png)

![dev_synth_per_field_heatmap.png](assets/dev_synth_per_field_heatmap.png)

![dev_synth_confusion_matrices.png](assets/dev_synth_confusion_matrices.png)

![dev_synth_reliability.png](assets/dev_synth_reliability.png)

![dev_synth_risk_coverage.png](assets/dev_synth_risk_coverage.png)

![dev_synth_latency_pareto.png](assets/dev_synth_latency_pareto.png)

---

## Split: `test_synth_ood` (`n = 2500`)

| Model | Strict Span F1 | Relaxed F1 | Slot Macro-F1 | Slot Micro-F1 | Line Exact | Null Halluc. | Inox Halluc. | Neg. Safety | Wrong Drafts | Draft Recall | ECE | p95 (ms) | Size (MB) |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| **M0 Regex (v1.0)** | 0.7042 | 0.7129 | 0.6181 | 0.7727 | 0.1680 | 2.19% | 30.86% | 42.64% | **19** | 16.61% | 0.0445 | 0.32 | 0.0 |
| **M1 CRF** | 0.9609 | 0.9697 | 0.9216 | 0.9788 | 0.8572 | 0.71% | 0.00% | 100.00% | **1** | 92.48% | 0.0089 | 3.67 | 0.5 |
| **M2 BiLSTM-CRF (scratch)** | 0.9658 | 0.9760 | 0.9215 | 0.9747 | 0.8908 | 2.34% | 0.00% | 100.00% | **3** | 93.36% | 0.0132 | 12.50 | 2.7 |
| **M3 CamemBERT-MTL** | 0.9680 | 0.9745 | 0.9347 | 0.9726 | 0.8796 | 2.37% | 0.62% | 99.22% | **6** | 92.83% | 0.0178 | 47.70 | 146.6 |
| **M4 CamemBERT Calibrated** | 0.9680 | 0.9745 | 0.9348 | 0.9696 | 0.8196 | 1.62% | 0.00% | 99.22% | **3** | 85.49% | 0.0121 | 47.48 | 146.6 |

### Paired Bootstrap 95% CI vs `M0 Regex` (`n = 1000`)

| Model | Slot Micro-F1 Delta | 95% CI | Line Exact Delta | 95% CI |
|---|---:|---|---:|---|
| M1 CRF | +0.2061 | `[+0.1992, +0.2134]` | +0.6892 | `[+0.6728, +0.7076]` |
| M2 BiLSTM-CRF (scratch) | +0.2020 | `[+0.1947, +0.2096]` | +0.7228 | `[+0.7064, +0.7408]` |
| M3 CamemBERT-MTL | +0.1999 | `[+0.1926, +0.2073]` | +0.7116 | `[+0.6948, +0.7300]` |
| M4 CamemBERT Calibrated | +0.1969 | `[+0.1900, +0.2043]` | +0.6516 | `[+0.6336, +0.6704]` |

### Per-Field Canonical Slot F1

| Slot | M0 Regex (v1.0) | M1 CRF | M2 BiLSTM-CRF (scratch) | M3 CamemBERT-MTL | M4 CamemBERT Calibrated |
|---|---:|---:|---:|---:|---:|
| `client_ref` | 0.3831 | 0.3957 | 0.4174 | 0.5698 | 0.5936 |
| `head` | 0.6467 | 0.9701 | 0.9714 | 0.9457 | 0.9531 |
| `thread_mm` | 0.9969 | 0.9989 | 0.9976 | 0.9936 | 0.9961 |
| `length_mm` | 0.9228 | 0.9727 | 0.9955 | 0.9828 | 0.9841 |
| `grade` | 0.8070 | 0.9824 | 0.9814 | 0.9722 | 0.9298 |
| `requested` | 0.6238 | 0.9940 | 0.9723 | 0.9875 | 0.9885 |
| `boxes_requested` | 0.3245 | 0.9968 | 0.9587 | 0.9701 | 0.9747 |
| `units_per_box` | 0.1919 | 0.9859 | 1.0000 | 0.9939 | 0.9959 |
| `unit` | 0.6659 | 0.9983 | 0.9994 | 0.9970 | 0.9974 |

### Slice Breakdown (Canonical Slot Micro-F1)

| Slice | Count | M0 Regex (v1.0) | M1 CRF | M2 BiLSTM-CRF (scratch) | M3 CamemBERT-MTL | M4 CamemBERT Calibrated |
|---|---:|---:|---:|---:|---:|---:|
| `ambiguous_missing` | 324 | 0.7825 | 0.9854 | 0.9798 | 0.9747 | 0.9743 |
| `clean` | 312 | 0.8726 | 1.0000 | 1.0000 | 1.0000 | 1.0000 |
| `distractor_numbers` | 501 | 0.7771 | 0.9749 | 0.9699 | 0.9642 | 0.9610 |
| `negation_and_conflict` | 286 | 0.7010 | 0.9876 | 0.9840 | 0.9804 | 0.9746 |
| `reordered_prose` | 260 | 0.8358 | 0.9884 | 0.9881 | 0.9841 | 0.9773 |
| `synonyms_norms` | 1188 | 0.6856 | 0.9651 | 0.9554 | 0.9515 | 0.9433 |
| `typos_ocr` | 1157 | 0.7508 | 0.9763 | 0.9722 | 0.9691 | 0.9657 |
| `unseen_oov_refs_dims` | 1151 | 0.7178 | 0.9520 | 0.9427 | 0.9403 | 0.9343 |

![test_synth_ood_slice_f1.png](assets/test_synth_ood_slice_f1.png)

![test_synth_ood_per_field_heatmap.png](assets/test_synth_ood_per_field_heatmap.png)

![test_synth_ood_confusion_matrices.png](assets/test_synth_ood_confusion_matrices.png)

![test_synth_ood_reliability.png](assets/test_synth_ood_reliability.png)

![test_synth_ood_risk_coverage.png](assets/test_synth_ood_risk_coverage.png)

![test_synth_ood_latency_pareto.png](assets/test_synth_ood_latency_pareto.png)

---

## Split: `gold_test_manual` (`n = 200`)

| Model | Strict Span F1 | Relaxed F1 | Slot Macro-F1 | Slot Micro-F1 | Line Exact | Null Halluc. | Inox Halluc. | Neg. Safety | Wrong Drafts | Draft Recall | ECE | p95 (ms) | Size (MB) |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| **M0 Regex (v1.0)** | 0.8547 | 0.8566 | 0.8483 | 0.8855 | 0.4450 | 1.06% | 23.53% | 66.67% | **4** | 29.90% | 0.0172 | 0.21 | 0.0 |
| **M1 CRF** | 0.9785 | 0.9912 | 0.9907 | 0.9925 | 0.9450 | 0.45% | 0.00% | 100.00% | **0** | 93.81% | 0.0095 | 3.44 | 0.5 |
| **M2 BiLSTM-CRF (scratch)** | 0.9803 | 0.9903 | 0.9878 | 0.9934 | 0.9650 | 0.60% | 0.00% | 100.00% | **0** | 92.78% | 0.0169 | 8.43 | 2.7 |
| **M3 CamemBERT-MTL** | 0.9761 | 0.9887 | 0.9869 | 0.9921 | 0.9550 | 0.60% | 0.00% | 95.24% | **2** | 91.75% | 0.0191 | 36.36 | 146.6 |
| **M4 CamemBERT Calibrated** | 0.9761 | 0.9887 | 0.9863 | 0.9894 | 0.9200 | 0.45% | 0.00% | 95.24% | **1** | 86.60% | 0.0033 | 30.17 | 146.6 |

### Paired Bootstrap 95% CI vs `M0 Regex` (`n = 1000`)

| Model | Slot Micro-F1 Delta | 95% CI | Line Exact Delta | 95% CI |
|---|---:|---|---:|---|
| M1 CRF | +0.1070 | `[+0.0867, +0.1302]` | +0.5000 | `[+0.4250, +0.5750]` |
| M2 BiLSTM-CRF (scratch) | +0.1079 | `[+0.0878, +0.1310]` | +0.5200 | `[+0.4500, +0.5950]` |
| M3 CamemBERT-MTL | +0.1066 | `[+0.0861, +0.1291]` | +0.5100 | `[+0.4400, +0.5800]` |
| M4 CamemBERT Calibrated | +0.1039 | `[+0.0838, +0.1258]` | +0.4750 | `[+0.4100, +0.5500]` |

### Per-Field Canonical Slot F1

| Slot | M0 Regex (v1.0) | M1 CRF | M2 BiLSTM-CRF (scratch) | M3 CamemBERT-MTL | M4 CamemBERT Calibrated |
|---|---:|---:|---:|---:|---:|
| `client_ref` | 0.9787 | 0.9600 | 0.9231 | 0.9231 | 0.9412 |
| `head` | 0.6506 | 0.9760 | 0.9849 | 0.9790 | 0.9819 |
| `thread_mm` | 1.0000 | 1.0000 | 1.0000 | 1.0000 | 1.0000 |
| `length_mm` | 0.9884 | 0.9943 | 1.0000 | 0.9971 | 0.9971 |
| `grade` | 0.8129 | 0.9968 | 0.9936 | 0.9936 | 0.9673 |
| `requested` | 0.9096 | 0.9945 | 0.9889 | 0.9945 | 0.9945 |
| `boxes_requested` | 0.7059 | 1.0000 | 1.0000 | 1.0000 | 1.0000 |
| `units_per_box` | 0.6842 | 1.0000 | 1.0000 | 1.0000 | 1.0000 |
| `unit` | 0.9041 | 0.9949 | 1.0000 | 0.9949 | 0.9949 |

### Slice Breakdown (Canonical Slot Micro-F1)

| Slice | Count | M0 Regex (v1.0) | M1 CRF | M2 BiLSTM-CRF (scratch) | M3 CamemBERT-MTL | M4 CamemBERT Calibrated |
|---|---:|---:|---:|---:|---:|---:|
| `ambiguous_missing` | 37 | 0.9405 | 0.9973 | 1.0000 | 1.0000 | 0.9973 |
| `clean` | 20 | 1.0000 | 0.9956 | 1.0000 | 1.0000 | 1.0000 |
| `distractor_numbers` | 20 | 0.9143 | 0.9911 | 0.9956 | 0.9867 | 0.9867 |
| `negation_and_conflict` | 36 | 0.8615 | 0.9953 | 0.9976 | 0.9976 | 1.0000 |
| `reordered_prose` | 23 | 0.8136 | 0.9814 | 0.9926 | 1.0000 | 0.9963 |
| `synonyms_norms` | 44 | 0.7606 | 0.9798 | 0.9761 | 0.9744 | 0.9685 |
| `typos_ocr` | 30 | 0.7843 | 0.9973 | 1.0000 | 1.0000 | 0.9973 |
| `unseen_oov_refs_dims` | 34 | 0.9387 | 0.9913 | 0.9913 | 0.9913 | 0.9883 |

![gold_test_manual_slice_f1.png](assets/gold_test_manual_slice_f1.png)

![gold_test_manual_per_field_heatmap.png](assets/gold_test_manual_per_field_heatmap.png)

![gold_test_manual_confusion_matrices.png](assets/gold_test_manual_confusion_matrices.png)

![gold_test_manual_reliability.png](assets/gold_test_manual_reliability.png)

![gold_test_manual_risk_coverage.png](assets/gold_test_manual_risk_coverage.png)

![gold_test_manual_latency_pareto.png](assets/gold_test_manual_latency_pareto.png)

---

## Split: `legacy_v1_dev` (`n = 40`)

| Model | Strict Span F1 | Relaxed F1 | Slot Macro-F1 | Slot Micro-F1 | Line Exact | Null Halluc. | Inox Halluc. | Neg. Safety | Wrong Drafts | Draft Recall | ECE | p95 (ms) | Size (MB) |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| **M0 Regex (v1.0)** | 1.0000 | 1.0000 | 1.0000 | 1.0000 | 1.0000 | 0.00% | 0.00% | 100.00% | **0** | 100.00% | 0.0000 | 0.18 | 0.0 |
| **M1 CRF** | 0.9904 | 0.9952 | 0.9972 | 0.9952 | 0.9500 | 0.00% | 0.00% | 100.00% | **0** | 100.00% | 0.0090 | 2.81 | 0.5 |
| **M2 BiLSTM-CRF (scratch)** | 0.9904 | 0.9952 | 0.9972 | 0.9952 | 0.9500 | 0.00% | 0.00% | 100.00% | **0** | 100.00% | 0.0155 | 6.78 | 2.7 |
| **M3 CamemBERT-MTL** | 0.9856 | 0.9952 | 0.9972 | 0.9952 | 0.9500 | 0.00% | 0.00% | 100.00% | **0** | 100.00% | 0.0194 | 27.89 | 146.6 |
| **M4 CamemBERT Calibrated** | 0.9856 | 0.9952 | 0.9972 | 0.9952 | 0.9500 | 0.00% | 0.00% | 100.00% | **0** | 100.00% | 0.0047 | 24.12 | 146.6 |

### Paired Bootstrap 95% CI vs `M0 Regex` (`n = 1000`)

| Model | Slot Micro-F1 Delta | 95% CI | Line Exact Delta | 95% CI |
|---|---:|---|---:|---|
| M1 CRF | -0.0048 | `[-0.0122, +0.0000]` | -0.0500 | `[-0.1250, +0.0000]` |
| M2 BiLSTM-CRF (scratch) | -0.0048 | `[-0.0122, +0.0000]` | -0.0500 | `[-0.1250, +0.0000]` |
| M3 CamemBERT-MTL | -0.0048 | `[-0.0122, +0.0000]` | -0.0500 | `[-0.1250, +0.0000]` |
| M4 CamemBERT Calibrated | -0.0048 | `[-0.0122, +0.0000]` | -0.0500 | `[-0.1250, +0.0000]` |

### Per-Field Canonical Slot F1

| Slot | M0 Regex (v1.0) | M1 CRF | M2 BiLSTM-CRF (scratch) | M3 CamemBERT-MTL | M4 CamemBERT Calibrated |
|---|---:|---:|---:|---:|---:|
| `client_ref` | 1.0000 | 1.0000 | 1.0000 | 1.0000 | 1.0000 |
| `head` | 1.0000 | 1.0000 | 1.0000 | 1.0000 | 1.0000 |
| `thread_mm` | 1.0000 | 1.0000 | 1.0000 | 1.0000 | 1.0000 |
| `length_mm` | 1.0000 | 1.0000 | 1.0000 | 1.0000 | 1.0000 |
| `grade` | 1.0000 | 1.0000 | 1.0000 | 1.0000 | 1.0000 |
| `requested` | 1.0000 | 1.0000 | 1.0000 | 1.0000 | 1.0000 |
| `boxes_requested` | 1.0000 | 1.0000 | 1.0000 | 1.0000 | 1.0000 |
| `units_per_box` | 1.0000 | 1.0000 | 1.0000 | 1.0000 | 1.0000 |
| `unit` | 1.0000 | 0.9744 | 0.9744 | 0.9744 | 0.9744 |

### Slice Breakdown (Canonical Slot Micro-F1)

| Slice | Count | M0 Regex (v1.0) | M1 CRF | M2 BiLSTM-CRF (scratch) | M3 CamemBERT-MTL | M4 CamemBERT Calibrated |
|---|---:|---:|---:|---:|---:|---:|
| `ambiguous_missing` | 3 | 1.0000 | 1.0000 | 1.0000 | 1.0000 | 1.0000 |
| `clean` | 37 | 1.0000 | 0.9949 | 0.9949 | 0.9949 | 0.9949 |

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
| **M0 Regex (v1.0)** | 0.9624 | 0.9624 | 0.9778 | 0.9771 | 0.7500 | 0.00% | 0.00% | 100.00% | **0** | 25.00% | 0.0000 | 0.20 | 0.0 |
| **M1 CRF** | 1.0000 | 1.0000 | 1.0000 | 1.0000 | 1.0000 | 0.00% | 0.00% | 100.00% | **0** | 100.00% | 0.0035 | 3.06 | 0.5 |
| **M2 BiLSTM-CRF (scratch)** | 1.0000 | 1.0000 | 1.0000 | 1.0000 | 1.0000 | 0.00% | 0.00% | 100.00% | **0** | 100.00% | 0.0164 | 6.50 | 2.7 |
| **M3 CamemBERT-MTL** | 1.0000 | 1.0000 | 1.0000 | 1.0000 | 1.0000 | 0.00% | 0.00% | 100.00% | **0** | 100.00% | 0.0180 | 24.17 | 146.6 |
| **M4 CamemBERT Calibrated** | 1.0000 | 1.0000 | 1.0000 | 1.0000 | 1.0000 | 0.00% | 0.00% | 100.00% | **0** | 100.00% | 0.0016 | 24.49 | 146.6 |

### Paired Bootstrap 95% CI vs `M0 Regex` (`n = 1000`)

| Model | Slot Micro-F1 Delta | 95% CI | Line Exact Delta | 95% CI |
|---|---:|---|---:|---|
| M1 CRF | +0.0229 | `[+0.0000, +0.0476]` | +0.2500 | `[+0.0000, +0.5000]` |
| M2 BiLSTM-CRF (scratch) | +0.0229 | `[+0.0000, +0.0476]` | +0.2500 | `[+0.0000, +0.5000]` |
| M3 CamemBERT-MTL | +0.0229 | `[+0.0000, +0.0476]` | +0.2500 | `[+0.0000, +0.5000]` |
| M4 CamemBERT Calibrated | +0.0229 | `[+0.0000, +0.0476]` | +0.2500 | `[+0.0000, +0.5000]` |

### Per-Field Canonical Slot F1

| Slot | M0 Regex (v1.0) | M1 CRF | M2 BiLSTM-CRF (scratch) | M3 CamemBERT-MTL | M4 CamemBERT Calibrated |
|---|---:|---:|---:|---:|---:|
| `client_ref` | 1.0000 | 1.0000 | 1.0000 | 1.0000 | 1.0000 |
| `head` | 0.8000 | 1.0000 | 1.0000 | 1.0000 | 1.0000 |
| `thread_mm` | 1.0000 | 1.0000 | 1.0000 | 1.0000 | 1.0000 |
| `length_mm` | 1.0000 | 1.0000 | 1.0000 | 1.0000 | 1.0000 |
| `grade` | 1.0000 | 1.0000 | 1.0000 | 1.0000 | 1.0000 |
| `requested` | 1.0000 | 1.0000 | 1.0000 | 1.0000 | 1.0000 |
| `boxes_requested` | 1.0000 | 1.0000 | 1.0000 | 1.0000 | 1.0000 |
| `units_per_box` | 1.0000 | 1.0000 | 1.0000 | 1.0000 | 1.0000 |
| `unit` | 1.0000 | 1.0000 | 1.0000 | 1.0000 | 1.0000 |

### Slice Breakdown (Canonical Slot Micro-F1)

| Slice | Count | M0 Regex (v1.0) | M1 CRF | M2 BiLSTM-CRF (scratch) | M3 CamemBERT-MTL | M4 CamemBERT Calibrated |
|---|---:|---:|---:|---:|---:|---:|
| `clean` | 7 | 1.0000 | 1.0000 | 1.0000 | 1.0000 | 1.0000 |
| `distractor_numbers` | 1 | 1.0000 | 1.0000 | 1.0000 | 1.0000 | 1.0000 |
| `negation_and_conflict` | 1 | 1.0000 | 1.0000 | 1.0000 | 1.0000 | 1.0000 |
| `reordered_prose` | 1 | 0.9091 | 1.0000 | 1.0000 | 1.0000 | 1.0000 |
| `synonyms_norms` | 2 | 0.9091 | 1.0000 | 1.0000 | 1.0000 | 1.0000 |
| `typos_ocr` | 1 | 0.9091 | 1.0000 | 1.0000 | 1.0000 | 1.0000 |

![legacy_v1_challenge_slice_f1.png](assets/legacy_v1_challenge_slice_f1.png)

![legacy_v1_challenge_per_field_heatmap.png](assets/legacy_v1_challenge_per_field_heatmap.png)

![legacy_v1_challenge_confusion_matrices.png](assets/legacy_v1_challenge_confusion_matrices.png)

![legacy_v1_challenge_reliability.png](assets/legacy_v1_challenge_reliability.png)

![legacy_v1_challenge_risk_coverage.png](assets/legacy_v1_challenge_risk_coverage.png)

![legacy_v1_challenge_latency_pareto.png](assets/legacy_v1_challenge_latency_pareto.png)

---

## Split: `legacy_v1_test` (`n = 20`)

| Model | Strict Span F1 | Relaxed F1 | Slot Macro-F1 | Slot Micro-F1 | Line Exact | Null Halluc. | Inox Halluc. | Neg. Safety | Wrong Drafts | Draft Recall | ECE | p95 (ms) | Size (MB) |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| **M0 Regex (v1.0)** | 1.0000 | 1.0000 | 1.0000 | 1.0000 | 1.0000 | 0.00% | 0.00% | 100.00% | **0** | 100.00% | 0.0000 | 0.18 | 0.0 |
| **M1 CRF** | 0.9892 | 0.9892 | 0.9923 | 0.9894 | 0.9000 | 1.16% | 0.00% | 100.00% | **0** | 100.00% | 0.0172 | 2.69 | 0.5 |
| **M2 BiLSTM-CRF (scratch)** | 0.9892 | 0.9892 | 0.9923 | 0.9894 | 0.9000 | 1.16% | 0.00% | 100.00% | **0** | 100.00% | 0.0273 | 6.22 | 2.7 |
| **M3 CamemBERT-MTL** | 0.9787 | 0.9894 | 0.9889 | 0.9787 | 0.9000 | 0.00% | 0.00% | 100.00% | **0** | 100.00% | 0.0108 | 31.93 | 146.6 |
| **M4 CamemBERT Calibrated** | 0.9787 | 0.9894 | 0.9889 | 0.9787 | 0.9000 | 0.00% | 0.00% | 100.00% | **0** | 100.00% | 0.0207 | 31.38 | 146.6 |

### Paired Bootstrap 95% CI vs `M0 Regex` (`n = 1000`)

| Model | Slot Micro-F1 Delta | 95% CI | Line Exact Delta | 95% CI |
|---|---:|---|---:|---|
| M1 CRF | -0.0106 | `[-0.0267, +0.0000]` | -0.1000 | `[-0.2500, +0.0000]` |
| M2 BiLSTM-CRF (scratch) | -0.0106 | `[-0.0267, +0.0000]` | -0.1000 | `[-0.2500, +0.0000]` |
| M3 CamemBERT-MTL | -0.0213 | `[-0.0575, +0.0000]` | -0.1000 | `[-0.2500, +0.0000]` |
| M4 CamemBERT Calibrated | -0.0213 | `[-0.0575, +0.0000]` | -0.1000 | `[-0.2500, +0.0000]` |

### Per-Field Canonical Slot F1

| Slot | M0 Regex (v1.0) | M1 CRF | M2 BiLSTM-CRF (scratch) | M3 CamemBERT-MTL | M4 CamemBERT Calibrated |
|---|---:|---:|---:|---:|---:|
| `client_ref` | 1.0000 | 1.0000 | 1.0000 | 1.0000 | 1.0000 |
| `head` | 1.0000 | 0.9565 | 0.9565 | 1.0000 | 1.0000 |
| `thread_mm` | 1.0000 | 1.0000 | 1.0000 | 1.0000 | 1.0000 |
| `length_mm` | 1.0000 | 1.0000 | 1.0000 | 1.0000 | 1.0000 |
| `grade` | 1.0000 | 1.0000 | 1.0000 | 1.0000 | 1.0000 |
| `requested` | 1.0000 | 1.0000 | 1.0000 | 1.0000 | 1.0000 |
| `boxes_requested` | 1.0000 | 1.0000 | 1.0000 | 1.0000 | 1.0000 |
| `units_per_box` | 1.0000 | 1.0000 | 1.0000 | 1.0000 | 1.0000 |
| `unit` | 1.0000 | 0.9744 | 0.9744 | 0.9000 | 0.9000 |

### Slice Breakdown (Canonical Slot Micro-F1)

| Slice | Count | M0 Regex (v1.0) | M1 CRF | M2 BiLSTM-CRF (scratch) | M3 CamemBERT-MTL | M4 CamemBERT Calibrated |
|---|---:|---:|---:|---:|---:|---:|
| `ambiguous_missing` | 1 | 1.0000 | 1.0000 | 1.0000 | 1.0000 | 1.0000 |
| `clean` | 19 | 1.0000 | 0.9888 | 0.9888 | 0.9775 | 0.9775 |

![legacy_v1_test_slice_f1.png](assets/legacy_v1_test_slice_f1.png)

![legacy_v1_test_per_field_heatmap.png](assets/legacy_v1_test_per_field_heatmap.png)

![legacy_v1_test_confusion_matrices.png](assets/legacy_v1_test_confusion_matrices.png)

![legacy_v1_test_reliability.png](assets/legacy_v1_test_reliability.png)

![legacy_v1_test_risk_coverage.png](assets/legacy_v1_test_risk_coverage.png)

![legacy_v1_test_latency_pareto.png](assets/legacy_v1_test_latency_pareto.png)

---

## Stage 1: Email Line Intent Classification

| Split | Model | Macro-F1 | ITEM Precision | ITEM Recall | ITEM F1 | p95 ms/email |
|---|---|---:|---:|---:|---:|---:|
| `dev_synth` | `intent_naive` | 0.1797 | 0.3691 | 1.0000 | 0.5391 | 0.00 |
| `dev_synth` | `intent_tfidf_lr` | 0.9461 | 1.0000 | 0.9986 | 0.9993 | 3.31 |
| `test_synth_ood` | `intent_naive` | 0.1715 | 0.3463 | 1.0000 | 0.5144 | 0.00 |
| `test_synth_ood` | `intent_tfidf_lr` | 0.9479 | 1.0000 | 0.9965 | 0.9983 | 3.30 |
| `gold_test_manual` | `intent_naive` | 0.1716 | 0.3467 | 1.0000 | 0.5149 | 0.00 |
| `gold_test_manual` | `intent_tfidf_lr` | 0.9548 | 0.9794 | 1.0000 | 0.9896 | 2.21 |
