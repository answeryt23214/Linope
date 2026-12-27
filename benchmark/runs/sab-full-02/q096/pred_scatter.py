from pathlib import Path
import random
from collections import deque

import numpy as np
import h5py
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt


# ---------------------------------------------------------------------------
# Minimal .h5ad reader (only what this task needs) + Leiden implementation
# ---------------------------------------------------------------------------
DATASET_PATH = Path(__file__).resolve().parent / "benchmark" / "datasets" / "pbmc68k" / "pbmc68k_reduced.h5ad"
OUTPUT_PATH = Path(__file__).resolve().parent / "pred_results" / "scatter_pred.png"


def read_umap_and_graph(h5ad_path):
    """Read precomputed UMAP coordinates and the kNN connectivity graph.

    Returns
    -------
    umap : ndarray, shape (n_cells, 2)
    adj : list of dict
        Symmetric weighted adjacency list (no self loops).
    """
    with h5py.File(h5ad_path, "r") as f:
        umap = np.asarray(f["obsm/X_umap"][:], dtype=np.float64)

        graph_grp = f.get("obsp/connectivities")
        if graph_grp is not None and isinstance(graph_grp, h5py.Group):
            indptr = np.asarray(graph_grp["indptr"][:], dtype=np.int64)
            indices = np.asarray(graph_grp["indices"][:], dtype=np.int64)
            data = np.asarray(graph_grp["data"][:], dtype=np.float64)
            n = len(indptr) - 1
            adj = [dict() for _ in range(n)]
            for i in range(n):
                for k in range(indptr[i], indptr[i + 1]):
                    j = int(indices[k])
                    w = float(data[k])
                    if j == i or w <= 0.0:
                        continue
                    adj[i][j] = adj[i].get(j, 0.0) + w
        elif graph_grp is not None:
            # Dense connectivity matrix fallback
            mat = np.asarray(graph_grp[:], dtype=np.float64)
            n = mat.shape[0]
            adj = [dict() for _ in range(n)]
            for i in range(n):
                for j in range(n):
                    if i != j and mat[i, j] > 0:
                        adj[i][j] = float(mat[i, j])
        else:
            # Fallback: build a symmetric kNN graph from X_pca if needed
            pca = np.asarray(f["obsm/X_pca"][:], dtype=np.float64)
            n = pca.shape[0]
            k = 10
            sq = np.sum(pca * pca, axis=1)
            d2 = sq[:, None] + sq[None, :] - 2.0 * (pca @ pca.T)
            np.maximum(d2, 0.0, out=d2)
            adj = [dict() for _ in range(n)]
            for i in range(n):
                nn = np.argsort(d2[i])[1:k + 1]
                sigma = max(float(np.median(np.sqrt(d2[i, nn]))), 1e-8)
                for j in nn:
                    j = int(j)
                    w = float(np.exp(-d2[i, j] / (2.0 * sigma * sigma)))
                    if w <= 1e-12:
                        continue
                    adj[i][j] = adj[i].get(j, 0.0) + w
                    adj[j][i] = adj[j].get(i, 0.0) + w

    # Make sure the graph is symmetric (connectivities are normally symmetric).
    n = len(adj)
    for i in range(n):
        for j, w in list(adj[i].items()):
            if i not in adj[j] or abs(adj[j].get(i, 0.0) - w) > 1e-12:
                adj[j][i] = max(adj[j].get(i, 0.0), w)
        for j in list(adj[i].keys()):
            if i not in adj[j]:
                adj[i].pop(j, None)

    return umap, adj


def _diff_move(v, comm, membership, comm_weight, adj, node_weight, total_weight, gamma):
    """Change of (unscaled) RB modularity when moving node v to community comm."""
    old = membership[v]
    if comm == old:
        return 0.0
    w_old = 0.0
    w_new = 0.0
    for u, w in adj[v].items():
        cu = membership[u]
        if cu == old:
            w_old += w
        elif cu == comm:
            w_new += w
    kv = node_weight[v]
    return (w_new - w_old) - gamma * kv * (
        comm_weight[comm] - comm_weight[old] + kv
    ) / (2.0 * total_weight)


