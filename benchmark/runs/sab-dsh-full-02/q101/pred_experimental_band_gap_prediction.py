"""Train a MODNet-style neural network on matbench_expt_gap_train and predict
experimental band gaps for matbench_expt_gap_test.

Standalone script: the dataset files are pickled MODData objects from the
`modnet` package.  Since `modnet` is not required at runtime, this script uses a
lightweight unpickler that only relies on the installed pandas/numpy packages
and ignores the unused featurizer objects stored in the pickle.
"""

import importlib
import os
import pickle
import warnings

import numpy as np
import pandas as pd
import torch
import torch.nn as nn
from sklearn.model_selection import KFold

warnings.filterwarnings("ignore")

# ---------------------------------------------------------------------------
# Configuration
# ---------------------------------------------------------------------------
DATA_DIR = os.path.join("benchmark", "datasets", "experimental_band_gap")
TRAIN_PATH = os.path.join(DATA_DIR, "matbench_expt_gap_train")
TEST_PATH = os.path.join(DATA_DIR, "matbench_expt_gap_test")
OUTPUT_PATH = os.path.join(
    "pred_results", "experimental_band_gap_prediction_pred.csv"
)

TARGET_COL = "gap_expt_eV"
N_FEATURES = 150
HIDDEN_LAYER_SIZES = (256, 128, 16, 16)
ACTIVATION = "elu"

N_SPLITS = 5
SEEDS = (0, 1)
MAX_EPOCHS = 220
PATIENCE = 30
BATCH_SIZE = 128
LEARNING_RATE = 1e-3
WEIGHT_DECAY = 1e-4
DROPOUT = 0.1


# ---------------------------------------------------------------------------
# Safe unpickling of MODData without requiring modnet/matminer/pymatgen
# ---------------------------------------------------------------------------
class _Placeholder:
    """Generic placeholder for pickled objects that are not needed here."""

    def __new__(cls, *args, **kwargs):
        return object.__new__(cls)

    def __init__(self, *args, **kwargs):
        pass

    def __setstate__(self, state):
        if isinstance(state, dict):
            self.__dict__.update(state)
        else:
            self._state = state

    def __call__(self, *args, **kwargs):
        return self

    def __repr__(self):
        return f"<Placeholder {type(self).__name__}>"


_PLACEHOLDER_CLASSES = {}


def _find_class(module, name):
    root = module.split(".")[0]
    if root in ("pandas", "numpy", "builtins", "collections", "copyreg"):
        return getattr(importlib.import_module(module), name)
    key = (module, name)
    if key not in _PLACEHOLDER_CLASSES:
        _PLACEHOLDER_CLASSES[key] = type(name, (_Placeholder,), {})
    return _PLACEHOLDER_CLASSES[key]


class _MODDataUnpickler(pickle.Unpickler):
    def find_class(self, module, name):
        return _find_class(module, name)


def load_moddata(path):
    with open(path, "rb") as handle:
        return _MODDataUnpickler(handle).load()


# ---------------------------------------------------------------------------
# MODNet model
# ---------------------------------------------------------------------------
class MODNet(nn.Module):
    def __init__(
        self,
        n_features,
        hidden_layer_sizes=(256, 128, 16, 16),
        activation="elu",
        dropout=0.1,
    ):
        super().__init__()
        activations = {
            "elu": nn.ELU,
            "relu": nn.ReLU,
            "tanh": nn.Tanh,
            "sigmoid": nn.Sigmoid,
            "selu": nn.SELU,
            "gelu": nn.GELU,
        }
        if activation not in activations:
            raise ValueError(f"Unsupported activation: {activation}")
        act_cls = activations[activation]

        layers = []
        in_dim = n_features
        for layer_idx, width in enumerate(hidden_layer_sizes):
            layers.append(nn.Linear(in_dim, width))
            layers.append(nn.BatchNorm1d(width))
            layers.append(act_cls())
            if dropout > 0 and layer_idx < len(hidden_layer_sizes) - 1:
                layers.append(nn.Dropout(dropout))
            in_dim = width
        layers.append(nn.Linear(in_dim, 1))
        self.network = nn.Sequential(*layers)

    def forward(self, x):
        return self.network(x).squeeze(-1)


def select_features(train_data, train_df, test_df):
    """Select 150 MODNet-optimal input features available in both splits."""
    columns = list(train_df.columns)
    optimal = getattr(train_data, "optimal_features", None)

    selected = []
    if optimal is not None:
        for feature in optimal:
            if (
                feature in train_df.columns
                and feature in test_df.columns
                and feature not in selected
            ):
                selected.append(feature)

    # Fall back to (or top up with) remaining numeric features if needed.
    for feature in columns:
        if len(selected) >= N_FEATURES:
            break
        if feature not in selected and feature in test_df.columns:
            selected.append(feature)

    selected = selected[:N_FEATURES]

    # Keep only numeric columns (all MODNet composition features here are numeric).
    numeric_selected = [
        c for c in selected if pd.api.types.is_numeric_dtype(train_df[c])
    ]
    if len(numeric_selected) < N_FEATURES:
        for feature in train_df.select_dtypes(include=[np.number]).columns:
            if feature not in numeric_selected and feature in test_df.columns:
                numeric_selected.append(feature)
            if len(numeric_selected) >= N_FEATURES:
                break
    return numeric_selected[:N_FEATURES]


