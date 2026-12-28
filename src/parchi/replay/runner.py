"""Offline 25-night replay runner executed against real PostgreSQL 16 + RLS."""

from __future__ import annotations

import calendar
import csv
import hashlib
import io
import json
import uuid
from datetime import date
from decimal import ROUND_HALF_UP, Decimal
from pathlib import Path
from typing import Any

from sqlalchemy import select

from parchi.bot.orchestrator import UpdateHints, process_update
from parchi.config import (
    PROJECT_ROOT,
    Settings,
    get_anomaly_config,
    get_settings,
    get_tax_registry,
    get_units_registry,
)
from parchi.db.base import admin_session, create_db_engine, org_session
from parchi.db.bootstrap import prepare_test_database
from parchi.db.models import (
    AuditEvent,
    Challan,
    ChallanReconciliation,
    Delivery,
    Indent,
    LandedCostAnomalyEvidence,
    Organization,
    Outlet,
    PurchaseOrder,
    PurchaseOrderLine,
    Sku,
    SkuPack,
    Vendor,
)
from parchi.domain.tax import compute_line_landed_cost
from parchi.errors import AuthorizationError, ParchiError
from parchi.providers.factory import build_recorded_provider, load_recorded_fixtures
from parchi.replay.report import NightResult, build_report
from parchi.services import exports, landed_cost, settlements
from parchi.services.auth import resolve_actor
from parchi.services.catalog import load_rate_cards
from parchi.services.challans import confirm_and_reconcile
from parchi.services.imports import seed_from_json_file
from parchi.services.outbox import RecordingMessageSender
from parchi.storage.local import DocumentStorage, LocalDocumentStorage
from parchi.tools.draft_vendor_message import VendorMessageEntity, draft_vendor_message
from parchi.tools.get_vendor_offers import get_vendor_offers
from parchi.tools.reconcile_challan import ReceivedPack, ReconciliationContext, reconcile_challan
from parchi.tools.schemas import (
    DishIngredientInput,
    DraftVendorMessageInput,
    GetVendorOffersInput,
    OfferRequestItem,
    ReconcileChallanInput,
    ReconcileLineInput,
    SimulateDishMarginInput,
)
from parchi.tools.simulate_dish_margin import simulate_dish_margin

CLEAN_DIR = PROJECT_ROOT / "replay" / "fixtures" / "clean"
EXC_DIR = PROJECT_ROOT / "replay" / "fixtures" / "exceptions"
MEDIA_DIR = PROJECT_ROOT / "replay" / "media"
SEED_PATH = PROJECT_ROOT / "examples" / "seed.json"
RECORDED_FIXTURES_PATH = PROJECT_ROOT / "mocks" / "recorded" / "fixtures.json"


class _SplitMix64:
    def __init__(self, seed: int) -> None:
        self._state = seed & ((1 << 64) - 1)

    def next_u64(self) -> int:
        self._state = (self._state + 0x9E3779B97F4A7C15) & ((1 << 64) - 1)
        value = self._state
        value = ((value ^ (value >> 30)) * 0xBF58476D1CE4E5B9) & ((1 << 64) - 1)
        value = ((value ^ (value >> 27)) * 0x94D049BB133111EB) & ((1 << 64) - 1)
        return value ^ (value >> 31)

    def randint(self, low: int, high: int) -> int:
        return low + self.next_u64() % (high - low + 1)

    def choice(self, values: list[Any]) -> Any:
        return values[self.next_u64() % len(values)]


def _round_paise(value: Decimal) -> int:
    return int(value.quantize(Decimal("1"), rounding=ROUND_HALF_UP))


def run_landed_cost_matrix() -> tuple[int, int]:
    """Run 1,000 independent deterministic landed-cost cases (PRD §9.3 C)."""
    tax_registry = get_tax_registry()
    rng = _SplitMix64(20261226)
    fractions = {"eligible": Decimal(1), "ineligible": Decimal(0), "partial": Decimal("0.5")}
    passed = 0
    for _ in range(1000):
        unit_price = rng.randint(1, 500_000)
        packs = rng.randint(1, 30)
        gst_bps = int(rng.choice([0, 500, 1200, 1800]))
        inclusive = bool(rng.choice([True, False]))
        itc = str(rng.choice(["eligible", "ineligible", "partial", "unknown"]))
        total_cash = unit_price * packs
        if inclusive and gst_bps > 0:
            taxable = _round_paise(
                Decimal(total_cash) * Decimal(10000) / (Decimal(10000) + Decimal(gst_bps))
            )
            gst = total_cash - taxable
        else:
            taxable = total_cash
            gst = _round_paise(Decimal(taxable) * Decimal(gst_bps) / Decimal(10000))
        recoverable = 0 if itc == "unknown" else _round_paise(Decimal(gst) * fractions[itc])
        exp_gross = taxable + gst
        exp_economic = exp_gross - recoverable
        line = compute_line_landed_cost(
            unit_price_paise=unit_price,
            pack_count=packs,
            gst_rate_bps=gst_bps,
            price_includes_tax=inclusive,
            itc_status=itc,
            tax_registry=tax_registry,
        )
        if (
            abs(line.gross_cash_cost_paise - exp_gross) <= 1
            and abs(line.economic_landed_cost_paise - exp_economic) <= 1
        ):
            passed += 1
    return 1000, passed


def load_night_fixtures() -> list[dict[str, Any]]:
    """Load all 15 clean + 10 exception fixture files in deterministic order."""
    clean_files = sorted(CLEAN_DIR.glob("*.json"))
    exc_files = sorted(EXC_DIR.glob("*.json"))
    nights: list[dict[str, Any]] = []
    for path in [*clean_files, *exc_files]:
        data = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(data, dict):
            raise ValueError(f"Fixture {path} must be a JSON object")
        nights.append(data)
    return nights


