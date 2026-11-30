"""add the three learning_activities indexes declared on the model

Revision ID: 0002
Revises: 0001
Create Date: 2026-11-12

The LearningActivity model declares index=True on student_id, topic_id and created_at, but the
Phase 1 database.db created that table by hand without them. This revision makes every database
converge on the model:
* fresh database (empty SQLite / Neon): the indexes are created;
* stamped legacy database.db: the indexes are created the first time `flask db upgrade` is run
  (stamping alone changes nothing);
* a database that already has them (created by db.create_all()): nothing is done (idempotent).
Index creation is non-destructive; no row is read or modified.
"""
from alembic import context, op
import sqlalchemy as sa


revision = "0002"
down_revision = "0001"
branch_labels = None
depends_on = None

TABLE = "learning_activities"
INDEXES = [
    ("ix_learning_activities_student_id", "student_id"),
    ("ix_learning_activities_topic_id", "topic_id"),
    ("ix_learning_activities_created_at", "created_at"),
]


def _existing_index_names():
    if context.is_offline_mode():  # `flask db upgrade --sql`: cannot inspect, emit everything
        return set()
    return {i["name"] for i in sa.inspect(op.get_bind()).get_indexes(TABLE)}


def upgrade():
    existing = _existing_index_names()
    for name, column in INDEXES:
        if name not in existing:
            op.create_index(op.f(name), TABLE, [column], unique=False)


def downgrade():
    existing = _existing_index_names()
    for name, _column in INDEXES:
        if context.is_offline_mode() or name in existing:
            op.drop_index(op.f(name), table_name=TABLE)
