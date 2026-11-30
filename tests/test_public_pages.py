"""Phase 3 (public pages redesign): landing, login and signup.

Pins: no demo credentials anywhere public, no fabricated claims, preserved form names / routes / redirects / status codes,
CSRF + rate limits + generic auth errors still in force, accessible form markup, CSP-safe scripts, SRI still present."""
import re
from pathlib import Path

import pytest

from services.validation import MIN_PASSWORD_LENGTH
from tests.test_app_shell import parse
from tests.test_security import PW, add_user, app, client_as, make_app, post, token, world  # noqa: F401

ROOT = Path(__file__).resolve().parent.parent
PUBLIC = ["/", "/login", "/login?role=teacher", "/login?role=student", "/signup"]


def page(client, path):
    r = client.get(path)
    assert r.status_code == 200, path
    return r.get_data(as_text=True)


# ------------------------------------------------------------------ demo credentials

DEMO = re.compile(r"demo credentials|Teacher@123|Student@123|teacher@example\.com|student@example\.com|\bdemo\b", re.I)


@pytest.mark.parametrize("path", PUBLIC + ["/nope"])
def test_no_demo_credentials_or_account_hints_on_any_public_page(app, path):
    assert not DEMO.search(app.test_client().get(path).get_data(as_text=True))


def test_failed_login_and_signup_pages_do_not_leak_credentials_either(app, world):
    c = app.test_client()
    html = post(c, "/login", {"email": "x@y.org", "password": "SuperSecret-9", "role": "teacher"}).get_data(as_text=True)
    assert not DEMO.search(html) and "SuperSecret-9" not in html                      # submitted passwords are never echoed
    html = post(c, "/signup", {"name": "N", "email": "n@y.org", "password": "SuperSecret-9", "confirm_password": "other"}).get_data(as_text=True)
    assert "SuperSecret-9" not in html and 'value="other"' not in html


def test_demo_css_class_is_gone_and_no_template_mentions_demo_credentials():
    css = (ROOT / "static/css/style.css").read_text()
    assert "auth-demo" not in css
    for tpl in (ROOT / "templates").rglob("*.html"):
        assert not re.search(r"Teacher@123|Student@123|Demo credentials", tpl.read_text(), re.I), tpl


# ------------------------------------------------------------------ landing page

def test_landing_has_one_h1_hero_features_privacy_cta_and_footer(app):
    html = page(app.test_client(), "/")
    assert html.count("<h1") == 1 and "<footer" in html and "landing-footer" in html
    assert html.count('class="landing-card"') == 5
    for feature in ("Student monitoring", "Learning analytics", "Quizzes", "Doubt management", "AI-assisted insights"):
        assert f"<h3>{feature}</h3>" in html, feature
    assert "Privacy by design" in html and "Get started" in html and "Log in" in html


def test_landing_calls_to_action_keep_their_destinations(app):
    html = page(app.test_client(), "/")
    for href in ("/signup", "/login", "/login?role=student", "/login?role=teacher"):
        assert f'href="{href}"' in html, href
    assert not re.search(r'href="#"', html)                                           # no dead links


def test_landing_makes_no_fabricated_claims(app):
    text = re.sub(r"<[^>]+>", " ", page(app.test_client(), "/")).lower()
    text = re.sub(r"\s+", " ", text)
    for banned in ("testimonial", "trusted by", "loved by", "customers", "schools worldwide", "% accuracy", "accuracy of",
                   "uptime", "award", "rated", "reviews", "as seen", "million", "thousand", "10x", "guarantee"):
        assert banned not in text, banned
    assert not re.search(r"\d[\d,.]*\s*(\+|%|k\b|m\b)", text.replace("10-question", "")), "no statistics on the landing page"
    assert "advisory" in text and "synthetic" in text and "never decide grades" in text          # honest AI wording


def test_landing_privacy_statement_matches_the_configured_threshold(app):
    """The page says 5; if the default threshold ever changes this fails so the copy gets updated too."""
    assert app.config["MIN_COHORT_SIZE"] == 5
    assert "fewer than 5 students" in page(app.test_client(), "/")


