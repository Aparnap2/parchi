"""Deterministic landed-cost anomaly detection matrix (Feature C)."""

from __future__ import annotations

from dataclasses import replace
from datetime import date, timedelta
from decimal import Decimal

from parchi.domain.landed_cost_anomaly import (
    ANOMALY_STATUSES,
    CANONICAL_UNIT_MISMATCH,
    INCOMPATIBLE_BASIS,
    INSUFFICIENT_DATA,
    NORMAL,
    PACK_SIZE_MISMATCH,
    PRICE_DECREASE,
    PRICE_INCREASE,
    REVIEW_REQUIRED_STATUSES,
    SUSPICIOUS_LOW,
    AnomalyThresholds,
    LandedCostObservationRecord,
    detect_landed_cost_anomaly,
)

BASELINE_VERSION = "landed-cost-baseline-v1-fixture"
CURRENT_DAY = date(2026, 12, 27)
THRESHOLDS = AnomalyThresholds(
    percentage_threshold_bps=2500,
    minimum_observations=3,
    baseline_window=12,
    max_baseline_age_days=90,
    suspicious_low_fraction_bps=2000,
    absolute_threshold_paise=None,
)


def _obs(
    observation_id: str,
    observed_on: date,
    cost: int,
    *,
    sku_id: str = "sku-paneer",
    expected_canonical_unit: str = "g",
    canonical_unit: str = "g",
    outlet_id: str = "outlet-1",
    vendor_id: str = "vendor-1",
    pack_id: str = "pack-1kg",
    pack_base_quantity: Decimal = Decimal("1000"),
    pack_base_unit: str = "g",
    gst_rate_bps: int = 500,
    itc_status: str = "ineligible",
    price_basis: str = "invoice_tax_exclusive",
    confirmed: bool = True,
) -> LandedCostObservationRecord:
    return LandedCostObservationRecord(
        observation_id=observation_id,
        observed_on=observed_on,
        sku_id=sku_id,
        canonical_unit=canonical_unit,
        expected_canonical_unit=expected_canonical_unit,
        outlet_id=outlet_id,
        vendor_id=vendor_id,
        pack_id=pack_id,
        pack_base_quantity=pack_base_quantity,
        pack_base_unit=pack_base_unit,
        gst_rate_bps=gst_rate_bps,
        itc_status=itc_status,
        price_basis=price_basis,
        landed_cost_per_unit_paise=cost,
        confirmed=confirmed,
        source_ref=f"test:{observation_id}",
    )


def _history(costs: list[int], **overrides: object) -> list[LandedCostObservationRecord]:
    return [
        _obs(
            f"hist-{index}",
            CURRENT_DAY - timedelta(days=len(costs) - index + 1),
            cost,
            **overrides,  # type: ignore[arg-type]
        )
        for index, cost in enumerate(costs)
    ]


def _current(cost: int, **overrides: object) -> LandedCostObservationRecord:
    return _obs("current", CURRENT_DAY, cost, **overrides)  # type: ignore[arg-type]


def _run(
    current: LandedCostObservationRecord,
    history: list[LandedCostObservationRecord],
    thresholds: AnomalyThresholds = THRESHOLDS,
):
    return detect_landed_cost_anomaly(
        current=current,
        history=history,
        thresholds=thresholds,
        baseline_version=BASELINE_VERSION,
    )


def test_status_vocabulary_and_review_set_are_frozen() -> None:
    assert ANOMALY_STATUSES == (
        NORMAL,
        PRICE_INCREASE,
        PRICE_DECREASE,
        SUSPICIOUS_LOW,
        INSUFFICIENT_DATA,
        INCOMPATIBLE_BASIS,
        PACK_SIZE_MISMATCH,
        CANONICAL_UNIT_MISMATCH,
    )
    expected = {
        PRICE_INCREASE,
        PRICE_DECREASE,
        SUSPICIOUS_LOW,
        PACK_SIZE_MISMATCH,
        CANONICAL_UNIT_MISMATCH,
        INCOMPATIBLE_BASIS,
    }
    assert expected == REVIEW_REQUIRED_STATUSES
    assert NORMAL not in REVIEW_REQUIRED_STATUSES
    assert INSUFFICIENT_DATA not in REVIEW_REQUIRED_STATUSES


