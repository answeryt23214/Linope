exec(open('.tmp/proto.py').read().split("rf=RandomForestRegressor")[0])
import numpy as np, pandas as pd, shap
from sklearn.ensemble import RandomForestRegressor
# remove highly collinear features greedily
corr=X.corr().abs()
keep=[]; kept=[]
for c in X.columns:
    if all(corr.loc[c,k] < 0.999 for k in kept):
        keep.append(c); kept.append(c)
Xr=X[keep]
print('after corr filter',Xr.shape)
rf=RandomForestRegressor(n_estimators=500,random_state=42,n_jobs=1)
rf.fit(Xr,y)
sv=shap.TreeExplainer(rf).shap_values(Xr,check_additivity=False)
imp=np.abs(sv).mean(axis=0)
rank=pd.DataFrame({'feature':Xr.columns,'shap':imp}).sort_values('shap',ascending=False)
print(rank.head(30).to_string(index=False))
