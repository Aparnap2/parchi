from __future__ import annotations

from dataclasses import replace
from decimal import Decimal

from parchi.domain.records import PoLineRecord
from parchi.tools.reconcile_challan import (
    ReconciliationContext,
    ReceivedPack,
    reconcile_challan,
)
from parchi.tools.schemas import ReconcileChallanInput, ReconcileLineInput

PO_LINE = PoLineRecord(
    id="po_line_onion",
    sku_id="sku_onion",
    pack_id="pack_onion_1kg",
    sku_name="Onion",
    pack_label="1 kg",
    pack_base_quantity=Decimal("1000"),
    pack_base_unit="g",
    ordered_pack_count=10,
    ordered_base_qty=Decimal("10000"),
    ordered_rate_paise=3000,
    gst_rate_bps=0,
    itc_status="ineligible",
)

PO_LINE_ALT = PoLineRecord(
    id="po_line_paneer",
    sku_id="sku_paneer",
    pack_id="pack_paneer_1kg",
    sku_name="Paneer",
    pack_label="1 kg",
    pack_base_quantity=Decimal("1000"),
    pack_base_unit="g",
    ordered_pack_count=5,
    ordered_base_qty=Decimal("5000"),
    ordered_rate_paise=40000,
    gst_rate_bps=500,
    itc_status="ineligible",
)

PACKS = {
    "pack_onion_1kg": ReceivedPack("pack_onion_1kg", "sku_onion", Decimal("1000"), "g"),
    "pack_paneer_1kg": ReceivedPack("pack_paneer_1kg", "sku_paneer", Decimal("1000"), "g"),
    "pack_paneer_5kg": ReceivedPack("pack_paneer_5kg", "sku_paneer", Decimal("5000"), "g"),
    "pack_wrong": ReceivedPack("pack_wrong", "sku_oil", Decimal("1000"), "ml"),
}


def _ctx(previous: dict[str, Decimal] | None = None) -> ReconciliationContext:
    return ReconciliationContext(
        po_lines=(PO_LINE,),
        received_packs=PACKS,
        previous_received=previous or {},
    )


def _rec_line(**overrides: object) -> ReconcileLineInput:
    base = {
        "po_line_id": "po_line_onion",
        "received_pack_id": "pack_onion_1kg",
        "pack_count": 8,
        "loose_base_qty": 0,
        "invoice_unit_rate_paise": 3000,
        "invoice_gst_rate_bps": 0,
        "evidence_confidence": 0.95,
        "human_confirmed": True,
        "source_line_text": "Onion 8 Kg",
    }
    base.update(overrides)
    return ReconcileLineInput(**base)  # type: ignore[arg-type]


def _req(lines: list[ReconcileLineInput], *, final: bool = True) -> ReconcileChallanInput:
    return ReconcileChallanInput(
        purchase_order_id="po_001",
        delivery_id="del_001",
        challan_reference="SF-1288",
        delivery_is_final=final,
        lines=lines,
    )


def test_confirmed_final_shortage_is_discrepancy_and_claimable(units_registry) -> None:
    out = reconcile_challan(
        _req([_rec_line()]), _ctx(), reconciliation_id="rec_001", units_registry=units_registry
    )
    assert out.status == "discrepancy"
    assert out.owner_review_required is True
    assert out.can_propose_credit_note_request is True
    line = out.lines[0]
    assert line.ordered_base_qty == 10000.0
    assert line.current_delivery_qty == 8000.0
    assert line.cumulative_received_qty == 8000.0
    assert line.remaining_qty == 2000.0
    assert line.quantity_variance == -2000.0
    assert line.variance_type == ["short"]
    assert line.price_variance_paise == 0


def test_unconfirmed_quantity_is_never_final_receipt(units_registry) -> None:
    out = reconcile_challan(
        _req([_rec_line(human_confirmed=False)]),
        _ctx(),
        reconciliation_id="rec_002",
        units_registry=units_registry,
    )
    assert out.status == "needs_confirmation"
    assert out.owner_review_required is True
    assert out.can_propose_credit_note_request is False
    line = out.lines[0]
    assert line.current_delivery_qty == 8000.0
    assert line.cumulative_received_qty == 0.0
    assert line.remaining_qty == 10000.0
    assert "unconfirmed" in line.variance_type
    assert "short" not in line.variance_type


def test_non_final_delivery_is_partial_not_shortage(units_registry) -> None:
    out = reconcile_challan(
        _req([_rec_line()], final=False),
        _ctx(),
        reconciliation_id="rec_003",
        units_registry=units_registry,
    )
    assert out.status == "partial_delivery"
    assert out.can_propose_credit_note_request is False
    line = out.lines[0]
    assert line.variance_type == []
    assert line.remaining_qty == 2000.0


def test_split_deliveries_use_cumulative_received(units_registry) -> None:
    # 8 kg previously confirmed, now final 2 kg delivery completes the order.
    out = reconcile_challan(
        _req([_rec_line(pack_count=2)]),
        _ctx(previous={"po_line_onion": Decimal("8000")}),
        reconciliation_id="rec_004",
        units_registry=units_registry,
    )
    assert out.status == "matched"
    assert out.owner_review_required is False
    assert out.can_propose_credit_note_request is False
    line = out.lines[0]
    assert line.current_delivery_qty == 2000.0
    assert line.cumulative_received_qty == 10000.0
    assert line.quantity_variance == 0.0
    assert line.variance_type == []


