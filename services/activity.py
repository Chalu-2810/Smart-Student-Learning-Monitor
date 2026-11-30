from models import db
from models.models import LearningActivity
def log_activity(student_id, activity_type, topic_id=None):
    db.session.add(LearningActivity(student_id=student_id,topic_id=topic_id,activity_type=activity_type))
