from __future__ import annotations

from parchi.tools.schemas import DishIngredientInput, SimulateDishMarginInput
from parchi.tools.simulate_dish_margin import net_selling_from_commission, simulate_dish_margin

COSTS = {
    "sku_onion": 3,  # ₹30/kg -> 3 paise/g
    "sku_paneer": 40,  # ₹400/kg -> 40 paise/g
    "sku_oil": 142,  # ~₹142/litre -> 142 paise/ml? explicit test fixture
}


def test_dish_margin_exact_food_cost(units_registry, tax_registry) -> None:
    request = SimulateDishMarginInput(
        dish_name="Paneer Butter Masala",
        menu_price_paise=20000,
        menu_price_includes_tax=True,
        output_tax_rate_bps=500,
        ingredients=[
            DishIngredientInput(sku_id="sku_onion", quantity_per_portion=0.2, unit="kg"),
            DishIngredientInput(sku_id="sku_paneer", quantity_per_portion=100, unit="g"),
        ],
    )
    out = simulate_dish_margin(
        request, COSTS, units_registry=units_registry, tax_registry=tax_registry
    )
    assert out.status == "ok"
    assert out.ingredient_cost_paise == 600 + 4000
    assert out.net_selling_price_paise == 19048
    assert out.ingredient_gross_profit_paise == 19048 - 4600
    assert out.food_cost_pct is not None
    assert abs(out.food_cost_pct - 24.1495) < 0.001
    assert [line.sku_id for line in out.breakdown] == ["sku_onion", "sku_paneer"]
    assert out.breakdown[0].unit_cost_paise == 3


def test_default_output_tax_rate_from_profile(units_registry, tax_registry) -> None:
    request = SimulateDishMarginInput(
        dish_name="Test",
        menu_price_paise=10500,
        menu_price_includes_tax=True,
        ingredients=[DishIngredientInput(sku_id="sku_onion", quantity_per_portion=1000, unit="g")],
    )
    out = simulate_dish_margin(
        request, COSTS, units_registry=units_registry, tax_registry=tax_registry
    )
    assert out.net_selling_price_paise == 10000  # 5% profile removed from inclusive price


def test_missing_cost_returns_missing_cost(units_registry, tax_registry) -> None:
    request = SimulateDishMarginInput(
        dish_name="Mystery",
        menu_price_paise=10000,
        menu_price_includes_tax=False,
        ingredients=[DishIngredientInput(sku_id="sku_unknown", quantity_per_portion=100, unit="g")],
    )
    out = simulate_dish_margin(
        request, COSTS, units_registry=units_registry, tax_registry=tax_registry
    )
    assert out.status == "missing_cost"
    assert out.ingredient_cost_paise is None
    assert out.food_cost_pct is None


def test_invalid_unit_returns_invalid_unit(units_registry, tax_registry) -> None:
    request = SimulateDishMarginInput(
        dish_name="Bad Unit",
        menu_price_paise=10000,
        menu_price_includes_tax=False,
        ingredients=[DishIngredientInput(sku_id="sku_onion", quantity_per_portion=1, unit="peti")],
    )
    out = simulate_dish_margin(
        request, COSTS, units_registry=units_registry, tax_registry=tax_registry
    )
    assert out.status == "invalid_unit"


def test_discount_and_exclusive_menu_price(units_registry, tax_registry) -> None:
    request = SimulateDishMarginInput(
        dish_name="Discount",
        menu_price_paise=15000,
        menu_price_includes_tax=False,
        discount_paise=3000,
        ingredients=[DishIngredientInput(sku_id="sku_onion", quantity_per_portion=1000, unit="g")],
    )
    out = simulate_dish_margin(
        request, COSTS, units_registry=units_registry, tax_registry=tax_registry
    )
    assert out.net_selling_price_paise == 12000
    assert out.ingredient_cost_paise == 3000
    assert out.food_cost_pct == 25.0


def test_aggregator_commission_is_reported_separately() -> None:
    commission, contribution = net_selling_from_commission(20000, 3000)
    assert commission == 6000
    assert contribution == 14000