def test_second_split_delivery_with_final_shortage(units_registry) -> None:
    # 8 kg previously confirmed, then a final 1 kg delivery -> 1 kg confirmed short.
    out = reconcile_challan(
        _req([_rec_line(pack_count=1)]),
        _ctx(previous={"po_line_onion": Decimal("8000")}),
        reconciliation_id="rec_005",
        units_registry=units_registry,
    )
    assert out.status == "discrepancy"
    assert out.lines[0].cumulative_received_qty == 9000.0
    assert out.lines[0].variance_type == ["short"]


def test_price_and_gst_mismatch_reported_separately(units_registry) -> None:
    out = reconcile_challan(
        _req([_rec_line(pack_count=10, invoice_unit_rate_paise=3200, invoice_gst_rate_bps=500)]),
        _ctx(),
        reconciliation_id="rec_006",
        units_registry=units_registry,
    )
    assert out.status == "discrepancy"
    assert out.can_propose_credit_note_request is True
    line = out.lines[0]
    assert line.price_variance_paise == 2000  # (3200-3000)*10 packs
    assert "price_mismatch" in line.variance_type
    assert "gst_mismatch" in line.variance_type
    assert line.quantity_variance == 0.0


def test_missing_invoice_does_not_fabricate_price_variance(units_registry) -> None:
    out = reconcile_challan(
        _req(
            [
                _rec_line(
                    pack_count=10,
                    invoice_unit_rate_paise=None,
                    invoice_gst_rate_bps=None,
                )
            ]
        ),
        _ctx(),
        reconciliation_id="rec_007",
        units_registry=units_registry,
    )
    assert out.status == "matched"
    assert out.lines[0].price_variance_paise == 0
    assert out.lines[0].variance_type == []


def test_over_receipt_is_excess_and_requires_human_review(units_registry) -> None:
    out = reconcile_challan(
        _req([_rec_line(pack_count=12)]),
        _ctx(),
        reconciliation_id="rec_008",
        units_registry=units_registry,
    )
    assert out.status == "discrepancy"
    line = out.lines[0]
    assert line.quantity_variance == 2000.0
    assert line.variance_type == ["excess"]
    assert out.can_propose_credit_note_request is False


def test_missing_challan_item_is_shortage_on_final_delivery(units_registry) -> None:
    out = reconcile_challan(
        _req([], final=True),
        _ctx(previous={"po_line_onion": Decimal("8000")}),
        reconciliation_id="rec_009",
        units_registry=units_registry,
    )
    assert out.status == "discrepancy"
    assert out.can_propose_credit_note_request is True
    line = out.lines[0]
    assert line.current_delivery_qty == 0.0
    assert line.variance_type == ["short"]


def test_unit_mismatch_flags_different_received_pack(units_registry) -> None:
    ctx = ReconciliationContext(
        po_lines=(PO_LINE_ALT,),
        received_packs=PACKS,
        previous_received={},
    )
    out = reconcile_challan(
        _req(
            [
                ReconcileLineInput(
                    po_line_id="po_line_paneer",
                    received_pack_id="pack_paneer_5kg",
                    pack_count=1,
                    invoice_unit_rate_paise=199000,
                    human_confirmed=True,
                    evidence_confidence=0.9,
                )
            ]
        ),
        ctx,
        reconciliation_id="rec_010",
        units_registry=units_registry,
    )
    assert out.status == "discrepancy"
    line = out.lines[0]
    assert line.current_delivery_qty == 5000.0
    assert line.variance_type == ["unit_mismatch"]
    assert line.price_variance_paise == 0


def test_unknown_po_line_blocks_reconciliation(units_registry) -> None:
    out = reconcile_challan(
        _req([_rec_line(po_line_id="po_line_missing")]),
        _ctx(),
        reconciliation_id="rec_011",
        units_registry=units_registry,
    )
    assert out.status == "blocked"
    assert out.can_propose_credit_note_request is False
    assert out.owner_review_required is True


def test_wrong_sku_pack_blocks_reconciliation(units_registry) -> None:
    out = reconcile_challan(
        _req([_rec_line(received_pack_id="pack_wrong")]),
        _ctx(),
        reconciliation_id="rec_012",
        units_registry=units_registry,
    )
    assert out.status == "blocked"


def test_loose_base_quantity_adds_to_pack_quantity(units_registry) -> None:
    out = reconcile_challan(
        _req([_rec_line(pack_count=9, loose_base_qty=500)]),
        _ctx(),
        reconciliation_id="rec_013",
        units_registry=units_registry,
    )
    assert out.status in {"matched", "discrepancy"}
    assert out.lines[0].current_delivery_qty == 9500.0


def test_context_line_variants_keep_determinism(units_registry) -> None:
    ctx = _ctx()
    line = replace(ctx.po_lines[0], ordered_base_qty=Decimal("10000"))
    ctx2 = replace(ctx, po_lines=(line,))
    out_a = reconcile_challan(
        _req([_rec_line()]), ctx2, reconciliation_id="r", units_registry=units_registry
    )
    out_b = reconcile_challan(
        _req([_rec_line()]), ctx2, reconciliation_id="r", units_registry=units_registry
    )
    assert out_a.model_dump() == out_b.model_dump()