def _local_moving(adj, node_weight, membership, total_weight, gamma, rng):
    """Fast local moving phase of the Leiden algorithm."""
    n = len(adj)
    members = list(membership)
    comm_weight = {}
    for i, c in enumerate(members):
        comm_weight[c] = comm_weight.get(c, 0.0) + node_weight[i]

    order = list(range(n))
    rng.shuffle(order)
    queue = deque(order)
    stable = [False] * n
    min_gain = 10.0 * np.finfo(float).eps
    moves = 0

    while queue:
        v = queue.popleft()
        v_comm = members[v]

        neigh_comms = []
        seen = set()
        for u in adj[v]:
            c = members[u]
            if c not in seen:
                seen.add(c)
                neigh_comms.append(c)

        best_comm = v_comm
        best_gain = min_gain
        for c in neigh_comms:
            gain = _diff_move(v, c, members, comm_weight, adj, node_weight, total_weight, gamma)
            if gain > best_gain:
                best_gain = gain
                best_comm = c

        stable[v] = True
        if best_comm != v_comm:
            kv = node_weight[v]
            comm_weight[v_comm] -= kv
            comm_weight[best_comm] = comm_weight.get(best_comm, 0.0) + kv
            members[v] = best_comm
            moves += 1
            for u in adj[v]:
                if stable[u] and members[u] != best_comm:
                    queue.append(u)
                    stable[u] = False

    return members, moves


def _refine(adj, node_weight, membership, total_weight, gamma, rng):
    """Randomized constrained refinement phase of the Leiden algorithm."""
    n = len(adj)
    refined = list(range(n))
    csize = [1] * n
    cweight = list(node_weight)
    order = list(range(n))
    rng.shuffle(order)

    for v in order:
        v_comm = refined[v]
        if csize[v_comm] != 1:
            continue
        # Only neighbors inside the same community of the current partition count.
        neigh = [u for u in adj[v] if membership[u] == membership[v]]
        k = len(neigh)
        if k == 0:
            continue
        # Small probability of not merging the node at all.
        if rng.randrange(0, k + 1) <= 0:
            continue
        u = neigh[rng.randrange(0, k)]
        target = refined[u]
        if target == v_comm:
            continue

        # v's refined community is a singleton, so the move gain simplifies to:
        w_to_target = 0.0
        for x, w in adj[v].items():
            if refined[x] == target:
                w_to_target += w
        kv = node_weight[v]
        gain = w_to_target - gamma * kv * cweight[target] / (2.0 * total_weight)
        if gain >= 0.0:
            refined[v] = target
            csize[target] += 1
            csize[v_comm] = 0
            cweight[target] += kv
            cweight[v_comm] = 0.0

    # Relabel refined communities to 0..n_refined-1
    remap = {}
    compact = [0] * n
    for i in range(n):
        c = refined[i]
        if c not in remap:
            remap[c] = len(remap)
        compact[i] = remap[c]
    return compact, len(remap)


def _aggregate(adj, node_weight, membership, n_new):
    """Collapse nodes that share a refined community into weighted supernodes."""
    new_adj = [dict() for _ in range(n_new)]
    new_weight = [0.0] * n_new
    for i, c in enumerate(membership):
        new_weight[c] += node_weight[i]

    n = len(adj)
    for i in range(n):
        ci = membership[i]
        for j, w in adj[i].items():
            if i < j:
                cj = membership[j]
                if ci != cj:
                    new_adj[ci][cj] = new_adj[ci].get(cj, 0.0) + w
                    new_adj[cj][ci] = new_adj[cj].get(ci, 0.0) + w
    return new_adj, new_weight


