#!/usr/bin/env python3
"""Train a graph convolutional network (GCN) to predict blood-brain barrier
permeability (logBB) and write predictions for the test set.

The model is an descriptor-augmented graph convolutional network (with optional edge-type-aware messages)
implemented from scratch in PyTorch (no torch_geometric dependency). It performs
several layers of message passing over the molecular graph, pools atom
embeddings, and combines them with a small set of standard RDKit 2D molecular
descriptors before the regression head.

Usage:
    python pred_brain_blood_qsar.py
Output:
    pred_results/brain_blood_qsar.csv  (column: label)
"""

import argparse
import os
import random

import numpy as np
import pandas as pd
import torch
import torch.nn as nn
import torch.nn.functional as F
from rdkit import Chem, RDLogger
from rdkit.Chem import Descriptors, rdMolDescriptors
from sklearn.metrics import mean_absolute_error, mean_squared_error, r2_score
from sklearn.model_selection import KFold

RDLogger.DisableLog("rdApp.*")

ROOT = os.path.dirname(os.path.abspath(__file__))
DATA_DIR = os.path.join(ROOT, "benchmark", "datasets", "brain-blood")
TRAIN_SDF = os.path.join(DATA_DIR, "logBB.sdf")
TEST_SDF = os.path.join(DATA_DIR, "logBB_test.sdf")
OUT_CSV = os.path.join(ROOT, "pred_results", "brain_blood_qsar.csv")

NUM_EDGE_TYPES = 6  # single, double, triple, aromatic, other, self-loop


# ---------------------------------------------------------------------------
# Molecular graph featurisation
# ---------------------------------------------------------------------------
ELEMENTS = ["C", "N", "O", "S", "F", "Cl", "Br", "I", "P", "B", "Si", "Se"]


def atom_features(atom):
    """Return a fixed-length descriptor vector for an RDKit atom."""
    feats = []

    symbol = atom.GetSymbol()
    feats.extend([1.0 if symbol == e else 0.0 for e in ELEMENTS])
    feats.append(1.0 if symbol not in ELEMENTS else 0.0)

    deg = atom.GetDegree()
    feats.extend([1.0 if deg == d else 0.0 for d in range(6)])
    feats.append(1.0 if deg >= 6 else 0.0)

    nh = atom.GetTotalNumHs()
    feats.extend([1.0 if nh == h else 0.0 for h in range(5)])
    feats.append(1.0 if nh >= 5 else 0.0)

    charge = atom.GetFormalCharge()
    feats.extend([1.0 if charge == c else 0.0 for c in range(-2, 3)])
    feats.append(1.0 if charge < -2 or charge > 2 else 0.0)

    hyb = atom.GetHybridization()
    hyb_names = [
        Chem.rdchem.HybridizationType.SP,
        Chem.rdchem.HybridizationType.SP2,
        Chem.rdchem.HybridizationType.SP3,
        Chem.rdchem.HybridizationType.SP3D,
        Chem.rdchem.HybridizationType.SP3D2,
    ]
    feats.extend([1.0 if hyb == h else 0.0 for h in hyb_names])
    feats.append(1.0 if hyb not in hyb_names else 0.0)

    feats.append(float(atom.GetIsAromatic()))
    feats.append(float(atom.IsInRing()))
    feats.append(float(atom.GetChiralTag() != Chem.rdchem.ChiralType.CHI_UNSPECIFIED))
    feats.append(float(atom.GetTotalValence()) / 6.0)
    feats.append(atom.GetMass() / 100.0)

    return feats


def mol_descriptors(mol):
    """Small set of informative 2D physicochemical descriptors."""
    funcs = [
        Descriptors.MolWt,
        Descriptors.MolLogP,
        Descriptors.MolMR,
        Descriptors.TPSA,
        Descriptors.NumHDonors,
        Descriptors.NumHAcceptors,
        Descriptors.NumRotatableBonds,
        Descriptors.RingCount,
        Descriptors.NumAromaticRings,
        Descriptors.NumAliphaticRings,
        Descriptors.NumSaturatedRings,
        Descriptors.NumAromaticCarbocycles,
        Descriptors.NumAromaticHeterocycles,
        Descriptors.FractionCSP3,
        Descriptors.HeavyAtomCount,
        Descriptors.NHOHCount,
        Descriptors.NOCount,
        Descriptors.NumHeteroatoms,
        Descriptors.qed,
        rdMolDescriptors.CalcNumRings,
        rdMolDescriptors.CalcNumBridgeheadAtoms,
        rdMolDescriptors.CalcNumSpiroAtoms,
        rdMolDescriptors.CalcNumHBA,
        rdMolDescriptors.CalcNumHBD,
        rdMolDescriptors.CalcNumRotatableBonds,
    ]
    vals = []
    for fn in funcs:
        try:
            vals.append(float(fn(mol)))
        except Exception:
            vals.append(0.0)
    return vals


