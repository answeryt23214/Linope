#!/usr/bin/env python3
"""
Train a graph convolutional network (GCN) on the Tetrahymena pyriformis
aquatic-toxicity dataset (IGC50 endpoint) and visualize the atomic
contributions to the predicted activity of the provided test compound.

The implementation uses only PyTorch, RDKit, NumPy, Matplotlib and scikit-learn
(no torch_geometric dependency), so it is fully standalone.

Output:
    pred_results/aquatic_toxicity_qsar_vis.png
"""

from __future__ import annotations

import os
import random
from pathlib import Path

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
import torch
import torch.nn as nn
import torch.nn.functional as F
from matplotlib.colors import TwoSlopeNorm, to_rgb
from rdkit import Chem, RDLogger
from rdkit.Chem import AllChem
from sklearn.metrics import mean_absolute_error, r2_score
from sklearn.model_selection import train_test_split

RDLogger.DisableLog("rdApp.*")

# ---------------------------------------------------------------------------
# Paths
# ---------------------------------------------------------------------------
ROOT = Path(__file__).resolve().parent
DATASET_DIR_CANDIDATES = [
    ROOT / "benchmark" / "datasets" / "aquatic_toxicity",
    ROOT / "benchmark" / "datasets" / "aquatic_toxicity" / "aquatic_toxicity",
]
TRAIN_FILENAME = "Tetrahymena_pyriformis_OCHEM.sdf"
TEST_FILENAME = "Tetrahymena_pyriformis_OCHEM_test_ex.sdf"
OUTPUT_PATH = ROOT / "pred_results" / "aquatic_toxicity_qsar_vis.png"


def resolve_data_paths():
    for d in DATASET_DIR_CANDIDATES:
        train_path = d / TRAIN_FILENAME
        test_path = d / TEST_FILENAME
        if train_path.exists() and test_path.exists():
            return train_path, test_path
    # Last resort: search below the workspace root
    matches = list(ROOT.rglob(TRAIN_FILENAME))
    if matches:
        d = matches[0].parent
        return d / TRAIN_FILENAME, d / TEST_FILENAME
    raise FileNotFoundError(
        f"Could not locate {TRAIN_FILENAME} under {ROOT}. "
        "Expected it in benchmark/datasets/aquatic_toxicity/."
    )


# ---------------------------------------------------------------------------
# Featurization
# ---------------------------------------------------------------------------
ATOM_SYMBOLS = ["C", "N", "O", "F", "P", "S", "Cl", "Br", "I"]
HYBRIDIZATIONS = [
    Chem.rdchem.HybridizationType.SP,
    Chem.rdchem.HybridizationType.SP2,
    Chem.rdchem.HybridizationType.SP3,
    Chem.rdchem.HybridizationType.SP3D,
    Chem.rdchem.HybridizationType.SP3D2,
    Chem.rdchem.HybridizationType.UNSPECIFIED,
]
ATOM_FEATURE_DIM = len(ATOM_SYMBOLS) + 1 + 6 + 1 + len(HYBRIDIZATIONS) + 1 + 1 + 4 + 1
BOND_FEATURE_DIM = 6


def atom_features(atom):
    sym = atom.GetSymbol()
    feat = []
    feat.extend(1.0 if sym == s else 0.0 for s in ATOM_SYMBOLS)
    feat.append(0.0 if sym in ATOM_SYMBOLS else 1.0)  # other element

    deg = min(atom.GetDegree(), 5)
    feat.extend(1.0 if deg == d else 0.0 for d in range(6))

    feat.append(float(np.clip(atom.GetFormalCharge(), -2, 2)) / 2.0)

    hyb = atom.GetHybridization()
    feat.extend(1.0 if hyb == h else 0.0 for h in HYBRIDIZATIONS)

    feat.append(1.0 if atom.GetIsAromatic() else 0.0)
    feat.append(1.0 if atom.IsInRing() else 0.0)

    n_h = min(atom.GetTotalNumHs(), 3)
    feat.extend(1.0 if n_h == h else 0.0 for h in range(4))

    feat.append(float(atom.GetAtomicNum()) / 53.0)
    return feat


def bond_features(bond):
    bt = bond.GetBondType()
    feat = [
        1.0 if bt == Chem.rdchem.BondType.SINGLE else 0.0,
        1.0 if bt == Chem.rdchem.BondType.DOUBLE else 0.0,
        1.0 if bt == Chem.rdchem.BondType.TRIPLE else 0.0,
        1.0 if bt == Chem.rdchem.BondType.AROMATIC else 0.0,
        1.0 if bond.GetIsConjugated() else 0.0,
        1.0 if bond.IsInRing() else 0.0,
    ]
    return feat


