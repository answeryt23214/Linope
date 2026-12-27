"""
Multitask neural network for the Clintox dataset.

Predicts, for each drug (SMILES):
    * FDA_APPROVED : probability that the compound is FDA approved (positive label = 1)
    * CT_TOX       : probability that the compound is clinically toxic (positive label = 1)

The model is a character-level convolutional encoder over the SMILES string,
fused with RDKit-free physicochemical / structural descriptors, followed by a
shared MLP trunk and two (multi-)task-specific output heads trained jointly with
masked binary cross-entropy.  It is trained/validated with stratification and
averaged over several random seeds (ensemble) before writing the test
predictions to ``pred_results/clintox_test_pred.csv``.

Usage (run from the workspace root):
    python pred_clintox_nn.py
"""

import os
import re
import random

import numpy as np
import pandas as pd
import torch
import torch.nn as nn
import torch.nn.functional as F
from sklearn.metrics import average_precision_score, roc_auc_score
from sklearn.model_selection import train_test_split

# --------------------------------------------------------------------------- #
# Configuration
# --------------------------------------------------------------------------- #
TASKS = ["FDA_APPROVED", "CT_TOX"]
SMILES_COL = "smiles"

DATA_DIR = os.path.join("benchmark", "datasets", "clintox")
TRAIN_CSV = os.path.join(DATA_DIR, "clintox_train.csv")
TEST_CSV = os.path.join(DATA_DIR, "clintox_test.csv")
OUT_PATH = os.path.join("pred_results", "clintox_test_pred.csv")

SEEDS = [0, 1, 2, 3, 4]          # ensemble seeds
EPOCHS = 90
BATCH_SIZE = 64
LR = 1.5e-3
WEIGHT_DECAY = 1e-4
DROPOUT = 0.35
PATIENCE = 18
VAL_FRACTION = 0.15
MAX_LEN = 220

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
# Featurization: SMILES tokenization + descriptor vector (no external chem lib)
# --------------------------------------------------------------------------- #
TOKEN_RE = re.compile(r"\[[^\]]+\]|Br|Cl|Si|Se|se|as|@@|%\d\d|.")

ATOM_MASS = {
    "H": 1.008, "B": 10.81, "C": 12.011, "N": 14.007, "O": 15.999,
    "F": 18.998, "Si": 28.085, "P": 30.974, "S": 32.06, "Cl": 35.45,
    "Br": 79.904, "I": 126.904, "Se": 78.971, "As": 74.922, "Na": 22.99,
    "K": 39.098, "Li": 6.94, "Mg": 24.305, "Ca": 40.078, "Zn": 65.38,
    "Fe": 55.845, "Cu": 63.546, "Al": 26.982, "Sn": 118.71, "Hg": 200.59,
}
# crude heavy-atom counts used as descriptors
DESC_ATOMS = ["C", "N", "O", "S", "P", "F", "Cl", "Br", "I", "B", "Si", "Se", "c", "n", "o", "s", "p"]
DESC_KEYS = (
    ["length", "n_tokens", "n_heavy", "mol_weight", "n_bracket", "n_rings_digits",
     "n_double", "n_triple", "n_aromatic_bond", "n_chiral", "n_branch", "n_components",
     "n_positive_charge", "n_negative_charge", "n_ez_bonds", "n_attachments"]
    + [f"cnt_{a}" for a in DESC_ATOMS]
    + ["frac_C", "frac_N", "frac_O", "frac_arom", "frac_halogen",
       "hetero_C_ratio", "ring_per_atom", "heavy_per_ring", "mw_per_heavy"]
)


def tokenize(smiles: str):
    return TOKEN_RE.findall(smiles)


def element_of(token: str):
    if token.startswith("["):
        m = re.match(r"\[(?:\d*)([A-Za-z][a-z]?)", token)
        return m.group(1) if m else None
    return token


