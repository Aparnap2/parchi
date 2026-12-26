"""Real PostgreSQL 16 RLS isolation and least-privilege role tests."""

from __future__ import annotations

import uuid
from pathlib import Path

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError

from parchi.config import PROJECT_ROOT, Settings
from parchi.db.base import admin_session, create_db_engine, org_session
from parchi.db.bootstrap import prepare_test_database, truncate_all_tables
from parchi.db.models import AuditEvent, Organization, Outlet
from parchi.services.imports import seed_from_json_file

SEED_PATH: Path = PROJECT_ROOT / "examples" / "seed.json"


@pytest.fixture(scope="module")
def pg_settings() -> Settings:
    settings = Settings()
    prepare_test_database(settings.test_admin_database_url, settings.test_database_url)
    return settings


@pytest.mark.db
def test_runtime_role_is_not_superuser_or_bypassrls(pg_settings: Settings) -> None:
    admin_engine = create_db_engine(pg_settings.test_admin_database_url)
    try:
        with admin_engine.connect() as conn:
            row = conn.execute(
                text(
                    "SELECT rolsuper, rolbypassrls, rolcreatedb, rolcreaterole "
                    "FROM pg_roles WHERE rolname = 'parchi_app'"
                )
            ).one()
            assert tuple(row) == (False, False, False, False)
    finally:
        admin_engine.dispose()


@pytest.mark.db
def test_rls_isolates_tenant_rows_between_organizations(pg_settings: Settings) -> None:
    truncate_all_tables(pg_settings.test_admin_database_url)
    admin_engine = create_db_engine(pg_settings.test_admin_database_url)
    app_engine = create_db_engine(pg_settings.test_database_url)
    try:
        with admin_session(admin_engine) as session:
            seed_from_json_file(session, SEED_PATH)
            org_a = session.execute(
                text("SELECT id FROM organizations WHERE name = 'Parchi Demo Kitchens'")
            ).scalar_one()
            org_b = Organization(
                id=uuid.uuid4(),
                name="Other Restaurant Group",
                default_timezone="Asia/Kolkata",
                currency="INR",
                business_day_cutoff="03:00",
                restaurant_tax_profile="restaurant_5_no_itc",
            )
            session.add(org_b)
            session.flush()
            session.add(
                Outlet(
                    id=uuid.uuid4(),
                    organization_id=org_b.id,
                    name="Other Secret Outlet",
                    state_code="MH",
                    timezone="Asia/Kolkata",
                )
            )
            org_b_id = org_b.id

        with org_session(app_engine, str(org_a)) as session:
            names_a = (
                session.execute(text("SELECT name FROM outlets ORDER BY name")).scalars().all()
            )
            assert "Other Secret Outlet" not in names_a
            assert "Lakeview Kitchen" in names_a

        with org_session(app_engine, str(org_b_id)) as session:
            names_b = (
                session.execute(text("SELECT name FROM outlets ORDER BY name")).scalars().all()
            )
            assert names_b == ["Other Secret Outlet"]
    finally:
        admin_engine.dispose()
        app_engine.dispose()


@pytest.mark.db
def test_audit_events_are_append_only(pg_settings: Settings) -> None:
    truncate_all_tables(pg_settings.test_admin_database_url)
    admin_engine = create_db_engine(pg_settings.test_admin_database_url)
    app_engine = create_db_engine(pg_settings.test_database_url)
    try:
        with admin_session(admin_engine) as session:
            seed_from_json_file(session, SEED_PATH)
            org_id = session.execute(text("SELECT id FROM organizations LIMIT 1")).scalar_one()
            ev = AuditEvent(
                id=uuid.uuid4(),
                organization_id=org_id,
                entity_type="purchase_order",
                entity_id=uuid.uuid4(),
                entity_version=1,
                action="test_append_only",
            )
            session.add(ev)
            ev_id = ev.id

        with pytest.raises(DBAPIError), org_session(app_engine, str(org_id)) as session:
            session.execute(
                text("UPDATE audit_events SET action = 'tampered' WHERE id = :id"),
                {"id": ev_id},
            )
            session.flush()
        with pytest.raises(DBAPIError), org_session(app_engine, str(org_id)) as session:
            session.execute(text("DELETE FROM audit_events WHERE id = :id"), {"id": ev_id})
            session.flush()
    finally:
        admin_engine.dispose()
        app_engine.dispose()


@pytest.mark.db
def test_runtime_role_cannot_escalate_and_secdef_has_pinned_search_path(
    pg_settings: Settings,
) -> None:
    app_engine = create_db_engine(pg_settings.test_database_url)
    admin_engine = create_db_engine(pg_settings.test_admin_database_url)
    try:
        with pytest.raises(DBAPIError), app_engine.connect() as conn:
            conn.execute(text("SET ROLE postgres"))
        with admin_engine.connect() as conn:
            rows = conn.execute(
                text(
                    "SELECT p.proname, p.proconfig "
                    "FROM pg_proc p JOIN pg_namespace n ON n.oid = p.pronamespace "
                    "WHERE n.nspname = 'public' AND p.prosecdef = true"
                )
            ).all()
            assert rows, "expected SECURITY DEFINER actor resolver"
            for name, config in rows:
                assert config and any(str(c).startswith("search_path=") for c in config), (
                    f"SECURITY DEFINER function {name} missing pinned search_path"
                )
    finally:
        app_engine.dispose()
        admin_engine.dispose()
