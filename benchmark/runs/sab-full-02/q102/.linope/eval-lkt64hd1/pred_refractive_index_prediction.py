#!/usr/bin/env python3
"""MODNet (Material Optimal Descriptor Network) for the refractive index.

Pipeline
--------
1. Load the featurized training set ``md_ref_index_train`` (MODNet/Matminer2023
   features + ``refractive_index`` targets) and the featurized ``MP_2018.6``
   data set for which the refractive index has to be predicted.
2. Select the 300 most relevant, well-behaved input features for
   ``refractive_index`` out of the training features.  The pickled MODNet data
   object already carries the NMI based feature ranking produced by
   ``MODData.feature_selection``; a mutual information ranking is computed as a
   fallback.  Features that are degenerate in the training set or that are
   inconsistently featurized in the MP_2018.6 data (orders of magnitude outside
   the training range) are skipped, so that the network is trained on 300
   meaningful descriptors.
3. Train a MODNet regression network with ``300 -> 128 -> 64 -> 32 -> 1``
   neurons, dense ("nested") connectivity between the layers and ``elu``
   activation.  Every hidden layer receives the concatenation of the network
   input with the outputs of all preceding layers; the linear output neuron
   reads the representation of the last hidden layer.  Training uses Adam with
   an L1 (MAE) loss, target standardisation and early stopping on a held out
   validation split.  A K-fold / multi-seed ensemble of identical MODNet
   networks is averaged, which yields an honest cross-validation estimate of
   the accuracy as well as a variance-reduced final prediction.
4. Predict the refractive index of every material of the MP_2018.6 data set and
   store the result in ``pred_results/ref_index_predictions_pred.csv`` under the
   column name ``refractive_index``.

Notes
-----
*  The benchmark data sets are ``modnet.preprocessing.MODData`` objects.  The
   ``modnet`` package (and its pymatgen/matminer dependencies) is not installed
   in this environment, therefore lightweight stand-ins for those modules are
   registered while unpickling.  Only the tabular attributes
   (``df_featurized``/``df_targets``/``optimal_features...``) are used - no
   structure parsing or featurisation happens here.
*  All non-finite feature values (NaN/inf produced by a few featurisers) are
   replaced by the column mean of the training set before scaling, and the
   features of the MP_2018.6 set are winsorised to the range observed during
   training so that the network never extrapolates far outside its training
   domain.
"""

from __future__ import annotations

import importlib.abc
import importlib.machinery
import os
import sys
import time
import types

import numpy as np
import pandas as pd

# --------------------------------------------------------------------------- #
# Configuration
# --------------------------------------------------------------------------- #
TARGET = "refractive_index"
N_FEATURES = 300                      # number of input features of the MODNet
HIDDEN_NEURONS = (128, 64, 32)        # neurons of the hidden MODNet layers
ACTIVATION = "elu"                    # activation function
N_FOLDS = 5                           # folds of the cross-validation ensemble
SEEDS = (0, 1)                        # random seeds trained per fold
BATCH_SIZE = 128
LEARNING_RATE = 1.0e-3
MAX_EPOCHS = 400
PATIENCE = 40                         # early stopping patience (epochs)

TRAIN_FILE = os.path.join("benchmark", "datasets", "ref_index", "md_ref_index_train")
PREDICT_FILE = os.path.join("benchmark", "datasets", "ref_index", "MP_2018.6")
OUTPUT_FILE = os.path.join("pred_results", "ref_index_predictions_pred.csv")


# --------------------------------------------------------------------------- #
# 1. Loading of the pickled MODNet data objects
# --------------------------------------------------------------------------- #
_STUB_ROOTS = {"modnet", "matminer", "pymatgen", "monty", "ruamel", "uncertainties",
               "ase", "networkx", "palettable", "mendeleev", "yaml"}


