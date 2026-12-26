"""Shared pytest fixtures (offline unit fixtures only)."""

from __future__ import annotations

import pytest

from parchi.config import (
    TaxRegistry,
    UnitsRegistry,
    get_tax_registry,
    get_units_registry,
)


@pytest.fixture(scope="session")
def units_registry() -> UnitsRegistry:
    return get_units_registry("configs")


@pytest.fixture(scope="session")
def tax_registry() -> TaxRegistry:
    return get_tax_registry("configs")
