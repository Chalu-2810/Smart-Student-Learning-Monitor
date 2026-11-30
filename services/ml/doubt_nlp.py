"""Optional ML doubt classifier. The legacy keyword classifier remains default."""
import os, joblib
def classify_with_model(text):
    root=os.path.dirname(os.path.dirname(os.path.dirname(__file__)))
    path=os.path.join(root,"models_ml","doubt_classifier.joblib")
    if not os.path.exists(path):
        return {"category":None,"confidence":None,"available":False}
    model=joblib.load(path)
    probabilities=model.predict_proba([text])[0]
    index=int(probabilities.argmax())
    return {"category":str(model.classes_[index]),"confidence":float(probabilities[index]),"available":True}
