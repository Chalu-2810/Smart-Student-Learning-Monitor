"""Transparent model-agnostic factor explanations."""
def explain_risk(features):
    explanations=[]
    checks=[
      ("min_score",lambda x:x<40,"Low minimum quiz score"),
      ("avg_score",lambda x:x<50,"Low average quiz score"),
      ("pass_rate",lambda x:x<.5,"Low quiz pass rate"),
      ("completion_rate",lambda x:x<.5,"Low topic completion"),
      ("days_since_last_attempt",lambda x:x>14,"No recent quiz attempt"),
      ("open_doubt_count",lambda x:x>=2,"Several unresolved doubts"),
      ("recent_activity_count",lambda x:x<2,"Limited recent learning activity")
    ]
    for key,condition,label in checks:
        if condition(features.get(key,0)): explanations.append({"feature":key,"label":label,"value":features.get(key,0)})
    return explanations[:5]
