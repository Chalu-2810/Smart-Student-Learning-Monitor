"""Phase 2 / Step 9: validation of the CI workflow, the Render Blueprint and the deployment documentation.

These are static checks (no network, no Render/GitHub/Neon access). PyYAML (dev-only dependency) parses the YAML.
"""
import re
import secrets
import sys
from pathlib import Path

import pytest
import yaml

from config import build_config

ROOT = Path(__file__).resolve().parent.parent
WORKFLOW = ROOT / ".github" / "workflows" / "ci.yml"
RENDER = ROOT / "render.yaml"
GUNICORN_CMD = "gunicorn --config gunicorn.conf.py app:app"

# Properties documented in Render's Blueprint reference for web services that this file may use.
RENDER_SERVICE_KEYS = {"type", "name", "runtime", "plan", "autoDeploy", "buildCommand", "startCommand", "healthCheckPath",
                       "envVars", "region", "branch", "rootDir"}
RENDER_ENV_KEYS = {"key", "value", "sync"}


@pytest.fixture(scope="module")
def wf():
    return yaml.safe_load(WORKFLOW.read_text())


@pytest.fixture(scope="module")
def render():
    return yaml.safe_load(RENDER.read_text())


def service(render):
    assert len(render["services"]) == 1
    return render["services"][0]


def env_of(render):
    return {e["key"]: e for e in service(render)["envVars"]}


def steps(wf):
    return wf["jobs"]["test"]["steps"]


def step_named(wf, fragment):
    return next(s for s in steps(wf) if fragment.lower() in s.get("name", "").lower())


# ================================================================== GitHub Actions workflow

def test_workflow_yaml_parses_and_has_one_test_job(wf):
    assert wf["name"] == "CI" and list(wf["jobs"]) == ["test"]


def test_workflow_triggers_on_pull_requests_to_main_and_pushes_to_main_only(wf):
    on = wf.get("on") or wf.get(True)   # PyYAML (YAML 1.1) reads the key `on` as boolean True
    assert on == {"pull_request": {"branches": ["main"]}, "push": {"branches": ["main"]}}
    assert "pull_request_target" not in str(on) and "workflow_dispatch" not in str(on) and "schedule" not in str(on)


def test_workflow_has_least_privilege_and_no_secrets(wf):
    assert wf["permissions"] == {"contents": "read"}
    text = WORKFLOW.read_text()
    assert "secrets." not in text and "${{ secrets" not in text
    assert wf["jobs"]["test"]["timeout-minutes"] <= 30


def test_workflow_uses_the_python_version_file_and_pinned_install(wf):
    setup = step_named(wf, "Set up Python")
    assert setup["uses"].startswith("actions/setup-python@v") and setup["with"]["python-version-file"] == ".python-version"
    assert "python-version" not in setup["with"]       # no second, conflicting version source
    install = step_named(wf, "Install")["run"]
    assert "pip install -r requirements-dev.txt -c constraints.txt" in install and "pip check" in install
    assert "pip install flask" not in install and "--upgrade" not in install and "--pre" not in install


def test_workflow_runs_the_complete_suite_and_failures_fail_the_job(wf):
    run = step_named(wf, "Run the full test suite")
    assert "pytest" in run["run"] and "--junitxml=reports/junit.xml" in run["run"]
    for forbidden in (" -k ", " -x", "--deselect", "--ignore", "|| true", "continue-on-error"):
        assert forbidden not in run["run"], forbidden
    assert not re.search(r"\s-m\s+(?!pytest\b)", run["run"].replace("python -m pytest", "pytest"))   # no marker filtering
    assert "continue-on-error" not in run and "continue-on-error" not in wf["jobs"]["test"]
    assert not any(s.get("continue-on-error") for s in steps(wf))
    assert "shell" not in run   # the default bash shell runs with -eo pipefail, so a failing pytest fails the `| tee` pipeline


def test_workflow_has_a_disposable_postgres_service_with_no_credentials(wf):
    pg = wf["jobs"]["test"]["services"]["postgres"]
    assert re.fullmatch(r"postgres:16(\.\d+)?", pg["image"])
    assert pg["env"]["POSTGRES_HOST_AUTH_METHOD"] == "trust" and "POSTGRES_PASSWORD" not in pg["env"]
    assert pg["ports"] == ["5432:5432"] and "pg_isready" in pg["options"] and "--health-retries" in pg["options"]


