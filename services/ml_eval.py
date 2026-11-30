"""Read-only evaluation of the saved student-risk artifact for the Data Science Lab.

Nothing here trains, modifies or writes a model, dataset or artifact. The saved model is evaluated on the
held-out 20% split that its own training script produced (same generator, seed and split parameters, see
``HOLDOUT``). Before any metric is shown, the headline numbers recomputed here must equal the numbers the training
run stored in ``models_ml/training_metrics.json``; if they do not (different library version, replaced artifact,
changed generator, tampered metrics) every metric is withheld and the Lab says why. This also proves that the
rows used here are rows the model never trained on.

IMPORTANT: the dataset is SYNTHETIC. Its labels are drawn from a hidden generator, and several features are
themselves drawn conditionally on the label (data/generate_synthetic_data.py: ``doubt_count``, ``open_doubt_count``,
``days_since_last_attempt`` and ``score_std`` are sampled from N(4 + 2*y, 2); all remaining behaviour features are
shifted by -1.5*y or by latent ability/engagement). These are therefore measurements of how well the model recovers a
generator, not evidence of real-world predictive accuracy, and the numbers are optimistic by construction.
No function here touches student records except ``drift_report`` which returns scalar per-feature aggregates only.
"""
import hashlib
import json
import logging
import os
import platform
from functools import lru_cache

import numpy as np

from services import privacy

log = logging.getLogger(__name__)

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ARTIFACT = os.path.join("models_ml", "student_risk_model.joblib")
METRICS = os.path.join("models_ml", "training_metrics.json")
DOUBT_ARTIFACT = os.path.join("models_ml", "doubt_classifier.joblib")
MAX_ARTIFACT_BYTES = 50 * 1024 * 1024

#: Split parameters copied from services/ml/train_risk_model.py (they are inline there and not importable).
HOLDOUT = {"test_size": 0.2, "random_state": 42, "stratified": True, "threshold": 0.5}
SYNTHETIC_WARNING = ("Synthetic data: these results describe how well the model recovers a simulated dataset. "
                     "They are not real-world performance and must not be used to judge students.")
TOLERANCE = 1e-9
DRIFT_MIN_STUDENTS = 30
DRIFT_MAX_STUDENTS = 2000
PSI_BANDS = ((0.10, "stable"), (0.25, "moderate shift"), (float("inf"), "major shift"))

#: Upper bounds that the *live* feature definitions (services/ml/feature_engineering.py) can attain.
LIVE_BOUNDS = {"engagement_score": (0.0, 1.0), "completion_rate": (0.0, 1.0), "pass_rate": (0.0, 1.0),
               "avg_doubt_difficulty": (0.0, 3.0), "avg_score": (0.0, 100.0), "min_score": (0.0, 100.0),
               "max_score": (0.0, 100.0)}


class Unavailable(Exception):
    """Raised internally; the message is a fixed, user-safe reason (never an exception text or a path)."""


def _path(root, rel):
    return os.path.join(root or ROOT, rel)


# ------------------------------------------------------------------ pure metric helpers (unit-tested)

def confusion(y, pred):
    y, pred = np.asarray(y), np.asarray(pred)
    tp = int(((y == 1) & (pred == 1)).sum()); tn = int(((y == 0) & (pred == 0)).sum())
    fp = int(((y == 0) & (pred == 1)).sum()); fn = int(((y == 1) & (pred == 0)).sum())
    return {"tn": tn, "fp": fp, "fn": fn, "tp": tp}


def scores_from_confusion(c):
    tp, fp, fn, tn = c["tp"], c["fp"], c["fn"], c["tn"]
    div = lambda a, b: (a / b) if b else None  # noqa: E731
    precision, recall = div(tp, tp + fp), div(tp, tp + fn)
    f1 = div(2 * precision * recall, precision + recall) if precision is not None and recall is not None else None
    return {"precision": precision, "recall": recall, "f1": f1, "accuracy": div(tp + tn, tp + tn + fp + fn),
            "specificity": div(tn, tn + fp)}


