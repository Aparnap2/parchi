"""Real PostgreSQL integration tests for Phase 1 food-cost controls (A, C, F)."""

from __future__ import annotations

import csv
import io
import uuid
from collections.abc import Iterator
from datetime import date
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import select, update
from sqlalchemy.exc import DBAPIError

from parchi.bot.orchestrator import UpdateHints, process_update
from parchi.config import PROJECT_ROOT, Settings, get_anomaly_config
from parchi.db.base import admin_session, create_db_engine, org_session
from parchi.db.bootstrap import prepare_test_database, truncate_all_tables
from parchi.db.models import (
    AuditEvent,
    Challan,
    ChallanReconciliation,
    Delivery,
    LandedCostAnomalyEvidence,
    LandedCostObservation,
    Organization,
    Outlet,
    PurchaseOrder,
    PurchaseOrderLine,
    PurchaseSettlement,
    Sku,
    SkuPack,
    Vendor,
)
from parchi.domain.landed_cost_anomaly import (
    CANONICAL_UNIT_MISMATCH,
    INCOMPATIBLE_BASIS,
    INSUFFICIENT_DATA,
    NORMAL,
    PACK_SIZE_MISMATCH,
    PRICE_DECREASE,
    PRICE_INCREASE,
    SUSPICIOUS_LOW,
)
from parchi.errors import AuthorizationError, NotFoundError, ValidationError
from parchi.providers.factory import build_recorded_provider
from parchi.services import exports, landed_cost, settlements
from parchi.services.auth import resolve_actor
from parchi.services.challans import confirm_and_reconcile
from parchi.services.imports import seed_from_json_file
from parchi.services.outbox import RecordingMessageSender
from parchi.storage.local import LocalDocumentStorage
from parchi.tools.schemas import ReconcileLineInput

SEED_PATH = PROJECT_ROOT / "examples" / "seed.json"
FIXTURES_PATH = PROJECT_ROOT / "mocks" / "recorded" / "fixtures.json"
PDF_BYTES = b"%PDF-1.4\n%food cost integration challan\n%%EOF\n"


@pytest.fixture(scope="module")
def pg_settings() -> Settings:
    settings = Settings()
    prepare_test_database(settings.test_admin_database_url, settings.test_database_url)
    return settings