def mol_to_graph(mol):
    """Convert an RDKit molecule to a PyTorch graph dictionary."""
    x = torch.tensor([atom_features(a) for a in mol.GetAtoms()], dtype=torch.float32)
    src, dst, edge_attr = [], [], []
    for bond in mol.GetBonds():
        u = bond.GetBeginAtomIdx()
        v = bond.GetEndAtomIdx()
        bf = bond_features(bond)
        src.extend([u, v])
        dst.extend([v, u])
        edge_attr.extend([bf, bf])
    if src:
        edge_index = torch.tensor([src, dst], dtype=torch.long)
        edge_attr = torch.tensor(edge_attr, dtype=torch.float32)
    else:
        edge_index = torch.empty((2, 0), dtype=torch.long)
        edge_attr = torch.empty((0, BOND_FEATURE_DIM), dtype=torch.float32)
    return {"x": x, "edge_index": edge_index, "edge_attr": edge_attr}


# ---------------------------------------------------------------------------
# Graph convolutional network with additive atomic readout
# ---------------------------------------------------------------------------
class GCNLayer(nn.Module):
    def __init__(self, hidden_dim, edge_dim, dropout=0.1):
        super().__init__()
        self.self_lin = nn.Linear(hidden_dim, hidden_dim)
        self.msg_lin = nn.Linear(hidden_dim, hidden_dim)
        self.edge_lin = nn.Linear(edge_dim, hidden_dim)
        self.norm = nn.LayerNorm(hidden_dim)
        self.dropout = nn.Dropout(dropout)

    def forward(self, x, edge_index, edge_attr):
        if edge_index.numel() == 0:
            agg = torch.zeros_like(x)
        else:
            src, dst = edge_index[0], edge_index[1]
            msg = self.msg_lin(x)[src] + self.edge_lin(edge_attr)
            agg = torch.zeros_like(x)
            agg.index_add_(0, dst, msg)
            deg = torch.zeros(x.size(0), dtype=x.dtype, device=x.device)
            deg.index_add_(0, dst, torch.ones(dst.size(0), dtype=x.dtype, device=x.device))
            agg = agg / deg.clamp(min=1.0).unsqueeze(-1)
        h = self.self_lin(x) + agg
        h = F.relu(self.norm(h))
        h = self.dropout(h)
        return x + h


class AdditiveGCN(nn.Module):
    """
    A GCN whose readout is an additive sum of per-atom scalar scores.
    This gives an exact, faithful decomposition of the molecular prediction
    into atomic contributions:  prediction = sum_i contribution_i + intercept.
    """

    def __init__(self, atom_dim, edge_dim, hidden_dim=128, num_layers=4, dropout=0.1):
        super().__init__()
        self.input_proj = nn.Sequential(
            nn.Linear(atom_dim, hidden_dim),
            nn.ReLU(),
            nn.Linear(hidden_dim, hidden_dim),
            nn.LayerNorm(hidden_dim),
        )
        self.layers = nn.ModuleList(
            [GCNLayer(hidden_dim, edge_dim, dropout=dropout) for _ in range(num_layers)]
        )
        self.atom_readout = nn.Sequential(
            nn.Linear(hidden_dim, hidden_dim),
            nn.ReLU(),
            nn.Linear(hidden_dim, 1),
        )
        self.intercept = nn.Parameter(torch.zeros(1))

    def forward(self, x, edge_index, edge_attr, batch, num_graphs):
        h = self.input_proj(x)
        for layer in self.layers:
            h = layer(h, edge_index, edge_attr)
        node_scores = self.atom_readout(h).squeeze(-1)  # scalar score per atom
        graph_sum = torch.zeros(num_graphs, dtype=x.dtype, device=x.device)
        graph_sum.index_add_(0, batch, node_scores)
        pred = graph_sum + self.intercept
        return pred, node_scores