def brier(y, p):
    y, p = np.asarray(y, dtype=float), np.asarray(p, dtype=float)
    return float(np.mean((p - y) ** 2))


def calibration_bins(y, p, bins=10):
    """Equal-width reliability bins. Empty bins are returned with ``n == 0`` and no rates; sample size is always shown."""
    y, p = np.asarray(y, dtype=float), np.asarray(p, dtype=float)
    edges = np.linspace(0.0, 1.0, bins + 1)
    idx = np.minimum(np.digitize(p, edges[1:-1], right=False), bins - 1)
    out = []
    for b in range(bins):
        mask = idx == b
        n = int(mask.sum())
        out.append({"low": round(float(edges[b]), 2), "high": round(float(edges[b + 1]), 2), "n": n,
                    "mean_predicted": round(float(p[mask].mean()), 4) if n else None,
                    "observed_rate": round(float(y[mask].mean()), 4) if n else None})
    return out


def auc_trapezoid(x, y):
    x, y = np.asarray(x, dtype=float), np.asarray(y, dtype=float)
    return float(np.sum((x[1:] - x[:-1]) * (y[1:] + y[:-1]) / 2.0))


def psi(expected, actual, bin_edges):
    """Population Stability Index of ``actual`` against ``expected`` using fixed ``bin_edges`` (outer bins open-ended)."""
    inner = np.asarray(bin_edges, dtype=float)[1:-1]
    e = np.bincount(np.digitize(np.asarray(expected, dtype=float), inner), minlength=len(inner) + 1).astype(float)
    a = np.bincount(np.digitize(np.asarray(actual, dtype=float), inner), minlength=len(inner) + 1).astype(float)
    eps = 1e-4
    e = np.clip(e / e.sum(), eps, None); a = np.clip(a / a.sum(), eps, None)
    return float(np.sum((a - e) * np.log(a / e)))


def psi_band(value):
    return next(label for limit, label in PSI_BANDS if value < limit)


def _thin(xs, ys, limit=80):
    """Keep at most ``limit`` curve points (always the first and last)."""
    if len(xs) <= limit:
        return [[round(float(a), 5), round(float(b), 5)] for a, b in zip(xs, ys)]
    keep = np.unique(np.linspace(0, len(xs) - 1, limit).astype(int))
    return [[round(float(xs[i]), 5), round(float(ys[i]), 5)] for i in keep]


# ------------------------------------------------------------------ artifact handling

def _file_info(path):
    st = os.stat(path)
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 16), b""):
            h.update(chunk)
    return {"size_bytes": st.st_size, "sha256": h.hexdigest()}


def _load_bundle(root):
    import joblib
    from services.ml.feature_engineering import FEATURES
    path = _path(root, ARTIFACT)
    if not os.path.isfile(path):
        raise Unavailable("No trained risk model file was found.")
    if os.path.getsize(path) > MAX_ARTIFACT_BYTES:
        raise Unavailable("The model file is larger than expected and was not loaded.")
    try:
        bundle = joblib.load(path)          # trusted, repository-controlled artifact (never user-uploaded)
    except Exception:
        log.warning("risk model artifact could not be loaded", exc_info=True)
        raise Unavailable("The model file could not be read.") from None
    if not isinstance(bundle, dict) or not {"model", "features", "model_name"} <= set(bundle):
        raise Unavailable("The model file does not have the expected structure.")
    if not hasattr(bundle["model"], "predict_proba"):
        raise Unavailable("The saved model cannot produce probabilities.")
    if list(bundle["features"]) != list(FEATURES):
        raise Unavailable("The saved model was trained on a different feature list than the application uses.")
    return bundle


def _stored_metrics(root):
    path = _path(root, METRICS)
    try:
        with open(path, encoding="utf-8") as fh:
            data = json.load(fh)
        return data, data["models"][data["selected_model"]]
    except Exception:
        raise Unavailable("The stored training metrics are missing or unreadable, so the evaluation cannot be verified.") from None


