# Privacy (Phase 9)

This document states what the application does and does not protect. It does not claim anonymity.

## What data exists
Accounts (name, email, role, password hash), quiz attempts and answers, doubts (free text, category, difficulty, status, created time), and
learning-activity events. Nothing else is collected: no analytics scripts, no third-party trackers, no uploads. Fonts/CSS/JS come from public CDNs
(see SECURITY.md), which receive the visitor's IP address as any CDN does.

## Who can see what
| Viewer | Sees |
|---|---|
| Student | Only their own attempts, doubts, progress and CSV exports. |
| Teacher | Doubt text without a name; aggregate statistics only when a group has at least `MIN_COHORT_SIZE` (5 in production) distinct students; per-question bands under the same rule. Never an individual student's attempts, scores, email or per-student risk. |
| Anyone else | Nothing (every route requires login except the landing, login, signup and health pages). |

## Doubts: threat model and what changed in Phase 9
**Threat.** A teacher who knows the class can often recognise a doubt's author from the *wording*, the *topic*, and *when* it was written (for example
"sent the evening after Tuesday's lesson"). The cohort threshold protects aggregates but does not apply to free text, so the doubt list was the main remaining
re-identification channel. Other channels considered: filtering (narrowing to one doubt by combining topic, category, difficulty, status and date), list order
(newest-first reveals submission order), sequential ids in the page, status changes, and cross-page comparison with analytics.

| Channel | Mitigation | Residual risk |
|---|---|---|
| Time of submission | Teachers see only the **week** (Monday start); date filters snap to whole weeks, so a single day cannot be isolated. | A week is still a clue in a small class. |
| Small class (fewer than `MIN_COHORT_SIZE` students) | **No timing at all**: no date column, no date filter, list ordered by category, topic and wording instead of by time; the dashboard says so. | Wording and topic remain. |
| Order | As above for small classes. | none for small classes; weekly resolution otherwise. |
| Identifiers typed by the student | The form tells students it is *not fully anonymous*; e-mail addresses are refused; phone-like numbers need a confirmation tick (a long number can be part of a maths problem). Text the student typed is kept so they can edit it. Doubts are limited to 2,000 characters. | A student can still type a name or other detail the checks do not recognise (the system cannot know what is identifying). |
| Sequential ids | Row labels use the row position, not the database id. | The status-update form URL contains the id (needed to update the right row). The id is not linked to a student. |
| Wording of the interface | "Anonymous" claims were replaced by "names are hidden / your name is not shown", and the pages say plainly that doubts are not anonymous. | n/a |
| Cross-page comparison | Analytics categories are suppressed below 5 distinct students, but the doubt list necessarily shows each doubt's category. That is accepted: the list is individual-level content by design and carries no name. | A teacher can count doubts per category from the list. |
| Exports | No row-level doubt export exists for teachers. Teacher exports are the same suppressed aggregates as the pages. Students may export only their own doubts. | n/a |
| Data model | Unchanged. No new data is collected or stored. | n/a |

**Not done, and why.** Hiding doubt text in small classes would remove the teacher's ability to help; adding noise to text is not meaningful. Aggregating
doubts only (counts) is available through analytics but is not enough to answer a student's question. The trade-off is documented rather than hidden.

## Aggregate disclosure control
See SECURITY.md "Privacy of teacher-facing intelligence": threshold of 5 (enforced at startup in production), merging of small ordinal groups, fixed weekly
buckets, no caller-chosen ranges on aggregates, withheld values leaving no hint. It is threshold-based, not differential privacy.

## Retention and deletion
See DELETION_POLICY.md. There is no automatic retention limit; deleting a student requires the documented operator procedure. This is a known gap for any
real deployment (see PHASE9_FINAL_AUDIT.md).

## Student responsibilities (shown to students)
Do not put names, phone numbers, e-mail addresses, or health or family details in a doubt.

## Not a compliance statement
This project has not been reviewed against GDPR, FERPA, India's DPDP Act or school policies. Real student data needs a legal basis, consent where required, a
data-protection assessment, and a process for access and deletion requests, none of which exist here.
