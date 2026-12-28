"""Deterministic purchase settlement classification (food-cost controls Phase 1).

Settlement channel is an orthogonal classification. It never carries monetary
meaning by itself: purchase value, GST/ITC and payment status are preserved
independently. An aggregator payout offset is a settlement channel label, not
an aggregator commission calculation.
"""

from __future__ import annotations

from typing import Final

from parchi.errors import ValidationError

SETTLEMENT_CHANNELS: Final[tuple[str, ...]] = (
    "direct_bank",
    "cash",
    "upi",
    "aggregator_payout_offset",
    "vendor_credit",
    "unknown",
)
PAYMENT_STATUSES: Final[tuple[str, ...]] = (
    "unpaid",
    "partially_paid",
    "paid",
    "unknown",
)
DEFAULT_SETTLEMENT_CHANNEL: Final[str] = "unknown"
DEFAULT_PAYMENT_STATUS: Final[str] = "unknown"
CLASSIFICATION_SOURCES: Final[tuple[str, ...]] = (
    "vendor_default",
    "per_purchase_override",
    "default_unknown",
)


def validate_settlement_channel(value: str | None) -> str:
    if value is None:
        return DEFAULT_SETTLEMENT_CHANNEL
    channel = value.strip().lower()
    if channel not in SETTLEMENT_CHANNELS:
        raise ValidationError(
            "Unknown settlement channel. Allowed: " + ", ".join(SETTLEMENT_CHANNELS)
        )
    return channel


def validate_payment_status(value: str | None) -> str:
    if value is None:
        return DEFAULT_PAYMENT_STATUS
    status = value.strip().lower()
    if status not in PAYMENT_STATUSES:
        raise ValidationError("Unknown payment status. Allowed: " + ", ".join(PAYMENT_STATUSES))
    return status


def resolve_settlement_classification(
    *,
    vendor_default_channel: str | None,
    per_purchase_channel: str | None = None,
) -> tuple[str, str]:
    """Return ``(settlement_channel, classification_source)``.

    A per-purchase override wins over the vendor default. If neither is set,
    the conservative ``unknown`` channel is used and must be reviewed.
    """
    if per_purchase_channel is not None:
        return validate_settlement_channel(per_purchase_channel), "per_purchase_override"
    if vendor_default_channel is not None:
        return validate_settlement_channel(vendor_default_channel), "vendor_default"
    return DEFAULT_SETTLEMENT_CHANNEL, "default_unknown"
