"""Train a MODNet model to predict experimental band gap (matbench_expt_gap).

The program is fully standalone: it reads the pickled ``MODData`` objects shipped
in ``benchmark/datasets/experimental_band_gap/`` without requiring pymatgen /
matminer / modnet to be installed (a lightweight unpickling stub replaces the
serialized pymatgen/matminer objects, which are not needed because the data
files already contain the featurized composition descriptors).

Model (MODNet style):
  * 150 input features: the first 150 descriptors of MODNet's NMI-ranked
    ``optimal_features`` list stored inside the training data.
  * hidden layers: 256 -> 128 -> 16 -> 16 neurons
  * activation: ELU
  * target: gap_expt_eV

Predictions on the test set are written to
``pred_results/experimental_band_gap_prediction_pred.csv`` with the values in
the ``gap_expt_eV`` column.
"""

import io
import os
import pickle

import numpy as np
import pandas as pd
import torch
import torch.nn as nn

# --------------------------------------------------------------------------- #
# Configuration
# --------------------------------------------------------------------------- #
ROOT = os.path.dirname(os.path.abspath(__file__))
DATA_DIR = os.path.join(ROOT, "benchmark", "datasets", "experimental_band_gap")
TRAIN_PATH = os.path.join(DATA_DIR, "matbench_expt_gap_train")
TEST_PATH = os.path.join(DATA_DIR, "matbench_expt_gap_test")
OUT_PATH = os.path.join(
    ROOT, "pred_results", "experimental_band_gap_prediction_pred.csv"
)

TARGET = "gap_expt_eV"
N_FEATURES = 150
NEURONS = (256, 128, 16, 16)
ACTIVATION = "elu"

N_FOLDS = 5            # bagged (cross-validated) ensemble of MODNet models
MAX_EPOCHS = 1500      # upper bound, early stopping usually triggers earlier
PATIENCE = 150         # epochs without validation improvement before stopping
BATCH_SIZE = 128
LEARNING_RATE = 1e-3
SEED = 0


# --------------------------------------------------------------------------- #
# Reading MODData pickles without pymatgen / matminer / modnet
# --------------------------------------------------------------------------- #
class _Stub:
    """Placeholder for unpickled pymatgen/matminer/modnet objects.

    Only the objects' state is deserialized; the actual classes are never used
    by this program (compositions and matminer featurizers are not needed
    because the featurized descriptor tables are stored in the data files).
    """

    def __new__(cls, *args, **kwargs):
        obj = object.__new__(cls)
        obj._args = args
        obj._kwargs = kwargs
        return obj

    def __init__(self, *args, **kwargs):
        pass

    def __setstate__(self, state):
        if isinstance(state, dict):
            self.__dict__.update(state)
        else:
            self._state = state


_STUB_CLASSES = {}


def _make_stub(module, name):
    key = (module, name)
    if key not in _STUB_CLASSES:
        _STUB_CLASSES[key] = type(
            name, (_Stub,), {"_modname": module, "_clsname": name}
        )
    return _STUB_CLASSES[key]


class _MODDataUnpickler(pickle.Unpickler):
    def find_class(self, module, name):
        tried = {
            "builtins",
            "__builtin__",
            "collections",
            "copyreg",
            "copy_reg",
        }
        if module in tried or module.split(".")[0] in {"pandas", "numpy"}:
            return super().find_class(module, name)
        return _make_stub(module, name)


def load_mod_data(path):
    """Load a pickled MODNet ``MODData`` object (returns its attribute dict)."""
    with open(path, "rb") as f:
        obj = _MODDataUnpickler(io.BytesIO(f.read())).load()
    return obj.__dict__


# --------------------------------------------------------------------------- #
# Feature preparation
# --------------------------------------------------------------------------- #
def build_inputs(train_data, test_data):
    """Return (X_train, y_train, X_test, feature_names, test_index)."""
    feature_names = list(train_data["optimal_features"])[:N_FEATURES]

    df_tr = train_data["df_featurized"][feature_names]
    df_te = test_data["df_featurized"][feature_names]

    X_tr = df_tr.to_numpy(dtype=np.float64)
    X_te = df_te.to_numpy(dtype=np.float64)

    # Impute missing descriptor values with the training column means, then
    # standardize using statistics of the training set only.
    with np.errstate(invalid="ignore"):
        col_mean = np.nanmean(X_tr, axis=0)
        col_std = np.nanstd(X_tr, axis=0)
    col_mean = np.nan_to_num(col_mean, nan=0.0)
    col_std = np.where(np.isnan(col_std) | (col_std == 0), 1.0, col_std)

    X_tr = np.where(np.isnan(X_tr), col_mean, X_tr)
    X_te = np.where(np.isnan(X_te), col_mean, X_te)

    X_tr = (X_tr - col_mean) / col_std
    X_te = (X_te - col_mean) / col_std

    y_tr = train_data["df_targets"][TARGET].to_numpy(dtype=np.float64)
    return X_tr, y_tr, X_te, feature_names, df_te.index


