"""A tiny, dependency-free stand-in for the subset of the DGL API that
``deepchem.models.torch_models.cgcnn`` relies on.

DeepChem's ``CGCNNModel`` requires the DGL graph library.  DGL ships no
wheels for Windows + CPython 3.13, so this module implements exactly the
handful of operations the DeepChem CGCNN implementation uses, on top of
plain PyTorch tensors:

* ``dgl.graph((src, dst), num_nodes=...)``
* ``g.ndata`` / ``g.edata`` (dict-like, with ``pop``)
* ``dgl.batch(graphs)`` / ``g.to(device)``
* ``g.update_all(message_func, reduce_func)`` with ``edges.src``,
  ``edges.dst``, ``edges.data``, ``nodes.mailbox`` and ``nodes.data``
* ``dgl.mean_nodes(g, feat)``
* ``g.edges()``, ``g.num_nodes()``, ``g.batch_num_nodes()``, ``g.add_edges()``

The semantics (frames, zero padded mailboxes for sum reduction, node
concatenation on batch) follow DGL 1.x/2.x.
"""

import torch

__version__ = "0.0-deepchem-shim"


class _View:
    """Dict-like view over a feature store (mirrors ``g.ndata`` / ``g.edata``)."""

    def __init__(self, store):
        self._store = store

    def __getitem__(self, key):
        return self._store[key]

    def __setitem__(self, key, value):
        self._store[key] = value

    def __contains__(self, key):
        return key in self._store

    def __delitem__(self, key):
        del self._store[key]

    def pop(self, key, *args):
        return self._store.pop(key, *args)

    def keys(self):
        return self._store.keys()

    def values(self):
        return self._store.values()

    def items(self):
        return self._store.items()

    def __iter__(self):
        return iter(self._store)

    def __len__(self):
        return len(self._store)

    def __repr__(self):
        return "_View(%r)" % (sorted(self._store.keys()),)


class _EdgeBatch:
    """What a DGL message function receives: ``edges.src``, ``edges.dst``, ``edges.data``."""

    def __init__(self, src_feats, dst_feats, edge_feats):
        self.src = _View(src_feats)
        self.dst = _View(dst_feats)
        self.data = _View(edge_feats)


class _NodeBatch:
    """What a DGL reduce function receives: ``nodes.mailbox`` and ``nodes.data``."""

    def __init__(self, mailbox, node_feats):
        self.mailbox = _View(mailbox)
        self.data = _View(node_feats)


class DGLGraph:
    """Minimal graph container (COO edges as PyTorch tensors)."""

    def __init__(self,
                 src,
                 dst,
                 num_nodes,
                 ndata=None,
                 edata=None,
                 num_nodes_per_graph=None):
        self._src = src
        self._dst = dst
        self._num_nodes = int(num_nodes)
        self._ndata = dict(ndata or {})
        self._edata = dict(edata or {})
        self._num_nodes_per_graph = num_nodes_per_graph
        self.ndata = _View(self._ndata)
        self.edata = _View(self._edata)

    # ------------------------------------------------------------------ queries
    def num_nodes(self):
        return self._num_nodes

    def num_edges(self):
        return int(self._src.numel())

    def batch_num_nodes(self):
        return self._num_nodes_per_graph

    def edges(self):
        return (self._src, self._dst)

    def device(self):
        return self._src.device

    # ------------------------------------------------------------------- edits
    def add_edges(self, u, v, data=None):
        u = torch.as_tensor(u, dtype=torch.long, device=self._src.device)
        v = torch.as_tensor(v, dtype=torch.long, device=self._src.device)
        self._src = torch.cat([self._src, u])
        self._dst = torch.cat([self._dst, v])
        if data:
            for key, value in data.items():
                feat = torch.as_tensor(value, device=self._src.device)
                self._edata[key] = torch.cat([self._edata[key], feat])
        return self

    def add_nodes(self, num, data=None):
        self._num_nodes += int(num)
        if data:
            for key, value in data.items():
                feat = torch.as_tensor(value, device=self._src.device)
                if key in self._ndata:
                    self._ndata[key] = torch.cat([self._ndata[key], feat])
                else:
                    self._ndata[key] = feat
        return self

    def to(self, device):
        if not isinstance(device, torch.device):
            device = torch.device(device)
        self._src = self._src.to(device)
        self._dst = self._dst.to(device)
        for store in (self._ndata, self._edata):
            for key in list(store.keys()):
                store[key] = store[key].to(device)
        if self._num_nodes_per_graph is not None:
            self._num_nodes_per_graph = self._num_nodes_per_graph.to(device)
        return self

    def clone(self):
        return DGLGraph(
            self._src.clone(),
            self._dst.clone(),
            self._num_nodes,
            {k: v.clone()
             for k, v in self._ndata.items()},
            {k: v.clone()
             for k, v in self._edata.items()},
            None if self._num_nodes_per_graph is None else
            self._num_nodes_per_graph.clone())

    # -------------------------------------------------------------- propagation
    def update_all(self, message_func, reduce_func):
        """Run message passing; results of ``reduce_func`` are written to ndata.

        Available frames are ``'e'`` (edges) for the two user functions, which
        is what DeepChem's CGCNN layers use (``edges.src``/``edges.dst`` and
        ``nodes.mailbox``/``nodes.data``).
        """
        src, dst = self._src, self._dst
        num_nodes = self._num_nodes

        src_feats = {key: value[src] for key, value in self._ndata.items()}
        dst_feats = {key: value[dst] for key, value in self._ndata.items()}
        messages = message_func(_EdgeBatch(src_feats, dst_feats, self._edata))

        node_feats_snapshot = dict(self._ndata)
        outputs = {}
        for key, message in messages.items():
            mailbox = _build_mailbox(dst, message, num_nodes)
            outputs.update(
                reduce_func(_NodeBatch({key: mailbox}, node_feats_snapshot)))
        self._ndata.update(outputs)
        return self

    def __repr__(self):
        return "DGLGraph(num_nodes=%d, num_edges=%d, ndata=%s, edata=%s)" % (
            self._num_nodes, self.num_edges(), sorted(self._ndata.keys()),
            sorted(self._edata.keys()))


