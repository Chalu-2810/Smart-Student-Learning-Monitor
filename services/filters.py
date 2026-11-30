"""Server-side validation of list filters (Phase 7).

Every filter value is checked here, against a whitelist or a strict format, before it is used in a query or echoed back.
Unknown or malformed values are dropped (never reflected into a URL or a query), and a human-readable error is returned
so the page can say what was ignored. Queries built from these values always use bound parameters.
"""
from datetime import date, datetime, timedelta

from services.validation import valid_db_id

EARLIEST = date(2000, 1, 1)
MAX_TEXT = 100

#: Student-facing performance categories, as percentage ranges [low, high). They match ``QuizAttempt.passed()`` (>= 40).
PERFORMANCE = {"strong": (80, 101), "good": (60, 80), "developing": (40, 60), "review": (0, 40)}
PERFORMANCE_LABELS = {"strong": "Strong (80% or more)", "good": "Good (60-79%)",
                      "developing": "Developing (40-59%)", "review": "Needs review (under 40%)"}


def text(raw, maxlen=MAX_TEXT):
    return (raw or "").strip()[:maxlen]


def choice(raw, allowed):
    raw = (raw or "").strip()
    return raw if raw in allowed else ""


def topic_id(raw):
    """A positive database id, or None."""
    try:
        value = int(str(raw).strip())
    except (TypeError, ValueError):
        return None
    return value if valid_db_id(value) else None


def parse_date(raw):
    """ISO ``YYYY-MM-DD`` between 2000-01-01 and tomorrow, else ``(None, error)``. Empty input is not an error."""
    raw = (raw or "").strip()
    if not raw:
        return None, None
    try:
        value = datetime.strptime(raw, "%Y-%m-%d").date()
    except ValueError:
        return None, "Dates must look like 2026-11-28."
    if value < EARLIEST or value > date.today() + timedelta(days=1):
        return None, "That date is outside the supported range."
    return value, None


def date_range(args, start="from", end="to"):
    """Validated inclusive range plus ``errors``. A reversed range is rejected as a whole (both ends dropped)."""
    errors = []
    lo, err = parse_date(args.get(start))
    if err:
        errors.append(f"Start date: {err}")
    hi, err = parse_date(args.get(end))
    if err:
        errors.append(f"End date: {err}")
    if lo and hi and lo > hi:
        errors.append("The start date is after the end date, so the date filter was ignored.")
        lo = hi = None
    return {"from": lo, "to": hi, "errors": errors}


def day_bounds(lo, hi):
    """``(start_inclusive, end_exclusive)`` datetimes for an inclusive date range; either may be None."""
    return (datetime.combine(lo, datetime.min.time()) if lo else None,
            datetime.combine(hi + timedelta(days=1), datetime.min.time()) if hi else None)


def apply_date_filter(query, column, lo, hi):
    start, end = day_bounds(lo, hi)
    if start is not None:
        query = query.filter(column >= start)
    if end is not None:
        query = query.filter(column < end)
    return query


def iso(value):
    return value.isoformat() if value else ""


def like_escape(raw):
    """Escape LIKE wildcards so user text is matched literally (use with ``escape="\\\\"``)."""
    return raw.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
