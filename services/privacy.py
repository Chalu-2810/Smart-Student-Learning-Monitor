"""Small-group privacy rules shared by every teacher-facing aggregate (see docs/SECURITY.md, "Small-group privacy").

Rules (``minimum`` = ``MIN_COHORT_SIZE``, default 5, enforced on the server before anything is rendered):

R1  An aggregate needs at least ``minimum`` distinct contributing students, otherwise it is withheld (``None``).
R2  A total is only ever the sum of the segments that are actually displayed. Hidden segments are left out of the
    total instead of being subtracted from it, so a hidden value cannot be recovered as ``total - shown``.
R3  Ordinal distributions merge neighbouring groups until every displayed group has at least ``minimum`` students.
R4  A count and its complement (``k`` and ``N - k``) are only shown together when both are at least ``minimum``.
R5  Time series use fixed calendar buckets (no caller-chosen ranges or filters, which would allow differencing); a
    bucket with too few students is "insufficient data", indistinguishable from an empty bucket.
R6  A withheld value carries no size, id or hint: the payload has ``None`` and nothing else about the segment.
"""
from flask import current_app


def min_cohort():
    return current_app.config["MIN_COHORT_SIZE"]


def enough(n, minimum=None):
    return n is not None and n >= (min_cohort() if minimum is None else minimum)


def both_sides_enough(k, total, minimum=None):
    """R4: ``k`` students and the ``total - k`` others must both be large enough to describe."""
    m = min_cohort() if minimum is None else minimum
    return k >= m and (total - k) >= m


def notice(minimum=None):
    """Static explanation (independent of the data, so the wording cannot leak anything)."""
    m = min_cohort() if minimum is None else minimum
    return (f"To protect student privacy, statistics that would describe fewer than {m} students are not shown, "
            "and values that could reveal such a group by subtraction are withheld too.")


def merge_small_groups(counts, minimum):
    """Merge ordinal groups until every group is at least ``minimum``, so no displayed number describes fewer
    than ``minimum`` students and no hidden cell can be obtained by subtracting from a total.

    ``counts`` is an ordered mapping level -> students. A group below the minimum is merged with its smaller
    neighbour ("Medium + Low"); if everything ends up in one group, only the total remains.
    Returns ``[{"label", "levels", "count"}, ...]``.
    """
    groups = [{"levels": [k], "count": v} for k, v in counts.items()]
    while len(groups) > 1 and any(g["count"] < minimum for g in groups):
        i = min(range(len(groups)), key=lambda j: (groups[j]["count"], j))
        neighbours = [j for j in (i - 1, i + 1) if 0 <= j < len(groups)]
        j = min(neighbours, key=lambda n: (groups[n]["count"], n))
        lo, hi = sorted((i, j))
        groups[lo:hi + 1] = [{"levels": groups[lo]["levels"] + groups[hi]["levels"],
                              "count": groups[lo]["count"] + groups[hi]["count"]}]
    for g in groups:
        g["label"] = " + ".join(g["levels"])
    return groups
