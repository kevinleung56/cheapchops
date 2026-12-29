from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import datetime, timezone
from decimal import ROUND_HALF_UP, Decimal, DecimalException
from pathlib import Path
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from cheapchop.catalogue.queries import (
    GroupPrices,
    OfferView,
    get_group_prices,
    get_groups_prices,
)
from cheapchop.models import Recipe
from cheapchop.settings import Settings


@dataclass(frozen=True)
class RecipeSeedSummary:
    recipes: int


@dataclass(frozen=True)
class RecipeIngredientView:
    group_slug: str
    group_name: str | None
    group_category: str | None
    quantity: str | None
    note: str | None
    offer: OfferView | None
    portion_cost_cents: int | None = None


@dataclass(frozen=True)
class RecipeFeaturedView:
    group_slug: str
    group_name: str | None
    reason: str | None
    offer: OfferView | None


@dataclass(frozen=True)
class RecipeView:
    slug: str
    retailer_id: str
    retailer_name: str
    title: str
    description: str
    servings: int
    prep_minutes: int | None
    cook_minutes: int | None
    source: str
    model: str | None
    prompt_version: str | None
    generated_at: datetime
    ingredients: list[RecipeIngredientView]
    steps: list[str]
    featured_items: list[RecipeFeaturedView]
    estimated_total_cents: int | None
    estimated_portion_total_cents: int | None = None


_QUANTITY_RE = re.compile(
    r"^\s*(?:(\d+)\s+(\d+)\s*/\s*(\d+)|(\d+)\s*/\s*(\d+)|(\d+(?:\.\d+)?))(?:\s*(.*))?$"
)

_VOLUME_ML = {
    "tbsp": Decimal("15"),
    "tablespoon": Decimal("15"),
    "tablespoons": Decimal("15"),
    "tsp": Decimal("5"),
    "teaspoon": Decimal("5"),
    "teaspoons": Decimal("5"),
    "cup": Decimal("250"),
    "cups": Decimal("250"),
    "ml": Decimal("1"),
    "millilitre": Decimal("1"),
    "millilitres": Decimal("1"),
    "milliliter": Decimal("1"),
    "milliliters": Decimal("1"),
}
_VOLUME_L = {"l", "litre", "litres", "liter", "liters"}
_MASS_KG = {
    "g": Decimal("0.001"),
    "gram": Decimal("0.001"),
    "grams": Decimal("0.001"),
    "kg": Decimal("1"),
    "kilogram": Decimal("1"),
    "kilograms": Decimal("1"),
}
_PACK_UNITS = {
    "pack",
    "packs",
    "packet",
    "packets",
    "bag",
    "bags",
    "loaf",
    "loaves",
    "wheel",
    "wheels",
    "punnet",
    "punnets",
    "box",
    "boxes",
    "bunch",
    "bunches",
    "bottle",
    "bottles",
    "tin",
    "tins",
    "can",
    "cans",
    "jar",
    "jars",
}


def _parse_quantity(text: str | None) -> tuple[Decimal | None, str]:
    if not text:
        return None, ""
    match = _QUANTITY_RE.match(text.strip())
    if match is None:
        return None, ""
    try:
        if match.group(1) is not None:
            whole = Decimal(match.group(1))
            numerator = Decimal(match.group(2))
            denominator = Decimal(match.group(3))
            amount = whole + numerator / denominator
        elif match.group(4) is not None:
            numerator = Decimal(match.group(4))
            denominator = Decimal(match.group(5))
            amount = numerator / denominator
        else:
            amount = Decimal(match.group(6))
    except (DecimalException, ZeroDivisionError):
        return None, ""
    remainder = (match.group(7) or "").strip()
    return amount, remainder


def _round_cents(value: Decimal) -> int:
    return int(value.quantize(Decimal("1"), rounding=ROUND_HALF_UP))


def _portion_cost_cents(offer: OfferView | None, quantity: str | None) -> int | None:
    """Approximate the cost of the recipe quantity using the selected offer."""
    if offer is None:
        return None
    amount, remainder = _parse_quantity(quantity)
    if amount is None or amount <= 0:
        return offer.price_cents
    unit = remainder.split()[0].strip(".,").lower() if remainder else ""
    price = Decimal(offer.price_cents)
    base_quantity = offer.base_quantity if offer.base_quantity > 0 else Decimal("1")
    if unit in _VOLUME_ML:
        if offer.base_unit == "L":
            amount_l = (amount * _VOLUME_ML[unit]) / Decimal("1000")
            return _round_cents(price * (amount_l / base_quantity))
        return offer.price_cents
    if unit in _VOLUME_L:
        if offer.base_unit == "L":
            return _round_cents(price * (amount / base_quantity))
        return offer.price_cents
    if unit in _MASS_KG:
        if offer.base_unit == "kg":
            return _round_cents(
                price * ((amount * _MASS_KG[unit]) / base_quantity)
            )
        return offer.price_cents
    if unit in _PACK_UNITS:
        return _round_cents(price * amount)
    if not unit:
        if offer.base_unit == "each":
            return _round_cents(price * (amount / max(base_quantity, Decimal("1"))))
        return offer.price_cents
    return offer.price_cents


