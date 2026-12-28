"""Real PostgreSQL 16 integration tests executed under the parchi_app RLS role."""

from __future__ import annotations

from collections.abc import Iterator
from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest
from sqlalchemy import select

from parchi.bot.orchestrator import UpdateHints, process_update
from parchi.config import PROJECT_ROOT, Settings
from parchi.db.base import admin_session, create_db_engine, org_session
from parchi.db.bootstrap import prepare_test_database, truncate_all_tables
from parchi.db.models import (
    ChallanReconciliationLine,
    Organization,
    Outlet,
    PurchaseOrder,
)
from parchi.providers.factory import build_recorded_provider
from parchi.services import exports
from parchi.services.auth import resolve_actor
from parchi.services.imports import seed_from_json_file
from parchi.services.outbox import RecordingMessageSender
from parchi.storage.local import LocalDocumentStorage

SEED_PATH = PROJECT_ROOT / "examples" / "seed.json"
FIXTURES_PATH = PROJECT_ROOT / "mocks" / "recorded" / "fixtures.json"
PDF_BYTES = b"%PDF-1.4\n%integration test challan\n%%EOF\n"


@pytest.fixture(scope="module")
def pg_settings() -> Settings:
    settings = Settings()
    prepare_test_database(settings.test_admin_database_url, settings.test_database_url)
    return settings


@pytest.fixture()
def seeded_env(pg_settings: Settings, tmp_path: Path) -> Iterator[dict[str, object]]:
    truncate_all_tables(pg_settings.test_admin_database_url)
    admin_engine = create_db_engine(pg_settings.test_admin_database_url)
    app_engine = create_db_engine(pg_settings.test_database_url)
    try:
        with admin_session(admin_engine) as session:
            seed_from_json_file(session, SEED_PATH)
            org = session.execute(select(Organization)).scalar_one()
            outlet = session.execute(
                select(Outlet).where(Outlet.name == "Lakeview Kitchen")
            ).scalar_one()
            org_id = org.id
            outlet_id = outlet.id
        yield {
            "settings": pg_settings,
            "admin_engine": admin_engine,
            "app_engine": app_engine,
            "org_id": org_id,
            "outlet_id": outlet_id,
            "providers": build_recorded_provider(FIXTURES_PATH),
            "storage": LocalDocumentStorage(tmp_path / "media"),
            "tmp_path": tmp_path,
        }
    finally:
        admin_engine.dispose()
        app_engine.dispose()


def _msg(update_id: int, user_id: int, text: str) -> dict[str, object]:
    return {
        "update_id": update_id,
        "message": {
            "message_id": update_id,
            "from": {"id": user_id, "first_name": "Test"},
            "chat": {"id": -1001000000001, "type": "supergroup"},
            "message_thread_id": 10,
            "text": text,
        },
    }


def _cb(update_id: int, user_id: int, data: str) -> dict[str, object]:
    return {
        "update_id": update_id,
        "callback_query": {
            "id": f"cb-{update_id}",
            "from": {"id": user_id, "first_name": "Test"},
            "data": data,
            "message": {
                "message_id": update_id,
                "chat": {"id": -1001000000001, "type": "supergroup"},
                "message_thread_id": 10,
            },
        },
    }


def _upload(update_id: int, user_id: int) -> dict[str, object]:
    return {
        "update_id": update_id,
        "message": {
            "message_id": update_id,
            "from": {"id": user_id, "first_name": "Store"},
            "chat": {"id": -1001000000001, "type": "supergroup"},
            "message_thread_id": 10,
            "document": {
                "file_id": "doc_1",
                "file_name": "challan.pdf",
                "mime_type": "application/pdf",
            },
        },
    }


def _button(sender: RecordingMessageSender, text: str) -> str:
    for msg in reversed(sender.messages):
        for row in (msg.get("reply_markup") or {}).get("inline_keyboard", []):
            for btn in row:
                if btn.get("text") == text and btn.get("callback_data"):
                    return str(btn["callback_data"])
    raise AssertionError(f"Button {text!r} not found")


