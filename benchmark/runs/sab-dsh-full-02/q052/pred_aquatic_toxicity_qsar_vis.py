#!/usr/bin/env python3
"""
Train a graph convolutional network (GCN) from scratch on the Tetrahymena
pyriformis aquatic-toxicity dataset and visualize the atomic contributions of
the supplied test molecule to its predicted activity.

The program is fully standalone: it only requires numpy, matplotlib and torch
(no RDKit / torch_geometric / networkx needed) and includes its own SD-file
parser and molecular graph featurizer.
"""

from __future__ import annotations

import copy
import itertools
import math
import random
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, List, Tuple

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
import torch
import torch.nn as nn
import torch.nn.functional as F
from matplotlib.colors import TwoSlopeNorm
from matplotlib.patches import Circle, FancyBboxPatch
from torch.utils.data import DataLoader, Dataset


# ---------------------------------------------------------------------------
# Paths
# ---------------------------------------------------------------------------
ROOT = Path(__file__).resolve().parent
DATA_DIR = ROOT / "benchmark" / "datasets" / "aquatic_toxicity"
TRAIN_SDF = DATA_DIR / "Tetrahymena_pyriformis_OCHEM.sdf"
TEST_SDF = DATA_DIR / "Tetrahymena_pyriformis_OCHEM_test_ex.sdf"
OUT_DIR = ROOT / "pred_results"
OUT_FIG = OUT_DIR / "aquatic_toxicity_qsar_vis.png"

SEED = 42


# ---------------------------------------------------------------------------
# Minimal V2000 SD-file parser
# ---------------------------------------------------------------------------
@dataclass
class Molecule:
    name: str = ""
    atoms: List[dict] = field(default_factory=list)   # symbol, x, y, z, charge
    bonds: List[Tuple[int, int, int]] = field(default_factory=list)  # i,j,order
    props: Dict[str, str] = field(default_factory=dict)

    @property
    def target(self) -> float | None:
        for key in ("IGC50", "igc50", "activity", "y"):
            if key in self.props:
                try:
                    return float(self.props[key].strip().split()[0])
                except (ValueError, IndexError):
                    pass
        return None


