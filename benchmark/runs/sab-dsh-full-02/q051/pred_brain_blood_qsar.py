"""Standalone GCN for blood-brain barrier permeability (logBB) prediction.

The program reads the training/test SDF files directly (without RDKit),
builds molecular graphs with atom, bond and global molecular features,
trains an ensemble of graph convolutional networks, and writes test-set
predictions to pred_results/brain_blood_qsar.csv under the column "label".
"""

import csv
import math
import os
import random
import re
from collections import deque
from pathlib import Path

import numpy as np
import torch
import torch.nn as nn
import torch.nn.functional as F
from torch.utils.data import DataLoader, Dataset

torch.set_num_threads(min(4, os.cpu_count() or 1))

ELEMENTS = ['C', 'N', 'O', 'S', 'P', 'F', 'Cl', 'Br', 'I', 'B', 'Si', 'other']
ELEM_IDX = {e: i for i, e in enumerate(ELEMENTS[:-1])}
ATOMIC_WEIGHTS = {
    'C': 12.011, 'N': 14.007, 'O': 15.999, 'S': 32.06, 'P': 30.974,
    'F': 18.998, 'Cl': 35.45, 'Br': 79.904, 'I': 126.904,
    'B': 10.81, 'Si': 28.085, 'H': 1.008,
}
ELECTRONEG = {
    'C': 2.55, 'N': 3.04, 'O': 3.44, 'S': 2.58, 'P': 2.19,
    'F': 3.98, 'Cl': 3.16, 'Br': 2.96, 'I': 2.66, 'B': 2.04, 'Si': 1.90,
}
TYPICAL_VALENCE = {
    'C': 4, 'N': 3, 'O': 2, 'S': 2, 'P': 3,
    'F': 1, 'Cl': 1, 'Br': 1, 'I': 1, 'B': 3, 'Si': 4,
}


def parse_sdf(path):
    """Parse a V2000 SDF file into lightweight molecule dictionaries."""
    text = Path(path).read_text(errors='ignore')
    mols = []
    for block in text.split('$$$$'):
        if not block.strip():
            continue
        lines = block.lstrip('\r\n').splitlines()
        title = lines[0].strip() if lines else ''

        counts_idx = None
        for i, line in enumerate(lines[:12]):
            if 'V2000' in line:
                counts_idx = i
                break
        if counts_idx is None:
            continue
        counts = lines[counts_idx]
        n_atoms = int(counts[0:3])
        n_bonds = int(counts[3:6])

        symbols, charges = [], []
        for line in lines[counts_idx + 1: counts_idx + 1 + n_atoms]:
            parts = line.split()
            if len(parts) < 4:
                continue
            symbols.append(parts[3])
            try:
                charge_code = int(line[36:39])
            except Exception:
                charge_code = 0
            charge_map = {0: 0, 1: 3, 2: 2, 3: 1, 4: 0, 5: -1, 6: -2, 7: -3}
            charges.append(charge_map.get(charge_code, 0))

        bonds = []
        bond_start = counts_idx + 1 + n_atoms
        for line in lines[bond_start: bond_start + n_bonds]:
            try:
                a = int(line[0:3]) - 1
                b = int(line[3:6]) - 1
                bond_type = int(line[6:9])
            except Exception:
                parts = line.split()
                if len(parts) < 3:
                    continue
                a, b, bond_type = int(parts[0]) - 1, int(parts[1]) - 1, int(parts[2])
            bonds.append((a, b, bond_type))

        props = {}
        prop_text = '\n'.join(lines[bond_start + n_bonds:])
        for m in re.finditer(r'^>\s*<([^>]+)>.*\n([^\n]*)', prop_text, re.M):
            props[m.group(1).strip()] = m.group(2).strip()

        mols.append({
            'title': title,
            'symbols': symbols,
            'charges': charges,
            'bonds': bonds,
            'props': props,
        })
    return mols