@pytest.mark.integration
def test_end_to_end_procurement_reconciliation_and_exports(seeded_env: dict[str, object]) -> None:
    app_engine = seeded_env["app_engine"]
    org_id = seeded_env["org_id"]
    outlet_id = seeded_env["outlet_id"]
    providers = seeded_env["providers"]
    storage = seeded_env["storage"]
    settings = seeded_env["settings"]
    tmp_path = seeded_env["tmp_path"]
    assert isinstance(tmp_path, Path)
    sender = RecordingMessageSender()
    hints = UpdateHints(
        text_fixture_key="c01_veg_indent",
        delivery_date=date(2026, 12, 27),
        itc_eligible=False,
    )

    r1 = process_update(
        app_engine,
        _msg(1, 1002, "25 kg piyaj, 10 kg alu, 4 bundle dhaniya"),
        providers=providers,  # type: ignore[arg-type]
        sender=sender,
        storage=storage,  # type: ignore[arg-type]
        settings=settings,  # type: ignore[arg-type]
        hints=hints,
        organization_id=org_id,  # type: ignore[arg-type]
    )
    assert r1.status == "processed"

    # Duplicate webhook delivery must be a no-op.
    r1_dup = process_update(
        app_engine,
        _msg(1, 1002, "25 kg piyaj, 10 kg alu, 4 bundle dhaniya"),
        providers=providers,  # type: ignore[arg-type]
        sender=sender,
        storage=storage,  # type: ignore[arg-type]
        settings=settings,  # type: ignore[arg-type]
        hints=hints,
        organization_id=org_id,  # type: ignore[arg-type]
    )
    assert r1_dup.duplicate is True

    # Owner approves PO.
    approve_data = _button(sender, "Approve")
    r2 = process_update(
        app_engine,
        _cb(2, 1001, approve_data),
        providers=providers,  # type: ignore[arg-type]
        sender=sender,
        storage=storage,  # type: ignore[arg-type]
        settings=settings,  # type: ignore[arg-type]
        hints=hints,
        organization_id=org_id,  # type: ignore[arg-type]
    )
    assert r2.status == "processed"

    # Replay of approval callback must not duplicate side effects.
    r2_replay = process_update(
        app_engine,
        _cb(3, 1001, approve_data),
        providers=providers,  # type: ignore[arg-type]
        sender=sender,
        storage=storage,  # type: ignore[arg-type]
        settings=settings,  # type: ignore[arg-type]
        hints=hints,
        organization_id=org_id,  # type: ignore[arg-type]
    )
    assert r2_replay.status == "processed"
    assert "already approved" in sender.messages[-1]["text"].lower()

    # Upload challan missing Coriander -> must stay NEEDS_CONFIRMATION (EC-9).
    process_update(
        app_engine,
        _upload(4, 1003),
        providers=providers,  # type: ignore[arg-type]
        sender=sender,
        storage=storage,  # type: ignore[arg-type]
        settings=settings,  # type: ignore[arg-type]
        media_loader=lambda _e: PDF_BYTES,
        hints=UpdateHints(
            ocr_fixture_key="e08_missing_item_ocr",
            delivery_date=date(2026, 12, 27),
            is_final_delivery=True,
            challan_reference="CH-INT-1",
        ),
        organization_id=org_id,  # type: ignore[arg-type]
    )
    confirm_data = _button(sender, "Confirm Extraction")
    process_update(
        app_engine,
        _cb(5, 1003, confirm_data),
        providers=providers,  # type: ignore[arg-type]
        sender=sender,
        storage=storage,  # type: ignore[arg-type]
        settings=settings,  # type: ignore[arg-type]
        organization_id=org_id,  # type: ignore[arg-type]
    )
    with org_session(app_engine, str(org_id)) as session:
        lines = session.execute(select(ChallanReconciliationLine)).scalars().all()
        onion_lines = [ln for ln in lines if ln.ordered_base_qty == Decimal("25000")]
        assert onion_lines and onion_lines[0].cumulative_received_qty == Decimal("25000")
        unconfirmed = [ln for ln in lines if not ln.human_confirmed]
        assert len(unconfirmed) == 1

    # Explicit /correct confirms Coriander = 0 bundle -> DISCREPANCY + credit-note button.
    process_update(
        app_engine,
        _msg(6, 1003, "/correct coriander 0 bundle"),
        providers=providers,  # type: ignore[arg-type]
        sender=sender,
        storage=storage,  # type: ignore[arg-type]
        settings=settings,  # type: ignore[arg-type]
        organization_id=org_id,  # type: ignore[arg-type]
    )
    assert any("DISCREPANCY" in str(m.get("text", "")) for m in sender.messages[-2:])

    # Monthly export pack succeeds for accountant and creates 5 export jobs.
    accountant = resolve_actor(app_engine, 1004, organization_id=org_id)  # type: ignore[arg-type]
    with org_session(app_engine, str(org_id)) as session:
        jobs = exports.export_monthly_pack(
            session,
            actor=accountant,
            outlet_id=outlet_id,  # type: ignore[arg-type]
            period_start=date(2026, 12, 1),
            period_end=date(2026, 12, 31),
            output_dir=tmp_path / "exports",
        )
        assert len(jobs) == 5
        assert {job.export_type for job in jobs} == {
            "pos_purchase_import",
            "accounting_purchase",
            "challan_variance",
            "sku_landed_cost_drift",
            "audit_events",
        }
        drift = next(job for job in jobs if job.export_type == "sku_landed_cost_drift")
        drift_path = tmp_path / "exports" / "sku_landed_cost_drift_2026_12.csv"
        assert Path(str(drift.storage_key)) == drift_path
        assert drift_path.exists()
        assert drift.payload_meta["schema_version"] == exports.DRIFT_SCHEMA_VERSION
        po_count = len(session.execute(select(PurchaseOrder)).scalars().all())
        assert po_count == 1
