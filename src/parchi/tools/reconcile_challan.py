"""Tool 4: deterministic challan reconciliation (PRD §5.6)."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from decimal import ROUND_HALF_UP, Decimal
from typing import Literal

from parchi.config import UnitsRegistry, get_units_registry
from parchi.domain.money import quantize_quantity
from parchi.domain.records import PoLineRecord
from parchi.domain.units import convert_quantity
from parchi.errors import ValidationError
from parchi.tools.schemas import (
    ReconcileChallanInput,
    ReconcileChallanOutput,
    ReconcileLineInput,
    ReconcileLineOutput,
    VarianceType,
)

CONFIDENCE_REVIEW_THRESHOLD = 0.85


@dataclass(frozen=True)
class ReceivedPack:
    id: str
    sku_id: str
    base_quantity: Decimal
    base_unit: str


@dataclass(frozen=True)
class ReconciliationContext:
    po_lines: tuple[PoLineRecord, ...]
    received_packs: Mapping[str, ReceivedPack]
    previous_received: Mapping[str, Decimal]
    confidence_threshold: float = CONFIDENCE_REVIEW_THRESHOLD


def _f(value: Decimal) -> float:
    return float(quantize_quantity(value))


def _blocked(reconciliation_id: str) -> ReconcileChallanOutput:
    return ReconcileChallanOutput(
        status="blocked",
        reconciliation_id=reconciliation_id,
        lines=[],
        owner_review_required=True,
        can_propose_credit_note_request=False,
    )


def reconcile_challan(
    request: ReconcileChallanInput,
    context: ReconciliationContext,
    *,
    reconciliation_id: str,
    units_registry: UnitsRegistry | None = None,
) -> ReconcileChallanOutput:
    """Compare confirmed current-delivery quantities/rates with the approved PO.

    Unconfirmed lines never count toward cumulative received quantities.
    Non-final deliveries never raise a final ``short`` variance; final
    shortages come only from human-confirmed cumulative quantities.
    """
    units = units_registry or get_units_registry()
    po_by_id = {line.id: line for line in context.po_lines}

    incoming_by_po_line: dict[str, ReconcileLineInput] = {}
    for incoming in request.lines:
        if incoming.po_line_id not in po_by_id:
            return _blocked(reconciliation_id)
        if incoming.po_line_id in incoming_by_po_line:
            return _blocked(reconciliation_id)
        incoming_by_po_line[incoming.po_line_id] = incoming

    output_lines: list[ReconcileLineOutput] = []
    any_unconfirmed = False
    any_variance = False
    any_remaining = False
    claimable_variance = False
    all_lines_confirmed = True

    for po_line in context.po_lines:
        rec = incoming_by_po_line.get(po_line.id)
        previous = quantize_quantity(context.previous_received.get(po_line.id, Decimal(0)))
        variances: list[VarianceType] = []
        confirmed = True
        price_variance_paise = 0
        current = Decimal(0)

        if rec is not None:
            received_pack = context.received_packs.get(rec.received_pack_id)
            if received_pack is None or received_pack.sku_id != po_line.sku_id:
                return _blocked(reconciliation_id)
            # Received quantity is computed from the configured pack definition.
            current = quantize_quantity(
                Decimal(str(rec.pack_count)) * received_pack.base_quantity
                + Decimal(str(rec.loose_base_qty))
            )
            # Convert to the PO pack's base unit when both are compatible.
            try:
                if received_pack.base_unit != po_line.pack_base_unit:
                    current = convert_quantity(
                        current, received_pack.base_unit, po_line.pack_base_unit, units
                    )
            except ValidationError:
                return _blocked(reconciliation_id)

            confirmed = bool(rec.human_confirmed)
            if not confirmed:
                any_unconfirmed = True
                all_lines_confirmed = False
                variances.append("unconfirmed")

            if rec.received_pack_id != po_line.pack_id:
                variances.append("unit_mismatch")
            elif rec.invoice_unit_rate_paise is not None:
                diff = rec.invoice_unit_rate_paise - po_line.ordered_rate_paise
                if diff != 0:
                    variances.append("price_mismatch")
                    billed_packs = (
                        Decimal(str(rec.pack_count))
                        if rec.pack_count > 0 and rec.loose_base_qty == 0
                        else (current / po_line.pack_base_quantity)
                    )
                    price_variance_paise = int(
                        (Decimal(diff) * billed_packs).quantize(
                            Decimal("1"), rounding=ROUND_HALF_UP
                        )
                    )
            if (
                rec.invoice_gst_rate_bps is not None
                and rec.invoice_gst_rate_bps != po_line.gst_rate_bps
            ):
                variances.append("gst_mismatch")

        counted_current = current if confirmed else Decimal(0)
        cumulative = quantize_quantity(previous + counted_current)
        remaining = max(Decimal(0), po_line.ordered_base_qty - cumulative)
        quantity_variance = quantize_quantity(cumulative - po_line.ordered_base_qty)

        if confirmed:
            if cumulative < po_line.ordered_base_qty:
                if request.delivery_is_final:
                    variances.append("short")
                    claimable_variance = True
                else:
                    any_remaining = True
            elif cumulative > po_line.ordered_base_qty:
                variances.append("excess")

        if "price_mismatch" in variances or "gst_mismatch" in variances:
            claimable_variance = True
        if variances:
            any_variance = True
        if remaining > 0:
            any_remaining = True

        # Preserve declaration order but remove duplicates.
        unique_variances = list(dict.fromkeys(variances))
        output_lines.append(
            ReconcileLineOutput(
                po_line_id=po_line.id,
                ordered_base_qty=_f(po_line.ordered_base_qty),
                current_delivery_qty=_f(current),
                cumulative_received_qty=_f(cumulative),
                remaining_qty=_f(remaining),
                quantity_variance=_f(quantity_variance),
                price_variance_paise=price_variance_paise,
                variance_type=unique_variances,
            )
        )

    status: Literal["matched", "discrepancy", "partial_delivery", "needs_confirmation", "blocked"]
    if any_unconfirmed:
        status = "needs_confirmation"
    elif any_variance:
        status = "discrepancy"
    elif not request.delivery_is_final and any_remaining:
        status = "partial_delivery"
    else:
        status = "matched"

    can_propose = bool(
        status == "discrepancy"
        and request.delivery_is_final
        and all_lines_confirmed
        and not any_unconfirmed
        and claimable_variance
    )
    owner_review_required = status in {"discrepancy", "needs_confirmation"}

    return ReconcileChallanOutput(
        status=status,
        reconciliation_id=reconciliation_id,
        lines=output_lines,
        owner_review_required=owner_review_required,
        can_propose_credit_note_request=can_propose,
    )
