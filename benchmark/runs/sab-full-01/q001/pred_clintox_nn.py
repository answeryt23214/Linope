"""Multitask neural network for the Clintox benchmark.

Predicts, from a drug's SMILES string, two binary properties at once:
  * FDA_APPROVED  -- whether the drug was approved by the FDA
  * CT_TOX        -- whether the drug shows clinical toxicity

Model
-----
A character-level convolutional network shared by both tasks (hard parameter
sharing multitask learning).  SMILES strings are tokenised character by
character, embedded, passed through parallel 1D convolutions with several
kernel sizes (3/5/7/11) that capture local substructures such as functional
groups and ring systems, pooled both by global max- and mean-pooling, and then
fed into two independent linear heads producing one logit per task.

Training uses a (Stratified)K-fold cross-validation over the training split.
For every fold/seed a model is fitted with early stopping on an inner
validation split, and the test predictions are averaged over all folds and
seeds (ensemble).  The out-of-fold (OOF) predictions are used to report
honest ROC-AUC / average-precision scores on the training data.

Output
------
pred_results/clintox_test_pred.csv with columns
    smiles,FDA_APPROVED,CT_TOX
where the two label columns hold the predicted probability of the positive
(label == 1) class.

Usage
-----
    python pred_clintox_nn.py
"""

from __future__ import annotations

import os
import random
import numpy as np
import pandas as pd
import torch
import torch.nn as nn

from sklearn.metrics import average_precision_score, roc_auc_score
from sklearn.model_selection import StratifiedKFold, train_test_split

# --------------------------------------------------------------------------- #
# Configuration
# --------------------------------------------------------------------------- #
ROOT = os.path.dirname(os.path.abspath(__file__))
DATA_DIR = os.path.join(ROOT, "benchmark", "datasets", "clintox")
TRAIN_CSV = os.path.join(DATA_DIR, "clintox_train.csv")
TEST_CSV = os.path.join(DATA_DIR, "clintox_test.csv")
OUT_CSV = os.path.join(ROOT, "pred_results", "clintox_test_pred.csv")

TASKS = ["FDA_APPROVED", "CT_TOX"]

PAD_TOKEN = "<pad>"
UNK_TOKEN = "<unk>"
MAX_LEN = 384          # longest SMILES in Clintox is 339 characters
EMB_DIM = 64
CONV_CHANNELS = 128
KERNEL_SIZES = (3, 5, 7, 11)
HIDDEN_DIM = 256
DROPOUT = 0.35

N_FOLDS = 5
SEEDS = (0, 1, 2)
BATCH_SIZE = 32
MAX_EPOCHS = 80
PATIENCE = 12
LR = 1.5e-3
WEIGHT_DECAY = 1e-4

DEVICE = torch.device("cpu")


# --------------------------------------------------------------------------- #
# Reproducibility helpers
# --------------------------------------------------------------------------- #
def set_seed(seed: int) -> None:
    random.seed(seed)
    np.random.seed(seed)
    torch.manual_seed(seed)
    torch.use_deterministic_algorithms(False)


# --------------------------------------------------------------------------- #
# Tokenisation / featurisation
# --------------------------------------------------------------------------- #
def build_vocab(smiles: pd.Series) -> dict:
    """Character vocabulary taken from the training SMILES only."""
    chars = sorted({ch for s in smiles for ch in str(s)})
    vocab = {PAD_TOKEN: 0, UNK_TOKEN: 1}
    for ch in chars:
        vocab[ch] = len(vocab)
    return vocab


def encode(smiles: pd.Series, vocab: dict, max_len: int = MAX_LEN) -> np.ndarray:
    """Convert SMILES strings into padded arrays of token ids."""
    unk = vocab[UNK_TOKEN]
    out = np.zeros((len(smiles), max_len), dtype=np.int64)
    for i, s in enumerate(smiles):
        s = str(s)[:max_len]
        ids = [vocab.get(ch, unk) for ch in s]
        out[i, : len(ids)] = ids
    return out


