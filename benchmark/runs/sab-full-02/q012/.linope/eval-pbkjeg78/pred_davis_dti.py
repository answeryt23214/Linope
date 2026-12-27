#!/usr/bin/env python3
"""
Drug-target interaction (DTI) model trained on the DAVIS kinase binding-affinity
dataset and used to repurpose antiviral drugs against the SARS-CoV-2 3CL protease.

Pipeline
--------
1. Load DAVIS benchmark data (drug SMILES, target sequences, Kd matrices).
2. Featurise drugs (character-level SMILES encoding) and targets
   (character-level amino-acid encoding).
3. Train a DeepDTA-style two-tower 1D-CNN model that predicts binding affinity
   expressed as pKd = -log10(Kd[M]) on a MSE loss.
4. Score every antiviral drug against the COVID-19 target sequence with a small
   ensemble of seeds.
5. Rank drugs from strongest predicted affinity (highest pKd / lowest Kd) to
   weakest and store the ordered drug names in
   `pred_results/davis_dti_repurposing.txt`.

The program is standalone: `python pred_davis_dti.py`.
"""

from __future__ import annotations

import argparse
import csv
import json
import os
import time

import numpy as np
import torch
import torch.nn as nn

# --------------------------------------------------------------------------- #
# paths
# --------------------------------------------------------------------------- #
ROOT = os.path.dirname(os.path.abspath(__file__))
DTI_DIR = os.path.join(ROOT, "benchmark", "datasets", "dti")
DAVIS_DIR = os.path.join(DTI_DIR, "DAVIS")
OUT_FILE = os.path.join(ROOT, "pred_results", "davis_dti_repurposing.txt")

DRUG_MAX_LEN = 150      # characters of SMILES kept
PROT_MAX_LEN = 1200     # amino acids kept
PAD, UNK = 0, 1


# --------------------------------------------------------------------------- #
# utils
# --------------------------------------------------------------------------- #
def set_seed(seed: int) -> None:
    np.random.seed(seed)
    torch.manual_seed(seed)


def kd_to_pkd(kd_nm: np.ndarray) -> np.ndarray:
    """Kd in nM  ->  pKd = -log10(Kd[M])."""
    kd_nm = np.clip(np.asarray(kd_nm, dtype=np.float64), 1e-4, None)
    return 9.0 - np.log10(kd_nm)


def pkd_to_kd(pkd: np.ndarray) -> np.ndarray:
    return 10.0 ** (9.0 - np.asarray(pkd, dtype=np.float64))


# --------------------------------------------------------------------------- #
# data loading
# --------------------------------------------------------------------------- #
def load_davis():
    """Return dict with drug SMILES lists, target names/sequences, Kd matrices."""
    def read_lines(path):
        with open(path, "r") as fh:
            return [ln.strip() for ln in fh if ln.strip()]

    drug_train = read_lines(os.path.join(DAVIS_DIR, "drug_train.txt"))
    drug_val = read_lines(os.path.join(DAVIS_DIR, "drug_val.txt"))
    aff_train = np.loadtxt(os.path.join(DAVIS_DIR, "affinity_train.csv"), delimiter=",")
    aff_val = np.loadtxt(os.path.join(DAVIS_DIR, "affinity_val.csv"), delimiter=",")
    with open(os.path.join(DAVIS_DIR, "target_seq.json"), "r") as fh:
        target_seq = json.load(fh)
    target_names = list(target_seq.keys())
    target_seqs = [target_seq[n] for n in target_names]

    assert aff_train.shape == (len(drug_train), len(target_names)), aff_train.shape
    assert aff_val.shape == (len(drug_val), len(target_names)), aff_val.shape

    return {
        "drug_train": drug_train,
        "drug_val": drug_val,
        "aff_train": aff_train,
        "aff_val": aff_val,
        "target_names": target_names,
        "target_seqs": target_seqs,
    }


def load_antivirals():
    """Parse antiviral_drugs.tab -> (names, smiles)."""
    names, smiles = [], []
    path = os.path.join(DTI_DIR, "antiviral_drugs.tab")
    with open(path, "r", newline="") as fh:
        reader = csv.DictReader(fh, delimiter="\t", quotechar='"')
        for row in reader:
            name = (row.get("Name") or "").strip()
            smi = (row.get("SMILES") or "").strip()
            if name and smi:
                names.append(name)
                smiles.append(smi)
    return names, smiles


def load_covid_target():
    path = os.path.join(DTI_DIR, "covid_seq.txt")
    with open(path, "r") as fh:
        lines = [ln.strip() for ln in fh if ln.strip()]
    return lines[0]


