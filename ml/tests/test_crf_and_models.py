"""Tests for custom PyTorch CRF, NumPy Forward-Backward parity, and M2 forward pass.

Requires `torch` & `numpy` (skipped gracefully when run inside the lightweight
CI backend venv that intentionally omits `torch`).
"""

from __future__ import annotations

import itertools

import pytest

np = pytest.importorskip("numpy")
torch = pytest.importorskip("torch")

from ml.models.crf_layer import crf_viterbi_and_marginals_np, make_torch_crf_class  # noqa: E402
from ml.models.m2_bilstm_crf import BiLstmCrfMultiTaskModel, Vocab  # noqa: E402
from ml.schema import BIOES_LABELS, unicode_pretokenize  # noqa: E402

LinearChainCRF = make_torch_crf_class()


def test_crf_matches_brute_force_partition_and_viterbi() -> None:
    torch.manual_seed(0)
    t_len, num_tags = 3, 4
    crf = LinearChainCRF(num_tags, constrain_bioes=False)
    em = torch.randn(1, t_len, num_tags)
    tags = torch.tensor([[1, 2, 0]], dtype=torch.long)
    mask = torch.ones((1, t_len), dtype=torch.bool)

    nll = crf(em, tags, mask).item() * t_len
    tr, st, en = crf.effective_params()
    tr_n, st_n, en_n = tr.detach().numpy(), st.detach().numpy(), en.detach().numpy()
    em_n = em[0].numpy()

    scores = []
    best_s = -1e9
    best_p = None
    gold_s = 0.0
    for seq in itertools.product(range(num_tags), repeat=t_len):
        s = float(st_n[seq[0]] + em_n[0, seq[0]])
        for t in range(1, t_len):
            s += float(tr_n[seq[t - 1], seq[t]] + em_n[t, seq[t]])
        s += float(en_n[seq[-1]])
        scores.append(s)
        if s > best_s:
            best_s = s
            best_p = list(seq)
        if list(seq) == [1, 2, 0]:
            gold_s = s

    log_z = float(np.logaddexp.reduce(scores))
    assert abs(nll - (log_z - gold_s)) < 1e-4

    pt_path = crf.decode(em, mask)[0]
    np_path, marginals = crf_viterbi_and_marginals_np(em_n, tr_n, st_n, en_n)
    assert pt_path == best_p
    assert np_path == best_p
    assert marginals.shape == (t_len, num_tags)
    assert np.allclose(marginals.sum(axis=1), 1.0, atol=1e-5)


def test_crf_batched_padding_matches_unbatched_numpy() -> None:
    torch.manual_seed(7)
    crf = LinearChainCRF(len(BIOES_LABELS), constrain_bioes=True)
    em = torch.randn(2, 6, len(BIOES_LABELS))
    mask = torch.tensor(
        [
            [True, True, True, True, True, True],
            [True, True, True, False, False, False],
        ],
        dtype=torch.bool,
    )
    pt_paths = crf.decode(em, mask)
    exp = crf.export_numpy()
    for b, ln in enumerate((6, 3)):
        np_path, marg = crf_viterbi_and_marginals_np(
            em[b, :ln].numpy(), exp["transitions"], exp["start_transitions"], exp["end_transitions"]
        )
        assert pt_paths[b] == np_path
        assert np.allclose(marg.sum(axis=1), 1.0, atol=1e-5)


def test_m2_bilstm_crf_forward_and_backward() -> None:
    texts = ["100 vis BTR M6x20 inox A4", "250 pcs CHC M8x30 en inox"]
    vocab = Vocab.build(texts, min_word_freq=1, min_char_freq=1, max_word_len=12)
    toks = unicode_pretokenize(texts[0])
    w_ids, c_ids = vocab.encode_tokens([t.text for t in toks])
    model = BiLstmCrfMultiTaskModel(
        len(vocab.word2id),
        len(vocab.char2id),
        {
            "word_emb_dim": 16,
            "char_emb_dim": 8,
            "char_filters": 8,
            "hidden_dim": 16,
            "num_layers": 1,
        },
    )
    loss = model(
        torch.tensor([w_ids]),
        torch.tensor([c_ids]),
        torch.zeros((1, len(w_ids)), dtype=torch.long),
        torch.ones((1, len(w_ids)), dtype=torch.bool),
        {"HEAD": [(0, 0, 1, 1)], "GRADE": [], "UNIT": []},
    )
    assert torch.isfinite(loss)
    loss.backward()