def test_insufficient_data_never_invents_an_estimate() -> None:
    result = _run(_current(40000), [])
    assert result.status == INSUFFICIENT_DATA
    assert result.requires_review is False
    assert result.baseline_median_paise is None
    assert result.absolute_change_paise is None
    assert result.percentage_change_bps is None
    assert result.baseline_sample_count == 0
    assert "No estimate was invented" in result.explanation
    assert result.baseline_version == BASELINE_VERSION


def test_insufficient_data_below_minimum_observations() -> None:
    result = _run(_current(40000), _history([40000, 41000]))
    assert result.status == INSUFFICIENT_DATA
    assert result.baseline_sample_count == 2
    assert "minimum 3 required" in result.explanation


def test_within_threshold_is_normal_and_not_reviewed() -> None:
    result = _run(_current(12400), _history([10000, 10000, 10000]))
    assert result.status == NORMAL
    assert result.requires_review is False
    assert result.baseline_median_paise == 10000
    assert result.absolute_change_paise == 2400
    assert result.percentage_change_bps == 2400
    assert "Within configured threshold" in result.explanation
    assert "threshold 25.00%" in result.explanation


def test_increase_at_exact_percentage_threshold_triggers_review_only() -> None:
    result = _run(_current(12500), _history([10000, 10000, 10000]))
    assert result.status == PRICE_INCREASE
    assert result.requires_review is True
    assert result.baseline_median_paise == 10000
    assert result.absolute_change_paise == 2500
    assert result.percentage_change_bps == 2500
    assert "No price, invoice or dispute was changed automatically." in result.explanation
    assert result.threshold_percentage_bps == 2500


def test_decrease_beyond_threshold_is_flagged() -> None:
    result = _run(_current(7500), _history([10000, 10000, 10000]))
    assert result.status == PRICE_DECREASE
    assert result.requires_review is True
    assert result.absolute_change_paise == -2500
    assert result.percentage_change_bps == -2500
    assert "Landed-cost decrease" in result.explanation


def test_absolute_threshold_requires_both_conditions() -> None:
    history = _history([10000, 10000, 10000])
    pct_high = replace(THRESHOLDS, percentage_threshold_bps=1000, absolute_threshold_paise=500)
    # +6% is below the percentage threshold even though the absolute change exceeds 500.
    below_pct = _run(_current(10600), history, pct_high)
    assert below_pct.status == NORMAL
    assert below_pct.requires_review is False
    assert below_pct.threshold_absolute_paise == 500

    at_both = _run(_current(11000), history, pct_high)
    assert at_both.status == PRICE_INCREASE
    assert at_both.requires_review is True

    abs_high = replace(THRESHOLDS, percentage_threshold_bps=500, absolute_threshold_paise=2000)
    # +6% clears the percentage threshold but is below the 2000-paise absolute floor.
    below_abs = _run(_current(10600), history, abs_high)
    assert below_abs.status == NORMAL

    at_abs = _run(_current(12000), history, abs_high)
    assert at_abs.status == PRICE_INCREASE


def test_suspicious_zero_and_low_costs_are_flagged_not_auto_changed() -> None:
    zero = _run(_current(0), _history([10000, 10000, 10000]))
    assert zero.status == SUSPICIOUS_LOW
    assert zero.requires_review is True
    assert "Suspiciously low/zero" in zero.explanation
    assert "no price was changed automatically" in zero.explanation

    low = _run(_current(1999), _history([10000, 10000, 10000]))
    assert low.status == SUSPICIOUS_LOW

    # Exactly 20% of median is not "below" the suspicious-low fraction.
    boundary = _run(_current(2000), _history([10000, 10000, 10000]))
    assert boundary.status == PRICE_DECREASE


