"""Safe CSV responses (Phase 7).

* Formula injection: any text cell that a spreadsheet could read as a formula (leading ``=``, ``+``, ``-``, ``@``, tab or
  carriage return, also after leading blanks) is prefixed with an apostrophe. Real numbers are passed through untouched.
* Filenames are fixed words plus the date; nothing user-supplied ever reaches ``Content-Disposition``.
* Responses are ``text/csv``, downloaded as attachments, never cached, with ``nosniff`` set app-wide.
* Callers pass in data already filtered and suppressed for privacy; this module only serialises it.
"""
import csv
import io
import re
from datetime import date

from flask import Response

FORMULA_START = ("=", "+", "-", "@", "\t", "\r")
STEM = re.compile(r"^[a-z0-9-]{1,60}$")
MAX_ROWS = 5000


def safe_cell(value):
    if value is None:
        return ""
    if isinstance(value, bool):
        return "yes" if value else "no"
    if isinstance(value, (int, float)):
        return value
    text = str(value).replace("\x00", "")
    probe = text.lstrip("  ")
    if probe and probe[0] in FORMULA_START:
        return "'" + text
    return text


def csv_response(stem, header, rows, today=None):
    if not STEM.match(stem):
        raise ValueError("unsafe export name")
    buf = io.StringIO(newline="")
    writer = csv.writer(buf, lineterminator="\r\n", quoting=csv.QUOTE_ALL)
    writer.writerow([safe_cell(h) for h in header])
    for count, row in enumerate(rows):
        if count >= MAX_ROWS:
            break
        writer.writerow([safe_cell(c) for c in row])
    stamp = (today or date.today()).strftime("%Y%m%d")
    resp = Response(buf.getvalue(), mimetype="text/csv")
    resp.headers["Content-Type"] = "text/csv; charset=utf-8"
    resp.headers["Content-Disposition"] = f'attachment; filename="{stem}-{stamp}.csv"'
    resp.headers["Cache-Control"] = "no-store"
    return resp
