from __future__ import annotations

import re
from decimal import Decimal, InvalidOperation
from typing import Any

_UNIT_BASE = {
    "g": (Decimal("0.001"), "kg"),
    "kg": (Decimal("1"), "kg"),
    "ml": (Decimal("0.001"), "L"),
    "l": (Decimal("1"), "L"),
    "each": (Decimal("1"), "each"),
    # Produce/manual count labels occasionally leak through as non-standard
    # units; treat them as a single countable pack rather than dropping the
    # product out of grouping entirely.
    "bunch": (Decimal("1"), "each"),
    "bunches": (Decimal("1"), "each"),
    "punnet": (Decimal("1"), "each"),
    "punnets": (Decimal("1"), "each"),
    "pack": (Decimal("1"), "each"),
    "packs": (Decimal("1"), "each"),
}


def base_measure(
    pack_quantity: Decimal | float | int | str | None, pack_unit: str | None
) -> tuple[Decimal | None, str | None]:
    if pack_quantity is None or not pack_unit:
        return None, None
    try:
        quantity = Decimal(str(pack_quantity))
    except (InvalidOperation, ValueError):
        return None, None
    if quantity <= 0:
        return None, None
    unit = str(pack_unit).strip().lower()
    scale = _UNIT_BASE.get(unit)
    if scale is None:
        return None, None
    factor, base_unit = scale
    converted = (quantity * factor).quantize(Decimal("0.0001"))
    return converted, base_unit


def normalize_gtin(value: Any) -> str | None:
    """Return digits-only GTIN (8-14 digits) or None when malformed/absent."""
    if value is None:
        return None
    digits = re.sub(r"\D", "", str(value))
    return digits if 8 <= len(digits) <= 14 else None
