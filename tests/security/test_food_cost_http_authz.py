"""HTTP-boundary authorization and strict-validation tests for Phase 1 endpoints."""

from __future__ import annotations

import uuid
from collections.abc import Iterator
from datetime import date
from decimal import Decimal
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from parchi.api.app import create_app
from parchi.config import PROJECT_ROOT, Settings
from parchi.db.base import admin_session, create_db_engine, org_session
from parchi.db.bootstrap import prepare_test_database, truncate_all_tables
from parchi.db.models import (
    Challan,
    Delivery,
    Organization,
    Outlet,
    PurchaseOrder,
    PurchaseOrderLine,
    Sku,
    SkuPack,
    Vendor,
)
from parchi.services.auth import resolve_actor
from parchi.services.challans import confirm_and_reconcile
from parchi.services.imports import seed_from_json_file
from parchi.tools.schemas import ReconcileLineInput

SECRET = "food-cost-http-secret"
SEED_PATH = PROJECT_ROOT / "examples" / "seed.json"


@pytest.fixture(scope="module")
def pg_settings() -> Settings:
    settings = Settings(telegram_webhook_secret=SECRET)
    prepare_test_database(settings.test_admin_database_url, settings.test_database_url)
    return settings


def _headers() -> dict[str, str]:
    return {"X-Internal-API-Key": SECRET}


def _create_po_and_challan(
    app: Any,
    org_id: uuid.UUID,
    *,
    sku_code: str,
    delivery_date: date,
    rate_paise: int = 4000,
) -> dict[str, Any]:
    with org_session(app, str(org_id)) as session:
        actor = resolve_actor(app, 1003, organization_id=org_id)
        outlet = session.execute(
            select(Outlet).where(Outlet.name == "Lakeview Kitchen")
        ).scalar_one()
        vendor = session.execute(
            select(Vendor).where(Vendor.vendor_name == "Fresh Farm Traders")
        ).scalar_one()
        sku = session.execute(select(Sku).where(Sku.sku_code == sku_code)).scalar_one()
        pack = session.execute(
            select(SkuPack).where(SkuPack.sku_id == sku.id, SkuPack.pack_label == "1 kg")
        ).scalar_one()
        po = PurchaseOrder(
            organization_id=org_id,
            outlet_id=outlet.id,
            vendor_id=vendor.id,
            po_number=f"PO-HTTP-{uuid.uuid4().hex[:12].upper()}",
            business_date=delivery_date,
            delivery_date=delivery_date,
            state="APPROVED",
            version=1,
            approved_version=1,
            approved_by=actor.user_id,
            gross_cash_paise=rate_paise,
            economic_cost_paise=rate_paise,
        )
        session.add(po)
        session.flush()
        line = PurchaseOrderLine(
            organization_id=org_id,
            purchase_order_id=po.id,
            sku_id=sku.id,
            pack_id=pack.id,
            requested_base_qty=Decimal(pack.base_quantity),
            ordered_pack_count=1,
            ordered_base_qty=Decimal(pack.base_quantity),
            unit_rate_paise=rate_paise,
            taxable_value_paise=rate_paise,
            gst_rate_bps=0,
            itc_status="ineligible",
            line_total_paise=rate_paise,
        )
        session.add(line)
        delivery = Delivery(
            organization_id=org_id,
            purchase_order_id=po.id,
            vendor_id=vendor.id,
            delivery_sequence=1,
            delivery_date=delivery_date,
            is_final_delivery=True,
            status="CHALLAN_UPLOADED",
        )
        session.add(delivery)
        session.flush()
        challan = Challan(
            organization_id=org_id,
            delivery_id=delivery.id,
            challan_reference=f"CH-{uuid.uuid4().hex[:10]}",
            invoice_reference=f"INV-{uuid.uuid4().hex[:10]}",
            document_storage_key=f"{org_id}/test/{uuid.uuid4().hex}",
            document_sha256=(uuid.uuid4().hex + uuid.uuid4().hex),
            extraction_status="EXTRACTED",
            uploaded_by=actor.user_id,
        )
        session.add(challan)
        session.flush()
        ids = {"po_id": po.id, "po_line_id": line.id, "pack_id": pack.id, "challan_id": challan.id}
    with org_session(app, str(org_id)) as session:
        actor = resolve_actor(app, 1003, organization_id=org_id)
        confirm_and_reconcile(
            session,
            actor=actor,
            challan_id=ids["challan_id"],
            lines=[
                ReconcileLineInput(
                    po_line_id=str(ids["po_line_id"]),
                    received_pack_id=str(ids["pack_id"]),
                    pack_count=1.0,
                    loose_base_qty=0.0,
                    invoice_unit_rate_paise=rate_paise,
                    evidence_confidence=0.99,
                    human_confirmed=True,
                )
            ],
        )
    return ids


