import json, re, numpy as np, pandas as pd
from sklearn.ensemble import RandomForestRegressor
from sklearn.model_selection import KFold, cross_val_score
import shap

df=pd.read_excel('benchmark/datasets/mat_diffusion/diffusion_data_nofeatures_new.xlsx')
DATA=json.load(open('.tmp/element_data.json'))

def parse_comp(s):
    toks=re.findall(r'([A-Z][a-z]?)(\d*)', str(s))
    counts={}
    for el,num in toks:
        if not el: continue
        counts[el]=counts.get(el,0)+(int(num) if num else 1)
    tot=sum(counts.values())
    return {el:c/tot for el,c in counts.items() if c>0}

def featurize(comp):
    els=list(comp); frac=np.array([comp[e] for e in els],dtype=float)
    feats={}
    feats['stoich_n_elements']=float(len(els))
    feats['stoich_max_fraction']=float(frac.max())
    feats['stoich_min_fraction']=float(frac.min())
    feats['stoich_entropy']=float(-np.sum(frac*np.log(frac+1e-12)))
    for p in (2,3,5,7,10):
        feats[f'stoich_l{p}_norm']=float(np.sum(frac**p)**(1/p))
    for prop in DATA[els[0]]:
        vals=np.array([DATA[e][prop] for e in els],dtype=float)
        mean=float(np.sum(frac*vals))
        feats[f'{prop}_mean']=mean
        feats[f'{prop}_avg_dev']=float(np.sum(frac*np.abs(vals-mean)))
        feats[f'{prop}_std']=float(np.sqrt(np.sum(frac*(vals-mean)**2)))
        feats[f'{prop}_min']=float(vals.min())
        feats[f'{prop}_max']=float(vals.max())
        feats[f'{prop}_range']=float(vals.max()-vals.min())
    # nonlinear ratios / mismatch descriptors for key properties
    for prop in ['Electronegativity','CovalentRadius','AtomicRadius','MeltingT','AtomicWeight','HeatFusion','BulkModulus','NValence','phi','n_ws^third']:
        vals=np.array([DATA[e][prop] for e in els],dtype=float)
        mean=float(np.sum(frac*vals)); lo=float(vals.min()); hi=float(vals.max())
        feats[f'{prop}_ratio_min_max']=lo/(hi+1e-12)
        feats[f'{prop}_rel_range']=(hi-lo)/(abs(mean)+1e-12)
    return feats

comps=[parse_comp(c) for c in df['Material compositions joined']]
rows=[featurize(c) for c in comps]
X=pd.DataFrame(rows)
y=df['E_regression'].to_numpy()
print('raw X',X.shape)
# drop constant
nun=X.nunique(dropna=False)
X=X.loc[:,nun>1]
print('nonconstant',X.shape)
print('nan/inf',X.isna().sum().sum(),np.isinf(X.values).sum())
X=X.replace([np.inf,-np.inf],np.nan).fillna(X.median())

rf=RandomForestRegressor(n_estimators=600,random_state=42,n_jobs=1,min_samples_leaf=1,max_features=1.0)
rf.fit(X,y)
cv=KFold(5,shuffle=True,random_state=42)
scores=cross_val_score(RandomForestRegressor(n_estimators=300,random_state=42,n_jobs=1),X,y,cv=cv,scoring='r2')
print('CV R2 all',scores.mean(),scores.std())
expl=shap.TreeExplainer(rf)
sv=expl.shap_values(X,check_additivity=False)
print('sv shape',np.array(sv).shape)
imp=np.abs(sv).mean(axis=0)
rank=pd.DataFrame({'feature':X.columns,'shap':imp}).sort_values('shap',ascending=False)
print(rank.head(40).to_string(index=False))
sel=rank.head(20)['feature'].tolist()
Xsel=X[sel]
scores2=cross_val_score(RandomForestRegressor(n_estimators=300,random_state=42,n_jobs=1),Xsel,y,cv=cv,scoring='r2')
print('CV R2 top20',scores2.mean(),scores2.std())
print('top20',sel)
