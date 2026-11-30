"""Weak-supervision TF-IDF doubt classifier; scores reflect noisy heuristic labels."""
import os, sys, joblib
from sklearn.feature_extraction.text import TfidfVectorizer
from sklearn.linear_model import LogisticRegression
from sklearn.pipeline import Pipeline
from sklearn.model_selection import train_test_split
from sklearn.metrics import accuracy_score
CORPUS={
 "Conceptual":["what is machine learning","explain the concept","why does this happen","difference between supervised and unsupervised"],
 "Code/Implementation":["python code error","how to implement this in python","syntax error in function","debug this program"],
 "Mathematical":["calculate the probability","derive this equation","matrix multiplication steps","solve this formula"],
 "Application":["where is this used","real world application","when should we use this algorithm","practical example"]
}
def train():
    texts=[]; labels=[]
    for label,examples in CORPUS.items():
        for phrase in examples:
            for prefix in ("","please explain ","i have a doubt: "):
                texts.append(prefix+phrase); labels.append(label)
    Xtr,Xte,ytr,yte=train_test_split(texts,labels,test_size=.25,random_state=42,stratify=labels)
    model=Pipeline([("tfidf",TfidfVectorizer(ngram_range=(1,2))),("clf",LogisticRegression(max_iter=1000))])
    model.fit(Xtr,ytr); accuracy=accuracy_score(yte,model.predict(Xte))
    root=os.path.dirname(os.path.dirname(os.path.dirname(__file__)))
    os.makedirs(os.path.join(root,"models_ml"),exist_ok=True)
    joblib.dump(model,os.path.join(root,"models_ml","doubt_classifier.joblib"))
    print({"weak_label_holdout_accuracy":round(float(accuracy),3),"warning":"weak labels, not ground truth"})
    return accuracy
if __name__=="__main__": train()
