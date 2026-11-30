"""Phase 6: Intelligence overview and Data Science Lab. ML integrity, privacy, artifacts and chart-data integrity."""
import hashlib
import json
import re
import secrets
import shutil
from html import unescape
from pathlib import Path

import joblib
import numpy as np
import pytest

from config import ConfigError, build_config
from services import ml_eval
from tests.test_security import add_user, client_as, make_app
from tests.test_teacher_privacy import build, norm

ROOT = Path(__file__).resolve().parent.parent
PG_REMOTE = "postgresql://u:p@ep-example-123.us-east-2.aws.neon.tech/neondb?sslmode=require"


def sha(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


@pytest.fixture(scope="module")
def ev():
    return ml_eval.evaluate()


@pytest.fixture
def artifacts(tmp_path):
    """A private copy of models_ml that tests may corrupt (the real files are never touched)."""
    shutil.copytree(ROOT / "models_ml", tmp_path / "models_ml")
    return tmp_path


def teacher_client(n=6):
    app, t, _ = build(n)
    t.get("/teacher/dashboard")
    return app, t


# ------------------------------------------------------------------ calculations

def test_confusion_and_scores_match_hand_computation():
    c = ml_eval.confusion([1, 1, 1, 0, 0, 0, 0, 1], [1, 1, 0, 0, 0, 1, 0, 0])
    assert c == {"tp": 2, "fn": 2, "tn": 3, "fp": 1}
    s = ml_eval.scores_from_confusion(c)
    assert s["precision"] == pytest.approx(2 / 3) and s["recall"] == pytest.approx(0.5)
    assert s["f1"] == pytest.approx(2 * (2 / 3) * 0.5 / ((2 / 3) + 0.5)) and s["accuracy"] == pytest.approx(5 / 8)
    assert s["specificity"] == pytest.approx(3 / 4)


def test_scores_have_no_division_by_zero():
    s = ml_eval.scores_from_confusion({"tp": 0, "fp": 0, "fn": 0, "tn": 5})
    assert s["precision"] is None and s["recall"] is None and s["f1"] is None and s["accuracy"] == 1.0


def test_brier_and_calibration_bins_hand_computed():
    assert ml_eval.brier([1, 0, 1, 0], [0.9, 0.2, 0.6, 0.0]) == pytest.approx((0.01 + 0.04 + 0.16 + 0) / 4)
    bins = ml_eval.calibration_bins([1, 0, 1, 1, 0], [0.05, 0.05, 0.95, 1.0, 0.55], bins=10)
    assert sum(b["n"] for b in bins) == 5
    assert bins[0]["n"] == 2 and bins[0]["observed_rate"] == 0.5 and bins[0]["mean_predicted"] == 0.05
    assert bins[9]["n"] == 2 and bins[9]["observed_rate"] == 1.0          # p == 1.0 lands in the last bin
    assert bins[5]["n"] == 1 and bins[3]["n"] == 0 and bins[3]["observed_rate"] is None


def test_psi_known_values():
    edges = [0, 1, 2, 3, 4]
    same = [0.5, 1.5, 2.5, 3.5] * 25
    assert ml_eval.psi(same, same, edges) == pytest.approx(0.0, abs=1e-9)
    shifted = [3.5] * 100
    expected_manual = 0.0
    e = np.array([0.25] * 4); a = np.clip(np.array([0, 0, 0, 1.0]), 1e-4, None)
    expected_manual = float(np.sum((a - e) * np.log(a / e)))
    assert ml_eval.psi(same, shifted, edges) == pytest.approx(expected_manual)
    assert ml_eval.psi_band(0.05) == "stable" and ml_eval.psi_band(0.2) == "moderate shift" and ml_eval.psi_band(0.5) == "major shift"


def test_evaluation_matches_an_independent_recomputation(ev):
    """Recompute everything straight from the artifact and the generator, without using services.ml_eval."""
    import pandas as pd  # noqa: F401
    from sklearn.metrics import average_precision_score, brier_score_loss, confusion_matrix, roc_auc_score
    from sklearn.model_selection import train_test_split
    from data.generate_synthetic_data import generate
    from services.ml.feature_engineering import FEATURES
    df = generate()
    Xtr, Xte, ytr, yte = train_test_split(df[FEATURES], df.at_risk, test_size=.2, random_state=42, stratify=df.at_risk)
    assert not set(Xtr.index) & set(Xte.index)                                   # test rows were never training rows
    bundle = joblib.load(ROOT / "models_ml" / "student_risk_model.joblib")
    p = bundle["model"].predict_proba(Xte)[:, 1]
    tn, fp, fn, tp = confusion_matrix(yte, p >= .5).ravel()
    assert ev["confusion"] == {"tn": int(tn), "fp": int(fp), "fn": int(fn), "tp": int(tp)}
    assert ev["roc_auc"] == pytest.approx(roc_auc_score(yte, p), abs=1e-4)
    assert ev["pr_auc"] == pytest.approx(average_precision_score(yte, p), abs=1e-4)
    assert ev["brier"] == pytest.approx(brier_score_loss(yte, p), abs=1e-4)
    assert ev["split"]["test_rows"] == len(Xte) == 280 and ev["split"]["train_rows"] == len(Xtr)
    stored = json.loads((ROOT / "models_ml" / "training_metrics.json").read_text())["models"][bundle["model_name"]]
    for k in ("recall", "f1", "roc_auc", "accuracy"):
        assert stored[k] == pytest.approx({"recall": ev["scores"]["recall"], "f1": ev["scores"]["f1"], "roc_auc": ev["roc_auc"],
                                           "accuracy": ev["scores"]["accuracy"]}[k], abs=1e-4)


def test_curves_are_internally_consistent(ev):
    xs, ys = zip(*ev["roc_curve"])
    assert xs[0] == 0 and ys[0] == 0 and xs[-1] == 1 and ys[-1] == 1 and list(xs) == sorted(xs) and list(ys) == sorted(ys)
    assert ml_eval.auc_trapezoid(xs, ys) == pytest.approx(ev["roc_auc"], abs=2e-3)
    assert sum(b["n"] for b in ev["calibration"]) == ev["split"]["test_rows"] == sum(ev["probability_histogram"]["counts"])
    c = ev["confusion"]
    assert c["tn"] + c["fp"] + c["fn"] + c["tp"] == ev["split"]["test_rows"] and c["fn"] + c["tp"] == ev["split"]["test_positives"]
    assert all(0 <= v <= 1 for _, v in ev["pr_curve"]) and ev["brier"] < ev["brier_baseline"]
    assert sum(d["not_at_risk"][i] + d["at_risk"][i] for d in ev["distributions"][:1] for i in range(10)) == 1400


def test_no_training_metric_is_reported_as_independent_evidence(ev):
    assert ev["split"]["test_rows"] < ev["split"]["train_rows"] + ev["split"]["test_rows"]
    assert "train_metrics" not in ev and "train_auc" not in ev
    assert ev["synthetic"] is True and "not real-world" in ev["warning"]


# ------------------------------------------------------------------ invalid / unavailable artifacts

def corrupt(case, root):
    models = root / "models_ml"
    if case == "missing":
        (models / "student_risk_model.joblib").unlink()
    elif case == "garbage":
        (models / "student_risk_model.joblib").write_bytes(b"not a pickle")
    elif case == "empty":
        (models / "student_risk_model.joblib").write_bytes(b"")
    elif case == "structure":
        joblib.dump({"model": "x"}, models / "student_risk_model.joblib")
    elif case == "no_proba":
        joblib.dump({"model": object(), "features": [], "model_name": "x"}, models / "student_risk_model.joblib")
    elif case == "features":
        b = joblib.load(models / "student_risk_model.joblib")
        b["features"] = b["features"][:-1]
        joblib.dump(b, models / "student_risk_model.joblib")
    elif case == "metrics_missing":
        (models / "training_metrics.json").unlink()
    elif case == "metrics_garbage":
        (models / "training_metrics.json").write_text("{not json")
    elif case == "metrics_tampered":
        d = json.loads((models / "training_metrics.json").read_text())
        d["models"][d["selected_model"]]["roc_auc"] = 0.99
        (models / "training_metrics.json").write_text(json.dumps(d))


@pytest.mark.parametrize("case", ["missing", "garbage", "empty", "structure", "no_proba", "features",
                                  "metrics_missing", "metrics_garbage", "metrics_tampered"])
def test_invalid_artifacts_withhold_every_metric_without_leaking_details(artifacts, case):
    corrupt(case, artifacts)
    res = ml_eval.evaluate(root=str(artifacts))
    assert res["available"] is False and res["reason"] and res["synthetic"] is True
    assert not {"scores", "confusion", "roc_auc", "pr_auc", "brier", "calibration", "permutation_importance"} & set(res)
    assert str(artifacts) not in res["reason"] and "Traceback" not in res["reason"] and "Error" not in res["reason"]
    info = ml_eval.artifact_info(root=str(artifacts))
    assert info["available"] in (True, False) and str(artifacts) not in json.dumps(info)


def test_tampered_metrics_are_detected_not_trusted(artifacts):
    corrupt("metrics_tampered", artifacts)
    assert "do not match" in ml_eval.evaluate(root=str(artifacts))["reason"]


def test_cache_follows_artifact_changes(artifacts):
    assert ml_eval.evaluate(root=str(artifacts))["available"] is True
    corrupt("garbage", artifacts)
    assert ml_eval.evaluate(root=str(artifacts))["available"] is False


def test_evaluation_never_modifies_artifacts_or_data():
    paths = [ROOT / "models_ml" / n for n in ("student_risk_model.joblib", "doubt_classifier.joblib", "training_metrics.json")]
    paths.append(ROOT / "data" / "student_risk_synthetic.csv")
    before = [sha(p) for p in paths]
    ml_eval.artifact_info(); ml_eval.evaluate(); ml_eval.doubt_classifier_info()
    app, t = teacher_client()
    t.get("/intelligence/lab"); t.get("/intelligence/teacher"); t.get("/intelligence/api/lab/evaluation")
    assert [sha(p) for p in paths] == before


def test_pages_never_retrain(monkeypatch):
    import services.ml.train_risk_model as trainer
    monkeypatch.setattr(trainer, "train", lambda *a, **k: (_ for _ in ()).throw(AssertionError("training must not run")))
    app, t = teacher_client()
    for path in ("/intelligence/lab", "/intelligence/teacher", "/intelligence/api/lab/evaluation", "/intelligence/api/lab/drift"):
        assert t.get(path).status_code == 200


def test_unavailable_model_pages_render_professional_empty_states(monkeypatch, artifacts):
    corrupt("missing", artifacts)
    monkeypatch.setattr(ml_eval, "ROOT", str(artifacts))
    app, t = teacher_client()
    lab = t.get("/intelligence/lab"); ov = t.get("/intelligence/teacher")
    assert lab.status_code == 200 and ov.status_code == 200
    html = lab.get_data(as_text=True)
    assert "Model evaluation is unavailable" in html and "Model information is unavailable" in html
    for forbidden in ("Confusion matrix (threshold", "ROC curve", "metric-card"):
        assert forbidden not in html
    assert "No usable risk model" in ov.get_data(as_text=True)
    assert str(artifacts) not in html


# ------------------------------------------------------------------ authorization

PATHS = ["/intelligence/lab", "/intelligence/api/lab/evaluation", "/intelligence/api/lab/drift", "/intelligence/teacher"]


@pytest.mark.parametrize("path", PATHS)
def test_lab_and_overview_are_teacher_only(path):
    app, t, _ = build(6)
    anon = app.test_client().get(path)
    assert anon.status_code == 302 and "/login" in anon.headers["Location"]
    add_user(app, "Sally", "sally@home.org", "student")
    r = client_as(app, "sally@home.org", "student").get(path)
    assert r.status_code == 302 and "/login" in r.headers["Location"]
    assert t.get(path).status_code == 200


def test_there_is_no_executive_role_and_no_write_route_on_the_lab():
    app = make_app()
    lab_rules = [r for r in app.url_map.iter_rules() if r.rule.startswith("/intelligence/lab") or r.rule.startswith("/intelligence/api/lab")]
    assert lab_rules and all(r.methods <= {"GET", "HEAD", "OPTIONS"} for r in lab_rules)
    assert not [r for r in app.url_map.iter_rules() if re.search(r"executive", r.rule, re.I)]


# ------------------------------------------------------------------ synthetic-data honesty

def lab_html():
    app, t = teacher_client()
    return t.get("/intelligence/lab").get_data(as_text=True)


def test_lab_labels_every_result_as_synthetic():
    html = lab_html()
    assert "Synthetic data." in html and "not real-world performance" in html
    for section in ("perf-title", "roc-title", "pr-title", "cal-title", "hist-title", "fi-title", "fd-title"):
        start = html.index(f'id="{section}"')
        assert "Synthetic" in html[start:start + 450], section          # the chip sits in the same card header


def test_overview_labels_model_results_as_synthetic():
    app, t = teacher_client()
    html = t.get("/intelligence/teacher").get_data(as_text=True)
    assert "synthetic-banner" in html and "<strong>synthetic</strong>" in html
    assert "not real-world results" in html


def test_no_claim_of_real_world_or_production_accuracy():
    app, t = teacher_client()
    for page in ("/intelligence/lab", "/intelligence/teacher"):
        text = re.sub(r"<[^>]+>", " ", t.get(page).get_data(as_text=True)).lower()
        for banned in ("production-ready accuracy", "production ready", "accurately predicts", "proven accuracy", "real-world accuracy of"):
            assert banned not in text, banned
    assert "do not use the model" in re.sub(r"<[^>]+>", " ", lab_html()).lower()


def test_shap_is_never_claimed():
    html = lab_html()
    text = re.sub(r"<[^>]+>", " ", html)
    for sentence in re.findall(r"[^.]*SHAP[^.]*\.?", text):
        assert re.search(r"not|planned|would need|nothing", sentence, re.I), sentence
    assert "shap" not in Path(ROOT / "requirements.txt").read_text().lower()
    assert not (ROOT / "services" / "ml" / "explainability.py").read_text().count("shap")


def test_rule_based_explanations_are_not_presented_as_model_output():
    text = re.sub(r"<[^>]+>", " ", lab_html())
    assert "transparent threshold rules, not model output" in text


def test_leakage_and_train_serve_limitations_are_disclosed(ev):
    text = re.sub(r"<[^>]+>", " ", lab_html())
    assert "target leakage" in text and "Train-serve mismatch" in text and "Selection on the test set" in text
    top4 = {r["feature"] for r in ev["permutation_importance"][:4]}
    assert top4 == {"doubt_count", "open_doubt_count", "days_since_last_attempt", "score_std"}   # what the disclosure says
    engagement = next(r for r in ev["diagnostics"]["rows"] if r["feature"] == "engagement_score")
    assert engagement["percent_outside_live_range"] > 50          # live definition caps it at 1.0


def test_capability_matrix_is_honest(ev):
    drift = {"available": False, "reason": "needs data"}
    m = {r["name"]: r for r in ml_eval.capability_matrix(ev, drift)}
    assert {r["status"] for r in m.values()} <= {"implemented", "partial", "planned", "unavailable"}
    assert m["Per-prediction SHAP explanations"]["status"] == "planned"
    assert m["Held-out evaluation on real student outcomes"]["status"] == "planned"
    assert m["Doubt-classifier evaluation"]["status"] == "unavailable"
    assert m["Drift monitoring"]["status"] == "unavailable" and m["Model explainability"]["status"] == "partial"
    broken = {r["name"]: r for r in ml_eval.capability_matrix({"available": False, "reason": "gone"}, drift)}
    assert broken["Confusion matrix"]["status"] == "unavailable" and "gone" in broken["Confusion matrix"]["detail"]


def test_doubt_classifier_is_not_evaluated_or_presented_as_used():
    info = ml_eval.doubt_classifier_info()
    assert info["evaluation"] == "unavailable" and info["used_by_application"] is False
    text = re.sub(r"<[^>]+>", " ", lab_html())
    assert "does not use it" in text and "unavailable" in text.lower()


# ------------------------------------------------------------------ privacy

def test_lab_pages_and_apis_contain_no_student_records():
    app, t, _ = build(12, attempts={0: 8}, doubts=[(1, 0, "Conceptual")])
    t.get("/teacher/dashboard")
    for path in PATHS:
        body = t.get(path).get_data(as_text=True)
        for secret in ("Student Number", "private.example", "@private"):
            assert secret not in body, path
    api = t.get("/intelligence/api/lab/evaluation").get_json()
    blob = json.dumps(api)
    assert not re.search(r'"(student|email|name|user)[a-z_]*"\s*:', blob)
    assert len(blob) < 100_000                         # aggregates and bounded curves, never row-level data
    assert not any(isinstance(v, list) and len(v) > 100 and isinstance(v[0], (dict, list)) and k not in ("roc_curve", "pr_curve")
                   for k, v in api.items())


def test_drift_is_withheld_below_the_minimum_and_does_not_reveal_the_count():
    reasons = set()
    for n in (0, 1, 4, 12, 29):
        app, t, _ = build(n)
        t.get("/teacher/dashboard")
        d = t.get("/intelligence/api/lab/drift").get_json()
        assert d["available"] is False and "rows" not in d
        reasons.add(d["reason"])
    assert len(reasons) == 1                                                     # identical for every size below the minimum
    assert not re.search(r"\b(0|1|4|12|29)\b students", next(iter(reasons)))


def test_drift_with_enough_students_returns_only_scalar_aggregates():
    app, t, _ = build(30)
    t.get("/teacher/dashboard")
    d = t.get("/intelligence/api/lab/drift").get_json()
    assert d["available"] is True and len(d["rows"]) >= 15
    assert all(set(r) == {"feature", "psi", "band"} for r in d["rows"])
    assert all(isinstance(r["psi"], float) for r in d["rows"])
    body = json.dumps(d)
    assert "Student Number" not in body and "private.example" not in body
    html = t.get("/intelligence/lab").get_data(as_text=True)
    assert "Population Stability Index" in html and "synthetic" in html.lower()


@pytest.mark.parametrize("n", [0, 1, 4])
def test_overview_is_identical_for_cohorts_below_the_minimum(n):
    pages = []
    for size in (0, 1, 4):
        app, t, _ = build(size, attempts={0: size})
        t.get("/teacher/dashboard")
        pages.append(norm(t.get("/intelligence/teacher").get_data(as_text=True)))
    assert len(set(pages)) == 1
    assert "Withheld" in pages[0] and "Not enough students yet" in pages[0]


def test_overview_applies_suppression_to_new_engagement_and_topic_sections():
    app, t, _ = build(10, attempts={0: 4})            # 4 participants: the topic and the weeks must stay hidden
    t.get("/teacher/dashboard")
    html = t.get("/intelligence/teacher").get_data(as_text=True)
    assert "Engagement is not shown yet" in html and "A trend is not shown yet" in html
    assert "data-chart=" not in html


def test_risk_distribution_groups_remain_at_least_the_minimum():
    app, t, _ = build(12)
    t.get("/teacher/dashboard")
    api = t.get("/intelligence/api/at-risk").get_json()
    assert api["suppressed"] is False and all(g["count"] >= api["min_cohort_size"] for g in api["risk_groups"])
    assert sum(g["count"] for g in api["risk_groups"]) == 12


def test_production_rejects_a_cohort_minimum_below_five():
    env = {"APP_ENV": "production", "SECRET_KEY": secrets.token_urlsafe(48), "DATABASE_URL": PG_REMOTE}
    assert build_config(env)["MIN_COHORT_SIZE"] == 5
    assert build_config({**env, "MIN_COHORT_SIZE": "5"})["MIN_COHORT_SIZE"] == 5
    assert build_config({**env, "MIN_COHORT_SIZE": "10"})["MIN_COHORT_SIZE"] == 10
    for bad in ("1", "2", "3", "4", "0", "-1", "abc"):
        with pytest.raises(ConfigError, match="MIN_COHORT_SIZE"):
            build_config({**env, "MIN_COHORT_SIZE": bad})
    dev = {"APP_ENV": "development", "DATABASE_URL": "sqlite:///:memory:"}
    assert build_config({**dev, "MIN_COHORT_SIZE": "2"})["MIN_COHORT_SIZE"] == 2        # non-production tests may use 2


# ------------------------------------------------------------------ chart-data integrity

def specs_of(html):
    return [json.loads(unescape(m)) for m in re.findall(r"data-spec='([^']*)'", html)]


def test_chart_specs_in_the_page_equal_the_evaluation_api():
    app, t = teacher_client()
    html = t.get("/intelligence/lab").get_data(as_text=True)
    api = t.get("/intelligence/api/lab/evaluation").get_json()
    specs = specs_of(html)
    assert len(specs) == 6
    roc, pr, cal, hist, perm, coef = specs
    assert [[p["x"], p["y"]] for p in roc["datasets"][0]["data"]] == api["roc_curve"]
    assert [[p["x"], p["y"]] for p in pr["datasets"][0]["data"]] == api["pr_curve"]
    assert [(p["x"], p["y"]) for p in cal["datasets"][0]["data"]] == [(b["mean_predicted"], b["observed_rate"]) for b in api["calibration"] if b["n"]]
    assert hist["datasets"][0]["data"] == api["probability_histogram"]["counts"] and sum(hist["datasets"][0]["data"]) == 280
    assert perm["labels"] == [r["feature"] for r in api["permutation_importance"][:10]]
    assert perm["datasets"][0]["data"] == [r["mean"] for r in api["permutation_importance"][:10]]
    assert coef["datasets"][0]["data"] == [r["coefficient"] for r in api["coefficients"][:10]]
    for s in specs:                                                          # reference lines are labelled, finite, in range
        for d in s["datasets"]:
            vals = [p["y"] if isinstance(p, dict) else p for p in d["data"]]
            assert all(isinstance(v, (int, float)) and np.isfinite(v) for v in vals) and d["label"]
    assert [d["label"] for d in roc["datasets"]][1] == "Chance" and roc["datasets"][1]["dashed"] is True


def test_every_chart_has_an_accessible_name_and_a_table_alternative():
    html = lab_html()
    for canvas in re.findall(r"<canvas[^>]*>", html):
        assert 'role="img"' in canvas and "aria-label=" in canvas
    assert html.count("<table") >= 6 and "<caption" in html
    for table in re.findall(r"<table.*?</table>", html, re.S):
        assert "<caption" in table and 'scope="col"' in table
    assert "View ROC data" in html and "View precision-recall data" in html


def test_distribution_payload_is_complete_and_consistent(ev):
    from services.ml.feature_engineering import FEATURES
    assert [d["feature"] for d in ev["distributions"]] == FEATURES
    for d in ev["distributions"]:
        assert len(d["edges"]) == 11 and len(d["not_at_risk"]) == len(d["at_risk"]) == 10
        assert sum(d["not_at_risk"]) + sum(d["at_risk"]) == 1400
    app, t = teacher_client()
    html = t.get("/intelligence/lab").get_data(as_text=True)
    assert json.loads(unescape(re.search(r"data-distributions='([^']*)'", html).group(1))) == ev["distributions"]
    assert html.count("<option") >= 22


def test_lab_follows_csp_and_uses_only_external_scripts():
    app, t = teacher_client()
    r = t.get("/intelligence/lab")
    html = r.get_data(as_text=True)
    assert "js/lab.js" in html and "new Chart(" not in html and "<style" not in html.lower()
    assert not re.search(r"\son[a-z]+\s*=", html, re.I)
    csp = r.headers["Content-Security-Policy"]
    assert "'unsafe-inline'" not in csp.split("script-src")[1].split(";")[0] and "nonce-" in csp
    js = (ROOT / "static" / "js" / "lab.js").read_text()
    assert "eval(" not in js and "innerHTML" not in js and "document.write" not in js


def test_overview_and_lab_pages_have_one_h1_and_tab_navigation():
    app, t = teacher_client()
    for path, current in (("/intelligence/teacher", "Overview"), ("/intelligence/lab", "Data Science Lab")):
        html = t.get(path).get_data(as_text=True)
        assert html.count("<h1") == 1 and re.search(rf'aria-current="page">{current}</a>', html)
        ids = set(re.findall(r'\sid="([^"]+)"', html))
        assert all(ref in ids for ref in re.findall(r'<label[^>]*\sfor="([^"]+)"', html))