# --------------------------------------------------------------------------- #
# encoding
# --------------------------------------------------------------------------- #
def build_lut(strings):
    chars = sorted({c for s in strings for c in s})
    return {c: i + 2 for i, c in enumerate(chars)}   # 0 = PAD, 1 = UNK


def encode(strings, lut, max_len):
    ids = np.zeros((len(strings), max_len), dtype=np.int64)
    lens = np.zeros(len(strings), dtype=np.int64)
    for i, s in enumerate(strings):
        s = s[:max_len]
        row = [lut.get(c, UNK) for c in s]
        ids[i, : len(row)] = row
        lens[i] = max(len(row), 1)
    return ids, lens


# --------------------------------------------------------------------------- #
# model
# --------------------------------------------------------------------------- #
class Encoder1D(nn.Module):
    """Character embedding + stacked 1D convolutions + masked global max-pool."""

    def __init__(self, vocab_size, emb_dim, channels, kernels, dropout=0.0):
        super().__init__()
        self.embedding = nn.Embedding(vocab_size, emb_dim, padding_idx=PAD)
        layers = []
        in_ch = emb_dim
        for ch, k in zip(channels, kernels):
            layers.append(nn.Conv1d(in_ch, ch, kernel_size=k))
            layers.append(nn.ReLU())
            if dropout > 0:
                layers.append(nn.Dropout(dropout))
            in_ch = ch
        self.conv = nn.Sequential(*layers)
        self.out_dim = in_ch

    def forward(self, ids, lens):
        # ids: (B, L)   lens: (B,) real (unpadded) lengths
        x = self.embedding(ids).transpose(1, 2)            # (B, emb, L)
        x = self.conv(x)                                   # (B, C, L')
        t = torch.arange(x.size(-1), device=x.device)[None, :]
        keep = t < (lens[:, None] - 1).clamp(min=1)        # valid conv positions
        x = x.masked_fill(~keep.unsqueeze(1), -1e9)
        return x.max(dim=-1).values


