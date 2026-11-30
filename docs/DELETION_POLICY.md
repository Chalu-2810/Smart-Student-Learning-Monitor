# Deletion policy, topic validation and inactive topics (Phase 2, Step 4)

## Principle
Teachers may delete **content** that no student has used. Anything a student has produced is **history**
and is never deleted silently. This is enforced three times: a pre-check in the route (friendly message),
the database foreign keys (SQLite now enforces them like PostgreSQL), and the ORM mapping (cascades no
longer delete student history).

## Quiz questions (`/teacher/quiz/question/delete/<id>`)
| Situation | Result |
|---|---|
| No student has answered it | Deleted. |
| Referenced by any stored quiz answer | **Refused** with a message; question, answers, attempts and scores are untouched. |
Effect on history: stored quiz results (score, percentage, per-question answers) always stay complete.

## Topics (`/teacher/topics/delete/<id>`)
| Situation | Result |
|---|---|
| No quiz attempts, doubts or learning-activity records | Deleted together with its quiz questions (teacher content). |
| Any attempt/answer, doubt or activity record exists | **Refused**; the message lists the counts (never student identities) and points to *Deactivate*. |
*Deactivate* (Edit topic, untick Active) is the archival mechanism: it was already in the app, hides the topic from
students, and keeps every record. A topic that hasn't been used can be deleted outright.
If a student creates history between the check and the delete, the database rejects the delete and the
teacher sees "now in use" - nothing is lost.
Seeded demo topics all carry history, so they can be deactivated but not deleted.

## topic_id / id validation
* Student doubt: the topic must exist **and be active**; otherwise HTTP 400 with "Please choose a valid topic",
  no row written. Zero, negative, non-numeric and out-of-range ids are rejected the same way.
* Student topic page, quiz GET/POST: nonexistent **or inactive** topic -> 404 (indistinguishable).
* Teacher routes with a nonexistent topic/question id -> 404 page. Teacher doubt filter ignores bad ids.
* `<int:...>` URL parts only match valid database ids (<= 2147483647), so huge ids are a 404 instead of a
  SQLite `OverflowError` (this was a pre-existing HTTP 500).
* Quiz answers must be A/B/C/D (a longer value would fail `VARCHAR(1)` on PostgreSQL only).
* Over-length text (topic title 200, URLs 500, options 300, signup name/email 120) is rejected with a message
  instead of failing on PostgreSQL only.
* A global safety net turns any remaining `IntegrityError` into a rolled-back 409 page.

## Inactive topics
Students cannot open the topic page, open the quiz or submit it (404, server-side). Completed results stay
readable by their owner at `/student/result/<attempt_id>` (other students: 403). Teachers keep full access.
Re-activating restores student access.

## SQLite foreign keys
The app turns on `PRAGMA foreign_keys=ON` for SQLite connections (`SQLITE_FOREIGN_KEYS=false` opts out).
Existing rows are not re-checked; the shipped database.db passes `PRAGMA foreign_key_check`.
Alembic batch migrations that rebuild tables on SQLite should run with foreign keys off (Alembic cookbook);
revisions 0001/0002 do not use batch mode and were verified with enforcement on.

## Not verified
No live PostgreSQL server was available. PostgreSQL compatibility was reviewed in code, the new queries
were compiled with the PostgreSQL dialect, and SQLite with enforced foreign keys was used as the stand-in.