def bond_type_id(bond):
    bt = bond.GetBondType()
    if bt == Chem.rdchem.BondType.SINGLE:
        return 0
    if bt == Chem.rdchem.BondType.DOUBLE:
        return 1
    if bt == Chem.rdchem.BondType.TRIPLE:
        return 2
    if bt == Chem.rdchem.BondType.AROMATIC:
        return 3
    return 4


def mol_to_graph(mol):
    """Convert an RDKit mol into node features and a normalised adjacency."""
    atoms = list(mol.GetAtoms())
    n = len(atoms)
    if n == 0:
        return None

    x = torch.tensor([atom_features(a) for a in atoms], dtype=torch.float32)

    src, dst, etype = [], [], []
    for bond in mol.GetBonds():
        i = bond.GetBeginAtomIdx()
        j = bond.GetEndAtomIdx()
        t = bond_type_id(bond)
        src.extend([i, j])
        dst.extend([j, i])
        etype.extend([t, t])

    for i in range(n):  # self loops
        src.append(i)
        dst.append(i)
        etype.append(5)

    src = torch.tensor(src, dtype=torch.long)
    dst = torch.tensor(dst, dtype=torch.long)
    edge_type = torch.tensor(etype, dtype=torch.long)

    # Symmetric normalisation D^{-1/2} A D^{-1/2}
    deg = torch.zeros(n, dtype=torch.float32)
    deg.index_add_(0, dst, torch.ones_like(src, dtype=torch.float32))
    deg_inv_sqrt = deg.pow(-0.5)
    deg_inv_sqrt[torch.isinf(deg_inv_sqrt)] = 0.0
    edge_weight = deg_inv_sqrt[dst] * deg_inv_sqrt[src]

    edge_index = torch.stack([src, dst], dim=0)
    desc = torch.tensor(mol_descriptors(mol), dtype=torch.float32)
    return {
        "x": x,
        "edge_index": edge_index,
        "edge_weight": edge_weight,
        "edge_type": edge_type,
        "desc_raw": desc,
    }


def read_sdf(path, require_target=True):
    graphs, targets, names = [], [], []
    suppl = Chem.SDMolSupplier(path, removeHs=False)
    for mol in suppl:
        if mol is None:
            continue
        graph = mol_to_graph(mol)
        if graph is None:
            continue
        graphs.append(graph)
        names.append(mol.GetProp("_Name") if mol.HasProp("_Name") else str(len(names)))
        if require_target:
            targets.append(float(mol.GetProp("logBB")))
    return graphs, np.asarray(targets, dtype=np.float32), names


def set_descriptor_scaling(train_graphs, train_idx, other_graphs=()):
    """Standardise descriptors using statistics from the training subset."""
    desc_mat = torch.stack([g["desc_raw"] for g in train_graphs], dim=0)
    fit = desc_mat[train_idx]
    mean = fit.mean(dim=0)
    std = fit.std(dim=0, unbiased=False)
    std = torch.where(std < 1e-6, torch.ones_like(std), std)
    for g in list(train_graphs) + list(other_graphs):
        g["desc"] = ((g["desc_raw"] - mean) / std).clamp(-8.0, 8.0)


def collate(graphs, indices, use_desc=True):
    """Combine a list of molecular graphs into one disconnected graph batch."""
    xs, eis, ews, ets, batch, descs = [], [], [], [], [], []
    offset = 0
    for bi, idx in enumerate(indices):
        g = graphs[idx]
        xs.append(g["x"])
        eis.append(g["edge_index"] + offset)
        ews.append(g["edge_weight"])
        ets.append(g["edge_type"])
        batch.append(torch.full((g["x"].shape[0],), bi, dtype=torch.long))
        if use_desc:
            descs.append(g["desc"])
        offset += g["x"].shape[0]
    desc = torch.stack(descs, dim=0) if descs else torch.zeros((len(indices), 0))
    return (
        torch.cat(xs, dim=0),
        torch.cat(eis, dim=1),
        torch.cat(ews, dim=0),
        torch.cat(ets, dim=0),
        torch.cat(batch, dim=0),
        desc,
        len(indices),
    )


