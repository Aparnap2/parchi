"""Purchase settlement classification service (food-cost controls Feature A).

Vendor defaults seed a purchase's classification; an explicit per-purchase
override can change the channel without touching purchase value, GST/ITC or
payment status. Aggregator payout offsets are only a settlement channel label
and are never treated as commission.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from parchi.db.models import PurchaseOrder, PurchaseSettlement, Vendor
from parchi.domain.settlement import (
    DEFAULT_PAYMENT_STATUS,
    resolve_settlement_classification,
    validate_payment_status,
    validate_settlement_channel,
)
from parchi.errors import AuthorizationError, NotFoundError, ValidationError
from parchi.services.audit import append_audit
from parchi.services.auth import Actor, require_permission


def _locked_purchase_order(
    session: Session, actor: Actor, purchase_order_id: uuid.UUID
) -> PurchaseOrder:
    po = session.execute(
        select(PurchaseOrder).where(PurchaseOrder.id == purchase_order_id).with_for_update()
    ).scalar_one_or_none()
    if po is None or po.organization_id != actor.organization_id:
        raise AuthorizationError("Purchase order is not available to this organization")
    return po


def effective_settlement_summary(session: Session, po: PurchaseOrder) -> tuple[str, str, str, str]:
    """Return ``(channel, source, payment_status, note)`` without mutating state."""
    settlement = session.execute(
        select(PurchaseSettlement).where(
            PurchaseSettlement.organization_id == po.organization_id,
            PurchaseSettlement.purchase_order_id == po.id,
        )
    ).scalar_one_or_none()
    if settlement is not None:
        return (
            settlement.settlement_channel,
            settlement.classification_source,
            settlement.payment_status,
            settlement.override_note or "",
        )
    vendor = session.get(Vendor, po.vendor_id)
    vendor_default = vendor.default_settlement_channel if vendor is not None else None
    if vendor_default and vendor_default != "unknown":
        return vendor_default, "vendor_default", DEFAULT_PAYMENT_STATUS, ""
    return "unknown", "default_unknown", DEFAULT_PAYMENT_STATUS, ""


def ensure_purchase_settlement(
    session: Session,
    *,
    actor: Actor,
    purchase_order_id: uuid.UUID,
) -> PurchaseSettlement:
    """Create the default classification row for a purchase if missing."""
    po = session.execute(
        select(PurchaseOrder).where(PurchaseOrder.id == purchase_order_id).with_for_update()
    ).scalar_one_or_none()
    if po is None or po.organization_id != actor.organization_id:
        raise AuthorizationError("Purchase order is not available to this organization")
    existing = session.execute(
        select(PurchaseSettlement).where(
            PurchaseSettlement.organization_id == actor.organization_id,
            PurchaseSettlement.purchase_order_id == po.id,
        )
    ).scalar_one_or_none()
    if existing is not None:
        return existing
    vendor = session.get(Vendor, po.vendor_id)
    vendor_default = vendor.default_settlement_channel if vendor is not None else None
    channel, source = resolve_settlement_classification(
        vendor_default_channel=vendor_default,
        per_purchase_channel=None,
    )
    settlement = PurchaseSettlement(
        organization_id=actor.organization_id,
        purchase_order_id=po.id,
        settlement_channel=channel,
        classification_source=source,
        payment_status=DEFAULT_PAYMENT_STATUS,
        classified_by=None,
    )
    session.add(settlement)
    session.flush()
    append_audit(
        session,
        organization_id=actor.organization_id,
        outlet_id=po.outlet_id,
        actor_user_id=actor.user_id,
        entity_type="purchase_settlement",
        entity_id=settlement.id,
        entity_version=1,
        action="purchase_settlement_defaulted",
        after={
            "purchase_order_id": str(po.id),
            "settlement_channel": channel,
            "classification_source": source,
            "payment_status": DEFAULT_PAYMENT_STATUS,
            "vendor_default_channel": vendor_default,
        },
    )
    return settlement


def classify_purchase_settlement(
    session: Session,
    *,
    actor: Actor,
    purchase_order_id: uuid.UUID,
    settlement_channel: str | None = None,
    payment_status: str | None = None,
    note: str | None = None,
) -> PurchaseSettlement:
    """Apply an explicit per-purchase settlement/payment classification."""
    require_permission(actor, "classify_purchase_settlement")
    if settlement_channel is None and payment_status is None:
        raise ValidationError("Provide a settlement channel or payment status")
    channel_value = (
        validate_settlement_channel(settlement_channel) if settlement_channel is not None else None
    )
    payment_value = validate_payment_status(payment_status) if payment_status is not None else None
    cleaned_note = note.strip()[:500] if note and note.strip() else None
    po = _locked_purchase_order(session, actor, purchase_order_id)
    settlement = session.execute(
        select(PurchaseSettlement)
        .where(
            PurchaseSettlement.organization_id == actor.organization_id,
            PurchaseSettlement.purchase_order_id == po.id,
        )
        .with_for_update()
    ).scalar_one_or_none()
    before: dict[str, Any] | None = None
    if settlement is None:
        settlement = ensure_purchase_settlement(session, actor=actor, purchase_order_id=po.id)
        settlement = session.execute(
            select(PurchaseSettlement)
            .where(PurchaseSettlement.id == settlement.id)
            .with_for_update()
        ).scalar_one()
        before = {
            "settlement_channel": settlement.settlement_channel,
            "classification_source": settlement.classification_source,
            "payment_status": settlement.payment_status,
        }
    else:
        before = {
            "settlement_channel": settlement.settlement_channel,
            "classification_source": settlement.classification_source,
            "payment_status": settlement.payment_status,
        }
    if channel_value is not None:
        settlement.settlement_channel = channel_value
        settlement.classification_source = "per_purchase_override"
    if payment_value is not None:
        settlement.payment_status = payment_value
    if cleaned_note is not None:
        settlement.override_note = cleaned_note
    settlement.classified_by = actor.user_id
    settlement.updated_at = datetime.now(UTC)
    session.flush()
    append_audit(
        session,
        organization_id=actor.organization_id,
        outlet_id=po.outlet_id,
        actor_user_id=actor.user_id,
        entity_type="purchase_settlement",
        entity_id=settlement.id,
        entity_version=1,
        action="purchase_settlement_classified",
        before=before,
        after={
            "purchase_order_id": str(po.id),
            "settlement_channel": settlement.settlement_channel,
            "classification_source": settlement.classification_source,
            "payment_status": settlement.payment_status,
            "override_note": settlement.override_note,
        },
        reason=cleaned_note,
    )
    return settlement


def get_settlement(
    session: Session, actor: Actor, purchase_order_id: uuid.UUID
) -> PurchaseSettlement:
    po = session.get(PurchaseOrder, purchase_order_id)
    if po is None or po.organization_id != actor.organization_id:
        raise NotFoundError("Purchase order not found")
    return ensure_purchase_settlement(session, actor=actor, purchase_order_id=po.id)
