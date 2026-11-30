"""Verify the Subresource Integrity (SRI) hashes in templates/base.html (standard library only).

Every CDN <script>/<link> in base.html that carries an ``integrity`` attribute is checked against the real bytes:

    python scripts/verify_sri.py                       # live: download each URL from the CDN and compare (needs network)
    python scripts/verify_sri.py --npm-dir DIR         # offline: compare with files of the exact pinned npm packages
                                                       #   (DIR/<package>/<path>, e.g. from `npm install bootstrap@5.3.2`)
Exit codes: 0 all hashes match, 1 a mismatch (the browser would block that file), 2 a file could not be obtained.
"""
import base64
import hashlib
import json
import re
import sys
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
BASE = ROOT / "templates" / "base.html"
CDN = re.compile(r"^https://cdn\.jsdelivr\.net/npm/(?P<pkg>(?:@[^/@]+/)?[^/@]+)@(?P<ver>[^/]+)/(?P<path>.+)$")


def sri(data):
    return "sha384-" + base64.b64encode(hashlib.sha384(data).digest()).decode()


def parse_assets(html):
    """[(url, integrity or None, crossorigin or None)] for CDN scripts and stylesheets, in document order."""
    assets = []
    for tag in re.findall(r"<(?:script|link)\b[^>]*>", html, re.S):
        url = re.search(r'\b(?:src|href)="(https://cdn\.jsdelivr\.net/[^"]+)"', tag)
        if url:
            integrity = re.search(r'\bintegrity="([^"]+)"', tag)
            cross = re.search(r'\bcrossorigin="([^"]*)"', tag)
            assets.append((url[1], integrity[1] if integrity else None, cross[1] if cross else None))
    return assets


def read_from_npm(url, npm_dir):
    m = CDN.match(url)
    if not m:
        raise ValueError(f"not a pinned jsDelivr npm URL: {url}")
    package = Path(npm_dir) / m["pkg"]
    version = json.loads((package / "package.json").read_text(encoding="utf-8"))["version"]
    if version != m["ver"]:
        raise ValueError(f"{m['pkg']}: URL pins {m['ver']} but {npm_dir} holds {version}")
    return (package / m["path"]).read_bytes()


def download(url):
    with urllib.request.urlopen(url, timeout=30) as resp:  # noqa: S310 - fixed https jsDelivr URLs from our own template
        return resp.read()


def main(argv):
    npm_dir = argv[argv.index("--npm-dir") + 1] if "--npm-dir" in argv else None
    status = 0
    for url, integrity, cross in parse_assets(BASE.read_text(encoding="utf-8")):
        if not integrity:
            print(f"MISSING  {url}: no integrity attribute")
            status = max(status, 1)
            continue
        try:
            actual = sri(read_from_npm(url, npm_dir) if npm_dir else download(url))
        except Exception as exc:  # network, missing file, version mismatch
            print(f"ERROR    {url}: {exc}")
            status = 2 if status == 0 else status
            continue
        ok = actual == integrity and cross == "anonymous"
        print(f"{'OK      ' if ok else 'MISMATCH'} {url}\n         expected {integrity}\n         actual   {actual}")
        if not ok:
            status = 1
    return status


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