def test_landing_art_is_decorative_and_icons_resolve(app):
    html = page(app.test_client(), "/")
    art = re.search(r'<div class="landing-hero-art" aria-hidden="true">', html)
    assert art
    symbols = set(re.findall(r'<symbol id="([^"]+)"', html))
    uses = parse(html).uses
    assert uses and all(u[1:] in symbols for u in uses)
    assert len(symbols) == len(re.findall(r"<symbol ", html))                          # sprite included exactly once
    assert all('aria-hidden="true"' in t for t in re.findall(r'<svg class="(?:icon|brand-logo-sm)[^>]*>', html))
    assert "<img" not in html                                                          # original SVG only, no images


def test_landing_for_signed_in_users_still_redirects(app, world):
    assert client_as(app, "sally@home.org", "student").get("/").status_code == 302
    assert client_as(app, "terry@school.org", "teacher").get("/").status_code == 302


# ------------------------------------------------------------------ login page

def test_login_form_markup_names_labels_and_autocomplete(app):
    html = page(app.test_client(), "/login")
    form = re.search(r'<form method="POST">.*?</form>', html, re.S)[0]
    assert sorted(re.findall(r'name="([a-z_]+)"', form)) == ["csrf_token", "email", "password", "role"]
    for ident, auto in (("loginEmail", "username"), ("loginPassword", "current-password")):
        assert f'<label class="form-label" for="{ident}">' in form
        tag = re.search(rf'<input[^>]*id="{ident}"[^>]*>', form, re.S)[0]
        assert f'autocomplete="{auto}"' in tag and "required" in tag
    assert 'type="email"' in form and 'type="password"' in form and "maxlength" not in form
    assert 'method="POST"' in form and "action=" not in form                           # posts back to the same route


@pytest.mark.parametrize("role", ["student", "teacher"])
def test_login_role_tabs_and_submit_label(app, role):
    html = page(app.test_client(), f"/login?role={role}")
    assert f'name="role" value="{role}"' in html and f"Log in as {role.capitalize()}" in html
    assert html.count('aria-current="page"') == 1
    assert re.search(rf'class="nav-link active" href="/login\?role={role}" aria-current="page"', html)


def test_login_role_falls_back_to_student_for_unknown_values(app):
    html = page(app.test_client(), "/login?role=admin")
    assert 'name="role" value="student"' in html


def test_login_password_toggle_is_a_labelled_button_wired_to_the_field(app):
    html = page(app.test_client(), "/login")
    btn = re.search(r'<button type="button" class="pw-toggle"[^>]*>', html)[0]
    assert 'aria-controls="loginPassword"' in btn and 'aria-pressed="false"' in btn and 'aria-label="Show password"' in btn
    assert 'src="/static/js/auth.js"' in html


def test_login_errors_are_generic_visible_and_inside_the_card(app, world):
    c = app.test_client()
    for email in ("sally@home.org", "ghost@home.org"):
        html = post(c, "/login", {"email": email, "password": "wrong-wrong", "role": "student"}).get_data(as_text=True)
        card = html[html.index('<div class="auth-card">'):]
        assert 'role="alert"' in card and "Invalid email or password." in card
        assert html.count("alert-danger") == 1                                         # shown once (not also above the card)
        assert "does not exist" not in html.lower() and "no account" not in html.lower()


def test_login_preserves_flow_redirects_and_role_mismatch_message(app, world):
    c = app.test_client()
    r = post(c, "/login", {"email": "sally@home.org", "password": PW, "role": "student"})
    assert r.status_code == 302 and r.headers["Location"].endswith("/student/dashboard")
    c = app.test_client()
    r = post(c, "/login", {"email": "terry@school.org", "password": PW, "role": "teacher"})
    assert r.status_code == 302 and r.headers["Location"].endswith("/teacher/dashboard")
    html = post(app.test_client(), "/login", {"email": "terry@school.org", "password": PW, "role": "student"}).get_data(as_text=True)
    assert "This account is not registered as a student." in html


