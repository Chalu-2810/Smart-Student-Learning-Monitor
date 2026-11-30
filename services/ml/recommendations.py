"""Rule-based learning actions derived from observed student signals."""
def recommend(features):
    if not features:
        return ["Maintain your learning routine and attempt a new topic."]
    items=[]
    if features.get("avg_score",0)<60: items.append("Review the latest lesson and retake its quiz.")
    if features.get("completion_rate",0)<.5: items.append("Complete one unfinished topic this week.")
    if features.get("open_doubt_count",0)>0: items.append("Revisit your submitted doubts and ask for clarification.")
    if features.get("days_since_last_attempt",0)>7: items.append("Schedule a short practice session today.")
    if features.get("pass_rate",0)<.5: items.append("Practice foundational questions before attempting the next quiz.")
    return items or ["Maintain your learning routine and attempt a new topic."]
