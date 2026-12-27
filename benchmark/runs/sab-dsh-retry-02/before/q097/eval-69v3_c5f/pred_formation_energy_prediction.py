"""Train a CGCNN regression model on the perovskite dataset and predict
formation energies for the test set.

The script loads the pre-featurized graph datasets from
``benchmark/datasets/perovskite/`` and uses DeepChem's ``CGCNNModel``.
"""

import os
import pickle
import random

# Keep DGL's configuration inside the workspace so it does not need to write
# to the user's home directory.
os.environ.setdefault(
    "DGLDEFAULTDIR",
    os.path.join(os.path.dirname(os.path.abspath(__file__)), ".dgl"),
)
os.environ.setdefault("DGLBACKEND", "pytorch")

import numpy as np
import torch

import deepchem as dc


def _load_dataset(path):
    with open(path, "rb") as f:
        return pickle.load(f)


def main():
    # Make training reasonably reproducible.
    seed = 42
    random.seed(seed)
    np.random.seed(seed)
    torch.manual_seed(seed)

    base_dir = os.path.dirname(os.path.abspath(__file__))
    data_dir = os.path.join(base_dir, "benchmark", "datasets", "perovskite")
    train_path = os.path.join(data_dir, "perovskite_train.pkl")
    test_path = os.path.join(data_dir, "perovskite_test.pkl")
    out_path = os.path.join(
        base_dir, "pred_results", "formation_energy_prediction_pred.txt"
    )

    train_ds = _load_dataset(train_path)
    test_ds = _load_dataset(test_path)

    # Standardize the regression targets to help convergence, then invert
    # the transformation on the predictions.
    y_train = np.asarray(train_ds.y, dtype=np.float32).reshape(-1, 1)
    y_mean = float(y_train.mean())
    y_std = float(y_train.std())
    if y_std == 0.0:
        y_std = 1.0

    y_train_scaled = (y_train - y_mean) / y_std
    train_ds_scaled = dc.data.NumpyDataset(
        X=train_ds.X, y=y_train_scaled, w=train_ds.w, ids=train_ds.ids
    )

    model_dir = os.path.join(base_dir, ".cgcnn_model")
    os.makedirs(model_dir, exist_ok=True)
    model = dc.models.CGCNNModel(
        n_tasks=1,
        mode="regression",
        batch_size=512,
        learning_rate=2e-3,
        model_dir=model_dir,
    )

    model.fit(train_ds_scaled, nb_epoch=50, checkpoint_interval=0)

    predictions = model.predict(test_ds)
    predictions = np.asarray(predictions, dtype=np.float64).reshape(-1)
    predictions = predictions * y_std + y_mean

    os.makedirs(os.path.dirname(out_path), exist_ok=True)
    np.savetxt(out_path, predictions)
    print(f"Saved {predictions.shape[0]} predictions to {out_path}")


if __name__ == "__main__":
    main()
