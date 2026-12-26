"""Regression test for issue #1: /status must not leak another outlet's reconciliations."""

from __future__ import annotations

import uuid
from datetime import UTC, date, datetime
from pathlib import Path

import pytest
from sqlalchemy import select

from parchi.bot.orchestrator import process_update
from parchi.config import PROJECT_ROOT, Settings
from parchi.db.base import admin_session, create_db_engine
from parchi.db.bootstrap import prepare_test_database, truncate_all_tables
from parchi.db.models import (
    ChallanReconciliation,
    Delivery,
    Organization,
    Outlet,
    PurchaseOrder,
    Vendor,
)
from parchi.providers.factory import build_recorded_provider
from parchi.services.imports import seed_from_json_file
from parchi.services.outbox import RecordingMessageSender
from parchi.storage.local import LocalDocumentStorage

SEED_PATH: Path = PROJECT_ROOT / "examples" / "seed.json"
FIXTURES_PATH: Path = PROJECT_ROOT / "mocks" / "recorded" / "fixtures.json"


@pytest.mark.integration
def test_status_scopes_reconciliations_to_current_outlet(tmp_path: Path) -> None:
    cfg = Settings()
    prepare_test_database(cfg.test_admin_database_url, cfg.test_database_url)
    truncate_all_tables(cfg.test_admin_database_url)
    adm = create_db_engine(cfg.test_admin_database_url)
    app = create_db_engine(cfg.test_database_url)
    try:
        with admin_session(adm) as session:
            seed_from_json_file(session, SEED_PATH)
            org_id = session.execute(select(Organization.id)).scalar_one()
            outlet_b = session.execute(
                select(Outlet).where(Outlet.name == "Indiranagar Cloud Kitchen")
            ).scalar_one()
            vendor = session.execute(select(Vendor)).scalars().first()
            assert vendor is not None
            po_b = PurchaseOrder(
                id=uuid.uuid4(),
                organization_id=org_id,
                outlet_id=outlet_b.id,
                vendor_id=vendor.id,
                po_number="IK-20261227-001",
                business_date=date(2026, 12, 26),
                delivery_date=date(2026, 12, 27),
                state="RECONCILED",
                version=1,
            )
            session.add(po_b)
            session.flush()
            del_b = Delivery(
                id=uuid.uuid4(),
                organization_id=org_id,
                purchase_order_id=po_b.id,
                vendor_id=vendor.id,
                delivery_sequence=1,
                delivery_date=date(2026, 12, 27),
                is_final_delivery=True,
                status="DISCREPANCY",
            )
            session.add(del_b)
            session.flush()
            session.add(
                ChallanReconciliation(
                    id=uuid.uuid4(),
                    organization_id=org_id,
                    purchase_order_id=po_b.id,
                    delivery_id=del_b.id,
                    version=1,
                    state="DISCREPANCY",
                    owner_review_status="PENDING",
                    confirmed_at=datetime.now(UTC),
                )
            )

        sender = RecordingMessageSender()
        # Query /status in Lakeview Kitchen topic (thread_id=10, Outlet A).
        process_update(
            app,
            {
                "update_id": 100,
                "message": {
                    "message_id": 100,
                    "from": {"id": 1001, "first_name": "Owner"},
                    "chat": {"id": -1001000000001, "type": "supergroup"},
                    "message_thread_id": 10,
                    "text": "/status",
                },
            },
            providers=build_recorded_provider(FIXTURES_PATH),
            sender=sender,
            storage=LocalDocumentStorage(tmp_path / "media"),
            settings=cfg,
            organization_id=org_id,
        )
        assert sender.messages
        body = sender.messages[-1]["text"]
        assert "Lakeview Kitchen" in body
        assert "DISCREPANCY" not in body
        assert "Reconciliation" not in body
    finally:
        adm.dispose()
        app.dispose()