def _parse_sdf_blocks(text: str) -> List[Molecule]:
    mols: List[Molecule] = []
    for block in text.split("$$$$"):
        if not block.strip():
            continue
        lines = block.splitlines()
        # Locate the V2000 counts line.
        counts_idx = None
        for i in range(min(10, len(lines))):
            if "V2000" in lines[i]:
                counts_idx = i
                break
        if counts_idx is None:
            continue
        counts = lines[counts_idx]
        try:
            n_atoms = int(counts[0:3])
            n_bonds = int(counts[3:6])
        except (ValueError, IndexError):
            continue

        mol = Molecule()
        if counts_idx > 0:
            # The title line is usually the first non-empty line of the block.
            for l in lines[:counts_idx]:
                if l.strip():
                    mol.name = l.strip()
                    break

        atom_lines = lines[counts_idx + 1: counts_idx + 1 + n_atoms]
        for l in atom_lines:
            if len(l) < 34:
                parts = l.split()
                if len(parts) < 4:
                    continue
                x, y, z = float(parts[0]), float(parts[1]), float(parts[2])
                sym = parts[3]
            else:
                try:
                    x = float(l[0:10])
                    y = float(l[10:20])
                    z = float(l[20:30])
                except ValueError:
                    parts = l.split()
                    x, y, z = float(parts[0]), float(parts[1]), float(parts[2])
                sym = l[31:34].strip()
            mol.atoms.append({"symbol": sym.capitalize(), "x": x, "y": y, "z": z, "charge": 0})

        bond_lines = lines[counts_idx + 1 + n_atoms: counts_idx + 1 + n_atoms + n_bonds]
        for l in bond_lines:
            try:
                a = int(l[0:3]) - 1
                b = int(l[3:6]) - 1
                order = int(l[6:9]) if len(l) >= 9 else int(l.split()[2])
            except (ValueError, IndexError):
                parts = l.split()
                if len(parts) < 3:
                    continue
                a, b, order = int(parts[0]) - 1, int(parts[1]) - 1, int(parts[2])
            if 0 <= a < n_atoms and 0 <= b < n_atoms:
                mol.bonds.append((a, b, order))

        # Parse property blocks (M  CHG lines and > <PROP> fields).
        for l in lines[counts_idx + 1 + n_atoms + n_bonds:]:
            if l.startswith("M  CHG"):
                toks = l.split()
                try:
                    n_pairs = int(toks[2])
                    vals = toks[3:]
                    for k in range(min(n_pairs, len(vals) // 2)):
                        idx = int(vals[2 * k]) - 1
                        chg = int(vals[2 * k + 1])
                        if 0 <= idx < n_atoms:
                            mol.atoms[idx]["charge"] = chg
                except (ValueError, IndexError):
                    pass

        i = 0
        while i < len(lines):
            l = lines[i]
            m = re.match(r"^>\s*<([^>]+)>", l.strip())
            if m:
                key = m.group(1).strip()
                vals: List[str] = []
                j = i + 1
                while j < len(lines):
                    if lines[j].strip() == "" or lines[j].lstrip().startswith(">"):
                        break
                    vals.append(lines[j].strip())
                    j += 1
                mol.props[key] = " ".join(vals).strip()
                i = j
            else:
                i += 1
        if mol.props.get("Name"):
            mol.name = mol.props["Name"]
        mols.append(mol)
    return mols


def read_sdf(path: Path) -> List[Molecule]:
    return _parse_sdf_blocks(path.read_text(encoding="utf-8", errors="ignore"))


# ---------------------------------------------------------------------------
# Molecular graph featurization
# ---------------------------------------------------------------------------
ELEMENTS = ["C", "N", "O", "S", "P", "F", "Cl", "Br", "I"]
ELEM_TO_IDX = {e: i for i, e in enumerate(ELEMENTS)}
N_ELEM_FEATURES = len(ELEMENTS) + 1  # + other
N_BOND_RELATIONS = 8  # bond order {1,2,3,other} x ring flag {0,1}


def _ring_bonds(n_atoms: int, bonds: List[Tuple[int, int, int]]) -> List[bool]:
    """A bond is in a ring iff its endpoints remain connected without it."""
    adj: List[List[Tuple[int, int]]] = [[] for _ in range(n_atoms)]
    for bi, (a, b, _) in enumerate(bonds):
        adj[a].append((b, bi))
        adj[b].append((a, bi))
    flags = [False] * len(bonds)
    for bi, (a, b, _) in enumerate(bonds):
        stack = [a]
        seen = {a}
        while stack:
            u = stack.pop()
            for v, bj in adj[u]:
                if bj == bi:
                    continue
                if v == b:
                    flags[bi] = True
                    stack.clear()
                    break
                if v not in seen:
                    seen.add(v)
                    stack.append(v)
            if flags[bi]:
                break
    return flags


def _implicit_h(symbol: str, bond_order_sum: float, charge: int) -> int:
    valences = {
        "C": [4], "N": [3, 5], "O": [2], "S": [2, 4, 6], "P": [3, 5],
        "F": [1], "Cl": [1], "Br": [1], "I": [1], "B": [3], "Si": [4],
    }
    if symbol == "N" and charge > 0:
        vals = [4]
    elif symbol == "O" and charge < 0:
        vals = [1]
    elif symbol == "O" and charge > 0:
        vals = [3]
    elif symbol == "C" and charge < 0:
        vals = [3]
    else:
        vals = valences.get(symbol, [4 if symbol != "H" else 1])
    chosen = None
    for v in vals:
        if v >= bond_order_sum - 1e-6:
            chosen = v
            break
    if chosen is None:
        chosen = max(vals)
    return max(0, int(round(chosen - bond_order_sum)))


def _atom_features(mol: Molecule) -> np.ndarray:
    n = len(mol.atoms)
    ring_flags = _ring_bonds(n, mol.bonds)
    in_ring = [False] * n
    for flag, (a, b, _) in zip(ring_flags, mol.bonds):
        if flag:
            in_ring[a] = True
            in_ring[b] = True

    heavy_degree = [0] * n
    bond_order_sum = [0.0] * n
    max_order = [0] * n
    for a, b, order in mol.bonds:
        heavy_degree[a] += 1
        heavy_degree[b] += 1
        bond_order_sum[a] += order
        bond_order_sum[b] += order
        max_order[a] = max(max_order[a], order)
        max_order[b] = max(max_order[b], order)

    feats: List[np.ndarray] = []
    for i, atom in enumerate(mol.atoms):
        sym = atom["symbol"]
        f = np.zeros(
            N_ELEM_FEATURES + 6 + 5 + 5 + 3 + 1 + 1, dtype=np.float32
        )
        p = 0
        # Element one-hot (9 known + other)
        if sym in ELEM_TO_IDX:
            f[p + ELEM_TO_IDX[sym]] = 1.0
        else:
            f[p + len(ELEMENTS)] = 1.0
        p += N_ELEM_FEATURES
        # Heavy-atom degree one-hot (0..5+)
        f[p + min(heavy_degree[i], 5)] = 1.0
        p += 6
        # Formal charge one-hot (-2,-1,0,+1,+2)
        chg = int(atom.get("charge", 0))
        f[p + max(0, min(chg + 2, 4))] = 1.0
        p += 5
        # Implicit hydrogens one-hot (0..4+)
        h = _implicit_h(sym, bond_order_sum[i], chg)
        f[p + min(h, 4)] = 1.0
        p += 5
        # Hybridization: sp, sp2, sp3
        mo = max_order[i]
        if mo >= 3:
            hyb = 0
        elif mo == 2:
            hyb = 1
        else:
            hyb = 2
        f[p + hyb] = 1.0
        p += 3
        # Ring membership
        f[p] = 1.0 if in_ring[i] else 0.0
        p += 1
        # Heteroatom flag
        f[p] = 0.0 if sym == "C" else 1.0
        feats.append(f)
    return np.stack(feats, axis=0)


def _adjacency(mol: Molecule) -> np.ndarray:
    n = len(mol.atoms)
    adj = np.zeros((N_BOND_RELATIONS, n, n), dtype=np.float32)
    ring_flags = _ring_bonds(n, mol.bonds)
    for flag, (a, b, order) in zip(ring_flags, mol.bonds):
        order_idx = {1: 0, 2: 1, 3: 2}.get(order, 3)
        rel = order_idx * 2 + (1 if flag else 0)
        adj[rel, a, b] = 1.0
        adj[rel, b, a] = 1.0
    return adj


@dataclass
class GraphSample:
    x: np.ndarray        # [N, F]
    adj: np.ndarray      # [R, N, N]
    y: float
    name: str


class MoleculeDataset(Dataset):
    def __init__(self, samples: List[GraphSample]):
        self.samples = samples

    def __len__(self) -> int:
        return len(self.samples)

    def __getitem__(self, idx: int) -> GraphSample:
        return self.samples[idx]


def collate_graphs(batch: List[GraphSample]):
    max_n = max(s.x.shape[0] for s in batch)
    bsz = len(batch)
    n_feat = batch[0].x.shape[1]
    x = np.zeros((bsz, max_n, n_feat), dtype=np.float32)
    adj = np.zeros((bsz, N_BOND_RELATIONS, max_n, max_n), dtype=np.float32)
    mask = np.zeros((bsz, max_n), dtype=np.float32)
    ys = np.zeros(bsz, dtype=np.float32)
    for i, s in enumerate(batch):
        n = s.x.shape[0]
        x[i, :n] = s.x
        adj[i, :, :n, :n] = s.adj
        mask[i, :n] = 1.0
        ys[i] = s.y
    return (
        torch.from_numpy(x),
        torch.from_numpy(adj),
        torch.from_numpy(mask),
        torch.from_numpy(ys),
    )


# ---------------------------------------------------------------------------
# Relational graph convolutional network
# ---------------------------------------------------------------------------
class RelationalGCN(nn.Module):
    def __init__(
        self,
        in_dim: int,
        hidden_dim: int = 64,
        num_layers: int = 3,
        n_relations: int = N_BOND_RELATIONS,
        dropout: float = 0.1,
    ):
        super().__init__()
        self.n_relations = n_relations
        self.dropout = dropout
        self.input_lin = nn.Linear(in_dim, hidden_dim)
        self.self_lins = nn.ModuleList(
            [nn.Linear(hidden_dim, hidden_dim) for _ in range(num_layers)]
        )
        self.rel_lins = nn.ModuleList(
            [
                nn.ModuleList(
                    [nn.Linear(hidden_dim, hidden_dim) for _ in range(n_relations)]
                )
                for _ in range(num_layers)
            ]
        )
        self.norms = nn.ModuleList(
            [nn.LayerNorm(hidden_dim) for _ in range(num_layers)]
        )
        self.readout = nn.Sequential(
            nn.Linear(hidden_dim * 3, hidden_dim),
            nn.ReLU(),
            nn.Dropout(dropout),
            nn.Linear(hidden_dim, 1),
        )

    def forward(self, x, adj, mask, node_mask=None, return_embedding=False):
        # node_mask optionally removes individual atoms (used for attributions).
        if node_mask is not None:
            mask = mask * node_mask
        mask_ = mask.unsqueeze(-1)  # [B, N, 1]
        x = x * mask_
        # Mask edges to/from inactive atoms.
        adj = adj * mask[:, None, :, None] * mask[:, None, None, :]

        h = F.relu(self.input_lin(x))
        h = h * mask_
        for layer_idx in range(len(self.self_lins)):
            out = self.self_lins[layer_idx](h)
            for r in range(self.n_relations):
                ar = adj[:, r]  # [B, N, N]
                deg = ar.sum(dim=-1, keepdim=True).clamp(min=1.0)
                agg = torch.bmm(ar, h) / deg
                out = out + self.rel_lins[layer_idx][r](agg)
            out = self.norms[layer_idx](out)
            h = F.relu(out) * mask_
            h = F.dropout(h, p=self.dropout, training=self.training)

        # Global readout: masked mean, sum and max pooling.
        denom = mask.sum(dim=1, keepdim=True).clamp(min=1.0)
        mean_pool = h.sum(dim=1) / denom
        sum_pool = h.sum(dim=1)
        max_pool = h.masked_fill(mask_.bool(), float("-inf")).max(dim=1).values
        # Guard against an all-masked graph (should not occur in practice).
        max_pool = torch.where(torch.isfinite(max_pool), max_pool, torch.zeros_like(max_pool))
        pooled = torch.cat([mean_pool, sum_pool, max_pool], dim=-1)
        out = self.readout(pooled).squeeze(-1)
        if return_embedding:
            return out, pooled, h
        return out


# ---------------------------------------------------------------------------
# Training / evaluation helpers
# ---------------------------------------------------------------------------
def make_split(n: int, seed: int = SEED):
    rng = np.random.RandomState(seed)
    idx = rng.permutation(n)
    n_train = int(0.8 * n)
    n_val = int(0.1 * n)
    return idx[:n_train], idx[n_train:n_train + n_val], idx[n_train + n_val:]


def evaluate(model, loader, y_mean, y_std, device):
    model.eval()
    preds, targets = [], []
    with torch.no_grad():
        for x, adj, mask, y in loader:
            x, adj, mask = x.to(device), adj.to(device), mask.to(device)
            p = model(x, adj, mask).cpu().numpy()
            preds.append(p)
            targets.append(y.numpy())
    preds = np.concatenate(preds) * y_std + y_mean
    targets = np.concatenate(targets)
    rmse = float(np.sqrt(np.mean((preds - targets) ** 2)))
    mae = float(np.mean(np.abs(preds - targets)))
    ss_res = np.sum((targets - preds) ** 2)
    ss_tot = np.sum((targets - targets.mean()) ** 2)
    r2 = float(1.0 - ss_res / ss_tot) if ss_tot > 0 else float("nan")
    return rmse, mae, r2, preds, targets


def train_model(train_samples, val_samples, test_samples, device):
    all_y = np.array([s.y for s in train_samples], dtype=np.float32)
    y_mean = float(all_y.mean())
    y_std = float(all_y.std() + 1e-8)

    train_ds = MoleculeDataset(train_samples)
    val_ds = MoleculeDataset(val_samples)
    test_ds = MoleculeDataset(test_samples)

    train_loader = DataLoader(
        train_ds, batch_size=64, shuffle=True, collate_fn=collate_graphs,
        generator=torch.Generator().manual_seed(SEED),
    )
    val_loader = DataLoader(val_ds, batch_size=128, shuffle=False, collate_fn=collate_graphs)
    test_loader = DataLoader(test_ds, batch_size=128, shuffle=False, collate_fn=collate_graphs)

    in_dim = train_samples[0].x.shape[1]
    model = RelationalGCN(in_dim=in_dim, hidden_dim=64, num_layers=3, dropout=0.1).to(device)
    optimizer = torch.optim.AdamW(model.parameters(), lr=1.5e-3, weight_decay=1e-4)
    scheduler = torch.optim.lr_scheduler.ReduceLROnPlateau(
        optimizer, mode="min", factor=0.5, patience=15
    )
    loss_fn = nn.HuberLoss(delta=1.0)

    best_val = float("inf")
    best_state = copy.deepcopy(model.state_dict())
    patience = 45
    bad_epochs = 0
    max_epochs = 300
    for epoch in range(1, max_epochs + 1):
        model.train()
        total_loss = 0.0
        n_batches = 0
        for x, adj, mask, y in train_loader:
            x, adj, mask = x.to(device), adj.to(device), mask.to(device)
            y_norm = (y.to(device) - y_mean) / y_std
            optimizer.zero_grad()
            pred = model(x, adj, mask)
            loss = loss_fn(pred, y_norm)
            loss.backward()
            torch.nn.utils.clip_grad_norm_(model.parameters(), 5.0)
            optimizer.step()
            total_loss += float(loss.item())
            n_batches += 1
        val_rmse_norm, _, _, _, _ = evaluate(model, val_loader, y_mean, y_std, device)
        val_rmse_norm /= y_std
        scheduler.step(val_rmse_norm)
        if val_rmse_norm < best_val - 1e-5:
            best_val = val_rmse_norm
            best_state = copy.deepcopy(model.state_dict())
            bad_epochs = 0
        else:
            bad_epochs += 1
        if epoch % 50 == 0 or epoch == 1:
            print(
                f"Epoch {epoch:3d} | train loss {total_loss / max(n_batches,1):.4f} "
                f"| val RMSE (norm) {val_rmse_norm:.4f}"
            )
        if bad_epochs >= patience:
            print(f"Early stopping at epoch {epoch} (best val RMSE {best_val * y_std:.4f})")
            break

    model.load_state_dict(best_state)
    model.eval()
    val_rmse, val_mae, val_r2, _, _ = evaluate(model, val_loader, y_mean, y_std, device)
    test_rmse, test_mae, test_r2, test_pred, test_true = evaluate(
        model, test_loader, y_mean, y_std, device
    )
    print(f"Validation: RMSE={val_rmse:.3f}, MAE={val_mae:.3f}, R2={val_r2:.3f}")
    print(f"Test:       RMSE={test_rmse:.3f}, MAE={test_mae:.3f}, R2={test_r2:.3f}")
    return model, y_mean, y_std


# ---------------------------------------------------------------------------
# Atomic attribution
# ---------------------------------------------------------------------------
def predict_molecule(model, sample: GraphSample, y_mean: float, y_std: float, device):
    x = torch.from_numpy(sample.x[None]).to(device)
    adj = torch.from_numpy(sample.adj[None]).to(device)
    mask = torch.ones((1, sample.x.shape[0]), dtype=torch.float32, device=device)
    model.eval()
    with torch.no_grad():
        p_norm = model(x, adj, mask).item()
    return p_norm * y_std + y_mean


def atomic_contributions(model, sample: GraphSample, y_mean: float, y_std: float, device):
    """Exact Shapley attribution over atoms for small molecules.

    The value of an active-atom subset is the model prediction obtained when
    all other atoms (and their incident bonds) are removed from the graph.
    Shapley values distribute the difference between the full-molecule
    prediction and the empty-graph prediction fairly among the atoms.
    For large molecules (> 12 atoms) a leave-one-out occlusion fallback is
    used to keep the computation tractable.
    """
    n = sample.x.shape[0]
    x = torch.from_numpy(sample.x[None]).to(device)
    adj = torch.from_numpy(sample.adj[None]).to(device)
    mask = torch.ones((1, n), dtype=torch.float32, device=device)
    model.eval()

    cache: Dict[int, float] = {}

    def value(active_bits: int) -> float:
        if active_bits in cache:
            return cache[active_bits]
        active_mask = torch.tensor(
            [[float((active_bits >> j) & 1) for j in range(n)]],
            dtype=torch.float32,
            device=device,
        )
        with torch.no_grad():
            v = model(x, adj, mask, node_mask=active_mask).item() * y_std + y_mean
        cache[active_bits] = v
        return v

    all_bits = (1 << n) - 1
    full_prediction = value(all_bits)
    contributions = np.zeros(n, dtype=np.float64)

    if n <= 12:
        fact_n = math.factorial(n)
        for i in range(n):
            other_indices = [j for j in range(n) if j != i]
            bit_i = 1 << i
            for r in range(n):
                weight = math.factorial(r) * math.factorial(n - 1 - r) / fact_n
                for subset in itertools.combinations(other_indices, r):
                    bits = 0
                    for j in subset:
                        bits |= 1 << j
                    contributions[i] += weight * (value(bits | bit_i) - value(bits))
    else:
        for i in range(n):
            contributions[i] = full_prediction - value(all_bits ^ (1 << i))
    return full_prediction, contributions


# ---------------------------------------------------------------------------
# Visualization
# ---------------------------------------------------------------------------
def _bond_line_offsets(order: int) -> List[float]:
    if order <= 1:
        return [0.0]
    if order == 2:
        return [-0.09, 0.09]
    if order == 3:
        return [-0.15, 0.0, 0.15]
    # Aromatic / unknown: draw one solid and one dashed-like parallel line.
    return [-0.08, 0.08]


def _annotation_position(
    i: int, coords: np.ndarray, atom_radius: float, span: float
) -> Tuple[float, float]:
    """Choose a free direction around atom i for its numeric label."""
    p = coords[i]
    best = None
    best_clearance = -1.0
    for k in range(12):
        angle = 2.0 * math.pi * k / 12
        dist = atom_radius * 1.75
        pos = p + np.array([math.cos(angle), math.sin(angle)]) * dist
        clearance = float("inf")
        for j in range(len(coords)):
            if j == i:
                continue
            clearance = min(clearance, float(np.linalg.norm(pos - coords[j])))
        if clearance > best_clearance:
            best_clearance = clearance
            best = pos
    if best is None:
        best = p + np.array([atom_radius, atom_radius])
    return float(best[0]), float(best[1])


def draw_atomic_contribution_figure(
    mol: Molecule,
    contributions: np.ndarray,
    prediction: float,
    save_path: Path,
):
    coords = np.array([[a["x"], a["y"]] for a in mol.atoms], dtype=float)
    # Center coordinates for a balanced drawing.
    coords = coords - coords.mean(axis=0, keepdims=True)
    span = max(
        float(np.ptp(coords[:, 0])) if len(coords) > 1 else 1.0,
        float(np.ptp(coords[:, 1])) if len(coords) > 1 else 1.0,
        1.0,
    )
    if span < 1e-6:
        span = 1.0

    max_abs = float(np.max(np.abs(contributions))) if len(contributions) else 1.0
    if max_abs < 1e-9:
        max_abs = 1.0
    norm = TwoSlopeNorm(vmin=-max_abs, vcenter=0.0, vmax=max_abs)
    cmap = plt.get_cmap("RdBu_r")  # blue = lowers activity, red = raises activity

    fig, ax = plt.subplots(figsize=(8.2, 7.2), dpi=200)
    ax.set_aspect("equal")
    ax.axis("off")

    # Draw bonds under the atom markers.
    for a, b, order in mol.bonds:
        p1, p2 = coords[a], coords[b]
        vec = p2 - p1
        length = np.linalg.norm(vec)
        if length < 1e-9:
            continue
        perp = np.array([-vec[1], vec[0]]) / length
        for off in _bond_line_offsets(order):
            q1 = p1 + perp * off * span
            q2 = p2 + perp * off * span
            ax.plot([q1[0], q2[0]], [q1[1], q2[1]], color="#333333",
                    lw=2.4, solid_capstyle="round", zorder=1)

    # Draw atom circles colored by contribution.
    atom_radius = 0.12 * span
    for i, atom in enumerate(mol.atoms):
        color = cmap(norm(contributions[i]))
        circle = Circle(
            coords[i], radius=atom_radius, facecolor=color,
            edgecolor="#111111", linewidth=1.8, zorder=3,
        )
        ax.add_patch(circle)
        # Choose readable label color based on background luminance.
        rgba = matplotlib.colors.to_rgba(color)
        lum = 0.299 * rgba[0] + 0.587 * rgba[1] + 0.114 * rgba[2]
        txt_color = "white" if lum < 0.48 else "black"
        label = atom["symbol"]
        fontsize = 14 if len(label) == 1 else 12
        ax.text(
            coords[i, 0], coords[i, 1], label,
            ha="center", va="center", fontsize=fontsize,
            fontweight="bold", color=txt_color, zorder=4,
        )

    # Add small contribution annotations next to each atom.
    for i, c in enumerate(contributions):
        lx, ly = _annotation_position(i, coords, atom_radius, span)
        ax.text(
            lx, ly,
            f"{c:+.3f}",
            ha="center", va="center", fontsize=8.5, color="#222222",
            zorder=5,
            bbox=dict(boxstyle="round,pad=0.18", fc="white", ec="none", alpha=0.75),
        )

    pad = 0.30 * span + atom_radius
    ax.set_xlim(coords[:, 0].min() - pad, coords[:, 0].max() + pad)
    ax.set_ylim(coords[:, 1].min() - pad, coords[:, 1].max() + pad)

    # Title and prediction summary.
    title = "GCN Atomic Contribution Map — Aquatic Toxicity"
    subtitle = mol.name if mol.name else "Test compound"
    ax.set_title(f"{title}\n{subtitle}", fontsize=13, fontweight="bold", pad=14)

    summary = (
        f"Predicted IGC50: {prediction:.3f}\n"
        f"Exact Shapley attribution (change in predicted activity upon adding atom)\n"
        f"Red: increases predicted activity   |   Blue: decreases predicted activity"
    )
    ax.text(
        0.5, -0.055, summary, transform=ax.transAxes, ha="center", va="top",
        fontsize=9, color="#222222",
        bbox=dict(boxstyle="round,pad=0.45", fc="#f7f7f7", ec="#cccccc", lw=0.8),
    )

    # Colorbar.
    sm = plt.cm.ScalarMappable(cmap=cmap, norm=norm)
    sm.set_array([])
    cbar = fig.colorbar(sm, ax=ax, orientation="vertical", fraction=0.045, pad=0.02)
    cbar.set_label("Atomic contribution to predicted IGC50", fontsize=9.5)
    cbar.ax.tick_params(labelsize=8.5)

    fig.subplots_adjust(left=0.03, right=0.88, top=0.86, bottom=0.16)
    save_path.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(save_path, dpi=220, bbox_inches="tight", facecolor="white")
    plt.close(fig)


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------
def main():
    random.seed(SEED)
    np.random.seed(SEED)
    torch.manual_seed(SEED)
    device = torch.device("cuda" if torch.cuda.is_available() else "cpu")

    print(f"Device: {device}")
    print(f"Reading training data from {TRAIN_SDF}")
    train_mols = read_sdf(TRAIN_SDF)
    samples = []
    for mol in train_mols:
        y = mol.target
        if y is None or len(mol.atoms) == 0 or not math.isfinite(y):
            continue
        samples.append(
            GraphSample(
                x=_atom_features(mol),
                adj=_adjacency(mol),
                y=float(y),
                name=mol.name,
            )
        )
    print(f"Loaded {len(samples)} labelled molecules.")

    tr_idx, va_idx, te_idx = make_split(len(samples), SEED)
    train_samples = [samples[i] for i in tr_idx]
    val_samples = [samples[i] for i in va_idx]
    test_samples = [samples[i] for i in te_idx]
    print(f"Split: train={len(train_samples)}, val={len(val_samples)}, test={len(test_samples)}")

    model, y_mean, y_std = train_model(train_samples, val_samples, test_samples, device)

    # Test example compound.
    print(f"Reading test example from {TEST_SDF}")
    test_mols = read_sdf(TEST_SDF)
    if not test_mols:
        raise RuntimeError(f"No molecule parsed from {TEST_SDF}")
    test_mol = test_mols[0]
    test_sample = GraphSample(
        x=_atom_features(test_mol),
        adj=_adjacency(test_mol),
        y=float(test_mol.target) if test_mol.target is not None else float("nan"),
        name=test_mol.name,
    )
    prediction, contributions = atomic_contributions(
        model, test_sample, y_mean, y_std, device
    )
    print(f"Test molecule: {test_mol.name}")
    print(f"Predicted IGC50: {prediction:.4f}")
    if math.isfinite(test_sample.y):
        print(f"Provided test IGC50: {test_sample.y:.4f}")
    print("Atomic Shapley contributions to predicted IGC50:")
    for idx, (atom, c) in enumerate(zip(test_mol.atoms, contributions), start=1):
        print(f"  {atom['symbol']:>2s} (atom {idx}): {c:+.4f}")

    draw_atomic_contribution_figure(test_mol, contributions, prediction, OUT_FIG)
    print(f"Saved figure to {OUT_FIG}")


if __name__ == "__main__":
    main()
