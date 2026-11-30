"""Phase 8: accessibility, form preservation, chart-toggle regression guards (static + rendered checks)."""
import re
from html.parser import HTMLParser
from pathlib import Path

import pytest

from models import db
from models.models import QuizQuestion
from tests.test_security import add_topic, add_user, client_as, make_app, post

ROOT = Path(__file__).resolve().parent.parent
JS = lambda n: (ROOT / "static/js" / n).read_text()


@pytest.fixture
def site():
    app = make_app()
    add_user(app, "Terry Teacher", "t@school.org", "teacher")
    add_user(app, "Sally Student", "s@home.org", "student")
    tid = add_topic(app, "Algebra", questions=0)
    return app, client_as(app, "t@school.org", "teacher"), client_as(app, "s@home.org", "student"), tid


class Scan(HTMLParser):
    def __init__(self):
        super().__init__()
        self.h1 = 0; self.levels = []; self.controls = []; self.labels_for = set(); self.imgs_without_alt = 0
        self.main = 0; self.skip = False; self._in_label = False; self.aria_labelled = 0
    def handle_starttag(self, tag, a):
        a = dict(a)
        if tag == "h1": self.h1 += 1
        if tag in ("h1", "h2", "h3", "h4"): self.levels.append(int(tag[1]))
        if tag == "main": self.main += 1
        if tag == "a" and "skip" in (a.get("class", "") + a.get("href", "")).lower(): self.skip = True
        if tag == "label" and a.get("for"): self.labels_for.add(a["for"])
        if tag == "img" and "alt" not in a: self.imgs_without_alt += 1
        if tag in ("input", "select", "textarea") and a.get("type") not in ("hidden", "submit", "button", "radio", "checkbox"):
            self.controls.append(a)


def scan(html):
    s = Scan(); s.feed(html); return s


PAGES = {"t": ["/teacher/dashboard", "/teacher/topics", "/teacher/topics/create", "/teacher/doubts", "/teacher/analytics", "/intelligence/teacher", "/intelligence/lab"],
         "s": ["/student/dashboard", "/student/progress", "/student/doubt"]}


@pytest.mark.parametrize("who,path", [(w, p) for w, ps in PAGES.items() for p in ps])
def test_page_structure_is_accessible(site, who, path):
    app, teacher, student, tid = site
    html = (teacher if who == "t" else student).get(path).get_data(as_text=True)
    s = scan(html)
    assert s.h1 == 1, "exactly one h1"
    assert s.main == 1 and s.skip, "one <main> and a skip link"
    assert s.imgs_without_alt == 0
    # heading levels never jump by more than one
    assert all(b - a <= 1 for a, b in zip(s.levels, s.levels[1:])), s.levels
    for c in s.controls:      # every visible form control has a programmatic name
        assert (c.get("id") in s.labels_for) or c.get("aria-label") or c.get("aria-labelledby"), c


def test_public_pages_form_controls_named():
    app = make_app()
    for path in ("/login?role=student", "/signup"):
        s = scan(app.test_client().get(path).get_data(as_text=True))
        assert s.h1 == 1
        for c in s.controls:
            assert (c.get("id") in s.labels_for) or c.get("aria-label") or c.get("aria-labelledby"), (path, c)


def test_accessible_names_contain_visible_text(site):
    _, teacher, _, _ = site
    html = teacher.get("/teacher/dashboard").get_data(as_text=True)
    assert re.search(r'user-menu-name">Terry Teacher</span>\s*<span class="user-menu-role">teacher</span><span class="visually-hidden">, account menu</span>', html)
    app = make_app()
    assert 'aria-label="Smart Student Learning Monitor, back to home"' in app.test_client().get("/signup").get_data(as_text=True)