def prepare_arrays(train_df, test_df, feature_cols):
    """Impute missing values and standardize using training statistics."""
    X_train = train_df[feature_cols].apply(pd.to_numeric, errors="coerce")
    X_test = test_df[feature_cols].apply(pd.to_numeric, errors="coerce")

    X_train = X_train.replace([np.inf, -np.inf], np.nan)
    X_test = X_test.replace([np.inf, -np.inf], np.nan)

    medians = X_train.median(axis=0)
    medians = medians.fillna(0.0)
    X_train = X_train.fillna(medians)
    X_test = X_test.fillna(medians)

    X_train = X_train.to_numpy(dtype=np.float32)
    X_test = X_test.to_numpy(dtype=np.float32)

    means = X_train.mean(axis=0)
    stds = X_train.std(axis=0)
    stds[stds == 0] = 1.0
    X_train = (X_train - means) / stds
    X_test = (X_test - means) / stds
    return X_train.astype(np.float32), X_test.astype(np.float32)


def train_one_model(X_train, y_train, X_valid, y_valid, seed):
    torch.manual_seed(seed)
    np.random.seed(seed)
    if torch.cuda.is_available():
        torch.cuda.manual_seed_all(seed)

    model = MODNet(
        n_features=X_train.shape[1],
        hidden_layer_sizes=HIDDEN_LAYER_SIZES,
        activation=ACTIVATION,
        dropout=DROPOUT,
    )
    optimizer = torch.optim.AdamW(
        model.parameters(), lr=LEARNING_RATE, weight_decay=WEIGHT_DECAY
    )
    scheduler = torch.optim.lr_scheduler.ReduceLROnPlateau(
        optimizer, factor=0.5, patience=12
    )

    X_t = torch.from_numpy(X_train)
    y_t = torch.from_numpy(y_train.astype(np.float32))
    X_v = torch.from_numpy(X_valid)
    y_v = torch.from_numpy(y_valid.astype(np.float32))

    best_loss = float("inf")
    best_state = None
    epochs_without_improvement = 0
    n_samples = len(X_t)

    for _ in range(MAX_EPOCHS):
        model.train()
        perm = torch.randperm(n_samples)
        for start in range(0, n_samples, BATCH_SIZE):
            idx = perm[start : start + BATCH_SIZE]
            if len(idx) < 2:
                continue
            optimizer.zero_grad()
            pred = model(X_t[idx])
            loss = nn.functional.mse_loss(pred, y_t[idx])
            loss.backward()
            optimizer.step()

        model.eval()
        with torch.no_grad():
            valid_pred = model(X_v)
            valid_loss = nn.functional.mse_loss(valid_pred, y_v).item()
        scheduler.step(valid_loss)

        if valid_loss < best_loss - 1e-5:
            best_loss = valid_loss
            best_state = {
                k: v.detach().clone() for k, v in model.state_dict().items()
            }
            epochs_without_improvement = 0
        else:
            epochs_without_improvement += 1
            if epochs_without_improvement >= PATIENCE:
                break

    if best_state is not None:
        model.load_state_dict(best_state)
    model.eval()
    return model


def main():
    train_data = load_moddata(TRAIN_PATH)
    test_data = load_moddata(TEST_PATH)

    train_df = train_data.df_featurized
    test_df = test_data.df_featurized
    y = train_data.df_targets[TARGET_COL].astype(float).to_numpy()

    feature_cols = select_features(train_data, train_df, test_df)
    print(f"Using {len(feature_cols)} input features")

    X_train_all, X_test = prepare_arrays(train_df, test_df, feature_cols)
    print(f"Train shape: {X_train_all.shape}, Test shape: {X_test.shape}")

    X_test_t = torch.from_numpy(X_test)
    test_predictions = np.zeros(len(X_test), dtype=np.float64)
    n_models = 0

    kfold = KFold(n_splits=N_SPLITS, shuffle=True, random_state=42)
    for fold, (train_idx, valid_idx) in enumerate(kfold.split(X_train_all)):
        for seed in SEEDS:
            run_seed = seed * 100 + fold
            model = train_one_model(
                X_train_all[train_idx],
                y[train_idx],
                X_train_all[valid_idx],
                y[valid_idx],
                seed=run_seed,
            )
            model.eval()
            with torch.no_grad():
                fold_pred = model(X_test_t).numpy().astype(np.float64)
            test_predictions += fold_pred
            n_models += 1
        print(f"Finished fold {fold + 1}/{N_SPLITS}")

    test_predictions /= max(n_models, 1)
    # Experimental band gaps are non-negative.
    test_predictions = np.clip(test_predictions, 0.0, None)

    os.makedirs(os.path.dirname(OUTPUT_PATH), exist_ok=True)
    output = pd.DataFrame(
        {TARGET_COL: test_predictions}, index=test_df.index
    )
    output.index.name = test_df.index.name
    output.to_csv(OUTPUT_PATH)
    print(f"Saved predictions to {OUTPUT_PATH}")


if __name__ == "__main__":
    main()