def test_ci_postgres_settings_match_what_the_tests_actually_read(wf):
    env = wf["jobs"]["test"]["env"]
    src = (ROOT / "tests" / "test_data_migration.py").read_text()
    assert 'os.environ.get("TEST_POSTGRES_URL"' in src and 'REQUIRE_POSTGRES_TESTS' in src   # names the tests really use
    url = env["TEST_POSTGRES_URL"]
    assert url == "postgresql://postgres@127.0.0.1:5432/postgres"                  # localhost service, no password
    assert env["REQUIRE_POSTGRES_TESTS"] == "1"
    assert not any(h in url for h in ("neon", "onrender", "amazonaws", "supabase"))


def test_ci_never_references_production_systems_or_deploys(wf):
    text = yaml.dump(wf).lower()   # the parsed workflow: comments excluded
    for needle in ("neon.tech", "neon_", "database_url", "secret_key", "onrender.com", "render.com", "api.render", "deploy",
                   "render-deploy", "curl ", "wget ", "ssh ", "docker push", "git push", "gh release"):
        assert needle not in text, needle


def test_workflow_only_uses_known_actions_with_version_tags(wf):
    allowed = {"actions/checkout", "actions/setup-python", "actions/upload-artifact"}
    for s in steps(wf):
        if "uses" in s:
            name, _, ref = s["uses"].partition("@")
            assert name in allowed and re.fullmatch(r"v\d+", ref), s["uses"]
    assert step_named(wf, "Check out")["with"]["persist-credentials"] is False


def test_workflow_uploads_reports_even_on_failure_without_secrets(wf):
    up = step_named(wf, "Upload test reports")
    assert up["if"] == "always()" and up["uses"].startswith("actions/upload-artifact@v")
    paths = up["with"]["path"].split()
    assert paths == ["reports/junit.xml", "reports/pytest.log"]
    assert not any(p.startswith((".env", "database", "models_ml")) or "*" in p for p in paths)


def test_ci_skip_guard_allows_only_local_database_skips(wf):
    guard = step_named(wf, "skipped")["run"]
    assert '"database.db" not in' in guard and "sys.exit(1 if unexpected" in guard


def test_the_postgres_tests_fail_instead_of_skipping_when_required(monkeypatch):
    src = (ROOT / "tests" / "test_data_migration.py").read_text()
    assert src.count('os.environ.get("REQUIRE_POSTGRES_TESTS") == "1"') + src.count('os.environ.get("REQUIRE_POSTGRES_TESTS")') >= 2
    assert "pytest.fail(" in src


# ================================================================== Python version and dependencies

def test_python_version_file_matches_the_running_interpreter_and_ci_source():
    pinned = (ROOT / ".python-version").read_text().strip()
    assert re.fullmatch(r"\d+\.\d+", pinned)
    assert (sys.version_info.major, sys.version_info.minor) == tuple(int(x) for x in pinned.split("."))


def test_render_build_installs_the_pinned_files_and_does_not_override_python(render):
    s = service(render)
    assert s["buildCommand"] == "pip install -r requirements.txt -c constraints.txt"
    assert "PYTHON_VERSION" not in env_of(render)          # .python-version is the single source of truth
    assert (ROOT / "requirements.txt").is_file() and (ROOT / "constraints.txt").is_file()


def test_dev_only_yaml_parser_is_not_a_runtime_dependency():
    runtime = (ROOT / "requirements.txt").read_text().lower()
    dev = (ROOT / "requirements-dev.txt").read_text().lower()
    assert "pyyaml" not in runtime and "pyyaml==" in dev
    assert "pyyaml==" in (ROOT / "constraints.txt").read_text().lower()


# ================================================================== Render Blueprint

def test_render_yaml_parses_with_only_documented_properties(render):
    assert set(render) == {"services"}
    s = service(render)
    assert set(s) <= RENDER_SERVICE_KEYS, set(s) - RENDER_SERVICE_KEYS
    for e in s["envVars"]:
        assert set(e) <= RENDER_ENV_KEYS and "key" in e and ("value" in e) != ("sync" in e), e


