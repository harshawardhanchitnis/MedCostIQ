"""Review fixes for the platform layer.

* users.email: keep the UNIQUE constraint, drop the redundant non-unique ix_users_email (model and migration now
  agree, so ``alembic check`` passes).
* audit_logs.user_id: no foreign key any more (plain id + actor_email). ON DELETE SET NULL collided with the
  append-only trigger, so no user with audit rows could be erased.
* audit_logs: TRUNCATE is blocked on PostgreSQL; UPDATE/DELETE are now blocked on SQLite too.
* Indexes for the foreign keys that had none.

Revision ID: 0002_review_platform
Revises: 0001_initial
Create Date: 2026-12-02
"""
from __future__ import annotations

from collections.abc import Sequence

from alembic import op

revision: str = "0002_review_platform"
down_revision: str | None = "0001_initial"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

FK_INDEXES = (
    ("ix_audit_logs_user_id", "audit_logs", "user_id"),
    ("ix_batch_jobs_model_version_id", "batch_jobs", "model_version_id"),
    ("ix_prediction_runs_model_version_id", "prediction_runs", "model_version_id"),
    ("ix_users_organization_id", "users", "organization_id"),
)
# SQLite reflects unnamed constraints without a name; batch mode needs a convention to address the FK.
SQLITE_NAMES = {"fk": "fk_%(table_name)s_%(column_0_name)s_%(referred_table_name)s"}
SQLITE_TRIGGERS = (
    ("trg_audit_logs_no_update", "UPDATE"),
    ("trg_audit_logs_no_delete", "DELETE"),
)


def upgrade() -> None:
    dialect = op.get_bind().dialect.name
    op.drop_index("ix_users_email", table_name="users")
    if dialect == "sqlite":
        with op.batch_alter_table("audit_logs", naming_convention=SQLITE_NAMES) as batch:
            batch.drop_constraint("fk_audit_logs_user_id_users", type_="foreignkey")
    else:
        op.drop_constraint("audit_logs_user_id_fkey", "audit_logs", type_="foreignkey")
    for name, table, column in FK_INDEXES:
        op.create_index(name, table, [column])

    if dialect == "postgresql":
        # audit_logs_immutable() comes from 0001_initial; it raises for statement-level triggers as well.
        op.execute("CREATE TRIGGER trg_audit_logs_no_truncate BEFORE TRUNCATE ON audit_logs "
                   "FOR EACH STATEMENT EXECUTE FUNCTION audit_logs_immutable()")
    elif dialect == "sqlite":
        for name, event in SQLITE_TRIGGERS:
            op.execute(f"CREATE TRIGGER {name} BEFORE {event} ON audit_logs "
                       "BEGIN SELECT RAISE(ABORT, 'audit_logs is append-only'); END")


def downgrade() -> None:
    dialect = op.get_bind().dialect.name
    if dialect == "postgresql":
        op.execute("DROP TRIGGER IF EXISTS trg_audit_logs_no_truncate ON audit_logs")
    elif dialect == "sqlite":
        for name, _ in SQLITE_TRIGGERS:
            op.execute(f"DROP TRIGGER IF EXISTS {name}")
    for name, table, _ in reversed(FK_INDEXES):
        op.drop_index(name, table_name=table)
    if dialect == "sqlite":
        with op.batch_alter_table("audit_logs", naming_convention=SQLITE_NAMES) as batch:
            batch.create_foreign_key("fk_audit_logs_user_id_users", "users", ["user_id"], ["id"], ondelete="SET NULL")
    else:
        op.create_foreign_key("audit_logs_user_id_fkey", "audit_logs", "users", ["user_id"], ["id"],
                              ondelete="SET NULL")
    op.create_index("ix_users_email", "users", ["email"])
