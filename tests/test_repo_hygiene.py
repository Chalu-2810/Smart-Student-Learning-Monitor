"""Phase 2 / Step 1 safety-net tests: dependency pins, Python pin, gitignore rules."""
import re
import shutil
import subprocess
import sys
from importlib import metadata
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
REQ_LINE = re.compile(r"^(?P<name>[A-Za-z0-9_.\-]+)(?:\[[^\]]+\])?==(?P<ver>[^\s;]+)\s*(?:;.*)?$")


def _requirement_lines(filename):
    lines = []
    for raw in (ROOT / filename).read_text().splitlines():
        line = raw.strip()
        if line and not line.startswith("#") and not line.startswith("-r"):
            lines.append(line)
    return lines


@pytest.mark.parametrize("filename", ["requirements.txt", "requirements-dev.txt", "constraints.txt"])
def test_every_requirement_is_pinned_exactly(filename):
    lines = _requirement_lines(filename)
    assert lines, f"{filename} is empty"
    unpinned = [l for l in lines if not REQ_LINE.match(l)]
    assert not unpinned, f"Unpinned requirements in {filename}: {unpinned}"


def test_critical_packages_are_pinned():
    pinned = {REQ_LINE.match(l)["name"].lower() for l in _requirement_lines("requirements.txt")}
    for pkg in ["flask", "flask-sqlalchemy", "flask-login", "werkzeug", "sqlalchemy", "scikit-learn",
                "numpy", "pandas", "joblib", "scipy", "psycopg", "gunicorn"]:
        assert pkg in pinned, f"{pkg} must be pinned in requirements.txt"


def test_requirements_dev_includes_runtime_and_pytest():
    text = (ROOT / "requirements-dev.txt").read_text()
    assert "-r requirements.txt" in text
    assert any(REQ_LINE.match(l) and REQ_LINE.match(l)["name"] == "pytest" for l in _requirement_lines("requirements-dev.txt"))


def test_installed_versions_match_pins():
    """The environment running the tests is the environment that was verified."""
    mismatches = []
    for line in _requirement_lines("requirements.txt") + _requirement_lines("requirements-dev.txt"):
        m = REQ_LINE.match(line)
        name, wanted = m["name"], m["ver"]
        try:
            have = metadata.version(name)
        except metadata.PackageNotFoundError:
            if "platform_system" in line and sys.platform.startswith("win"):
                continue
            mismatches.append(f"{name}: not installed (want {wanted})")
            continue
        if have != wanted:
            mismatches.append(f"{name}: installed {have}, pinned {wanted}")
    assert not mismatches, mismatches


def test_ml_artifacts_use_the_pinned_scikit_learn():
    pinned = {REQ_LINE.match(l)["name"]: REQ_LINE.match(l)["ver"] for l in _requirement_lines("requirements.txt")}
    assert pinned["scikit-learn"] == "1.8.0"  # version that produced models_ml/*.joblib


def test_python_version_file():
    text = (ROOT / ".python-version").read_text().strip()
    assert re.fullmatch(r"3\.\d+(\.\d+)?", text), text
    major, minor = (int(x) for x in text.split(".")[:2])
    assert (major, minor) >= (3, 11), "scikit-learn 1.8 requires Python 3.11+"


# ---- .gitignore rules -------------------------------------------------------

def _check_ignore(path):
    if not shutil.which("git") or not (ROOT / ".git").exists():
        pytest.skip("git repository not available")
    r = subprocess.run(["git", "check-ignore", "-q", "--no-index", path], cwd=ROOT)
    return r.returncode == 0


@pytest.mark.parametrize("path", [
    "database.db", "instance/app.db", "backup.sqlite3", ".env", ".env.production", ".env.local",
    "backups/db.dump", "key.pem", "venv/bin/python", ".venv/x", "__pycache__/x.pyc", ".pytest_cache/x",
    "app.log", "dist/x.whl",
])
def test_sensitive_and_generated_paths_are_ignored(path):
    assert _check_ignore(path), f"{path} must be git-ignored"


@pytest.mark.parametrize("path", [
    ".env.example", "requirements.txt", "constraints.txt", ".python-version", "pytest.ini",
    "models_ml/student_risk_model.joblib", "models_ml/doubt_classifier.joblib",
    "models_ml/training_metrics.json", "data/student_risk_synthetic.csv",
    "data/generate_synthetic_data.py", "migrations/versions/0001_baseline.py", "render.yaml",
])
def test_required_files_are_not_ignored(path):
    assert not _check_ignore(path), f"{path} must NOT be git-ignored"
