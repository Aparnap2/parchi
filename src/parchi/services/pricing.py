"""Deterministic vendor pricing, split-basket recalculation and PO creation."""

from __future__ import annotations

import uuid
from dataclasses import dataclass, replace
from datetime import date, datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from parchi.config import get_tax_registry, get_units_registry
from parchi.db.models import (
    Indent,
    IndentLine,
    Outlet,
    PurchaseOrder,
    PurchaseOrderLine,
    PurchaseOrderVersion,
    Sku,
    SkuPack,
    Vendor,
)
from parchi.domain.money import apply_bps
from parchi.domain.records import RateCardRecord
from parchi.domain.state import validate_po_transition
from parchi.errors import ConflictError, NotFoundError, ValidationError
from parchi.services.audit import append_audit
from parchi.services.auth import Actor, require_permission
from parchi.services.catalog import load_rate_cards
from parchi.tools import get_vendor_offers as offers_tool
from parchi.tools.schemas import (
    GetVendorOffersInput,
    GetVendorOffersOutput,
    OfferBasket,
    OfferRequestItem,
    VendorOffer,
)


@dataclass(frozen=True)
class PricingResult:
    status: str
    offers: tuple[VendorOffer, ...]
    warnings: tuple[str, ...]


@dataclass(frozen=True)
class SplitVendorGroup:
    vendor_id: str
    vendor_name: str
    is_stale: bool
    sku_ids: tuple[str, ...]
    basket: OfferBasket


@dataclass(frozen=True)
class SplitBasket:
    groups: tuple[SplitVendorGroup, ...]
    taxable_total_paise: int
    gst_total_paise: int
    recoverable_tax_paise: int
    gross_cash_cost_paise: int
    economic_landed_cost_paise: int
    delivery_fee_paise: int
    minimum_order_shortfall_paise: int
    warnings: tuple[str, ...]


def _apply_itc_override(
    cards: list[RateCardRecord], itc_eligible: bool | None
) -> list[RateCardRecord]:
    """Replay flag: ``False`` forces all input GST to non-recoverable."""
    if itc_eligible is None or itc_eligible:
        return cards
    return [
        replace(
            card,
            lines=tuple(replace(line, itc_status="ineligible") for line in card.lines),
        )
        for card in cards
    ]


def build_offer_request(
    lines: list[IndentLine],
    sku_units: dict[uuid.UUID, str],
    outlet_id: uuid.UUID,
    delivery_date: date,
) -> GetVendorOffersInput:
    merged: dict[tuple[str, str], Decimal] = {}
    for line in lines:
        if line.resolution_status != "resolved" or line.sku_id is None or line.pack_id is None:
            raise ValidationError("All indent lines must be resolved before pricing")
        if line.resolved_base_quantity is None:
            raise ValidationError("Resolved indent line is missing base quantity")
        key = (str(line.sku_id), str(line.pack_id))
        merged[key] = merged.get(key, Decimal(0)) + Decimal(line.resolved_base_quantity)
    items: list[OfferRequestItem] = []
    for (sku_id, pack_id), qty in merged.items():
        sku_uuid = uuid.UUID(sku_id)
        items.append(
            OfferRequestItem(
                sku_id=sku_id,
                requested_base_qty=float(qty),
                base_unit=sku_units[sku_uuid],
                allowed_pack_ids=[pack_id],
            )
        )
    if not items:
        raise ValidationError("Cannot price an empty indent")
    return GetVendorOffersInput(
        outlet_id=str(outlet_id),
        delivery_date=delivery_date,
        basket_mode="same_vendor",
        items=items,
    )


def _sku_units(session: Session, sku_ids: set[uuid.UUID]) -> dict[uuid.UUID, str]:
    skus = session.execute(select(Sku).where(Sku.id.in_(sku_ids))).scalars().all()
    return {sku.id: sku.base_unit for sku in skus}