class DTI(nn.Module):
    def __init__(self, n_drug_chars, n_prot_chars,
                 drug_channels=(32, 64, 96), drug_kernels=(4, 6, 8),
                 prot_channels=(32, 48, 64), prot_kernels=(4, 6, 8),
                 emb_dim=32, head_dim=256, dropout=0.2):
        super().__init__()
        self.drug_encoder = Encoder1D(n_drug_chars, emb_dim, drug_channels, drug_kernels)
        self.prot_encoder = Encoder1D(n_prot_chars, emb_dim, prot_channels, prot_kernels)
        joint = self.drug_encoder.out_dim + self.prot_encoder.out_dim
        self.head = nn.Sequential(
            nn.Linear(joint, head_dim), nn.ReLU(), nn.Dropout(dropout),
            nn.Linear(head_dim, head_dim // 2), nn.ReLU(), nn.Dropout(dropout),
            nn.Linear(head_dim // 2, 1),
        )

    def pair_forward(self, d_feat, p_feat):
        """d_feat: (D, F_d), p_feat: (T, F_p)  ->  (D, T) predicted pKd."""
        D, T = d_feat.size(0), p_feat.size(0)
        d = d_feat.unsqueeze(1).expand(D, T, -1)
        p = p_feat.unsqueeze(0).expand(D, T, -1)
        joint = torch.cat([d, p], dim=-1).reshape(D * T, -1)
        return self.head(joint).view(D, T)


# --------------------------------------------------------------------------- #
# metrics
# --------------------------------------------------------------------------- #
def concordance_index(y_true: np.ndarray, y_pred: np.ndarray) -> float:
    """Fraction of correctly ordered pairs; ties in truth ignored, ties in pred = 0.5."""
    y_true = np.asarray(y_true, dtype=np.float64)
    y_pred = np.asarray(y_pred, dtype=np.float64)
    num = 0.0
    den = 0.0
    chunk = 512
    for start in range(0, len(y_true), chunk):
        stop = min(start + chunk, len(y_true))
        dt = y_true[None, :] - y_true[start:stop, None]
        dp = y_pred[None, :] - y_pred[start:stop, None]
        mask = dt != 0
        concordant = (dt * dp) > 0
        tie = dp == 0
        num += float((concordant & mask).sum()) + 0.5 * float((tie & mask).sum())
        den += float(mask.sum())
    return num / max(den, 1.0)


# --------------------------------------------------------------------------- #
# training helpers
# --------------------------------------------------------------------------- #
def evaluate(model, drug_ids, drug_lens, prot_ids, prot_lens, y_pkd, chunk=128):
    model.eval()
    preds = []
    with torch.no_grad():
        d_feat = model.drug_encoder(drug_ids, drug_lens)
        for s in range(0, prot_ids.size(0), chunk):
            e = min(s + chunk, prot_ids.size(0))
            p_feat = model.prot_encoder(prot_ids[s:e], prot_lens[s:e])
            preds.append(model.pair_forward(d_feat, p_feat).numpy())
    pred = np.concatenate(preds, axis=1)
    if torch.is_tensor(y_pkd):
        y_pkd = y_pkd.detach().cpu().numpy()
    y_pkd = np.asarray(y_pkd, dtype=np.float64)
    mse = float(np.mean((pred - y_pkd) ** 2))
    rmse = float(np.sqrt(mse))
    ci = concordance_index(y_pkd.ravel(), pred.ravel())
    return pred, mse, rmse, ci


def train(model, drug_ids, drug_lens, prot_ids, prot_lens, y_pkd,
          val=None, epochs=60, batch_targets=32, lr=1e-3,
          patience=12, log=print):
    opt = torch.optim.Adam(model.parameters(), lr=lr)
    n_targets = prot_ids.size(0)
    best_state, best_metric, bad = None, float("inf"), 0
    rng = np.random.default_rng(0)

    for epoch in range(1, epochs + 1):
        t0 = time.time()
        model.train()
        order = rng.permutation(n_targets)
        total_loss, seen = 0.0, 0
        for s in range(0, n_targets, batch_targets):
            idx = order[s:s + batch_targets]
            idx_t = torch.as_tensor(idx)
            d_feat = model.drug_encoder(drug_ids, drug_lens)
            p_feat = model.prot_encoder(prot_ids[idx_t], prot_lens[idx_t])
            pred = model.pair_forward(d_feat, p_feat)
            loss = ((pred - y_pkd[:, idx_t]) ** 2).mean()
            opt.zero_grad()
            loss.backward()
            opt.step()
            total_loss += float(loss.detach()) * len(idx)
            seen += len(idx)
        train_mse = total_loss / max(seen, 1)

        msg = f"epoch {epoch:3d}  train_mse {train_mse:.4f}"
        metric = train_mse
        if val is not None:
            _, v_mse, v_rmse, v_ci = evaluate(model, *val)
            msg += f"  val_mse {v_mse:.4f}  val_rmse {v_rmse:.4f}  val_ci {v_ci:.4f}"
            metric = v_mse
        msg += f"  ({time.time() - t0:.1f}s)"
        log(msg)

        if metric < best_metric - 1e-5:
            best_metric = metric
            best_state = {k: v.detach().clone() for k, v in model.state_dict().items()}
            bad = 0
        else:
            bad += 1
            if bad >= patience:
                log(f"  early stopping at epoch {epoch} (best val_mse {best_metric:.4f})")
                break

    if best_state is not None:
        model.load_state_dict(best_state)
    return model


# --------------------------------------------------------------------------- #
# one full run (train + predict) for a given seed
# --------------------------------------------------------------------------- #
def run_once(seed, tensors, n_drug_chars, n_prot_chars, epochs, ft_epochs, verbose):
    set_seed(seed)
    tr_d_ids, tr_d_len, va_d_ids, va_d_len, t_ids, t_len, y_train, y_val, av_ids, av_len, cv_ids, cv_len = tensors
    log = print if verbose else (lambda *a, **k: None)

    model = DTI(n_drug_chars, n_prot_chars)
    log(f"\n--- seed {seed} | params {sum(p.numel() for p in model.parameters())} ---")

    # stage 1: train on DAVIS train split, early stop on the held-out val drugs
    log("== stage 1: DAVIS train split ==")
    model = train(model, tr_d_ids, tr_d_len, t_ids, t_len, y_train,
                  val=(va_d_ids, va_d_len, t_ids, t_len, y_val),
                  epochs=epochs, log=log)
    _, v_mse, v_rmse, v_ci = evaluate(model, va_d_ids, va_d_len, t_ids, t_len, y_val)
    log(f"stage 1 val: MSE {v_mse:.4f}  RMSE {v_rmse:.4f}  CI {v_ci:.4f}")

    # stage 2: refit on the whole DAVIS dataset (train + val drugs)
    log(f"== stage 2: refit on full DAVIS (train+val drugs), {ft_epochs} epochs ==")
    all_d_ids = torch.cat([tr_d_ids, va_d_ids], dim=0)
    all_d_len = torch.cat([tr_d_len, va_d_len], dim=0)
    y_all = torch.cat([y_train, y_val], dim=0)
    model = train(model, all_d_ids, all_d_len, t_ids, t_len, y_all,
                  val=None, epochs=ft_epochs, lr=3e-4, patience=ft_epochs + 1, log=log)
    _, v2_mse, v2_rmse, v2_ci = evaluate(model, va_d_ids, va_d_len, t_ids, t_len, y_val)
    log(f"stage 2 val: MSE {v2_mse:.4f}  RMSE {v2_rmse:.4f}  CI {v2_ci:.4f}")

    # stage 3: score antiviral drugs against the COVID-19 target
    model.eval()
    with torch.no_grad():
        d_feat = model.drug_encoder(av_ids, av_len)
        p_feat = model.prot_encoder(cv_ids, cv_len)
        pred_pkd = model.pair_forward(d_feat, p_feat).numpy().ravel()
    return pred_pkd, v_ci


# --------------------------------------------------------------------------- #
# main
# --------------------------------------------------------------------------- #
def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--epochs", type=int, default=80)
    ap.add_argument("--finetune-epochs", type=int, default=0,
                    help="refit epochs on train+val (0 = auto = epochs/3)")
    ap.add_argument("--seeds", type=int, default=3, help="ensemble size")
    ap.add_argument("--threads", type=int, default=0)
    args = ap.parse_args()

    data = load_davis()
    av_names, av_smiles = load_antivirals()
    covid_seq = load_covid_target()

    all_smiles = data["drug_train"] + data["drug_val"] + av_smiles
    all_prots = data["target_seqs"] + [covid_seq]
    drug_lut = build_lut(all_smiles)
    prot_lut = build_lut(all_prots)
    n_drug_chars = len(drug_lut) + 2
    n_prot_chars = len(prot_lut) + 2

    print(f"DAVIS drugs: {len(data['drug_train'])} train / {len(data['drug_val'])} val "
          f"(split by drug); targets: {len(data['target_seqs'])}")
    print(f"antiviral drugs: {len(av_names)}; COVID-19 target length: {len(covid_seq)}")
    print(f"vocabularies: drug {n_drug_chars}, protein {n_prot_chars}")

    if args.threads > 0:
        torch.set_num_threads(args.threads)

    T = torch.as_tensor
    tr_d_ids, tr_d_len = encode(data["drug_train"], drug_lut, DRUG_MAX_LEN)
    va_d_ids, va_d_len = encode(data["drug_val"], drug_lut, DRUG_MAX_LEN)
    t_ids, t_len = encode(data["target_seqs"], prot_lut, PROT_MAX_LEN)
    av_ids, av_len = encode(av_smiles, drug_lut, DRUG_MAX_LEN)
    cv_ids, cv_len = encode([covid_seq], prot_lut, PROT_MAX_LEN)

    y_train = kd_to_pkd(data["aff_train"])       # (n_drugs, n_targets)
    y_val = kd_to_pkd(data["aff_val"])

    tensors = (T(tr_d_ids), T(tr_d_len), T(va_d_ids), T(va_d_len), T(t_ids), T(t_len),
               T(y_train), T(y_val), T(av_ids), T(av_len), T(cv_ids), T(cv_len))

    ft_epochs = args.finetune_epochs if args.finetune_epochs > 0 else max(args.epochs // 3, 5)

    preds, cis = [], []
    for s in range(args.seeds):
        pred_pkd, val_ci = run_once(s, tensors, n_drug_chars, n_prot_chars,
                                    args.epochs, ft_epochs, verbose=(s == 0))
        preds.append(pred_pkd)
        cis.append(val_ci)
        print(f"seed {s}: val CI {val_ci:.4f}")

    pred_pkd = np.mean(preds, axis=0)
    print(f"\nensemble of {args.seeds} models | mean val CI {np.mean(cis):.4f}")

    # ---------------- ranking + output -------------------------------------
    pred_kd = pkd_to_kd(pred_pkd)
    order = np.argsort(-pred_pkd, kind="stable")     # strongest binder first

    os.makedirs(os.path.dirname(OUT_FILE), exist_ok=True)
    with open(OUT_FILE, "w") as fh:
        for i in order:
            fh.write(av_names[i] + "\n")

    print("\nTop 15 predicted binders of the SARS-CoV-2 3CL protease:")
    for rank, i in enumerate(order[:15], start=1):
        print(f"  {rank:2d}. {av_names[i]:<30s} pKd {pred_pkd[i]:.3f}  "
              f"(Kd ~ {pred_kd[i]:.0f} nM)")
    print("\nWeakest 5:")
    for rank, i in enumerate(order[-5:], start=len(order) - 4):
        print(f"  {rank:3d}. {av_names[i]:<30s} pKd {pred_pkd[i]:.3f}  "
              f"(Kd ~ {pred_kd[i]:.0f} nM)")
    print(f"\nwrote {len(order)} ranked drugs -> {OUT_FILE}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