class _StubMeta(type):
    """Metaclass giving every attribute access a fresh stub class."""

    def __getattr__(cls, name):  # pragma: no cover - only used while unpickling
        if name.startswith("__"):
            raise AttributeError(name)
        return _make_stub(name)


def _make_stub(name):
    return _StubMeta(str(name), (_StubBase,), {})


class _StubBase:
    """Permissive stand-in for the pymatgen/matminer objects in the pickle."""

    def __init__(self, *args, **kwargs):
        pass

    def __setstate__(self, state):
        if isinstance(state, dict):
            self.__dict__.update(state)

    def __setitem__(self, key, value):
        self.__dict__.setdefault("_items", {})[key] = value

    def __getitem__(self, key):
        return self.__dict__.setdefault("_items", {})[key]

    def __contains__(self, key):
        return key in self.__dict__.setdefault("_items", {})

    def __len__(self):
        return len(self.__dict__.setdefault("_items", {}))

    def __iter__(self):
        return iter(self.__dict__.setdefault("_items", {}))

    def __getattr__(self, name):
        if name.startswith("__"):
            raise AttributeError(name)
        return _make_stub(name)

    def __repr__(self):
        return "<stub>"


def _stub_module_attr(name):
    if name.startswith("__"):
        raise AttributeError(name)
    return _make_stub(name)


class _StubFinder(importlib.abc.MetaPathFinder, importlib.abc.Loader):
    """Import hook creating dummy modules for the missing chemistry packages."""

    def find_spec(self, fullname, path=None, target=None):
        if fullname.split(".")[0] in _STUB_ROOTS:
            spec = importlib.machinery.ModuleSpec(fullname, self, is_package=True)
            spec.submodule_search_locations = []
            return spec
        return None

    def create_module(self, spec):
        module = types.ModuleType(spec.name)
        module.__path__ = []
        module.__getattr__ = _stub_module_attr
        return module

    def exec_module(self, module):
        pass


def load_modnet_data(path):
    """Unpickle a ``MODData`` object without having the modnet stack installed."""
    finder = _StubFinder()
    sys.meta_path.insert(0, finder)
    try:
        for _ in range(50):
            try:
                data = pd.read_pickle(path)
                break
            except ModuleNotFoundError as exc:  # register another missing dependency
                root = (exc.name or "").split(".")[0]
                if not root or root in _STUB_ROOTS or root in ("pandas", "numpy",
                                                               "scipy", "sklearn", "torch"):
                    raise
                _STUB_ROOTS.add(root)
                for mod in [m for m in sys.modules if m.split(".")[0] == root]:
                    del sys.modules[mod]
        else:
            raise RuntimeError(f"could not unpickle {path}")
    finally:
        sys.meta_path = [f for f in sys.meta_path if f is not finder]
        for mod in [m for m in list(sys.modules) if m.split(".")[0] in _STUB_ROOTS]:
            del sys.modules[mod]
    return data


# --------------------------------------------------------------------------- #
# 2. Feature selection
# --------------------------------------------------------------------------- #
def _finite_values(series):
    """Numeric view of a column with +-inf turned into NaN."""
    values = pd.to_numeric(series, errors="coerce").to_numpy(dtype=float)
    values[~np.isfinite(values)] = np.nan
    return values


def _is_transferable(train_values, predict_values, min_std=1e-6, max_ratio=50.0,
                     max_p99_z=50.0, max_frac_outside=0.25):
    """True if a descriptor is informative in training *and* behaves the same way
    on the prediction set (no orders-of-magnitude featurisation mismatch)."""
    a = train_values[np.isfinite(train_values)]
    b = predict_values[np.isfinite(predict_values)]
    if len(a) < 10 or len(b) == 0:
        return False
    std_a, std_b = float(a.std()), float(b.std())
    if not np.isfinite(std_a) or std_a < min_std:          # (nearly) constant
        return False
    if not np.isfinite(std_b) or std_b < min_std:          # (nearly) constant
        return False
    if std_b / std_a > max_ratio or std_a / std_b > max_ratio:
        return False
    z = np.abs((b - a.mean()) / std_a)
    if np.percentile(z, 99.0) > max_p99_z:                 # gross extrapolation
        return False
    if float((z > 5.0).mean()) > max_frac_outside:
        return False
    return True