# ---------------------------------------------------------------------------
# Batch collation and training
# ---------------------------------------------------------------------------
def collate(graphs, indices):
    xs, srcs, dsts, eas, batches, ys = [], [], [], [], [], []
    offset = 0
    for bi, gi in enumerate(indices):
        g = graphs[gi]
        n = g["x"].shape[0]
        xs.append(g["x"])
        srcs.append(g["edge_index"][0] + offset)
        dsts.append(g["edge_index"][1] + offset)
        eas.append(g["edge_attr"])
        batches.append(torch.full((n,), bi, dtype=torch.long))
        ys.append(g["y"])
        offset += n
    if srcs:
        edge_index = torch.stack([torch.cat(srcs), torch.cat(dsts)], dim=0)
        edge_attr = torch.cat(eas, dim=0)
    else:
        edge_index = torch.empty((2, 0), dtype=torch.long)
        edge_attr = torch.empty((0, BOND_FEATURE_DIM), dtype=torch.float32)
    return {
        "x": torch.cat(xs, dim=0),
        "edge_index": edge_index,
        "edge_attr": edge_attr,
        "batch": torch.cat(batches, dim=0),
        "num_graphs": len(indices),
        "y": torch.stack(ys, dim=0),
    }


def predict_dataset(model, graphs, indices, y_mean, y_std, batch_size=128):
    model.eval()
    preds = []
    with torch.no_grad():
        for start in range(0, len(indices), batch_size):
            batch_idx = indices[start:start + batch_size]
            batch = collate(graphs, batch_idx)
            pred_std, _ = model(
                batch["x"], batch["edge_index"], batch["edge_attr"],
                batch["batch"], batch["num_graphs"]
            )
            preds.append((pred_std * y_std + y_mean).cpu().numpy())
    return np.concatenate(preds)


def train_model(graphs, train_idx, val_idx, seed=42, epochs=240, batch_size=64,
                hidden_dim=128, num_layers=4, lr=2e-3, patience=40, verbose=True):
    torch.manual_seed(seed)
    np.random.seed(seed)
    random.seed(seed)

    y_train_raw = np.array([graphs[i]["y_raw"] for i in train_idx], dtype=np.float32)
    y_mean = float(y_train_raw.mean())
    y_std = float(y_train_raw.std() + 1e-8)

    for g in graphs:
        g["y"] = torch.tensor((g["y_raw"] - y_mean) / y_std, dtype=torch.float32)

    model = AdditiveGCN(
        atom_dim=ATOM_FEATURE_DIM,
        edge_dim=BOND_FEATURE_DIM,
        hidden_dim=hidden_dim,
        num_layers=num_layers,
        dropout=0.1,
    )
    optimizer = torch.optim.AdamW(model.parameters(), lr=lr, weight_decay=1e-4)
    scheduler = torch.optim.lr_scheduler.ReduceLROnPlateau(
        optimizer, mode="min", factor=0.5, patience=12, min_lr=1e-5
    )
    loss_fn = nn.MSELoss()

    best_val = float("inf")
    best_state = None
    bad_epochs = 0

    for epoch in range(1, epochs + 1):
        model.train()
        perm = np.random.permutation(train_idx)
        epoch_loss = 0.0
        n_seen = 0
        for start in range(0, len(perm), batch_size):
            batch_idx = perm[start:start + batch_size]
            batch = collate(graphs, batch_idx)
            optimizer.zero_grad()
            pred, _ = model(
                batch["x"], batch["edge_index"], batch["edge_attr"],
                batch["batch"], batch["num_graphs"]
            )
            loss = loss_fn(pred, batch["y"])
            loss.backward()
            torch.nn.utils.clip_grad_norm_(model.parameters(), 5.0)
            optimizer.step()
            epoch_loss += loss.item() * len(batch_idx)
            n_seen += len(batch_idx)
        epoch_loss /= max(n_seen, 1)

        model.eval()
        with torch.no_grad():
            val_batch = collate(graphs, val_idx)
            val_pred_std, _ = model(
                val_batch["x"], val_batch["edge_index"], val_batch["edge_attr"],
                val_batch["batch"], val_batch["num_graphs"]
            )
            val_loss = loss_fn(val_pred_std, val_batch["y"]).item()
        scheduler.step(val_loss)

        if val_loss < best_val - 1e-4:
            best_val = val_loss
            best_state = {k: v.detach().clone() for k, v in model.state_dict().items()}
            bad_epochs = 0
        else:
            bad_epochs += 1
        if verbose and (epoch % 30 == 0 or epoch == 1):
            print(f"Epoch {epoch:3d} | train MSE(std)={epoch_loss:.4f} | val MSE(std)={val_loss:.4f}")
        if bad_epochs >= patience:
            if verbose:
                print(f"Early stopping at epoch {epoch} (best val MSE={best_val:.4f})")
            break

    if best_state is not None:
        model.load_state_dict(best_state)
    return model, y_mean, y_std, best_val


