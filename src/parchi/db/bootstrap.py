"""Test/database bootstrap helpers (explicit, admin-only operations).

These helpers are used by ``parchi migrate/seed`` developer flows, the
verification scripts and the integration test session fixture. They must only
ever target the local/CI test database named in ``TEST_ADMIN_DATABASE_URL``.
"""

from __future__ import annotations

import os
from pathlib import Path

from alembic import command as alembic_command
from alembic.config import Config
from psycopg import sql
from sqlalchemy.engine import make_url

from parchi.config import PROJECT_ROOT
from parchi.db.base import create_db_engine


def reset_public_schema(admin_url: str) -> None:
    """Drop and recreate ``public`` (test databases only)."""
    engine = create_db_engine(admin_url)
    try:
        with engine.begin() as connection:
            connection.exec_driver_sql("DROP SCHEMA IF EXISTS public CASCADE")
            connection.exec_driver_sql("CREATE SCHEMA public")
    finally:
        engine.dispose()


def run_migrations(admin_url: str, revision: str = "head") -> None:
    """Apply Alembic migrations through the real migration environment."""
    previous = os.environ.get("ADMIN_DATABASE_URL")
    os.environ["ADMIN_DATABASE_URL"] = admin_url
    try:
        config = Config(str(Path(PROJECT_ROOT) / "alembic.ini"))
        config.set_main_option("script_location", str(Path(PROJECT_ROOT) / "migrations"))
        config.set_main_option("sqlalchemy.url", admin_url)
        alembic_command.upgrade(config, revision)
    finally:
        if previous is None:
            os.environ.pop("ADMIN_DATABASE_URL", None)
        else:
            os.environ["ADMIN_DATABASE_URL"] = previous


def activate_runtime_role(admin_url: str, runtime_url: str) -> None:
    """Set LOGIN/password on the non-owner runtime role from the runtime URL.

    The migrations deliberately create the role ``NOLOGIN`` with no password
    literal in SQL. Deployment/bootstrap supplies the credential from the
    environment. This function is the local/test equivalent.
    """
    runtime = make_url(runtime_url)
    role = runtime.username
    password = runtime.password
    if not role or not password:
        raise ValueError("Runtime database URL must include a username and password")
    engine = create_db_engine(admin_url)
    try:
        with engine.begin() as connection:
            raw = connection.connection.driver_connection
            if raw is None:
                raise RuntimeError("Database driver connection is unavailable")
            with raw.cursor() as cursor:
                cursor.execute(
                    sql.SQL(
                        "ALTER ROLE {} WITH LOGIN PASSWORD {} "
                        "NOSUPERUSER NOBYPASSRLS NOCREATEDB NOCREATEROLE"
                    ).format(sql.Identifier(role), sql.Literal(password))
                )
    finally:
        engine.dispose()


def truncate_all_tables(admin_url: str) -> None:
    """Clear every application table (never ``alembic_version``)."""
    engine = create_db_engine(admin_url)
    try:
        with engine.begin() as connection:
            rows = connection.exec_driver_sql(
                "SELECT tablename FROM pg_tables WHERE schemaname = 'public' "
                "AND tablename <> 'alembic_version' ORDER BY tablename"
            ).all()
            names = [str(row[0]) for row in rows]
            if not names:
                return
            statement = sql.SQL("TRUNCATE TABLE {} RESTART IDENTITY CASCADE").format(
                sql.SQL(", ").join(sql.Identifier("public", name) for name in names)
            )
            raw = connection.connection.driver_connection
            if raw is None:
                raise RuntimeError("Database driver connection is unavailable")
            with raw.cursor() as cursor:
                cursor.execute(statement)
    finally:
        engine.dispose()


def prepare_test_database(admin_url: str, runtime_url: str) -> None:
    """Reset schema, apply migrations and activate the runtime role."""
    reset_public_schema(admin_url)
    run_migrations(admin_url)
    activate_runtime_role(admin_url, runtime_url)
