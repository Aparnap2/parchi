from __future__ import annotations

from decimal import Decimal

import pytest

from parchi.domain.money import (
    MoneyError,
    apply_bps,
    format_inr,
    paise_to_rupee_string,
    quantize_paise,
    quantize_quantity,
    rupees_to_paise,
)
from parchi.domain.units import (
    allocate_packs,
    convert_quantity,
    required_pack_count,
    to_base_quantity,
)
from parchi.errors import ValidationError


def test_rupees_and_paise_rounding() -> None:
    assert rupees_to_paise("105.00") == 10500
    assert quantize_paise(Decimal("10.005")) == 1001
    assert rupee_string() == "1234.56"


def rupee_string() -> str:
    return paise_to_rupee_string(123456)


def test_format_inr_indian_grouping() -> None:
    assert format_inr(0) == "₹0"
    assert format_inr(36000) == "₹360"
    assert format_inr(352000) == "₹3,520"
    assert format_inr(123456) == "₹1,234.56"
    assert format_inr(12345678) == "₹1,23,456.78"
    assert format_inr(-5000) == "-₹50"


def test_apply_bps_half_up() -> None:
    assert apply_bps(1000, 500) == 50
    assert apply_bps(333, 500) == 17  # 16.65 -> 17
    assert apply_bps(0, 1800) == 0
    with pytest.raises(MoneyError):
        apply_bps(-1, 500)


def test_floats_rejected_for_money() -> None:
    with pytest.raises(MoneyError):
        rupees_to_paise(10.5)  # type: ignore[arg-type]


def test_unit_conversion_factors(units_registry) -> None:
    assert to_base_quantity(2, "kg", units_registry).quantity == Decimal("2000")
    assert to_base_quantity(2, "kg", units_registry).base_unit == "g"
    assert to_base_quantity("1.5", "litre", units_registry).quantity == Decimal("1500")
    assert to_base_quantity(1, "dozen", units_registry).quantity == Decimal("12")
    assert to_base_quantity(2, "bundle", units_registry).base_unit == "each"
    assert convert_quantity(500, "g", "kg", units_registry) == Decimal("0.5")
    assert convert_quantity(2, "l", "ml", units_registry) == Decimal("2000")


def test_pack_unit_requires_pack_definition(units_registry) -> None:
    with pytest.raises(ValidationError):
        to_base_quantity(1, "pack", units_registry)


def test_incompatible_units_rejected(units_registry) -> None:
    with pytest.raises(ValidationError):
        convert_quantity(1, "kg", "ml", units_registry)
    with pytest.raises(ValidationError):
        to_base_quantity(1, "peti", units_registry)


def test_required_pack_count_and_overbuy() -> None:
    assert required_pack_count(Decimal("12"), Decimal("5")) == 3
    assert required_pack_count(Decimal("10"), Decimal("5")) == 2
    assert required_pack_count(Decimal("0.000001"), Decimal("1")) == 1
    conversion = allocate_packs(
        pack_id="p1",
        pack_label="15 L Tin",
        pack_base_qty=Decimal("15000"),
        base_unit="ml",
        requested_base_qty=Decimal("12000"),
    )
    assert conversion.pack_count == 1
    assert conversion.delivered_base_qty == Decimal("15000")
    assert conversion.overbuy_base_qty == Decimal("3000")
    with pytest.raises(ValidationError):
        required_pack_count(Decimal("0"), Decimal("5"))


def test_quantize_quantity_six_places() -> None:
    assert quantize_quantity(Decimal("0.12345678")) == Decimal("0.123457")
