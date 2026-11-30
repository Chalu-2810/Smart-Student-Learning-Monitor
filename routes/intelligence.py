from flask import Blueprint, render_template, redirect, url_for, flash, jsonify, abort, current_app
from flask_login import current_user
from functools import wraps
from services import analytics, exports, intelligence, ml_eval
from services.security import limiter
from services.ml.predict import predict_student_risk
from models import db

intelligence_bp=Blueprint("intelligence",__name__,url_prefix="/intelligence")
def teacher_required(f):
    @wraps(f)
    def wrapper(*args,**kwargs):
        if not current_user.is_authenticated or not current_user.is_teacher():
            return redirect(url_for("auth.login",role="teacher"))
        return f(*args,**kwargs)
    return wrapper
def student_required(f):
    @wraps(f)
    def wrapper(*args,**kwargs):
        if not current_user.is_authenticated or not current_user.is_student():
            return redirect(url_for("auth.login",role="student"))
        return f(*args,**kwargs)
    return wrapper

@intelligence_bp.route("/teacher")
@teacher_required
def overview():
    return render_template("intelligence/overview.html",data=intelligence.class_overview(),
      topics=intelligence.topic_intelligence(),doubts=intelligence.doubt_intelligence(),
      quality=intelligence.data_quality(),ov=analytics.overview(),model=ml_eval.artifact_info(),
      evaluation=ml_eval.evaluate())

@intelligence_bp.route("/lab")
@teacher_required
def lab():
    """Data Science Lab: read-only evaluation of the saved model on its own synthetic held-out split.
    No student record is read except by the drift check, which returns scalar per-feature aggregates only."""
    evaluation=ml_eval.evaluate()
    drift=ml_eval.drift_report()
    return render_template("intelligence/lab.html",ev=evaluation,sp=ml_eval.chart_specs(evaluation),info=ml_eval.artifact_info(),drift=drift,
      matrix=ml_eval.capability_matrix(evaluation,drift),doubt=ml_eval.doubt_classifier_info(),
      quality=intelligence.data_quality())

@intelligence_bp.route("/export/model-evaluation.csv")
@teacher_required
@limiter.limit("30 per minute")
def export_model_evaluation():
    """Model evaluation report. Every row is labelled synthetic; it contains no student data at all."""
    ev=ml_eval.evaluate()
    if not ev.get("available"):
        abort(404)
    label="Synthetic hold-out"
    rows=[["Notice","Warning",ev["warning"],label],
          ["Model","Name",ev["model_name"],label],
          ["Split","Training rows",ev["split"]["train_rows"],label],
          ["Split","Test rows",ev["split"]["test_rows"],label],
          ["Split","Test positives",ev["split"]["test_positives"],label],
          ["Split","Decision threshold",ev["threshold"],label]]
    for k,v in ev["confusion"].items():
        rows.append(["Confusion matrix",k,v,label])
    for k,v in ev["scores"].items():
        rows.append(["Scores",k,v,label])
    for k in ("roc_auc","pr_auc","brier","brier_baseline"):
        rows.append(["Scores",k,ev[k],label])
    for r in ev["permutation_importance"]:
        rows.append(["Permutation importance (ROC-AUC drop)",r["feature"],r["mean"],label])
    for r in ev["coefficients"] or []:
        rows.append(["Model weights",r["feature"],r["coefficient"],label])
    return exports.csv_response("model-evaluation",["Section","Item","Value","Data"],rows)

@intelligence_bp.route("/api/lab/evaluation")
@teacher_required
def lab_evaluation_api():
    return jsonify(ml_eval.evaluate())

@intelligence_bp.route("/api/lab/drift")
@teacher_required
def lab_drift_api():
    return jsonify(ml_eval.drift_report())

@intelligence_bp.route("/student")
@student_required
def student():
    return render_template("intelligence/student.html",result=predict_student_risk(current_user.id))
@intelligence_bp.route("/retrain", methods=["POST"])
@teacher_required
def retrain():
    # Development/testing convenience only. In production training is CLI-only (flask train-risk-model):
    # ALLOW_WEB_RETRAIN cannot be enabled there, and the route then does not exist as far as clients can tell.
    if not current_app.config["ALLOW_WEB_RETRAIN"]:
        abort(404)
    from services.ml.train_risk_model import train
    try:
        train()
    except Exception:
        current_app.logger.exception("Model retraining failed")
        flash("Model retraining failed. See the server log.","danger")
        return redirect(url_for("intelligence.overview"))
    flash("Risk model retrained successfully from the documented synthetic dataset.","success")
    return redirect(url_for("intelligence.overview"))


@intelligence_bp.route("/api/at-risk")
@teacher_required
def at_risk():
    """Aggregate only, with small-group suppression (MIN_COHORT_SIZE). No names, ids or per-student rows."""
    o=intelligence.class_overview()
    return jsonify({"suppressed":o["suppressed"],"min_cohort_size":o["min_cohort_size"],"notice":o["notice"],
                    "student_count":o["student_count"],"high_risk_count":o["at_risk_count"],
                    "risk_groups":o["risk_groups"],"signals":o["signals"]})

@intelligence_bp.route("/api/topics")
@teacher_required
def topics_api():
    return jsonify(intelligence.topic_intelligence())

@intelligence_bp.route("/api/doubts")
@teacher_required
def doubts_api():
    return jsonify(intelligence.doubt_intelligence())

@intelligence_bp.route("/api/data-quality")
@teacher_required
def data_quality_api():
    return jsonify(intelligence.data_quality())

@intelligence_bp.route("/api/ml-insights")
@teacher_required
def ml_insights_api():
    return jsonify(intelligence.class_overview())
