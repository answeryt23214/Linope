import sys
from pathlib import Path
sys.path.append(str(Path(__file__).resolve().parent.parent / '.pydeps'))
import h5py
import numpy as np
import pandas as pd

path = Path('benchmark/datasets/pbmc_umap/pbmc.h5ad')
with h5py.File(path, 'r') as f:
    X = f['X'][:]
    raw = f['raw']
    rdata = raw['X/data'][:]
    rindices = raw['X/indices'][:]
    rindptr = raw['X/indptr'][:]
    genes = np.array([x.decode() if isinstance(x, bytes) else x for x in raw['var/index'][:]])
    print('X stats', X.shape, X.min(), X.max(), X.mean(), X.dtype)
    print('raw stats', rdata.min(), rdata.max(), rdata.mean(), len(rdata))
    print('n genes', len(genes))
    print('first 100 genes:', genes[:100].tolist())
    print('\nAll genes >=?')
    print(', '.join(genes.tolist()))
    labels_cat = np.array([x.decode() if isinstance(x, bytes) else x for x in f['obs/bulk_labels/categories'][:]])
    labels = labels_cat[f['obs/bulk_labels/codes'][:]]
    print('\nBulk counts:\n', pd.Series(labels).value_counts())
    print('\nrank_genes_groups names top 15 per group:')
    names = f['uns/rank_genes_groups/names'][:]
    for g in labels_cat:
        vals = names[g][:15]
        vals = [x.decode() if isinstance(x, bytes) else str(x) for x in vals]
        print(g, ':', vals)
    print('\nCheck marker presence:')
    markers = ['CD3D','CD3E','CD3G','CD2','TRAC','CD4','CD8A','CD8B','IL7R','CCR7','CD19','MS4A1','CD79A','CD79B','MZB1','JCHAIN','IGKC','IGHG1','CD14','LYZ','FCGR3A','MS4A7','FCER1A','CST3','CLEC10A','LILRA4','CD34','NKG7','GNLY','FCGR3A','XIST','PPBP']
    for m in markers:
        print(m, m in genes)
    # compute dense from raw
    R = np.zeros((700, len(genes)), dtype=np.float32)
    for i in range(700):
        a, b = rindptr[i], rindptr[i+1]
        R[i, rindices[a:b]] = rdata[a:b]
    print('\nRaw genes mean by bulk label for selected markers:')
    valid = [m for m in markers if m in genes]
    idx = [np.where(genes == m)[0][0] for m in valid]
    df = pd.DataFrame(R[:, idx], columns=valid)
    df['label'] = labels
    print(df.groupby('label').mean().round(2).to_string())
    print('\nTop expressed genes overall:')
    means = R.mean(0)
    order = np.argsort(means)[::-1]
    for i in order[:40]:
        print(genes[i], round(float(means[i]), 2), end='; ')
    print()
    print('\nX columns vs genes match? X first row nonzero positions values:')
    print(X[0, :10])