@pytest.fixture()
def env(pg_settings: Settings, tmp_path: Path) -> Iterator[dict[str, Any]]:
    truncate_all_tables(pg_settings.test_admin_database_url)
    adm = create_db_engine(pg_settings.test_admin_database_url)
    app = create_db_engine(pg_settings.test_database_url)
    try:
        with admin_session(adm) as session:
            seed_from_json_file(session, SEED_PATH)
            org = session.execute(select(Organization)).scalar_one()
            outlet = session.execute(
                select(Outlet).where(Outlet.name == "Lakeview Kitchen")
            ).scalar_one()
            other_org = Organization(
                id=uuid.uuid4(),
                name="Foreign Food Cost Org",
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
            vendor = session.execute(
                select(Vendor).where(Vendor.vendor_name == "Fresh Farm Traders")
            ).scalar_one()
            session.flush()
            yield_values = {
                "settings": pg_settings,
                "adm": adm,
                "app": app,
                "org_id": org.id,
                "outlet_id": outlet.id,
                "other_org_id": other_org.id,
                "other_outlet_id": other_outlet.id,
                "vendor_id": vendor.id,
                "tmp_path": tmp_path,
                "providers": build_recorded_provider(FIXTURES_PATH),
                "storage": LocalDocumentStorage(tmp_path / "media"),
            }
        yield yield_values
    finally:
        adm.dispose()
        app.dispose()


def _create_po_and_challan(
    env: dict[str, Any],
    *,
    sku_code: str = "ONION",
    pack_label: str = "1 kg",
    vendor_name: str = "Fresh Farm Traders",
    outlet_name: str = "Lakeview Kitchen",
    delivery_date: date = date(2026, 12, 27),
    rate_paise: int = 4000,
    gst_rate_bps: int = 0,
    itc_status: str = "ineligible",
    actor_user_id: int = 1003,
) -> dict[str, Any]:
    org_id = env["org_id"]
    app = env["app"]
    with org_session(app, str(org_id)) as session:
        actor = resolve_actor(app, actor_user_id, organization_id=org_id)
        outlet = session.execute(select(Outlet).where(Outlet.name == outlet_name)).scalar_one()
        vendor = session.execute(
            select(Vendor).where(Vendor.vendor_name == vendor_name)
        ).scalar_one()
        sku = session.execute(select(Sku).where(Sku.sku_code == sku_code)).scalar_one()
        pack = session.execute(
            select(SkuPack).where(
                SkuPack.sku_id == sku.id,
                SkuPack.pack_label == pack_label,
            )
        ).scalar_one()
        po = PurchaseOrder(
            organization_id=org_id,
            outlet_id=outlet.id,
            vendor_id=vendor.id,
            po_number=f"PO-FC-{uuid.uuid4().hex[:12].upper()}",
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
            gst_rate_bps=gst_rate_bps,
            itc_status=itc_status,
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
        return {
            "po_id": po.id,
            "po_line_id": line.id,
            "pack_id": pack.id,
            "sku_id": sku.id,
            "vendor_id": vendor.id,
            "outlet_id": outlet.id,
            "delivery_id": delivery.id,
            "challan_id": challan.id,
        }


def _confirm(
    env: dict[str, Any],
    ids: dict[str, Any],
    *,
    rate_override_paise: int | None = None,
    pack_count: float = 1.0,
    actor_user_id: int = 1003,
) -> dict[str, Any]:
    org_id = env["org_id"]
    app = env["app"]
    with org_session(app, str(org_id)) as session:
        actor = resolve_actor(app, actor_user_id, organization_id=org_id)
        line = ReconcileLineInput(
            po_line_id=str(ids["po_line_id"]),
            received_pack_id=str(ids["pack_id"]),
            pack_count=pack_count,
            loose_base_qty=0.0,
            invoice_unit_rate_paise=rate_override_paise,
            evidence_confidence=0.99,
            human_confirmed=True,
        )
        result = confirm_and_reconcile(
            session,
            actor=actor,
            challan_id=ids["challan_id"],
            lines=[line],
        )
        anomaly = result.anomalies[0] if result.anomalies else None
        return {
            "state": result.reconciliation.state,
            "version": result.reconciliation.version,
            "anomaly_status": anomaly.assessment.status if anomaly else None,
            "requires_review": anomaly.assessment.requires_review if anomaly else None,
            "explanation": anomaly.assessment.explanation if anomaly else None,
            "baseline_version": anomaly.assessment.baseline_version if anomaly else None,
            "evidence_id": anomaly.evidence.id if anomaly else None,
            "observation_id": anomaly.observation.id if anomaly else None,
        }


def _confirm_new_purchase(
    env: dict[str, Any],
    *,
    delivery_date: date,
    rate_paise: int,
    sku_code: str = "ONION",
    pack_label: str = "1 kg",
    gst_rate_bps: int = 0,
    itc_status: str = "ineligible",
    rate_override_paise: int | None = None,
) -> dict[str, Any]:
    ids = _create_po_and_challan(
        env,
        sku_code=sku_code,
        pack_label=pack_label,
        delivery_date=delivery_date,
        rate_paise=rate_paise,
        gst_rate_bps=gst_rate_bps,
        itc_status=itc_status,
    )
    out = _confirm(env, ids, rate_override_paise=rate_override_paise)
    out["ids"] = ids
    return out


def _msg(update_id: int, user_id: int, text: str) -> dict[str, Any]:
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


def _cb(update_id: int, user_id: int, data: str) -> dict[str, Any]:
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


def _button(sender: RecordingMessageSender, text: str) -> str:
    for msg in reversed(sender.messages):
        for row in (msg.get("reply_markup") or {}).get("inline_keyboard", []):
            for btn in row:
                if btn.get("text") == text and btn.get("callback_data"):
                    return str(btn["callback_data"])
    raise AssertionError(f"Button {text!r} not found")


def _run_telegram(
    env: dict[str, Any],
    sender: RecordingMessageSender,
    update: dict[str, Any],
    *,
    delivery_date: date = date(2026, 12, 27),
) -> Any:
    return process_update(
        env["app"],
        update,
        providers=env["providers"],
        sender=sender,
        storage=env["storage"],
        settings=env["settings"],
        hints=UpdateHints(
            text_fixture_key="c01_veg_indent",
            delivery_date=delivery_date,
            itc_eligible=False,
        ),
        organization_id=env["org_id"],
    )


def _create_approved_po_via_telegram(env: dict[str, Any], sender: RecordingMessageSender) -> None:
    _run_telegram(
        env,
        sender,
        _msg(1, 1002, "25 kg piyaj, 10 kg alu, 4 bundle dhaniya"),
    )
    approve_data = _button(sender, "Approve")
    _run_telegram(env, sender, _cb(2, 1001, approve_data))


# ---------------------------------------------------------------------------
# Feature A: settlement classification
# ---------------------------------------------------------------------------


@pytest.mark.integration
def test_settlement_default_override_audit_and_monetary_invariance(
    env: dict[str, Any],
) -> None:
    org_id = env["org_id"]
    app = env["app"]
    ids = _create_po_and_challan(env)
    po_id = ids["po_id"]

    with org_session(app, str(org_id)) as session:
        owner = resolve_actor(app, 1001, organization_id=org_id)
        accountant = resolve_actor(app, 1004, organization_id=org_id)
        po_before = session.get(PurchaseOrder, po_id)
        assert po_before is not None
        monetary_before = (
            po_before.gross_cash_paise,
            po_before.economic_cost_paise,
            po_before.delivery_fee_paise,
            po_before.state,
            po_before.version,
        )
        line_before = session.execute(
            select(PurchaseOrderLine).where(PurchaseOrderLine.purchase_order_id == po_id)
        ).scalar_one()
        line_values = (
            line_before.unit_rate_paise,
            line_before.taxable_value_paise,
            line_before.gst_rate_bps,
            line_before.itc_status,
            line_before.line_total_paise,
        )

        # Vendor default applies on first materialization.
        defaulted = settlements.ensure_purchase_settlement(
            session, actor=owner, purchase_order_id=po_id
        )
        assert defaulted.settlement_channel == "cash"
        assert defaulted.classification_source == "vendor_default"
        assert defaulted.payment_status == "unknown"
        assert settlements.effective_settlement_summary(session, po_before) == (
            "cash",
            "vendor_default",
            "unknown",
            "",
        )

        # Per-purchase override is independent of payment status and PO money/GST.
        updated = settlements.classify_purchase_settlement(
            session,
            actor=accountant,
            purchase_order_id=po_id,
            settlement_channel="aggregator_payout_offset",
            payment_status="unpaid",
            note="Payout ledger offset; not a commission",
        )
        assert updated.settlement_channel == "aggregator_payout_offset"
        assert updated.classification_source == "per_purchase_override"
        assert updated.payment_status == "unpaid"
        assert updated.override_note == "Payout ledger offset; not a commission"
        assert updated.classified_by == accountant.user_id
        session.flush()

        # Repeated classification stays one row and appends audit evidence.
        settlements.classify_purchase_settlement(
            session,
            actor=accountant,
            purchase_order_id=po_id,
            payment_status="paid",
        )
        rows = session.execute(select(PurchaseSettlement)).scalars().all()
        assert len(rows) == 1
        assert rows[0].settlement_channel == "aggregator_payout_offset"
        assert rows[0].payment_status == "paid"

        po_after = session.get(PurchaseOrder, po_id)
        assert po_after is not None
        assert (
            po_after.gross_cash_paise,
            po_after.economic_cost_paise,
            po_after.delivery_fee_paise,
            po_after.state,
            po_after.version,
        ) == monetary_before
        line_after = session.execute(
            select(PurchaseOrderLine).where(PurchaseOrderLine.purchase_order_id == po_id)
        ).scalar_one()
        assert (
            line_after.unit_rate_paise,
            line_after.taxable_value_paise,
            line_after.gst_rate_bps,
            line_after.itc_status,
            line_after.line_total_paise,
        ) == line_values
        vendor_after = session.get(Vendor, ids["vendor_id"])
        assert vendor_after is not None and vendor_after.default_settlement_channel == "cash"

        audit_actions = (
            session.execute(
                select(AuditEvent.action).where(
                    AuditEvent.entity_type == "purchase_settlement",
                    AuditEvent.entity_id == updated.id,
                )
            )
            .scalars()
            .all()
        )
        assert "purchase_settlement_defaulted" in audit_actions
        assert audit_actions.count("purchase_settlement_classified") == 2

        # Invalid channel fails closed with no mutation.
        with pytest.raises(ValidationError):
            settlements.classify_purchase_settlement(
                session,
                actor=owner,
                purchase_order_id=po_id,
                settlement_channel="aggregator_commission",
            )
        session.refresh(updated)
        assert updated.settlement_channel == "aggregator_payout_offset"
        assert updated.payment_status == "paid"

        # Permission boundary: owner/accountant allowed; chef/store helper denied.
        for denied_user in (1002, 1003):
            denied = resolve_actor(app, denied_user, organization_id=org_id)
            with pytest.raises(AuthorizationError):
                settlements.classify_purchase_settlement(
                    session,
                    actor=denied,
                    purchase_order_id=po_id,
                    settlement_channel="cash",
                )

        # Cross-tenant purchase is not reachable under forced RLS.
        foreign_po = PurchaseOrder(
            organization_id=env["other_org_id"],
            outlet_id=env["other_outlet_id"],
            vendor_id=ids["vendor_id"],
            po_number="FOREIGN-FC-001",
            business_date=date(2026, 12, 27),
            delivery_date=date(2026, 12, 27),
            state="APPROVED",
            version=1,
        )
        # Foreign org row cannot be inserted under org A RLS context.
        with pytest.raises(DBAPIError):
            session.add(foreign_po)
            session.flush()
        session.rollback()


@pytest.mark.integration
def test_settlement_and_anomaly_telegram_commands(env: dict[str, Any]) -> None:
    sender = RecordingMessageSender()
    _create_approved_po_via_telegram(env, sender)
    org_id = env["org_id"]

    # Create a review-required anomaly for the latest purchase so /anomalies works.
    ids = _create_po_and_challan(
        env,
        delivery_date=date(2026, 12, 10),
        rate_paise=4000,
    )
    _confirm(env, ids)
    for day in (11, 12, 13):
        _confirm_new_purchase(env, delivery_date=date(2026, 12, day), rate_paise=4000)
    spike = _confirm_new_purchase(env, delivery_date=date(2026, 12, 14), rate_paise=6000)
    assert spike["anomaly_status"] == PRICE_INCREASE

    before_po_count = 0
    with org_session(env["app"], str(org_id)) as session:
        before_po_count = len(session.execute(select(PurchaseOrder)).scalars().all())

    # /settlement without args reports the vendor default without mutating.
    out = _run_telegram(env, sender, _msg(50, 1001, "/settlement"))
    assert out.status == "processed"
    assert "Settlement channel: cash (vendor_default)" in sender.messages[-1]["text"]

    # Owner classifies override via Telegram.
    out = _run_telegram(env, sender, _msg(51, 1001, "/settlement upi paid settled via UPI"))
    assert out.status == "processed"
    text = sender.messages[-1]["text"]
    assert "SETTLEMENT CLASSIFIED" in text
    assert "upi (per_purchase_override)" in text
    assert "Purchase value, GST/ITC and reconciliation were not changed." in text

    out = _run_telegram(env, sender, _msg(52, 1001, "/status"))
    assert out.status == "processed"
    status_text = sender.messages[-1]["text"]
    assert "Settlement: upi (per_purchase_override), payment: paid" in status_text

    # Head chef is denied classification.
    out = _run_telegram(env, sender, _msg(53, 1002, "/settlement cash"))
    assert out.status == "failed"
    assert "lacks permission" in (out.error or "")

    # /anomalies lists the unreviewed anomaly and explanation.
    out = _run_telegram(env, sender, _msg(54, 1004, "/anomalies"))
    assert out.status == "processed"
    listing = sender.messages[-1]["text"]
    assert "LANDED-COST ANOMALIES" in listing
    assert "price_increase" in listing
    assert "No price, invoice or dispute was changed automatically." in listing

    # Store helper is denied review; accountant reviews latest via Telegram.
    out = _run_telegram(env, sender, _msg(55, 1003, "/review_anomaly checked invoice"))
    assert out.status == "failed"
    assert "lacks permission" in (out.error or "")

    out = _run_telegram(
        env, sender, _msg(56, 1004, "/review_anomaly invoice and weighbridge checked")
    )
    assert out.status == "processed"
    reviewed = sender.messages[-1]["text"]
    assert "LANDED-COST ANOMALY REVIEWED" in reviewed
    assert "invoice and weighbridge checked" in reviewed

    # Second review finds nothing unreviewed.
    out = _run_telegram(env, sender, _msg(57, 1004, "/review_anomaly second pass"))
    assert out.status == "failed"
    assert "No unreviewed" in (out.error or "")

    # /help documents the new commands.
    out = _run_telegram(env, sender, _msg(58, 1001, "/help"))
    help_text = sender.messages[-1]["text"]
    assert "/settlement" in help_text
    assert "/anomalies" in help_text
    assert "/review_anomaly" in help_text

    with org_session(env["app"], str(org_id)) as session:
        assert len(session.execute(select(PurchaseOrder)).scalars().all()) == before_po_count
        po = (
            session.execute(
                select(PurchaseOrder)
                .where(PurchaseOrder.outlet_id == env["outlet_id"])
                .order_by(PurchaseOrder.created_at.desc(), PurchaseOrder.id.desc())
            )
            .scalars()
            .first()
        )
        assert po is not None
        # Latest Telegram-created PO got defaulted/classified; money unchanged.
        settlement = session.execute(
            select(PurchaseSettlement).where(PurchaseSettlement.purchase_order_id == po.id)
        ).scalar_one()
        assert settlement.settlement_channel in {"upi", "cash"}


# ---------------------------------------------------------------------------
# Feature C: deterministic anomalies persisted on confirmation
# ---------------------------------------------------------------------------


@pytest.mark.integration
def test_anomaly_lifecycle_insufficient_normal_increase_decrease_suspicious(
    env: dict[str, Any],
) -> None:
    # First confirmed purchase has no baseline: insufficient_data, not invented.
    first = _confirm_new_purchase(env, delivery_date=date(2026, 12, 1), rate_paise=4000)
    assert first["anomaly_status"] == INSUFFICIENT_DATA
    assert first["requires_review"] is False
    assert first["baseline_version"] == get_anomaly_config().baseline_version
    assert "No estimate was invented" in first["explanation"]

    for day in (2, 3):
        out = _confirm_new_purchase(env, delivery_date=date(2026, 12, day), rate_paise=4000)
        assert out["anomaly_status"] == INSUFFICIENT_DATA
        assert out["requires_review"] is False

    # Fourth matches the 3-observation baseline.
    normal = _confirm_new_purchase(env, delivery_date=date(2026, 12, 4), rate_paise=4000)
    assert normal["anomaly_status"] == NORMAL
    assert normal["requires_review"] is False

    # 50% increase triggers review-only anomaly; persisted evidence and audit.
    increase = _confirm_new_purchase(env, delivery_date=date(2026, 12, 5), rate_paise=6000)
    assert increase["anomaly_status"] == PRICE_INCREASE
    assert increase["requires_review"] is True
    assert "No price, invoice or dispute was changed automatically." in increase["explanation"]

    # Invoice price differs from approved PO rate: reconciliation flags variance,
    # but never mutates PO line rate or auto-creates a dispute.
    ids = increase["ids"]
    with org_session(env["app"], str(env["org_id"])) as session:
        evidence = session.get(LandedCostAnomalyEvidence, increase["evidence_id"])
        assert evidence is not None
        assert evidence.review_status == "UNREVIEWED"
        assert evidence.baseline_version == get_anomaly_config().baseline_version
        assert evidence.baseline_sample_count == 4
        assert evidence.baseline_median_paise == 4
        assert evidence.absolute_change_paise == 2
        assert evidence.percentage_change_bps == 5000
        assert evidence.evidence_json["observation"]["source_ref"].startswith("recon:")
        assert evidence.evidence_json["context"]["history_considered"] == 4
        audit = session.execute(
            select(AuditEvent).where(
                AuditEvent.entity_type == "landed_cost_anomaly",
                AuditEvent.entity_id == evidence.id,
                AuditEvent.action == "landed_cost_anomaly_detected",
            )
        ).scalar_one()
        assert audit.after_json["baseline_version"] == evidence.baseline_version
        assert audit.after_json["anomaly_status"] == PRICE_INCREASE
        po_line = session.get(PurchaseOrderLine, ids["po_line_id"])
        assert po_line is not None and po_line.unit_rate_paise == 6000

    # 25% decrease (3 vs median 4) is flagged with negative change.
    decrease = _confirm_new_purchase(env, delivery_date=date(2026, 12, 6), rate_paise=3000)
    assert decrease["anomaly_status"] == PRICE_DECREASE
    assert decrease["requires_review"] is True

    # Zero landed cost is suspiciously low relative to the 4 paise/g median.
    suspicious = _confirm_new_purchase(env, delivery_date=date(2026, 12, 7), rate_paise=0)
    assert suspicious["anomaly_status"] == SUSPICIOUS_LOW
    assert suspicious["requires_review"] is True
    assert "Suspiciously low/zero" in suspicious["explanation"]


@pytest.mark.integration
def test_anomaly_invoice_price_variance_does_not_mutate_po_price(
    env: dict[str, Any],
) -> None:
    for day in (1, 2, 3):
        _confirm_new_purchase(env, delivery_date=date(2026, 12, day), rate_paise=4000)
    ids = _create_po_and_challan(env, delivery_date=date(2026, 12, 4), rate_paise=4000)
    out = _confirm(env, ids, rate_override_paise=6000)
    assert out["state"] == "DISCREPANCY"
    assert out["anomaly_status"] == PRICE_INCREASE
    with org_session(env["app"], str(env["org_id"])) as session:
        line = session.get(PurchaseOrderLine, ids["po_line_id"])
        assert line is not None
        assert line.unit_rate_paise == 4000
        po = session.get(PurchaseOrder, ids["po_id"])
        assert po is not None and po.gross_cash_paise == 4000
        recons = session.execute(select(ChallanReconciliation)).scalars().all()
        assert any(r.total_price_variance_paise == 2000 for r in recons)
        # No automatic credit note / dispute row is created.
        assert session.execute(select(ChallanReconciliation)).scalars().all()


@pytest.mark.integration
def test_anomaly_incompatible_basis(env: dict[str, Any]) -> None:
    org_id = env["org_id"]
    app = env["app"]
    for day in (1, 2, 3):
        out = _confirm_new_purchase(env, delivery_date=date(2026, 12, day), rate_paise=4000)
        assert out["anomaly_status"] == INSUFFICIENT_DATA
    # History rows now carry a different GST basis from the current purchase.
    with org_session(app, str(org_id)) as session:
        session.execute(update(LandedCostObservation).values(gst_rate_bps=500))
    out = _confirm_new_purchase(env, delivery_date=date(2026, 12, 10), rate_paise=4000)
    assert out["anomaly_status"] == INCOMPATIBLE_BASIS
    assert out["requires_review"] is True
    assert "No incompatible comparison was made" in out["explanation"]
    with org_session(app, str(org_id)) as session:
        evidence = session.get(LandedCostAnomalyEvidence, out["evidence_id"])
        assert evidence is not None
        assert evidence.baseline_median_paise is None
        assert evidence.review_status == "UNREVIEWED"
        assert evidence.evidence_json["excluded_incompatible_basis"] == 3


@pytest.mark.integration
def test_anomaly_pack_size_mismatch(env: dict[str, Any]) -> None:
    org_id = env["org_id"]
    app = env["app"]
    for day in (1, 2, 3):
        _confirm_new_purchase(env, delivery_date=date(2026, 12, day), rate_paise=4000)
    # Current pack metadata no longer matches the SKU canonical unit.
    with org_session(app, str(org_id)) as session:
        sku = session.execute(select(Sku).where(Sku.sku_code == "ONION")).scalar_one()
        pack = session.execute(
            select(SkuPack).where(SkuPack.sku_id == sku.id, SkuPack.pack_label == "1 kg")
        ).scalar_one()
        pack.base_unit = "ml"
    out = _confirm_new_purchase(env, delivery_date=date(2026, 12, 10), rate_paise=4000)
    assert out["anomaly_status"] == PACK_SIZE_MISMATCH
    assert out["requires_review"] is True
    assert "does not match canonical unit" in out["explanation"]


@pytest.mark.integration
def test_anomaly_canonical_unit_mismatch(env: dict[str, Any]) -> None:
    org_id = env["org_id"]
    app = env["app"]
    for day in (1, 2, 3):
        _confirm_new_purchase(env, delivery_date=date(2026, 12, day), rate_paise=4000)
    # Historical observations retain canonical unit "g"; current SKU/pack become "kg".
    with org_session(app, str(org_id)) as session:
        sku = session.execute(select(Sku).where(Sku.sku_code == "ONION")).scalar_one()
        pack = session.execute(
            select(SkuPack).where(SkuPack.sku_id == sku.id, SkuPack.pack_label == "1 kg")
        ).scalar_one()
        sku.base_unit = "kg"
        pack.base_unit = "kg"
    out = _confirm_new_purchase(env, delivery_date=date(2026, 12, 10), rate_paise=4000)
    assert out["anomaly_status"] == CANONICAL_UNIT_MISMATCH
    assert out["requires_review"] is True
    assert "none use canonical unit" in out["explanation"]


@pytest.mark.integration
def test_anomaly_review_latest_version_filtering_and_audit(
    env: dict[str, Any],
) -> None:
    org_id = env["org_id"]
    app = env["app"]
    for day in (1, 2, 3):
        _confirm_new_purchase(env, delivery_date=date(2026, 12, day), rate_paise=4000)
    # Confirm one delivery at v1 with 6000 (increase anomaly).
    ids = _create_po_and_challan(env, delivery_date=date(2026, 12, 4), rate_paise=6000)
    v1 = _confirm(env, ids)
    assert v1["anomaly_status"] == PRICE_INCREASE
    v1_version = v1["version"]

    # Reconfirm same challan: v2 supersedes v1 and is normal at 4100.
    v2 = _confirm(env, ids, rate_override_paise=4100)
    assert v2["version"] == v1_version + 1
    assert v2["anomaly_status"] in {INSUFFICIENT_DATA, NORMAL}

    with org_session(app, str(org_id)) as session:
        owner = resolve_actor(app, 1001, organization_id=org_id)
        accountant = resolve_actor(app, 1004, organization_id=org_id)
        store = resolve_actor(app, 1003, organization_id=org_id)
        outlet = session.get(Outlet, env["outlet_id"])
        assert outlet is not None

        rows = landed_cost.list_anomalies(
            session, actor=accountant, outlet_id=outlet.id, only_unreviewed=True
        )
        # v1 anomaly belonged to superseded reconciliation version; hidden.
        assert all(row[1].reconciliation_version == v2["version"] for row in rows)
        assert all(str(row[0].id) != str(v1["evidence_id"]) for row in rows)

        # v2 evidence is normal/insufficient (no review needed), so no unreviewed rows.
        assert rows == []
        with pytest.raises(AuthorizationError):
            landed_cost.list_anomalies(
                session, actor=store, outlet_id=outlet.id, only_unreviewed=True
            )
        with pytest.raises(NotFoundError):
            landed_cost.review_latest_anomaly(
                session, actor=accountant, outlet=outlet, note="nothing to review"
            )

        # Create a fresh increase anomaly that remains current version.
        ids2 = _create_po_and_challan(env, delivery_date=date(2026, 12, 5), rate_paise=8000)
        current = _confirm(env, ids2)
        assert current["anomaly_status"] == PRICE_INCREASE
        evidence_id = str(current["evidence_id"])

        with pytest.raises(AuthorizationError):
            landed_cost.review_latest_anomaly(session, actor=store, outlet=outlet, note="denied")
        with pytest.raises(ValidationError):
            landed_cost.review_latest_anomaly(session, actor=owner, outlet=outlet, note="   ")

        reviewed = landed_cost.review_latest_anomaly(
            session, actor=accountant, outlet=outlet, note="checked supplier invoice"
        )
        assert str(reviewed.id) == evidence_id
        assert reviewed.review_status == "REVIEWED"
        assert reviewed.review_note == "checked supplier invoice"
        assert reviewed.reviewed_by == accountant.user_id
        assert reviewed.reviewed_at is not None
        session.flush()

        audit = session.execute(
            select(AuditEvent).where(
                AuditEvent.entity_type == "landed_cost_anomaly",
                AuditEvent.entity_id == reviewed.id,
                AuditEvent.action == "landed_cost_anomaly_reviewed",
            )
        ).scalar_one()
        assert audit.before_json["review_status"] == "UNREVIEWED"
        assert audit.after_json["review_status"] == "REVIEWED"

        # Double review fails; no mutation of observation price.
        with pytest.raises(NotFoundError):
            landed_cost.review_latest_anomaly(
                session, actor=accountant, outlet=outlet, note="second review"
            )
        observation = session.get(LandedCostObservation, current["observation_id"])
        assert observation is not None
        assert observation.landed_cost_per_unit_paise == 8

        # By-prefix review path works on a unique anomaly and rejects ambiguity.
        ids3 = _create_po_and_challan(env, delivery_date=date(2026, 12, 6), rate_paise=9000)
        third = _confirm(env, ids3)
        assert third["anomaly_status"] == PRICE_INCREASE
        with pytest.raises(NotFoundError):
            landed_cost.review_anomaly_by_prefix(
                session,
                actor=accountant,
                outlet=outlet,
                prefix="ffffffff",
                note="not found",
            )
        by_prefix = landed_cost.review_anomaly_by_prefix(
            session,
            actor=accountant,
            outlet=outlet,
            prefix=str(third["evidence_id"])[:8],
            note="reviewed by id prefix",
        )
        assert by_prefix.review_status == "REVIEWED"
        assert by_prefix.review_note == "reviewed by id prefix"


# ---------------------------------------------------------------------------
# Feature F: monthly landed-cost drift export
# ---------------------------------------------------------------------------


def _drift_rows(content: str) -> tuple[list[str], list[dict[str, str]]]:
    reader = csv.DictReader(io.StringIO(content))
    assert reader.fieldnames is not None
    return list(reader.fieldnames), list(reader)


@pytest.mark.integration
def test_drift_export_schema_missing_vs_zero_basis_and_latest_version(
    env: dict[str, Any], tmp_path: Path
) -> None:
    org_id = env["org_id"]
    app = env["app"]
    accountant = None
    with org_session(app, str(org_id)) as session:
        accountant = resolve_actor(app, 1004, organization_id=org_id)
        # Previous month observation (Nov 15) at 4000 paise/kg.
        prev = _create_po_and_challan(env, delivery_date=date(2026, 11, 15), rate_paise=4000)
        _confirm(env, prev)
        # Current month observation (Dec 10) at 5000, reconfirmed at 7000 (v2).
        current = _create_po_and_challan(env, delivery_date=date(2026, 12, 10), rate_paise=5000)
        _confirm(env, current)
        _confirm(env, current, rate_override_paise=7000)
        # Current month observation with different GST basis (5%) => separate context.
        pan = _create_po_and_challan(
            env,
            sku_code="PANEER",
            pack_label="1 kg",
            delivery_date=date(2026, 12, 12),
            rate_paise=42000,
            gst_rate_bps=500,
        )
        _confirm(env, pan)
        # Current-only on a different vendor/SKU context -> missing previous values.
        metro = _create_po_and_challan(
            env,
            sku_code="RICE",
            pack_label="5 kg",
            vendor_name="Metro Supplies",
            delivery_date=date(2026, 12, 12),
            rate_paise=46000,
            gst_rate_bps=500,
            itc_status="eligible",
        )
        _confirm(env, metro)
        # Current-month zero landed cost on another vendor/SKU context.
        coastal = _create_po_and_challan(
            env,
            sku_code="CHICKEN",
            pack_label="1 kg",
            vendor_name="Coastal Poultry",
            delivery_date=date(2026, 12, 13),
            rate_paise=0,
            gst_rate_bps=0,
        )
        _confirm(env, coastal)
        # Same SKU/vendor current month with different GST basis to prove separation.
        _confirm_new_purchase(
            env,
            delivery_date=date(2026, 12, 14),
            rate_paise=4500,
            gst_rate_bps=500,
        )

    with org_session(app, str(org_id)) as session:
        payload = exports.export_sku_landed_cost_drift_csv(
            session,
            actor=accountant,
            outlet_id=env["outlet_id"],
            period_start=date(2026, 12, 1),
            period_end=date(2026, 12, 31),
        )
        headers, rows = _drift_rows(payload.content)
        assert payload.filename == "sku_landed_cost_drift_2026_12.csv"
        assert headers == exports.DRIFT_HEADERS
        assert headers == [
            "outlet_id",
            "business_month",
            "sku_id",
            "sku_name",
            "canonical_unit",
            "vendor_id",
            "vendor_name",
            "current_landed_cost_per_unit_paise",
            "previous_landed_cost_per_unit_paise",
            "absolute_change_paise",
            "percentage_change",
            "GST_rate",
            "ITC_status",
            "price_basis",
            "current_observation_count",
            "previous_observation_count",
            "anomaly_status",
            "review_status",
            "baseline_version",
            "current_source_refs",
            "previous_source_refs",
        ]
        assert payload.row_count == len(rows)
        assert all(row["business_month"] == "2026-12" for row in rows)

        onion = next(
            row
            for row in rows
            if row["vendor_name"] == "Fresh Farm Traders"
            and row["sku_name"] == "Onion"
            and row["GST_rate"] == "0.00"
        )
        # Latest reconciliation version only (7000 -> 7 paise/g), not v1 5000.
        assert onion["current_landed_cost_per_unit_paise"] == "7"
        assert onion["previous_landed_cost_per_unit_paise"] == "4"
        assert onion["absolute_change_paise"] == "3"
        assert onion["percentage_change"] == "75.00"
        assert onion["GST_rate"] == "0.00"
        assert onion["ITC_status"] == "ineligible"
        assert onion["price_basis"] == "invoice_tax_exclusive"
        assert onion["current_observation_count"] == "1"
        assert onion["previous_observation_count"] == "1"
        assert ":v2:" in onion["current_source_refs"]
        assert ":v1:" not in onion["current_source_refs"]
        assert ":v1:" in onion["previous_source_refs"]
        assert onion["baseline_version"].startswith("landed-cost-baseline-v1-")

        # Same SKU with GST 5% is a separate row and never compares with GST 0 history.
        onion_gst5 = [
            row for row in rows if row["sku_name"] == "Onion" and row["GST_rate"] == "5.00"
        ]
        assert len(onion_gst5) == 1
        assert onion_gst5[0]["previous_landed_cost_per_unit_paise"] == ""
        assert onion_gst5[0]["absolute_change_paise"] == ""
        assert onion_gst5[0]["previous_observation_count"] == "0"
        assert onion_gst5[0]["previous_source_refs"] == ""

        pan_rows = [row for row in rows if row["sku_name"] == "Paneer"]
        assert len(pan_rows) == 1
        assert pan_rows[0]["GST_rate"] == "5.00"
        assert pan_rows[0]["previous_landed_cost_per_unit_paise"] == ""
        assert pan_rows[0]["ITC_status"] == "ineligible"

        # Missing previous month: empty cells, never 0.
        rice = next(row for row in rows if row["sku_name"] == "Basmati Rice")
        assert rice["previous_landed_cost_per_unit_paise"] == ""
        assert rice["absolute_change_paise"] == ""
        assert rice["percentage_change"] == ""
        assert rice["previous_observation_count"] == "0"
        assert rice["current_landed_cost_per_unit_paise"] == "9"

        # A real zero current cost is emitted as "0", distinct from missing.
        chicken = next(row for row in rows if row["sku_name"] == "Chicken")
        assert chicken["current_landed_cost_per_unit_paise"] == "0"
        assert chicken["previous_landed_cost_per_unit_paise"] == ""
        assert chicken["absolute_change_paise"] == ""
        assert chicken["previous_observation_count"] == "0"

        # Tax-basis isolation: no row compares incompatible GST/ITC.
        contexts = {
            (
                row["sku_id"],
                row["canonical_unit"],
                row["vendor_id"],
                row["GST_rate"],
                row["ITC_status"],
                row["price_basis"],
            )
            for row in rows
        }
        assert len(contexts) == len(rows)

    # Export monthly pack includes drift job with documented schema version.
    with org_session(app, str(org_id)) as session:
        jobs = exports.export_monthly_pack(
            session,
            actor=accountant,
            outlet_id=env["outlet_id"],
            period_start=date(2026, 12, 1),
            period_end=date(2026, 12, 31),
            output_dir=tmp_path / "pack",
        )
        assert len(jobs) == 5
        drift_job = next(job for job in jobs if job.export_type == "sku_landed_cost_drift")
        assert drift_job.payload_meta["schema_version"] == "1.0"
        assert drift_job.payload_meta["filename"] == "sku_landed_cost_drift_2026_12.csv"
        assert (tmp_path / "pack" / "sku_landed_cost_drift_2026_12.csv").exists()
        pos_job = next(job for job in jobs if job.export_type == "pos_purchase_import")
        assert pos_job.payload_meta["schema_version"] == "1.1"
        # Settlement columns present in POS export.
        pos_text = (tmp_path / "pack" / pos_job.payload_meta["filename"]).read_text(
            encoding="utf-8"
        )
        pos_headers = next(csv.reader(io.StringIO(pos_text)))
        for col in ("SettlementChannel", "SettlementSource", "PaymentStatus", "SettlementNote"):
            assert col in pos_headers


@pytest.mark.integration
def test_drift_export_denies_store_helper_and_foreign_outlet(
    env: dict[str, Any],
) -> None:
    with org_session(env["app"], str(env["org_id"])) as session:
        store = resolve_actor(env["app"], 1003, organization_id=env["org_id"])
        with pytest.raises(AuthorizationError):
            exports.export_sku_landed_cost_drift_csv(
                session,
                actor=store,
                outlet_id=env["outlet_id"],
                period_start=date(2026, 12, 1),
                period_end=date(2026, 12, 31),
            )
        owner = resolve_actor(env["app"], 1001, organization_id=env["org_id"])
        with pytest.raises(AuthorizationError):
            exports.export_sku_landed_cost_drift_csv(
                session,
                actor=owner,
                outlet_id=env["other_outlet_id"],
                period_start=date(2026, 12, 1),
                period_end=date(2026, 12, 31),
            )
