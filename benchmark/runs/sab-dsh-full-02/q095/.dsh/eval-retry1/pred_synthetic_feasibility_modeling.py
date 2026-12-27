import os

# DeepChem's TensorFlow-based ScScoreModel expects legacy Keras when TensorFlow
# is available.  In environments without TensorFlow, the PyTorch fallback
# below mirrors deepchem.models.scscore.ScScoreModel.
os.environ.setdefault("TF_USE_LEGACY_KERAS", "1")

import pickle
import random

import numpy as np
import torch
import torch.nn as nn

import deepchem as dc
from rdkit import Chem


class TorchScScoreModel(nn.Module):
    """PyTorch equivalent of deepchem.models.scscore.ScScoreModel.

    Molecules are featurized with 512-dimensional chirality-aware ECFP
    fingerprints (radius 2).  A shared MLP maps each fingerprint to a scalar
    complexity score via sigmoid(raw) * 4 + 1, and training uses the same
    pairwise hinge objective as DeepChem's ScScoreModel.
    """

    def __init__(self,
                 n_features,
                 layer_sizes=(300, 300, 300),
                 dropouts=0.0,
                 batch_size=100,
                 learning_rate=0.001,
                 **kwargs):
        super(TorchScScoreModel, self).__init__()
        self.n_features = n_features
        self.layer_sizes = list(layer_sizes)
        self.dropout = dropouts
        self.batch_size = batch_size
        self.learning_rate = learning_rate
        self.device = torch.device("cpu")

        layers = []
        in_features = n_features
        for layer_size in self.layer_sizes:
            linear = nn.Linear(in_features, layer_size)
            nn.init.xavier_uniform_(linear.weight)
            nn.init.zeros_(linear.bias)
            layers.append(linear)
            layers.append(nn.ReLU())
            if dropouts > 0.0:
                layers.append(nn.Dropout(p=dropouts))
            in_features = layer_size
        readout = nn.Linear(in_features, 1)
        nn.init.xavier_uniform_(readout.weight)
        nn.init.zeros_(readout.bias)
        layers.append(readout)
        self.network = nn.Sequential(*layers)
        self.optimizer = torch.optim.Adam(self.parameters(),
                                          lr=learning_rate,
                                          eps=1e-7)
        self.to(self.device)

    def _raw_readout(self, features):
        return self.network(features).squeeze(-1)

    def _score_from_raw(self, raw):
        return torch.sigmoid(raw) * 4.0 + 1.0

    def fit(self, dataset, nb_epoch=20, **kwargs):
        X = np.asarray(dataset.X, dtype=np.float32)
        y = np.asarray(dataset.y, dtype=np.float32).reshape(-1)
        n_samples = X.shape[0]
        batch_size = min(self.batch_size, n_samples)
        rng = np.random.default_rng()

        self.train()
        for epoch in range(nb_epoch):
            order = rng.permutation(n_samples)
            epoch_losses = []
            for start in range(0, n_samples, batch_size):
                idx = order[start:start + batch_size]
                if len(idx) == 0:
                    continue
                batch_x = torch.from_numpy(X[idx]).to(self.device)
                batch_y = torch.from_numpy(y[idx]).to(self.device)

                m1 = batch_x[:, 0, :]
                m2 = batch_x[:, 1, :]
                # Shared network applied to both molecules in the pair.
                raw = self._raw_readout(torch.cat([m1, m2], dim=0))
                n = m1.shape[0]
                raw_m1 = raw[:n]
                raw_m2 = raw[n:]
                # Difference of pre-sigmoid readouts, as in DeepChem's model.
                diff = raw_m1 - raw_m2
                # DeepChem HingeLoss with labels in {0, 1}.
                loss = torch.clamp(1.0 - batch_y * diff, min=0.0).mean()

                self.optimizer.zero_grad()
                loss.backward()
                self.optimizer.step()
                epoch_losses.append(float(loss.detach().cpu()))
            if (epoch + 1) % 5 == 0 or epoch == 0:
                print(f"Epoch {epoch + 1}/{nb_epoch} - loss: "
                      f"{np.mean(epoch_losses):.4f}", flush=True)
        return self

    def predict_mols(self, mols):
        featurizer = dc.feat.CircularFingerprint(size=self.n_features,
                                                 radius=2,
                                                 chiral=True)
        features = featurizer.featurize(mols)
        features = np.asarray(features, dtype=np.float32)
        self.eval()
        with torch.no_grad():
            raw = self._raw_readout(torch.from_numpy(features).to(self.device))
            scores = self._score_from_raw(raw)
        return scores.cpu().numpy()


def create_dataset(fingerprints, smiles_lens, ds_size=100000):
    """Create random molecular pairs ranked by SMILES length complexity.

    Dataset.X has shape (sample_id, molecule_id, features), and Dataset.y is 1
    if the first molecule in a pair has the longer SMILES string, otherwise 0.
    """
    X, y = [], []
    all_data = list(zip(fingerprints, smiles_lens))
    n_mols = len(all_data)
    while len(y) < ds_size:
        i1 = random.randrange(0, n_mols)
        i2 = random.randrange(0, n_mols)
        m1 = all_data[i1]
        m2 = all_data[i2]
        if m1[1] == m2[1]:
            continue
        if m1[1] > m2[1]:
            y.append(1.0)
        else:
            y.append(0.0)
        X.append([m1[0], m2[0]])
    X = np.asarray(X, dtype=np.float32)
    y = np.asarray(y, dtype=np.float32).reshape(-1, 1)
    return dc.data.NumpyDataset(X, y)


def main():
    random.seed(0)
    np.random.seed(0)
    torch.manual_seed(0)

    train_mols = pickle.load(
        open("benchmark/datasets/tox21/train_mols.pkl", "rb"))
    test_mols = pickle.load(
        open("benchmark/datasets/tox21/test_mols.pkl", "rb"))

    n_features = 512
    featurizer = dc.feat.CircularFingerprint(size=n_features,
                                             radius=2,
                                             chiral=True)
    train_features = featurizer.featurize(train_mols.X)
    train_smiles_len = [
        len(Chem.MolToSmiles(x)) for x in train_mols.X
    ]
    train_dataset = create_dataset(train_features, train_smiles_len, 100000)

    # Use DeepChem's ScScoreModel when TensorFlow is installed; otherwise use
    # the architecture- and objective-compatible PyTorch implementation.
    if hasattr(dc.models, "ScScoreModel"):
        model = dc.models.ScScoreModel(n_features=n_features)
        model.fit(train_dataset, nb_epoch=20)
        mol_scores = model.predict_mols(test_mols.X)
    else:
        model = TorchScScoreModel(n_features=n_features)
        model.fit(train_dataset, nb_epoch=20)
        mol_scores = model.predict_mols(test_mols.X)

    os.makedirs("pred_results", exist_ok=True)
    np.save("pred_results/tox21_mol_scscores_pred.npy", mol_scores)


if __name__ == "__main__":
    main()