def test_render_service_is_a_single_free_python_web_service(render):
    s = service(render)
    assert s["type"] == "web" and s["runtime"] == "python" and s["plan"] == "free"
    assert not {"databases", "envVarGroups", "previews"} & set(render)        # no Neon/Postgres/Redis/paid resources
    assert "preDeployCommand" not in s and "disk" not in s and "numInstances" not in s and "scaling" not in s
    assert not re.search(r"starter|standard|pro", s["plan"])


def test_render_start_command_is_the_gunicorn_config_and_matches_the_procfile(render):
    start = service(render)["startCommand"]
    assert start == GUNICORN_CMD
    assert (ROOT / "Procfile").read_text().strip() == f"web: {GUNICORN_CMD}"
    assert (ROOT / "gunicorn.conf.py").is_file()
    assert ":app" in start and "flask run" not in start


def test_render_health_check_is_the_liveness_endpoint_and_it_exists(render):
    path = service(render)["healthCheckPath"]
    assert path == "/health/live"       # NOT /health/ready: that queries the database and would keep Neon awake
    from app import create_app
    app = create_app({"APP_ENV": "testing", "DATABASE_URL": "sqlite:///:memory:"})
    assert app.test_client().get(path).status_code == 200


def test_render_never_deploys_automatically(render):
    assert service(render)["autoDeploy"] is False
    text = RENDER.read_text()
    assert "autoDeployTrigger" not in text and "autoDeploy: true" not in text


def test_render_secrets_are_not_in_the_file_and_must_be_entered_manually(render):
    env = env_of(render)
    for name in ("SECRET_KEY", "DATABASE_URL"):
        assert env[name] == {"key": name, "sync": False}, name
    for e in service(render)["envVars"]:
        assert "generateValue" not in e and "fromDatabase" not in e


def test_render_disables_schema_creation_retraining_and_public_teacher_signup(render):
    env = env_of(render)
    assert env["APP_ENV"]["value"] == "production"
    for name in ("AUTO_CREATE_DB", "ALLOW_WEB_RETRAIN", "ALLOW_PUBLIC_TEACHER_SIGNUP"):
        assert env[name]["value"] == "false", name


def test_render_does_not_trust_proxy_headers_until_verified(render):
    assert env_of(render)["TRUSTED_PROXY_COUNT"]["value"] == "0"
    conf = (ROOT / "gunicorn.conf.py").read_text()
    assert not re.search(r"^\s*(forwarded_allow_ips|proxy_allow_ips)\s*=", conf, re.M)   # Gunicorn trusts no proxy either


def test_render_commands_never_train_seed_migrate_or_create_schema(render):
    s = service(render)
    for cmd in (s["buildCommand"], s["startCommand"]):
        for forbidden in (r"\btrain", r"\bseed", r"db upgrade", r"db init", r"create_all", r"create-teacher", r"\bflask\b",
                          r"\brm\b", r"\bcurl\b", r"\|", r";", r"&&"):
            assert not re.search(forbidden, cmd), (cmd, forbidden)


def test_the_blueprint_environment_is_accepted_by_the_production_config(render):
    """The non-secret values in render.yaml + a plausible secret and Neon-style URL must pass the fail-closed config."""
    env = {k: e["value"] for k, e in env_of(render).items() if "value" in e}
    env["SECRET_KEY"] = secrets.token_urlsafe(48)
    env["DATABASE_URL"] = "postgresql://user:placeholder@ep-example-123456.us-west-2.aws.neon.tech/db?sslmode=require"
    cfg = build_config(env)
    assert cfg["ENVIRONMENT"] == "production" and cfg["ALLOW_WEB_RETRAIN"] is False
    assert cfg["AUTO_CREATE_DB"] is False and cfg["TRUSTED_PROXY_COUNT"] == 0
    assert cfg["SQLALCHEMY_DATABASE_URI"].startswith("postgresql+psycopg://")


def test_the_blueprint_is_rejected_without_its_manual_secrets(render):
    env = {k: e["value"] for k, e in env_of(render).items() if "value" in e}
    with pytest.raises(Exception):
        build_config(env)       # SECRET_KEY and DATABASE_URL are required: nothing falls back to a default