def smiles_descriptors(smiles: str) -> np.ndarray:
    """Hand-crafted, RDKit-free chemical descriptors extracted from raw SMILES."""
    tokens = tokenize(smiles)
    counts = {a: 0 for a in DESC_ATOMS}
    n_heavy, mw, n_bracket = 0.0, 0.0, 0.0
    n_arom = 0.0
    for tok in tokens:
        el = element_of(tok)
        if el is None:
            continue
        if tok.startswith("["):
            n_bracket += 1
        # implicit hydrogens written inside brackets, e.g. [C@H]
        h_in_bracket = 0
        if tok.startswith("["):
            m = re.search(r"H(\d*)", tok)
            if m:
                h_in_bracket = int(m.group(1)) if m.group(1) else 1
        if el in ATOM_MASS:
            n_heavy += 1.0
            mw += ATOM_MASS[el] + h_in_bracket * ATOM_MASS["H"]
        if el in counts:
            counts[el] += 1.0
        if el.islower() and len(el) == 1:
            n_arom += 1.0

    n_rings = sum(1 for ch in smiles if ch.isdigit())
    n_double = smiles.count("=")
    n_triple = smiles.count("#")
    n_aromatic_bond = smiles.count(":")
    n_chiral = smiles.count("@")
    n_branch = smiles.count("(")
    n_components = smiles.count(".") + 1
    n_pos = len(re.findall(r"\[\d*[A-Za-z][a-z]?[^\]]*\+", smiles))
    n_neg = len(re.findall(r"\[\d*[A-Za-z][a-z]?[^\]]*\-", smiles))
    n_ez = smiles.count("/") + smiles.count("\\")
    n_attachments = smiles.count("*")

    feats = [
        float(len(smiles)), float(len(tokens)), n_heavy, mw, n_bracket, float(n_rings),
        float(n_double), float(n_triple), float(n_aromatic_bond), float(n_chiral),
        float(n_branch), float(n_components), float(n_pos), float(n_neg),
        float(n_ez), float(n_attachments),
    ]
    feats += [counts[a] for a in DESC_ATOMS]

    tot = max(n_heavy, 1.0)
    n_halogen = counts["F"] + counts["Cl"] + counts["Br"] + counts["I"]
    feats += [
        counts["C"] / tot,
        counts["N"] / tot,
        counts["O"] / tot,
        n_arom / tot,
        n_halogen / tot,
        (counts["N"] + counts["O"] + counts["S"]) / max(counts["C"], 1.0),
        n_rings / tot,
        n_heavy / max(n_rings, 1.0),
        mw / tot,
    ]
    return np.asarray(feats, dtype=np.float32)


def build_vocab(smiles_list):
    chars = sorted({ch for smi in smiles_list for ch in smi})
    # index 0 is reserved for padding
    return {ch: i + 1 for i, ch in enumerate(chars)}


def encode_smiles(smiles_list, vocab, max_len=MAX_LEN):
    out = np.zeros((len(smiles_list), max_len), dtype=np.int64)
    for i, smi in enumerate(smiles_list):
        idx = [vocab.get(ch, 0) for ch in smi[:max_len]]
        out[i, : len(idx)] = idx
    return out


