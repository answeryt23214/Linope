"""Standalone multitask neural network for Clintox (FDA_APPROVED and CT_TOX).

Uses RDKit Morgan fingerprints and a PyTorch multi-task MLP trained with
5-fold cross-validation; test probabilities are averaged across folds.
"""

from pathlib import Path

import numpy as np
import pandas as pd
import torch
import torch.nn as nn
from rdkit import Chem, DataStructs
from rdkit.Chem import AllChem
from sklearn.metrics import roc_auc_score
from sklearn.model_selection import StratifiedKFold

SEED = 42
N_BITS = 2048
RADIUS = 2
EPOCHS = 120
BATCH_SIZE = 64
LR = 1e-3
WEIGHT_DECAY = 1e-4
PATIENCE = 20
N_FOLDS = 5


def smiles_to_fingerprints(smiles_list):
    fps = []
    for smi in smiles_list:
        mol = Chem.MolFromSmiles(str(smi))
        if mol is None:
            fps.append(np.zeros(N_BITS, dtype=np.float32))
        else:
            arr = np.zeros((N_BITS,), dtype=np.float32)
            fp = AllChem.GetMorganFingerprintAsBitVect(mol, RADIUS, nBits=N_BITS)
            DataStructs.ConvertToNumpyArray(fp, arr)
            fps.append(arr)
    return np.stack(fps)


class MultiTaskMLP(nn.Module):
    def __init__(self, in_dim, hidden_dim=512, n_tasks=2):
        super().__init__()
        self.net = nn.Sequential(
            nn.Linear(in_dim, hidden_dim),
            nn.BatchNorm1d(hidden_dim),
            nn.ReLU(),
            nn.Dropout(0.3),
            nn.Linear(hidden_dim, 256),
            nn.BatchNorm1d(256),
            nn.ReLU(),
            nn.Dropout(0.3),
            nn.Linear(256, 128),
            nn.BatchNorm1d(128),
            nn.ReLU(),
            nn.Dropout(0.2),
            nn.Linear(128, n_tasks),
        )

    def forward(self, x):
        return self.net(x)


def train_one_fold(X_tr, y_tr, X_va, y_va, device, seed):
    torch.manual_seed(seed)
    np.random.seed(seed)

    model = MultiTaskMLP(X_tr.shape[1]).to(device)
    optimizer = torch.optim.AdamW(model.parameters(), lr=LR, weight_decay=WEIGHT_DECAY)
    criterion = nn.BCEWithLogitsLoss()

    X_tr_t = torch.tensor(X_tr, dtype=torch.float32, device=device)
    y_tr_t = torch.tensor(y_tr, dtype=torch.float32, device=device)
    X_va_t = torch.tensor(X_va, dtype=torch.float32, device=device)

    n_samples = X_tr_t.shape[0]
    best_loss = float("inf")
    best_state = None
    epochs_no_improve = 0
    y_va_t = torch.tensor(y_va, dtype=torch.float32, device=device)

    for _ in range(EPOCHS):
        model.train()
        perm = torch.randperm(n_samples, device=device)
        for start in range(0, n_samples, BATCH_SIZE):
            idx = perm[start:start + BATCH_SIZE]
            if idx.numel() < 2:
                continue
            optimizer.zero_grad()
            logits = model(X_tr_t[idx])
            loss = criterion(logits, y_tr_t[idx])
            loss.backward()
            optimizer.step()

        model.eval()
        with torch.no_grad():
            val_logits = model(X_va_t)
            val_loss = criterion(val_logits, y_va_t).item()
            val_probs = torch.sigmoid(val_logits).cpu().numpy()

        if val_loss < best_loss - 1e-4:
            best_loss = val_loss
            best_state = {k: v.detach().cpu().clone() for k, v in model.state_dict().items()}
            epochs_no_improve = 0
        else:
            epochs_no_improve += 1
            if epochs_no_improve >= PATIENCE:
                break

    if best_state is not None:
        model.load_state_dict(best_state)
    model.eval()
    with torch.no_grad():
        val_probs = torch.sigmoid(model(X_va_t)).cpu().numpy()
    return model, val_probs


def main():
    root = Path(__file__).resolve().parent
    data_dir = root / "benchmark" / "datasets" / "clintox"
    if not (data_dir / "clintox_train.csv").exists() and (data_dir / "clintox" / "clintox_train.csv").exists():
        data_dir = data_dir / "clintox"

    train_df = pd.read_csv(data_dir / "clintox_train.csv")
    test_df = pd.read_csv(data_dir / "clintox_test.csv")
    task_cols = ["FDA_APPROVED", "CT_TOX"]

    print(f"Train: {train_df.shape}, Test: {test_df.shape}")
    X_train = smiles_to_fingerprints(train_df["smiles"].tolist())
    y_train = train_df[task_cols].values.astype(np.float32)
    X_test = smiles_to_fingerprints(test_df["smiles"].tolist())

    device = torch.device("cuda" if torch.cuda.is_available() else "cpu")
    print(f"Device: {device}")

    oof_preds = np.zeros_like(y_train)
    test_preds = np.zeros((len(test_df), len(task_cols)), dtype=np.float64)

    # Stratify folds on combined label pattern.
    stratify_labels = y_train[:, 0].astype(int) * 2 + y_train[:, 1].astype(int)
    skf = StratifiedKFold(n_splits=N_FOLDS, shuffle=True, random_state=SEED)

    for fold, (tr_idx, va_idx) in enumerate(skf.split(X_train, stratify_labels)):
        model, val_probs = train_one_fold(
            X_train[tr_idx], y_train[tr_idx], X_train[va_idx], y_train[va_idx],
            device, SEED + fold,
        )
        oof_preds[va_idx] = val_probs
        with torch.no_grad():
            test_logits = model(torch.tensor(X_test, dtype=torch.float32, device=device))
            test_probs = torch.sigmoid(test_logits).cpu().numpy()
        test_preds += test_probs / N_FOLDS
        aucs = []
        for i, name in enumerate(task_cols):
            auc = roc_auc_score(y_train[va_idx, i], val_probs[:, i])
            aucs.append(f"{name}={auc:.4f}")
        print(f"Fold {fold + 1}: " + ", ".join(aucs))

    oof_aucs = []
    for i, name in enumerate(task_cols):
        auc = roc_auc_score(y_train[:, i], oof_preds[:, i])
        oof_aucs.append(f"{name}={auc:.4f}")
    print("OOF ROC-AUC: " + ", ".join(oof_aucs))

    out_dir = root / "pred_results"
    out_dir.mkdir(parents=True, exist_ok=True)
    out_df = pd.DataFrame({
        "smiles": test_df["smiles"],
        "FDA_APPROVED": test_preds[:, 0],
        "CT_TOX": test_preds[:, 1],
    })
    out_path = out_dir / "clintox_test_pred.csv"
    out_df.to_csv(out_path, index=False)
    print(f"Saved predictions to {out_path}")


if __name__ == "__main__":
    main()
