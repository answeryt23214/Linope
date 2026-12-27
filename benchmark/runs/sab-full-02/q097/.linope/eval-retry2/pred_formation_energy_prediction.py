#!/usr/bin/env python
"""Formation-energy prediction for the perovskite dataset with DeepChem's CGCNN.

The program trains DeepChem's CGCNN regression model
(``deepchem.models.CGCNNModel``, i.e. the PyTorch Crystal Graph Convolutional
Neural Network implemented in ``deepchem/models/torch_models/cgcnn.py``) on the
pre-featurized crystal graphs of ``benchmark/datasets/perovskite/perovskite_train.pkl``
and then predicts the formation energy of every structure in
``perovskite_test.pkl``.  The predicted scores are saved with
``numpy.savetxt`` to ``pred_results/formation_energy_prediction_pred.txt``.

Both pickles contain ``deepchem.data.datasets.NumpyDataset`` objects whose
``X`` entries are ``deepchem.feat.graph_data.GraphData`` crystal graphs
(92 atom features per node, 41 distance features per edge) and whose ``y`` is
the (per-atom) formation energy.

Note on dependencies
--------------------
``deepchem.models.CGCNNModel`` needs the DGL graph library, which has no build
for Windows/CPython 3.13.  This workspace therefore ships

  * ``_vendor/deepchem`` - the pure-python DeepChem 2.8.0 wheel, and
  * ``_vendor/dgl``      - a minimal DGL-compatible backend implementing exactly
    the API subset DeepChem's CGCNN uses (``graph``/``batch``/``update_all``/
    ``mean_nodes``, ``ndata``/``edata`` views).

Both are put on ``sys.path`` below, so the script runs with a plain
``python pred_formation_energy_prediction.py`` (it additionally needs PyTorch,
NumPy, pandas, RDKit, SciPy and scikit-learn, all present in the benchmark venv).

Usage
-----
    python pred_formation_energy_prediction.py [--epochs 100] [--batch-size 32]
                                               [--learning-rate 0.001]
                                               [--seed 1234]
"""
from __future__ import annotations

import argparse
import logging
import os
import pickle
import sys
import time

# --------------------------------------------------------------------------- #
# Make the vendored DeepChem (+ DGL-compatible backend) importable.
# --------------------------------------------------------------------------- #
_HERE = os.path.dirname(os.path.abspath(__file__))
_VENDOR = os.path.join(_HERE, "_vendor")
if os.path.isdir(_VENDOR) and _VENDOR not in sys.path:
    sys.path.insert(0, _VENDOR)

import numpy as np  # noqa: E402
import torch  # noqa: E402

import dgl  # noqa: E402,F401  (needed before CGCNNModel builds a CGCNN)
import deepchem as dc  # noqa: E402

# --------------------------------------------------------------------------- #
# Paths / constants
# --------------------------------------------------------------------------- #
DATASET_DIR = os.path.join(_HERE, "benchmark", "datasets", "perovskite")
TRAIN_PATH = os.path.join(DATASET_DIR, "perovskite_train.pkl")
TEST_PATH = os.path.join(DATASET_DIR, "perovskite_test.pkl")
OUTPUT_PATH = os.path.join(_HERE, "pred_results",
                           "formation_energy_prediction_pred.txt")

# Feature dimensions of the graphs stored in the pickles (see CGCNNFeaturizer).
IN_NODE_DIM = 92
IN_EDGE_DIM = 41
N_TASKS = 1

logger = logging.getLogger("perovskite-cgcnn")


# --------------------------------------------------------------------------- #
# Data helpers
# --------------------------------------------------------------------------- #
def load_dataset(path: str) -> dc.data.NumpyDataset:
    """Load one of the pickled ``NumpyDataset`` objects (crystal graphs)."""
    with open(path, "rb") as handle:
        dataset = pickle.load(handle)
    if not isinstance(dataset, dc.data.NumpyDataset):
        raise TypeError(f"{path} does not contain a NumpyDataset")
    logger.info("loaded %s: %d samples, %d node features, %d edge features",
                os.path.basename(path), len(dataset),
                dataset.X[0].num_node_features, dataset.X[0].num_edge_features)
    return dataset


def as_regression_dataset(dataset: dc.data.NumpyDataset) -> dc.data.NumpyDataset:
    """Return a copy whose labels have the ``(n_samples, n_tasks)`` shape."""
    y = np.asarray(dataset.y, dtype=np.float32).reshape(-1, N_TASKS)
    w = np.ones_like(y, dtype=np.float32)
    return dc.data.NumpyDataset(X=dataset.X, y=y, w=w, ids=dataset.ids,
                                n_tasks=N_TASKS)


def train_valid_split(dataset: dc.data.NumpyDataset, valid_fraction: float,
                      seed: int):
    """Randomly split a dataset into a training and a validation part."""
    n_samples = len(dataset)
    n_valid = int(round(valid_fraction * n_samples))
    if valid_fraction <= 0 or n_valid == 0:
        return dataset, None
    perm = np.random.RandomState(seed).permutation(n_samples)
    valid_idx, train_idx = perm[:n_valid], perm[n_valid:]
    train = dc.data.NumpyDataset(X=dataset.X[train_idx], y=dataset.y[train_idx],
                                 w=dataset.w[train_idx],
                                 ids=dataset.ids[train_idx])
    valid = dc.data.NumpyDataset(X=dataset.X[valid_idx], y=dataset.y[valid_idx],
                                 w=dataset.w[valid_idx],
                                 ids=dataset.ids[valid_idx])
    return train, valid


