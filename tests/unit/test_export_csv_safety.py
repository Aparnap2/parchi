"""Unit tests for issue #2: CSV formula injection neutralization."""

from __future__ import annotations

import pytest

from parchi.services.exports import _csv_safe


@pytest.mark.unit
@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("=SUM(A1:A2)", "'=SUM(A1:A2)"),
        ("+CMD|'/C calc'!A0", "'+CMD|'/C calc'!A0"),
        ("@HYPERLINK('https://evil.example')", "'@HYPERLINK('https://evil.example')"),
        ("-1+1", "'-1+1"),
        ("\t=1+1", "'\t=1+1"),
        ("\r=1+1", "'\r=1+1"),
        ("-25.00", "-25.00"),
        ("Fresh Farm Traders", "Fresh Farm Traders"),
        ("", ""),
        (42, 42),
    ],
)
def test_csv_safe_neutralizes_formulas_without_corrupting_numbers(
    raw: object, expected: object
) -> None:
    assert _csv_safe(raw) == expected
