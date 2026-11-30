"""Build static/css/style.css from the CSS source modules (standard library only).

``base.html`` links a single stylesheet and the CSP forbids ``@import`` in it, so the modules in
``static/css/`` are concatenated, in a fixed order, into ``style.css``. The output is deterministic
(no timestamps), which lets a test and CI verify the committed bundle is in sync.

    python scripts/build_css.py            # rewrite static/css/style.css
    python scripts/build_css.py --check    # exit 1 if style.css is out of date (writes nothing)
"""
import sys
from pathlib import Path

CSS_DIR = Path(__file__).resolve().parent.parent / "static" / "css"
BUNDLE = CSS_DIR / "style.css"
# Order matters: tokens first, responsive last so its media queries win.
MODULES = ["tokens.css", "base.css", "layout.css", "components.css", "charts.css", "dashboards.css", "public.css", "student.css", "teacher.css", "lab.css", "interactions.css", "polish.css", "responsive.css"]
HEADER = (
    "/* GENERATED FILE - do not edit. Source modules: static/css/{names}.\n"
    "   Rebuild with: python scripts/build_css.py (a test fails if this file is out of date). */\n"
)


def build():
    parts = [HEADER.format(names=", ".join(MODULES))]
    for name in MODULES:
        text = (CSS_DIR / name).read_text(encoding="utf-8").replace("\r\n", "\n").strip("\n")
        parts.append(f"\n/* ===== {name} ===== */\n{text}\n")
    return "".join(parts)


def main(argv):
    out = build()
    if "--check" in argv:
        current = BUNDLE.read_text(encoding="utf-8") if BUNDLE.exists() else ""
        if current != out:
            print("static/css/style.css is out of date; run: python scripts/build_css.py")
            return 1
        print("style.css is up to date")
        return 0
    BUNDLE.write_text(out, encoding="utf-8")
    print(f"wrote {BUNDLE} ({len(out.encode('utf-8'))} bytes from {len(MODULES)} modules)")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