# --------------------------------------------------------------------------- #
# Model / training
# --------------------------------------------------------------------------- #
def build_model(batch_size: int, learning_rate: float, steps_per_epoch: int,
                decay: float, seed: int,
                model_dir: str) -> dc.models.CGCNNModel:
    """Create DeepChem's CGCNN regression model.

    The learning rate is decayed by ``decay`` once per epoch with DeepChem's
    own ``ExponentialDecay`` schedule.
    """
    torch.manual_seed(seed)
    np.random.seed(seed)

    if decay < 1.0:
        lr = dc.models.optimizers.ExponentialDecay(
            initial_rate=learning_rate,
            decay_rate=decay,
            decay_steps=max(1, steps_per_epoch),
            staircase=True)
    else:
        lr = learning_rate

    return dc.models.CGCNNModel(
        in_node_dim=IN_NODE_DIM,
        hidden_node_dim=64,
        in_edge_dim=IN_EDGE_DIM,
        num_conv=3,
        predictor_hidden_feats=128,
        n_tasks=N_TASKS,
        mode="regression",
        batch_size=batch_size,
        learning_rate=lr,
        model_dir=model_dir,
    )


def train_model(model: dc.models.CGCNNModel, train_ds: dc.data.NumpyDataset,
                valid_ds, epochs: int):
    """Fit the model epoch by epoch, logging the loss (and validation RMSE)."""
    history = []
    for epoch in range(1, epochs + 1):
        start = time.time()
        loss = model.fit(train_ds, nb_epoch=1, deterministic=False,
                         checkpoint_interval=0)
        message = (f"epoch {epoch:3d}/{epochs}  train MSE={loss:.4f}  "
                   f"({time.time() - start:.1f}s)")
        if valid_ds is not None:
            valid_pred = model.predict(valid_ds)
            rmse = float(
                np.sqrt(
                    np.mean((valid_pred.reshape(-1) -
                             valid_ds.y.reshape(-1))**2)))
            message += f"  valid RMSE={rmse:.4f}"
            history.append((epoch, float(loss), rmse))
        else:
            history.append((epoch, float(loss), None))
        print(message, flush=True)
    return history


# --------------------------------------------------------------------------- #
# Main
# --------------------------------------------------------------------------- #
def parse_args(argv=None):
    parser = argparse.ArgumentParser(
        description="Train DeepChem's CGCNN on the perovskite dataset and "
        "predict formation energies for the test structures.")
    parser.add_argument("--epochs", type=int, default=100,
                        help="number of training epochs (default: 100)")
    parser.add_argument("--batch-size", type=int, default=32,
                        help="mini-batch size (default: 32)")
    parser.add_argument("--learning-rate", type=float, default=1e-3,
                        help="initial Adam learning rate (default: 1e-3)")
    parser.add_argument("--lr-decay", type=float, default=0.97,
                        help="per-epoch learning-rate decay factor "
                        "(default: 0.97, use 1.0 to disable)")
    parser.add_argument("--valid-fraction", type=float, default=0.0,
                        help="fraction of the training set held out to monitor "
                        "the validation RMSE (default: 0.0 = train on all data)")
    parser.add_argument("--seed", type=int, default=1234,
                        help="random seed (default: 1234)")
    parser.add_argument("--output-path", default=OUTPUT_PATH,
                        help="where to write the predicted scores")
    parser.add_argument("--model-dir", default=os.path.join(_HERE, "_cgcnn_model"),
                        help="directory used by DeepChem to store checkpoints")
    return parser.parse_args(argv)


def main(argv=None) -> int:
    args = parse_args(argv)
    logging.basicConfig(level=logging.INFO,
                        format="%(asctime)s %(levelname)s %(message)s")
    logging.getLogger("deepchem").setLevel(logging.WARNING)
    torch.set_num_threads(max(1, (os.cpu_count() or 2)))

    # ---------------------------------------------------------------- data
    train_raw = load_dataset(TRAIN_PATH)
    test_raw = load_dataset(TEST_PATH)
    train_ds = as_regression_dataset(train_raw)
    test_ds = as_regression_dataset(test_raw)
    train_ds, valid_ds = train_valid_split(train_ds, args.valid_fraction,
                                           args.seed)

    # --------------------------------------------------------------- model
    steps_per_epoch = int(np.ceil(len(train_ds) / args.batch_size))
    model = build_model(batch_size=args.batch_size,
                        learning_rate=args.learning_rate,
                        steps_per_epoch=steps_per_epoch,
                        decay=args.lr_decay,
                        seed=args.seed,
                        model_dir=args.model_dir)
    logger.info("training DeepChem CGCNNModel for %d epochs on %d structures "
                "(%d steps/epoch)", args.epochs, len(train_ds),
                steps_per_epoch)

    # ------------------------------------------------------------ training
    train_model(model, train_ds, valid_ds, args.epochs)

    # ---------------------------------------------------------- prediction
    predictions = np.asarray(model.predict(test_ds), dtype=np.float64)
    predictions = predictions.reshape(len(test_ds), N_TASKS)
    logger.info("predicted %d test structures: min=%.4f max=%.4f mean=%.4f",
                len(predictions), predictions.min(), predictions.max(),
                predictions.mean())

    # --------------------------------------------------------------- output
    output_path = args.output_path
    if not os.path.isabs(output_path):
        output_path = os.path.join(_HERE, output_path)
    os.makedirs(os.path.dirname(output_path), exist_ok=True)
    np.savetxt(output_path, predictions.reshape(-1), fmt="%.6f")
    logger.info("saved predicted formation energies to %s", output_path)
    return 0


if __name__ == "__main__":
    sys.exit(main())
