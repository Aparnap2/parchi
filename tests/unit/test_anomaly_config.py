"""Versioned anomaly threshold configuration and role permission tests."""

from __future__ import annotations

import re
from pathlib import Path

import pytest
import yaml

from parchi.config import get_anomaly_config, get_roles_registry


def _write_config(tmp_path: Path, payload: dict[str, object]) -> Path:
    tmp_path.mkdir(parents=True, exist_ok=True)
    (tmp_path / "landed_cost_anomaly.yaml").write_text(yaml.safe_dump(payload), encoding="utf-8")
    return tmp_path


def test_default_config_matches_codified_thresholds() -> None:
    config = get_anomaly_config()
    assert config.version == 1
    assert config.default.percentage_threshold_bps == 2500
    assert config.default.minimum_observations == 3
    assert config.default.baseline_window == 12
    assert config.default.max_baseline_age_days == 90
    assert config.default.suspicious_low_fraction_bps == 2000
    assert config.default.absolute_threshold_paise is None
    assert re.fullmatch(r"landed-cost-baseline-v1-[0-9a-f]{12}", config.baseline_version)


def test_sku_overrides_inherit_omitted_fields_and_fall_back_to_default() -> None:
    config = get_anomaly_config()
    paneer = config.thresholds_for("PANEER")
    assert paneer.percentage_threshold_bps == 2000
    assert paneer.absolute_threshold_paise == 1000
    assert paneer.minimum_observations == 3
    assert paneer.baseline_window == 12
    assert paneer.suspicious_low_fraction_bps == 2000

    ghee = config.thresholds_for("ghee")
    assert ghee.percentage_threshold_bps == 1500
    assert ghee.absolute_threshold_paise == 2000

    assert config.thresholds_for("ONION") == config.default


def test_baseline_version_is_deterministic_and_changes_with_thresholds(tmp_path: Path) -> None:
    first = get_anomaly_config()
    second = get_anomaly_config()
    assert first.baseline_version == second.baseline_version

    changed_dir = _write_config(
        tmp_path / "changed",
        {
            "version": 2,
            "thresholds": {
                "percentage_threshold_bps": 2600,
                "minimum_observations": 3,
                "baseline_window": 12,
                "max_baseline_age_days": 90,
                "suspicious_low_fraction_bps": 2000,
                "absolute_threshold_paise": None,
            },
            "sku_overrides": {},
        },
    )
    changed = get_anomaly_config(str(changed_dir))
    assert changed.version == 2
    assert changed.default.percentage_threshold_bps == 2600
    assert changed.baseline_version != first.baseline_version
    assert changed.baseline_version.startswith("landed-cost-baseline-v2-")

    same_values_new_version_dir = _write_config(
        tmp_path / "same-values-new-version",
        {
            "version": 2,
            "thresholds": {
                "percentage_threshold_bps": 2500,
                "minimum_observations": 3,
                "baseline_window": 12,
                "max_baseline_age_days": 90,
                "suspicious_low_fraction_bps": 2000,
                "absolute_threshold_paise": None,
            },
            "sku_overrides": {
                "PANEER": {"percentage_threshold_bps": 2000, "absolute_threshold_paise": 1000},
                "GHEE": {"percentage_threshold_bps": 1500, "absolute_threshold_paise": 2000},
            },
        },
    )
    # Version participates in the digest even when thresholds are unchanged.
    assert get_anomaly_config(str(same_values_new_version_dir)).baseline_version != (
        first.baseline_version
    )


@pytest.mark.parametrize(
    "payload",
    [
        {"thresholds": {"percentage_threshold_bps": -1}},
        {"thresholds": {"minimum_observations": 0}},
        {"thresholds": {"baseline_window": 0}},
        {"thresholds": {"max_baseline_age_days": -1}},
        {"thresholds": {"suspicious_low_fraction_bps": -1}},
        {"thresholds": {"absolute_threshold_paise": -1}},
        {"thresholds": {}, "sku_overrides": {"PANEER": {"percentage_threshold_bps": -5}}},
    ],
)
def test_invalid_thresholds_fail_loudly(tmp_path: Path, payload: dict[str, object]) -> None:
    config_dir = _write_config(tmp_path, payload)
    with pytest.raises(ValueError):
        get_anomaly_config(str(config_dir))


def test_food_cost_permissions_are_limited_to_owner_and_accountant() -> None:
    roles = get_roles_registry()
    for permission in ("classify_purchase_settlement", "review_landed_cost_anomaly"):
        assert roles.has_permission("owner", permission)
        assert roles.has_permission("accountant", permission)
        for denied in ("head_chef", "store_helper"):
            assert not roles.has_permission(denied, permission)
