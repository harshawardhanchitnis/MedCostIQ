"""The application's own PostgreSQL login: ``python -m medcostiq_api.dbroles`` (run after the migrations).

The role that owns a table can drop its triggers, so an API that connects as the owner could switch off the append-only
protection of ``audit_logs``. Migrations and seeding keep using the owner; the API and worker connect as this role, which
may read and write data but owns nothing and can only add to and read the audit trail. Safe to run on every start.
"""

from __future__ import annotations

import asyncio
import os
import re

import structlog
from sqlalchemy import text

from .core.config import get_settings
from .core.database import create_engine

log = structlog.get_logger("medcostiq.dbroles")


async def ensure_app_role(database_url: str, role: str, password: str) -> None:
    """Create or update ``role`` and reset its privileges. ``database_url`` must connect as the owner of the tables."""
    if not re.fullmatch(r"[a-z_][a-z0-9_]{0,62}", role):
        raise ValueError(f"APP_DB_USER must be a plain lower-case name, got {role!r}")
    if not password:
        raise ValueError("APP_DB_PASSWORD must not be empty")
    engine = create_engine(database_url)
    try:
        async with engine.begin() as conn:
            owner, database = (await conn.execute(text("SELECT current_user, current_database()"))).one()
            if owner == role:
                raise ValueError("APP_DB_USER must differ from the database owner")
            exists = (await conn.execute(text("SELECT 1 FROM pg_roles WHERE rolname = :r"), {"r": role})).scalar()
            # PostgreSQL takes no bind parameters here; format() quotes the name (%I) and the password (%L) safely
            ddl = (await conn.execute(text(
                "SELECT format(CAST(:t AS text), CAST(:r AS text), CAST(:p AS text))"), {
                    "t": ("ALTER" if exists else "CREATE") + " ROLE %I LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE "
                                                             "NOREPLICATION NOBYPASSRLS PASSWORD %L",
                    "r": role, "p": password})).scalar_one()
            await conn.exec_driver_sql(ddl)
            db = '"' + database.replace('"', '""') + '"'
            for stmt in (
                f"GRANT CONNECT ON DATABASE {db} TO {role}",
                f"GRANT USAGE ON SCHEMA public TO {role}",
                f"GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA public TO {role}",
                f"GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA public TO {role}",
                f"REVOKE UPDATE, DELETE ON audit_logs FROM {role}",
                f"REVOKE INSERT, UPDATE, DELETE ON alembic_version FROM {role}",
            ):
                await conn.exec_driver_sql(stmt)
        log.info("app_role_ready", role=role)
    finally:
        await engine.dispose()


def main() -> None:
    role, url = os.environ.get("APP_DB_USER", ""), get_settings().database_url
    if role and url.startswith("postgresql"):
        asyncio.run(ensure_app_role(url, role, os.environ.get("APP_DB_PASSWORD", "")))


if __name__ == "__main__":
    main()