def graph_features(mol):
    """Convert a parsed molecule to a graph plus molecular descriptors."""
    symbols = mol['symbols']
    bonds = mol['bonds']
    n = len(symbols)

    adj_bonds = [[] for _ in range(n)]
    for a, b, t in bonds:
        if 0 <= a < n and 0 <= b < n:
            adj_bonds[a].append((b, t))
            adj_bonds[b].append((a, t))

    degree = [len(adj_bonds[i]) for i in range(n)]
    bond_order_sum = [
        sum((t if t in (1, 2, 3) else 1.5) for _, t in adj_bonds[i])
        for i in range(n)
    ]
    double_count = [sum(1 for _, t in adj_bonds[i] if t == 2) for i in range(n)]
    triple_count = [sum(1 for _, t in adj_bonds[i] if t == 3) for i in range(n)]
    aromatic_bond = [sum(1 for _, t in adj_bonds[i] if t == 4) for i in range(n)]

    # Ring membership and shortest cycle size through each bond.
    edge_in_ring = [False] * len(bonds)
    edge_ring_size = [0] * len(bonds)
    atom_ring_sizes = [[] for _ in range(n)]
    for bi, (a, b, _) in enumerate(bonds):
        dist = {a: 0}
        q = deque([a])
        found = None
        while q:
            u = q.popleft()
            if u == b:
                found = dist[u]
                break
            if dist[u] >= 12:
                continue
            for ei, (aa, bb, _) in enumerate(bonds):
                if ei == bi:
                    continue
                if aa == u:
                    v = bb
                elif bb == u:
                    v = aa
                else:
                    continue
                if v not in dist:
                    dist[v] = dist[u] + 1
                    q.append(v)
        if found is not None and found > 0:
            size = found + 1
            edge_in_ring[bi] = True
            edge_ring_size[bi] = size
            atom_ring_sizes[a].append(size)
            atom_ring_sizes[b].append(size)

    in_ring = [len(s) > 0 for s in atom_ring_sizes]
    min_ring_size = [min(s) if s else 0 for s in atom_ring_sizes]

    # Connected components and cyclomatic ring count.
    seen = [False] * n
    components = 0
    for start in range(n):
        if not seen[start]:
            components += 1
            stack = [start]
            seen[start] = True
            while stack:
                u = stack.pop()
                for v, _ in adj_bonds[u]:
                    if not seen[v]:
                        seen[v] = True
                        stack.append(v)
    n_rings = max(0, len(bonds) - n + components)

    # Per-atom implicit hydrogen count.
    implicit_h = []
    for i, sym in enumerate(symbols):
        expected = TYPICAL_VALENCE.get(sym, 4)
        if sym == 'S' and bond_order_sum[i] > 2:
            expected = 6
        elif sym == 'P' and bond_order_sum[i] > 3:
            expected = 5
        ih = max(0, int(round(expected - bond_order_sum[i])))
        if sym == 'N' and any(t == 4 for _, t in adj_bonds[i]):
            ih = 0
        implicit_h.append(ih)

    # Node features.
    node_feats = []
    for i, sym in enumerate(symbols):
        f = [0.0] * len(ELEMENTS)
        f[ELEM_IDX.get(sym, len(ELEMENTS) - 1)] = 1.0

        d = min(degree[i], 5)
        deg_oh = [0.0] * 6
        deg_oh[d] = 1.0

        bo = min(int(round(bond_order_sum[i] * 2)), 10)
        bo_oh = [0.0] * 11
        bo_oh[bo] = 1.0

        ih = min(implicit_h[i], 3)
        ih_oh = [0.0] * 4
        ih_oh[ih] = 1.0

        charge_oh = [0.0, 0.0, 0.0]
        if mol['charges'][i] < 0:
            charge_oh[0] = 1.0
        elif mol['charges'][i] == 0:
            charge_oh[1] = 1.0
        else:
            charge_oh[2] = 1.0

        sp = [0.0, 0.0, 0.0]
        if triple_count[i] > 0 or double_count[i] >= 2 or aromatic_bond[i] >= 2:
            sp[0] = 1.0
        elif double_count[i] >= 1 or aromatic_bond[i] >= 1:
            sp[1] = 1.0
        else:
            sp[2] = 1.0

        ring_any = 1.0 if in_ring[i] else 0.0
        ring5 = 1.0 if any(s == 5 for s in atom_ring_sizes[i]) else 0.0
        ring6 = 1.0 if any(s == 6 for s in atom_ring_sizes[i]) else 0.0
        ring_other = 1.0 if (in_ring[i] and not ring5 and not ring6) else 0.0
        min_ring_feat = min_ring_size[i] / 6.0 if min_ring_size[i] else 0.0

        donor = 1.0 if sym in ('N', 'O', 'S') and implicit_h[i] > 0 else 0.0
        acceptor = 1.0 if sym in ('N', 'O', 'F') else 0.0
        terminal = 1.0 if degree[i] <= 1 else 0.0
        halogen = 1.0 if sym in ('F', 'Cl', 'Br', 'I') else 0.0

        f.extend(deg_oh)
        f.extend(bo_oh)
        f.extend(ih_oh)
        f.extend(charge_oh)
        f.extend(sp)
        f.extend([
            ring_any, ring5, ring6, ring_other, min_ring_feat,
            min(double_count[i], 3) / 3.0,
            1.0 if triple_count[i] > 0 else 0.0,
            donor, acceptor, terminal, halogen,
            ELECTRONEG.get(sym, 2.5) / 4.0,
            degree[i] / 5.0, bond_order_sum[i] / 6.0,
        ])
        node_feats.append(f)
    node_feats = np.asarray(node_feats, dtype=np.float32)

    # Directed edge features, including self-loops.
    edge_index = []
    edge_feat = []
    for bi, (a, b, t) in enumerate(bonds):
        if not (0 <= a < n and 0 <= b < n):
            continue
        typ = t if t in (1, 2, 3, 4) else 0
        typ_oh = [0.0] * 5
        typ_oh[typ] = 1.0
        ring_f = [0.0, 0.0, 0.0]
        if edge_in_ring[bi]:
            ring_f[0] = 1.0
            if edge_ring_size[bi] == 5:
                ring_f[1] = 1.0
            elif edge_ring_size[bi] == 6:
                ring_f[2] = 1.0
        ef = typ_oh + ring_f + [0.0]
        edge_index.append((a, b))
        edge_feat.append(ef)
        edge_index.append((b, a))
        edge_feat.append(ef)
    for i in range(n):
        edge_index.append((i, i))
        edge_feat.append([1.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 1.0])
    if not edge_index:
        edge_index = [[0, 0]]
        edge_feat = [[1.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 1.0]]
    edge_index = np.asarray(edge_index, dtype=np.int64).T
    edge_feat = np.asarray(edge_feat, dtype=np.float32)

    deg_with_loop = np.bincount(edge_index[1], minlength=n).astype(np.float32)
    edge_weight = 1.0 / np.sqrt(
        deg_with_loop[edge_index[0]] * deg_with_loop[edge_index[1]]
    )
    edge_weight = edge_weight.astype(np.float32)

    # Amide / carbonyl atom typing for TPSA and functional-group descriptors.
    is_carbonyl_c = [False] * n
    for i, sym in enumerate(symbols):
        if sym == 'C':
            for j, t in adj_bonds[i]:
                if t == 2 and symbols[j] == 'O':
                    is_carbonyl_c[i] = True
    is_amide_n = [False] * n
    for i, sym in enumerate(symbols):
        if sym == 'N':
            for j, _ in adj_bonds[i]:
                if symbols[j] == 'C' and is_carbonyl_c[j]:
                    is_amide_n[i] = True

    # Approximate Ertl-style topological polar surface area.
    tpsa = 0.0
    for i, sym in enumerate(symbols):
        deg = degree[i]
        ih = implicit_h[i]
        if sym == 'O':
            if deg == 1 and ih >= 1:
                tpsa += 20.23
            elif double_count[i] > 0:
                tpsa += 17.07
            else:
                tpsa += 9.23
        elif sym == 'N':
            if is_amide_n[i]:
                tpsa += 29.10
            elif triple_count[i] > 0:
                tpsa += 23.79
            elif ih >= 2:
                tpsa += 26.02
            elif ih == 1:
                tpsa += 12.03
            elif deg >= 3:
                tpsa += 3.24
            elif double_count[i] > 0:
                tpsa += 12.36
            else:
                tpsa += 12.03
        elif sym == 'S':
            tpsa += 38.80 if ih >= 1 else 25.30

    # Topological descriptors from all-pairs shortest paths.
    dist_sum = 0.0
    diameter = 0
    for s in range(n):
        dist = [-1] * n
        dist[s] = 0
        q = deque([s])
        while q:
            u = q.popleft()
            for v, _ in adj_bonds[u]:
                if dist[v] < 0:
                    dist[v] = dist[u] + 1
                    q.append(v)
        reachable = [d for d in dist if d >= 0]
        if reachable:
            dist_sum += sum(reachable)
            diameter = max(diameter, max(reachable))
    avg_dist = dist_sum / max(1, n * (n - 1))
    wiener_norm = dist_sum / max(1, n * n * max(1.0, n ** 0.5))

    randic = 0.0
    for a, b, _ in bonds:
        randic += 1.0 / math.sqrt(max(1, degree[a]) * max(1, degree[b]))
    randic_norm = randic / max(1, n)

    n_sp3 = sum(
        1 for i in range(n)
        if not (triple_count[i] > 0 or double_count[i] >= 1) and not in_ring[i]
    )
    n_sp2 = sum(1 for i in range(n) if double_count[i] >= 1 and triple_count[i] == 0)
    n_sp = sum(1 for i in range(n) if triple_count[i] > 0)
    n_carbonyl_o = sum(
        1 for i, s in enumerate(symbols) if s == 'O' and double_count[i] > 0
    )
    n_oh = sum(
        1 for i, s in enumerate(symbols) if s == 'O' and implicit_h[i] > 0
    )
    n_ether_o = sum(
        1 for i, s in enumerate(symbols)
        if s == 'O' and double_count[i] == 0 and implicit_h[i] == 0
    )
    n_amine = sum(
        1 for i, s in enumerate(symbols)
        if s == 'N' and not is_amide_n[i]
        and double_count[i] == 0 and triple_count[i] == 0
    )
    n_amide = sum(is_amide_n)
    n_ring5 = sum(1 for i in range(n) if any(s == 5 for s in atom_ring_sizes[i]))
    n_ring6 = sum(1 for i in range(n) if any(s == 6 for s in atom_ring_sizes[i]))
    n_branch = sum(1 for i in range(n) if degree[i] >= 3)
    n_hetero = sum(1 for s in symbols if s not in ('C', 'H'))

    # Global molecular descriptors.
    counts = {e: 0 for e in ELEMENTS}
    for sym in symbols:
        counts[sym if sym in counts else 'other'] += 1
    mw = sum(ATOMIC_WEIGHTS.get(s, 12.0) for s in symbols)
    h_count = sum(implicit_h)
    mw_full = mw + h_count * 1.008
    n_heavy = max(1, n)
    n_bonds = max(1, len(bonds))
    double_bonds = sum(1 for _, _, t in bonds if t == 2)
    triple_bonds = sum(1 for _, _, t in bonds if t == 3)
    ring_atoms = sum(1 for x in in_ring if x)
    hbd = sum(
        1 for i, s in enumerate(symbols)
        if s in ('N', 'O', 'S') and implicit_h[i] > 0
    )
    hba = sum(1 for s in symbols if s in ('N', 'O'))
    rotatable = sum(
        1 for bi, (a, b, t) in enumerate(bonds)
        if t == 1 and not edge_in_ring[bi] and degree[a] > 1 and degree[b] > 1
    )

    global_desc = [
        mw_full / 300.0,
        n_heavy / 40.0,
        n_bonds / 40.0,
        counts['C'] / n_heavy,
        counts['N'] / n_heavy,
        counts['O'] / n_heavy,
        counts['S'] / n_heavy,
        counts['F'] / n_heavy,
        counts['Cl'] / n_heavy,
        counts['Br'] / n_heavy,
        counts['I'] / n_heavy,
        (counts['F'] + counts['Cl'] + counts['Br'] + counts['I']) / n_heavy,
        hbd / 6.0,
        hba / 10.0,
        rotatable / 10.0,
        n_rings / 5.0,
        ring_atoms / n_heavy,
        double_bonds / n_bonds,
        triple_bonds / n_bonds,
        h_count / 40.0,
        counts['N'] / max(1, counts['N'] + counts['O']),
        len(symbols) / 40.0,
        tpsa / 120.0,
        tpsa / max(1.0, mw_full),
        n_sp3 / n_heavy,
        n_sp2 / n_heavy,
        n_sp / n_heavy,
        n_carbonyl_o / max(1, counts['O']),
        n_oh / max(1, counts['O']),
        n_ether_o / max(1, counts['O']),
        n_amine / max(1, counts['N']),
        n_amide / max(1, counts['N']),
        n_ring5 / max(1, ring_atoms),
        n_ring6 / max(1, ring_atoms),
        n_branch / n_heavy,
        n_hetero / n_heavy,
        avg_dist / 10.0,
        diameter / 20.0,
        wiener_norm / 10.0,
        randic_norm,
    ]
    return {
        'node_feats': node_feats,
        'edge_index': edge_index,
        'edge_feat': edge_feat,
        'edge_weight': edge_weight,
        'global_feat': np.asarray(global_desc, dtype=np.float32),
        'n_atoms': n,
        'title': mol['title'],
    }


