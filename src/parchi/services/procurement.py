"""Vendor comparison, purchase-order creation, approval cards and post-approval revisions."""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal

from sqlalchemy.orm import Session

from parchi.config import Settings, get_settings
from parchi.db.models import Indent, Outlet, PurchaseOrder
from parchi.errors import ConflictError, NotFoundError, StaleApprovalError, ValidationError
from parchi.providers.factory import ProviderBundle, record_provider_usage
from parchi.services import indents as indent_service
from parchi.services.approvals import (
    ApprovalTokenSet,
    issue_approval_tokens,
)
from parchi.services.audit import append_audit, enqueue_outbox
from parchi.services.auth import Actor, require_permission
from parchi.services.pricing import (
    PricingResult,
    SplitBasket,
    create_po_from_offer,
    get_latest_offer,
    offer_for_vendor_items,
    price_indent,
    price_split_basket,
    revise_po_from_offer,
    split_basket_items,
)
from parchi.tools.schemas import GetVendorOffersInput, VendorOffer


@dataclass
class ProcurementRun:
    pricing: PricingResult
    split: SplitBasket
    orders: list[PurchaseOrder] = field(default_factory=list)
    offers: list[VendorOffer] = field(default_factory=list)
    tokens: list[ApprovalTokenSet] = field(default_factory=list)


def _enqueue_offer_summary(
    session: Session,
    *,
    indent: Indent,
    outlet: Outlet,
    pricing: PricingResult,
    chat_id: int | None,
    thread_id: int | None,
    selected_vendor: str | None = None,
) -> None:
    if chat_id is None:
        return
    lines = ["VENDOR COMPARISON", "", f"Outlet: {outlet.name}", ""]
    for offer in sorted(
        pricing.offers,
        key=lambda o: (o.is_stale, not o.covers_all_items, o.basket.economic_landed_cost_paise),
    ):
        basket = offer.basket
        stale = " [STALE]" if offer.is_stale else ""
        coverage = "" if offer.covers_all_items else " [DOES NOT COVER ALL ITEMS]"
        lines.append(
            f"{offer.vendor_name}{stale}{coverage}: cash "
            f"₹{basket.gross_cash_cost_paise / 100:.2f}, economic landed "
            f"₹{basket.economic_landed_cost_paise / 100:.2f}, "
            f"delivery ₹{basket.delivery_fee_paise / 100:.2f}"
        )
    if selected_vendor:
        lines.extend(["", f"Selected vendor for approval: {selected_vendor}"])
    lines.extend(
        [
            "",
            "Gross cash cost and economic landed cost are shown separately.",
            "Unknown ITC is never treated as recoverable.",
            "Owner authorization required before any vendor communication.",
        ]
    )
    enqueue_outbox(
        session,
        organization_id=indent.organization_id,
        idempotency_key=f"indent:{indent.id}:offers:v{indent.current_version}",
        telegram_chat_id=chat_id,
        message_thread_id=thread_id,
        payload={"text": "\n".join(lines)},
    )


def create_orders_from_pricing(
    session: Session,
    *,
    actor: Actor,
    indent: Indent,
    outlet: Outlet,
    delivery_date: date,
    pricing: PricingResult,
    split: SplitBasket,
    request: GetVendorOffersInput,
    vendor_id: str | None = None,
    itc_eligible: bool | None = None,
    chat_id: int | None = None,
    thread_id: int | None = None,
    settings: Settings | None = None,
) -> ProcurementRun:
    """Create pending-approval PO(s); never sends anything to a vendor."""
    require_permission(actor, "submit_indent")
    run = ProcurementRun(pricing=pricing, split=split)
    selected_label: str | None = None
    if vendor_id is not None:
        chosen = get_latest_offer(pricing, vendor_id)
        if chosen is None:
            raise ConflictError(f"Vendor {vendor_id} has no complete valid offer")
        run.offers.append(chosen)
        selected_label = chosen.vendor_name
    else:
        complete = [offer for offer in pricing.offers if offer.covers_all_items]
        chosen_best = get_latest_offer(pricing)
        if complete and chosen_best is not None:
            run.offers.append(chosen_best)
            selected_label = chosen_best.vendor_name
        else:
            # No single vendor covers the basket: create one PO per split group
            # only after recomputing each reduced basket's fees/minimums.
            for group in split.groups:
                items = split_basket_items(request, group.sku_ids)
                offer = offer_for_vendor_items(
                    session,
                    organization_id=indent.organization_id,
                    outlet_id=outlet.id,
                    outlet_state_code=outlet.state_code,
                    delivery_date=delivery_date,
                    items=items,
                    vendor_id=group.vendor_id,
                    itc_eligible=itc_eligible,
                )
                if offer is None:
                    raise ConflictError("Split vendor offer disappeared during recalculation")
                run.offers.append(offer)

    for offer in run.offers:
        po = create_po_from_offer(
            session,
            actor=actor,
            outlet=outlet,
            offer=offer,
            indent_id=indent.id,
            business_date=indent.business_date,
            delivery_date=delivery_date,
        )
        run.orders.append(po)
        if chat_id is not None:
            token_set = issue_approval_tokens(session, po=po, chat_id=chat_id, thread_id=thread_id)
        else:
            token_set = issue_approval_tokens(session, po=po)
        run.tokens.append(token_set)
    indent.state = "PRICED"
    session.flush()
    append_audit(
        session,
        organization_id=indent.organization_id,
        outlet_id=outlet.id,
        actor_user_id=actor.user_id,
        entity_type="indent",
        entity_id=indent.id,
        entity_version=indent.current_version,
        action="vendor_comparison_completed",
        after={
            "offer_count": len(pricing.offers),
            "selected_vendors": [offer.vendor_id for offer in run.offers],
            "po_ids": [str(po.id) for po in run.orders],
            "split_delivery_fee_paise": split.delivery_fee_paise,
        },
    )
    _enqueue_offer_summary(
        session,
        indent=indent,
        outlet=outlet,
        pricing=pricing,
        chat_id=chat_id,
        thread_id=thread_id,
        selected_vendor=selected_label,
    )
    _ = settings or get_settings()
    return run