# ================================================================== no credentials anywhere in the deployment files

SECRET_PATTERNS = [
    (re.compile(r"[a-z][a-z0-9+.\-]*://[^\s/@:'\"<>]+:[^\s/@'\"<>]{3,}@[^\s'\"<>]+"), "URL with embedded credentials"),
    (re.compile(r"(?i)\b(secret_key|password|passwd|token|api[_-]?key)\b\s*[:=]\s*['\"]?[A-Za-z0-9+/_\-]{16,}"), "secret-looking assignment"),
    (re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----"), "private key"),
    (re.compile(r"\b(ghp|gho|ghs|github_pat)_[A-Za-z0-9_]{20,}"), "GitHub token"),
    (re.compile(r"\brnd_[A-Za-z0-9]{20,}"), "Render API key"),
    (re.compile(r"\bnpg_[A-Za-z0-9]{10,}|ep-[a-z]+-[a-z]+-\d{6,}"), "Neon identifier"),
]


def deployment_files():
    files = [WORKFLOW, RENDER, ROOT / "README.md", ROOT / "docs" / "DEPLOYMENT.md", ROOT / "Procfile", ROOT / "gunicorn.conf.py"]
    return [f for f in files if f.exists()]


@pytest.mark.parametrize("path", [pytest.param(f, id=str(f.relative_to(ROOT))) for f in
                                  [WORKFLOW, RENDER, ROOT / "README.md", ROOT / "docs" / "DEPLOYMENT.md", ROOT / "Procfile",
                                   ROOT / "gunicorn.conf.py", ROOT / "docs" / "CONFIGURATION.md", ROOT / "docs" / "OPERATIONS.md"]])
def test_no_credentials_in_deployment_files(path):
    assert path.exists(), path
    for pattern, label in SECRET_PATTERNS:
        for m in pattern.finditer(path.read_text()):
            text = m.group(0)
            # documentation placeholders such as USER:PASSWORD@HOST or <password> are fine; real-looking values are not
            if re.search(r"USER|PASSWORD|PASSWD|HOST|PLACEHOLDER|placeholder|example|<[^>]+>|\.\.\.|xxx", text, re.I):
                continue
            pytest.fail(f"{path.name}: {label}: {text[:60]}")


def test_the_scanner_actually_detects_leaks():
    leaks = ["postgresql://admin:Sup3rS3cretPw@db.internal.example.org/app", "SECRET_KEY=abcdefghijklmnopqrstuvwxyz123456",
             "ghp_abcdefghijklmnopqrstuvwxyz0123456789", "rnd_abcdefghijklmnopqrstuvwx", "-----BEGIN RSA PRIVATE KEY-----"]
    for leak in leaks:
        assert any(p.search(leak) for p, _ in SECRET_PATTERNS), leak


def test_no_env_files_are_tracked_or_referenced_by_the_workflow():
    assert ".env" not in WORKFLOW.read_text() and "env_file" not in WORKFLOW.read_text()
    assert not list(ROOT.glob(".env")) and not [p for p in ROOT.glob(".env.*") if p.name != ".env.example"]


# ================================================================== documentation

REQUIRED_HEADINGS = ["GitHub repository setup", "GitHub Actions", "Render Blueprint", "Environment variables", "SECRET_KEY",
                     "Neon", "Migration commands", "Production teacher", "Health", "Logs and troubleshooting",
                     "Free-tier limitations", "Backup and recovery"]


def test_deployment_guide_covers_every_required_topic_and_separates_preparation_from_deployment():
    doc = (ROOT / "docs" / "DEPLOYMENT.md").read_text()
    headings = "\n".join(re.findall(r"^#{1,3} .*$", doc, re.M))
    for h in REQUIRED_HEADINGS:
        assert h.lower() in headings.lower(), h
    assert "configuration preparation" in doc.lower() and "actual deployment" in doc.lower()
    assert "/health/live" in doc and "sslmode=require" in doc and "autoDeploy" in doc and "TRUSTED_PROXY_COUNT" in doc


def test_readme_links_to_the_deployment_guide_and_ci():
    readme = (ROOT / "README.md").read_text()
    assert "docs/DEPLOYMENT.md" in readme and "render.yaml" in readme and ".github/workflows/ci.yml" in readme