# --------------------------------------------------------------------------- #
# Model
# --------------------------------------------------------------------------- #
class MultiTaskSMILESNet(nn.Module):
    """Char-level CNN over SMILES + descriptor MLP, with one head per task."""

    def __init__(self, vocab_size, n_desc, emb_dim=48, kernels=(3, 5, 7, 9),
                 filters=96, hidden=256, n_tasks=2, dropout=DROPOUT):
        super().__init__()
        self.emb = nn.Embedding(vocab_size, emb_dim, padding_idx=0)
        self.convs = nn.ModuleList(
            [nn.Conv1d(emb_dim, filters, k, padding=k // 2) for k in kernels]
        )
        self.desc_net = nn.Sequential(
            nn.Linear(n_desc, 128), nn.ReLU(), nn.Dropout(dropout),
        )
        pooled = 2 * filters * len(kernels) + 128
        self.fc1 = nn.Linear(pooled, hidden)
        self.fc2 = nn.Linear(hidden, hidden // 2)
        self.drop = nn.Dropout(dropout)
        self.head = nn.Linear(hidden // 2, n_tasks)

    def forward(self, x, d):
        mask = (x != 0).float().unsqueeze(1)                 # (B, 1, T)
        e = self.emb(x).transpose(1, 2)                      # (B, E, T)
        pooled = []
        for conv in self.convs:
            h = F.relu(conv(e))
            h = h[:, :, : x.shape[1]]
            neg = torch.full_like(h, -1e9)
            pooled.append(torch.max(torch.where(mask > 0, h, neg), dim=2).values)
            h_masked = h * mask
            denom = mask.sum(dim=2).clamp(min=1.0)
            pooled.append(h_masked.sum(dim=2) / denom)
        z = torch.cat(pooled + [self.desc_net(d)], dim=1)
        z = self.drop(F.relu(self.fc1(z)))
        z = self.drop(F.relu(self.fc2(z)))
        return self.head(z)                                  # (B, n_tasks)


# --------------------------------------------------------------------------- #
# Training helpers
# --------------------------------------------------------------------------- #
def multitask_bce(logits, targets, pos_weight):
    """Binary cross-entropy per task, averaged over the tasks observed per sample."""
    loss_mat = F.binary_cross_entropy_with_logits(
        logits, targets, pos_weight=pos_weight, reduction="none"
    )
    mask = (~torch.isnan(targets)).float()
    loss_mat = loss_mat * mask
    return loss_mat.sum() / mask.sum().clamp(min=1.0)


@torch.no_grad()
def predict(model, x, d, batch_size=256):
    model.eval()
    probs = []
    for i in range(0, len(x), batch_size):
        xb = x[i:i + batch_size].to(DEVICE)
        db = d[i:i + batch_size].to(DEVICE)
        probs.append(torch.sigmoid(model(xb, db)).cpu())
    return torch.cat(probs, dim=0).numpy()


def evaluate(model, x, d, y):
    probs = predict(model, x, d)
    aucs, aps = [], []
    for t in range(y.shape[1]):
        col = y[:, t]
        if len(np.unique(col)) > 1:
            aucs.append(roc_auc_score(col, probs[:, t]))
            aps.append(average_precision_score(col, probs[:, t]))
        else:
            aucs.append(float("nan"))
            aps.append(float("nan"))
    return float(np.nanmean(aucs)), float(np.nanmean(aps)), probs


def train_one_seed(seed, X_seq_tr, D_tr, Y_tr, X_seq_val, D_val, Y_val,
                   X_seq_te, D_te, vocab_size, n_desc):
    set_seed(seed)

    x_tr = torch.from_numpy(X_seq_tr)
    d_tr = torch.from_numpy(D_tr).float()
    y_tr = torch.from_numpy(Y_tr).float()
    x_val = torch.from_numpy(X_seq_val)
    d_val = torch.from_numpy(D_val).float()
    y_val_np = Y_val.astype(np.float32)

    model = MultiTaskSMILESNet(vocab_size, n_desc).to(DEVICE)
    # class weighting for the strongly imbalanced toxicity label
    pos_weight = []
    for t in range(Y_tr.shape[1]):
        n_pos = max(float(Y_tr[:, t].sum()), 1.0)
        n_neg = max(float(len(Y_tr) - n_pos), 1.0)
        pos_weight.append(min(n_neg / n_pos, 15.0))
    pos_weight = torch.tensor(pos_weight, dtype=torch.float32, device=DEVICE)

    opt = torch.optim.AdamW(model.parameters(), lr=LR, weight_decay=WEIGHT_DECAY)
    sched = torch.optim.lr_scheduler.ReduceLROnPlateau(
        opt, mode="max", factor=0.5, patience=6, min_lr=1e-5
    )

    n = x_tr.shape[0]
    best_score, best_state, best_epoch = -1.0, None, 0
    rng = np.random.default_rng(seed)

    for epoch in range(1, EPOCHS + 1):
        model.train()
        order = rng.permutation(n)
        for start in range(0, n, BATCH_SIZE):
            idx = order[start:start + BATCH_SIZE]
            xb, db, yb = x_tr[idx], d_tr[idx], y_tr[idx]
            opt.zero_grad()
            logits = model(xb, db)
            loss = multitask_bce(logits, yb, pos_weight)
            loss.backward()
            torch.nn.utils.clip_grad_norm_(model.parameters(), 5.0)
            opt.step()

        val_auc, val_ap, _ = evaluate(model, x_val, d_val, y_val_np)
        sched.step(val_auc)
        if val_auc > best_score + 1e-5:
            best_score = val_auc
            best_epoch = epoch
            best_state = {k: v.detach().clone() for k, v in model.state_dict().items()}
        elif epoch - best_epoch > PATIENCE:
            break

    if best_state is not None:
        model.load_state_dict(best_state)

    val_auc, val_ap, _ = evaluate(model, x_val, d_val, y_val_np)
    test_probs = predict(model, torch.from_numpy(X_seq_te), torch.from_numpy(D_te).float())
    return model, test_probs, val_auc, val_ap, best_epoch


# --------------------------------------------------------------------------- #
# Main
# --------------------------------------------------------------------------- #
def main():
    torch.set_num_threads(max(1, min(8, os.cpu_count() or 1)))
    set_seed(1234)

    train_df = pd.read_csv(TRAIN_CSV)
    test_df = pd.read_csv(TEST_CSV)

    train_smiles = train_df[SMILES_COL].astype(str).tolist()
    test_smiles = test_df[SMILES_COL].astype(str).tolist()
    y_all = train_df[TASKS].to_numpy(dtype=np.float32)

    print(f"Train: {len(train_smiles)} compounds | Test: {len(test_smiles)} compounds")
    for i, t in enumerate(TASKS):
        print(f"  {t}: positives = {int(y_all[:, i].sum())} "
              f"({y_all[:, i].mean() * 100:.1f}%)")

    # ---- features -------------------------------------------------------- #
    vocab = build_vocab(train_smiles + test_smiles)
    seq_train = encode_smiles(train_smiles, vocab)
    seq_test = encode_smiles(test_smiles, vocab)

    desc_train = np.stack([smiles_descriptors(s) for s in train_smiles])
    desc_test = np.stack([smiles_descriptors(s) for s in test_smiles])
    mu = desc_train.mean(axis=0)
    sd = desc_train.std(axis=0)
    sd[sd < 1e-6] = 1.0
    desc_train = ((desc_train - mu) / sd).astype(np.float32)
    desc_test = ((desc_test - mu) / sd).astype(np.float32)
    print(f"Vocab size: {len(vocab) + 1} | descriptors: {desc_train.shape[1]}")

    # ---- train ensemble -------------------------------------------------- #
    test_prob_sum = np.zeros((len(test_smiles), len(TASKS)), dtype=np.float64)
    val_aucs, val_aps = [], []

    for seed in SEEDS:
        rng = np.random.default_rng(seed)
        strat = y_all[:, 0] * 2 + y_all[:, 1]
        idx_all = np.arange(len(train_smiles))
        try:
            tr_idx, val_idx = train_test_split(
                idx_all, test_size=VAL_FRACTION, random_state=seed, stratify=strat
            )
        except ValueError:  # rare strata: fall back to single-label stratification
            tr_idx, val_idx = train_test_split(
                idx_all, test_size=VAL_FRACTION, random_state=seed, stratify=y_all[:, 1]
            )

        _, test_probs, val_auc, val_ap, best_epoch = train_one_seed(
            seed,
            seq_train[tr_idx], desc_train[tr_idx], y_all[tr_idx],
            seq_train[val_idx], desc_train[val_idx], y_all[val_idx],
            seq_test, desc_test, vocab_size=len(vocab) + 1, n_desc=desc_train.shape[1],
        )
        test_prob_sum += test_probs
        val_aucs.append(val_auc)
        val_aps.append(val_ap)
        print(f"[seed {seed}] best_epoch={best_epoch:3d} "
              f"val mean ROC-AUC={val_auc:.4f} mean AP={val_ap:.4f}")

    print(f"Ensemble validation: ROC-AUC = {np.mean(val_aucs):.4f} "
          f"(+/- {np.std(val_aucs):.4f}), AP = {np.mean(val_aps):.4f}")

    test_probs = test_prob_sum / len(SEEDS)

    # ---- save predictions ------------------------------------------------ #
    out_df = pd.DataFrame({SMILES_COL: test_smiles})
    for i, t in enumerate(TASKS):
        out_df[t] = np.round(test_probs[:, i], 6)

    os.makedirs(os.path.dirname(OUT_PATH), exist_ok=True)
    out_df.to_csv(OUT_PATH, index=False)

    print(f"\nSaved test predictions -> {OUT_PATH}")
    print(out_df.head().to_string(index=False))
    print("\nPositive-probability summary:")
    for t in TASKS:
        print(f"  {t}: mean={out_df[t].mean():.4f} min={out_df[t].min():.4f} "
              f"max={out_df[t].max():.4f}")


if __name__ == "__main__":
    main()
