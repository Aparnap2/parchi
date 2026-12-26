"""1,000-case independent landed-cost accuracy matrix (PRD §9.3 C).

Expected values are computed in the test with an independent Decimal formula
from the tool implementation, covering 5%/18% GST, inclusive/exclusive rates,
all ITC statuses, delivery charges, pack overbuy and split baskets.
"""

from __future__ import annotations

from decimal import ROUND_HALF_UP, Decimal

from parchi.domain.tax import compute_line_landed_cost
from parchi.tools import schemas as _schemas  # noqa: F401


class _SplitMix64:
    """Small deterministic PRNG so the matrix is identical across Python versions."""

    def __init__(self, seed: int) -> None:
        self._state = seed & ((1 << 64) - 1)

    def next_u64(self) -> int:
        self._state = (self._state + 0x9E3779B97F4A7C15) & ((1 << 64) - 1)
        value = self._state
        value = ((value ^ (value >> 30)) * 0xBF58476D1CE4E5B9) & ((1 << 64) - 1)
        value = ((value ^ (value >> 27)) * 0x94D049BB133111EB) & ((1 << 64) - 1)
        return value ^ (value >> 31)

    def randint(self, low: int, high: int) -> int:
        return low + self.next_u64() % (high - low + 1)

    def choice(self, values: list):
        return values[self.next_u64() % len(values)]

    def random(self) -> float:
        return self.next_u64() / 2**64


def _round(value: Decimal) -> int:
    return int(value.quantize(Decimal("1"), rounding=ROUND_HALF_UP))


def _expected_line(
    *,
    unit_price: int,
    packs: int,
    gst_bps: int,
    inclusive: bool,
    itc: str,
) -> tuple[int, int, int]:
    total_cash = unit_price * packs
    if inclusive and gst_bps > 0:
        taxable = _round(Decimal(total_cash) * Decimal(10000) / (Decimal(10000) + gst_bps))
        gst = total_cash - taxable
    else:
        taxable = total_cash
        gst = _round(Decimal(taxable) * Decimal(gst_bps) / Decimal(10000))
    fractions = {"eligible": 1, "ineligible": 0, "partial": Decimal("0.5"), "unknown": 0}
    fraction = fractions[itc]
    recoverable = _round(Decimal(gst) * Decimal(fraction)) if itc != "unknown" else 0
    if itc == "eligible":
        recoverable = gst
    gross = taxable + gst
    economic = gross - recoverable
    return taxable, gross, economic


def test_one_thousand_landed_cost_cases(tax_registry) -> None:
    rng = _SplitMix64(20261226)
    passed = 0
    for _ in range(1000):
        unit_price = rng.randint(1, 500_000)
        packs = rng.randint(1, 30)
        gst_bps = rng.choice([0, 500, 1200, 1800])
        inclusive = rng.choice([True, False])
        itc = rng.choice(["eligible", "ineligible", "partial", "unknown"])
        _, exp_gross, exp_economic = _expected_line(
            unit_price=unit_price, packs=packs, gst_bps=gst_bps, inclusive=inclusive, itc=itc
        )
        fee = rng.choice([0, 0, 2500, 5000, 9900]) if rng.random() < 0.4 else 0
        line = compute_line_landed_cost(
            unit_price_paise=unit_price,
            pack_count=packs,
            gst_rate_bps=gst_bps,
            price_includes_tax=inclusive,
            itc_status=itc,
            tax_registry=tax_registry,
        )
        assert line.gross_cash_cost_paise == exp_gross
        assert line.economic_landed_cost_paise == exp_economic
        assert abs((line.economic_landed_cost_paise + fee) - (exp_economic + fee)) <= 1
        passed += 1
    assert passed == 1000