def compare_and_create_orders(
    session: Session,
    *,
    actor: Actor,
    indent: Indent,
    outlet: Outlet,
    delivery_date: date,
    vendor_id: str | None = None,
    itc_eligible: bool | None = None,
    chat_id: int | None = None,
    thread_id: int | None = None,
) -> ProcurementRun:
    pricing, request = price_indent(
        session,
        indent=indent,
        outlet=outlet,
        delivery_date=delivery_date,
        itc_eligible=itc_eligible,
    )
    if pricing.status == "needs_pack_resolution":
        raise ConflictError("Indent has unresolved packs; clarify before pricing")
    if pricing.status != "ok":
        raise ConflictError("No valid vendor offers for this indent")
    split = price_split_basket(
        session,
        indent=indent,
        outlet=outlet,
        delivery_date=delivery_date,
        itc_eligible=itc_eligible,
    )
    return create_orders_from_pricing(
        session,
        actor=actor,
        indent=indent,
        outlet=outlet,
        delivery_date=delivery_date,
        pricing=pricing,
        split=split,
        request=request,
        vendor_id=vendor_id,
        itc_eligible=itc_eligible,
        chat_id=chat_id,
        thread_id=thread_id,
    )


def revise_order_from_text(
    session: Session,
    *,
    actor: Actor,
    po: PurchaseOrder,
    text: str,
    providers: ProviderBundle,
    fixture_key: str | None = None,
    delivery_date: date | None = None,
    itc_eligible: bool | None = None,
    chat_id: int | None = None,
    thread_id: int | None = None,
    settings: Settings | None = None,
) -> tuple[PurchaseOrder, Indent, ApprovalTokenSet]:
    """Post-approval chef edit: new indent revision, new PO version, old approval void.

    The old callback tokens remain unconsumed but are bound to the previous
    version, so attempting to use them raises ``StaleApprovalError`` (FR-32).
    """
    require_permission(actor, "submit_indent")
    if po.organization_id != actor.organization_id:
        raise NotFoundError("Purchase order not found")
    if po.indent_id is None:
        raise ConflictError("Purchase order has no linked indent to revise")
    indent = session.get(Indent, po.indent_id)
    if indent is None:
        raise NotFoundError("Linked indent not found")
    outlet = session.get(Outlet, po.outlet_id)
    if outlet is None:
        raise NotFoundError("Outlet not found")
    cfg = settings or get_settings()
    cleaned = text.strip()
    parsed = providers.llm.parse_intent(
        fixture_key=fixture_key or f"message:{cleaned.lower()}",
        text=cleaned,
        language="mixed",
        revision=True,
    )
    if parsed.usage is not None:
        record_provider_usage(
            session,
            organization_id=actor.organization_id,
            outlet_id=outlet.id,
            usage=parsed.usage,
            settings=cfg,
        )
    items = [
        indent_service.ParsedIntentItem(
            raw_text=item.raw_text or cleaned,
            query=item.query,
            quantity=Decimal(str(item.quantity)) if item.quantity is not None else None,
            unit=item.unit,
            pack_hint=item.pack_hint,
            category=item.category,
        )
        for item in parsed.items
    ]
    if not items:
        raise ValidationError("Revision did not reference any indent line")
    indent_service.apply_intent_items(
        session,
        indent=indent,
        actor=actor,
        items=items,
        reason="post_approval_revision",
        mode="revise",
        allow_priced_revision=True,
    )
    if indent.state != "READY_FOR_PRICING":
        raise ConflictError("Revised indent still needs clarification before re-pricing")
    pricing, _request = price_indent(
        session,
        indent=indent,
        outlet=outlet,
        delivery_date=delivery_date or po.delivery_date,
        itc_eligible=itc_eligible,
    )
    offer = get_latest_offer(pricing, str(po.vendor_id)) or get_latest_offer(pricing)
    if offer is None:
        raise ConflictError("No valid vendor offer after revision")
    revise_po_from_offer(
        session,
        actor=actor,
        po=po,
        offer=offer,
        reason="post_approval_revision",
    )
    indent.state = "PRICED"
    session.flush()
    token_set = (
        issue_approval_tokens(session, po=po, chat_id=chat_id, thread_id=thread_id)
        if chat_id is not None
        else issue_approval_tokens(session, po=po)
    )
    append_audit(
        session,
        organization_id=actor.organization_id,
        outlet_id=po.outlet_id,
        actor_user_id=actor.user_id,
        entity_type="indent",
        entity_id=indent.id,
        entity_version=indent.current_version,
        action="post_approval_revision_requires_reapproval",
        after={
            "po_id": str(po.id),
            "po_version": po.version,
            "previous_approval_invalidated": True,
        },
    )
    return po, indent, token_set


def token_bound_to_current_po(po: PurchaseOrder, entity_version: int | None) -> None:
    if entity_version != po.version:
        raise StaleApprovalError(
            f"Token bound to version {entity_version}, current PO version is {po.version}"
        )


def sku_ids_from_request(request: GetVendorOffersInput) -> list[str]:
    return sorted({item.sku_id for item in request.items})


def decimal_sum(values: list[Decimal]) -> Decimal:
    return sum(values, Decimal(0))


def _uuid_or_none(value: str | None) -> uuid.UUID | None:
    try:
        return uuid.UUID(value) if value else None
    except ValueError:
        return None