def price_indent(
    session: Session,
    *,
    indent: Indent,
    outlet: Outlet,
    delivery_date: date,
    itc_eligible: bool | None = None,
) -> tuple[PricingResult, GetVendorOffersInput]:
    lines = list(
        session.execute(
            select(IndentLine)
            .where(IndentLine.indent_id == indent.id)
            .order_by(IndentLine.line_sequence)
        )
        .scalars()
        .all()
    )
    sku_ids = {line.sku_id for line in lines if line.sku_id is not None}
    units = _sku_units(session, sku_ids)
    request = build_offer_request(lines, units, outlet.id, delivery_date)
    cards = _apply_itc_override(load_rate_cards(session, indent.organization_id), itc_eligible)
    result: GetVendorOffersOutput = offers_tool(
        request,
        cards,
        outlet_state_code=outlet.state_code,
        tax_registry=get_tax_registry(),
        units_registry=get_units_registry(),
    )
    return (
        PricingResult(
            status=result.status,
            offers=tuple(result.offers),
            warnings=tuple(result.warnings),
        ),
        request,
    )


def _single_item_request(
    request: GetVendorOffersInput, item: OfferRequestItem
) -> GetVendorOffersInput:
    return GetVendorOffersInput(
        outlet_id=request.outlet_id,
        delivery_date=request.delivery_date,
        delivery_slot=request.delivery_slot,
        basket_mode="same_vendor",
        items=[item],
    )


def _offer_preferred(offer: VendorOffer) -> tuple[bool, bool, int, int, str, str]:
    return (
        offer.is_stale,
        not offer.covers_all_items,
        offer.basket.economic_landed_cost_paise,
        offer.basket.gross_cash_cost_paise,
        offer.vendor_name,
        offer.vendor_id,
    )


def offer_for_vendor_items(
    session: Session,
    *,
    organization_id: uuid.UUID,
    outlet_id: uuid.UUID,
    outlet_state_code: str | None,
    delivery_date: date,
    items: list[OfferRequestItem],
    vendor_id: str,
    itc_eligible: bool | None = None,
) -> VendorOffer | None:
    """Recompute a single vendor's basket after a split/reduced item list (EC-23..25)."""
    if not items:
        return None
    request = GetVendorOffersInput(
        outlet_id=str(outlet_id),
        delivery_date=delivery_date,
        basket_mode="allow_split",
        items=items,
    )
    cards = _apply_itc_override(load_rate_cards(session, organization_id), itc_eligible)
    result = offers_tool(
        request,
        cards,
        outlet_state_code=outlet_state_code,
        tax_registry=get_tax_registry(),
        units_registry=get_units_registry(),
    )
    return next(
        (
            offer
            for offer in result.offers
            if offer.vendor_id == vendor_id and offer.covers_all_items
        ),
        None,
    )


def split_basket_items(
    request: GetVendorOffersInput, sku_ids: tuple[str, ...]
) -> list[OfferRequestItem]:
    wanted = set(sku_ids)
    return [item for item in request.items if item.sku_id in wanted]