# --------------------------------------------------------------------------- #
# MODNet network
# --------------------------------------------------------------------------- #
class MODNet(nn.Module):
    """Fully connected MODNet regression network."""

    def __init__(self, in_dim, neurons=NEURONS, activation=ACTIVATION):
        super().__init__()
        acts = {"elu": nn.ELU, "relu": nn.ReLU, "tanh": nn.Tanh, "sigmoid": nn.Sigmoid}
        act_cls = acts[activation]
        layers = []
        prev = in_dim
        for n in neurons:
            layers.append(nn.Linear(prev, n))
            layers.append(act_cls())
            prev = n
        layers.append(nn.Linear(prev, 1))
        self.net = nn.Sequential(*layers)

    def forward(self, x):
        return self.net(x).squeeze(-1)


def train_model(X_tr, y_tr, X_va, y_va, seed=0):
    """Train one MODNet model with early stopping on validation MAE."""
    torch.manual_seed(seed)
    np.random.seed(seed)

    x_mean = X_tr.mean(axis=0)
    x_std = X_tr.std(axis=0)
    x_std[x_std == 0] = 1.0
    y_mean, y_std = float(y_tr.mean()), float(y_tr.std())

    t_x = torch.tensor((X_tr - x_mean) / x_std, dtype=torch.float32)
    t_y = torch.tensor((y_tr - y_mean) / y_std, dtype=torch.float32)
    t_xv = torch.tensor((X_va - x_mean) / x_std, dtype=torch.float32)

    model = MODNet(X_tr.shape[1])
    optimizer = torch.optim.Adam(model.parameters(), lr=LEARNING_RATE)
    criterion = nn.L1Loss()

    n = len(t_x)
    best_mae, best_state, best_epoch = np.inf, None, -1

    for epoch in range(MAX_EPOCHS):
        model.train()
        perm = torch.randperm(n)
        for i in range(0, n, BATCH_SIZE):
            idx = perm[i:i + BATCH_SIZE]
            optimizer.zero_grad()
            loss = criterion(model(t_x[idx]), t_y[idx])
            loss.backward()
            optimizer.step()

        model.eval()
        with torch.no_grad():
            pred = model(t_xv).numpy() * y_std + y_mean
        mae = float(np.mean(np.abs(pred - y_va)))
        if mae < best_mae:
            best_mae = mae
            best_state = {k: v.clone() for k, v in model.state_dict().items()}
            best_epoch = epoch
        elif epoch - best_epoch >= PATIENCE:
            break

    model.load_state_dict(best_state)
    scaler = (x_mean, x_std, y_mean, y_std)
    return model, scaler, best_mae, best_epoch


def predict(model, scaler, X):
    x_mean, x_std, y_mean, y_std = scaler
    with torch.no_grad():
        return model(
            torch.tensor((X - x_mean) / x_std, dtype=torch.float32)
        ).numpy() * y_std + y_mean


# --------------------------------------------------------------------------- #
# Main
# --------------------------------------------------------------------------- #
def main():
    torch.manual_seed(SEED)
    np.random.seed(SEED)

    train_data = load_mod_data(TRAIN_PATH)
    test_data = load_mod_data(TEST_PATH)

    X_tr, y_tr, X_te, feature_names, test_index = build_inputs(train_data, test_data)
    print(f"Training samples: {X_tr.shape[0]}, input features: {X_tr.shape[1]}")
    print(f"Test samples:     {X_te.shape[0]}")
    print(f"Layer sizes: {list(NEURONS)}, activation: {ACTIVATION}")

    # K-fold bagging: every fold model is trained on (K-1)/K of the training data
    # and early-stopped on the held-out fold. The ensemble prediction is the
    # average of the fold models; the OOF MAE gives an unbiased error estimate.
    rng = np.random.RandomState(SEED)
    perm = rng.permutation(len(X_tr))
    folds = np.array_split(perm, N_FOLDS)

    oof = np.zeros(len(X_tr))
    test_preds = np.zeros(len(X_te))

    for k in range(N_FOLDS):
        va_idx = folds[k]
        tr_idx = np.concatenate([folds[j] for j in range(N_FOLDS) if j != k])

        model, scaler, val_mae, best_epoch = train_model(
            X_tr[tr_idx], y_tr[tr_idx], X_tr[va_idx], y_tr[va_idx], seed=SEED + k
        )
        oof[va_idx] = predict(model, scaler, X_tr[va_idx])
        fold_pred = predict(model, scaler, X_te)
        test_preds += fold_pred / N_FOLDS

        print(
            f"fold {k}: best_epoch={best_epoch:4d} val_MAE={val_mae:.4f} "
            f"(best epoch val) | fold OOF MAE={np.mean(np.abs(oof[va_idx] - y_tr[va_idx])):.4f}"
        )

    oof_mae = float(np.mean(np.abs(oof - y_tr)))
    oof_r2 = float(1 - np.sum((oof - y_tr) ** 2) / np.sum((y_tr - y_tr.mean()) ** 2))
    print(f"{N_FOLDS}-fold OOF MAE: {oof_mae:.4f} eV | OOF R2: {oof_r2:.4f}")

    # Experimental band gaps are non-negative.
    test_preds = np.clip(test_preds, 0.0, None)

    pred_df = pd.DataFrame({TARGET: test_preds}, index=test_index)
    os.makedirs(os.path.dirname(OUT_PATH), exist_ok=True)
    pred_df.to_csv(OUT_PATH)
    print(f"Saved predictions to {OUT_PATH}")
    print(pred_df.describe())
    print(pred_df.head())


if __name__ == "__main__":
    main()