def leiden(adj, gamma=1.0, seed=0):
    """Run the Leiden community-detection algorithm on a weighted undirected graph.

    Uses the Reichardt-Bornholdt (configuration) modularity objective, matching
    scanpy's default RBConfigurationVertexPartition used by leidenalg.
    """
    n0 = len(adj)
    node_weight = [sum(w for w in adj[i].values()) for i in range(n0)]
    total_weight = 0.5 * sum(node_weight)
    if total_weight <= 0.0:
        return np.zeros(n0, dtype=int)

    rng = random.Random(seed)
    cur_adj = adj
    cur_weight = node_weight
    cur_membership = list(range(n0))
    cur_n = n0

    # Maps an original node to the current (aggregated) node it belongs to.
    aggregate_map = list(range(n0))
    final_membership = list(range(n0))

    while True:
        # 1) Fast local moving
        cur_membership, _moves = _local_moving(
            cur_adj, cur_weight, cur_membership, total_weight, gamma, rng
        )
        final_membership = [cur_membership[aggregate_map[i]] for i in range(n0)]
        n_lm_comms = len(set(cur_membership))

        # 2) Refinement
        refined, n_refined = _refine(
            cur_adj, cur_weight, cur_membership, total_weight, gamma, rng
        )

        # Stop when aggregation cannot reduce the graph further or when the
        # local moving phase made no merges at this level.
        if not (n_refined < cur_n and cur_n > n_lm_comms):
            break

        # 3) Aggregate graph using the refined partition
        new_adj, new_weight = _aggregate(cur_adj, cur_weight, refined, n_refined)
        new_membership = [0] * n_refined
        for v in range(cur_n):
            new_membership[refined[v]] = cur_membership[v]

        aggregate_map = [refined[aggregate_map[i]] for i in range(n0)]
        cur_adj, cur_weight = new_adj, new_weight
        cur_membership, cur_n = new_membership, n_refined

    # Relabel clusters to 0..k-1 by first appearance
    remap = {}
    labels = []
    for c in final_membership:
        if c not in remap:
            remap[c] = len(remap)
        labels.append(remap[c])
    return np.asarray(labels, dtype=int)


# ---------------------------------------------------------------------------
# Visualization
# ---------------------------------------------------------------------------
def plot_umap(umap, labels, out_path):
    n_clusters = int(labels.max()) + 1
    cmap = plt.get_cmap("tab20")
    fig, ax = plt.subplots(figsize=(7.2, 5.5), dpi=150)

    for c in range(n_clusters):
        mask = labels == c
        ax.scatter(
            umap[mask, 0],
            umap[mask, 1],
            s=16,
            color=cmap(c % 20),
            label=str(c),
            alpha=0.9,
            linewidths=0.15,
            edgecolors="white",
        )

    ax.set_xlabel("UMAP1", fontsize=10)
    ax.set_ylabel("UMAP2", fontsize=10)
    ax.set_title(f"Leiden clustering ({n_clusters} clusters)", fontsize=12)
    ax.set_xticks([])
    ax.set_yticks([])
    for spine in ("top", "right", "bottom", "left"):
        ax.spines[spine].set_visible(False)

    legend = ax.legend(
        title="leiden",
        loc="center left",
        bbox_to_anchor=(1.01, 0.5),
        frameon=False,
        fontsize=8,
        title_fontsize=9,
        markerscale=1.3,
        handletextpad=0.4,
        labelspacing=0.35,
    )
    for handle in legend.legend_handles:
        handle.set_alpha(1.0)

    fig.tight_layout()
    out_path.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(out_path, bbox_inches="tight")
    plt.close(fig)


def main():
    umap, adj = read_umap_and_graph(DATASET_PATH)
    labels = leiden(adj, gamma=1.0, seed=0)
    n_clusters = len(np.unique(labels))
    counts = np.bincount(labels)
    print(f"Cells: {umap.shape[0]}, genes (not needed for clustering): 765")
    print(f"Leiden clusters: {n_clusters}")
    print("Cluster sizes:", counts.tolist())

    plot_umap(umap, labels, OUTPUT_PATH)
    print(f"Saved clustering scatter plot to: {OUTPUT_PATH}")


if __name__ == "__main__":
    main()
