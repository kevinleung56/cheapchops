from __future__ import annotations

from decimal import Decimal

import pytest

from cheapchop.ingestion.packsize import parse_pack_size


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("250g", (Decimal("250"), "g")),
        ("500 g", (Decimal("500"), "g")),
        ("1 Each", (Decimal("1"), "each")),
        ("2L", (Decimal("2"), "L")),
        ("700mL", (Decimal("700"), "mL")),
        ("6 Pack", (Decimal("6"), "each")),
        ("8pk", (Decimal("8"), "each")),
        ("4 x 125g", (Decimal("500"), "g")),
        ("2 x 1.5L", (Decimal("3.0"), "L")),
        ("approx. 800 g", (Decimal("800"), "g")),
        ("1.5kg", (Decimal("1.5"), "kg")),
        ("per kg", (None, None)),
        ("", (None, None)),
        (None, (None, None)),
    ],
)
def test_parse_pack_size(text, expected):
    assert parse_pack_size(text) == expected
