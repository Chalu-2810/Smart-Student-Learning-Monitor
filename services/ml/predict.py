"""Student risk inference with a safe heuristic fallback before model training."""
import os
import joblib
from services.ml.data_pipeline import extract_student_features
from services.ml.explainability import explain_risk
from services.ml.recommendations import recommend

def predict_student_risk(student_id):
    features=extract_student_features(student_id)
    root=os.path.dirname(os.path.dirname(os.path.dirname(__file__)))
    path=os.path.join(root,"models_ml","student_risk_model.joblib")
    model_name="Transparent baseline"
    if os.path.exists(path):
        bundle=joblib.load(path); model=bundle["model"]; model_name=bundle["model_name"]
        import pandas as pd
        X=pd.DataFrame([[features[k] for k in bundle["features"]]],columns=bundle["features"])
        probability=float(model.predict_proba(X)[0][1])
    else:
        probability=float(min(.95,max(.05,.55-(features["avg_score"]-50)/150-
                          features["completion_rate"]*.2+features["open_doubt_count"]*.04)))
    return {"student_id":student_id,"risk_probability":round(probability,3),
            "risk_level":"High" if probability>=.65 else "Medium" if probability>=.35 else "Low",
            "model":model_name,"features":features,"explanations":explain_risk(features),
            "recommendations":recommend(features)}