# ---------------------------------------------------------------------------
# Visualization
# ---------------------------------------------------------------------------
def ensure_2d_coords(mol):
    if mol.GetNumConformers() == 0:
        AllChem.Compute2DCoords(mol)
    conf = mol.GetConformer()
    if abs(conf.GetAtomPosition(0).z) > 1e-6:
        AllChem.Compute2DCoords(mol)
        conf = mol.GetConformer()
    return np.array(
        [[conf.GetAtomPosition(i).x, conf.GetAtomPosition(i).y]
         for i in range(mol.GetNumAtoms())],
        dtype=float,
    )


def draw_bond(ax, p1, p2, bond, offset):
    vec = p2 - p1
    length = np.linalg.norm(vec)
    if length < 1e-9:
        return
    perp = np.array([-vec[1], vec[0]]) / length
    bt = bond.GetBondType()
    if bond.GetIsAromatic():
        ax.plot([p1[0], p2[0]], [p1[1], p2[1]], color="#222222", lw=2.0, zorder=1)
        q1, q2 = p1 + perp * offset * 0.55, p2 + perp * offset * 0.55
        ax.plot([q1[0], q2[0]], [q1[1], q2[1]], color="#222222", lw=1.3,
                ls=(0, (3, 2)), zorder=1)
    elif bt == Chem.rdchem.BondType.DOUBLE:
        for sign in (-1, 1):
            q1, q2 = p1 + sign * perp * offset, p2 + sign * perp * offset
            ax.plot([q1[0], q2[0]], [q1[1], q2[1]], color="#222222", lw=2.0, zorder=1)
    elif bt == Chem.rdchem.BondType.TRIPLE:
        for mult in (-1, 0, 1):
            q1, q2 = p1 + mult * perp * offset, p2 + mult * perp * offset
            ax.plot([q1[0], q2[0]], [q1[1], q2[1]], color="#222222", lw=2.0, zorder=1)
    else:
        ax.plot([p1[0], p2[0]], [p1[1], p2[1]], color="#222222", lw=2.0, zorder=1)


def draw_molecular_contributions(ax, mol, contributions, cmap, norm):
    coords = ensure_2d_coords(mol)
    span = max(np.ptp(coords[:, 0]), np.ptp(coords[:, 1]), 1.0)
    bond_offset = span * 0.035

    for bond in mol.GetBonds():
        u = bond.GetBeginAtomIdx()
        v = bond.GetEndAtomIdx()
        draw_bond(ax, coords[u], coords[v], bond, bond_offset)

    colors = [cmap(norm(c)) for c in contributions]
    # Draw larger circles first so smaller/highlighted atoms stay visible
    ax.scatter(
        coords[:, 0], coords[:, 1],
        s=1500, c=colors, edgecolors="#111111", linewidths=1.8, zorder=3
    )
    for i, atom in enumerate(mol.GetAtoms()):
        rgb = to_rgb(cmap(norm(contributions[i])))
        luminance = 0.299 * rgb[0] + 0.587 * rgb[1] + 0.114 * rgb[2]
        text_color = "white" if luminance < 0.45 else "#111111"
        sym = atom.GetSymbol()
        label = f"{sym}\n{contributions[i]:+.2f}"
        fontsize = 9.5 if len(sym) == 1 else 8.3
        ax.text(
            coords[i, 0], coords[i, 1], label,
            ha="center", va="center", fontsize=fontsize, fontweight="bold",
            color=text_color, zorder=4, linespacing=1.0,
        )

    pad = span * 0.22
    ax.set_xlim(coords[:, 0].min() - pad, coords[:, 0].max() + pad)
    ax.set_ylim(coords[:, 1].min() - pad, coords[:, 1].max() + pad)
    ax.set_aspect("equal")
    ax.axis("off")