def test_zero_median_history_is_handled_without_division_by_zero() -> None:
    both_zero = _run(_current(0), _history([0, 0, 0]))
    assert both_zero.status == SUSPICIOUS_LOW
    assert both_zero.percentage_change_bps is None

    positive_current = _run(_current(500), _history([0, 0, 0]))
    assert positive_current.status == INCOMPATIBLE_BASIS
    assert positive_current.requires_review is True
    assert "percentage change is undefined" in positive_current.explanation


def test_stale_observations_are_excluded_not_used_in_median() -> None:
    history = [
        _obs("old-1", CURRENT_DAY - timedelta(days=91), 5000),
        _obs("old-2", CURRENT_DAY - timedelta(days=120), 5000),
        _obs("old-3", CURRENT_DAY - timedelta(days=200), 5000),
    ]
    result = _run(_current(40000), history)
    assert result.status == INSUFFICIENT_DATA
    assert result.excluded_older_than_days == 3
    assert result.baseline_median_paise is None
    assert "Excluded 3 stale observation(s) older than 90 days" in result.explanation


def test_stale_and_fresh_observations_only_fresh_form_baseline() -> None:
    history = [
        _obs("old", CURRENT_DAY - timedelta(days=91), 1),
        *_history([10000, 10000, 10000]),
    ]
    result = _run(_current(12000), history)
    assert result.status == NORMAL
    assert result.baseline_median_paise == 10000
    assert result.excluded_older_than_days == 1


def test_same_day_observations_are_not_in_history() -> None:
    history = [_obs(f"same-day-{index}", CURRENT_DAY, 10000) for index in range(4)]
    result = _run(_current(40000), history)
    assert result.status == INSUFFICIENT_DATA
    assert result.baseline_sample_count == 0


def test_history_context_filters_are_enforced() -> None:
    base = _history([10000, 10000, 10000])
    other_sku = [replace(item, sku_id="other-sku") for item in base]
    other_outlet = [replace(item, outlet_id="other-outlet") for item in base]
    other_vendor = [replace(item, vendor_id="other-vendor") for item in base]
    unconfirmed = [replace(item, confirmed=False) for item in base]
    duplicate_id = [replace(item, observation_id="current") for item in base]

    for history in (
        other_sku,
        other_outlet,
        other_vendor,
        unconfirmed,
        duplicate_id,
    ):
        result = _run(_current(40000), history)
        assert result.status == INSUFFICIENT_DATA

    # A duplicate current id is skipped, not treated as valid baseline history.
    mixed = [
        *base,
        replace(
            _current(40000),
            observation_id="current",
            observed_on=CURRENT_DAY - timedelta(days=1),
        ),
    ]
    result = _run(_current(40000), mixed)
    assert result.status == PRICE_INCREASE
    assert result.baseline_sample_count == 3
    assert result.baseline_median_paise == 10000


def test_incompatible_tax_basis_is_never_compared() -> None:
    base = _history([10000, 10000, 10000])
    for history in (
        [replace(item, gst_rate_bps=1200) for item in base],
        [replace(item, itc_status="eligible") for item in base],
        [replace(item, price_basis="invoice_tax_inclusive") for item in base],
    ):
        result = _run(_current(40000), history)
        assert result.status == INCOMPATIBLE_BASIS
        assert result.requires_review is True
        assert result.baseline_median_paise is None
        assert result.excluded_incompatible_basis == 3
        assert "No incompatible comparison was made" in result.explanation


def test_mixed_basis_uses_only_compatible_history() -> None:
    history = [
        *_history([10000, 10000, 10000]),
        _obs("other-gst", CURRENT_DAY - timedelta(days=1), 1, gst_rate_bps=1200),
    ]
    result = _run(_current(11000), history)
    assert result.status == NORMAL
    assert result.baseline_median_paise == 10000
    assert result.excluded_incompatible_basis == 1