@pytest.fixture()
def env(pg_settings: Settings) -> Iterator[dict[str, Any]]:
    truncate_all_tables(pg_settings.test_admin_database_url)
    adm = create_db_engine(pg_settings.test_admin_database_url)
    app_engine = create_db_engine(pg_settings.test_database_url)
    try:
        with admin_session(adm) as session:
            seed_from_json_file(session, SEED_PATH)
            org_id = session.execute(select(Organization)).scalar_one().id
            outlet_id = session.execute(
                select(Outlet.id).where(Outlet.name == "Lakeview Kitchen")
            ).scalar_one()
            other_org = Organization(
                id=uuid.uuid4(),
                name="Foreign HTTP Org",
                default_timezone="Asia/Kolkata",
                currency="INR",
                business_day_cutoff="03:00",
                restaurant_tax_profile="restaurant_5_no_itc",
            )
            session.add(other_org)
            session.flush()
            other_outlet = Outlet(
                id=uuid.uuid4(),
                organization_id=other_org.id,
                name="Foreign HTTP Outlet",
                state_code="MH",
                timezone="Asia/Kolkata",
            )
            session.add(other_outlet)
            session.flush()
            vendor_id = session.execute(
                select(Vendor.id).where(Vendor.vendor_name == "Fresh Farm Traders")
            ).scalar_one()
            foreign_po = PurchaseOrder(
                organization_id=other_org.id,
                outlet_id=other_outlet.id,
                vendor_id=vendor_id,
                po_number="FOREIGN-HTTP-001",
                business_date=date(2026, 12, 27),
                delivery_date=date(2026, 12, 27),
                state="APPROVED",
                version=1,
            )
            session.add(foreign_po)
            session.flush()
            foreign_po_id = foreign_po.id
            foreign_outlet_id = other_outlet.id
            other_org_id = other_org.id
        # Build normal history (3 observations) + one spike anomaly.
        for day in (10, 11, 12):
            _create_po_and_challan(
                app_engine, org_id, sku_code="ONION", delivery_date=date(2026, 12, day)
            )
        _create_po_and_challan(
            app_engine, org_id, sku_code="POTATO", delivery_date=date(2026, 12, 13)
        )
        # Potato history has 1 observation at 4000; add two more + spike.
        for day in (14, 15):
            _create_po_and_challan(
                app_engine, org_id, sku_code="POTATO", delivery_date=date(2026, 12, day)
            )
        ids = _create_po_and_challan(
            app_engine,
            org_id,
            sku_code="POTATO",
            delivery_date=date(2026, 12, 16),
            rate_paise=6000,
        )
        app = create_app(settings=pg_settings, engine=app_engine)
        yield {
            "client": TestClient(app),
            "adm": adm,
            "org_id": org_id,
            "outlet_id": outlet_id,
            "foreign_po_id": foreign_po_id,
            "foreign_outlet_id": foreign_outlet_id,
            "other_org_id": other_org_id,
            "po_id": ids["po_id"],
        }
    finally:
        adm.dispose()
        app_engine.dispose()