def _parse_datetime(value: Any) -> datetime:
    if isinstance(value, datetime):
        return value if value.tzinfo is not None else value.replace(tzinfo=timezone.utc)
    if isinstance(value, str) and value:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
        return parsed if parsed.tzinfo is not None else parsed.replace(tzinfo=timezone.utc)
    return datetime.now(timezone.utc)


def _validate_entries(entries: Any, *, label: str) -> list[dict[str, Any]]:
    if entries is None:
        return []
    if not isinstance(entries, list):
        raise ValueError(f"recipe {label} must be a list")
    cleaned: list[dict[str, Any]] = []
    for entry in entries:
        if not isinstance(entry, dict) or not entry.get("group_slug"):
            raise ValueError(f"recipe {label} entries need group_slug")
        cleaned.append({str(k): v for k, v in entry.items() if v is not None})
    return cleaned


def load_recipes_seed(session: Session, seed_path: Path) -> RecipeSeedSummary:
    import yaml

    data = yaml.safe_load(seed_path.read_text()) or {}
    rows = data.get("recipes") or []
    if not isinstance(rows, list):
        raise ValueError("recipes seed must contain a recipes list")
    count = 0
    seeded_slugs: set[str] = set()
    for row in rows:
        if not isinstance(row, dict):
            raise ValueError("recipe entries must be objects")
        slug = str(row.get("slug") or "").strip()
        retailer_id = str(row.get("retailer_id") or "").strip()
        title = str(row.get("title") or "").strip()
        description = str(row.get("description") or "").strip()
        if not slug or not retailer_id or not title or not description:
            raise ValueError("recipe needs slug, retailer_id, title and description")
        ingredients = _validate_entries(row.get("ingredients"), label="ingredients")
        featured = _validate_entries(row.get("featured_items"), label="featured_items")
        steps = [str(step) for step in (row.get("steps") or []) if str(step).strip()]
        if not ingredients or not steps:
            raise ValueError(f"recipe {slug} needs ingredients and steps")
        recipe = session.scalars(select(Recipe).where(Recipe.slug == slug)).first()
        if recipe is None:
            recipe = Recipe(slug=slug)
            session.add(recipe)
        recipe.retailer_id = retailer_id
        recipe.title = title
        recipe.description = description
        recipe.servings = int(row.get("servings") or 2)
        recipe.prep_minutes = (
            int(row["prep_minutes"]) if row.get("prep_minutes") is not None else None
        )
        recipe.cook_minutes = (
            int(row["cook_minutes"]) if row.get("cook_minutes") is not None else None
        )
        recipe.ingredients = ingredients
        recipe.steps = steps
        recipe.featured_items = featured
        recipe.source = str(row.get("source") or "agent-seed")
        recipe.model = str(row["model"]) if row.get("model") else None
        recipe.prompt_version = (
            str(row["prompt_version"]) if row.get("prompt_version") else None
        )
        recipe.generated_at = _parse_datetime(row.get("generated_at"))
        recipe.active = bool(row.get("active", True))
        seeded_slugs.add(slug)
        session.flush()
        count += 1
    if seeded_slugs:
        for stale in session.scalars(
            select(Recipe).where(
                Recipe.active.is_(True),
                Recipe.source == "agent-seed",
                Recipe.slug.not_in(seeded_slugs),
            )
        ).all():
            stale.active = False
    session.commit()
    return RecipeSeedSummary(recipes=count)


def _retailer_offer(offers: list[OfferView], retailer_id: str) -> OfferView | None:
    matching = [
        offer
        for offer in offers
        if offer.retailer_id == retailer_id
        and offer.freshness == "fresh"
        and offer.is_comparable
        and offer.availability != "unavailable"
    ]
    if not matching:
        return None
    return min(
        matching,
        key=lambda offer: (offer.unit_price_cents, offer.price_cents, offer.public_id),
    )


