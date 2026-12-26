from __future__ import annotations

from decimal import Decimal

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from parchi.domain.tax import (
    compute_basket_cost,
    compute_line_landed_cost,
    landed_unit_cost_paise,
    split_gst,
)
from parchi.errors import ValidationError


def test_gst_exclusive_eligible_itc_landed_cost(tax_registry) -> None:
    line = compute_line_landed_cost(
        unit_price_paise=10000,
        pack_count=1,
        gst_rate_bps=500,
        price_includes_tax=False,
        itc_status="eligible",
        tax_registry=tax_registry,
    )
    assert line.taxable_value_paise == 10000
    assert line.gst_paise == 500
    assert line.recoverable_tax_paise == 500
    assert line.gross_cash_cost_paise == 10500
    assert line.economic_landed_cost_paise == 10000
    assert line.gst_components.cgst_paise == 250
    assert line.gst_components.sgst_paise == 250
    assert line.gst_components.igst_paise == 0
    assert line.warnings == ()


def test_gst_inclusive_preserves_cash_price(tax_registry) -> None:
    line = compute_line_landed_cost(
        unit_price_paise=10500,
        pack_count=2,
        gst_rate_bps=500,
        price_includes_tax=True,
        itc_status="ineligible",
        tax_registry=tax_registry,
    )
    assert line.taxable_value_paise == 20000
    assert line.gst_paise == 1000
    assert line.gross_cash_cost_paise == 21000
    assert line.economic_landed_cost_paise == 21000
    assert line.recoverable_tax_paise == 0


def test_unknown_itc_is_never_recoverable_and_warns(tax_registry) -> None:
    line = compute_line_landed_cost(
        unit_price_paise=10000,
        pack_count=1,
        gst_rate_bps=1800,
        price_includes_tax=False,
        itc_status="unknown",
        tax_registry=tax_registry,
    )
    assert line.gst_paise == 1800
    assert line.recoverable_tax_paise == 0
    assert line.economic_landed_cost_paise == 11800
    assert "itc_status_unknown_treated_as_non_recoverable" in line.warnings


def test_partial_itc_recovery(tax_registry) -> None:
    line = compute_line_landed_cost(
        unit_price_paise=10000,
        pack_count=1,
        gst_rate_bps=1800,
        price_includes_tax=False,
        itc_status="partial",
        tax_registry=tax_registry,
    )
    assert line.gst_paise == 1800
    assert line.recoverable_tax_paise == 900
    assert line.economic_landed_cost_paise == 10900
    assert "itc_partial_recovery_applied" in line.warnings


def test_inter_state_gst_is_igst(tax_registry) -> None:
    line = compute_line_landed_cost(
        unit_price_paise=10000,
        pack_count=1,
        gst_rate_bps=1800,
        price_includes_tax=False,
        itc_status="unknown",
        tax_registry=tax_registry,
        inter_state=True,
    )
    assert line.gst_components.igst_paise == 1800
    assert line.gst_components.cgst_paise == 0
    assert line.gst_components.sgst_paise == 0


def test_split_gst_rounding_is_conserved() -> None:
    components = split_gst(501, inter_state=False)
    assert components.cgst_paise + components.sgst_paise == 501
    assert abs(components.cgst_paise - components.sgst_paise) <= 1


def test_basket_delivery_fee_and_minimum_order(tax_registry) -> None:
    line = compute_line_landed_cost(
        unit_price_paise=240000,
        pack_count=1,
        gst_rate_bps=0,
        price_includes_tax=False,
        itc_status="ineligible",
        tax_registry=tax_registry,
    )
    basket = compute_basket_cost(
        [line],
        minimum_order_paise=250000,
        free_delivery_paise=250000,
        delivery_fee_paise=5000,
    )
    assert basket.taxable_total_paise == 240000
    assert basket.minimum_order_met is False
    assert basket.minimum_order_shortfall_paise == 10000
    assert basket.free_delivery_threshold_met is False
    assert basket.delivery_fee_paise == 5000
    assert basket.gross_cash_cost_paise == 245000
    assert basket.economic_landed_cost_paise == 245000
    assert "minimum_order_not_met" in basket.warnings


def test_basket_free_delivery_threshold_met(tax_registry) -> None:
    line = compute_line_landed_cost(
        unit_price_paise=250000,
        pack_count=1,
        gst_rate_bps=500,
        price_includes_tax=False,
        itc_status="eligible",
        tax_registry=tax_registry,
    )
    basket = compute_basket_cost(
        [line], minimum_order_paise=100000, free_delivery_paise=250000, delivery_fee_paise=5000
    )
    assert basket.delivery_fee_paise == 0
    assert basket.taxable_total_paise == 250000
    assert basket.gst_total_paise == 12500
    assert basket.recoverable_tax_paise == 12500
    assert basket.gross_cash_cost_paise == 262500
    assert basket.economic_landed_cost_paise == 250000


def test_empty_basket_is_not_minimum_met(tax_registry) -> None:
    basket = compute_basket_cost([], minimum_order_paise=1000, delivery_fee_paise=500)
    assert basket.minimum_order_met is False
    assert basket.delivery_fee_paise == 0
    assert basket.gross_cash_cost_paise == 0


def test_landed_unit_cost() -> None:
    assert landed_unit_cost_paise(120000, Decimal("12000")) == 10
    with pytest.raises(ValidationError):
        landed_unit_cost_paise(100, Decimal("0"))


@pytest.mark.parametrize(
    ("rate_bps", "expected_gst"), [(500, 500), (1800, 1800), (1200, 1200), (0, 0)]
)
def test_configured_gst_rates(tax_registry, rate_bps: int, expected_gst: int) -> None:
    line = compute_line_landed_cost(
        unit_price_paise=10000,
        pack_count=1,
        gst_rate_bps=rate_bps,
        price_includes_tax=False,
        itc_status="ineligible",
        tax_registry=tax_registry,
    )
    assert line.gst_paise == expected_gst


@given(
    unit_price=st.integers(min_value=0, max_value=10_000_000),
    pack_count=st.integers(min_value=0, max_value=50),
    gst_bps=st.sampled_from([0, 500, 1200, 1800]),
    inclusive=st.booleans(),
    itc=st.sampled_from(["eligible", "ineligible", "partial", "unknown"]),
)
@settings(max_examples=150, deadline=None)
def test_landed_cost_invariants(
    tax_registry,
    unit_price: int,
    pack_count: int,
    gst_bps: int,
    inclusive: bool,
    itc: str,
) -> None:
    line = compute_line_landed_cost(
        unit_price_paise=unit_price,
        pack_count=pack_count,
        gst_rate_bps=gst_bps,
        price_includes_tax=inclusive,
        itc_status=itc,
        tax_registry=tax_registry,
    )
    assert line.gross_cash_cost_paise == line.taxable_value_paise + line.gst_paise
    assert line.economic_landed_cost_paise == (
        line.gross_cash_cost_paise - line.recoverable_tax_paise
    )
    assert 0 <= line.recoverable_tax_paise <= line.gst_paise
    if inclusive and gst_bps > 0:
        # The total cash price is preserved exactly.
        assert line.gross_cash_cost_paise == unit_price * pack_count
    if itc == "unknown":
        assert line.recoverable_tax_paise == 0
    if itc == "ineligible":
        assert line.recoverable_tax_paise == 0
