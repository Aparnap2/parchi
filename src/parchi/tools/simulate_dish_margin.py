"""Tool 3: deterministic dish ingredient-margin simulation (PRD §5.5)."""

from __future__ import annotations

from collections.abc import Mapping
from decimal import ROUND_HALF_UP, Decimal

from parchi.config import TaxRegistry, UnitsRegistry, get_tax_registry, get_units_registry
from parchi.domain.money import apply_bps
from parchi.domain.units import to_base_quantity
from parchi.errors import ValidationError
from parchi.tools.schemas import (
    DishMarginBreakdownLine,
    SimulateDishMarginInput,
    SimulateDishMarginOutput,
)

_FOUR_DP = Decimal("0.0001")


def _round_paise(value: Decimal) -> int:
    return int(value.quantize(Decimal("1"), rounding=ROUND_HALF_UP))


def simulate_dish_margin(
    request: SimulateDishMarginInput,
    ingredient_costs_paise_per_base_unit: Mapping[str, int],
    *,
    units_registry: UnitsRegistry | None = None,
    tax_registry: TaxRegistry | None = None,
) -> SimulateDishMarginOutput:
    """Compute ingredient cost, net selling price, food-cost % and gross profit.

    ``ingredient_costs_paise_per_base_unit`` maps ``sku_id`` to the current
    landed cost per canonical base unit (g, ml or each) in paise. Labour, rent,
    packaging and overheads are intentionally excluded unless supplied as
    separate ingredient inputs by the caller.
    """
    units = units_registry or get_units_registry()
    tax = tax_registry or get_tax_registry()

    breakdown: list[DishMarginBreakdownLine] = []
    total_cost = 0
    for ingredient in request.ingredients:
        try:
            base = to_base_quantity(
                Decimal(str(ingredient.quantity_per_portion)), ingredient.unit, units
            )
        except ValidationError:
            return SimulateDishMarginOutput(
                status="invalid_unit",
                dish_name=request.dish_name,
                ingredient_cost_paise=None,
                net_selling_price_paise=None,
                food_cost_pct=None,
                ingredient_gross_profit_paise=None,
                breakdown=breakdown,
            )
        if ingredient.sku_id not in ingredient_costs_paise_per_base_unit:
            return SimulateDishMarginOutput(
                status="missing_cost",
                dish_name=request.dish_name,
                ingredient_cost_paise=None,
                net_selling_price_paise=None,
                food_cost_pct=None,
                ingredient_gross_profit_paise=None,
                breakdown=breakdown,
            )
        unit_cost = ingredient_costs_paise_per_base_unit[ingredient.sku_id]
        if unit_cost < 0:
            raise ValidationError("Ingredient unit cost must be non-negative")
        line_cost = _round_paise(Decimal(unit_cost) * base.quantity)
        total_cost += line_cost
        breakdown.append(
            DishMarginBreakdownLine(
                sku_id=ingredient.sku_id,
                quantity_per_portion=ingredient.quantity_per_portion,
                unit_cost_paise=unit_cost,
                ingredient_cost_paise=line_cost,
            )
        )

    if "output_tax_rate_bps" in request.model_fields_set:
        output_rate_bps = request.output_tax_rate_bps
    else:
        output_rate_bps = tax.profile(None).output_gst_rate_bps

    gross_after_discount = max(0, request.menu_price_paise - request.discount_paise)
    if request.menu_price_includes_tax and output_rate_bps > 0:
        net_selling = _round_paise(
            Decimal(gross_after_discount)
            * Decimal(10000)
            / (Decimal(10000) + Decimal(output_rate_bps))
        )
    else:
        net_selling = gross_after_discount

    if net_selling > 0:
        food_cost_pct_decimal = (
            Decimal(total_cost) / Decimal(net_selling) * Decimal(100)
        ).quantize(_FOUR_DP, rounding=ROUND_HALF_UP)
        food_cost_pct: float | None = float(food_cost_pct_decimal)
    else:
        food_cost_pct = None
    gross_profit = net_selling - total_cost

    return SimulateDishMarginOutput(
        status="ok",
        dish_name=request.dish_name,
        ingredient_cost_paise=total_cost,
        net_selling_price_paise=net_selling,
        food_cost_pct=food_cost_pct,
        ingredient_gross_profit_paise=gross_profit,
        breakdown=breakdown,
    )


def net_selling_from_commission(
    net_selling_price_paise: int, aggregator_commission_bps: int
) -> tuple[int, int]:
    """Keep aggregator commission separate from ingredient food cost (FR §6.5).

    Returns ``(commission_paise, contribution_after_commission_paise)``.
    """
    commission = apply_bps(net_selling_price_paise, aggregator_commission_bps)
    return commission, net_selling_price_paise - commission
