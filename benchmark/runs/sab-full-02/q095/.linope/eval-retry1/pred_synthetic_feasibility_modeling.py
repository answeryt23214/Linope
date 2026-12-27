"""Train a synthetic feasibility model (SCScore) on tox21 molecules.

The model is DeepChem's ScScoreModel. Molecules are featurized with chiral
ECFP fingerprints (radius 2, 512 bits), and pairwise comparisons are labeled
using SMILES length as the ground-truth synthetic complexity metric.
"""

import os
import pickle
import sys

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
LOCAL_DEPS = os.path.join(BASE_DIR, ".pydeps")
if os.path.isdir(LOCAL_DEPS) and LOCAL_DEPS not in sys.path:
    sys.path.insert(0, LOCAL_DEPS)

# DeepChem 2.8's Keras-based models use the Keras 2 legacy optimizer API.
os.environ.setdefault("TF_USE_LEGACY_KERAS", "1")
os.environ.setdefault("TF_CPP_MIN_LOG_LEVEL", "3")

import numpy as np
import deepchem as dc
from deepchem.data import NumpyDataset
from deepchem.feat import CircularFingerprint
from deepchem.models import ScScoreModel
from rdkit import Chem


N_FEATURES = 512
RADIUS = 2
N_PAIRS = 100000
N_EPOCHS = 20
BATCH_SIZE = 100
RANDOM_SEED = 42


def resolve_dataset_dir():
    candidates = [
        os.path.join(BASE_DIR, "benchmark", "datasets", "tox21"),
        os.path.join(os.getcwd(), "benchmark", "datasets", "tox21"),
    ]
    for path in candidates:
        if os.path.isdir(path):
            return path
    raise FileNotFoundError("Could not locate benchmark/datasets/tox21")


def load_dataset(path):
    with open(path, "rb") as f:
        return pickle.load(f)


def main():
    dataset_dir = resolve_dataset_dir()
    train_dataset = load_dataset(os.path.join(dataset_dir, "train_mols.pkl"))
    test_dataset = load_dataset(os.path.join(dataset_dir, "test_mols.pkl"))

    # Featurize all molecules with chiral ECFP (radius 2, 512 dimensions).
    featurizer = CircularFingerprint(
        radius=RADIUS, size=N_FEATURES, chiral=True
    )
    train_features = np.asarray(
        featurizer.featurize(train_dataset.X), dtype=np.float32
    )
    test_features = np.asarray(
        featurizer.featurize(test_dataset.X), dtype=np.float32
    )

    # SMILES length is the ground-truth complexity metric.
    train_smiles_lengths = np.array(
        [len(Chem.MolToSmiles(mol)) for mol in train_dataset.X],
        dtype=np.int64,
    )

    # Build 100000 ordered molecule pairs. A pair gets +1 when the first
    # molecule is more complex than the second, and 0 otherwise.
    rng = np.random.default_rng(RANDOM_SEED)
    n_train = len(train_features)
    idx1_parts = []
    idx2_parts = []
    label_parts = []
    collected = 0

    while collected < N_PAIRS:
        needed = N_PAIRS - collected
        sample_size = max(needed * 2, 10000)
        i = rng.integers(0, n_train, size=sample_size)
        j = rng.integers(0, n_train, size=sample_size)
        len_i = train_smiles_lengths[i]
        len_j = train_smiles_lengths[j]
        different = len_i != len_j
        i = i[different]
        j = j[different]
        len_i = len_i[different]
        len_j = len_j[different]
        if len(i) > needed:
            i = i[:needed]
            j = j[:needed]
            len_i = len_i[:needed]
            len_j = len_j[:needed]
        labels = np.where(len_i > len_j, 1.0, 0.0).astype(np.float32)
        idx1_parts.append(i)
        idx2_parts.append(j)
        label_parts.append(labels)
        collected += len(i)

    idx1 = np.concatenate(idx1_parts)
    idx2 = np.concatenate(idx2_parts)
    pair_labels = np.concatenate(label_parts).reshape(-1, 1)

    pair_features = np.empty(
        (N_PAIRS, 2, N_FEATURES), dtype=np.float32
    )
    pair_features[:, 0, :] = train_features[idx1]
    pair_features[:, 1, :] = train_features[idx2]
    pair_weights = np.ones((N_PAIRS, 1), dtype=np.float32)

    pair_dataset = NumpyDataset(
        X=pair_features, y=pair_labels, w=pair_weights, ids=None
    )

    model_dir = os.path.join(BASE_DIR, "scscore_model")
    model = ScScoreModel(
        n_features=N_FEATURES,
        layer_sizes=[300, 300, 300],
        dropouts=0.0,
        batch_size=BATCH_SIZE,
        learning_rate=0.001,
        model_dir=model_dir,
    )
    model.fit(pair_dataset, nb_epoch=N_EPOCHS)

    # Predict complexity scores for the test molecules.
    test_pairs = np.stack([test_features, test_features], axis=1).astype(
        np.float32
    )
    test_pair_dataset = NumpyDataset(test_pairs, None, None, None)
    pred_scores = model.predict(test_pair_dataset)[0][:, 0]

    out_dir = os.path.join(BASE_DIR, "pred_results")
    os.makedirs(out_dir, exist_ok=True)
    out_path = os.path.join(out_dir, "tox21_mol_scscores_pred.npy")
    np.save(out_path, pred_scores)
    print(f"Saved predictions to {out_path} (shape={pred_scores.shape})")


if __name__ == "__main__":
    main()

