"""Quantity conversion helpers built on the versioned unit registry."""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal

from parchi.config import UnitsRegistry, UnknownUnitError
from parchi.domain.money import MoneyError, quantize_quantity, to_decimal
from parchi.errors import ValidationError


@dataclass(frozen=True)
class BaseQuantity:
    quantity: Decimal
    base_unit: str


@dataclass(frozen=True)
class PackConversion:
    pack_id: str
    pack_label: str
    base_quantity: Decimal
    base_unit: str
    pack_count: int
    delivered_base_qty: Decimal
    requested_base_qty: Decimal
    overbuy_base_qty: Decimal


def to_base_quantity(
    quantity: Decimal | int | str, unit: str, registry: UnitsRegistry
) -> BaseQuantity:
    """Convert a quantity in an explicit unit to its canonical base unit."""
    try:
        value = to_decimal(quantity)
    except MoneyError as exc:
        raise ValidationError(str(exc)) from exc
    if value <= 0:
        raise ValidationError("Quantity must be greater than zero")
    try:
        definition = registry.get(unit)
    except UnknownUnitError as exc:
        raise ValidationError(str(exc)) from exc
    if definition.pack_resolved or definition.canonical is None:
        raise ValidationError(
            f"Unit {unit!r} requires an explicit SKU pack conversion; it has no global factor"
        )
    base_value = quantize_quantity(value * definition.factor)
    return BaseQuantity(quantity=base_value, base_unit=definition.canonical)


def convert_quantity(
    quantity: Decimal | int | str, from_unit: str, to_unit: str, registry: UnitsRegistry
) -> Decimal:
    """Convert between units of the same dimension using explicit factors."""
    base = to_base_quantity(quantity, from_unit, registry)
    try:
        target = registry.get(to_unit)
    except UnknownUnitError as exc:
        raise ValidationError(str(exc)) from exc
    if target.pack_resolved or target.canonical is None:
        raise ValidationError(f"Cannot convert to pack-resolved unit {to_unit!r} globally")
    if target.canonical != base.base_unit:
        raise ValidationError(
            f"Incompatible unit conversion: {from_unit!r} ({base.base_unit}) "
            f"to {to_unit!r} ({target.canonical})"
        )
    return quantize_quantity(base.quantity / target.factor)


def required_pack_count(requested_base_qty: Decimal, pack_base_qty: Decimal) -> int:
    """Smallest integer pack count that covers the requested base quantity.

    Overbuy is explicit: callers must surface ``pack_count * pack_base_qty -
    requested_base_qty`` rather than silently rounding.
    """
    if requested_base_qty <= 0:
        raise ValidationError("Requested quantity must be greater than zero")
    if pack_base_qty <= 0:
        raise ValidationError("Pack base quantity must be greater than zero")
    ratio = requested_base_qty / pack_base_qty
    whole = int(ratio)
    if Decimal(whole) < ratio:
        whole += 1
    return whole


def allocate_packs(
    *,
    pack_id: str,
    pack_label: str,
    pack_base_qty: Decimal,
    base_unit: str,
    requested_base_qty: Decimal,
) -> PackConversion:
    """Compute pack allocation and explicit overbuy for a requested quantity."""
    pack_count = required_pack_count(requested_base_qty, pack_base_qty)
    delivered = quantize_quantity(Decimal(pack_count) * pack_base_qty)
    overbuy = quantize_quantity(max(Decimal(0), delivered - requested_base_qty))
    return PackConversion(
        pack_id=pack_id,
        pack_label=pack_label,
        base_quantity=pack_base_qty,
        base_unit=base_unit,
        pack_count=pack_count,
        delivered_base_qty=delivered,
        requested_base_qty=quantize_quantity(requested_base_qty),
        overbuy_base_qty=overbuy,
    )