def artifact_info(root=None):
    """Version and provenance of the saved model files. Never raises."""
    info = {"available": False, "reason": None, "model_name": None, "feature_count": None, "params": None,
            "file": None, "library": None, "stored_metrics_present": False, "target": None, "selected": None}
    import sklearn
    info["library"] = {"scikit_learn": sklearn.__version__, "python": platform.python_version(), "numpy": np.__version__}
    try:
        bundle = _load_bundle(root)
        info.update(available=True, model_name=bundle["model_name"], feature_count=len(bundle["features"]),
                    file=_file_info(_path(root, ARTIFACT)))
        try:
            data, sel = _stored_metrics(root)
            info.update(stored_metrics_present=True, target=data.get("target"), selected=data.get("selected_model"),
                        params=sel.get("best_params"))
        except Unavailable:
            pass
    except Unavailable as exc:
        info["reason"] = str(exc)
    return info


# ------------------------------------------------------------------ evaluation

def evaluate(root=None):
    """Full holdout evaluation, cached per artifact version. Returns ``{"available": False, "reason": ...}`` on any problem."""
    try:
        key = (root or ROOT, _sig(_path(root, ARTIFACT)), _sig(_path(root, METRICS)))
    except OSError:
        key = (root or ROOT, None, None)
    return _evaluate_cached(*key)


def _sig(path):
    st = os.stat(path)
    return (st.st_mtime_ns, st.st_size)


@lru_cache(maxsize=4)
def _evaluate_cached(root, _a, _m):
    try:
        return _evaluate(root)
    except Unavailable as exc:
        return {"available": False, "reason": str(exc), "synthetic": True, "warning": SYNTHETIC_WARNING}
    except Exception:
        log.warning("risk model evaluation failed", exc_info=True)
        return {"available": False, "reason": "The evaluation could not be completed.", "synthetic": True,
                "warning": SYNTHETIC_WARNING}


