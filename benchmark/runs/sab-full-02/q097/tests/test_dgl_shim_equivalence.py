"""Equivalence test for the vendored ``dgl`` shim used by DeepChem's CGCNN.

The script ``pred_formation_energy_prediction.py`` trains
``deepchem.models.CGCNNModel``.  That model needs DGL, which is unavailable on
this platform, so ``_vendor/dgl`` provides the required DGL subset.  This test
checks that a CGCNN forward pass routed through the shim gives exactly the same
numbers as a hand-written scatter-based implementation of the CGCNN equations
(Xie & Grossman, PRL 120, 145301 (2018)), both for single graphs and for
batched graphs.

Run with:  python tests/test_dgl_shim_equivalence.py
"""
import os
import pickle
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "_vendor"))

import numpy as np  # noqa: E402
import torch  # noqa: E402
import torch.nn.functional as F  # noqa: E402

import dgl  # noqa: E402
from deepchem.models.torch_models.cgcnn import CGCNN  # noqa: E402

DATA = os.path.join(ROOT, "benchmark", "datasets", "perovskite",
                    "perovskite_train.pkl")


def reference_forward(module, graph):
    """Direct torch implementation of the CGCNN forward pass (no DGL)."""
    x = torch.as_tensor(graph.node_features, dtype=torch.float32)
    edge_index = torch.as_tensor(graph.edge_index, dtype=torch.long)
    edge_attr = torch.as_tensor(graph.edge_features, dtype=torch.float32)
    src, dst = edge_index[0], edge_index[1]

    node_feats = module.embedding(x)
    for conv in module.conv_layers:
        z = torch.cat([node_feats[src], node_feats[dst], edge_attr], dim=1)
        z = conv.linear(z)
        bn = conv.batch_norm  # eval-mode batch norm statistics
        z = (z - bn.running_mean) / torch.sqrt(bn.running_var + bn.eps)
        z = z * bn.weight + bn.bias
        gated, message = z.chunk(2, dim=1)
        aggregated = torch.zeros_like(node_feats)
        aggregated.index_add_(0, dst, torch.sigmoid(gated) * F.softplus(message))
        node_feats = F.softplus(node_feats + aggregated)

    pooled = F.softplus(node_feats.mean(dim=0, keepdim=True))
    pooled = F.softplus(module.fc(pooled))
    return module.out(pooled)


def main():
    with open(DATA, "rb") as handle:
        dataset = pickle.load(handle)
    graphs = [dataset.X[i] for i in range(6)]

    torch.manual_seed(0)
    model = CGCNN(in_node_dim=graphs[0].num_node_features,
                  in_edge_dim=graphs[0].num_edge_features,
                  n_tasks=1,
                  mode="regression")
    model.eval()

    max_diff = 0.0
    for i, graph in enumerate(graphs):
        with torch.no_grad():
            got = model(graph.to_dgl_graph())
            expected = reference_forward(model, graph)
        diff = float((got - expected).abs().max())
        max_diff = max(max_diff, diff)
        print("graph %d: shim=%.7f reference=%.7f |diff|=%.3e" %
              (i, float(got.reshape(-1)[0]), float(expected.reshape(-1)[0]),
               diff))

    dgl_graphs = [g.to_dgl_graph() for g in graphs]
    with torch.no_grad():
        batched = model(dgl.batch(dgl_graphs)).reshape(-1).numpy()
        singles = np.array([
            float(model(g.to_dgl_graph()).reshape(-1)[0].detach())
            for g in graphs
        ])
    batch_diff = float(np.abs(batched - singles).max())
    print("batched vs single graph max |diff| = %.3e" % batch_diff)

    assert max_diff < 1e-5, "shim disagrees with the reference implementation"
    assert batch_diff < 1e-5, "batched and single graph results disagree"
    print("OK: the vendored dgl shim reproduces DeepChem's CGCNN exactly")


if __name__ == "__main__":
    main()
