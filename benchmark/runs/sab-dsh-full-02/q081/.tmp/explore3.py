import sys
from pathlib import Path
sys.path.append(str(Path(__file__).resolve().parent.parent / '.pydeps'))
import h5py
import numpy as np
import pandas as pd

with h5py.File('benchmark/datasets/pbmc_umap/pbmc.h5ad', 'r') as f:
    genes = np.array([x.decode() if isinstance(x, bytes) else x for x in f['raw/var/index'][:]])
    rdata = f['raw/X/data'][:]
    rindices = f['raw/X/indices'][:]
    rindptr = f['raw/X/indptr'][:]
    n = len(rindptr) - 1
    R = np.zeros((n, len(genes)), dtype=np.float32)
    for i in range(n):
        a, b = rindptr[i], rindptr[i+1]
        R[i, rindices[a:b]] = rdata[a:b]
    labels_cat = np.array([x.decode() if isinstance(x, bytes) else x for x in f['obs/bulk_labels/categories'][:]])
    labels = labels_cat[f['obs/bulk_labels/codes'][:]]
    counts = f['obs/n_counts'][:]
    umap = f['obsm/X_umap'][:]
    print('n_counts stats', counts.min(), counts.max(), np.percentile(counts, [0,10,25,50,75,90,100]))
    print('umap ranges', umap.min(0), umap.max(0))
    cands = ['CD3D','CD3E','CD3G','CD2','CD4','CD8A','CD8B','IL7R','CCR7','MS4A1','CD79A','CD79B','BANK1','MZB1','IGJ','IGLL5','TNFRSF17','TNFRSF13B','FKBP11','LYZ','S100A8','S100A9','C1QA','CTSS','FCGR3A','LST1','AIF1','FCER1A','CLEC10A','CST3','HLA-DRA','IRF8','SPIB','POU2AF1','CD74','HLA-DPB1']
    for m in cands:
        if m not in genes:
            print('MISSING', m); continue
        j = np.where(genes == m)[0][0]
        expr = R[:, j]
        top = pd.Series(expr, index=labels).groupby(level=0).mean().sort_values(ascending=False)
        nonz = (expr > 0).mean() * 100
        print(f'\n{m}: mean={expr.mean():.2f}, nonzero={nonz:.1f}%, max={expr.max():.2f}')
        print(top.round(2).to_string())