def select_features(train_data, predict_frame, target_values, n_features=N_FEATURES):
    """Return ``n_features`` relevant and transferable input feature names."""
    train_frame = train_data.df_featurized
    numeric = [c for c in train_frame.columns
               if c in predict_frame.columns
               and pd.api.types.is_numeric_dtype(train_frame[c])
               and pd.api.types.is_numeric_dtype(predict_frame[c])]

    # 'refractive_index' specific ranking produced by MODData.feature_selection
    ranked = None
    by_target = getattr(train_data, "optimal_features_by_target", None)
    if isinstance(by_target, dict) and TARGET in by_target:
        ranked = list(by_target[TARGET])
    elif getattr(train_data, "optimal_features", None):
        ranked = list(train_data.optimal_features)

    candidates = [c for c in (ranked or []) if c in numeric]
    candidates += [c for c in numeric if c not in set(candidates)]
    if len(candidates) < n_features:                        # pragma: no cover
        raise ValueError("not enough numerical features available")

    selected = []
    for name in candidates:
        if _is_transferable(_finite_values(train_frame[name]),
                            _finite_values(predict_frame[name])):
            selected.append(name)
        if len(selected) == n_features:
            break

    if len(selected) < n_features:                          # pragma: no cover
        # Relax the transferability requirement and complete the selection with
        # the remaining strongest descriptors by mutual information.
        from sklearn.feature_selection import mutual_info_regression

        remaining = [c for c in candidates if c not in set(selected)]
        frame = train_frame[remaining].apply(pd.to_numeric, errors="coerce")
        frame = frame.replace([np.inf, -np.inf], np.nan)
        frame = frame.fillna(frame.mean())
        frame = (frame - frame.mean()) / frame.std(ddof=0).replace(0.0, 1.0)
        mi = mutual_info_regression(frame.to_numpy(dtype=float), target_values,
                                    random_state=0)
        for idx in np.argsort(mi)[::-1]:
            selected.append(remaining[idx])
            if len(selected) == n_features:
                break

    return selected[:n_features]


# --------------------------------------------------------------------------- #
# 3. Design matrix handling
# --------------------------------------------------------------------------- #
def fit_preprocessor(train_frame, features):
    """Column means (NaN imputation) plus standardisation / clipping statistics."""
    values = train_frame[features].apply(pd.to_numeric, errors="coerce").to_numpy(dtype=float)
    values[~np.isfinite(values)] = np.nan
    means = np.nanmean(values, axis=0)
    means = np.where(np.isfinite(means), means, 0.0)
    imputed = _impute(values, means)
    center = imputed.mean(axis=0)
    std = imputed.std(axis=0)
    std = np.where(std < 1e-12, 1.0, std)
    scaled = (imputed - center) / std
    return {"features": list(features), "means": means, "center": center, "std": std,
            "low": scaled.min(axis=0), "high": scaled.max(axis=0)}


def transform(frame, prep, clip=False):
    """Impute and standardise features; optionally winsorise to the training range."""
    values = frame[prep["features"]].apply(pd.to_numeric, errors="coerce").to_numpy(dtype=float)
    values[~np.isfinite(values)] = np.nan
    values = _impute(values, prep["means"])
    scaled = (values - prep["center"]) / prep["std"]
    if clip:  # never extrapolate outside the range seen during training
        scaled = np.clip(scaled, prep["low"], prep["high"])
    return scaled


def _impute(values, means):
    values = values.copy()
    rows, cols = np.where(~np.isfinite(values))
    if len(rows):
        values[rows, cols] = means[cols]
    return values


