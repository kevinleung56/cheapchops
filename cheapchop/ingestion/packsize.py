from __future__ import annotations

import re
from decimal import Decimal

_UNIT_MAP = {
    "g": "g",
    "gm": "g",
    "gms": "g",
    "gram": "g",
    "grams": "g",
    "kg": "kg",
    "kgs": "kg",
    "kilogram": "kg",
    "kilograms": "kg",
    "ml": "mL",
    "mls": "mL",
    "millilitre": "mL",
    "millilitres": "mL",
    "milliliter": "mL",
    "milliliters": "mL",
    "l": "L",
    "lt": "L",
    "litre": "L",
    "litres": "L",
    "liter": "L",
    "liters": "L",
    "ea": "each",
    "each": "each",
    "pk": "each",
    "pack": "each",
    "packs": "each",
}

_UNIT_PATTERN = r"kg|kgs|kilograms?|gms?|grams?|g|mls?|millilit(?:re|er)s?|lts?|lit(?:re|er)s?|l|each|ea|packs?|pk"
_COMBO_RE = re.compile(
    rf"(?<![\d.])(\d+)\s*[x×]\s*(\d+(?:\.\d+)?)\s*({_UNIT_PATTERN})\b", re.IGNORECASE
)
_SINGLE_RE = re.compile(
    rf"(?<![\d.])(\d+(?:\.\d+)?)\s*({_UNIT_PATTERN})\b", re.IGNORECASE
)


def parse_pack_size(text: str | None) -> tuple[Decimal | None, str | None]:
    """Parse a retailer pack-size string into (quantity, unit) or (None, None)."""
    if not text:
        return None, None
    cleaned = (
        text.strip()
        .replace("×", "x")
        .replace(",", ".")
        .replace("approx.", " ")
        .replace("approx", " ")
    )
    combo = _COMBO_RE.search(cleaned)
    if combo:
        count = Decimal(combo.group(1))
        each_qty = Decimal(combo.group(2))
        unit = _UNIT_MAP.get(combo.group(3).lower())
        if unit is not None:
            return count * each_qty, unit
    single = _SINGLE_RE.search(cleaned)
    if single:
        unit = _UNIT_MAP.get(single.group(2).lower())
        if unit is not None:
            return Decimal(single.group(1)), unit
    return None, None