class MolDataset(Dataset):
    def __init__(self, graphs, labels=None):
        self.graphs = graphs
        self.labels = labels

    def __len__(self):
        return len(self.graphs)

    def __getitem__(self, idx):
        g = self.graphs[idx]
        y = self.labels[idx] if self.labels is not None else 0.0
        return (
            g['node_feats'], g['edge_index'], g['edge_feat'],
            g['edge_weight'], g['global_feat'], y,
        )


def collate_mols(batch):
    xs, edge_indices, edge_feats, edge_weights, gs, ys = [], [], [], [], [], []
    offset = 0
    for node_feats, edge_index, edge_feat, edge_weight, global_feat, y in batch:
        xs.append(node_feats)
        edge_indices.append(edge_index + offset)
        edge_feats.append(edge_feat)
        edge_weights.append(edge_weight)
        gs.append(global_feat)
        ys.append(y)
        offset += node_feats.shape[0]
    x = torch.from_numpy(np.concatenate(xs, axis=0)).float()
    edge_index = torch.from_numpy(np.concatenate(edge_indices, axis=1)).long()
    edge_feat = torch.from_numpy(np.concatenate(edge_feats, axis=0)).float()
    edge_weight = torch.from_numpy(np.concatenate(edge_weights, axis=0)).float()
    global_feat = torch.from_numpy(np.stack(gs, axis=0)).float()
    y = torch.tensor(ys, dtype=torch.float32)
    batch_vec = torch.cat([
        torch.full((item[0].shape[0],), i, dtype=torch.long)
        for i, item in enumerate(batch)
    ])
    return x, edge_index, edge_feat, edge_weight, batch_vec, global_feat, y