def test_question_form_keeps_input_after_validation_error(site):
    app, teacher, _, tid = site
    r = post(teacher, f"/teacher/quiz/{tid}", {"question": "What is <b>2+2</b>?", "option_a": "4", "option_b": "", "option_c": "5",
                                                  "option_d": "6", "correct_answer": "C"})
    html = r.get_data(as_text=True)
    assert r.status_code == 400 and "select the correct answer" in html
    assert "What is &lt;b&gt;2+2&lt;/b&gt;?" in html and "<b>2+2</b>" not in html       # kept, and escaped
    assert 'value="4"' in html and 'value="5"' in html and re.search(r'<option value="C" selected', html)
    assert re.search(r'id="q-b"[^>]*aria-invalid="true"', html) and not re.search(r'id="q-a"[^>]*aria-invalid', html)
    with app.app_context():
        assert QuizQuestion.query.filter_by(topic_id=tid).count() == 0            # business logic unchanged: nothing saved


def test_question_form_valid_post_still_redirects_and_saves(site):
    app, teacher, _, tid = site
    r = post(teacher, f"/teacher/quiz/{tid}", {"question": "q", "option_a": "a", "option_b": "b", "option_c": "c", "option_d": "d", "correct_answer": "A"})
    assert r.status_code == 302
    with app.app_context():
        assert QuizQuestion.query.filter_by(topic_id=tid).count() == 1


def test_overlong_option_keeps_input_too(site):
    _, teacher, _, tid = site
    r = post(teacher, f"/teacher/quiz/{tid}", {"question": "keep me", "option_a": "a" * 301, "option_b": "b", "option_c": "c", "option_d": "d", "correct_answer": "B"})
    assert r.status_code == 400 and "at most 300" in r.get_data(as_text=True) and "keep me" in r.get_data(as_text=True)


# ------------------------------------------------------------------ chart toggle regression (static guards; browser run covers behaviour)

def test_chart_a11y_is_reentrant_and_attaches_listeners_once():
    js = JS("chart-a11y.js")
    assert "window.ChartA11y = { enhance: enhance }" in js
    assert js.count("addEventListener('keydown'") == 1 and js.count("addEventListener('blur'") == 1     # once, guarded by _a11yLive
    assert "if (!canvas._a11yLive)" in js
    assert "Chart.getChart(canvas)" in js                                                                  # never a stale chart object
    assert "_a11yHidden" in js and "removeChild" in js                                                    # state kept, group rebuilt not duplicated
    assert "visibleCount(live) === 1" in js                                                               # cannot hide every series


def test_lab_redraw_rebuilds_toggles():
    lab = JS("lab.js")
    assert re.search(r"chart = draw\(.*\n\s*if \(window\.ChartA11y\) \{ window\.ChartA11y\.enhance", lab)
    assert "setInterval" not in lab and "requestAnimationFrame" not in lab          # no redraw loops


# ------------------------------------------------------------------ dialog, tables, CSS, scripts

def test_confirm_dialog_is_accessible_and_csp_safe():
    js = JS("main.js")
    assert "data-confirm" in js and "showModal" in js and "'cancel'" in js and "key !== 'Tab'" in js
    assert "innerHTML" not in js and "eval(" not in js and "opener.focus" in js
    assert "cancel.focus()" in js                                    # safe default focus


def test_scrollable_tables_become_focusable_named_regions():
    ui = JS("ui.js")
    for needle in ("tabindex", "role", "aria-label", "scroll-hint", "resize"):
        assert needle in ui


def test_polish_css_registered_and_clean():
    css = (ROOT / "static/css/polish.css").read_text()
    assert "polish.css" in (ROOT / "scripts/build_css.py").read_text()
    assert ":focus-visible" in css and "min-height: 24px" in css and "forced-colors" in css
    assert "infinite" not in css and "@import" not in css and "url(" not in css
    bundle = (ROOT / "static/css/style.css").read_text()
    assert "confirm-dialog" in bundle


def test_no_inline_styles_added_in_phase8_templates():
    for t in ("teacher/quiz_manage.html",):
        assert "<style" not in (ROOT / "templates" / t).read_text()


def test_reduced_motion_still_disables_animation():
    css = (ROOT / "static/css/style.css").read_text()
    assert "prefers-reduced-motion: reduce" in css
    assert "animation-duration: 0.001ms !important" in css and "animation-iteration-count: 1 !important" in css
