"""Phase 9: the ML artifacts, stored metrics and honest disclosure are exactly what the Phase 6 audit reviewed.

If you deliberately retrain, update these values in the same commit and re-run the audit (docs/ML_AUDIT.md)."""
import hashlib
import json
import re
from pathlib import Path

from tests.test_security import add_user, client_as, make_app

ROOT = Path(__file__).resolve().parent.parent
BINARY_ARTIFACTS = {   # binary files only, so Windows line-ending conversion cannot change them
    "models_ml/student_risk_model.joblib": "53355ed49ecbea2cada139e0c3b08afe0294f4b1fa2a6d8c749293cb88c8c399",
    "models_ml/doubt_classifier.joblib": "47c790daa7059c105c2a1f48ef66f952b66584aa39704c57911c89441ae52567",
}


def test_model_artifacts_unchanged_since_the_audit():
    for rel, digest in BINARY_ARTIFACTS.items():
        assert hashlib.sha256((ROOT / rel).read_bytes()).hexdigest() == digest, rel


def test_stored_metrics_are_the_audited_values():
    text = (ROOT / "models_ml/training_metrics.json").read_text()
    m = json.loads(text)
    chosen = m["models"][m["selected_model"]]
    assert m["selected_model"] == "LogisticRegression"
    assert round(chosen["recall"], 3) == 0.923 and round(chosen["f1"], 3) == 0.893 and round(chosen["roc_auc"], 3) == 0.975


def test_no_shap_dependency_and_no_shap_claims_in_code():
    assert "shap" not in (ROOT / "requirements.txt").read_text().lower()
    for rel in ("services/ml/explainability.py",):
        src = (ROOT / rel).read_text().lower()
        assert "import shap" not in src


def test_application_discloses_the_known_limitations():
    app = make_app()
    add_user(app, "T", "t@x.org", "teacher"); add_user(app, "S", "s@x.org", "student")
    t, s = client_as(app, "t@x.org", "teacher"), client_as(app, "s@x.org", "student")
    lab = t.get("/intelligence/lab").get_data(as_text=True).lower()
    for phrase in ("synthetic", "label-dependent", "train-serve mismatch", "per-prediction shap explanations", "planned", "real-world"):
        assert phrase in lab, phrase
    overview = t.get("/intelligence/teacher").get_data(as_text=True).lower()
    assert "simulated data" in overview and "not a diagnosis" in overview and "synthetic" in overview
    assert s.get("/intelligence/student").status_code == 200
    # The student page only shows an estimate when there is enough activity; the disclosure sits next to it in the template.
    source = (ROOT / "templates/intelligence/student.html").read_text().lower()
    assert "synthetic" in source and "not been validated on real students" in source


def test_no_real_world_accuracy_or_validation_claims_in_templates_or_readme():
    bad = re.compile(r"(clinically|real-world) (validated|accuracy of|accurate)|validated (student )?risk prediction|proven (to )?predict|deployed (in|at|by) (schools?|institutions?)", re.I)
    for path in list((ROOT / "templates").rglob("*.html")) + [ROOT / "README.md"]:
        for line in path.read_text().splitlines():
            if bad.search(line):
                # the only acceptable occurrences are negations
                assert re.search(r"\b(not|no|never|without|cannot|isn't|has not)\b", line, re.I), (path.name, line.strip())