class GCNConv(nn.Module):
    def __init__(self, in_ch, out_ch, edge_ch):
        super().__init__()
        self.lin = nn.Linear(in_ch, out_ch)
        self.edge_lin = nn.Linear(edge_ch, out_ch, bias=False)
        self.bias = nn.Parameter(torch.zeros(out_ch))

    def forward(self, x, edge_index, edge_feat, edge_weight):
        src, dst = edge_index[0], edge_index[1]
        h = self.lin(x)
        e = self.edge_lin(edge_feat)
        msg = h[src] + e
        out = torch.zeros(
            (x.size(0), h.size(1)), dtype=h.dtype, device=h.device
        )
        out.index_add_(0, dst, msg * edge_weight.unsqueeze(-1))
        return out + self.bias


class GCNModel(nn.Module):
    def __init__(self, node_dim, edge_dim, global_dim, hidden=64, n_layers=2, dropout=0.10):
        super().__init__()
        self.input_lin = nn.Linear(node_dim, hidden)
        self.convs = nn.ModuleList(
            [GCNConv(hidden, hidden, edge_dim) for _ in range(n_layers)]
        )
        self.norms = nn.ModuleList(
            [nn.LayerNorm(hidden) for _ in range(n_layers)]
        )
        self.dropout = dropout
        self.n_layers = n_layers
        pool_dim = hidden * 2 * 2 + global_dim
        self.head = nn.Sequential(
            nn.Linear(pool_dim, hidden),
            nn.ReLU(),
            nn.Dropout(dropout),
            nn.Linear(hidden, max(32, hidden // 2)),
            nn.ReLU(),
            nn.Linear(max(32, hidden // 2), 1),
        )

    def forward(self, x, edge_index, edge_feat, edge_weight, batch_vec, global_feat):
        x = F.relu(self.input_lin(x))
        layer_outputs = [x]
        for conv, norm in zip(self.convs, self.norms):
            h = conv(x, edge_index, edge_feat, edge_weight)
            h = F.relu(norm(h))
            h = F.dropout(h, p=self.dropout, training=self.training)
            x = x + h if x.shape == h.shape else h
            layer_outputs.append(x)

        # Jumping-knowledge readout using the last two GCN layers.
        selected = layer_outputs[-2:] if len(layer_outputs) >= 3 else layer_outputs
        n_graphs = global_feat.size(0)
        pooled = []
        for h in selected:
            mean = torch.zeros(
                (n_graphs, h.size(1)), dtype=h.dtype, device=h.device
            )
            counts = torch.zeros(n_graphs, dtype=h.dtype, device=h.device)
            mean.index_add_(0, batch_vec, h)
            counts.index_add_(
                0, batch_vec,
                torch.ones(h.size(0), dtype=h.dtype, device=h.device),
            )
            mean = mean / counts.clamp(min=1).unsqueeze(-1)
            maxp = torch.full(
                (n_graphs, h.size(1)), -1e9, dtype=h.dtype, device=h.device
            )
            maxp = maxp.scatter_reduce(
                0, batch_vec.unsqueeze(-1).expand_as(h), h,
                reduce='amax', include_self=True,
            )
            pooled.extend([mean, maxp])
        pooled.append(global_feat)
        z = torch.cat(pooled, dim=1)
        return self.head(z).squeeze(-1)


def load_data(base_dir):
    train_mols = parse_sdf(base_dir / 'benchmark/datasets/brain-blood/logBB.sdf')
    test_mols = parse_sdf(base_dir / 'benchmark/datasets/brain-blood/logBB_test.sdf')
    train_graphs = [graph_features(m) for m in train_mols]
    test_graphs = [graph_features(m) for m in test_mols]
    train_y = np.asarray(
        [float(m['props']['logBB']) for m in train_mols], dtype=np.float32
    )
    return train_graphs, train_y, test_graphs


def train_gcn(train_graphs, train_y, val_graphs=None, val_y=None, test_graphs=None,
              seed=0, hidden=64, n_layers=2, dropout=0.10, lr=3e-3,
              weight_decay=1e-3, max_epochs=80, patience=35, batch_size=32,
              early_stop=False):
    torch.manual_seed(seed)
    np.random.seed(seed)
    random.seed(seed)

    g_stack = np.stack([g['global_feat'] for g in train_graphs], axis=0)
    g_mean = g_stack.mean(axis=0)
    g_std = g_stack.std(axis=0) + 1e-6

    def transform(graphs):
        return [
            {**g, 'global_feat': ((g['global_feat'] - g_mean) / g_std).astype(np.float32)}
            for g in graphs
        ]

    train_graphs = transform(train_graphs)
    val_graphs = transform(val_graphs) if val_graphs is not None else None
    test_graphs = transform(test_graphs) if test_graphs is not None else None

    ds = MolDataset(train_graphs, train_y)
    dl = DataLoader(
        ds, batch_size=min(batch_size, len(ds)), shuffle=True,
        collate_fn=collate_mols,
    )
    node_dim = train_graphs[0]['node_feats'].shape[-1]
    edge_dim = train_graphs[0]['edge_feat'].shape[-1]
    global_dim = train_graphs[0]['global_feat'].shape[-1]

    model = GCNModel(
        node_dim, edge_dim, global_dim,
        hidden=hidden, n_layers=n_layers, dropout=dropout,
    )
    optimizer = torch.optim.AdamW(
        model.parameters(), lr=lr, weight_decay=weight_decay
    )
    scheduler = torch.optim.lr_scheduler.CosineAnnealingLR(
        optimizer, T_max=max_epochs, eta_min=lr * 0.05
    )

    y_mean = float(np.mean(train_y))
    y_std = float(np.std(train_y)) or 1.0
    val_batch = None
    if val_graphs is not None:
        val_batch = collate_mols(
            [MolDataset(val_graphs, val_y)[i] for i in range(len(val_graphs))]
        )

    best_state = None
    best_score = 1e9
    best_epoch = 0
    for epoch in range(max_epochs):
        model.train()
        for x, ei, ef, ew, bv, gf, y in dl:
            y_norm = (y - y_mean) / y_std
            optimizer.zero_grad()
            pred = model(x, ei, ef, ew, bv, gf)
            loss = F.smooth_l1_loss(pred, y_norm, beta=0.5)
            loss.backward()
            torch.nn.utils.clip_grad_norm_(model.parameters(), 5.0)
            optimizer.step()
        scheduler.step()

        if val_graphs is not None and early_stop:
            model.eval()
            with torch.no_grad():
                x, ei, ef, ew, bv, gf, y = val_batch
                pred = model(x, ei, ef, ew, bv, gf) * y_std + y_mean
                val_rmse = float(torch.sqrt(F.mse_loss(pred, y)))
            if val_rmse < best_score - 1e-5:
                best_score = val_rmse
                best_epoch = epoch
                best_state = {
                    k: v.detach().clone() for k, v in model.state_dict().items()
                }
            if epoch - best_epoch >= patience:
                break
        else:
            best_state = {
                k: v.detach().clone() for k, v in model.state_dict().items()
            }
            best_epoch = epoch

    if best_state is not None:
        model.load_state_dict(best_state)
    model.eval()

    def predict(graphs):
        if len(graphs) == 0:
            return np.zeros(0, dtype=np.float32)
        batch = collate_mols(
            [MolDataset(graphs)[i] for i in range(len(graphs))]
        )
        with torch.no_grad():
            x, ei, ef, ew, bv, gf, _ = batch
            p = model(x, ei, ef, ew, bv, gf).numpy() * y_std + y_mean
        return p

    result = {'predict': predict, 'best_epoch': best_epoch}
    if val_graphs is not None:
        result['val_pred'] = predict(val_graphs)
    if test_graphs is not None:
        result['test_pred'] = predict(test_graphs)
    return result


def main():
    base_dir = Path(__file__).resolve().parent
    train_graphs, train_y, test_graphs = load_data(base_dir)
    print(f'Loaded {len(train_graphs)} training molecules and {len(test_graphs)} test molecules.')

    all_test_preds = []

    # Full-training-data models at a fixed CV-selected epoch count.
    n_full = 8
    for seed in range(n_full):
        res = train_gcn(
            train_graphs, train_y, test_graphs=test_graphs,
            seed=seed, max_epochs=80, early_stop=False,
        )
        all_test_preds.append(res['test_pred'])
    print(f'Trained {n_full} full-data GCN models.')

    # 5-fold validation models with early stopping, also contributing to the ensemble.
    n_folds = 5
    n_seeds_per_fold = 1
    order = np.random.RandomState(42).permutation(len(train_graphs))
    folds = [order[i::n_folds] for i in range(n_folds)]
    fold_models = 0
    for fold_idx, val_idx in enumerate(folds):
        val_set = set(val_idx.tolist())
        tr_idx = [i for i in range(len(train_graphs)) if i not in val_set]
        tr_g = [train_graphs[i] for i in tr_idx]
        tr_y = train_y[tr_idx]
        va_g = [train_graphs[i] for i in val_idx]
        va_y = train_y[val_idx]
        for seed in range(n_seeds_per_fold):
            res = train_gcn(
                tr_g, tr_y, val_graphs=va_g, val_y=va_y,
                test_graphs=test_graphs,
                seed=100 + fold_idx * 10 + seed,
                max_epochs=200, patience=35, early_stop=True,
            )
            all_test_preds.append(res['test_pred'])
            fold_models += 1
    print(f'Trained {fold_models} fold-validation GCN models.')

    predictions = np.mean(np.stack(all_test_preds, axis=0), axis=0)
    print(
        f'Ensemble test predictions: n={len(predictions)}, '
        f'mean={predictions.mean():.4f}, std={predictions.std():.4f}, '
        f'min={predictions.min():.4f}, max={predictions.max():.4f}'
    )

    out_path = base_dir / 'pred_results' / 'brain_blood_qsar.csv'
    out_path.parent.mkdir(parents=True, exist_ok=True)
    with open(out_path, 'w', newline='') as f:
        writer = csv.writer(f)
        writer.writerow(['label'])
        for p in predictions:
            writer.writerow([f'{float(p):.6f}'])
    print(f'Saved predictions to {out_path}')


if __name__ == '__main__':
    main()
