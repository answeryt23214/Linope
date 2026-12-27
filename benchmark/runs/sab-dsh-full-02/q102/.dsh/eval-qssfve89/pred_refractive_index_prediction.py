"""Train a MODNet-style neural network for refractive-index prediction.

The program:
1. Loads the pickled MODNet training data and the MP_2018.6 prediction data.
2. Selects the first 300 optimal features from the training MODData object.
3. Trains an ensemble of MODNet networks with layers 128, 64, 32 and ELU
   activations (using 5-fold cross-validation for early stopping).
4. Predicts the refractive index for MP_2018.6 and writes the result to
   pred_results/ref_index_predictions_pred.csv.
"""

from __future__ import annotations

import pickle
import warnings
from pathlib import Path

import numpy as np
import pandas as pd
import torch
import torch.nn as nn
from sklearn.model_selection import KFold
from sklearn.preprocessing import StandardScaler

warnings.filterwarnings("ignore")

BASE_DIR = Path(__file__).resolve().parent
DATA_DIR = BASE_DIR / "benchmark" / "datasets" / "ref_index"
TRAIN_PATH = DATA_DIR / "md_ref_index_train"
TEST_PATH = DATA_DIR / "MP_2018.6"
OUTPUT_PATH = BASE_DIR / "pred_results" / "ref_index_predictions_pred.csv"

N_FEATURES = 300
HIDDEN_NEURONS = [128, 64, 32]
ACTIVATION = "elu"
TARGET_COLUMN = "refractive_index"

SEED = 42
N_FOLDS = 5
EPOCHS = 300
PATIENCE = 30
BATCH_SIZE = 64
LEARNING_RATE = 1e-3
WEIGHT_DECAY = 1e-4
CLIP_VALUE = 4.0


class _DummyObject:
    """Generic placeholder for classes from optional third-party packages.

    The MODData pickle files contain references to modnet/matminer/pymatgen
    featurizer classes. Only the stored DataFrames and feature lists are
    needed here, so those featurizer objects can be loaded as inert
    placeholders without installing those packages.
    """

    def __init__(self, *args, **kwargs):
        pass

    def __setstate__(self, state):
        if isinstance(state, dict):
            self.__dict__.update(state)
        elif isinstance(state, tuple) and len(state) == 2:
            state_dict, slots = state
            if isinstance(state_dict, dict):
                self.__dict__.update(state_dict)
            if isinstance(slots, dict):
                self.__dict__.update(slots)

    def __setitem__(self, key, value):
        self.__dict__[key] = value

    def __getitem__(self, key):
        return self.__dict__[key]

    def append(self, value):
        self.__dict__.setdefault("_items", []).append(value)

    def extend(self, values):
        self.__dict__.setdefault("_items", []).extend(values)


class _MODDataUnpickler(pickle.Unpickler):
    """Unpickler compatible with the MODData pickle files."""

    _keep_modules = {
        "numpy",
        "pandas",
        "sklearn",
        "scipy",
        "builtins",
        "collections",
        "datetime",
        "copyreg",
        "pytz",
    }

    def find_class(self, module, name):
        root = module.split(".", 1)[0]
        if root in self._keep_modules:
            try:
                return super().find_class(module, name)
            except Exception:
                pass
        if module.startswith("modnet") and name == "MODData":
            return _DummyObject
        return type(name, (_DummyObject,), {})


def load_moddata(path: Path):
    with open(path, "rb") as handle:
        return _MODDataUnpickler(handle).load()


class MODNetRegressor(nn.Module):
    """MODNet multilayer perceptron with the requested architecture."""

    def __init__(self, n_features: int):
        super().__init__()
        self.layers = nn.Sequential(
            nn.Linear(n_features, HIDDEN_NEURONS[0]),
            self._activation(),
            nn.Linear(HIDDEN_NEURONS[0], HIDDEN_NEURONS[1]),
            self._activation(),
            nn.Linear(HIDDEN_NEURONS[1], HIDDEN_NEURONS[2]),
            self._activation(),
            nn.Linear(HIDDEN_NEURONS[2], 1),
        )

    @staticmethod
    def _activation():
        if ACTIVATION.lower() == "elu":
            return nn.ELU()
        raise ValueError(f"Unsupported activation: {ACTIVATION}")

    def forward(self, x):
        return self.layers(x).squeeze(-1)


def prepare_features(train_raw: np.ndarray, valid_raw: np.ndarray):
    """Impute missing values using the training mean, scale, and clip."""
    train_raw = np.where(np.isfinite(train_raw), train_raw, np.nan)
    valid_raw = np.where(np.isfinite(valid_raw), valid_raw, np.nan)

    column_means = np.nanmean(train_raw, axis=0)
    column_means = np.where(np.isfinite(column_means), column_means, 0.0)

    train_filled = np.where(np.isnan(train_raw), column_means, train_raw)
    valid_filled = np.where(np.isnan(valid_raw), column_means, valid_raw)

    scaler = StandardScaler()
    train_scaled = scaler.fit_transform(train_filled)
    valid_scaled = scaler.transform(valid_filled)

    # For features that are constant in the training set, set the transformed
    # values to zero so unusual test values cannot dominate the prediction.
    zero_variance = ~np.isfinite(scaler.scale_) | (scaler.scale_ == 0)
    if np.any(zero_variance):
        train_scaled[:, zero_variance] = 0.0
        valid_scaled[:, zero_variance] = 0.0

    train_scaled = np.clip(train_scaled, -CLIP_VALUE, CLIP_VALUE)
    valid_scaled = np.clip(valid_scaled, -CLIP_VALUE, CLIP_VALUE)
    return train_scaled.astype(np.float32), valid_scaled.astype(np.float32)