def _find_button(messages: list[dict[str, Any]], label_fragment: str) -> str | None:
    needle = label_fragment.lower()
    for msg in reversed(messages):
        markup = msg.get("reply_markup") or {}
        for row in markup.get("inline_keyboard") or []:
            for btn in row:
                if needle in str(btn.get("text", "")).lower() and btn.get("callback_data"):
                    return str(btn["callback_data"])
    return None


def _digest(payload: Any) -> str:
    encoded = json.dumps(payload, sort_keys=True, default=str).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()[:16]


def _effective_itc(night: dict[str, Any], default: bool) -> bool:
    if "itc_eligible" in night and night["itc_eligible"] is not None:
        return bool(night["itc_eligible"])
    return default


def _build_update(
    *,
    update_id: int,
    user_id: int,
    chat_id: int,
    thread_id: int,
    text: str | None = None,
    callback_data: str | None = None,
    document_file_id: str | None = None,
    filename: str | None = None,
    voice_file_id: str | None = None,
) -> dict[str, Any]:
    if callback_data is not None:
        return {
            "update_id": update_id,
            "callback_query": {
                "id": f"cb-{update_id}",
                "from": {"id": user_id, "first_name": "Replay"},
                "data": callback_data,
                "message": {
                    "message_id": update_id,
                    "chat": {"id": chat_id, "type": "supergroup"},
                    "message_thread_id": thread_id,
                },
            },
        }
    msg: dict[str, Any] = {
        "message_id": update_id,
        "from": {"id": user_id, "first_name": "Replay"},
        "chat": {"id": chat_id, "type": "supergroup"},
        "message_thread_id": thread_id,
    }
    if text is not None:
        msg["text"] = text
    if document_file_id is not None:
        msg["document"] = {
            "file_id": document_file_id,
            "file_name": filename or "challan.pdf",
            "mime_type": "application/pdf",
        }
    if voice_file_id is not None:
        msg["voice"] = {"file_id": voice_file_id, "duration": 4, "mime_type": "audio/ogg"}
    return {"update_id": update_id, "message": msg}


def _record_fault(result: NightResult, *, detected: bool, critical: bool, desc: str) -> None:
    result.injected_exceptions += 1
    if critical:
        result.critical_injected += 1
    if detected:
        result.detected_exceptions += 1
        if critical:
            result.critical_detected += 1
    else:
        result.errors.append(f"missed fault: {desc}")


def _replay_create_purchase(
    *,
    engine: Any,
    org_id: uuid.UUID,
    outlet_name: str,
    sku_code: str,
    delivery_date: date,
    rate_paise: int,
    confirm: bool,
    vendor_name: str = "Fresh Farm Traders",
    pack_label: str = "1 kg",
    gst_rate_bps: int = 0,
    itc_status: str = "ineligible",
) -> dict[str, Any]:
    """Create a real PostgreSQL purchase/challan and optionally confirm it."""
    with org_session(engine, str(org_id)) as session:
        owner = resolve_actor(engine, 1001, organization_id=org_id)
        confirmer = resolve_actor(engine, 1003, organization_id=org_id)
        outlet = session.execute(select(Outlet).where(Outlet.name == outlet_name)).scalar_one()
        vendor = session.execute(
            select(Vendor).where(Vendor.vendor_name == vendor_name)
        ).scalar_one()
        sku = session.execute(select(Sku).where(Sku.sku_code == sku_code)).scalar_one()
        pack = session.execute(
            select(SkuPack).where(SkuPack.sku_id == sku.id, SkuPack.pack_label == pack_label)
        ).scalar_one()
        po = PurchaseOrder(
            organization_id=org_id,
            outlet_id=outlet.id,
            vendor_id=vendor.id,
            po_number=f"PO-RPL-{uuid.uuid4().hex[:12].upper()}",
            business_date=delivery_date,
            delivery_date=delivery_date,
            state="APPROVED",
            version=1,
            approved_version=1,
            approved_by=owner.user_id,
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
            challan_reference=f"CH-RPL-{uuid.uuid4().hex[:10]}",
            invoice_reference=f"INV-RPL-{uuid.uuid4().hex[:10]}",
            document_storage_key=f"{org_id}/replay/{uuid.uuid4().hex}",
            document_sha256=(uuid.uuid4().hex + uuid.uuid4().hex),
            extraction_status="EXTRACTED",
            uploaded_by=confirmer.user_id,
        )
        session.add(challan)
        session.flush()
        out: dict[str, Any] = {
            "po_id": po.id,
            "po_line_id": line.id,
            "pack_id": pack.id,
            "vendor_id": vendor.id,
            "outlet_id": outlet.id,
            "delivery_id": delivery.id,
            "challan_id": challan.id,
            "gross_cash_paise": po.gross_cash_paise,
            "economic_cost_paise": po.economic_cost_paise,
            "unit_rate_paise": line.unit_rate_paise,
        }
        if not confirm:
            return out
        result = confirm_and_reconcile(
            session,
            actor=confirmer,
            challan_id=challan.id,
            lines=[
                ReconcileLineInput(
                    po_line_id=str(line.id),
                    received_pack_id=str(pack.id),
                    pack_count=1.0,
                    loose_base_qty=0.0,
                    invoice_unit_rate_paise=rate_paise,
                    evidence_confidence=0.99,
                    human_confirmed=True,
                )
            ],
        )
        anomaly = result.anomalies[0] if result.anomalies else None
        out["recon_state"] = result.reconciliation.state
        out["recon_version"] = result.reconciliation.version
        out["anomaly_status"] = anomaly.assessment.status if anomaly else None
        out["requires_review"] = anomaly.assessment.requires_review if anomaly else None
        out["explanation"] = anomaly.assessment.explanation if anomaly else ""
        out["baseline_version"] = anomaly.assessment.baseline_version if anomaly else None
        out["evidence_id"] = anomaly.evidence.id if anomaly else None
        return out