def price_split_basket(
    session: Session,
    *,
    indent: Indent,
    outlet: Outlet,
    delivery_date: date,
    itc_eligible: bool | None = None,
) -> SplitBasket:
    """Select the cheapest valid vendor per item and recalculate each basket.

    Delivery fees/minimum-order shortfalls are recalculated on the reduced
    basket after every split (EC-23..25). Missing minimum orders are reported
    as shortfalls, never fixed by inserting unwanted items.
    """
    lines = list(
        session.execute(
            select(IndentLine)
            .where(IndentLine.indent_id == indent.id)
            .order_by(IndentLine.line_sequence)
        )
        .scalars()
        .all()
    )
    sku_ids = {line.sku_id for line in lines if line.sku_id is not None}
    units = _sku_units(session, sku_ids)
    full_request = build_offer_request(lines, units, outlet.id, delivery_date)
    cards = _apply_itc_override(load_rate_cards(session, indent.organization_id), itc_eligible)

    def run(req: GetVendorOffersInput) -> GetVendorOffersOutput:
        return offers_tool(
            req,
            cards,
            outlet_state_code=outlet.state_code,
            tax_registry=get_tax_registry(),
            units_registry=get_units_registry(),
        )

    assignments: dict[str, list[OfferRequestItem]] = {}
    warnings: list[str] = []
    for item in full_request.items:
        result = run(_single_item_request(full_request, item))
        warnings.extend(result.warnings)
        complete = [offer for offer in result.offers if offer.covers_all_items]
        if not complete:
            raise ConflictError(f"No vendor offers item {item.sku_id}")
        best = sorted(complete, key=_offer_preferred)[0]
        assignments.setdefault(best.vendor_id, []).append(item)

    groups: list[SplitVendorGroup] = []
    totals = {
        "taxable": 0,
        "gst": 0,
        "recoverable": 0,
        "gross": 0,
        "economic": 0,
        "delivery": 0,
        "shortfall": 0,
    }
    for vendor_id, items in sorted(assignments.items()):
        reduced = GetVendorOffersInput(
            outlet_id=full_request.outlet_id,
            delivery_date=full_request.delivery_date,
            basket_mode="allow_split",
            items=items,
        )
        result = run(reduced)
        warnings.extend(result.warnings)
        vendor_offer = next((o for o in result.offers if o.vendor_id == vendor_id), None)
        if vendor_offer is None:
            raise ConflictError(f"Vendor {vendor_id} no longer offers assigned items")
        basket = vendor_offer.basket
        totals["taxable"] += basket.taxable_total_paise
        totals["gst"] += basket.gst_total_paise
        totals["recoverable"] += basket.recoverable_tax_paise
        totals["gross"] += basket.gross_cash_cost_paise
        totals["economic"] += basket.economic_landed_cost_paise
        totals["delivery"] += basket.delivery_fee_paise
        totals["shortfall"] += basket.minimum_order_shortfall_paise
        groups.append(
            SplitVendorGroup(
                vendor_id=vendor_id,
                vendor_name=vendor_offer.vendor_name,
                is_stale=vendor_offer.is_stale,
                sku_ids=tuple(sorted(item.sku_id for item in items)),
                basket=basket,
            )
        )
    return SplitBasket(
        groups=tuple(groups),
        taxable_total_paise=totals["taxable"],
        gst_total_paise=totals["gst"],
        recoverable_tax_paise=totals["recoverable"],
        gross_cash_cost_paise=totals["gross"],
        economic_landed_cost_paise=totals["economic"],
        delivery_fee_paise=totals["delivery"],
        minimum_order_shortfall_paise=totals["shortfall"],
        warnings=tuple(dict.fromkeys(warnings)),
    )


def _next_po_number(session: Session, outlet: Outlet, business_date: date) -> str:
    prefix = "".join(part[0] for part in outlet.name.split() if part)[:3].upper() or "OUT"
    stamp = business_date.strftime("%Y%m%d")
    count = session.execute(
        select(func.count(PurchaseOrder.id)).where(
            PurchaseOrder.organization_id == outlet.organization_id,
            PurchaseOrder.outlet_id == outlet.id,
            PurchaseOrder.business_date == business_date,
        )
    ).scalar_one()
    return f"{prefix}-{stamp}-{int(count) + 1:03d}"


def po_snapshot(session: Session, po: PurchaseOrder) -> dict[str, Any]:
    outlet = session.get(Outlet, po.outlet_id)
    vendor = session.get(Vendor, po.vendor_id)
    lines = (
        session.execute(
            select(PurchaseOrderLine)
            .where(PurchaseOrderLine.purchase_order_id == po.id)
            .order_by(PurchaseOrderLine.id)
        )
        .scalars()
        .all()
    )
    line_payload: list[dict[str, Any]] = []
    for line in lines:
        sku = session.get(Sku, line.sku_id)
        pack = session.get(SkuPack, line.pack_id)
        line_payload.append(
            {
                "po_line_id": str(line.id),
                "sku_code": sku.sku_code if sku else "",
                "sku_name": sku.canonical_name if sku else "",
                "pack_label": pack.pack_label if pack else "",
                "ordered_pack_count": line.ordered_pack_count,
                "ordered_base_qty": str(line.ordered_base_qty),
                "unit_rate_paise": line.unit_rate_paise,
                "taxable_value_paise": line.taxable_value_paise,
                "gst_rate_bps": line.gst_rate_bps,
                "itc_status": line.itc_status,
                "line_total_paise": line.line_total_paise,
            }
        )
    return {
        "purchase_order_id": str(po.id),
        "po_number": po.po_number,
        "business_date": po.business_date.isoformat(),
        "delivery_date": po.delivery_date.isoformat(),
        "delivery_slot": po.delivery_slot,
        "state": po.state,
        "version": po.version,
        "approved_version": po.approved_version,
        "outlet": {
            "id": str(po.outlet_id),
            "name": outlet.name if outlet else "",
            "state_code": outlet.state_code if outlet else None,
            "gstin": outlet.gstin if outlet else None,
        },
        "vendor": {
            "id": str(po.vendor_id),
            "name": vendor.vendor_name if vendor else "",
            "state_code": vendor.state_code if vendor else None,
            "gstin": vendor.gstin if vendor else None,
        },
        "gross_cash_paise": po.gross_cash_paise,
        "economic_cost_paise": po.economic_cost_paise,
        "delivery_fee_paise": po.delivery_fee_paise,
        "currency": po.currency,
        "lines": line_payload,
    }