def _evaluate(root):
    import pandas as pd
    from sklearn.inspection import permutation_importance
    from sklearn.metrics import (average_precision_score, precision_recall_curve, roc_auc_score, roc_curve)
    from sklearn.model_selection import train_test_split
    from data.generate_synthetic_data import generate
    from services.ml.feature_engineering import FEATURES

    bundle = _load_bundle(root)
    _, stored = _stored_metrics(root)
    model = bundle["model"]

    df = generate()                                   # deterministic (seed 42), the same data the model was trained on
    X, y = df[FEATURES], df["at_risk"]
    Xtr, Xte, ytr, yte = train_test_split(X, y, test_size=HOLDOUT["test_size"],
                                          random_state=HOLDOUT["random_state"], stratify=y)
    # Never evaluate on rows that could have been used for fitting.
    if set(Xtr.index) & set(Xte.index) or len(Xte) == 0 or yte.nunique() < 2:
        raise Unavailable("A valid, separate test split could not be built.")

    prob = np.asarray(model.predict_proba(Xte)[:, 1], dtype=float)
    pred = (prob >= HOLDOUT["threshold"]).astype(int)
    c = confusion(yte, pred)
    sc = scores_from_confusion(c)
    auc = float(roc_auc_score(yte, prob))

    # Verification: reproduce what the training run stored. A mismatch means this is not that model/split.
    check = {"recall": sc["recall"], "f1": sc["f1"], "roc_auc": auc, "accuracy": sc["accuracy"]}
    for k, v in check.items():
        if k not in stored or v is None or abs(float(stored[k]) - v) > 1e-6:
            raise Unavailable("The recomputed test metrics do not match the metrics stored at training time, so the "
                              "evaluation is withheld (the model, library version or data generator may have changed).")

    fpr, tpr, _ = roc_curve(yte, prob)
    prec, rec, _ = precision_recall_curve(yte, prob)
    order = np.argsort(rec)
    ap = float(average_precision_score(yte, prob))
    prevalence = float(yte.mean())
    bins = calibration_bins(yte, prob, 10)
    hist, edges = np.histogram(prob, bins=10, range=(0, 1))

    perm = permutation_importance(model, Xte, yte, scoring="roc_auc", n_repeats=10, random_state=0, n_jobs=1)
    importance = sorted(({"feature": f, "mean": round(float(m), 5), "std": round(float(s), 5)}
                         for f, m, s in zip(FEATURES, perm.importances_mean, perm.importances_std)),
                        key=lambda r: -r["mean"])
    coefs = None
    est = getattr(model, "named_steps", {}).get("model", model)
    if hasattr(est, "coef_") and "scale" in getattr(model, "named_steps", {}):
        # Inputs are standardised inside the pipeline, so coefficient magnitudes are comparable across features.
        coefs = sorted(({"feature": f, "coefficient": round(float(w), 5)} for f, w in zip(FEATURES, est.coef_[0])),
                       key=lambda r: -abs(r["coefficient"]))
    elif hasattr(est, "feature_importances_"):
        coefs = sorted(({"feature": f, "coefficient": round(float(w), 5)} for f, w in zip(FEATURES, est.feature_importances_)),
                       key=lambda r: -abs(r["coefficient"]))

    return {
        "available": True, "reason": None, "synthetic": True, "warning": SYNTHETIC_WARNING,
        "model_name": bundle["model_name"], "verified": True,
        "split": {"train_rows": int(len(Xtr)), "test_rows": int(len(Xte)), "test_positives": int(yte.sum()),
                  "test_prevalence": round(prevalence, 4), **HOLDOUT},
        "threshold": HOLDOUT["threshold"], "confusion": c,
        "scores": {k: (round(v, 4) if v is not None else None) for k, v in sc.items()},
        "roc_auc": round(auc, 4), "pr_auc": round(ap, 4), "brier": round(brier(yte, prob), 4),
        "brier_baseline": round(brier(yte, np.full(len(yte), float(ytr.mean()))), 4),
        "roc_curve": _thin(fpr, tpr), "pr_curve": _thin(rec[order], prec[order]),
        "calibration": bins, "probability_histogram": {"edges": [round(float(e), 2) for e in edges], "counts": [int(h) for h in hist]},
        "permutation_importance": importance, "coefficients": coefs,
        "coefficient_kind": "standardised logistic-regression coefficient (positive raises predicted risk)"
        if coefs and "scale" in getattr(model, "named_steps", {}) else "tree impurity importance" if coefs else None,
        "stored_metrics": {k: stored[k] for k in ("recall", "f1", "roc_auc", "accuracy") if k in stored},
        "diagnostics": dataset_diagnostics(df, FEATURES),
        "distributions": feature_distributions(df, FEATURES),
    }


# ------------------------------------------------------------------ dataset diagnostics (synthetic training data)

def dataset_diagnostics(df, features):
    from sklearn.metrics import roc_auc_score
    y = df["at_risk"]
    rows = []
    for f in features:
        col = df[f]
        lo, hi = LIVE_BOUNDS.get(f, (None, None))
        outside = None
        if hi is not None:
            outside = round(float(((col < lo) | (col > hi)).mean()) * 100, 1)
        rows.append({"feature": f, "mean_not_at_risk": round(float(col[y == 0].mean()), 3),
                     "mean_at_risk": round(float(col[y == 1].mean()), 3),
                     "univariate_auc": round(float(roc_auc_score(y, col)), 3),
                     "live_bound": hi, "percent_outside_live_range": outside})
    return {"rows": rows, "n_rows": int(len(df)), "n_features": len(features),
            "missing_cells": int(df[features].isna().sum().sum()),
            "constant_features": [f for f in features if df[f].nunique() <= 1],
            "duplicate_rows": int(df.duplicated().sum()),
            "class_balance": {"at_risk": round(float(y.mean()), 4), "not_at_risk": round(1 - float(y.mean()), 4)}}


def feature_distributions(df, features, bins=10):
    y = df["at_risk"]
    out = []
    for f in features:
        lo, hi = float(df[f].min()), float(df[f].max())
        edges = np.linspace(lo, hi if hi > lo else lo + 1, bins + 1)
        out.append({"feature": f, "edges": [round(float(e), 3) for e in edges],
                    "not_at_risk": [int(v) for v in np.histogram(df.loc[y == 0, f], bins=edges)[0]],
                    "at_risk": [int(v) for v in np.histogram(df.loc[y == 1, f], bins=edges)[0]]})
    return out