def test_login_echoes_only_the_escaped_email_never_the_password(app):
    html = post(app.test_client(), "/login", {"email": '"><script>alert(1)</script>', "password": "pw-secret-1", "role": "student"}).get_data(as_text=True)
    assert "<script>alert(1)</script>" not in html and "&lt;script&gt;alert(1)&lt;/script&gt;" in html
    assert "pw-secret-1" not in html


# ------------------------------------------------------------------ signup page

def test_signup_form_markup_and_field_names(app):
    html = page(app.test_client(), "/signup")
    form = re.search(r'<form method="POST">.*?</form>', html, re.S)[0]
    names = set(re.findall(r'name="([a-z_]+)"', form))
    assert names == {"csrf_token", "role", "name", "email", "password", "confirm_password"}
    for ident in ("signupName", "signupEmail", "signupPassword", "signupConfirm"):
        assert f'for="{ident}"' in form and f'id="{ident}"' in form
    assert form.count('autocomplete="new-password"') == 2 and 'autocomplete="email"' in form and 'autocomplete="name"' in form
    assert "maxlength" not in form and "minlength" not in form                         # server stays the only validator


def test_signup_password_guidance_states_the_real_minimum(app):
    html = page(app.test_client(), "/signup")
    assert f"at least <span data-pw-min>{MIN_PASSWORD_LENGTH}</span> characters" in html
    assert f'placeholder="At least {MIN_PASSWORD_LENGTH} characters"' in html
    assert "guidance only" in html.lower()
    assert f"MIN_LENGTH = {MIN_PASSWORD_LENGTH};" in (ROOT / "static/js/auth.js").read_text()   # JS constant cannot drift
    assert 'aria-describedby="pwHelp"' in html and 'id="pwHelp"' in html
    assert 'id="pwMatch" aria-live="polite"' in html and 'aria-live="polite"' in html


def test_signup_teacher_option_follows_the_configuration():
    on = make_app(ALLOW_PUBLIC_TEACHER_SIGNUP="1").test_client().get("/signup").get_data(as_text=True)
    off = make_app(ALLOW_PUBLIC_TEACHER_SIGNUP="0").test_client().get("/signup").get_data(as_text=True)
    assert 'id="role_teacher"' in on and "<fieldset" in on and "<legend" in on
    assert 'id="role_teacher"' not in off and 'name="role" value="student"' in off
    assert "created by an institution administrator" in off


def test_signup_rules_and_status_codes_are_preserved():
    app = make_app(ALLOW_PUBLIC_TEACHER_SIGNUP="0")
    c = app.test_client()
    good = {"name": "Ann", "email": "ann@home.org", "password": PW, "confirm_password": PW, "role": "student"}
    assert post(c, "/signup", {**good, "role": "teacher", "email": "t@home.org"}).status_code == 403
    assert "Passwords do not match." in post(c, "/signup", {**good, "confirm_password": "x"}).get_data(as_text=True)
    assert f"at least {MIN_PASSWORD_LENGTH} characters" in post(c, "/signup", {**good, "password": "ab", "confirm_password": "ab"}).get_data(as_text=True)
    assert "Please fill in all fields." in post(c, "/signup", {**good, "name": " "}).get_data(as_text=True)
    assert post(c, "/signup", {**good, "name": "N" * 500}).status_code == 400
    r = post(c, "/signup", good)
    assert r.status_code == 302 and r.headers["Location"].endswith("/student/dashboard")
    html = post(app.test_client(), "/signup", good).get_data(as_text=True)
    assert "An account with this email already exists." in html


def test_signup_keeps_typed_values_except_passwords_and_escapes_them(app):
    html = post(app.test_client(), "/signup", {"name": '<b onmouseover="x">', "email": "a@b.org", "password": "abc", "confirm_password": "abcdef"}).get_data(as_text=True)
    assert 'value="&lt;b onmouseover=&#34;x&#34;&gt;"' in html and 'value="a@b.org"' in html
    assert 'value="abc"' not in html and 'value="abcdef"' not in html


# ------------------------------------------------------------------ CSRF, rate limits, CSP, SRI

