"""Exact money and quantity arithmetic.

All persisted and validated monetary values are integer paise. Binary floats
are never used for money. Percentages use basis points (1% = 100 bps).
"""

from __future__ import annotations

from decimal import ROUND_HALF_UP, Decimal, InvalidOperation

PAISE_PER_RUPEE = 100
BASIS_POINTS = Decimal("10000")
_ONE = Decimal("1")


class MoneyError(ValueError):
    """Raised on invalid monetary input."""


def to_decimal(value: Decimal | int | str) -> Decimal:
    """Convert a safe scalar to Decimal; binary floats are rejected for money."""
    if isinstance(value, bool):
        raise MoneyError("Boolean is not a valid monetary value")
    if isinstance(value, Decimal):
        return value
    if isinstance(value, int):
        return Decimal(value)
    if isinstance(value, str):
        try:
            return Decimal(value.strip())
        except InvalidOperation as exc:
            raise MoneyError(f"Invalid decimal value: {value!r}") from exc
    raise MoneyError(f"Floats are not permitted for money/quantity arithmetic: {value!r}")


def quantize_paise(value: Decimal) -> int:
    """Round a Decimal rupee amount to integer paise (half-up)."""
    return int((value * PAISE_PER_RUPEE).quantize(_ONE, rounding=ROUND_HALF_UP))


def rupees_to_paise(amount: Decimal | int | str) -> int:
    """Convert an INR rupee amount to integer paise."""
    return quantize_paise(to_decimal(amount))


def apply_bps(amount_paise: int, bps: int) -> int:
    """Apply basis points to an integer paise amount with half-up rounding."""
    if amount_paise < 0:
        raise MoneyError("Amount must be non-negative")
    if bps < 0:
        raise MoneyError("Basis points must be non-negative")
    return int(
        (Decimal(amount_paise) * Decimal(bps) / BASIS_POINTS).quantize(_ONE, rounding=ROUND_HALF_UP)
    )


def quantize_quantity(value: Decimal, places: int = 6) -> Decimal:
    """Quantize a quantity to NUMERIC(18,6) precision (half-up)."""
    quantum = Decimal(1).scaleb(-places)
    return value.quantize(quantum, rounding=ROUND_HALF_UP)


def quantity_to_decimal(value: Decimal | int | str) -> Decimal:
    """Parse a quantity without permitting binary floats."""
    quantity = to_decimal(value)
    if quantity < 0:
        raise MoneyError("Quantity must be non-negative")
    return quantize_quantity(quantity)


def paise_to_rupee_decimal(paise: int) -> Decimal:
    """Convert integer paise to an exact two-decimal rupee Decimal."""
    return (Decimal(paise) / PAISE_PER_RUPEE).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


def paise_to_rupee_string(paise: int) -> str:
    """Render integer paise as a plain two-decimal rupee amount (no symbol)."""
    return f"{paise_to_rupee_decimal(paise):.2f}"


def format_inr(paise: int, *, symbol: bool = True) -> str:
    """Format paise as Indian-grouped INR text, e.g. ``₹3,520``."""
    negative = paise < 0
    whole, frac = divmod(abs(paise), PAISE_PER_RUPEE)
    whole_text = str(whole)
    if len(whole_text) > 3:
        last_three = whole_text[-3:]
        rest = whole_text[:-3]
        groups: list[str] = []
        while len(rest) > 2:
            groups.insert(0, rest[-2:])
            rest = rest[:-2]
        if rest:
            groups.insert(0, rest)
        grouped = ",".join([*groups, last_three])
    else:
        grouped = whole_text
    text = f"{grouped}.{frac:02d}" if frac else grouped
    prefix = "-" if negative else ""
    return f"{prefix}{'₹' if symbol else ''}{text}"


__all__ = [
    "BASIS_POINTS",
    "PAISE_PER_RUPEE",
    "MoneyError",
    "apply_bps",
    "format_inr",
    "paise_to_rupee_decimal",
    "paise_to_rupee_string",
    "quantity_to_decimal",
    "quantize_paise",
    "quantize_quantity",
    "rupees_to_paise",
    "to_decimal",
]