# ------------------------------------------------------------------ drift monitoring (live vs synthetic training data)

def drift_report(root=None):
    """PSI of each live feature against the synthetic training distribution, only when enough students exist.

    Returns scalar per-feature aggregates only (no per-student value, no live histogram). Below ``DRIFT_MIN_STUDENTS``
    (never less than the privacy minimum) the report is withheld with a message that does not depend on the real count.
    """
    from models.models import User
    need = max(DRIFT_MIN_STUDENTS, privacy.min_cohort())
    ids = [i for (i,) in User.query.filter_by(role="student").with_entities(User.id).limit(DRIFT_MAX_STUDENTS).all()]
    if len(ids) < need:
        return {"available": False, "reason": f"Drift monitoring needs at least {need} students with recorded activity "
                                              "to produce a meaningful comparison.", "min_students": need}
    from data.generate_synthetic_data import generate
    from services.ml.data_pipeline import extract_student_features
    from services.ml.feature_engineering import FEATURES
    live = [extract_student_features(i) for i in ids]
    train = generate()
    rows = []
    for f in FEATURES:
        edges = np.unique(np.quantile(train[f], np.linspace(0, 1, 11)))
        if len(edges) < 3:
            continue
        value = psi(train[f], [r[f] for r in live], edges)
        rows.append({"feature": f, "psi": round(value, 3), "band": psi_band(value)})
    rows.sort(key=lambda r: -r["psi"])
    return {"available": True, "reason": None, "min_students": need, "rows": rows, "bins": "deciles of the synthetic training data",
            "note": "The reference distribution is synthetic, so large shifts are expected and mainly show that the "
                    "live feature definitions differ from the simulated ones."}


# ------------------------------------------------------------------ doubt classifier (information only)

def doubt_classifier_info(root=None):
    path = _path(root, DOUBT_ARTIFACT)
    info = {"present": os.path.isfile(path), "used_by_application": False,
            "evaluation": "unavailable",
            "reason": ("Its only held-out score (12 texts) is not a valid evaluation: every test text is a prefixed copy "
                       "of a training phrase, labels are heuristic (weak supervision) and its categories differ from the "
                       "categories used in the application.")}
    if info["present"]:
        info["file"] = _file_info(path)
    return info


# ------------------------------------------------------------------ capability matrix

def capability_matrix(evaluation, drift):
    ok = bool(evaluation.get("available"))
    why = evaluation.get("reason") or ""
    def row(name, status, detail): return {"name": name, "status": status, "detail": detail}   # noqa: E704
    gated = "Unavailable: " + why if not ok else None
    return [
        row("Model performance evaluation", "implemented" if ok else "unavailable",
            gated or "Held-out 20% split of the synthetic dataset; recomputed metrics verified against training-time metrics."),
        row("Confusion matrix", "implemented" if ok else "unavailable", gated or "At the 0.5 decision threshold used in training."),
        row("Precision, recall, F1", "implemented" if ok else "unavailable", gated or "Derived from the confusion matrix."),
        row("ROC-AUC and PR-AUC", "implemented" if ok else "unavailable", gated or "Curves from held-out probabilities."),
        row("Calibration and Brier score", "implemented" if ok else "unavailable",
            gated or "Ten equal-width probability bins with sample sizes; Brier compared with a prevalence-only baseline."),
        row("Feature importance", "implemented" if ok else "unavailable",
            gated or "Standardised coefficients (global) and permutation importance on the held-out split."),
        row("Model explainability", "partial",
            "Global effects only. Per-prediction attribution such as SHAP is not available (the shap package is not installed and "
            "nothing here is presented as SHAP). Student-facing 'factors' are transparent threshold rules, not model output."),
        row("Feature distributions", "implemented" if ok else "unavailable",
            gated or "Histograms by class for the synthetic training data only. Live student distributions are not shown."),
        row("Data-quality diagnostics", "implemented" if ok else "unavailable",
            gated or "Completeness, class balance, duplicates, univariate signal and live-range compatibility of the synthetic data; live volumes on the dashboard."),
        row("Prediction-risk analysis", "implemented",
            "Class-level risk-level distribution with small-group suppression on the Intelligence overview. Risk bands (0.35 / 0.65) are not calibrated."),
        row("Model version information", "implemented" if artifact_info().get("available") else "unavailable",
            "File hash, size, library versions, selected model and parameters."),
        row("Drift monitoring", "implemented" if drift.get("available") else "unavailable",
            "PSI against the synthetic training distribution." if drift.get("available") else drift.get("reason", "Not enough data.")),
        row("Held-out evaluation on real student outcomes", "planned",
            "Requires real, independently recorded outcome labels. None exist in this application."),
        row("Per-prediction SHAP explanations", "planned", "Would need a new dependency and a separate approval."),
        row("Doubt-classifier evaluation", "unavailable", doubt_classifier_info()["reason"]),
    ]