def test_current_pack_and_unit_mismatches_are_explicit() -> None:
    history = _history([10000, 10000, 10000])

    pack_qty = _run(_current(40000, pack_base_quantity=Decimal("0")), history)
    assert pack_qty.status == PACK_SIZE_MISMATCH
    assert pack_qty.requires_review is True
    assert "not > 0" in pack_qty.explanation

    pack_unit = _run(_current(40000, pack_base_unit="ml"), history)
    assert pack_unit.status == PACK_SIZE_MISMATCH
    assert "does not match canonical unit" in pack_unit.explanation

    unit = _run(_current(40000, canonical_unit="kg"), history)
    assert unit.status == CANONICAL_UNIT_MISMATCH
    assert unit.requires_review is True
    assert "SKU canonical unit is g" in unit.explanation


def test_historical_unit_and_pack_mismatches_are_excluded() -> None:
    wrong_unit = _run(_current(40000), _history([10000, 10000, 10000], canonical_unit="kg"))
    assert wrong_unit.status == CANONICAL_UNIT_MISMATCH
    assert "none use canonical unit 'g'" in wrong_unit.explanation

    invalid_pack_qty = _run(
        _current(40000),
        _history([10000, 10000, 10000], pack_base_quantity=Decimal("0")),
    )
    assert invalid_pack_qty.status == PACK_SIZE_MISMATCH
    assert invalid_pack_qty.excluded_invalid_pack == 3

    invalid_pack_unit = _run(
        _current(40000),
        _history([10000, 10000, 10000], pack_base_unit="ml"),
    )
    assert invalid_pack_unit.status == PACK_SIZE_MISMATCH


def test_mixed_valid_and_invalid_packs_use_only_valid_history() -> None:
    history = [
        *_history([10000, 10000, 10000]),
        _obs("bad-pack", CURRENT_DAY - timedelta(days=1), 1, pack_base_unit="ml"),
    ]
    result = _run(_current(11000), history)
    assert result.status == NORMAL
    assert result.excluded_invalid_pack == 1
    assert result.baseline_median_paise == 10000


def test_trailing_window_and_median_rounding() -> None:
    thresholds = replace(THRESHOLDS, baseline_window=3, minimum_observations=1)
    history = _history([100, 30000, 10000, 10000, 10000])
    # Window keeps the last three chronological observations: 10000, 10000, 10000.
    result = _run(_current(11000), history, thresholds)
    assert result.status == NORMAL
    assert result.baseline_sample_count == 3
    assert result.baseline_median_paise == 10000
    assert "10000, 10000, 10000 paise" in result.explanation

    even_history = _history([10000, 10001, 20000])
    even_thresholds = replace(THRESHOLDS, baseline_window=3, minimum_observations=3)
    # sorted trailing 3 = 10000, 10001, 20000 -> median 10001.
    assert _run(_current(10001), even_history, even_thresholds).baseline_median_paise == 10001

    pair_history = _history([10000, 10001])
    pair_thresholds = replace(THRESHOLDS, minimum_observations=2)
    # (10000 + 10001) / 2 = 10000.5 -> ROUND_HALF_UP => 10001.
    assert _run(_current(10001), pair_history, pair_thresholds).baseline_median_paise == 10001


def test_zero_percentage_threshold_with_zero_change_stays_normal() -> None:
    thresholds = replace(THRESHOLDS, percentage_threshold_bps=0)
    result = _run(_current(10000), _history([10000, 10000, 10000]), thresholds)
    assert result.status == NORMAL
    assert result.requires_review is False


def test_detection_is_order_independent_and_deterministic() -> None:
    history = _history([10000, 12000, 11000, 9000, 13000])
    current = _current(17000)
    first = _run(current, history)
    reversed_result = _run(current, list(reversed(history)))
    assert first == reversed_result
    assert first.status == PRICE_INCREASE
    assert first.baseline_median_paise == 11000
