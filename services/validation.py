"""Input-length checks derived from the model columns.

SQLite ignores VARCHAR(n); PostgreSQL rejects over-length values with a DataError (HTTP 500).
Validating up front gives the same user-facing behaviour on both databases.
"""


MAX_DB_ID = 2_147_483_647  # PostgreSQL INTEGER primary-key range; larger ids can never exist


def valid_db_id(value):
    return isinstance(value, int) and 0 < value <= MAX_DB_ID


def max_length(column_attr):
    return column_attr.property.columns[0].type.length


def first_too_long(fields):
    """fields: iterable of (label, value, column_attr). Returns an error message or None."""
    for label, value, column_attr in fields:
        limit = max_length(column_attr)
        if value is not None and limit and len(value) > limit:
            return f"{label} must be at most {limit} characters (got {len(value)})."
    return None


# ---------------------------------------------------------------- credentials policy

MIN_PASSWORD_LENGTH = 6          # self-service signup policy (unchanged since v1)
MIN_ADMIN_PASSWORD_LENGTH = 12   # teacher accounts created through the CLI (privileged, see all students)
MAX_PASSWORD_LENGTH = 128
_BANNED_PASSWORD_PARTS = ("password", "teacher123", "student123", "changeme", "qwerty", "letmein", "welcome",
                          "admin123", "12345678", "iloveyou")
EMAIL_PATTERN = r"^[^@\s]+@[^@\s]+\.[^@\s]+$"


def password_problem(password, *, strict=False, name="", email=""):
    """Return why a password is unacceptable, or None. strict=True is the teacher-account policy."""
    if not password:
        return "A password is required (there is no default password)."
    if len(password) > MAX_PASSWORD_LENGTH:
        return f"Password must be at most {MAX_PASSWORD_LENGTH} characters."
    minimum = MIN_ADMIN_PASSWORD_LENGTH if strict else MIN_PASSWORD_LENGTH
    if len(password) < minimum:
        return f"Password must be at least {minimum} characters."
    if not strict:
        return None
    squashed = "".join(ch for ch in password.lower() if ch.isalnum())
    if any(part in squashed for part in _BANNED_PASSWORD_PARTS):
        return "Password is too common or looks like a demo/default password."
    if len(set(password)) < 5:
        return "Password has too little variety."
    local = email.split("@")[0].lower() if email else ""
    if (len(local) >= 4 and local in password.lower()) or (len(name.strip()) >= 4 and name.strip().lower() in password.lower()):
        return "Password must not contain the account's name or email."
    return None


def email_problem(email):
    import re
    if not email:
        return "Email is required."
    if len(email) > max_length_value("email") or not re.match(EMAIL_PATTERN, email):
        return "Enter a valid email address (at most 120 characters)."
    return None


def max_length_value(field):
    from models.models import User
    return max_length(getattr(User, field))
