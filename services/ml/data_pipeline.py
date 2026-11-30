"""Input validation and extraction of features from persisted student records."""
from models.models import QuizAttempt, Doubt, Topic, LearningActivity
from services.ml.feature_engineering import build_feature_row, FEATURES

def extract_student_features(student_id):
    attempts=QuizAttempt.query.filter_by(student_id=student_id).all()
    doubts=Doubt.query.filter_by(student_id=student_id).all()
    activities=LearningActivity.query.filter_by(student_id=student_id).all()
    return build_feature_row(attempts,activities,doubts,Topic.query.filter_by(is_active=True).count())

def validate_feature_row(row):
    missing=set(FEATURES)-set(row)
    if missing: raise ValueError("Missing features: "+", ".join(sorted(missing)))
    return {key:float(row[key]) for key in FEATURES}