def _enrich_recipe(
    session: Session,
    recipe: Recipe,
    *,
    settings: Settings,
    now: datetime,
    group_cache: dict[str, Any],
    retailer_names: dict[str, str] | None = None,
) -> RecipeView:
    from cheapchop.models import Retailer

    if retailer_names is not None and recipe.retailer_id in retailer_names:
        retailer_name = retailer_names[recipe.retailer_id]
    else:
        retailer_row = session.get(Retailer, recipe.retailer_id)
        retailer_name = retailer_row.name if retailer_row is not None else recipe.retailer_id

    def group_data(group_slug: str) -> tuple[str | None, str | None, OfferView | None]:
        if group_slug not in group_cache:
            group_cache[group_slug] = get_group_prices(
                session, group_slug, settings=settings, now=now
            )
        prices = group_cache[group_slug]
        if prices is None:
            return None, None, None
        display_name = re.sub(r"\s*\((?:kg|L|each)\)\s*$", "", prices.group.name or "").strip()
        return (
            display_name or prices.group.name,
            prices.group.category,
            _retailer_offer(prices.offers, recipe.retailer_id),
        )

    ingredients: list[RecipeIngredientView] = []
    priced_total = 0
    priced_count = 0
    portion_total = 0
    portion_count = 0
    for entry in recipe.ingredients or []:
        group_slug = str(entry["group_slug"])
        group_name, group_category, offer = group_data(group_slug)
        quantity = (
            str(entry["quantity"]) if entry.get("quantity") is not None else None
        )
        if offer is not None:
            priced_total += offer.price_cents
            priced_count += 1
        portion_cost = _portion_cost_cents(offer, quantity)
        if portion_cost is not None:
            portion_total += portion_cost
            portion_count += 1
        ingredients.append(
            RecipeIngredientView(
                group_slug=group_slug,
                group_name=group_name,
                group_category=group_category,
                quantity=quantity,
                note=str(entry["note"]) if entry.get("note") is not None else None,
                offer=offer,
                portion_cost_cents=portion_cost,
            )
        )

    featured_items: list[RecipeFeaturedView] = []
    for entry in recipe.featured_items or []:
        group_slug = str(entry["group_slug"])
        group_name, _category, offer = group_data(group_slug)
        featured_items.append(
            RecipeFeaturedView(
                group_slug=group_slug,
                group_name=group_name,
                reason=str(entry["reason"]) if entry.get("reason") is not None else None,
                offer=offer,
            )
        )

    return RecipeView(
        slug=recipe.slug,
        retailer_id=recipe.retailer_id,
        retailer_name=retailer_name,
        title=recipe.title,
        description=recipe.description,
        servings=recipe.servings,
        prep_minutes=recipe.prep_minutes,
        cook_minutes=recipe.cook_minutes,
        source=recipe.source,
        model=recipe.model,
        prompt_version=recipe.prompt_version,
        generated_at=recipe.generated_at,
        ingredients=ingredients,
        steps=list(recipe.steps or []),
        featured_items=featured_items,
        estimated_total_cents=priced_total if priced_count else None,
        estimated_portion_total_cents=portion_total if portion_count else None,
    )


def _load_recipe_group_cache(
    session: Session,
    recipes: list[Recipe],
    *,
    settings: Settings,
    now: datetime,
) -> dict[str, GroupPrices | None]:
    slugs: list[str] = []
    for recipe in recipes:
        for entry in recipe.ingredients or []:
            slugs.append(str(entry["group_slug"]))
        for entry in recipe.featured_items or []:
            slugs.append(str(entry["group_slug"]))
    prices = get_groups_prices(session, slugs, settings=settings, now=now)
    return {slug: prices.get(slug) for slug in dict.fromkeys(slugs)}


def list_recipes(
    session: Session,
    *,
    retailer_id: str | None = None,
    settings: Settings | None = None,
    now: datetime | None = None,
) -> list[RecipeView]:
    settings = settings or Settings()
    now = now or datetime.now(timezone.utc)
    if now.tzinfo is None:
        now = now.replace(tzinfo=timezone.utc)
    stmt = select(Recipe).where(Recipe.active.is_(True))
    if retailer_id:
        stmt = stmt.where(Recipe.retailer_id == retailer_id)
    rows = list(session.scalars(stmt.order_by(Recipe.created_at, Recipe.slug)).all())
    group_cache = _load_recipe_group_cache(session, rows, settings=settings, now=now)
    retailer_ids = {recipe.retailer_id for recipe in rows}
    retailer_names: dict[str, str] = {}
    if retailer_ids:
        from cheapchop.models import Retailer

        retailer_names = {
            retailer_id: name
            for retailer_id, name in session.execute(
                select(Retailer.id, Retailer.name).where(
                    Retailer.id.in_(retailer_ids)
                )
            ).all()
        }
    return [
        _enrich_recipe(
            session,
            recipe,
            settings=settings,
            now=now,
            group_cache=group_cache,
            retailer_names=retailer_names,
        )
        for recipe in rows
    ]


def get_recipe(
    session: Session,
    slug: str,
    *,
    settings: Settings | None = None,
    now: datetime | None = None,
) -> RecipeView | None:
    settings = settings or Settings()
    now = now or datetime.now(timezone.utc)
    if now.tzinfo is None:
        now = now.replace(tzinfo=timezone.utc)
    recipe = session.scalars(
        select(Recipe).where(Recipe.slug == slug, Recipe.active.is_(True))
    ).first()
    if recipe is None:
        return None
    group_cache = _load_recipe_group_cache(session, [recipe], settings=settings, now=now)
    return _enrich_recipe(
        session, recipe, settings=settings, now=now, group_cache=group_cache
    )