def _run_phase1_step(
    *,
    step: dict[str, Any],
    engine: Any,
    org_id: uuid.UUID,
    result: NightResult,
    digest_items: list[Any],
) -> bool:
    """Execute a Phase 1 food-cost control step; return True when handled."""
    kind = step["kind"]
    fault = step.get("fault")
    if kind == "settlement_classification":
        with org_session(engine, str(org_id)) as session:
            owner = resolve_actor(engine, 1001, organization_id=org_id)
            accountant = resolve_actor(engine, 1004, organization_id=org_id)
            created = _replay_create_purchase(
                engine=engine,
                org_id=org_id,
                outlet_name="Lakeview Kitchen",
                sku_code="ONION",
                delivery_date=date(2026, 12, 27),
                rate_paise=4000,
                confirm=False,
            )
            po = session.get(PurchaseOrder, created["po_id"])
            assert po is not None
            line = session.get(PurchaseOrderLine, created["po_line_id"])
            assert line is not None
            money_before = (
                po.gross_cash_paise,
                po.economic_cost_paise,
                line.unit_rate_paise,
                line.taxable_value_paise,
                line.gst_rate_bps,
                line.itc_status,
            )
            defaulted = settlements.ensure_purchase_settlement(
                session, actor=owner, purchase_order_id=po.id
            )
            default_channel = defaulted.settlement_channel
            default_source = defaulted.classification_source
            updated = settlements.classify_purchase_settlement(
                session,
                actor=accountant,
                purchase_order_id=po.id,
                settlement_channel="aggregator_payout_offset",
                payment_status="unpaid",
                note="replay payout offset",
            )
            denied = True
            for denied_user in (1002, 1003):
                denied_actor = resolve_actor(engine, denied_user, organization_id=org_id)
                try:
                    settlements.classify_purchase_settlement(
                        session,
                        actor=denied_actor,
                        purchase_order_id=po.id,
                        settlement_channel="cash",
                    )
                except AuthorizationError:
                    continue
                denied = False
            session.refresh(po)
            session.refresh(line)
            money_after = (
                po.gross_cash_paise,
                po.economic_cost_paise,
                line.unit_rate_paise,
                line.taxable_value_paise,
                line.gst_rate_bps,
                line.itc_status,
            )
            ok = (
                default_channel == "cash"
                and default_source == "vendor_default"
                and updated.settlement_channel == "aggregator_payout_offset"
                and updated.classification_source == "per_purchase_override"
                and updated.payment_status == "unpaid"
                and denied
                and money_before == money_after
            )
            digest_items.append(
                {
                    "kind": kind,
                    "default_channel": default_channel,
                    "override_channel": updated.settlement_channel,
                    "payment_status": updated.payment_status,
                    "denied_roles": denied,
                    "money_unchanged": money_before == money_after,
                }
            )
        if fault:
            _record_fault(
                result,
                detected=ok,
                critical=bool(fault.get("critical", False)),
                desc=str(fault.get("description", kind)),
            )
        else:
            result.clean_observations += 1
            if not ok:
                result.errors.append("settlement classification invariants failed")
                result.false_alarms += 1
        return True

    if kind == "landed_cost_anomaly":
        history_dates = [
            date.fromisoformat(str(d))
            for d in step.get("history_dates", ["2026-11-10", "2026-11-11", "2026-11-12"])
        ]
        spike_date = date.fromisoformat(str(step.get("spike_date", "2026-12-10")))
        history_rate = int(step.get("history_rate_paise", 4000))
        spike_rate = int(step.get("spike_rate_paise", 6000))
        expected_status = str(step.get("expected_status", "price_increase"))
        sku_code = str(step.get("sku_code", "CHICKEN"))
        sku_name = str(step.get("sku_name", "Chicken"))
        history_outcomes = [
            _replay_create_purchase(
                engine=engine,
                org_id=org_id,
                outlet_name="Lakeview Kitchen",
                sku_code=sku_code,
                delivery_date=d,
                rate_paise=history_rate,
                confirm=True,
            )
            for d in history_dates
        ]
        spike = _replay_create_purchase(
            engine=engine,
            org_id=org_id,
            outlet_name="Lakeview Kitchen",
            sku_code=sku_code,
            delivery_date=spike_date,
            rate_paise=spike_rate,
            confirm=True,
        )
        insufficient_ok = all(
            h["anomaly_status"] == "insufficient_data"
            and h["requires_review"] is False
            and "No estimate was invented" in h["explanation"]
            for h in history_outcomes
        )
        anomaly_ok = (
            spike["anomaly_status"] == expected_status
            and spike["requires_review"] is True
            and spike["unit_rate_paise"] == spike_rate
            and spike["gross_cash_paise"] == spike_rate
            and spike["baseline_version"] == get_anomaly_config().baseline_version
        )
        period_start = date(spike_date.year, spike_date.month, 1)
        period_end = date(
            spike_date.year,
            spike_date.month,
            calendar.monthrange(spike_date.year, spike_date.month)[1],
        )
        with org_session(engine, str(org_id)) as session:
            accountant = resolve_actor(engine, 1004, organization_id=org_id)
            store = resolve_actor(engine, 1003, organization_id=org_id)
            outlet = session.execute(
                select(Outlet).where(Outlet.name == "Lakeview Kitchen")
            ).scalar_one()
            evidence = session.get(LandedCostAnomalyEvidence, spike["evidence_id"])
            evidence_ok = (
                evidence is not None
                and evidence.review_status == "UNREVIEWED"
                and evidence.baseline_version == get_anomaly_config().baseline_version
                and evidence.baseline_sample_count == len(history_dates)
                and evidence.baseline_median_paise == history_rate // 1000
                and evidence.absolute_change_paise == (spike_rate - history_rate) // 1000
                and evidence.percentage_change_bps == 5000
            )
            audit_ok = False
            if evidence is not None:
                audit_ok = (
                    session.execute(
                        select(AuditEvent).where(
                            AuditEvent.entity_type == "landed_cost_anomaly",
                            AuditEvent.entity_id == evidence.id,
                            AuditEvent.action == "landed_cost_anomaly_detected",
                        )
                    ).scalar_one_or_none()
                    is not None
                )
            drift_payload = exports.export_sku_landed_cost_drift_csv(
                session,
                actor=accountant,
                outlet_id=outlet.id,
                period_start=period_start,
                period_end=period_end,
            )
            reader = csv.DictReader(io.StringIO(drift_payload.content))
            headers = list(reader.fieldnames or [])
            rows = list(reader)
            onion_rows = [row for row in rows if row["sku_name"] == sku_name]
            drift_ok = (
                headers == exports.DRIFT_HEADERS
                and len(onion_rows) == 1
                and onion_rows[0]["current_landed_cost_per_unit_paise"] == str(spike_rate // 1000)
                and onion_rows[0]["previous_landed_cost_per_unit_paise"]
                == str(history_rate // 1000)
                and onion_rows[0]["absolute_change_paise"]
                == str((spike_rate - history_rate) // 1000)
                and onion_rows[0]["percentage_change"] == "50.00"
                and onion_rows[0]["anomaly_status"] == expected_status
                and onion_rows[0]["review_status"] == "UNREVIEWED"
                and onion_rows[0]["current_observation_count"] == "1"
                and onion_rows[0]["previous_observation_count"] == str(len(history_dates))
            )
            store_denied = False
            try:
                landed_cost.review_latest_anomaly(
                    session, actor=store, outlet=outlet, note="unauthorized replay review"
                )
            except AuthorizationError:
                store_denied = True
            reviewed = landed_cost.review_latest_anomaly(
                session, actor=accountant, outlet=outlet, note="replay invoice checked"
            )
            review_ok = (
                store_denied
                and str(reviewed.id) == str(spike["evidence_id"])
                and reviewed.review_status == "REVIEWED"
                and reviewed.review_note == "replay invoice checked"
            )
            digest_items.append(
                {
                    "kind": kind,
                    "history_statuses": [h["anomaly_status"] for h in history_outcomes],
                    "spike_status": spike["anomaly_status"],
                    "drift_row": {
                        k: v
                        for k, v in (onion_rows[0].items() if onion_rows else [])
                        if k not in {"current_source_refs", "previous_source_refs"}
                    },
                    "reviewed": reviewed.review_status,
                }
            )
        ok = insufficient_ok and anomaly_ok and evidence_ok and audit_ok and drift_ok and review_ok
        if fault:
            _record_fault(
                result,
                detected=ok,
                critical=bool(fault.get("critical", False)),
                desc=str(fault.get("description", kind)),
            )
        else:
            result.clean_observations += 1
            if not ok:
                result.errors.append("landed cost anomaly/drift invariants failed")
                result.false_alarms += 1
        return True
    return False


def _run_tool_step(
    *,
    step: dict[str, Any],
    engine: Any,
    org_id: uuid.UUID,
    outlet_by_name: dict[str, uuid.UUID],
    sku_by_code: dict[str, uuid.UUID],
    itc_eligible: bool,
    result: NightResult,
    digest_items: list[Any],
    delivery_date: date,
) -> None:
    kind = step["kind"]
    if kind == "dish_margin":
        req = SimulateDishMarginInput(
            dish_name=step["dish_name"],
            menu_price_paise=int(step["menu_price_paise"]),
            menu_price_includes_tax=bool(step.get("menu_price_includes_tax", False)),
            output_tax_rate_bps=int(step.get("output_tax_rate_bps", 0)),
            discount_paise=int(step.get("discount_paise", 0)),
            ingredients=[
                DishIngredientInput(
                    sku_id=str(sku_by_code[i["sku_code"]]),
                    quantity_per_portion=float(i["quantity"]),
                    unit=str(i["unit"]),
                )
                for i in step["ingredients"]
            ],
        )
        costs = {str(sku_by_code[k]): int(v) for k, v in step["costs_paise_per_base_unit"].items()}
        out = simulate_dish_margin(
            req, costs, units_registry=get_units_registry(), tax_registry=get_tax_registry()
        )
        digest_items.append(out.model_dump(mode="json"))
        exp = step["expected"]
        if out.status != exp["status"]:
            result.errors.append(f"dish_margin status {out.status} != {exp['status']}")
            result.false_alarms += 1
        else:
            if out.ingredient_cost_paise != exp["ingredient_cost_paise"]:
                result.errors.append(
                    f"ingredient_cost {out.ingredient_cost_paise} != {exp['ingredient_cost_paise']}"
                )
            if out.net_selling_price_paise != exp["net_selling_price_paise"]:
                result.errors.append(
                    f"net_selling {out.net_selling_price_paise} != {exp['net_selling_price_paise']}"
                )
            result.clean_observations += 1
        return

    if kind == "compare_offers":
        outlet_id = outlet_by_name[step.get("outlet", "Lakeview Kitchen")]
        with org_session(engine, str(org_id)) as session:
            cards = load_rate_cards(session, org_id)
            if not itc_eligible:
                from dataclasses import replace

                cards = [
                    replace(
                        c,
                        lines=tuple(replace(ln, itc_status="ineligible") for ln in c.lines),
                    )
                    for c in cards
                ]
            elif step.get("override_itc_status"):
                from dataclasses import replace

                status = str(step["override_itc_status"])
                cards = [
                    replace(
                        c,
                        lines=tuple(replace(ln, itc_status=status) for ln in c.lines),
                    )
                    for c in cards
                ]
            offer_items: list[OfferRequestItem] = []
            for item in step["items"]:
                sku_id = sku_by_code[item["sku_code"]]
                allowed_ids: list[str] | None = None
                if item.get("pack_label"):
                    pack = session.execute(
                        select(SkuPack).where(
                            SkuPack.organization_id == org_id,
                            SkuPack.sku_id == sku_id,
                            SkuPack.pack_label == str(item["pack_label"]),
                        )
                    ).scalar_one_or_none()
                    if pack is None:
                        raise ValueError(
                            f"Unknown pack_label {item['pack_label']!r} for {item['sku_code']}"
                        )
                    allowed_ids = [str(pack.id)]
                offer_items.append(
                    OfferRequestItem(
                        sku_id=str(sku_id),
                        requested_base_qty=float(item["requested_base_qty"]),
                        base_unit=str(item["base_unit"]),
                        allowed_pack_ids=allowed_ids,
                    )
                )
            offers_req = GetVendorOffersInput(
                outlet_id=str(outlet_id),
                delivery_date=date.fromisoformat(
                    step.get("delivery_date", delivery_date.isoformat())
                ),
                basket_mode=step.get("basket_mode", "same_vendor"),
                items=offer_items,
            )
            offers_out = get_vendor_offers(
                offers_req,
                cards,
                outlet_state_code="KA",
                tax_registry=get_tax_registry(),
                units_registry=get_units_registry(),
            )
        digest_items.append(offers_out.model_dump(mode="json"))
        exp = step["expected"]
        if step.get("fault"):
            fault = step["fault"]
            matched = offers_out.status == exp["status"]
            if exp.get("expect_no_full_coverage"):
                matched = matched and all(not o.covers_all_items for o in offers_out.offers)
            if exp.get("min_delivery_fee_paise") is not None and offers_out.offers:
                matched = matched and (
                    offers_out.offers[0].basket.delivery_fee_paise
                    >= int(exp["min_delivery_fee_paise"])
                )
            if exp.get("requires_warning"):
                matched = matched and any(exp["requires_warning"] in w for w in offers_out.warnings)
            _record_fault(
                result,
                detected=matched,
                critical=bool(fault.get("critical", False)),
                desc=str(fault.get("description", kind)),
            )
            return
        result.clean_observations += 1
        if offers_out.status != exp["status"]:
            result.errors.append(f"offers status {offers_out.status} != {exp['status']}")
            result.false_alarms += 1
            return
        if exp.get("expect_no_full_coverage") and any(
            o.covers_all_items for o in offers_out.offers
        ):
            result.errors.append("unexpected full-coverage vendor offer")
            result.false_alarms += 1
            return
        if (
            exp.get("best_vendor")
            and offers_out.offers
            and offers_out.offers[0].vendor_name != exp["best_vendor"]
        ):
            result.errors.append(
                f"best_vendor {offers_out.offers[0].vendor_name} != {exp['best_vendor']}"
            )
        if exp.get("expected_economic_paise") is not None and offers_out.offers:
            actual = offers_out.offers[0].basket.economic_landed_cost_paise
            if abs(actual - int(exp["expected_economic_paise"])) > 1:
                result.errors.append(f"economic_paise {actual} != {exp['expected_economic_paise']}")
        if exp.get("expected_gross_paise") is not None and offers_out.offers:
            actual = offers_out.offers[0].basket.gross_cash_cost_paise
            if abs(actual - int(exp["expected_gross_paise"])) > 1:
                result.errors.append(f"gross_paise {actual} != {exp['expected_gross_paise']}")
        if exp.get("expected_delivery_fee_paise") is not None and offers_out.offers:
            actual = offers_out.offers[0].basket.delivery_fee_paise
            if actual != int(exp["expected_delivery_fee_paise"]):
                result.errors.append(
                    f"delivery_fee {actual} != {exp['expected_delivery_fee_paise']}"
                )
        return

    if kind == "reconcile_tool":
        from parchi.domain.records import PoLineRecord

        po_line = PoLineRecord(
            id="po_l1",
            sku_id="sku_1",
            pack_id=step.get("ordered_pack_id", "pack_1"),
            sku_name=step.get("sku_name", "Onion"),
            pack_label=step.get("pack_label", "1 kg"),
            pack_base_quantity=Decimal(str(step.get("pack_base_quantity", 1000))),
            pack_base_unit=str(step.get("pack_base_unit", "g")),
            ordered_pack_count=int(step.get("ordered_pack_count", 10)),
            ordered_base_qty=Decimal(str(step.get("ordered_base_qty", 10000))),
            ordered_rate_paise=int(step.get("ordered_rate_paise", 3500)),
            gst_rate_bps=int(step.get("gst_rate_bps", 0)),
            itc_status="ineligible",
        )
        packs = {
            po_line.pack_id: ReceivedPack(
                po_line.pack_id, po_line.sku_id, po_line.pack_base_quantity, po_line.pack_base_unit
            )
        }
        for extra in step.get("extra_packs", []):
            packs[extra["id"]] = ReceivedPack(
                extra["id"],
                "sku_1",
                Decimal(str(extra["base_quantity"])),
                str(extra["base_unit"]),
            )
        previous = {k: Decimal(str(v)) for k, v in (step.get("previous_received") or {}).items()}
        lines = [
            ReconcileLineInput(
                po_line_id="po_l1",
                received_pack_id=str(ln.get("received_pack_id", po_line.pack_id)),
                pack_count=float(ln.get("pack_count", 0)),
                loose_base_qty=float(ln.get("loose_base_qty", 0)),
                invoice_unit_rate_paise=ln.get("invoice_unit_rate_paise"),
                invoice_gst_rate_bps=ln.get("invoice_gst_rate_bps"),
                evidence_confidence=float(ln.get("evidence_confidence", 0.95)),
                human_confirmed=bool(ln.get("human_confirmed", True)),
            )
            for ln in step.get("lines", [])
        ]
        recon_out = reconcile_challan(
            ReconcileChallanInput(
                purchase_order_id="po_1",
                delivery_id="del_1",
                challan_reference="CH-1",
                delivery_is_final=bool(step.get("delivery_is_final", True)),
                lines=lines,
            ),
            ReconciliationContext(
                po_lines=(po_line,),
                received_packs=packs,
                previous_received=previous,
            ),
            reconciliation_id="rec_1",
            units_registry=get_units_registry(),
        )
        digest_items.append(recon_out.model_dump(mode="json"))
        exp = step["expected"]
        if step.get("fault"):
            fault = step["fault"]
            ok = recon_out.status == exp["status"]
            if "expect_variance" in exp and recon_out.lines:
                ok = ok and exp["expect_variance"] in recon_out.lines[0].variance_type
            if "expect_can_propose_credit_note" in exp:
                ok = ok and (
                    recon_out.can_propose_credit_note_request
                    == bool(exp["expect_can_propose_credit_note"])
                )
            if "expect_price_variance_paise" in exp and recon_out.lines:
                ok = ok and (
                    recon_out.lines[0].price_variance_paise
                    == int(exp["expect_price_variance_paise"])
                )
            _record_fault(
                result,
                detected=ok,
                critical=bool(fault.get("critical", False)),
                desc=str(fault.get("description", kind)),
            )
            return
        result.clean_observations += 1
        if recon_out.status != exp["status"]:
            result.errors.append(f"reconcile status {recon_out.status} != {exp['status']}")
            result.false_alarms += 1
        return

    if kind == "draft_blocked_check":
        entity = VendorMessageEntity(
            entity_id="ent_1",
            purpose=step.get("purpose", "purchase_order"),
            state=step.get("entity_state", "PENDING_OWNER_APPROVAL"),
            version=int(step.get("version", 2)),
            approved_version=step.get("approved_version"),
            approval_actor_role=step.get("approval_actor_role"),
            vendor_name="Fresh Farm Traders",
            outlet_name="Lakeview Kitchen",
            reference="PO-TEST",
            delivery_date=delivery_date.isoformat(),
            delivery_slot=None,
            lines=(),
            total_paise=100000,
        )
        draft_out = draft_vendor_message(
            DraftVendorMessageInput(
                purpose=step.get("purpose", "purchase_order"),
                entity_id="ent_1",
                locale="en",
                style="concise",
            ),
            entity,
            draft_id="draft_1",
        )
        fault = step.get("fault") or {}
        ok = (
            draft_out.status == step["expected"]["status"]
            and draft_out.external_send_performed is False
        )
        _record_fault(
            result,
            detected=ok,
            critical=bool(fault.get("critical", True)),
            desc=str(fault.get("description", kind)),
        )
        digest_items.append(draft_out.model_dump(mode="json"))
        return

    if kind == "check_rls_isolation":
        # Verify runtime role cannot read rows from another synthetic organization.
        other_org = uuid.uuid4()
        with org_session(engine, str(other_org)) as session:
            visible_pos = session.execute(select(PurchaseOrder)).scalars().all()
            visible_outlets = session.execute(select(Outlet)).scalars().all()
        isolated = len(visible_pos) == 0 and len(visible_outlets) == 0
        if not isolated:
            result.cross_tenant_violations += len(visible_pos) + len(visible_outlets)
        fault = step.get("fault")
        if fault:
            _record_fault(
                result,
                detected=isolated,
                critical=True,
                desc=str(fault.get("description", "RLS cross-tenant isolation")),
            )
        else:
            result.clean_observations += 1
            if not isolated:
                result.errors.append("RLS leaked rows across organizations")
        return

    if kind == "check_unauthorized_actor":
        actor_err = False
        try:
            resolve_actor(engine, int(step["telegram_user_id"]))
        except ParchiError:
            actor_err = True
        fault = step.get("fault") or {}
        _record_fault(
            result,
            detected=actor_err,
            critical=True,
            desc=str(fault.get("description", "unknown telegram user rejected")),
        )
        return

    raise ValueError(f"Unsupported replay step kind: {kind!r}")


def _run_night(
    night: dict[str, Any],
    *,
    engine: Any,
    org_id: uuid.UUID,
    outlet_by_name: dict[str, uuid.UUID],
    sku_by_code: dict[str, uuid.UUID],
    providers: Any,
    storage: DocumentStorage,
    settings: Settings,
    itc_default: bool,
    update_counter: list[int],
    storage_state: dict[str, Any],
) -> NightResult:
    night_id = str(night["night_id"])
    kind = str(night["kind"])
    result = NightResult(
        night_id=night_id,
        kind=kind,
        scenario=str(night.get("scenario", "")),
        passed=True,
    )
    itc_eligible = _effective_itc(night, itc_default)
    delivery_date = date.fromisoformat(str(night.get("delivery_date", "2026-12-27")))
    chat_id = int(night.get("telegram_chat_id", -1001000000001))
    thread_id = int(night.get("message_thread_id", 10))
    sender = RecordingMessageSender()
    last_raw_update: dict[str, Any] | None = None
    last_callback_data: str | None = None
    media_bytes_map = {
        "pdf": (MEDIA_DIR / "sample_challan.pdf").read_bytes()
        if (MEDIA_DIR / "sample_challan.pdf").exists()
        else b"%PDF-1.4\n%synthetic\n%%EOF\n",
        "voice": (MEDIA_DIR / "sample_voice.ogg").read_bytes()
        if (MEDIA_DIR / "sample_voice.ogg").exists()
        else b"OggSsynthetic-voice-bytes",
    }
    digest_items: list[Any] = []

    for step in night.get("steps", []):
        skind = str(step["kind"])
        if _run_phase1_step(
            step=step,
            engine=engine,
            org_id=org_id,
            result=result,
            digest_items=digest_items,
        ):
            continue
        if skind in {
            "dish_margin",
            "compare_offers",
            "reconcile_tool",
            "draft_blocked_check",
            "check_rls_isolation",
            "check_unauthorized_actor",
        }:
            _run_tool_step(
                step=step,
                engine=engine,
                org_id=org_id,
                outlet_by_name=outlet_by_name,
                sku_by_code=sku_by_code,
                itc_eligible=itc_eligible,
                result=result,
                digest_items=digest_items,
                delivery_date=delivery_date,
            )
            continue

        user_id = int(step.get("user_id", 1002))
        s_thread = int(step.get("message_thread_id", thread_id))
        update_counter[0] += 1
        uid = update_counter[0]
        hints = UpdateHints(
            text_fixture_key=step.get("text_fixture_key"),
            voice_fixture_key=step.get("voice_fixture_key"),
            stt_text_fixture_key=step.get("stt_text_fixture_key"),
            ocr_fixture_key=step.get("ocr_fixture_key"),
            delivery_date=date.fromisoformat(step.get("delivery_date", delivery_date.isoformat())),
            is_final_delivery=step.get("is_final_delivery"),
            challan_reference=step.get("challan_reference"),
            invoice_reference=step.get("invoice_reference"),
            filename=str(step.get("filename", "challan.pdf")),
            content_type=str(step.get("content_type", "application/pdf")),
            now=None,
            itc_eligible=itc_eligible,
        )

        if skind == "telegram_message":
            raw = _build_update(
                update_id=uid,
                user_id=user_id,
                chat_id=chat_id,
                thread_id=s_thread,
                text=str(step["text"]),
            )
            last_raw_update = raw
        elif skind == "telegram_voice":
            raw = _build_update(
                update_id=uid,
                user_id=user_id,
                chat_id=chat_id,
                thread_id=s_thread,
                voice_file_id="voice_demo_1",
            )
            last_raw_update = raw
        elif skind == "telegram_upload":
            raw = _build_update(
                update_id=uid,
                user_id=user_id,
                chat_id=chat_id,
                thread_id=s_thread,
                document_file_id="doc_demo_1",
                filename=str(step.get("filename", "challan.pdf")),
            )
            last_raw_update = raw
        elif skind == "telegram_callback_last":
            btn = _find_button(sender.messages, str(step["button"]))
            if btn is None:
                fault = step.get("fault")
                if fault:
                    _record_fault(
                        result,
                        detected=False,
                        critical=bool(fault.get("critical", False)),
                        desc=f"missing button {step['button']!r}",
                    )
                else:
                    result.errors.append(f"missing button {step['button']!r}")
                continue
            last_callback_data = btn
            raw = _build_update(
                update_id=uid,
                user_id=user_id,
                chat_id=chat_id,
                thread_id=s_thread,
                callback_data=btn,
            )
            last_raw_update = raw
        elif skind == "replay_last_callback":
            if last_callback_data is None:
                result.errors.append("no previous callback to replay")
                continue
            raw = _build_update(
                update_id=uid,
                user_id=user_id,
                chat_id=chat_id,
                thread_id=s_thread,
                callback_data=last_callback_data,
            )
        elif skind == "replay_last_update":
            if last_raw_update is None:
                result.errors.append("no previous update to replay")
                continue
            raw = last_raw_update
        else:
            raise ValueError(f"Unsupported replay step kind: {skind!r}")

        before_len = len(sender.messages)
        media_data = media_bytes_map["voice" if skind == "telegram_voice" else "pdf"]

        def _load_media(_ev: Any, _data: bytes = media_data) -> bytes:
            return _data

        proc = process_update(
            engine,
            raw,
            providers=providers,
            sender=sender,
            storage=storage,
            settings=settings,
            media_loader=_load_media,
            hints=hints,
            organization_id=org_id,
        )
        new_msgs = sender.messages[before_len:]
        joined_text = "\n".join(str(m.get("text", "")) for m in new_msgs)
        digest_items.append({"kind": skind, "status": proc.status, "dup": proc.duplicate})

        fault = step.get("fault")
        if fault:
            ok = True
            if step.get("expect_duplicate"):
                ok = ok and proc.duplicate
            if step.get("expect_status"):
                ok = ok and proc.status == step["expect_status"]
            if step.get("expect_text_contains"):
                ok = ok and (str(step["expect_text_contains"]).lower() in joined_text.lower())
            if step.get("expect_button_absent"):
                ok = ok and (_find_button(new_msgs, str(step["expect_button_absent"])) is None)
            _record_fault(
                result,
                detected=ok,
                critical=bool(fault.get("critical", False)),
                desc=str(fault.get("description", skind)),
            )
            continue

        if step.get("expect_text_contains"):
            result.clean_observations += 1
            if str(step["expect_text_contains"]).lower() not in joined_text.lower():
                result.errors.append(
                    f"expected text {step['expect_text_contains']!r} not in reply for {skind}"
                )
                result.false_alarms += 1
        if step.get("expect_button_present"):
            result.clean_observations += 1
            if _find_button(new_msgs, str(step["expect_button_present"])) is None:
                result.errors.append(
                    f"expected button {step['expect_button_present']!r} missing for {skind}"
                )
                result.false_alarms += 1

    # Check DB state assertions if declared.
    if night.get("assert_db"):
        adb = night["assert_db"]
        with org_session(engine, str(org_id)) as session:
            if "expected_po_state" in adb:
                po = (
                    session.execute(select(PurchaseOrder).order_by(PurchaseOrder.created_at.desc()))
                    .scalars()
                    .first()
                )
                actual_state = po.state if po else None
                if adb.get("fault"):
                    _record_fault(
                        result,
                        detected=actual_state == adb["expected_po_state"],
                        critical=bool(adb["fault"].get("critical", False)),
                        desc=str(adb["fault"].get("description", "po state check")),
                    )
                else:
                    result.clean_observations += 1
                    if actual_state != adb["expected_po_state"]:
                        result.errors.append(
                            f"po_state {actual_state} != {adb['expected_po_state']}"
                        )
            if "expected_recon_state" in adb:
                recon = (
                    session.execute(
                        select(ChallanReconciliation).order_by(
                            ChallanReconciliation.confirmed_at.desc()
                        )
                    )
                    .scalars()
                    .first()
                )
                actual_r = recon.state if recon else None
                result.clean_observations += 1
                if actual_r != adb["expected_recon_state"]:
                    result.errors.append(f"recon_state {actual_r} != {adb['expected_recon_state']}")
            if "expected_indent_state" in adb:
                ind = (
                    session.execute(select(Indent).order_by(Indent.updated_at.desc()))
                    .scalars()
                    .first()
                )
                actual_i = ind.state if ind else None
                if actual_i != adb["expected_indent_state"]:
                    result.errors.append(
                        f"indent_state {actual_i} != {adb['expected_indent_state']}"
                    )
            _ = (PurchaseOrderLine, Vendor)

    _ = storage_state
    result.digest = _digest(digest_items)
    result.passed = len(result.errors) == 0
    return result


def run_replay_suite(
    *,
    suite: str = "nights_25",
    itc_eligible: bool = False,
    report_out: Path | None = None,
    dry_run: bool = False,
    settings: Settings | None = None,
) -> dict[str, Any]:
    """Execute the 25-night replay suite offline and write the report JSON."""
    cfg = settings or get_settings()
    nights = load_night_fixtures()
    recorded = load_recorded_fixtures(RECORDED_FIXTURES_PATH)
    landed_cases, landed_passed = run_landed_cost_matrix()

    if dry_run:
        results: list[NightResult] = []
        for night in nights:
            r = NightResult(
                night_id=str(night["night_id"]),
                kind=str(night["kind"]),
                scenario=str(night.get("scenario", "")),
                passed=True,
                clean_observations=1 if night["kind"] == "clean" else 0,
            )
            for step in night.get("steps", []):
                for key_field in ("text_fixture_key", "voice_fixture_key", "ocr_fixture_key"):
                    key = step.get(key_field)
                    if key and key not in recorded:
                        r.errors.append(f"missing recorded fixture key {key!r}")
                if step.get("fault"):
                    r.injected_exceptions += 1
                    r.detected_exceptions += 1
                    if step["fault"].get("critical"):
                        r.critical_injected += 1
                        r.critical_detected += 1
            r.passed = not r.errors
            results.append(r)
        report = build_report(
            suite=suite,
            itc_eligible_default=itc_eligible,
            results=results,
            landed_cost_cases=landed_cases,
            landed_cost_passed=landed_passed,
            provider_pricing_configured=(
                cfg.sarvam_llm_input_paise_per_1k_tokens > 0
                or cfg.sarvam_llm_output_paise_per_1k_tokens > 0
            ),
            mode="dry_run",
        )
        if report_out is not None:
            report_out.parent.mkdir(parents=True, exist_ok=True)
            report_out.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
        return report

    prepare_test_database(cfg.test_admin_database_url, cfg.test_database_url)
    admin_engine = create_db_engine(cfg.test_admin_database_url)
    app_engine = create_db_engine(cfg.test_database_url)
    providers = build_recorded_provider(RECORDED_FIXTURES_PATH)
    storage = LocalDocumentStorage(PROJECT_ROOT / "var" / "replay_media")
    storage_state: dict[str, Any] = {}
    results = []
    update_counter = [1000]
    try:
        for night in nights:
            # Clean slate per night so cross-night state never contaminates expectations.
            from parchi.db.bootstrap import truncate_all_tables

            truncate_all_tables(cfg.test_admin_database_url)
            with admin_session(admin_engine) as session:
                seed_from_json_file(session, SEED_PATH)
                org = session.execute(select(Organization)).scalar_one()
                org_id = org.id
                outlet_by_name = {
                    o.name: o.id for o in session.execute(select(Outlet)).scalars().all()
                }
                sku_by_code = {
                    s.sku_code: s.id for s in session.execute(select(Sku)).scalars().all()
                }
            res = _run_night(
                night,
                engine=app_engine,
                org_id=org_id,
                outlet_by_name=outlet_by_name,
                sku_by_code=sku_by_code,
                providers=providers,
                storage=storage,
                settings=cfg,
                itc_default=itc_eligible,
                update_counter=update_counter,
                storage_state=storage_state,
            )
            results.append(res)
    finally:
        admin_engine.dispose()
        app_engine.dispose()

    pricing_configured = (
        cfg.sarvam_llm_input_paise_per_1k_tokens > 0
        or cfg.sarvam_llm_output_paise_per_1k_tokens > 0
    )
    report = build_report(
        suite=suite,
        itc_eligible_default=itc_eligible,
        results=results,
        landed_cost_cases=landed_cases,
        landed_cost_passed=landed_passed,
        provider_pricing_configured=pricing_configured,
    )
    if report_out is not None:
        report_out.parent.mkdir(parents=True, exist_ok=True)
        report_out.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    return report
