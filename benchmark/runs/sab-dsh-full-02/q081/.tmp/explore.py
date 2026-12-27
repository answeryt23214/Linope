import sys
from pathlib import Path
sys.path.append(str(Path(__file__).resolve().parent.parent / '.pydeps'))
import h5py
import numpy as np

path = Path('benchmark/datasets/pbmc_umap/pbmc.h5ad')
with h5py.File(path, 'r') as f:
    def show(name, obj):
        if isinstance(obj, h5py.Dataset):
            val = ''
            if obj.shape == () or obj.size <= 20:
                try:
                    v = obj[()]
                    if isinstance(v, bytes):
                        v = v.decode('utf-8', errors='replace')
                    val = f' = {v!r}'
                except Exception as e:
                    val = f' (err {e})'
            print(f'D {name}: shape={obj.shape} dtype={obj.dtype}{val}')
        else:
            keys = list(obj.keys())
            print(f'G {name}: keys={keys[:30]}' + (' ...' if len(keys) > 30 else ''))
    f.visititems(show)
    print('\n--- root attrs ---')
    for k, v in f.attrs.items():
        print(k, v)
    print('\n--- obs attrs ---')
    for k, v in f['obs'].attrs.items():
        print(k, v)
    print('\n--- var attrs ---')
    for k, v in f['var'].attrs.items():
        print(k, v)
    print('\n--- obsm ---')
    for k in f['obsm'].keys():
        print(k, f['obsm'][k].shape, dict(f['obsm'][k].attrs))
    print('\n--- obs columns ---')
    for k in f['obs'].keys():
        o = f['obs'][k]
        print(k, o.shape, o.dtype, dict(o.attrs))
    print('\n--- var columns ---')
    for k in f['var'].keys():
        o = f['var'][k]
        print(k, o.shape, o.dtype, dict(o.attrs))
    print('\n--- layers ---')
    if 'layers' in f:
        for k in f['layers'].keys():
            print(k, f['layers'][k].shape, dict(f['layers'][k].attrs))
    print('\n--- uns ---')
    def showuns(name, obj):
        if isinstance(obj, h5py.Dataset):
            print('D', name, obj.shape, obj.dtype)
        else:
            print('G', name, list(obj.keys()))
    f['uns'].visititems(showuns)