@pytest.mark.security
def test_settlement_endpoint_auth_validation_and_roles(env: dict[str, Any]) -> None:
    client: TestClient = env["client"]
    body = {
        "telegram_user_id": 1001,
        "purchase_order_id": str(env["po_id"]),
        "settlement_channel": "upi",
        "payment_status": "paid",
        "note": "UPI transfer",
    }
    assert client.post("/api/v1/purchases/settlement", json=body).status_code == 401
    assert (
        client.post(
            "/api/v1/purchases/settlement",
            json=body,
            headers={"X-Internal-API-Key": "wrong"},
        ).status_code
        == 401
    )
    # Unknown user rejected.
    assert (
        client.post(
            "/api/v1/purchases/settlement",
            json={**body, "telegram_user_id": 999999},
            headers=_headers(),
        ).status_code
        == 403
    )
    # Head chef and store helper lack classify_purchase_settlement.
    for denied in (1002, 1003):
        assert (
            client.post(
                "/api/v1/purchases/settlement",
                json={**body, "telegram_user_id": denied},
                headers=_headers(),
            ).status_code
            == 403
        )
    # Strict extra field rejection.
    assert (
        client.post(
            "/api/v1/purchases/settlement",
            json={**body, "unexpected_field": True},
            headers=_headers(),
        ).status_code
        == 422
    )
    # Must provide at least one classification field.
    assert (
        client.post(
            "/api/v1/purchases/settlement",
            json={
                "telegram_user_id": 1001,
                "purchase_order_id": str(env["po_id"]),
            },
            headers=_headers(),
        ).status_code
        == 422
    )
    # Invalid enum rejected.
    assert (
        client.post(
            "/api/v1/purchases/settlement",
            json={**body, "settlement_channel": "aggregator_commission"},
            headers=_headers(),
        ).status_code
        == 422
    )
    # Cross-tenant purchase order cannot be classified.
    assert (
        client.post(
            "/api/v1/purchases/settlement",
            json={**body, "purchase_order_id": str(env["foreign_po_id"])},
            headers=_headers(),
        ).status_code
        == 403
    )
    # Accountant succeeds; response preserves independent payment status.
    ok = client.post(
        "/api/v1/purchases/settlement",
        json={**body, "telegram_user_id": 1004},
        headers=_headers(),
    )
    assert ok.status_code == 200
    payload = ok.json()
    assert payload["settlement_channel"] == "upi"
    assert payload["classification_source"] == "per_purchase_override"
    assert payload["payment_status"] == "paid"
    assert payload["override_note"] == "UPI transfer"


@pytest.mark.security
def test_anomaly_review_endpoint_auth_validation_and_roles(env: dict[str, Any]) -> None:
    client: TestClient = env["client"]
    body = {
        "telegram_user_id": 1004,
        "outlet_id": str(env["outlet_id"]),
        "note": "invoice verified",
    }
    assert client.post("/api/v1/anomalies/review", json=body).status_code == 401
    assert (
        client.post(
            "/api/v1/anomalies/review",
            json=body,
            headers={"X-Internal-API-Key": "bad"},
        ).status_code
        == 401
    )
    assert (
        client.post(
            "/api/v1/anomalies/review",
            json={**body, "telegram_user_id": 999999},
            headers=_headers(),
        ).status_code
        == 403
    )
    for denied in (1002, 1003):
        assert (
            client.post(
                "/api/v1/anomalies/review",
                json={**body, "telegram_user_id": denied},
                headers=_headers(),
            ).status_code
            == 403
        )
    # Strict extra field rejection.
    assert (
        client.post(
            "/api/v1/anomalies/review",
            json={**body, "review_status": "REVIEWED"},
            headers=_headers(),
        ).status_code
        == 422
    )
    # Empty note and malformed prefix rejected.
    assert (
        client.post(
            "/api/v1/anomalies/review",
            json={**body, "note": "   "},
            headers=_headers(),
        ).status_code
        == 422
    )
    assert (
        client.post(
            "/api/v1/anomalies/review",
            json={**body, "anomaly_id_prefix": "short"},
            headers=_headers(),
        ).status_code
        == 422
    )
    assert (
        client.post(
            "/api/v1/anomalies/review",
            json={**body, "anomaly_id_prefix": "zzzzzzzz"},
            headers=_headers(),
        ).status_code
        == 422
    )
    # Cross-tenant outlet rejected even for owner.
    assert (
        client.post(
            "/api/v1/anomalies/review",
            json={**body, "outlet_id": str(env["foreign_outlet_id"])},
            headers=_headers(),
        ).status_code
        == 403
    )
    # Owner reviews latest anomaly successfully.
    ok = client.post(
        "/api/v1/anomalies/review",
        json={**body, "telegram_user_id": 1001},
        headers=_headers(),
    )
    assert ok.status_code == 200
    payload = ok.json()
    assert payload["anomaly_status"] == "price_increase"
    assert payload["review_status"] == "REVIEWED"
    assert payload["review_note"] == "invoice verified"
    assert payload["baseline_version"].startswith("landed-cost-baseline-v1-")
    # No further unreviewed anomaly -> 404, never 500.
    again = client.post("/api/v1/anomalies/review", json=body, headers=_headers())
    assert again.status_code == 404
