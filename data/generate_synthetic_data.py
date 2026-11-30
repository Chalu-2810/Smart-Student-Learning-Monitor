"""Generate synthetic student-risk data without target leakage.
The target is generated from latent ability/engagement; observed features are noisy
measurements and are not used to construct a target from a direct threshold.
"""
import os, sys
import numpy as np
import pandas as pd
sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))
from services.ml.feature_engineering import FEATURES

def generate(n=1400, seed=42):
    rng=np.random.default_rng(seed)
    ability=rng.normal(0,1,n); engagement=rng.normal(0,1,n)
    risk_logit=-0.9-1.15*ability-0.85*engagement+rng.normal(0,0.8,n)
    probability=1/(1+np.exp(-risk_logit))
    y=(rng.random(n)<probability).astype(int)
    X={}
    for f in FEATURES:
        if f in ("avg_score","min_score","max_score"):
            X[f]=np.clip(66+ability*15+rng.normal(0,10,n),0,100)
        elif f in ("pass_rate","completion_rate"):
            X[f]=np.clip(.65+ability*.15+engagement*.12+rng.normal(0,.15,n),0,1)
        elif f in ("score_std","days_since_last_attempt","doubt_count","open_doubt_count"):
            X[f]=np.maximum(0, rng.normal(4+2*y,2,n))
        elif f in ("score_trend",):
            X[f]=ability*8+rng.normal(0,8,n)
        else:
            X[f]=np.maximum(0, 5+engagement*2-1.5*y+rng.normal(0,3,n))
    df=pd.DataFrame(X,columns=FEATURES); df["at_risk"]=y
    return df

if __name__=="__main__":
    out=os.path.join(os.path.dirname(__file__),"student_risk_synthetic.csv")
    generate().to_csv(out,index=False); print(f"Saved {out}")
