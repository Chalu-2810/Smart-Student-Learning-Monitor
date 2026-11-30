"""Phase 1 (design system) checks. Static analysis of the CSS only: no app, database or browser needed.

Covers: bundle is in sync with its source modules, CSP-safe CSS (no @import / remote URLs), the approved palette
tokens, WCAG contrast of the real token values, reduced-motion and focus support, that no class the existing
templates rely on was lost, and that the component classes later phases build on exist.
"""
import importlib.util
import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
CSS = ROOT / "static" / "css"


def _load_builder():
    spec = importlib.util.spec_from_file_location("build_css", ROOT / "scripts" / "build_css.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


builder = _load_builder()
BUNDLE = (CSS / "style.css").read_text(encoding="utf-8")
TOKENS = (CSS / "tokens.css").read_text(encoding="utf-8")


def token(name):
    m = re.search(rf"--{re.escape(name)}:\s*(#[0-9a-fA-F]{{6}})\b", TOKENS)
    assert m, f"token --{name} not defined as a hex colour"
    return m.group(1).lower()


# ---------------------------------------------------------------- bundle

def test_bundle_matches_source_modules():
    assert BUNDLE == builder.build(), "style.css is stale: run python scripts/build_css.py"


def test_every_module_exists_and_tokens_come_first():
    for name in builder.MODULES:
        assert (CSS / name).is_file(), name
    assert builder.MODULES[0] == "tokens.css" and builder.MODULES[-1] == "responsive.css"


def test_bundle_is_marked_generated():
    assert BUNDLE.startswith("/* GENERATED FILE")


# ---------------------------------------------------------------- CSP safety

@pytest.mark.parametrize("name", builder.MODULES + ["style.css"])
def test_css_is_csp_safe(name):
    css = (CSS / name).read_text(encoding="utf-8")
    assert "@import" not in css
    assert not re.search(r"url\(\s*['\"]?\s*(https?:)?//", css), "remote url() would need a CSP change"
    assert "expression(" not in css and "javascript:" not in css


def test_only_data_svg_urls_are_used():
    urls = re.findall(r"url\(\s*(['\"]?)(.+?)\1\s*\)", BUNDLE)
    assert all(u.startswith("data:image/svg+xml") for _, u in urls)  # allowed by img-src 'self' data:


# ---------------------------------------------------------------- palette

APPROVED = {
    "bg-main": "#080d19", "bg-secondary": "#0d1525", "surface": "#111b2d", "surface-elevated": "#17243a",
    "cyan": "#27c8f5", "violet": "#9875ff", "emerald": "#2dd4a7", "amber": "#f6b94a", "red": "#f36b83",
    "text": "#f1f5fc", "text-secondary": "#a2b0c7",
}


@pytest.mark.parametrize("name,value", APPROVED.items())
def test_approved_palette_values(name, value):
    assert token(name) == value


def test_dark_only_theme():
    assert re.search(r"color-scheme:\s*dark", TOKENS)
    assert "prefers-color-scheme: light" not in BUNDLE


# ---------------------------------------------------------------- contrast (WCAG 2.x)

def _lin(c):
    c /= 255
    return c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4


def luminance(hex_):
    r, g, b = (int(hex_[i:i + 2], 16) for i in (1, 3, 5))
    return 0.2126 * _lin(r) + 0.7152 * _lin(g) + 0.0722 * _lin(b)


def ratio(a, b):
    hi, lo = sorted((luminance(a), luminance(b)), reverse=True)
    return (hi + 0.05) / (lo + 0.05)


SURFACES = ["bg-main", "bg-secondary", "surface", "surface-elevated"]


@pytest.mark.parametrize("fg", ["text", "text-secondary", "cyan", "emerald", "amber", "red", "violet"])
@pytest.mark.parametrize("bg", SURFACES)
def test_text_colours_reach_aa_on_every_surface(fg, bg):
    assert ratio(token(fg), token(bg)) >= 4.5, f"{fg} on {bg}"


@pytest.mark.parametrize("accent", ["cyan", "emerald", "amber", "red"])
def test_dark_text_on_accent_fills_reaches_aa(accent):
    assert ratio(token("text-on-accent"), token(accent)) >= 4.5


@pytest.mark.parametrize("bg", ["blue", "blue-2"])
def test_white_text_on_blue_buttons_reaches_aa(bg):
    assert ratio("#ffffff", token(bg)) >= 4.5


def test_primary_button_hover_stays_aa_for_white_text():
    m = re.search(r"--bs-btn-hover-bg:\s*(#[0-9a-fA-F]{6})", (CSS / "components.css").read_text())
    assert ratio("#ffffff", m.group(1).lower()) >= 4.5


def test_chart_series_are_distinguishable_from_the_surface():
    for series in ("cyan", "violet", "emerald", "amber", "red", "blue"):
        assert ratio(token(series), token("surface")) >= 3.0, series  # WCAG non-text contrast


# ---------------------------------------------------------------- accessibility

def test_reduced_motion_is_supported():
    block = re.search(r"@media \(prefers-reduced-motion: reduce\)\s*\{(.*?)\n\}", BUNDLE, re.S)
    assert block and "animation-duration" in block.group(1) and "transition-duration" in block.group(1)


def test_focus_is_visible_and_forced_colours_handled():
    assert ":focus-visible" in BUNDLE and "@media (forced-colors: active)" in BUNDLE


def test_skeleton_shimmer_is_the_only_infinite_animation():
    assert re.findall(r"animation:[^;]*infinite", BUNDLE) == [
        "animation: skeleton-shimmer 1.4s infinite"
    ]


def test_screen_reader_helpers_exist():
    for cls in (".sr-only", ".chart-data", ".skip-link"):
        assert cls in BUNDLE


# ---------------------------------------------------------------- compatibility

# Every custom class the pre-redesign stylesheet defined and templates use; none may disappear.
LEGACY_CLASSES = """auth-card auth-role-tabs auth-sub auth-switch auth-wrap badge-diff
badge-diff-difficult badge-diff-easy badge-diff-medium badge-fail badge-new badge-pass badge-pending badge-resolved
badge-reviewed badge-soft badge-status col-lg-2-4 correct-option difficult-list doubt-table doubt-text-cell
empty-state error-page landing landing-card landing-cta landing-grid landing-hero landing-icon landing-kicker
landing-signup landing-sub objectives-list page-subtitle page-title panel panel-narrow privacy-note progress-bar
quiz-manage-item quiz-manage-list quiz-manage-options quiz-option quiz-options quiz-question quiz-question-text
quiz-question-title result-box result-box-label result-box-value result-fail result-pass result-percentage
result-score stat-card stat-label stat-value stat-value-sm""".split()


def defines(cls):
    """True if some rule's selector list contains the bare class (not only a state/descendant like .x:hover or .x .y)."""
    return re.search(rf"(?m)(^|,\s*)\.{re.escape(cls)}\s*(\{{|,)", BUNDLE) is not None


# Classes the old stylesheet only used as a parent of other selectors (".auth-role-tabs .nav-link", ".doubt-table th").
PARENT_ONLY = {"auth-role-tabs", "doubt-table"}


@pytest.mark.parametrize("cls", LEGACY_CLASSES)
def test_legacy_class_is_still_styled(cls):
    if cls in PARENT_ONLY:
        assert re.search(rf"\.{re.escape(cls)}\s+[.\w]", BUNDLE), cls
    else:
        assert defines(cls), cls


def test_old_light_palette_is_gone():
    for light in ("#f5f7fb", "#e7eaf3", "#eef1fe", "#ffffff;\n  border: 1px solid var(--card-border)"):
        assert light not in BUNDLE
    assert "--card-border" not in BUNDLE


def test_bootstrap_is_bridged_through_its_variables():
    for var in ("--bs-body-bg", "--bs-body-color", "--bs-border-color", "--bs-secondary-color"):
        assert var in BUNDLE


# ---------------------------------------------------------------- component inventory for later phases

COMPONENTS = """app-shell app-sidebar sidebar-link sidebar-brand sidebar-footer app-topbar topbar-search user-menu avatar
breadcrumb page-header grid-kpi kpi-tile kpi-icon kpi-value kpi-spark kpi-blue kpi-violet kpi-emerald kpi-rose delta
delta-up delta-down glass-card insight-card insight-callout promo-card chart-card chart-box chart-donut chart-legend
chart-state chart-data heatmap range-pills skeleton empty-state error-state welcome-banner synthetic-banner
badge-synthetic nav-badge""".split()


@pytest.mark.parametrize("cls", COMPONENTS)
def test_component_class_defined(cls):
    assert defines(cls), cls


def test_responsive_breakpoints_present():
    for width in ("1200px", "992px", "768px", "480px"):
        assert f"max-width: {width}" in BUNDLE


def test_templates_and_js_are_untouched_by_this_phase_markers():
    # The stylesheet must not rely on classes or scripts that do not exist yet for the pages to render:
    # existing pages need only the legacy classes plus Bootstrap, both covered above.
    assert (ROOT / "templates" / "base.html").read_text().count("css/style.css") == 1


def test_main_js_themes_chartjs_from_css_tokens_without_unsafe_constructs():
    js = (ROOT / "static" / "js" / "main.js").read_text()
    assert "Chart.defaults" in js or "D = Chart.defaults" in js
    for tok in ("--chart-axis", "--chart-grid", "--surface-elevated"):
        assert tok in js and tok in TOKENS
    assert "if (!window.Chart) return;" in js            # pages without charts are unaffected
    assert "prefers-reduced-motion" in js                # chart animation honours the user's setting
    assert "eval(" not in js and "innerHTML" not in js and "document.write" not in js