# ------------------------------------------------------------------ chart specifications (built server-side from the evaluation)

def chart_specs(ev):
    """Chart.js-neutral specs for static/js/lab.js. Every value is taken from ``ev``; nothing is added or smoothed."""
    if not ev.get("available"):
        return {}
    pts = lambda curve: [{"x": x, "y": y} for x, y in curve]  # noqa: E731
    prev = ev["split"]["test_prevalence"]
    cal = [b for b in ev["calibration"] if b["n"]]
    edges = ev["probability_histogram"]["edges"]
    top = 10
    return {
        "roc": {"kind": "line", "xTitle": "False positive rate", "yTitle": "True positive rate", "xMin": 0, "xMax": 1, "yMin": 0, "yMax": 1,
                "datasets": [{"label": f"Model (AUC {ev['roc_auc']})", "data": pts(ev["roc_curve"])},
                             {"label": "Chance", "data": [{"x": 0, "y": 0}, {"x": 1, "y": 1}], "dashed": True, "points": False}]},
        "pr": {"kind": "line", "xTitle": "Recall", "yTitle": "Precision", "xMin": 0, "xMax": 1, "yMin": 0, "yMax": 1,
               "datasets": [{"label": f"Model (average precision {ev['pr_auc']})", "data": pts(ev["pr_curve"])},
                            {"label": f"No-skill ({prev})", "data": [{"x": 0, "y": prev}, {"x": 1, "y": prev}], "dashed": True, "points": False}]},
        "calibration": {"kind": "line", "xTitle": "Mean predicted probability", "yTitle": "Observed at-risk rate", "xMin": 0, "xMax": 1, "yMin": 0, "yMax": 1,
                        "datasets": [{"label": "Model (bins with data)", "data": [{"x": b["mean_predicted"], "y": b["observed_rate"]} for b in cal]},
                                     {"label": "Perfect calibration", "data": [{"x": 0, "y": 0}, {"x": 1, "y": 1}], "dashed": True, "points": False}]},
        "histogram": {"kind": "bar", "xTitle": "Predicted probability", "yTitle": "Held-out rows",
                      "labels": [f"{edges[i]:.1f}-{edges[i + 1]:.1f}" for i in range(len(edges) - 1)],
                      "datasets": [{"label": "Rows", "data": ev["probability_histogram"]["counts"]}]},
        "permutation": {"kind": "bar", "horizontal": True, "xTitle": "Drop in ROC-AUC when the feature is shuffled", "yTitle": "",
                        "labels": [r["feature"] for r in ev["permutation_importance"][:top]],
                        "datasets": [{"label": "Permutation importance (mean of 10 shuffles)", "data": [r["mean"] for r in ev["permutation_importance"][:top]]}]},
        "coefficients": ({"kind": "bar", "horizontal": True, "xTitle": ev["coefficient_kind"], "yTitle": "",
                          "labels": [r["feature"] for r in ev["coefficients"][:top]],
                          "datasets": [{"label": "Coefficient", "data": [r["coefficient"] for r in ev["coefficients"][:top]]}]}
                         if ev.get("coefficients") else None),
    }