# --------------------------------------------------------------------------- #
# 4. The MODNet model
# --------------------------------------------------------------------------- #
import torch  # noqa: E402  (imported after the unpickling helpers are defined)

nn = torch.nn


class MODNet(nn.Module):
    """MODNet dense block: ``300 -> 128 -> 64 -> 32 -> 1`` with ELU activation.

    Every hidden layer receives the concatenation of the network input and of
    the outputs of all preceding hidden layers (dense / nested connectivity);
    the single linear output neuron reads the last hidden layer.
    """

    def __init__(self, n_features, hidden=HIDDEN_NEURONS, activation=ACTIVATION,
                 n_outputs=1):
        super().__init__()
        activations = {"elu": nn.ELU, "relu": nn.ReLU, "selu": nn.SELU,
                       "tanh": nn.Tanh, "sigmoid": nn.Sigmoid}
        if activation not in activations:
            raise ValueError(f"unsupported activation '{activation}'")
        self.activation = activation
        self.act = activations[activation]()

        self.hidden = nn.ModuleList()
        node_count = n_features
        for n_neurons in hidden:
            self.hidden.append(nn.Linear(node_count, n_neurons))
            node_count += n_neurons  # input + all preceding outputs are concatenated
        self.out = nn.Linear(hidden[-1], n_outputs)

    def forward(self, x):
        features = x
        last = None
        for layer in self.hidden:
            last = self.act(layer(features))
            features = torch.cat([features, last], dim=1)
        return self.out(last)


# --------------------------------------------------------------------------- #
# 5. Training / prediction of a single MODNet
# --------------------------------------------------------------------------- #
def train_modnet(x_train, y_train, x_val, y_val, seed=0):
    """Train one MODNet network with early stopping on the validation MAE."""
    torch.manual_seed(seed)
    np.random.seed(seed)

    y_mean, y_std = float(y_train.mean()), float(y_train.std())
    y_train_s = (y_train - y_mean) / y_std
    y_val_s = (y_val - y_mean) / y_std

    model = MODNet(x_train.shape[1])
    optimiser = torch.optim.Adam(model.parameters(), lr=LEARNING_RATE)
    loss_function = nn.L1Loss()

    x_tr = torch.as_tensor(x_train, dtype=torch.float32)
    y_tr = torch.as_tensor(y_train_s, dtype=torch.float32).view(-1, 1)
    x_va = torch.as_tensor(x_val, dtype=torch.float32)
    y_va = torch.as_tensor(y_val_s, dtype=torch.float32).view(-1, 1)

    n_samples = len(x_tr)
    best_loss, best_state, best_epoch = float("inf"), None, 0
    for epoch in range(MAX_EPOCHS):
        model.train()
        permutation = torch.randperm(n_samples)
        for start in range(0, n_samples, BATCH_SIZE):
            batch = permutation[start:start + BATCH_SIZE]
            optimiser.zero_grad()
            loss = loss_function(model(x_tr[batch]), y_tr[batch])
            loss.backward()
            optimiser.step()

        model.eval()
        with torch.no_grad():
            val_loss = torch.mean(torch.abs(model(x_va) - y_va)).item()
        if val_loss < best_loss - 1e-5:
            best_loss, best_epoch = val_loss, epoch
            best_state = {k: v.detach().clone() for k, v in model.state_dict().items()}
        elif epoch - best_epoch > PATIENCE:
            break

    if best_state is not None:
        model.load_state_dict(best_state)
    model.eval()
    return model, (y_mean, y_std)


def predict_modnet(model, target_stats, x):
    """Predict (in the original units) with a trained MODNet network."""
    y_mean, y_std = target_stats
    model.eval()
    with torch.no_grad():
        out = model(torch.as_tensor(x, dtype=torch.float32)).numpy().ravel()
    return out * y_std + y_mean