def train_one_model(
    x_train: np.ndarray,
    y_train: np.ndarray,
    x_valid: np.ndarray,
    y_valid: np.ndarray,
    n_features: int,
    seed: int,
):
    """Train one network with early stopping and return its best state."""
    torch.manual_seed(seed)
    np.random.seed(seed)

    model = MODNetRegressor(n_features)
    optimizer = torch.optim.Adam(
        model.parameters(), lr=LEARNING_RATE, weight_decay=WEIGHT_DECAY
    )
    loss_fn = nn.MSELoss()

    x_train_t = torch.tensor(x_train, dtype=torch.float32)
    y_train_t = torch.tensor(y_train, dtype=torch.float32)
    x_valid_t = torch.tensor(x_valid, dtype=torch.float32)
    y_valid_t = torch.tensor(y_valid, dtype=torch.float32)

    best_loss = float("inf")
    best_state = None
    epochs_without_improvement = 0

    for _ in range(EPOCHS):
        model.train()
        permutation = torch.randperm(len(x_train_t))
        for start in range(0, len(x_train_t), BATCH_SIZE):
            batch_idx = permutation[start : start + BATCH_SIZE]
            optimizer.zero_grad()
            loss = loss_fn(model(x_train_t[batch_idx]), y_train_t[batch_idx])
            loss.backward()
            optimizer.step()

        model.eval()
        with torch.no_grad():
            valid_loss = loss_fn(model(x_valid_t), y_valid_t).item()

        if valid_loss < best_loss - 1e-7:
            best_loss = valid_loss
            best_state = {
                key: value.detach().clone()
                for key, value in model.state_dict().items()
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

    # MODNet's preselected optimal features, limited to the requested count.
    optimal_features = list(train_data.optimal_features)
    features = optimal_features[:N_FEATURES]
    if len(features) != N_FEATURES:
        raise ValueError(
            f"Expected at least {N_FEATURES} optimal features, got {len(features)}"
        )

    train_df = train_data.df_featurized[features]
    test_df = test_data.df_featurized[features]
    target = train_data.df_targets[TARGET_COLUMN]
    x_all_raw = train_df.values.astype(np.float64)
    y_all = target.values.astype(np.float32)
    x_test_raw = test_df.values.astype(np.float64)

    kfold = KFold(n_splits=N_FOLDS, shuffle=True, random_state=SEED)
    predictions_per_fold = []
    fold_scores = []

    for fold_idx, (train_idx, valid_idx) in enumerate(kfold.split(x_all_raw)):
        x_train, x_valid = prepare_features(
            x_all_raw[train_idx], x_all_raw[valid_idx]
        )
        model = train_one_model(
            x_train,
            y_all[train_idx],
            x_valid,
            y_all[valid_idx],
            N_FEATURES,
            seed=SEED + fold_idx,
        )

        model.eval()
        with torch.no_grad():
            valid_pred = model(
                torch.tensor(x_valid, dtype=torch.float32)
            ).numpy()
            valid_rmse = float(
                np.sqrt(np.mean((valid_pred - y_all[valid_idx]) ** 2))
            )
            fold_scores.append(valid_rmse)
            print(
                f"Fold {fold_idx + 1}/{N_FOLDS}: validation RMSE = {valid_rmse:.4f}",
                flush=True,
            )

        # Refit the preprocessing on this fold's training split and transform
        # the prediction dataset in the same way.
        train_idx_global = np.arange(len(y_all))[train_idx]
        train_raw = np.where(
            np.isfinite(x_all_raw[train_idx_global]),
            x_all_raw[train_idx_global],
            np.nan,
        )
        test_raw = np.where(np.isfinite(x_test_raw), x_test_raw, np.nan)
        column_means = np.nanmean(train_raw, axis=0)
        column_means = np.where(np.isfinite(column_means), column_means, 0.0)
        train_filled = np.where(np.isnan(train_raw), column_means, train_raw)
        test_filled = np.where(np.isnan(test_raw), column_means, test_raw)
        scaler = StandardScaler()
        scaler.fit(train_filled)
        x_test_scaled = scaler.transform(test_filled)
        zero_variance = ~np.isfinite(scaler.scale_) | (scaler.scale_ == 0)
        if np.any(zero_variance):
            x_test_scaled[:, zero_variance] = 0.0
        x_test_scaled = np.clip(
            x_test_scaled, -CLIP_VALUE, CLIP_VALUE
        ).astype(np.float32)

        with torch.no_grad():
            test_pred = model(
                torch.tensor(x_test_scaled, dtype=torch.float32)
            ).numpy()
        predictions_per_fold.append(test_pred)

    predictions = np.mean(predictions_per_fold, axis=0)
    print(f"Mean cross-validation RMSE: {np.mean(fold_scores):.4f}")

    OUTPUT_PATH.parent.mkdir(parents=True, exist_ok=True)
    output_idx = test_data.df_featurized.index
    result = pd.DataFrame(
        {TARGET_COLUMN: predictions},
        index=output_idx,
    )
    result.index.name = test_df.index.name or "id"
    result.to_csv(OUTPUT_PATH)
    print(f"Saved {len(result)} predictions to {OUTPUT_PATH}")


if __name__ == "__main__":
    main()
