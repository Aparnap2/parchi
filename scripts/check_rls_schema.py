#!/usr/bin/env python3
"""Verify PostgreSQL RLS coverage and non-owner runtime role guarantees."""

from __future__ import annotations

import sys

from sqlalchemy import text
from sqlalchemy.engine import make_url

from parchi.config import Settings
from parchi.db.base import create_db_engine

GLOBAL_EXEMPT_TABLES = frozenset(
    {
        "alembic_version",
        "organizations",
        "users",
        "telegram_updates",
    }
)


def main() -> int:
    settings = Settings()
    admin_engine = create_db_engine(settings.test_admin_database_url)
    runtime_role = make_url(settings.test_database_url).username or "parchi_app"
    errors: list[str] = []
    try:
        with admin_engine.connect() as conn:
            role_row = conn.execute(
                text(
                    "SELECT rolsuper, rolbypassrls, rolcreatedb, rolcreaterole "
                    "FROM pg_roles WHERE rolname = :role"
                ),
                {"role": runtime_role},
            ).first()
            if role_row is None:
                errors.append(f"Runtime role {runtime_role!r} does not exist")
            else:
                rolsuper, rolbypassrls, rolcreatedb, rolcreaterole = role_row
                if rolsuper:
                    errors.append(f"{runtime_role} must NOT be SUPERUSER")
                if rolbypassrls:
                    errors.append(f"{runtime_role} must NOT have BYPASSRLS")
                if rolcreatedb:
                    errors.append(f"{runtime_role} must NOT have CREATEDB")
                if rolcreaterole:
                    errors.append(f"{runtime_role} must NOT have CREATEROLE")

            tables = conn.execute(
                text(
                    "SELECT c.relname, c.relrowsecurity, c.relforcerowsecurity, "
                    "pg_get_userbyid(c.relowner) AS owner, "
                    "(SELECT count(*) FROM pg_policies p "
                    " WHERE p.schemaname = 'public' AND p.tablename = c.relname) AS policies "
                    "FROM pg_class c "
                    "JOIN pg_namespace n ON n.oid = c.relnamespace "
                    "WHERE n.nspname = 'public' AND c.relkind = 'r' "
                    "ORDER BY c.relname"
                )
            ).all()

            checked = 0
            for relname, rls_on, rls_forced, owner, policy_count in tables:
                if owner == runtime_role:
                    errors.append(f"Runtime role {runtime_role} must not own table {relname}")
                if relname in GLOBAL_EXEMPT_TABLES:
                    continue
                checked += 1
                if not rls_on:
                    errors.append(f"Table {relname}: ENABLE ROW LEVEL SECURITY missing")
                if not rls_forced:
                    errors.append(f"Table {relname}: FORCE ROW LEVEL SECURITY missing")
                if int(policy_count) < 1:
                    errors.append(f"Table {relname}: no RLS policy defined")
    finally:
        admin_engine.dispose()

    if errors:
        for err in errors:
            sys.stderr.write(f"RLS FAIL: {err}\n")
        return 1
    sys.stdout.write(
        f"RLS OK: {checked} tenant tables have ENABLE+FORCE RLS and policies; "
        f"role {runtime_role} is least-privilege\n"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
