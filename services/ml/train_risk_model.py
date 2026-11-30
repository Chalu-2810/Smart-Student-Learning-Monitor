"""Train risk classifiers; model selection prioritizes recall, then F1."""
import os, sys, json
import joblib
from sklearn.model_selection import train_test_split, GridSearchCV, StratifiedKFold
from sklearn.pipeline import Pipeline
from sklearn.preprocessing import StandardScaler
from sklearn.linear_model import LogisticRegression
from sklearn.ensemble import RandomForestClassifier, GradientBoostingClassifier
from sklearn.metrics import recall_score, f1_score, roc_auc_score, accuracy_score, classification_report
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(__file__))))
from data.generate_synthetic_data import generate
from services.ml.feature_engineering import FEATURES

def train():
    df=generate()
    X=df[FEATURES]; y=df.at_risk
    Xtr,Xte,ytr,yte=train_test_split(X,y,test_size=.2,random_state=42,stratify=y)
    models={
      "LogisticRegression":(Pipeline([("scale",StandardScaler()),("model",LogisticRegression(max_iter=1500,class_weight="balanced"))]),{"model__C":[.1,1]}),
      "RandomForest":(RandomForestClassifier(class_weight="balanced",random_state=42),{"n_estimators":[100],"max_depth":[None,8]}),
      "GradientBoosting":(GradientBoostingClassifier(random_state=42),{"n_estimators":[100],"learning_rate":[.05,.1]})
    }
    cv=StratifiedKFold(n_splits=5,shuffle=True,random_state=42)
    results={}; best=None
    for name,(est,grid) in models.items():
        search=GridSearchCV(est,grid,cv=cv,scoring="recall",n_jobs=1)
        search.fit(Xtr,ytr); pred=search.predict(Xte)
        prob=search.predict_proba(Xte)[:,1]
        metrics={"recall":float(recall_score(yte,pred)),"f1":float(f1_score(yte,pred)),
                 "roc_auc":float(roc_auc_score(yte,prob)),"accuracy":float(accuracy_score(yte,pred)),
                 "best_params":search.best_params_}
        results[name]=metrics
        rank=(metrics["recall"],metrics["f1"],metrics["roc_auc"])
        if best is None or rank>best[0]: best=(rank,name,search.best_estimator_)
    root=os.path.dirname(os.path.dirname(os.path.dirname(__file__)))
    os.makedirs(os.path.join(root,"models_ml"),exist_ok=True)
    joblib.dump({"model":best[2],"features":FEATURES,"model_name":best[1]},
                os.path.join(root,"models_ml","student_risk_model.joblib"))
    with open(os.path.join(root,"models_ml","training_metrics.json"),"w") as f:
        json.dump({"selected_model":best[1],"models":results,"target":"synthetic at-risk label"},f,indent=2)
    print(json.dumps({"selected_model":best[1],"models":results},indent=2))
    return results
if __name__=="__main__": train()