# ---------------------------------------------------------------------------
# Graph convolutional network
# ---------------------------------------------------------------------------
class GCNConv(nn.Module):
    """Graph convolution with edge-type-aware messages: H' = A_norm (H W + E)."""

    def __init__(self, in_dim, out_dim, num_edge_types=NUM_EDGE_TYPES,
                 edge_aware=True):
        super().__init__()
        self.edge_aware = edge_aware
        self.linear = nn.Linear(in_dim, out_dim, bias=False)
        self.bias = nn.Parameter(torch.zeros(out_dim))
        if edge_aware:
            self.edge_embedding = nn.Embedding(num_edge_types, out_dim)
            nn.init.normal_(self.edge_embedding.weight, mean=0.0, std=0.02)

    def forward(self, x, edge_index, edge_weight, edge_type):
        src, dst = edge_index[0], edge_index[1]
        h = self.linear(x)
        messages = h[src]
        if self.edge_aware:
            messages = messages + self.edge_embedding(edge_type)
        out = torch.zeros_like(h)
        out.index_add_(0, dst, messages * edge_weight.unsqueeze(-1))
        return out + self.bias


class MolecularGCN(nn.Module):
    def __init__(self, in_dim, desc_dim=0, hidden=64, num_layers=3,
                 dropout=0.1, edge_aware=True):
        super().__init__()
        self.dropout = dropout
        dims = [in_dim] + [hidden] * num_layers
        self.convs = nn.ModuleList(
            [
                GCNConv(dims[i], dims[i + 1], edge_aware=edge_aware)
                for i in range(num_layers)
            ]
        )
        self.bns = nn.ModuleList(
            [nn.BatchNorm1d(hidden) for _ in range(num_layers)]
        )
        head_in = hidden * 3 + desc_dim
        self.head = nn.Sequential(
            nn.Linear(head_in, hidden),
            nn.ReLU(),
            nn.Dropout(dropout),
            nn.Linear(hidden, hidden // 2),
            nn.ReLU(),
            nn.Linear(hidden // 2, 1),
        )

    def forward(self, x, edge_index, edge_weight, edge_type, batch, desc,
                num_graphs):
        h = x
        for i, (conv, bn) in enumerate(zip(self.convs, self.bns)):
            h = conv(h, edge_index, edge_weight, edge_type)
            h = bn(h)
            if i < len(self.convs) - 1:
                h = F.relu(h)
                h = F.dropout(h, p=self.dropout, training=self.training)
        h = F.relu(h)

        sum_pool = torch.zeros(
            (num_graphs, h.shape[1]), dtype=h.dtype, device=h.device
        )
        sum_pool.index_add_(0, batch, h)
        counts = torch.bincount(batch, minlength=num_graphs).float().unsqueeze(1)
        mean_pool = sum_pool / counts.clamp(min=1.0)
        max_pool = torch.full(
            (num_graphs, h.shape[1]), -1e9, dtype=h.dtype, device=h.device
        )
        max_pool.scatter_reduce_(
            0,
            batch.unsqueeze(1).expand(-1, h.shape[1]),
            h,
            reduce="amax",
            include_self=False,
        )
        parts = [sum_pool, mean_pool, max_pool]
        if desc.shape[1] > 0:
            parts.append(desc)
        pooled = torch.cat(parts, dim=1)
        return self.head(pooled).squeeze(-1)


# ---------------------------------------------------------------------------
# Training utilities
# ---------------------------------------------------------------------------
def set_seed(seed):
    random.seed(seed)
    np.random.seed(seed)
    torch.manual_seed(seed)


def predict(model, graphs, indices, batch_size=64, use_desc=True):
    model.eval()
    preds = []
    with torch.no_grad():
        for start in range(0, len(indices), batch_size):
            chunk = indices[start : start + batch_size]
            x, ei, ew, et, batch, desc, ng = collate(graphs, chunk, use_desc)
            preds.append(model(x, ei, ew, et, batch, desc, ng).cpu())
    return torch.cat(preds).numpy()


def train_model(graphs, targets_std, train_idx, val_idx=None, seed=0,
                epochs=300, patience=30, batch_size=64, lr=1e-3,
                hidden=64, num_layers=3, dropout=0.1, use_desc=True,
                edge_aware=True):
    set_seed(seed)
    desc_dim = graphs[0]["desc"].shape[0] if use_desc else 0
    model = MolecularGCN(
        graphs[0]["x"].shape[1],
        desc_dim=desc_dim,
        hidden=hidden,
        num_layers=num_layers,
        dropout=dropout,
        edge_aware=edge_aware,
    )
    optimizer = torch.optim.AdamW(model.parameters(), lr=lr, weight_decay=1e-4)
    scheduler = torch.optim.lr_scheduler.ReduceLROnPlateau(
        optimizer, mode="min", factor=0.5, patience=10, min_lr=1e-5
    )

    y_all = torch.tensor(targets_std, dtype=torch.float32)
    best_loss = float("inf")
    best_state = None
    best_epoch = epochs
    bad = 0
    rng = np.random.RandomState(seed)

    for epoch in range(1, epochs + 1):
        model.train()
        perm = rng.permutation(len(train_idx))
        train_shuffled = [train_idx[i] for i in perm]
        for start in range(0, len(train_shuffled), batch_size):
            chunk = train_shuffled[start : start + batch_size]
            if len(chunk) < 2:
                continue
            x, ei, ew, et, batch, desc, ng = collate(graphs, chunk, use_desc)
            y = y_all[chunk]
            optimizer.zero_grad()
            pred = model(x, ei, ew, et, batch, desc, ng)
            loss = F.mse_loss(pred, y)
            loss.backward()
            nn.utils.clip_grad_norm_(model.parameters(), 5.0)
            optimizer.step()

        if val_idx is not None:
            val_pred = predict(model, graphs, val_idx, batch_size, use_desc)
            val_loss = float(np.mean((val_pred - targets_std[val_idx]) ** 2))
            scheduler.step(val_loss)
            if val_loss < best_loss - 1e-5:
                best_loss = val_loss
                best_epoch = epoch
                best_state = {
                    k: v.detach().cpu().clone() for k, v in model.state_dict().items()
                }
                bad = 0
            else:
                bad += 1
                if bad >= patience:
                    break
        else:
            best_epoch = epoch

    if val_idx is not None and best_state is not None:
        model.load_state_dict(best_state)
    return model, best_epoch


def run_cv(train_graphs, train_targets, test_graphs, folds, seeds, args):
    n = len(train_graphs)
    oof_sum = np.zeros(n, dtype=np.float64)
    oof_count = np.zeros(n, dtype=np.float64)
    test_preds = []
    best_epochs = []
    use_desc = not args.no_desc
    edge_aware = args.edge_aware

    for seed in seeds:
        kf = KFold(n_splits=folds, shuffle=True, random_state=seed)
        for fold, (tr_idx, va_idx) in enumerate(kf.split(np.arange(n))):
            if use_desc:
                set_descriptor_scaling(train_graphs, tr_idx, test_graphs)

            mean = float(np.mean(train_targets[tr_idx]))
            std = float(np.std(train_targets[tr_idx]))
            std = std if std > 1e-6 else 1.0
            y_std = (train_targets - mean) / std

            model, best_epoch = train_model(
                train_graphs,
                y_std,
                list(tr_idx),
                list(va_idx),
                seed=seed * 100 + fold,
                epochs=args.epochs,
                patience=args.patience,
                batch_size=args.batch_size,
                lr=args.lr,
                hidden=args.hidden,
                num_layers=args.layers,
                dropout=args.dropout,
                use_desc=use_desc,
                edge_aware=edge_aware,
            )
            best_epochs.append(best_epoch)

            va_pred = predict(model, train_graphs, list(va_idx),
                              args.batch_size, use_desc) * std + mean
            oof_sum[va_idx] += va_pred
            oof_count[va_idx] += 1.0

            te_idx = list(range(len(test_graphs)))
            te_pred = predict(model, test_graphs, te_idx,
                              args.batch_size, use_desc) * std + mean
            test_preds.append(te_pred)
            print(
                f"  seed {seed} fold {fold}: best_epoch={best_epoch} "
                f"val_rmse={np.sqrt(np.mean((va_pred - train_targets[va_idx]) ** 2)):.4f}",
                flush=True,
            )

    oof = oof_sum / np.maximum(oof_count, 1.0)
    rmse = float(np.sqrt(mean_squared_error(train_targets, oof)))
    mae = float(mean_absolute_error(train_targets, oof))
    r2 = float(r2_score(train_targets, oof))
    print(f"CV (out-of-fold) -> RMSE: {rmse:.4f}  MAE: {mae:.4f}  R2: {r2:.4f}")
    return np.mean(test_preds, axis=0), best_epochs


def main():
    parser = argparse.ArgumentParser(description="Train GCN for logBB prediction")
    parser.add_argument("--folds", type=int, default=5)
    parser.add_argument("--seeds", type=int, default=3)
    parser.add_argument("--epochs", type=int, default=400)
    parser.add_argument("--patience", type=int, default=40)
    parser.add_argument("--batch-size", type=int, default=64)
    parser.add_argument("--lr", type=float, default=1e-3)
    parser.add_argument("--hidden", type=int, default=64)
    parser.add_argument("--layers", type=int, default=3)
    parser.add_argument("--dropout", type=float, default=0.1)
    parser.add_argument("--full-models", type=int, default=3)
    parser.add_argument("--no-desc", action="store_true")
    parser.add_argument("--edge-aware", action="store_true")
    args = parser.parse_args()

    torch.set_num_threads(max(1, min(4, os.cpu_count() or 1)))

    train_graphs, train_targets, _ = read_sdf(TRAIN_SDF, require_target=True)
    test_graphs, _, _ = read_sdf(TEST_SDF, require_target=False)
    use_desc = not args.no_desc
    if use_desc:
        set_descriptor_scaling(train_graphs, list(range(len(train_graphs))), test_graphs)
    else:
        for g in train_graphs + test_graphs:
            g["desc"] = torch.zeros(0)

    print(
        f"Loaded {len(train_graphs)} training molecules and "
        f"{len(test_graphs)} test molecules; "
        f"node feature dim = {train_graphs[0]['x'].shape[1]}, "
        f"descriptor dim = {train_graphs[0]['desc'].shape[0]}",
        flush=True,
    )

    seeds = list(range(args.seeds))
    cv_test_pred, best_epochs = run_cv(
        train_graphs, train_targets, test_graphs, args.folds, seeds, args
    )

    full_preds = []
    if args.full_models > 0:
        if use_desc:
            set_descriptor_scaling(
                train_graphs, list(range(len(train_graphs))), test_graphs
            )
        mean = float(np.mean(train_targets))
        std = float(np.std(train_targets))
        y_std = (train_targets - mean) / std
        fixed_epochs = max(20, int(round(float(np.mean(best_epochs)))))
        print(
            f"Training {args.full_models} full-data models for {fixed_epochs} epochs",
            flush=True,
        )
        all_idx = list(range(len(train_graphs)))
        te_idx = list(range(len(test_graphs)))
        for i in range(args.full_models):
            model, _ = train_model(
                train_graphs,
                y_std,
                all_idx,
                val_idx=None,
                seed=1000 + i,
                epochs=fixed_epochs,
                patience=args.patience,
                batch_size=args.batch_size,
                lr=args.lr,
                hidden=args.hidden,
                num_layers=args.layers,
                dropout=args.dropout,
                use_desc=use_desc,
                edge_aware=args.edge_aware,
            )
            pred = predict(model, test_graphs, te_idx,
                           args.batch_size, use_desc) * std + mean
            full_preds.append(pred)

    if full_preds:
        test_pred = 0.6 * cv_test_pred + 0.4 * np.mean(full_preds, axis=0)
    else:
        test_pred = cv_test_pred

    lo = float(np.min(train_targets)) - 0.25
    hi = float(np.max(train_targets)) + 0.25
    test_pred = np.clip(test_pred, lo, hi)

    os.makedirs(os.path.dirname(OUT_CSV), exist_ok=True)
    pd.DataFrame({"label": test_pred.astype(float)}).to_csv(OUT_CSV, index=False)
    print(f"Saved {len(test_pred)} predictions to {OUT_CSV}")
    print("First 10 predictions:", np.round(test_pred[:10], 4))


if __name__ == "__main__":
    main()