def _build_mailbox(dst, message, num_nodes):
    """Group per-edge messages by destination node with zero padding."""
    num_edges = int(dst.numel())
    out_shape = (num_nodes, 0) + tuple(message.shape[1:])
    if num_edges == 0:
        return message.new_zeros(out_shape)

    degrees = torch.bincount(dst, minlength=num_nodes)
    max_degree = int(degrees.max().item())
    mailbox = message.new_zeros((num_nodes, max_degree) + tuple(message.shape[1:]))
    order = torch.argsort(dst, stable=True)
    sorted_dst = dst[order]
    offsets = torch.cumsum(degrees, 0) - degrees
    positions = torch.arange(num_edges, device=dst.device) - offsets[sorted_dst]
    mailbox[sorted_dst, positions] = message[order]
    return mailbox


def graph(data, num_nodes=None, **kwargs):
    """Build a graph from a ``(src, dst)`` edge list."""
    if isinstance(data, DGLGraph):
        return data
    src, dst = data
    src = torch.as_tensor(src, dtype=torch.long)
    dst = torch.as_tensor(dst, dtype=torch.long)
    if num_nodes is None:
        num_nodes = int(torch.max(torch.stack([src.max(), dst.max()])).item()) + 1
    return DGLGraph(src, dst, num_nodes)


def batch(graphs):
    """Concatenate graphs into a single batched graph (nodes in order)."""
    graphs = list(graphs)
    if not graphs:
        raise ValueError("batch() needs at least one graph")

    offsets, total = [], 0
    for g in graphs:
        offsets.append(total)
        total += g.num_nodes()

    src = torch.cat([g._src + offset for g, offset in zip(graphs, offsets)])
    dst = torch.cat([g._dst + offset for g, offset in zip(graphs, offsets)])

    shared_node_keys = set(graphs[0]._ndata.keys())
    shared_edge_keys = set(graphs[0]._edata.keys())
    for g in graphs[1:]:
        shared_node_keys &= set(g._ndata.keys())
        shared_edge_keys &= set(g._edata.keys())

    ndata = {
        key: torch.cat([g._ndata[key] for g in graphs], dim=0)
        for key in sorted(shared_node_keys)
    }
    edata = {
        key: torch.cat([g._edata[key] for g in graphs], dim=0)
        for key in sorted(shared_edge_keys)
    }
    counts = torch.tensor([g.num_nodes() for g in graphs], dtype=torch.long)
    return DGLGraph(src,
                    dst,
                    total,
                    ndata,
                    edata,
                    num_nodes_per_graph=counts)


def mean_nodes(g, feat):
    """Average a node feature per graph -> shape ``(num_graphs, *feat.shape[1:])``."""
    values = g.ndata[feat]
    counts = g.batch_num_nodes()
    if counts is None:
        counts = torch.tensor([g.num_nodes()], dtype=torch.long)
    counts = counts.to(values.device)
    pooled = []
    start = 0
    for count in counts.tolist():
        chunk = values[start:start + count]
        pooled.append(chunk.mean(dim=0) if count > 0 else values.new_zeros(
            values.shape[1:]))
        start += count
    return torch.stack(pooled, dim=0)


def sum_nodes(g, feat):
    """Sum a node feature per graph -> shape ``(num_graphs, *feat.shape[1:])``."""
    values = g.ndata[feat]
    counts = g.batch_num_nodes()
    if counts is None:
        counts = torch.tensor([g.num_nodes()], dtype=torch.long)
    counts = counts.to(values.device)
    pooled = []
    start = 0
    for count in counts.tolist():
        chunk = values[start:start + count]
        pooled.append(chunk.sum(dim=0) if count > 0 else values.new_zeros(
            values.shape[1:]))
        start += count
    return torch.stack(pooled, dim=0)


def max_nodes(g, feat):
    """Max of a node feature per graph -> shape ``(num_graphs, *feat.shape[1:])``."""
    values = g.ndata[feat]
    counts = g.batch_num_nodes()
    if counts is None:
        counts = torch.tensor([g.num_nodes()], dtype=torch.long)
    counts = counts.to(values.device)
    pooled = []
    start = 0
    for count in counts.tolist():
        chunk = values[start:start + count]
        pooled.append(chunk.max(dim=0).values if count > 0 else
                      values.new_zeros(values.shape[1:]))
        start += count
    return torch.stack(pooled, dim=0)
