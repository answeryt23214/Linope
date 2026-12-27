import sys
from pathlib import Path
sys.path.append(str(Path('.pydeps').resolve()))
import h5py, numpy as np
with h5py.File('benchmark/datasets/pbmc_umap/pbmc.h5ad','r') as f:
    umap=f['obsm/X_umap'][:]
    cats=np.array([x.decode() for x in f['obs/bulk_labels/categories'][:]])
    labels=cats[f['obs/bulk_labels/codes'][:]]
for c in cats:
    m=labels==c
    print(f'{c:32s} n={m.sum():3d} center=({umap[m,0].mean():5.2f},{umap[m,1].mean():5.2f})')