# --------------------------------------------------------------------------- #
# 6. Main workflow
# --------------------------------------------------------------------------- #
def main():
    start = time.time()
    workspace = os.path.dirname(os.path.abspath(__file__))

    def resolve(path):
        candidate = os.path.join(workspace, path)
        return candidate if os.path.exists(candidate) else path

    # ---- load the data ---------------------------------------------------- #
    train_data = load_modnet_data(resolve(TRAIN_FILE))
    mp_data = load_modnet_data(resolve(PREDICT_FILE))

    print(f"Training set : {train_data.df_featurized.shape[0]} materials, "
          f"{train_data.df_featurized.shape[1]} features")
    print(f"MP_2018.6    : {mp_data.df_featurized.shape[0]} materials, "
          f"{mp_data.df_featurized.shape[1]} features")

    # ---- target and features --------------------------------------------- #
    y = train_data.df_targets[TARGET].to_numpy(dtype=float)
    keep = np.isfinite(y)
    train_frame = train_data.df_featurized.loc[keep]
    y = y[keep]

    features = select_features(train_data, mp_data.df_featurized, y, N_FEATURES)
    prep = fit_preprocessor(train_frame, features)
    x_train = transform(train_frame, prep)
    x_predict = transform(mp_data.df_featurized, prep, clip=True)
    print(f"Selected {N_FEATURES} input features "
          f"(activation: {ACTIVATION}, hidden layers: {HIDDEN_NEURONS})")

    # ---- cross-validated ensemble of MODNet models ------------------------ #
    from sklearn.model_selection import KFold

    oof = np.zeros(len(y))
    prediction_sum = np.zeros(len(x_predict))
    n_models = 0
    for fold, (train_idx, val_idx) in enumerate(
            KFold(n_splits=N_FOLDS, shuffle=True, random_state=42).split(x_train)):
        fold_predictions = []
        for seed in SEEDS:
            model, stats = train_modnet(x_train[train_idx], y[train_idx],
                                        x_train[val_idx], y[val_idx],
                                        seed=seed + 100 * fold)
            fold_predictions.append(predict_modnet(model, stats, x_train[val_idx]))
            prediction_sum += predict_modnet(model, stats, x_predict)
            n_models += 1
        oof[val_idx] = np.mean(fold_predictions, axis=0)
        print(f"  fold {fold + 1}/{N_FOLDS}: validation MAE = "
              f"{np.mean(np.abs(oof[val_idx] - y[val_idx])):.4f}")

    predictions = prediction_sum / n_models

    mae = float(np.mean(np.abs(oof - y)))
    rmse = float(np.sqrt(np.mean((oof - y) ** 2)))
    ss_res = float(np.sum((oof - y) ** 2))
    ss_tot = float(np.sum((y - y.mean()) ** 2))
    print(f"\nCross-validated performance of the MODNet ensemble "
          f"({N_FOLDS} folds x {len(SEEDS)} seeds):")
    print(f"  MAE  = {mae:.4f}")
    print(f"  RMSE = {rmse:.4f}")
    print(f"  R^2  = {1.0 - ss_res / ss_tot:.4f}")
    print(f"  (training set: n={len(y)}, mean={y.mean():.4f}, std={y.std():.4f})")

    # ---- save the predictions --------------------------------------------- #
    result = pd.DataFrame(
        {TARGET: predictions},
        index=pd.Index(mp_data.df_featurized.index, name=None),
    )
    output_path = resolve(OUTPUT_FILE)
    os.makedirs(os.path.dirname(output_path), exist_ok=True)
    result.to_csv(output_path)

    print(f"\nPredicted refractive index for {len(result)} MP_2018.6 materials")
    print(f"  mean = {predictions.mean():.4f}, std = {predictions.std():.4f}, "
          f"min = {predictions.min():.4f}, max = {predictions.max():.4f}")
    print("  head:\n" + result.head(5).to_string())
    print(f"\nPredictions written to {OUTPUT_FILE}  ({time.time() - start:.0f} s)")
    return result


if __name__ == "__main__":
    main()