def save_po_snapshot(
    session: Session, po: PurchaseOrder, *, actor: Actor | None, reason: str
) -> PurchaseOrderVersion:
    snapshot = po_snapshot(session, po)
    version = PurchaseOrderVersion(
        organization_id=po.organization_id,
        purchase_order_id=po.id,
        version=po.version,
        snapshot_json=snapshot,
        created_by=actor.user_id if actor else None,
        change_reason=reason,
    )
    session.add(version)
    session.flush()
    return version


def _add_po_lines_from_offer(
    session: Session,
    po: PurchaseOrder,
    offer: VendorOffer,
) -> list[PurchaseOrderLine]:
    created: list[PurchaseOrderLine] = []
    for offer_line in offer.lines:
        sku = session.get(Sku, uuid.UUID(offer_line.sku_id))
        pack = session.get(SkuPack, uuid.UUID(offer_line.pack_id))
        if sku is None or pack is None:
            raise NotFoundError("SKU or pack missing for offer line")
        pack_total = offer_line.unit_price_paise * offer_line.pack_count
        taxable = offer_line.taxable_value_paise
        if pack_total != taxable and offer_line.gst_rate_bps > 0 and pack_total > taxable:
            # GST-inclusive pack rate: cash price is the quoted pack total.
            line_total = pack_total
        else:
            # GST-exclusive pack rate: GST is rounded on taxable value.
            line_total = taxable + apply_bps(taxable, offer_line.gst_rate_bps)
        line = PurchaseOrderLine(
            organization_id=po.organization_id,
            purchase_order_id=po.id,
            sku_id=sku.id,
            pack_id=pack.id,
            requested_base_qty=Decimal(str(offer_line.delivered_base_qty)),
            ordered_pack_count=offer_line.pack_count,
            ordered_base_qty=Decimal(str(offer_line.delivered_base_qty)),
            unit_rate_paise=offer_line.unit_price_paise,
            taxable_value_paise=taxable,
            gst_rate_bps=offer_line.gst_rate_bps,
            itc_status=offer_line.itc_status,
            line_total_paise=line_total,
        )
        session.add(line)
        created.append(line)
    session.flush()
    return created


def create_po_from_offer(
    session: Session,
    *,
    actor: Actor,
    outlet: Outlet,
    offer: VendorOffer,
    indent_id: uuid.UUID | None,
    business_date: date,
    delivery_date: date,
    delivery_slot: str | None = None,
) -> PurchaseOrder:
    """Create a pending-approval PO from an explicitly selected vendor offer."""
    require_permission(actor, "submit_indent")
    if not offer.covers_all_items:
        raise ConflictError("Selected vendor offer does not cover all requested items")
    vendor = session.get(Vendor, uuid.UUID(offer.vendor_id))
    if vendor is None:
        raise NotFoundError("Vendor not found")
    po_number = _next_po_number(session, outlet, business_date)
    po = PurchaseOrder(
        organization_id=actor.organization_id,
        outlet_id=outlet.id,
        vendor_id=vendor.id,
        indent_id=indent_id,
        po_number=po_number,
        business_date=business_date,
        delivery_date=delivery_date,
        delivery_slot=delivery_slot,
        state="DRAFT",
        version=1,
        gross_cash_paise=offer.basket.gross_cash_cost_paise,
        economic_cost_paise=offer.basket.economic_landed_cost_paise,
        delivery_fee_paise=offer.basket.delivery_fee_paise,
    )
    session.add(po)
    session.flush()
    validate_po_transition(po.state, "PENDING_OWNER_APPROVAL")
    po.state = "PENDING_OWNER_APPROVAL"
    _add_po_lines_from_offer(session, po, offer)
    session.flush()
    save_po_snapshot(session, po, actor=actor, reason="created")
    append_audit(
        session,
        organization_id=po.organization_id,
        outlet_id=po.outlet_id,
        actor_user_id=actor.user_id,
        entity_type="purchase_order",
        entity_id=po.id,
        entity_version=po.version,
        action="po_created",
        after={"po_number": po.po_number, "vendor_id": str(po.vendor_id), "state": po.state},
    )
    if indent_id is not None:
        indent = session.get(Indent, indent_id)
        if indent is not None and indent.state in {"READY_FOR_PRICING", "COLLECTING"}:
            indent.state = "PRICED"
    return po