def make_figure(mol, name, smiles, contributions, intercept_contrib, pred_value,
                exp_value, val_r2, val_mae, out_path):
    contributions = np.asarray(contributions, dtype=float)
    vmax = max(np.max(np.abs(contributions)), 1e-6) * 1.12
    norm = TwoSlopeNorm(vmin=-vmax, vcenter=0.0, vmax=vmax)
    cmap = plt.get_cmap("coolwarm")

    fig = plt.figure(figsize=(13.2, 6.2), dpi=300)
    gs = fig.add_gridspec(1, 2, width_ratios=[1.55, 1.0], wspace=0.14)
    ax_mol = fig.add_subplot(gs[0, 0])
    ax_bar = fig.add_subplot(gs[0, 1])

    fig.suptitle(
        f"Aquatic toxicity prediction and atomic contributions for {name}",
        fontsize=15.5, fontweight="bold", y=0.975,
    )
    exp_text = f"{exp_value:.3f}" if exp_value is not None else "n/a"
    subtitle = (
        f"SMILES: {smiles}   |   GCN predicted IGC50 = {pred_value:.3f}   |   "
        f"Experimental = {exp_text}   |   Val R$^2$ = {val_r2:.3f}, MAE = {val_mae:.3f}"
    )
    fig.text(0.5, 0.925, subtitle, ha="center", va="center", fontsize=9.8, color="#333333")

    draw_molecular_contributions(ax_mol, mol, contributions, cmap, norm)
    ax_mol.set_title("Atomic contributions mapped onto the molecular graph",
                     fontsize=11.5, fontweight="bold", pad=6)

    # Horizontal colorbar below the molecule
    sm = plt.cm.ScalarMappable(norm=norm, cmap=cmap)
    sm.set_array(contributions)
    cbar = fig.colorbar(
        sm, ax=ax_mol, orientation="horizontal", fraction=0.055, pad=0.03, aspect=35
    )
    cbar.set_label(
        "Atomic contribution to predicted IGC50 (positive = increases toxicity)",
        fontsize=9.3,
    )
    cbar.ax.tick_params(labelsize=8.5)

    # Right panel: per-atom contribution bar chart
    symbols = [a.GetSymbol() for a in mol.GetAtoms()]
    labels = [f"{s}{i}" for i, s in enumerate(symbols)]
    y_pos = np.arange(len(labels))
    bar_colors = [cmap(norm(c)) for c in contributions]
    bars = ax_bar.barh(
        y_pos, contributions, color=bar_colors,
        edgecolor="#111111", linewidth=0.9, height=0.68, zorder=3
    )
    ax_bar.axvline(0.0, color="#111111", linewidth=1.1, zorder=2)
    ax_bar.set_yticks(y_pos)
    ax_bar.set_yticklabels(labels, fontsize=10)
    ax_bar.invert_yaxis()
    ax_bar.set_xlabel("Contribution to predicted IGC50", fontsize=10)
    ax_bar.set_title("Per-atom contributions", fontsize=11.5, fontweight="bold", pad=8)
    ax_bar.grid(axis="x", linestyle=":", alpha=0.5, zorder=0)
    ax_bar.set_axisbelow(True)

    pad_x = 0.28 * max(np.ptp(contributions), vmax)
    ax_bar.set_xlim(min(contributions.min(), 0) - pad_x,
                    max(contributions.max(), 0) + pad_x)
    for bar, c in zip(bars, contributions):
        x_end = bar.get_width()
        ha = "left" if x_end >= 0 else "right"
        offset = 0.015 * ax_bar.get_xlim()[1] if x_end >= 0 else 0.015 * ax_bar.get_xlim()[0]
        # keep offset sign positive along outward direction
        delta = abs(0.018 * (ax_bar.get_xlim()[1] - ax_bar.get_xlim()[0]))
        x_text = x_end + delta if x_end >= 0 else x_end - delta
        ax_bar.text(
            x_text, bar.get_y() + bar.get_height() / 2.0,
            f"{c:+.3f}", va="center", ha=ha, fontsize=9, color="#222222"
        )

    footer = (
        f"Additive GCN node readout: sum of atomic contributions "
        f"({contributions.sum():+.3f}) + intercept ({intercept_contrib:+.3f}) = "
        f"predicted IGC50 ({pred_value:.3f})."
    )
    fig.text(0.5, 0.018, footer, ha="center", va="bottom", fontsize=8.8, color="#444444")

    fig.subplots_adjust(left=0.035, right=0.975, top=0.865, bottom=0.145)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(out_path, dpi=300, facecolor="white")
    plt.close(fig)


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------
def main():
    torch.manual_seed(42)
    np.random.seed(42)
    random.seed(42)
    torch.set_num_threads(min(4, os.cpu_count() or 1))

    train_path, test_path = resolve_data_paths()
    print(f"Training data: {train_path}")
    print(f"Test example:  {test_path}")

    # Load training data
    suppl = Chem.SDMolSupplier(str(train_path), removeHs=False, sanitize=True)
    graphs = []
    for mol in suppl:
        if mol is None:
            continue
        if not mol.HasProp("IGC50"):
            continue
        try:
            y = float(mol.GetProp("IGC50"))
        except ValueError:
            continue
        g = mol_to_graph(mol)
        g["y_raw"] = y
        g["smiles"] = Chem.MolToSmiles(Chem.RemoveHs(mol))
        g["name"] = mol.GetProp("Name") if mol.HasProp("Name") else ""
        graphs.append(g)
    print(f"Loaded {len(graphs)} valid compounds with IGC50 labels.")
    if len(graphs) < 50:
        raise RuntimeError("Too few molecules loaded; check the dataset path.")

    # Split train/validation
    idx_all = np.arange(len(graphs))
    train_idx, val_idx = train_test_split(idx_all, test_size=0.15, random_state=42)
    train_idx = train_idx.tolist()
    val_idx = val_idx.tolist()
    print(f"Train: {len(train_idx)} | Validation: {len(val_idx)}")

    model, y_mean, y_std, best_val_loss = train_model(
        graphs, train_idx, val_idx, seed=42
    )

    # Validation metrics in original IGC50 units
    y_val_true = np.array([graphs[i]["y_raw"] for i in val_idx])
    y_val_pred = predict_dataset(model, graphs, val_idx, y_mean, y_std)
    val_r2 = r2_score(y_val_true, y_val_pred)
    val_mae = mean_absolute_error(y_val_true, y_val_pred)
    y_train_true = np.array([graphs[i]["y_raw"] for i in train_idx])
    y_train_pred = predict_dataset(model, graphs, train_idx, y_mean, y_std)
    print(f"Validation R2 = {val_r2:.4f} | MAE = {val_mae:.4f} | "
          f"Train R2 = {r2_score(y_train_true, y_train_pred):.4f}")
    print(f"Best validation MSE (standardized) = {best_val_loss:.4f}")

    # Load test example
    test_mol = next(m for m in Chem.SDMolSupplier(str(test_path), removeHs=False) if m is not None)
    test_graph = mol_to_graph(test_mol)
    test_graph["y_raw"] = 0.0
    test_graph["smiles"] = Chem.MolToSmiles(Chem.RemoveHs(test_mol))
    test_name = test_mol.GetProp("Name") if test_mol.HasProp("Name") else "test compound"
    exp_value = None
    if test_mol.HasProp("IGC50"):
        try:
            exp_value = float(test_mol.GetProp("IGC50"))
        except ValueError:
            pass

    # Predict and retrieve atomic contributions
    model.eval()
    x = test_graph["x"]
    edge_index = test_graph["edge_index"]
    edge_attr = test_graph["edge_attr"]
    batch = torch.zeros(x.size(0), dtype=torch.long)
    with torch.no_grad():
        pred_std, node_scores = model(x, edge_index, edge_attr, batch, 1)
        pred_value = float(pred_std.item() * y_std + y_mean)
        atom_contrib = node_scores.cpu().numpy() * y_std  # original IGC50 units
        intercept_contrib = float(model.intercept.item() * y_std + y_mean)

    print(f"\nTest compound: {test_name}  ({test_graph['smiles']})")
    if exp_value is not None:
        print(f"Experimental IGC50: {exp_value:.3f}")
    print(f"Predicted IGC50:    {pred_value:.3f}")
    print("Atomic contributions (IGC50 units):")
    for i, a in enumerate(test_mol.GetAtoms()):
        print(f"  atom {i:2d} ({a.GetSymbol():2s}): {atom_contrib[i]:+.4f}")
    print(f"  intercept: {intercept_contrib:+.4f}")
    print(f"  sum(atom) + intercept = {atom_contrib.sum() + intercept_contrib:.4f}")

    # Save visualization
    make_figure(
        mol=test_mol,
        name=test_name,
        smiles=test_graph["smiles"],
        contributions=atom_contrib,
        intercept_contrib=intercept_contrib,
        pred_value=pred_value,
        exp_value=exp_value,
        val_r2=val_r2,
        val_mae=val_mae,
        out_path=OUTPUT_PATH,
    )
    print(f"\nSaved figure to: {OUTPUT_PATH}")


if __name__ == "__main__":
    main()
