"""Real PostgreSQL 16 integration tests for issue #4: parchi durable worker."""

from __future__ import annotations

import uuid
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

import pytest
from sqlalchemy import select

from parchi.config import PROJECT_ROOT, Settings
from parchi.db.base import admin_session, create_db_engine, org_session
from parchi.db.bootstrap import prepare_test_database, truncate_all_tables
from parchi.db.models import AuditEvent, Organization, OutboxMessage, Outlet, PurchaseOrder, Vendor
from parchi.services.audit import enqueue_outbox
from parchi.services.imports import seed_from_json_file
from parchi.services.outbox import RecordingMessageSender
from parchi.services.worker import run_worker_tick

SEED_PATH: Path = PROJECT_ROOT / "examples" / "seed.json"


@pytest.mark.integration
def test_worker_drains_outbox_and_expires_stale_pending_po() -> None:
    cfg = Settings()
    prepare_test_database(cfg.test_admin_database_url, cfg.test_database_url)
    truncate_all_tables(cfg.test_admin_database_url)
    adm = create_db_engine(cfg.test_admin_database_url)
    app = create_db_engine(cfg.test_database_url)
    try:
        with admin_session(adm) as session:
            seed_from_json_file(session, SEED_PATH)
            org_id = session.execute(select(Organization.id)).scalar_one()
            outlet = session.execute(
                select(Outlet).where(Outlet.name == "Lakeview Kitchen")
            ).scalar_one()
            vendor = session.execute(select(Vendor)).scalars().first()
            assert vendor is not None
            po = PurchaseOrder(
                id=uuid.uuid4(),
                organization_id=org_id,
                outlet_id=outlet.id,
                vendor_id=vendor.id,
                po_number="LK-STALE-001",
                business_date=date(2026, 12, 24),
                delivery_date=date(2026, 12, 25),
                state="PENDING_OWNER_APPROVAL",
                version=1,
                created_at=datetime.now(UTC) - timedelta(hours=48),
            )
            session.add(po)
            po_id = po.id

        with org_session(app, str(org_id)) as session:
            enqueue_outbox(
                session,
                organization_id=org_id,
                idempotency_key="worker:test:1",
                telegram_chat_id=-1001000000001,
                message_thread_id=10,
                payload={"text": "pending notification"},
            )

        sender = RecordingMessageSender()
        stats = run_worker_tick(
            app,
            organization_ids=[org_id],
            sender=sender,
            settings=cfg,
            stale_after_seconds=3600,
        )
        assert stats.outbox_sent == 1
        assert stats.expired_pos == 1
        assert len(sender.messages) == 1

        with org_session(app, str(org_id)) as session:
            refreshed = session.get(PurchaseOrder, po_id)
            assert refreshed is not None and refreshed.state == "EXPIRED"
            msg = session.execute(
                select(OutboxMessage).where(OutboxMessage.idempotency_key == "worker:test:1")
            ).scalar_one()
            assert msg.delivery_status == "SENT"
            events = (
                session.execute(
                    select(AuditEvent).where(
                        AuditEvent.entity_id == po_id,
                        AuditEvent.action == "po_expired_by_worker",
                    )
                )
                .scalars()
                .all()
            )
            assert len(events) == 1
    finally:
        adm.dispose()
        app.dispose()
