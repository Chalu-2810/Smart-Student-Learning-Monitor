"""Canonical 22-feature schema shared by training and inference."""
FEATURES = [
    "avg_score", "min_score", "max_score", "score_std", "pass_rate",
    "attempt_count", "topics_attempted", "completion_rate", "days_since_last_attempt",
    "activity_count", "topic_views", "quiz_starts", "quiz_completions",
    "doubt_count", "open_doubt_count", "avg_doubt_difficulty", "doubt_rate",
    "active_days", "activity_per_active_day", "recent_activity_count",
    "score_trend", "engagement_score"
]

def build_feature_row(attempts, activities, doubts, total_topics=3):
    scores = [float(a.percentage) for a in attempts]
    now = __import__("datetime").datetime.utcnow()
    days = (now - max((a.completed_at for a in attempts), default=now)).days
    types = [a.activity_type for a in activities]
    active_days = len({a.created_at.date() for a in activities})
    recent = sum(1 for a in activities if (now-a.created_at).days <= 7)
    ordered = sorted(attempts, key=lambda x: x.completed_at)
    trend = (scores[-1]-scores[0]) if len(scores)>1 else 0.0
    n = len(scores)
    dcount = len(doubts)
    values = {
      "avg_score": sum(scores)/n if n else 0, "min_score": min(scores) if n else 0,
      "max_score": max(scores) if n else 0,
      "score_std": __import__("statistics").pstdev(scores) if n>1 else 0,
      "pass_rate": sum(s>=40 for s in scores)/n if n else 0,
      "attempt_count": n, "topics_attempted": len({a.topic_id for a in attempts}),
      "completion_rate": min(len({a.topic_id for a in attempts})/max(total_topics,1),1),
      "days_since_last_attempt": days, "activity_count": len(activities),
      "topic_views": types.count("topic_view"), "quiz_starts": types.count("quiz_start"),
      "quiz_completions": types.count("quiz_complete"), "doubt_count": dcount,
      "open_doubt_count": sum(1 for d in doubts if d.status=="New"),
      "avg_doubt_difficulty": (sum({"Easy":1,"Medium":2,"Hard":3}.get(d.difficulty,2) for d in doubts)/dcount) if dcount else 0,
      "doubt_rate": dcount/max(n,1), "active_days": active_days,
      "activity_per_active_day": len(activities)/max(active_days,1),
      "recent_activity_count": recent, "score_trend": trend,
      "engagement_score": min(1.0,(len(activities)+2*n)/20)
    }
    return {k: float(values[k]) for k in FEATURES}
