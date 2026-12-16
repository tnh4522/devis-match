# ADR-001: Replace External Gemini API with Self-Hosted, Calibrated AI Models

- **Status:** Accepted
- **Date:** 2026-12-16
- **Branch / Release:** `v2-pure-ai` (supersedes optional Gemini assist in `v1.0.0-archive`)

## Context

In DevisMatch v1.0, the extraction layer was deterministic regex + dictionary rules (`backend/app/extraction/rules.py`), with an optional gated fallback to the external Gemini API (`google-genai`, `gemini-3.5-flash-lite`) under `config_c`.

Measured on v1.0 (`docs/ai-decision.md`):
- On the 40-row `dev` split, regex already scored 40/40, so the Gemini API was invoked **0 times**.
- On the 12-row `challenge` split, Gemini fired on 3 lines (`CH-001`–`CH-003`) with **p95 latency of 3,179.6 ms** (~40x slower than offline `config_b`), variable per-token cost, and no calibrated per-field probabilities.
- Sending raw B2B French RFQ text to an external hosted LLM introduces GDPR / commercial-confidentiality concerns for industrial distributors, vendor lock-in, and prompt-injection / hallucination surface area.

## Decision

1. **Remove all external LLM APIs and SDKs** from both runtime (`google-genai`, `gemini_client.py`, `GEMINI_*` settings) and synthetic dataset generation.
2. **Adopt an AI-first, self-hosted extraction stack** under a dedicated training package (`ml/`) cleanly separated from the lightweight serving backend (`backend/app/`):
   - Stage 1: Contextual email line-intent classifier (`ITEM_LINE`, `CONTEXT_META`, `NON_ITEM_NOISE`).
   - Stage 2: 5-tier extraction benchmark ladder (`M0` Regex baseline, `M1` Linear-Chain CRF, `M2` custom PyTorch `Char-CNN + BiLSTM-CRF` + multi-task span heads trained from scratch, `M3` fine-tuned `camembert-base` + CRF + multi-task heads, `M4` calibrated `M3` via Temperature Scaling and per-field selective-prediction thresholds `tau_f`).
   - Stage 3: Fine-tuned Bi-Encoder semantic reranker replacing RapidFuzz for post-filter candidate ordering.
3. **Serve strictly on CPU via ONNX Runtime (INT8)** with pure-NumPy Viterbi and Forward-Backward marginal decoding so the API container remains free of `torch` / `transformers` / CUDA and targets sub-35 ms p95 latency at zero marginal API cost.
4. **Keep financial and safety logic strictly deterministic:** integer-cent box pricing, customer-scoped alias lookup, spec-conflict blocking, and numeric parsing of AI-extracted spans remain deterministic to preserve **0 wrong drafts**.
5. **Enforce isolation statically** in `backend/tests/test_isolation.py` (forbidding `google.genai`, `gemini`, `torch`, `transformers`, and sealed holdout paths in `backend/app/` and `frontend/src/`).

## Consequences

- **Positive:** 100% offline/on-premise execution, zero external API cost, ~90x lower tail latency, exact character-span grounding, calibrated per-field confidence with principled abstention, and reproducible extraction reports across noise slices.
- **Trade-offs:** Requires maintaining a programmatic synthetic corpus generator, an independent handwritten gold holdout (`gold_test_manual`), and versioned ONNX model bundles distributed outside Git (with SHA-256 verification).