def revise_po_from_offer(
    session: Session,
    *,
    actor: Actor,
    po: PurchaseOrder,
    offer: VendorOffer,
    reason: str,
) -> PurchaseOrder:
    """Material PO change: new version, invalidated approval, old snapshot kept."""
    require_permission(actor, "submit_indent")
    if po.state in {"CLOSED", "CANCELLED", "REJECTED", "EXPIRED"}:
        raise ConflictError(f"Cannot revise a PO in state {po.state}")
    # Deliveries reference the current PO lines; revising after any delivery is
    # a different workflow and must not silently rewrite received history.
    from parchi.db.models import Delivery

    delivery_count = session.execute(
        select(func.count(Delivery.id)).where(Delivery.purchase_order_id == po.id)
    ).scalar_one()
    if delivery_count:
        raise ConflictError("Cannot revise a PO after deliveries have been recorded")
    validate_po_transition(po.state, "PENDING_OWNER_APPROVAL")
    old_version = po.version
    for line in (
        session.execute(
            select(PurchaseOrderLine).where(PurchaseOrderLine.purchase_order_id == po.id)
        )
        .scalars()
        .all()
    ):
        session.delete(line)
    session.flush()
    po.version = old_version + 1
    po.vendor_id = uuid.UUID(offer.vendor_id)
    po.state = "PENDING_OWNER_APPROVAL"
    po.gross_cash_paise = offer.basket.gross_cash_cost_paise
    po.economic_cost_paise = offer.basket.economic_landed_cost_paise
    po.delivery_fee_paise = offer.basket.delivery_fee_paise
    po.approved_at = None
    po.approved_by = None
    session.flush()
    _add_po_lines_from_offer(session, po, offer)
    save_po_snapshot(session, po, actor=actor, reason=reason)
    append_audit(
        session,
        organization_id=po.organization_id,
        outlet_id=po.outlet_id,
        actor_user_id=actor.user_id,
        entity_type="purchase_order",
        entity_id=po.id,
        entity_version=po.version,
        action="po_revised",
        before={"version": old_version, "approved_version": po.approved_version},
        after={"version": po.version, "state": po.state},
        reason=reason,
    )
    return po


def get_latest_offer(
    result: PricingResult, vendor_id: str | None = None, *, require_complete: bool = True
) -> VendorOffer | None:
    candidates = [
        offer
        for offer in result.offers
        if (vendor_id is None or offer.vendor_id == vendor_id)
        and (not require_complete or offer.covers_all_items)
    ]
    if not candidates:
        return None
    return sorted(candidates, key=_offer_preferred)[0]


def approved_snapshot(session: Session, po: PurchaseOrder, version: int) -> dict[str, Any] | None:
    row = session.execute(
        select(PurchaseOrderVersion).where(
            PurchaseOrderVersion.purchase_order_id == po.id,
            PurchaseOrderVersion.version == version,
        )
    ).scalar_one_or_none()
    return row.snapshot_json if row is not None else None


def vendor_from_snapshot(session: Session, po: PurchaseOrder) -> Vendor | None:
    return session.get(Vendor, po.vendor_id)


def outlet_from_snapshot(session: Session, po: PurchaseOrder) -> Outlet | None:
    return session.get(Outlet, po.outlet_id)


def format_datetime_ist(value: datetime, tz: str = "Asia/Kolkata") -> str:
    from zoneinfo import ZoneInfo

    return value.astimezone(ZoneInfo(tz)).strftime("%d-%b-%Y %I:%M %p IST")
