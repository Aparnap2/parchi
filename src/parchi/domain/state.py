"""Purchase-order state machine constants and validation."""

from __future__ import annotations

from parchi.errors import ConflictError

PO_DRAFT = "DRAFT"
PO_COLLECTING = "COLLECTING"
PO_NEEDS_CLARIFICATION = "NEEDS_CLARIFICATION"
PO_READY_FOR_PRICING = "READY_FOR_PRICING"
PO_PRICED = "PRICED"
PO_PENDING_OWNER_APPROVAL = "PENDING_OWNER_APPROVAL"
PO_APPROVED = "APPROVED"
PO_RENDERED_FOR_COPY = "RENDERED_FOR_COPY"
PO_MARKED_SHARED_EXTERNALLY = "MARKED_SHARED_EXTERNALLY"
PO_VENDOR_ACKNOWLEDGED = "VENDOR_ACKNOWLEDGED"
PO_PARTIALLY_RECEIVED = "PARTIALLY_RECEIVED"
PO_RECEIVED = "RECEIVED"
PO_RECONCILIATION_PENDING = "RECONCILIATION_PENDING"
PO_RECONCILED = "RECONCILED"
PO_CLOSED = "CLOSED"
PO_REJECTED = "REJECTED"
PO_CANCELLED = "CANCELLED"
PO_EXPIRED = "EXPIRED"

PO_STATES = frozenset(
    {
        PO_DRAFT,
        PO_COLLECTING,
        PO_NEEDS_CLARIFICATION,
        PO_READY_FOR_PRICING,
        PO_PRICED,
        PO_PENDING_OWNER_APPROVAL,
        PO_APPROVED,
        PO_RENDERED_FOR_COPY,
        PO_MARKED_SHARED_EXTERNALLY,
        PO_VENDOR_ACKNOWLEDGED,
        PO_PARTIALLY_RECEIVED,
        PO_RECEIVED,
        PO_RECONCILIATION_PENDING,
        PO_RECONCILED,
        PO_CLOSED,
        PO_REJECTED,
        PO_CANCELLED,
        PO_EXPIRED,
    }
)

# Allowed forward transitions. Manual declarations (shared externally, vendor
# acknowledged) are never generated from external integration events.
PO_TRANSITIONS: dict[str, frozenset[str]] = {
    PO_DRAFT: frozenset({PO_COLLECTING, PO_PENDING_OWNER_APPROVAL, PO_CANCELLED}),
    PO_COLLECTING: frozenset(
        {PO_NEEDS_CLARIFICATION, PO_READY_FOR_PRICING, PO_CANCELLED, PO_EXPIRED}
    ),
    PO_NEEDS_CLARIFICATION: frozenset({PO_COLLECTING, PO_READY_FOR_PRICING, PO_CANCELLED}),
    PO_READY_FOR_PRICING: frozenset({PO_PRICED, PO_NEEDS_CLARIFICATION, PO_CANCELLED, PO_EXPIRED}),
    PO_PRICED: frozenset({PO_PENDING_OWNER_APPROVAL, PO_READY_FOR_PRICING, PO_CANCELLED}),
    PO_PENDING_OWNER_APPROVAL: frozenset(
        {PO_APPROVED, PO_REJECTED, PO_READY_FOR_PRICING, PO_EXPIRED, PO_CANCELLED}
    ),
    PO_APPROVED: frozenset(
        {
            PO_RENDERED_FOR_COPY,
            PO_PARTIALLY_RECEIVED,
            PO_RECEIVED,
            PO_CANCELLED,
            PO_PENDING_OWNER_APPROVAL,  # material revision creates new pending version
        }
    ),
    PO_RENDERED_FOR_COPY: frozenset(
        {
            PO_MARKED_SHARED_EXTERNALLY,
            PO_PARTIALLY_RECEIVED,
            PO_RECEIVED,
            PO_PENDING_OWNER_APPROVAL,  # material revision voids prior approval
            PO_CANCELLED,
        }
    ),
    PO_MARKED_SHARED_EXTERNALLY: frozenset(
        {
            PO_VENDOR_ACKNOWLEDGED,
            PO_PARTIALLY_RECEIVED,
            PO_RECEIVED,
            PO_PENDING_OWNER_APPROVAL,  # material revision voids prior approval
            PO_CANCELLED,
        }
    ),
    PO_VENDOR_ACKNOWLEDGED: frozenset(
        {
            PO_PARTIALLY_RECEIVED,
            PO_RECEIVED,
            PO_PENDING_OWNER_APPROVAL,  # material revision voids prior approval
            PO_CANCELLED,
        }
    ),
    PO_PARTIALLY_RECEIVED: frozenset({PO_PARTIALLY_RECEIVED, PO_RECEIVED}),
    PO_RECEIVED: frozenset({PO_RECONCILIATION_PENDING}),
    PO_RECONCILIATION_PENDING: frozenset({PO_RECONCILED}),
    PO_RECONCILED: frozenset({PO_CLOSED}),
    PO_CLOSED: frozenset(),
    PO_REJECTED: frozenset(),
    PO_CANCELLED: frozenset(),
    PO_EXPIRED: frozenset(),
}


def validate_po_transition(current: str, new: str) -> None:
    """Raise ConflictError when a PO state transition is not allowed."""
    if current not in PO_STATES:
        raise ConflictError(f"Unknown PO state: {current}")
    if new not in PO_STATES:
        raise ConflictError(f"Unknown PO state: {new}")
    if new not in PO_TRANSITIONS.get(current, frozenset()):
        raise ConflictError(f"Invalid PO transition: {current} -> {new}")