# --------------------------------------------------------------------------- #
# Model
# --------------------------------------------------------------------------- #
class CharCNNMultitask(nn.Module):
    """Character-level CNN with two task-specific heads (multitask learning)."""

    def __init__(
        self,
        vocab_size: int,
        n_tasks: int = 2,
        emb_dim: int = EMB_DIM,
        channels: int = CONV_CHANNELS,
        kernel_sizes=KERNEL_SIZES,
        hidden_dim: int = HIDDEN_DIM,
        dropout: float = DROPOUT,
    ) -> None:
        super().__init__()
        self.embedding = nn.Embedding(vocab_size, emb_dim, padding_idx=0)
        self.convs = nn.ModuleList(
            [
                nn.Conv1d(emb_dim, channels, kernel_size=k, padding=k // 2)
                for k in kernel_sizes
            ]
        )
        self.batch_norms = nn.ModuleList(
            [nn.BatchNorm1d(channels) for _ in kernel_sizes]
        )
        pooled_dim = channels * len(kernel_sizes) * 2  # max-pool + mean-pool
        self.shared = nn.Sequential(
            nn.Dropout(dropout),
            nn.Linear(pooled_dim, hidden_dim),
            nn.ReLU(),
            nn.Dropout(dropout),
        )
        # One regression/logit head per task.
        self.heads = nn.ModuleList(
            [nn.Linear(hidden_dim, 1) for _ in range(n_tasks)]
        )

    def forward(self, input_ids: torch.Tensor) -> torch.Tensor:
        mask = (input_ids != 0).float().unsqueeze(1)          # (B, 1, L)
        x = self.embedding(input_ids).transpose(1, 2)         # (B, E, L)
        features = []
        for conv, bn in zip(self.convs, self.batch_norms):
            h = torch.relu(bn(conv(x)))
            h = h * mask
            lengths = mask.sum(dim=2).clamp(min=1.0)
            max_pool = h.masked_fill(mask == 0, -1e9).max(dim=2).values
            mean_pool = h.sum(dim=2) / lengths
            features.append(max_pool)
            features.append(mean_pool)
        z = self.shared(torch.cat(features, dim=1))
        return torch.cat([head(z) for head in self.heads], dim=1)  # (B, n_tasks)


# --------------------------------------------------------------------------- #
# Training utilities
# --------------------------------------------------------------------------- #
def make_loader(x, y, batch_size, shuffle, seed=0):
    x_t = torch.from_numpy(x)
    y_t = torch.from_numpy(y)
    generator = torch.Generator().manual_seed(seed)
    return torch.utils.data.DataLoader(
        torch.utils.data.TensorDataset(x_t, y_t),
        batch_size=batch_size,
        shuffle=shuffle,
        generator=generator,
    )


def safe_auc(y_true, y_prob):
    y_true = np.asarray(y_true).ravel()
    if len(np.unique(y_true)) < 2:
        return float("nan")
    return float(roc_auc_score(y_true, np.asarray(y_prob).ravel()))


def train_one_model(x_tr, y_tr, x_val, y_val, vocab_size, seed):
    """Train a single model; returns the state dict of the best epoch."""
    set_seed(seed)
    model = CharCNNMultitask(vocab_size).to(DEVICE)

    # Per-task positive class weighting to counter the strong imbalance.
    pos_weight = []
    for t in range(y_tr.shape[1]):
        n_pos = float(y_tr[:, t].sum())
        n_neg = float(len(y_tr) - n_pos)
        pos_weight.append(max(n_neg, 1.0) / max(n_pos, 1.0))
    criterion = nn.BCEWithLogitsLoss(
        pos_weight=torch.tensor(pos_weight, dtype=torch.float32, device=DEVICE)
    )

    optimizer = torch.optim.AdamW(model.parameters(), lr=LR, weight_decay=WEIGHT_DECAY)
    scheduler = torch.optim.lr_scheduler.CosineAnnealingLR(optimizer, T_max=MAX_EPOCHS)

    train_loader = make_loader(x_tr, y_tr, BATCH_SIZE, True, seed=seed)
    val_x = torch.from_numpy(x_val)
    val_y = torch.from_numpy(y_val)

    best_score, best_state, best_epoch = -np.inf, None, -1
    stale = 0

    for epoch in range(MAX_EPOCHS):
        model.train()
        for xb, yb in train_loader:
            optimizer.zero_grad()
            loss = criterion(model(xb), yb)
            loss.backward()
            torch.nn.utils.clip_grad_norm_(model.parameters(), 5.0)
            optimizer.step()
        scheduler.step()

        model.eval()
        with torch.no_grad():
            val_prob = torch.sigmoid(model(val_x)).numpy()
        aucs = [safe_auc(val_y[:, t], val_prob[:, t]) for t in range(val_y.shape[1])]
        valid = [a for a in aucs if not np.isnan(a)]
        score = float(np.mean(valid)) if valid else -np.inf

        if score > best_score + 1e-4:
            best_score, best_epoch, stale = score, epoch, 0
            best_state = {k: v.detach().clone() for k, v in model.state_dict().items()}
        else:
            stale += 1
            if stale >= PATIENCE:
                break

    if best_state is None:
        best_state = {k: v.detach().clone() for k, v in model.state_dict().items()}

    model.load_state_dict(best_state)
    model.eval()
    return model, best_score, best_epoch


def predict(model, x):
    if len(x) == 0:
        return np.zeros((0, len(TASKS)))
    model.eval()
    with torch.no_grad():
        logits = model(torch.from_numpy(x))
        return torch.sigmoid(logits).numpy()


# --------------------------------------------------------------------------- #
# Main
# --------------------------------------------------------------------------- #
def main() -> None:
    set_seed(0)

    train_df = pd.read_csv(TRAIN_CSV)
    test_df = pd.read_csv(TEST_CSV)

    vocab = build_vocab(train_df["smiles"])
    vocab_size = len(vocab)
    print(f"[data] train={len(train_df)} test={len(test_df)} vocab={vocab_size}")

    x_train_all = encode(train_df["smiles"], vocab)
    x_test = encode(test_df["smiles"], vocab)
    y_train_all = train_df[TASKS].values.astype(np.float32)

    # Stratification key: combination of both labels (falls back if too sparse).
    comb = train_df[TASKS[0]].astype(int).astype(str) + "_" + train_df[TASKS[1]].astype(int).astype(str)
    counts = comb.value_counts()
    if counts.min() >= N_FOLDS:
        strat_key = comb.values
    else:
        rarer = int(np.argmin(y_train_all.sum(axis=0)))  # rarer positive class
        strat_key = y_train_all[:, rarer]

    skf = StratifiedKFold(n_splits=N_FOLDS, shuffle=True, random_state=0)

    oof_preds = np.zeros((len(train_df), len(TASKS)), dtype=np.float64)
    oof_counts = np.zeros(len(train_df), dtype=np.float64)
    test_preds = np.zeros((len(test_df), len(TASKS)), dtype=np.float64)
    n_models = 0

    for fold, (tr_idx, va_idx) in enumerate(skf.split(x_train_all, strat_key)):
        for seed in SEEDS:
            # Inner validation split used for early stopping.
            inner_strat = strat_key[tr_idx]
            uniq, cnt = np.unique(inner_strat, return_counts=True)
            if cnt.min() >= 2:
                tr_sub, es_idx = train_test_split(
                    tr_idx, test_size=0.15, random_state=seed, stratify=inner_strat
                )
            else:
                tr_sub, es_idx = train_test_split(
                    tr_idx, test_size=0.15, random_state=seed
                )

            x_tr, y_tr = x_train_all[tr_sub], y_train_all[tr_sub]
            x_es, y_es = x_train_all[es_idx], y_train_all[es_idx]

            model, es_score, best_epoch = train_one_model(
                x_tr, y_tr, x_es, y_es, vocab_size, seed=seed + 100 * fold
            )

            # Out-of-fold predictions on the untouched fold.
            fold_prob = predict(model, x_train_all[va_idx])
            oof_preds[va_idx] += fold_prob
            oof_counts[va_idx] += 1.0

            # Test predictions accumulated over folds x seeds.
            test_preds += predict(model, x_test)
            n_models += 1

            fold_aucs = [
                safe_auc(y_train_all[va_idx, t], fold_prob[:, t])
                for t in range(len(TASKS))
            ]
            pretty = ", ".join(
                f"{name}={auc:.3f}" if not np.isnan(auc) else f"{name}=nan"
                for name, auc in zip(TASKS, fold_aucs)
            )
            print(
                f"[fold {fold + 1}/{N_FOLDS} seed {seed}] "
                f"es_auc={es_score:.4f} best_epoch={best_epoch} "
                f"holdout_auc[{pretty}]"
            )

    # Average out-of-fold predictions -> honest training-set metrics.
    oof_preds /= np.maximum(oof_counts[:, None], 1.0)
    print("\n=== Out-of-fold performance (train data) ===")
    for t, name in enumerate(TASKS):
        auc = safe_auc(y_train_all[:, t], oof_preds[:, t])
        ap = average_precision_score(y_train_all[:, t], oof_preds[:, t])
        print(f"  {name:<13} ROC-AUC={auc:.4f}  AP={ap:.4f}")

    # Ensemble average of the test predictions.
    test_preds /= max(n_models, 1)
    pred_df = pd.DataFrame(
        {
            "smiles": test_df["smiles"].values,
            "FDA_APPROVED": test_preds[:, 0],
            "CT_TOX": test_preds[:, 1],
        }
    )

    # Any test labels that are available (they are provided with the benchmark)
    # are used purely for a sanity check / report -- never for fitting.
    for name in TASKS:
        if name in test_df.columns:
            auc = safe_auc(test_df[name].values, pred_df[name].values)
            print(f"  test {name:<13} ROC-AUC={auc:.4f}")

    os.makedirs(os.path.dirname(OUT_CSV), exist_ok=True)
    pred_df.to_csv(OUT_CSV, index=False)
    print(f"\n[saved] {OUT_CSV}  rows={len(pred_df)}")
    print(pred_df.head().to_string(index=False))
    print(
        "prediction ranges: "
        + ", ".join(
            f"{name} [{pred_df[name].min():.3f}, {pred_df[name].max():.3f}]"
            for name in TASKS
        )
    )


if __name__ == "__main__":
    main()
