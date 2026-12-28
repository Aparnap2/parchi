"""Real PostgreSQL 16 RLS isolation and least-privilege role tests."""

from __future__ import annotations

import uuid
from datetime import date
from pathlib import Path

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError

from parchi.config import PROJECT_ROOT, Settings
from parchi.db.base import admin_session, create_db_engine, org_session
from parchi.db.bootstrap import prepare_test_database, truncate_all_tables
from parchi.db.models import (
    AuditEvent,
    Organization,
    Outlet,
    PurchaseOrder,
    PurchaseSettlement,
)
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


@pytest.mark.db
def test_phase1_tables_have_forced_rls_and_tenant_isolation(pg_settings: Settings) -> None:
    truncate_all_tables(pg_settings.test_admin_database_url)
    admin_engine = create_db_engine(pg_settings.test_admin_database_url)
    app_engine = create_db_engine(pg_settings.test_database_url)
    try:
        with admin_session(admin_engine) as session:
            seed_from_json_file(session, SEED_PATH)
            org_a = session.execute(text("SELECT id FROM organizations LIMIT 1")).scalar_one()
            org_b = Organization(
                id=uuid.uuid4(),
                name="Phase1 RLS Other Org",
                default_timezone="Asia/Kolkata",
                currency="INR",
                business_day_cutoff="03:00",
                restaurant_tax_profile="restaurant_5_no_itc",
            )
            session.add(org_b)
            session.flush()
            outlet_a = session.execute(
                text("SELECT id FROM outlets WHERE organization_id = :org LIMIT 1"),
                {"org": org_a},
            ).scalar_one()
            vendor_a = session.execute(
                text("SELECT id FROM vendors WHERE organization_id = :org LIMIT 1"),
                {"org": org_a},
            ).scalar_one()
            po = PurchaseOrder(
                organization_id=org_a,
                outlet_id=outlet_a,
                vendor_id=vendor_a,
                po_number="RLS-PHASE1-001",
                business_date=date(2026, 12, 27),
                delivery_date=date(2026, 12, 27),
                state="APPROVED",
                version=1,
            )
            session.add(po)
            session.flush()
            settlement = PurchaseSettlement(
                organization_id=org_a,
                purchase_order_id=po.id,
                settlement_channel="cash",
                classification_source="vendor_default",
                payment_status="unknown",
            )
            session.add(settlement)
            session.flush()
            po_id = po.id
            org_a_id = org_a
            org_b_id = org_b.id

        with app_engine.connect() as conn:
            rows = conn.execute(
                text(
                    "SELECT c.relname, c.relrowsecurity, c.relforcerowsecurity "
                    "FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace "
                    "WHERE n.nspname = 'public' AND c.relname = ANY(:tables)"
                ),
                {
                    "tables": [
                        "purchase_settlements",
                        "landed_cost_observations",
                        "landed_cost_anomaly_evidence",
                    ]
                },
            ).all()
            assert len(rows) == 3
            assert all(bool(rowsecurity) and bool(force) for _, rowsecurity, force in rows)

        with org_session(app_engine, str(org_a_id)) as session:
            assert len(session.execute(text("SELECT id FROM purchase_settlements")).all()) == 1
        with org_session(app_engine, str(org_b_id)) as session:
            assert session.execute(text("SELECT id FROM purchase_settlements")).all() == []
        # Inserting a row tagged with another tenant must fail RLS WITH CHECK.
        with pytest.raises(DBAPIError), org_session(app_engine, str(org_b_id)) as session:
            session.add(
                PurchaseSettlement(
                    organization_id=org_a_id,
                    purchase_order_id=po_id,
                    settlement_channel="cash",
                    classification_source="vendor_default",
                    payment_status="unknown",
                )
            )
            session.flush()
    finally:
        admin_engine.dispose()
        app_engine.dispose()
