"""Unit tests for deterministic purchase settlement classification (Feature A)."""

from __future__ import annotations

from typing import Any

import pytest

from parchi.domain.settlement import (
    DEFAULT_PAYMENT_STATUS,
    DEFAULT_SETTLEMENT_CHANNEL,
    PAYMENT_STATUSES,
    SETTLEMENT_CHANNELS,
    resolve_settlement_classification,
    validate_payment_status,
    validate_settlement_channel,
)
from parchi.errors import ValidationError


def test_settlement_channel_vocabulary_is_frozen() -> None:
    assert SETTLEMENT_CHANNELS == (
        "direct_bank",
        "cash",
        "upi",
        "aggregator_payout_offset",
        "vendor_credit",
        "unknown",
    )
    assert PAYMENT_STATUSES == ("unpaid", "partially_paid", "paid", "unknown")
    assert DEFAULT_SETTLEMENT_CHANNEL == "unknown"
    assert DEFAULT_PAYMENT_STATUS == "unknown"


@pytest.mark.parametrize("channel", SETTLEMENT_CHANNELS)
def test_all_documented_channels_are_accepted(channel: str) -> None:
    assert validate_settlement_channel(channel) == channel
    assert validate_settlement_channel(f"  {channel.upper()}  ") == channel


@pytest.mark.parametrize(
    "bad",
    ["", "   ", "cheque", "bank_transfer", "aggregator_commission", "cash; drop table"],
)
def test_unknown_channels_fail_closed(bad: str) -> None:
    with pytest.raises(ValidationError):
        validate_settlement_channel(bad)


def test_none_channel_defaults_to_unknown() -> None:
    assert validate_settlement_channel(None) == "unknown"


@pytest.mark.parametrize("status", PAYMENT_STATUSES)
def test_payment_statuses_are_independent_and_validated(status: str) -> None:
    assert validate_payment_status(status) == status
    assert validate_payment_status(status.upper()) == status


def test_unknown_payment_status_fails_closed() -> None:
    with pytest.raises(ValidationError):
        validate_payment_status("settled")


def test_vendor_default_applies_when_no_purchase_override() -> None:
    assert resolve_settlement_classification(vendor_default_channel="cash") == (
        "cash",
        "vendor_default",
    )


def test_per_purchase_override_wins_over_vendor_default() -> None:
    assert resolve_settlement_classification(
        vendor_default_channel="direct_bank",
        per_purchase_channel="aggregator_payout_offset",
    ) == ("aggregator_payout_offset", "per_purchase_override")
    assert resolve_settlement_classification(
        vendor_default_channel="cash",
        per_purchase_channel="vendor_credit",
    ) == ("vendor_credit", "per_purchase_override")


def test_missing_vendor_default_and_override_is_unknown() -> None:
    assert resolve_settlement_classification(vendor_default_channel=None) == (
        "unknown",
        "default_unknown",
    )


def test_vendor_default_unknown_is_explicitly_sourced_from_vendor() -> None:
    assert resolve_settlement_classification(vendor_default_channel="unknown") == (
        "unknown",
        "vendor_default",
    )


@pytest.mark.parametrize("bad", ["", "cash?", "aggregator commission"])
def test_resolution_validates_both_sources(bad: str) -> None:
    with pytest.raises(ValidationError):
        resolve_settlement_classification(vendor_default_channel=bad)
    with pytest.raises(ValidationError):
        resolve_settlement_classification(vendor_default_channel="cash", per_purchase_channel=bad)


def test_effective_settlement_summary_matches_resolver_for_unknown_vendor_default() -> None:
    from types import SimpleNamespace

    from parchi.services import settlements

    class _NoRow:
        def scalar_one_or_none(self) -> None:
            return None

    class _FakeSession:
        def execute(self, *_args: Any, **_kwargs: Any) -> _NoRow:
            return _NoRow()

        def get(self, _model: Any, _identifier: Any) -> Any:
            return SimpleNamespace(default_settlement_channel="unknown")

    po = SimpleNamespace(id="po", organization_id="org", vendor_id="vendor")
    fake_session: Any = _FakeSession()
    channel, source, payment_status, note = settlements.effective_settlement_summary(
        fake_session,
        po,
    )
    assert (channel, source, payment_status, note) == ("unknown", "vendor_default", "unknown", "")
