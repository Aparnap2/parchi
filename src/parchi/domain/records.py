"""Lightweight read-model records used by deterministic tools."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal


@dataclass(frozen=True)
class SkuRecord:
    id: str
    sku_code: str
    canonical_name: str
    category: str | None
    base_unit: str
    default_gst_rate_bps: int
    is_active: bool = True


@dataclass(frozen=True)
class PackRecord:
    id: str
    sku_id: str
    pack_label: str
    purchase_unit: str
    base_quantity: Decimal
    base_unit: str
    is_active: bool = True


@dataclass(frozen=True)
class AliasRecord:
    sku_id: str
    alias_text: str
    language: str
    approved: bool = False


@dataclass(frozen=True)
class RateCardLineRecord:
    sku_id: str
    pack_id: str
    unit_price_paise: int
    gst_rate_bps: int
    price_includes_tax: bool
    itc_status: str
    available_quantity: Decimal | None
    valid_until: date | None
    pack_label: str
    pack_base_quantity: Decimal
    pack_base_unit: str


@dataclass(frozen=True)
class RateCardRecord:
    id: str
    vendor_id: str
    vendor_name: str
    vendor_state_code: str | None
    outlet_id: str | None
    effective_from: date
    effective_until: date | None
    observed_at: datetime
    source: str
    minimum_order_paise: int
    free_delivery_paise: int
    delivery_fee_paise: int
    lines: tuple[RateCardLineRecord, ...]


@dataclass(frozen=True)
class PoLineRecord:
    id: str
    sku_id: str
    pack_id: str
    sku_name: str
    pack_label: str
    pack_base_quantity: Decimal
    pack_base_unit: str
    ordered_pack_count: int
    ordered_base_qty: Decimal
    ordered_rate_paise: int
    gst_rate_bps: int
    itc_status: str
