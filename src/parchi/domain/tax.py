"""Deterministic GST, ITC and landed-cost calculations.

Conventions (documented in docs/GST_AND_LANDED_COST.md):
- Money is integer paise; rounding is ROUND_HALF_UP at each defined step.
- ``unit_price_paise`` is the price per purchasing pack / unit.
- If ``price_includes_tax`` is true, taxable value is backed out from the
  gross pack price; the GST amount is the remainder so the cash price is
  preserved exactly.
- ITC recoverability is governed by the configured CA tax profile. Unknown
  ITC status is never treated as recoverable and emits a warning.
- Delivery fees are non-taxable cash costs and are not ITC-recoverable unless
  future configuration says otherwise.
- Minimum-order and free-delivery thresholds are evaluated on taxable value.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from decimal import ROUND_HALF_UP, Decimal

from parchi.config import TaxRegistry, get_tax_registry
from parchi.domain.money import BASIS_POINTS, apply_bps
from parchi.errors import ValidationError


@dataclass(frozen=True)
class GstComponents:
    cgst_paise: int
    sgst_paise: int
    igst_paise: int

    @property
    def total_paise(self) -> int:
        return self.cgst_paise + self.sgst_paise + self.igst_paise


def split_gst(gst_paise: int, *, inter_state: bool) -> GstComponents:
    """Split total GST into IGST (inter-state) or CGST+SGST (intra-state)."""
    if gst_paise < 0:
        raise ValidationError("GST amount cannot be negative")
    if inter_state:
        return GstComponents(cgst_paise=0, sgst_paise=0, igst_paise=gst_paise)
    cgst = int((Decimal(gst_paise) / Decimal(2)).quantize(Decimal("1"), rounding=ROUND_HALF_UP))
    sgst = gst_paise - cgst
    return GstComponents(cgst_paise=cgst, sgst_paise=sgst, igst_paise=0)


@dataclass(frozen=True)
class LandedCostLine:
    unit_price_paise: int
    pack_count: int
    gst_rate_bps: int
    price_includes_tax: bool
    itc_status: str
    taxable_value_paise: int
    gst_paise: int
    recoverable_tax_paise: int
    gross_cash_cost_paise: int
    economic_landed_cost_paise: int
    gst_components: GstComponents
    warnings: tuple[str, ...] = ()


@dataclass(frozen=True)
class BasketCost:
    taxable_total_paise: int
    gst_total_paise: int
    recoverable_tax_paise: int
    gross_cash_cost_paise: int
    delivery_fee_paise: int
    extra_charges_paise: int
    economic_landed_cost_paise: int
    minimum_order_met: bool
    minimum_order_shortfall_paise: int
    free_delivery_threshold_met: bool
    warnings: tuple[str, ...] = ()
    components: GstComponents = field(
        default_factory=lambda: GstComponents(cgst_paise=0, sgst_paise=0, igst_paise=0)
    )


def recoverable_fraction_bps(
    itc_status: str, tax_registry: TaxRegistry, profile_name: str | None = None
) -> int:
    return tax_registry.recovery_fraction_bps(itc_status, profile_name)


def compute_line_landed_cost(
    *,
    unit_price_paise: int,
    pack_count: int,
    gst_rate_bps: int,
    price_includes_tax: bool,
    itc_status: str,
    tax_registry: TaxRegistry | None = None,
    profile_name: str | None = None,
    inter_state: bool = False,
) -> LandedCostLine:
    """Compute deterministic taxable value, GST, ITC and landed cost for a line."""
    if unit_price_paise < 0:
        raise ValidationError("unit_price_paise must be non-negative")
    if pack_count < 0:
        raise ValidationError("pack_count must be non-negative")
    if gst_rate_bps < 0:
        raise ValidationError("gst_rate_bps must be non-negative")
    registry = tax_registry or get_tax_registry()
    if gst_rate_bps > 10000:
        raise ValidationError("gst_rate_bps looks invalid (greater than 100%)")

    gross = unit_price_paise * pack_count
    if price_includes_tax:
        taxable = int(
            (Decimal(gross) * BASIS_POINTS / (BASIS_POINTS + Decimal(gst_rate_bps))).quantize(
                Decimal("1"), rounding=ROUND_HALF_UP
            )
        )
        gst = gross - taxable
    else:
        taxable = gross
        gst = apply_bps(taxable, gst_rate_bps)

    fraction_bps = recoverable_fraction_bps(itc_status, registry, profile_name)
    recoverable = apply_bps(gst, fraction_bps)
    gross_cash = taxable + gst
    economic = gross_cash - recoverable

    warnings: list[str] = []
    if itc_status == "unknown":
        warnings.append("itc_status_unknown_treated_as_non_recoverable")
    if itc_status == "partial":
        warnings.append("itc_partial_recovery_applied")

    return LandedCostLine(
        unit_price_paise=unit_price_paise,
        pack_count=pack_count,
        gst_rate_bps=gst_rate_bps,
        price_includes_tax=price_includes_tax,
        itc_status=itc_status,
        taxable_value_paise=taxable,
        gst_paise=gst,
        recoverable_tax_paise=recoverable,
        gross_cash_cost_paise=gross_cash,
        economic_landed_cost_paise=economic,
        gst_components=split_gst(gst, inter_state=inter_state),
        warnings=tuple(warnings),
    )


def compute_basket_cost(
    lines: list[LandedCostLine],
    *,
    minimum_order_paise: int = 0,
    free_delivery_paise: int = 0,
    delivery_fee_paise: int = 0,
    extra_charges_paise: int = 0,
) -> BasketCost:
    """Aggregate lines and apply minimum-order / free-delivery rules."""
    if minimum_order_paise < 0 or free_delivery_paise < 0 or delivery_fee_paise < 0:
        raise ValidationError("Basket thresholds and fees must be non-negative")
    taxable_total = sum(line.taxable_value_paise for line in lines)
    gst_total = sum(line.gst_paise for line in lines)
    recoverable = sum(line.recoverable_tax_paise for line in lines)
    warnings: list[str] = []
    for line in lines:
        warnings.extend(line.warnings)

    minimum_shortfall = max(0, minimum_order_paise - taxable_total)
    minimum_met = (taxable_total >= minimum_order_paise) if lines else False
    if minimum_order_paise and not minimum_met and lines:
        warnings.append("minimum_order_not_met")

    free_delivery_met = free_delivery_paise <= 0 or taxable_total >= free_delivery_paise
    applied_delivery_fee = 0
    if lines and delivery_fee_paise and not free_delivery_met:
        applied_delivery_fee = delivery_fee_paise

    gross_cash = taxable_total + gst_total + applied_delivery_fee + extra_charges_paise
    economic = gross_cash - recoverable

    components = GstComponents(
        cgst_paise=sum(line.gst_components.cgst_paise for line in lines),
        sgst_paise=sum(line.gst_components.sgst_paise for line in lines),
        igst_paise=sum(line.gst_components.igst_paise for line in lines),
    )

    return BasketCost(
        taxable_total_paise=taxable_total,
        gst_total_paise=gst_total,
        recoverable_tax_paise=recoverable,
        gross_cash_cost_paise=gross_cash,
        delivery_fee_paise=applied_delivery_fee,
        extra_charges_paise=extra_charges_paise,
        economic_landed_cost_paise=economic,
        minimum_order_met=minimum_met,
        minimum_order_shortfall_paise=minimum_shortfall,
        free_delivery_threshold_met=free_delivery_met,
        warnings=tuple(dict.fromkeys(warnings)),
        components=components,
    )


def landed_unit_cost_paise(economic_landed_cost_paise: int, received_base_qty: Decimal) -> int:
    """Compute an exact rounded landed cost per base unit in paise."""
    if received_base_qty <= 0:
        raise ValidationError("received_base_qty must be greater than zero")
    return int(
        (Decimal(economic_landed_cost_paise) / received_base_qty).quantize(
            Decimal("1"), rounding=ROUND_HALF_UP
        )
    )
