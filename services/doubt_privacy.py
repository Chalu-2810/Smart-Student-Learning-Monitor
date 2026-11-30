"""Teacher-facing exposure of individual doubts (Phase 9).

Doubt text is individual-level content by design: a teacher needs it to help. It carries no name, but in a small
class the wording, the topic and *when* it was written can point to one student. This module limits what is
avoidable without removing the workflow:

* Timing is shown only as the week it was submitted (Monday start, the same buckets the analytics use), never a day
  or a time of day.
* In a class with fewer than ``MIN_COHORT_SIZE`` students no timing is shown or filterable at all, and the list is
  ordered by topic, category and wording, not by submission time (newest-first ordering would itself reveal timing).
* Date filters snap to whole weeks, so a filter cannot isolate a single day.
* Students are warned, and e-mail addresses are refused, so identifying details are not stored in free text.

This does not make doubts anonymous: recognisable wording remains possible and is documented in docs/PRIVACY.md.
"""
import re
from datetime import date, timedelta

from models.models import User
from services import privacy

EMAIL = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)+")
# 10+ digits allowing the usual separators (+91 98765 43210, 555-123-4567, (555) 123 4567).
PHONE = re.compile(r"(?<![\w.])\+?\(?\d[\d\s().-]{8,}\d(?![\w])")


def small_class():
    """True when the number of registered students is below the privacy threshold (R1)."""
    return User.query.filter_by(role="student").count() < privacy.min_cohort()


def week_start(day):
    return day - timedelta(days=day.weekday())


def week_label(moment):
    return "Week of " + week_start(moment.date() if hasattr(moment, "date") else moment).strftime("%d %b %Y")


def snap_to_weeks(lo, hi):
    """Widen a date range to whole Monday-Sunday weeks so it cannot isolate a single day."""
    return (week_start(lo) if lo else None), ((week_start(hi) + timedelta(days=6)) if hi else None)


def personal_identifiers(text):
    """Names of identifier types found in ``text``: any of ``"email address"``, ``"phone-like number"``."""
    found = []
    if EMAIL.search(text):
        found.append("email address")
    digits_runs = [m.group(0) for m in PHONE.finditer(text)]
    if any(len(re.sub(r"\D", "", run)) >= 10 for run in digits_runs):
        found.append("phone-like number")
    return found
