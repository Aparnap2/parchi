"""HTTP-boundary authorization tests across all five internal tool endpoints."""

from __future__ import annotations

import uuid
from collections.abc import Iterator

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select, text

from parchi.api.app import create_app
from parchi.config import PROJECT_ROOT, Settings
from parchi.db.base import admin_session, create_db_engine
from parchi.db.bootstrap import prepare_test_database, truncate_all_tables
from parchi.db.models import Organization, Outlet, Sku
from parchi.services.imports import seed_from_json_file

SECRET = "http-authz-test-secret"
SEED_PATH = PROJECT_ROOT / "examples" / "seed.json"


@pytest.fixture(scope="module")
def pg_settings() -> Settings:
    settings = Settings(telegram_webhook_secret=SECRET)
    prepare_test_database(settings.test_admin_database_url, settings.test_database_url)
    return settings


@pytest.fixture()
def authz_env(pg_settings: Settings) -> Iterator[dict[str, object]]:
    truncate_all_tables(pg_settings.test_admin_database_url)
    adm = create_db_engine(pg_settings.test_admin_database_url)
    app_engine = create_db_engine(pg_settings.test_database_url)
    try:
        with admin_session(adm) as session:
            seed_from_json_file(session, SEED_PATH)
            outlet_id = session.execute(
                select(Outlet.id).where(Outlet.name == "Lakeview Kitchen")
            ).scalar_one()
            sku_id = session.execute(select(Sku.id).where(Sku.sku_code == "ONION")).scalar_one()
            other_org = Organization(
                id=uuid.uuid4(),
                name="Foreign Org",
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
                name="Foreign Outlet",
                state_code="MH",
                timezone="Asia/Kolkata",
            )
            session.add(other_outlet)
            foreign_outlet_id = other_outlet.id
        app = create_app(settings=pg_settings, engine=app_engine)
        yield {
            "client": TestClient(app),
            "adm": adm,
            "outlet_id": str(outlet_id),
            "foreign_outlet_id": str(foreign_outlet_id),
            "sku_id": str(sku_id),
        }
    finally:
        adm.dispose()
        app_engine.dispose()


def _headers() -> dict[str, str]:
    return {"X-Internal-API-Key": SECRET}


@pytest.mark.security
def test_all_five_tool_endpoints_reject_missing_auth(authz_env: dict[str, object]) -> None:
    client: TestClient = authz_env["client"]  # type: ignore[assignment]
    outlet_id = str(authz_env["outlet_id"])
    sku_id = str(authz_env["sku_id"])
    cases = [
        (
            "/api/v1/tools/resolve_sku_alias",
            {"telegram_user_id": 1001, "payload": {"query_text": "onion", "language": "en"}},
        ),
        (
            "/api/v1/tools/get_vendor_offers",
            {
                "telegram_user_id": 1001,
                "payload": {
                    "outlet_id": outlet_id,
                    "delivery_date": "2026-12-27",
                    "items": [{"sku_id": sku_id, "requested_base_qty": 1000, "base_unit": "g"}],
                },
            },
        ),
        (
            "/api/v1/tools/simulate_dish_margin",
            {
                "telegram_user_id": 1001,
                "ingredient_costs_paise_per_base_unit": {sku_id: 4},
                "payload": {
                    "dish_name": "Onion Salad",
                    "menu_price_paise": 10000,
                    "menu_price_includes_tax": False,
                    "ingredients": [{"sku_id": sku_id, "quantity_per_portion": 100, "unit": "g"}],
                },
            },
        ),
        (
            "/api/v1/tools/reconcile_challan",
            {
                "telegram_user_id": 1001,
                "payload": {
                    "purchase_order_id": str(uuid.uuid4()),
                    "delivery_id": str(uuid.uuid4()),
                    "challan_reference": "CH-1",
                    "delivery_is_final": True,
                    "lines": [],
                },
            },
        ),
        (
            "/api/v1/tools/draft_vendor_message",
            {
                "telegram_user_id": 1001,
                "payload": {
                    "purpose": "purchase_order",
                    "entity_id": str(uuid.uuid4()),
                    "locale": "en",
                    "style": "concise",
                },
            },
        ),
    ]
    for path, body in cases:
        assert client.post(path, json=body).status_code == 401
        bad_id = {**body, "telegram_user_id": 999999}
        assert client.post(path, json=bad_id, headers=_headers()).status_code == 403


@pytest.mark.security
def test_tool_endpoints_enforce_role_and_tenant_boundaries(authz_env: dict[str, object]) -> None:
    client: TestClient = authz_env["client"]  # type: ignore[assignment]
    outlet_id = str(authz_env["outlet_id"])
    foreign_outlet_id = str(authz_env["foreign_outlet_id"])
    sku_id = str(authz_env["sku_id"])

    # Store helper (1003) lacks submit_indent and view_offers.
    assert (
        client.post(
            "/api/v1/tools/resolve_sku_alias",
            json={
                "telegram_user_id": 1003,
                "payload": {"query_text": "onion", "language": "en"},
            },
            headers=_headers(),
        ).status_code
        == 403
    )
    assert (
        client.post(
            "/api/v1/tools/get_vendor_offers",
            json={
                "telegram_user_id": 1003,
                "payload": {
                    "outlet_id": outlet_id,
                    "delivery_date": "2026-12-27",
                    "items": [{"sku_id": sku_id, "requested_base_qty": 1000, "base_unit": "g"}],
                },
            },
            headers=_headers(),
        ).status_code
        == 403
    )

    # Owner (1001) cannot query a foreign organization's outlet.
    assert (
        client.post(
            "/api/v1/tools/get_vendor_offers",
            json={
                "telegram_user_id": 1001,
                "payload": {
                    "outlet_id": foreign_outlet_id,
                    "delivery_date": "2026-12-27",
                    "items": [{"sku_id": sku_id, "requested_base_qty": 1000, "base_unit": "g"}],
                },
            },
            headers=_headers(),
        ).status_code
        == 404
    )

    # Valid owner succeeds.
    ok_resp = client.post(
        "/api/v1/tools/simulate_dish_margin",
        json={
            "telegram_user_id": 1001,
            "ingredient_costs_paise_per_base_unit": {sku_id: 4},
            "payload": {
                "dish_name": "Onion Salad",
                "menu_price_paise": 10000,
                "menu_price_includes_tax": False,
                "ingredients": [{"sku_id": sku_id, "quantity_per_portion": 100, "unit": "g"}],
            },
        },
        headers=_headers(),
    )
    assert ok_resp.status_code == 200
    assert ok_resp.json()["ingredient_cost_paise"] == 400

    # Revoked membership immediately returns 403.
    adm = authz_env["adm"]
    with admin_session(adm) as session:  # type: ignore[arg-type]
        session.execute(
            text(
                "UPDATE organization_memberships SET is_active = false "
                "WHERE user_id = (SELECT id FROM users WHERE telegram_user_id = 1001)"
            )
        )
    revoked = client.post(
        "/api/v1/tools/resolve_sku_alias",
        json={"telegram_user_id": 1001, "payload": {"query_text": "onion", "language": "en"}},
        headers=_headers(),
    )
    assert revoked.status_code == 403