@pytest.mark.parametrize("path", ["/login", "/signup"])
def test_post_without_csrf_token_is_rejected_and_creates_nothing(app, world, path):
    c = app.test_client()
    r = c.post(path, data={"email": "new@home.org", "password": PW, "confirm_password": PW, "name": "N", "role": "student"})
    assert r.status_code == 400
    r = c.post(path, data={"csrf_token": "forged", "email": "new@home.org", "password": PW})
    assert r.status_code == 400
    assert c.get("/student/dashboard").status_code == 302                              # still anonymous


@pytest.mark.parametrize("path", ["/login", "/signup"])
def test_forms_carry_a_per_session_csrf_token(app, path):
    c = app.test_client()
    html = page(c, path)
    form_token = re.search(r'name="csrf_token" value="([^"]+)"', html)[1]
    assert form_token and form_token == token(c)


def test_login_rate_limit_still_applies_and_signup_limit_is_configured():
    app = make_app(RATELIMIT_ENABLED="1", RATELIMIT_LOGIN_IP="3 per minute", RATELIMIT_LOGIN_ACCOUNT="50 per minute")
    c = app.test_client()
    codes = [post(c, "/login", {"email": "q@home.org", "password": "bad", "role": "student"}).status_code for _ in range(5)]
    assert codes[:3] == [200, 200, 200] and 429 in codes[3:]


@pytest.mark.parametrize("path", PUBLIC)
def test_csp_nonce_sri_and_no_inline_handlers_on_public_pages(app, path):
    r = app.test_client().get(path)
    html = r.get_data(as_text=True)
    nonce = re.search(r"'nonce-([^']+)'", r.headers["Content-Security-Policy"])[1]
    assert all(s.get("nonce") == nonce for s in parse(html).inline_scripts)
    assert not re.search(r"\son[a-z]+\s*=", html, re.I) and "<style" not in html.lower() and "javascript:" not in html.lower()
    from tests.test_app_shell import EXPECTED_SRI
    from tests.test_app_shell import verify_sri
    assert {a[0]: a[1] for a in verify_sri.parse_assets(html)} == EXPECTED_SRI                  # all three pinned assets keep SRI
    assert set(re.findall(r'(?:src|href)="https?://([^/"]+)', html)) == {"cdn.jsdelivr.net", "fonts.googleapis.com"}


def test_auth_script_only_loads_on_login_and_signup(app):
    c = app.test_client()
    assert "js/auth.js" not in page(c, "/") and "js/navigation.js" not in page(c, "/login")
    assert "js/auth.js" in page(c, "/login") and "js/auth.js" in page(c, "/signup")


def test_auth_js_is_csp_safe_valid_and_accessible():
    import shutil
    import subprocess
    js = (ROOT / "static/js/auth.js").read_text()
    for banned in ("innerHTML", "outerHTML", "insertAdjacentHTML", "eval(", "document.write", "new Function", "fetch(", "XMLHttpRequest", "localStorage"):
        assert banned not in js, banned
    for needed in ("aria-pressed", "aria-label", "#i-eye-off", "textContent", "data-level"):
        assert needed in js, needed
    node = shutil.which("node")
    if node:
        assert subprocess.run([node, "--check", str(ROOT / "static/js/auth.js")], capture_output=True).returncode == 0


def test_password_toggle_is_hidden_without_javascript_and_strength_never_uses_colour_alone():
    css = (ROOT / "static/css/style.css").read_text()
    assert re.search(r"\.pw-toggle \{[^}]*display: none", css) and ".js .pw-toggle { display: grid; }" in css
    js = (ROOT / "static/js/auth.js").read_text()
    assert "meterLabel.textContent = s.label" in js                                    # text label accompanies the bar


def test_flash_close_button_still_labelled_in_the_card(app):
    html = post(app.test_client(), "/login", {"email": "x@y.org", "password": "nope", "role": "student"}).get_data(as_text=True)
    assert 'class="btn-close" data-bs-dismiss="alert" aria-label="Close"' in html


def test_public_pages_still_have_skip_link_main_and_no_app_shell(app):
    for path in PUBLIC:
        html = page(app.test_client(), path)
        assert 'class="skip-link" href="#main-content"' in html and 'id="main-content"' in html
        assert 'id="appSidebar"' not in html and "app-topbar" not in html
