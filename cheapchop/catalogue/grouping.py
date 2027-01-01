"""Deterministic product-first semantic grouping.

Retailer products stay as independent SKUs. This module derives comparable
product groups from their titles/categories/pack sizes and keeps curated
seed groups as high-confidence memberships in the same model.
"""
from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass, field
from decimal import Decimal, InvalidOperation
from typing import Any, Iterable

from sqlalchemy import delete, func, or_, select
from sqlalchemy.orm import Session

from .constants import COMPARABLE_CONFIDENCE
from cheapchop.units import _UNIT_BASE, base_measure, normalize_gtin

from cheapchop.models import (
    CurrentPrice,
    Location,
    ProductGroup,
    ProductGroupMembership,
    Retailer,
    RetailerSku,
    new_uuid,
)

AUTO_CONFIDENCE = Decimal("0.8000")
GTIN_CONFIDENCE = Decimal("0.9900")
LOW_CONFIDENCE = Decimal("0.6500")
CURATED_CONFIDENCE = Decimal("1.0000")
AUTO_SOURCES = ("auto", "gtin")
EXCLUDE_OVERRIDE = "exclude"

# Longest phrases win. Keep flavor-like nouns (mango, strawberry, vanilla) out
# of this list unless they are actual product types with no flavour ambiguity.
_TYPE_PHRASES: tuple[tuple[str, ...], ...] = tuple(
    sorted(
        {
            ("yoghurt",),
            ("yogurt",),
            ("milk",),
            ("coconut", "cream"),
            ("coconut",),
            ("cheese",),
            ("butter",),
            ("cream",),
            ("eggs",),
            ("egg",),
            ("bread",),
            ("loaf",),
            ("sourdough",),
            ("rolls",),
            ("roll",),
            ("muffins",),
            ("muffin",),
            ("cakes",),
            ("cake",),
            ("biscuits",),
            ("biscuit",),
            ("cookies",),
            ("cookie",),
            ("shortbread",),
            ("crispbread",),
            ("crispbreads",),
            ("pretzel",),
            ("custard",),
            ("capers",),
            ("caper",),
            ("lychee",),
            ("lychees",),
            ("seaweed",),
            ("couscous",),
            ("cous", "cous"),
            ("stock",),
            ("broth",),
            ("energy", "drink"),
            ("sports", "drink"),
            ("croissants",),
            ("croissant",),
            ("pastries",),
            ("pastry",),
            ("danishes",),
            ("danish",),
            ("brownies",),
            ("brownie",),
            ("pasta",),
            ("fettuccine",),
            ("linguine",),
            ("pappardelle",),
            ("tagliatelle",),
            ("spaghetti",),
            ("penne",),
            ("fusilli",),
            ("rigatoni",),
            ("macaroni",),
            ("lasagne",),
            ("lasagna",),
            ("ravioli",),
            ("tortellini",),
            ("gnocchi",),
            ("cannelloni",),
            ("vermicelli",),
            ("orzo",),
            ("orecchiette",),
            ("ziti",),
            ("fregola",),
            ("rice",),
            ("noodles",),
            ("noodle",),
            ("mousse",),
            ("mousses",),
            ("puddings",),
            ("pudding",),
            ("meatballs",),
            ("meatball",),
            ("fries",),
            ("fry",),
            ("twisties",),
            ("twistie",),
            ("kombucha",),
            ("ginger", "beer"),
            ("curry",),
            ("relish",),
            ("soup",),
            ("cereal",),
            ("muesli",),
            ("oats",),
            ("flour",),
            ("sugar",),
            ("honey",),
            ("jam",),
            ("sauce",),
            ("dressing",),
            ("mayonnaise",),
            ("mustard",),
            ("vinegar",),
            ("tomatoes",),
            ("tomato",),
            ("potatoes",),
            ("potato",),
            ("onions",),
            ("onion",),
            ("cucumbers",),
            ("cucumber",),
            ("lettuce",),
            ("spinach",),
            ("rocket",),
            ("kale",),
            ("strawberries",),
            ("mangoes",),
            ("bananas",),
            ("apples",),
            ("peaches",),
            ("plums",),
            ("nectarines",),
            ("avocados",),
            ("grapes",),
            ("pumpkin",),
            ("pumpkins",),
            ("rockmelon",),
            ("rockmelons",),
            ("eggplant",),
            ("zucchini",),
            ("corn",),
            ("mushrooms",),
            ("salad",),
            ("salmon",),
            ("tuna",),
            ("chicken",),
            ("beef",),
            ("pork",),
            ("lamb",),
            ("sausages",),
            ("bacon",),
            ("ham",),
            ("nuts",),
            ("macadamias",),
            ("macadamia",),
            ("almonds",),
            ("almond",),
            ("walnuts",),
            ("walnut",),
            ("cashews",),
            ("cashew",),
            ("pecans",),
            ("pecan",),
            ("pistachios",),
            ("pistachio",),
            ("hazelnuts",),
            ("hazelnut",),
            ("peanuts",),
            ("peanut",),
            ("dates",),
            ("olives",),
            ("radishes",),
            ("radish",),
            ("sardines",),
            ("sardine",),
            ("mackerel",),
            ("herring",),
            ("anchovies",),
            ("anchovy",),
            ("pilchards",),
            ("pilchard",),
            ("frankfurts",),
            ("frankfurt",),
            ("turkey",),
            ("mince",),
            ("mirin",),
            ("miso",),
            ("ramen",),
            ("risotto",),
            ("crepes",),
            ("crepe",),
            ("broccolini",),
            ("chocolate",),
            ("chips",),
            ("pretzels",),
            ("popcorn",),
            ("coffee",),
            ("latte",),
            ("cappuccino",),
            ("mocha",),
            ("tea",),
            ("water",),
            ("juice",),
            ("quinoa",),
            ("pesto",),
            ("mochi",),
            ("kimchi",),
            # multi-word product types
            ("extra", "virgin", "olive", "oil"),
            ("olive", "oil"),
            ("peanut", "butter"),
            ("ice", "cream"),
            ("sour", "cream"),
            ("deli", "meats"),
            ("soft", "drink"),
            ("mineral", "water"),
            ("spring", "water"),
            ("coconut", "water"),
            ("toilet", "paper"),
            ("paper", "towel"),
            ("tomato", "sauce"),
            ("soy", "sauce"),
            ("pasta", "sauce"),
            ("pasta", "salad"),
            ("salad", "kit"),
            ("salad", "mix"),
            ("potato", "chips"),
            ("corn", "chips"),
            ("tortilla", "chips"),
            ("dark", "chocolate"),
            ("milk", "chocolate"),
            ("hot", "chocolate"),
            ("black", "tea"),
            ("green", "tea"),
            ("herbal", "tea"),
            ("diced", "tomatoes"),
            ("baked", "beans"),
            ("black", "beans"),
            ("kidney", "beans"),
            ("almond", "milk"),
            ("soy", "milk"),
            ("coconut", "milk"),
            ("oat", "milk"),
            ("laundry", "liquid"),
            ("dishwashing", "liquid"),
            ("washing", "powder"),
            ("hand", "soap"),
            ("body", "wash"),
            ("toothpaste",),
            ("shampoo",),
            ("conditioner",),
            ("deodorant",),
        },
        key=lambda phrase: (-len(phrase), phrase),
    )
)

_FLAVOR_PHRASES: tuple[tuple[tuple[str, ...], str], ...] = tuple(
    sorted(
        [
            (("vanilla", "bean"), "vanilla"),
            (("vanilla",), "vanilla"),
            (("strawberry",), "strawberry"),
            (("mango",), "mango"),
            (("papaya",), "papaya"),
            (("passionfruit",), "passionfruit"),
            (("passion", "fruit"), "passionfruit"),
            (("chocolate",), "chocolate"),
            (("banana",), "banana"),
            (("blueberry",), "blueberry"),
            (("raspberry",), "raspberry"),
            (("mixed", "berry"), "mixed berry"),
            (("berry",), "berry"),
            (("peach",), "peach"),
            (("caramel",), "caramel"),
            (("honey",), "honey"),
            (("coffee",), "coffee"),
            (("mint",), "mint"),
            (("lemon",), "lemon"),
            (("lime",), "lime"),
            (("orange",), "orange"),
            (("apple",), "apple"),
            (("cinnamon",), "cinnamon"),
            (("chilli",), "chilli"),
            (("barbecue",), "barbecue"),
            (("bbq",), "barbecue"),
            (("salted",), "salted"),
            (("original",), "original"),
            (("sea", "salt"), "sea salt"),
            (("salt", "and", "vinegar"), "salt & vinegar"),
            (("salt", "vinegar"), "salt & vinegar"),
            (("sour", "cream"), "sour cream"),
            (("chicken",), "chicken"),
            (("cheese",), "cheese"),
            (("bacon",), "bacon"),
            (("onion",), "onion"),
            (("cheddar",), "cheddar"),
            (("salt",), "salt"),
            (("vinegar",), "vinegar"),
        ],
        key=lambda item: (-len(item[0]), item[0]),
    )
)

_ATTRIBUTE_PHRASES: tuple[tuple[tuple[str, ...], str], ...] = tuple(
    sorted(
        [
            (("no", "added", "sugar"), "no added sugar"),
            (("sugar", "free"), "sugar free"),
            (("reduced", "fat"), "reduced fat"),
            (("low", "fat"), "low fat"),
            (("full", "cream"), "full cream"),
            (("gluten", "free"), "gluten free"),
            (("dairy", "free"), "dairy free"),
            (("preservative", "free"), "preservative free"),
            (("free", "range"), "free range"),
            (("grass", "fed"), "grass fed"),
            (("thick", "creamy"), "thick & creamy"),
            (("thick", "and", "creamy"), "thick & creamy"),
            (("pot", "set"), "pot set"),
            (("high", "protein"), "high protein"),
            (("organic",), "organic"),
            (("light",), "light"),
            (("lite",), "light"),
            (("vegan",), "vegan"),
            (("vegetarian",), "vegetarian"),
            (("natural",), "natural"),
            (("plain",), "plain"),
            (("unsweetened",), "unsweetened"),
            (("sweetened",), "sweetened"),
            (("strained",), "strained"),
            (("creamy",), "creamy"),
            (("thick",), "thick"),
        ],
        key=lambda item: (-len(item[0]), item[0]),
    )
)

_FLAVOR_NON_TYPE_WORDS = {
    "chicken",
    "cheese",
    "bacon",
    "onion",
    "cheddar",
    "salt",
    "vinegar",
    "honey",
    "chocolate",
    "sugar",
}

_FILLER_WORDS = {
    "style",
    "fresh",
    "new",
    "premium",
    "classic",
    "original",
    "value",
    "pack",
    "packs",
    "approx",
    "about",
    "each",
    "per",
    "net",
    "wt",
    "weight",
    "of",
    "with",
    "and",
    "the",
    "a",
    "an",
    "in",
    "for",
    "flavour",
    "flavor",
    "flavoured",
    "flavored",
    "pot",
    "set",
    "bean",
    "beans",
    "medium",
    "large",
    "small",
    "extra",
    "special",
    "finest",
    "selected",
    "loose",
    "bulk",
    "twin",
    "bag",
    "bunch",
    "punnet",
    "tray",
    "australian",
    "local",
    "imported",
    "ripe",
    "ready",
    "washed",
    "cut",
    "diced",
    "sliced",
    "whole",
    "baby",
    "mixed",
    "g",
    "kg",
    "ml",
    "l",
    "x",
}

_LEAF_TO_CATEGORY = {
    "berries-cherries": "produce",
    "berries": "produce",
    "fruit": "produce",
    "vegetables": "produce",
    "packaged-salad": "produce",
    "slaws-salad-kits": "produce",
    "produce": "produce",
    "fruits-vegetables": "produce",
    "fresh-fruits": "produce",
    "fresh-vegetables": "produce",
    "salads": "produce",
    "prepared-vegetables": "produce",
    "fresh-herbs": "produce",
    "dairy": "dairy",
    "dairy-eggs-fridge": "dairy",
    "milk": "dairy",
    "long-life-milk": "dairy",
    "eggs": "dairy",
    "cheese": "dairy",
    "yogurt": "dairy",
    "yoghurt": "dairy",
    "creams-custards": "dairy",
    "butter-margarine": "dairy",
    "desserts": "dairy",
    "bakery": "bakery",
    "breads": "bakery",
    "sliced-breads": "bakery",
    "speciality-breads-rolls": "bakery",
    "muffins-cakes-other": "bakery",
    "protein": "protein",
    "meat-seafood": "protein",
    "meat": "protein",
    "beef": "protein",
    "pork": "protein",
    "poultry": "protein",
    "sausage": "protein",
    "seafood": "protein",
    "lamb": "protein",
    "deli-chilled-meats": "protein",
    "deli-meats": "protein",
    "pantry": "pantry",
    "jams-spreads": "pantry",
    "canned-food": "pantry",
    "oils-vinegars": "pantry",
    "sauces": "pantry",
    "herbs-spices": "pantry",
    "tea-coffee-hot-chocolate": "pantry",
    "stocks-gravy": "pantry",
    "condiments-dressings": "pantry",
    "pasta-rice-grains": "pantry",
    "cereals-muesli": "pantry",
    "confectionery": "pantry",
    "crackers-crisp-breads": "pantry",
    "chips-corn-chips-other": "pantry",
    "biscuit-cookies": "pantry",
    "dried-fruits-nuts-jerky": "pantry",
    "health-foods": "pantry",
    "soups-noodles": "pantry",
    "baking": "pantry",
    "cookies": "pantry",
    "cookie": "pantry",
    "biscuits": "pantry",
    "biscuit-cookies": "pantry",
    "shortbread": "pantry",
    "crispbread": "pantry",
    "crispbreads": "pantry",
    "pretzels": "pantry",
    "pretzel": "pantry",
    "stock": "pantry",
    "stocks": "pantry",
    "broth": "pantry",
    "custard": "dairy",
    "custards": "dairy",
    "capers": "pantry",
    "seaweed": "pantry",
    "couscous": "pantry",
    "cous-cous": "pantry",
    "tomato-paste": "pantry",
    "sundried-tomatoes": "pantry",
    "coffee": "pantry",
    "tea": "pantry",
    "tea-bags": "pantry",
    "energy-drinks": "pantry",
    "sports-drinks": "pantry",
    "sports-nutrition": "pantry",
    "health-shots": "pantry",
    "protein-powder": "pantry",
    "alcohol-free-beer": "pantry",
    "beer": "pantry",
    "snack-multipack": "pantry",
    "sesame-snaps": "pantry",
    "canned-beans": "pantry",
    "baked-beans": "pantry",
    "chicken-kyivs": "protein",
    "seafood": "protein",
}

_CATEGORY_HINTS: tuple[tuple[str, set[str]], ...] = (
    (
        "dairy",
        {
            "yoghurt", "yogurt", "milk", "cheese", "butter", "cream", "egg", "eggs",
            "custard", "mozzarella", "feta", "fetta", "parmesan", "cheddar", "yoghurt",
        },
    ),
    (
        "bakery",
        {
            "bread", "breads", "sourdough", "loaf", "roll", "rolls", "bun", "buns",
            "muffin", "muffins", "cake", "cakes", "bagel", "breads", "croissant",
            "pastry", "baguette", "wrap",
        },
    ),
    (
        "protein",
        {
            "chicken", "beef", "pork", "lamb", "salmon", "tuna", "prawn", "prawns",
            "fish", "sausage", "sausages", "bacon", "ham", "turkey", "meat",
            "seafood", "mince", "steak", "deli", "meatball", "meatballs",
            "octopus", "squid", "calamari", "mussels", "oysters", "scallops",
            "crab", "lobster", "kyiv", "kyivs", "frankfurt", "frankfurts",
        },
    ),
    (
        "pantry",
        {
            "rice", "pasta", "noodles", "oil", "sauce", "sauces", "cereal", "muesli",
            "oats", "flour", "honey", "jam", "spread", "beans", "chickpeas",
            "lentils", "stock", "gravy", "spice", "spices", "tea", "coffee",
            "chocolate", "chips", "biscuits", "cookies", "crackers", "nuts",
            "macadamias", "almonds", "dates", "tortillas", "soup", "dressing",
            "mayonnaise", "mustard", "vinegar", "popcorn", "pretzels", "canned",
            "tinned", "snack", "snacks", "cereal", "baking", "cookie",
            "stock", "broth", "couscous", "capers", "seaweed", "paste",
            "energy", "beer", "lager", "sesame", "custard", "snaps",
            "sardine", "sardines", "anchovy", "anchovies", "nori", "miso",
            "mirin", "coconut", "vegemite", "marmite",
        },
    ),
    (
        "produce",
        {
            "fruit", "fruits", "vegetable", "vegetables", "salad", "lettuce", "tomato",
            "tomatoes", "potato", "potatoes", "onion", "onions", "cucumber",
            "cucumbers", "mango", "mangoes", "strawberry", "strawberries", "banana",
            "bananas", "apple", "apples", "peach", "peaches", "plum", "plums",
            "nectarine", "nectarines", "avocado", "avocados", "pumpkin", "pumpkins",
            "rockmelon", "rockmelons", "eggplant",
            "zucchini", "corn", "grapes", "herbs", "mushroom", "mushrooms",
            "spinach", "rocket", "kale", "carrot", "carrots", "broccoli", "citrus",
            "berries", "asparagus", "shallot", "shallots", "basil", "mint", "parsley",
            "coriander", "chives", "chive", "dill", "rosemary", "thyme", "oregano",
            "sage", "tarragon", "herb", "herbs",
            "apricot", "apricots", "papaya", "papayas", "lychee", "lychees",
            "radish", "radishes", "broccolini", "eschallot", "eschallots",
            "eschalot", "echalote", "eshallot", "eshallots", "choy",
            "beetroot", "fennel", "parsnip",
            "parsnips", "turnip", "turnips", "sweet", "witlof", "endive",
            "peas", "snow", "snap", "sprouts",
        },
    ),
)

_SIZE_RE = re.compile(
    r"\b\d+(?:\.\d+)?\s*(?:x\s*)?(?:kg|g|ml|l|each|pack|packs|pk|ea)\b",
    re.IGNORECASE,
)
_COMBO_SIZE_RE = re.compile(
    r"\b\d+\s*[x×]\s*\d+(?:\.\d+)?\s*(?:kg|g|ml|l|each|pack|packs|pk|ea)\b",
    re.IGNORECASE,
)
_NAME_MEASURE_RE = re.compile(r"\b(\d+(?:\.\d+)?)\s*(kg|g|ml|l)\b", re.IGNORECASE)
_NAME_COMBO_MEASURE_RE = re.compile(
    r"\b(\d+)\s*[x×]\s*(\d+(?:\.\d+)?)\s*(kg|g|ml|l)\b", re.IGNORECASE
)
_NAME_EACH_RE = re.compile(r"\beach\b", re.IGNORECASE)
_COUNT_SIZE_RE = re.compile(
    r"\b(?:(\d+(?:\.\d+)?)\s*)?(each|bunch|bunches|punnet|punnets|pack|packs)\b",
    re.IGNORECASE,
)
_TYPE_WORD_SET = {word for phrase in _TYPE_PHRASES for word in phrase}

_NON_FOOD_TYPE_WORDS = {
    "toilet",
    "paper",
    "towel",
    "laundry",
    "dishwashing",
    "washing",
    "liquid",
    "powder",
    "hand",
    "soap",
    "body",
    "wash",
    "toothpaste",
    "shampoo",
    "conditioner",
    "deodorant",
}

_FOOD_MEASURE_TITLE_TOKENS = frozenset(
    (set(_TYPE_WORD_SET) - _NON_FOOD_TYPE_WORDS)
    | {
        "bar",
        "bars",
        "protein",
        "snack",
        "snacks",
        "cookie",
        "cookies",
        "biscuit",
        "biscuits",
        "coffee",
        "tea",
        "cereal",
        "muesli",
        "oats",
        "stock",
        "broth",
        "spread",
        "spreadable",
        "buttery",
        "margarine",
        "custard",
        "couscous",
        "cous",
        "paste",
        "capers",
        "caper",
        "lychee",
        "lychees",
        "sesame",
        "seaweed",
        "apricot",
        "apricots",
        "papaya",
        "papayas",
        "broccoli",
        "lettuce",
        "leaf",
        "salad",
        "octopus",
        "seafood",
        "prawn",
        "prawns",
        "kyiv",
        "kyivs",
        "carbonara",
        "tteokbokki",
        "electrolyte",
        "electrolytes",
        "probiotic",
        "probiotics",
        "prebiotic",
        "prebiotics",
        "priobiotic",
        "beer",
        "lager",
        "energy",
        "drink",
        "drinks",
        "breakfast",
        "crispbread",
        "shortbread",
        "pretzel",
        "pretzels",
        "cracker",
        "crackers",
        "beans",
        "bean",
        "chickpeas",
        "lentils",
        "fruit",
        "vegetable",
        "vegetables",
        "yoghurt",
        "yogurt",
        "milk",
        "cheese",
        "butter",
        "cream",
        "egg",
        "eggs",
        "bread",
        "cake",
        "cakes",
        "muffin",
        "muffins",
        "chocolate",
        "honey",
        "jam",
        "nuts",
        "oil",
        "vinegar",
        "sauce",
        "soup",
        "fries",
        "pizza",
        "meal",
        "meals",
        "fetta",
        "feta",
        "banana",
        "bananas",
        "potato",
        "rice",
        "noodles",
        "pasta",
        "quinoa",
        "pesto",
        "popcorn",
        "mochi",
        "kimchi",
    }
)


@dataclass(frozen=True)
class SemanticSpec:
    slug: str
    name: str
    category: str
    default_unit: str
    base_quantity: Decimal
    base_unit: str
    confidence: Decimal
    search_terms: list[str]
    attributes: dict[str, Any] = field(default_factory=dict)
    variant: dict[str, Any] = field(default_factory=dict)


def _slugify(value: str, max_length: int = 160) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", value.lower()).strip("-")
    if not slug:
        slug = "group"
    if len(slug) > max_length:
        digest = hashlib.sha1(value.encode()).hexdigest()[:8]
        slug = slug[: max_length - 9].rstrip("-") + "-" + digest
    return slug


def _tokens(value: str) -> list[str]:
    return re.findall(r"[a-z0-9]+", (value or "").lower())


def _remove_phrase_tokens(tokens: list[str], phrase: tuple[str, ...]) -> tuple[list[str], bool]:
    if not phrase or len(phrase) > len(tokens):
        return tokens, False
    out: list[str] = []
    i = 0
    removed = False
    while i < len(tokens):
        if tuple(tokens[i : i + len(phrase)]) == phrase:
            i += len(phrase)
            removed = True
        else:
            out.append(tokens[i])
            i += 1
    return out, removed


def _extract_phrases(
    tokens: list[str], phrases: tuple[tuple[tuple[str, ...], str], ...]
) -> tuple[list[str], list[str]]:
    found: list[str] = []
    remaining = list(tokens)
    for phrase, label in phrases:
        remaining, matched = _remove_phrase_tokens(remaining, phrase)
        if matched and label not in found:
            found.append(label)
    return remaining, found


def _strip_sizes(name: str) -> str:
    text = _COMBO_SIZE_RE.sub(" ", name or "")
    text = _SIZE_RE.sub(" ", text)
    text = re.sub(r"\bapprox\.?\b", " ", text, flags=re.IGNORECASE)
    text = text.replace("&", " and ")
    return text


def _explicit_name_measure(name: str | None) -> tuple[Decimal | None, str | None]:
    """Extract a single unambiguous weight/volume from a product title."""
    text = name or ""
    combo = _NAME_COMBO_MEASURE_RE.search(text)
    if combo:
        try:
            count = Decimal(combo.group(1))
            size = Decimal(combo.group(2))
        except (InvalidOperation, ValueError):
            return None, None
        return base_measure(count * size, combo.group(3))
    measures: set[tuple[Decimal, str]] = set()
    for match in _NAME_MEASURE_RE.finditer(text):
        try:
            quantity = Decimal(match.group(1))
        except (InvalidOperation, ValueError):
            continue
        result = base_measure(quantity, match.group(2))
        if result[0] is not None and result[1] is not None:
            measures.add((result[0], result[1]))
    if len(measures) == 1:
        return measures.pop()
    return None, None


def _category_from_path(category_path: str | None) -> str | None:
    if not category_path:
        return None
    parts = [part.strip() for part in re.split(r">|/", category_path) if part.strip()]
    if not parts:
        return None
    leaf = _slugify(parts[-1])
    return _LEAF_TO_CATEGORY.get(leaf)


GENERIC_LEAVES: frozenset[str] = frozenset(
    {
        "",
        "pantry",
        "dairy eggs fridge",
        "dairy eggs and fridge",
        "meat seafood",
        "fruits vegetables",
        "fruit vegetables",
        "fruit & vegetables",
        "fresh fruits",
        "fresh vegetables",
        "fresh fruits & vegetables",
        "apples pears and bananas",
        "berries cherries and grapes",
        "citrus fruit",
        "tomatoes avocados capsicum and mushrooms",
        "tomatoes, avocados, capsicum and mushrooms",
        "spinach lettuce greens and kale",
        "spinach, lettuce, greens and kale",
        "onions potatoes and pumpkin",
        "onions, potatoes and pumpkin",
        "cucumber zuchinni and eggplant",
        "cucumber, zuchinni and eggplant",
        "broccoli cauliflower and cabbage",
        "broccoli, cauliflower and cabbage",
        "carrots and other root vegetables",
        "carrots, beetroot and other root vegetables",
        "bakery",
        "multipacks",
        "canned food",
        "asian and thai",
        "lifestyle beverages",
        "breakfast snacks and drinks",
        "tea coffee hot chocolate",
        "cereals muesli",
        "pasta rice grains",
        "condiments dressings",
        "soups noodles",
        "fresh pasta and pasta sauces",
        "herbs",
        "herbs spices",
        "snacks",
        "frozen",
        "miscellaneous",
        "other",
    }
)

# Explicit leaf-name families where the retailer aisle is specific enough.
LEAF_FAMILIES: dict[str, tuple[str, str]] = {
    "sweets and lollies": ("confectionery", "Confectionery"),
    "confectionery": ("confectionery", "Confectionery"),
    "biscuits and cookies": ("biscuits", "Biscuits & Cookies"),
    "biscuit cookies": ("biscuits", "Biscuits & Cookies"),
    "cookies and donuts": ("biscuits", "Biscuits & Cookies"),
    "cookies": ("biscuits", "Biscuits & Cookies"),
    "cookie": ("biscuits", "Biscuits & Cookies"),
    "biscuits": ("biscuits", "Biscuits & Cookies"),
    "shortbread": ("shortbread", "Shortbread"),
    "crispbread": ("crackers", "Crackers & Crispbread"),
    "crispbreads": ("crackers", "Crackers & Crispbread"),
    "pretzels": ("pretzels", "Pretzels"),
    "pretzel": ("pretzels", "Pretzels"),
    "couscous": ("couscous", "Cous Cous"),
    "cous cous": ("couscous", "Cous Cous"),
    "stock": ("stock", "Stock"),
    "stocks": ("stock", "Stock"),
    "broth": ("stock", "Stock"),
    "custard": ("custard", "Custard"),
    "custards": ("custard", "Custard"),
    "capers": ("capers", "Capers"),
    "seaweed": ("seaweed", "Seaweed"),
    "sesame snaps": ("sesame-snaps", "Sesame Snaps"),
    "sports nutrition": ("sports-nutrition", "Sports Nutrition"),
    "protein powder": ("protein-powder", "Protein Powder"),
    "alcohol free beer": ("alcohol-free-beer", "Alcohol-Free Beer"),
    "beer": ("beer", "Beer"),
    "flavoured soft drinks": ("soft-drink", "Soft Drink"),
    "soft drinks": ("soft-drink", "Soft Drink"),
    "energy drinks": ("energy-drink", "Energy Drink"),
    "sports drinks": ("sports-drink", "Sports Drink"),
    "juices": ("juice", "Juice"),
    "still water": ("water", "Water"),
    "sparkling water": ("water", "Water"),
    "flavoured water": ("water", "Water"),
    "coconut water": ("coconut-water", "Coconut Water"),
    "tea bags": ("tea-bags", "Tea Bags"),
    "iced teas": ("iced-tea", "Iced Tea"),
    "instant coffee": ("instant-coffee", "Instant Coffee"),
    "coffee capsules and accessories": ("coffee-capsules", "Coffee Capsules"),
    "roast and ground coffee": ("coffee", "Coffee"),
    "iced coffee": ("iced-coffee", "Iced Coffee"),
    "hot drinks": ("hot-drinks", "Hot Drinks"),
    "tooth paste": ("toothpaste", "Toothpaste"),
    "tooth brushes": ("toothbrush", "Toothbrush"),
    "gums, mints and medicated": ("mouth-care", "Gums, Mints & Medicated"),
    "chocolate bars": ("chocolate", "Chocolate"),
    "chocolate blocks": ("chocolate", "Chocolate"),
    "chocolate share packs": ("chocolate", "Chocolate"),
    "chocolate multipacks": ("chocolate", "Chocolate"),
    "boxed chocolates": ("chocolate", "Chocolate"),
    "chocolate spreads": ("chocolate-spread", "Chocolate Spread"),
    "sauces": ("sauce", "Sauce"),
    "other sauces": ("sauce", "Sauce"),
    "soy and asian sauces": ("asian-sauce", "Asian Sauce"),
    "tomato and bbq sauce": ("tomato-sauce", "Tomato & BBQ Sauce"),
    "sweet chilli and hot sauce": ("hot-sauce", "Hot Sauce"),
    "mayonnaise and salad dressings": ("mayonnaise", "Mayonnaise"),
    "jams and marmalades": ("jam", "Jam & Marmalade"),
    "jams spreads": ("jam", "Jam & Spreads"),
    "honey and syrups": ("honey", "Honey & Syrups"),
    "herbs and spices": ("herbs-spices", "Herbs & Spices"),
    "herbs spices": ("herbs-spices", "Herbs & Spices"),
    "salt and pepper": ("seasoning", "Salt & Pepper"),
    "gravy and stocks": ("gravy", "Gravy & Stock"),
    "stocks gravy": ("gravy", "Gravy & Stock"),
    "canned tuna": ("canned-seafood", "Canned Seafood"),
    "canned salmon and seafood": ("canned-seafood", "Canned Seafood"),
    "canned tomatoes": ("canned-tomatoes", "Canned Tomatoes"),
    "canned beans and legumes": ("canned-beans", "Canned Beans & Legumes"),
    "baked beans and spaghetti": ("baked-beans", "Baked Beans & Spaghetti"),
    "canned vegetables": ("canned-vegetables", "Canned Vegetables"),
    "canned fruit": ("canned-fruit", "Canned Fruit"),
    "canned meat and meals": ("canned-meat", "Canned Meat & Meals"),
    "canned fish": ("canned-seafood", "Canned Seafood"),
    "canned seafood": ("canned-seafood", "Canned Seafood"),
    "canned sardines": ("canned-seafood", "Canned Seafood"),
    "canned salmon": ("canned-seafood", "Canned Seafood"),
    "canned soup": ("soup", "Soup"),
    "packet and instant soup": ("soup", "Soup"),
    "instant noodles, meals and side dishes": ("instant-noodles", "Instant Noodles & Meals"),
    "noodles": ("noodles", "Noodles"),
    "dips and pate": ("dip", "Dip & Pate"),
    "pickled vegetables": ("pickles", "Pickled Vegetables"),
    "chutney and relish": ("relish", "Chutney & Relish"),
    "peanut butter": ("peanut-butter", "Peanut Butter"),
    "spreads": ("spread", "Spread"),
    "breakfast cereals": ("breakfast-cereal", "Breakfast Cereal"),
    "cereals and muesli": ("breakfast-cereal", "Breakfast Cereal"),
    "muesli and oats": ("muesli", "Muesli & Oats"),
    "protein bars": ("protein-bars", "Protein Bars"),
    "cereal bars & nutritional snacks": ("snack-bars", "Snack Bars"),
    "packaged deli meat": ("deli-meat", "Deli Meat"),
    "smallgoods": ("deli-meat", "Deli Meat"),
    "wrap and flatbread": ("flatbread", "Flatbread & Wraps"),
    "rolls and bagels": ("bread-rolls", "Bread Rolls & Bagels"),
    "crackers crisp breads": ("crackers", "Crackers & Crispbread"),
    "dried pasta": ("pasta", "Pasta"),
    "ready to eat meals": ("ready-meals", "Ready Meals"),
    "frozen meals": ("ready-meals", "Ready Meals"),
    "ice cream tubs": ("ice-cream", "Ice Cream"),
    "premium ice cream": ("ice-cream", "Ice Cream"),
    "ice cream cones, syrups and toppings": ("ice-cream", "Ice Cream"),
    "baking": ("baking", "Baking"),
    "ready meals": ("ready-meals", "Ready Meals"),
    "ready meal": ("ready-meals", "Ready Meals"),
    "frozen meal": ("ready-meals", "Ready Meals"),
    "cake decorating": ("cake-decorating", "Cake Decorating"),
    "cakes and cheesecakes": ("cakes-and-cheesecakes", "Cakes And Cheesecakes"),
    "ginger beer": ("ginger-beer", "Ginger Beer"),
    "kombucha": ("kombucha", "Kombucha"),
    "meatballs": ("meatballs", "Meatballs"),
    "fries": ("fries", "Fries"),
    "frozen potato": ("fries", "Fries"),
    "frozen potatoes": ("fries", "Fries"),
    "frozen chips": ("fries", "Fries"),
    "frozen fries": ("fries", "Fries"),
    "chips and wedges": ("fries", "Fries"),
    "potato wedges": ("fries", "Fries"),
    "wedges": ("fries", "Fries"),
    "mousse": ("mousse", "Mousse"),
    "mousses": ("mousse", "Mousse"),
    "pudding": ("pudding", "Pudding"),
    "puddings": ("pudding", "Pudding"),
    "relish": ("relish", "Chutney & Relish"),
    "curry": ("curry", "Curry"),
    "sugars and sweeteners": ("sugar", "Sugar & Sweeteners"),
    "sponges, clothes and wipes": ("cleaning-cloths", "Sponges, Cloths & Wipes"),
    "handwash and hand sanitisers": ("hand-wash", "Handwash & Sanitiser"),
    "men's deodorants": ("deodorant", "Deodorant"),
    "spray-on deodorants & bodysprays": ("deodorant", "Deodorant"),
    "roll-on deodorants": ("deodorant", "Deodorant"),
    "shampoo and conditioner": ("hair-care", "Shampoo & Conditioner"),
    "body wash and shower gel": ("body-wash", "Body Wash"),
    "clothing and apparel": ("clothing", "Clothing"),
    "stationery": ("stationery", "Stationery"),
    "food storage": ("food-storage", "Food Storage"),
    "batteries": ("batteries", "Batteries"),
    "laundry liquid": ("laundry-liquid", "Laundry Liquid"),
    "dishwashing": ("dishwashing", "Dishwashing"),
}

# Category paths often use "&" where leaf aliases are written with "and".
for _leaf_key, _leaf_value in list(LEAF_FAMILIES.items()):
    LEAF_FAMILIES.setdefault(
        re.sub(r"\s*&\s*", " and ", _leaf_key),
        _leaf_value,
    )

CHEESE_VARIETIES: tuple[tuple[str, str, str], ...] = (
    ("cream cheese", "cream-cheese", "Cream Cheese"),
    ("cottage cheese", "cottage-cheese", "Cottage Cheese"),
    ("goats cheese", "goat-cheese", "Goat Cheese"),
    ("goat cheese", "goat-cheese", "Goat Cheese"),
    ("blue vein", "blue-cheese", "Blue Cheese"),
    ("blue cheese", "blue-cheese", "Blue Cheese"),
    ("brie", "brie-cheese", "Brie Cheese"),
    ("camembert", "camembert-cheese", "Camembert Cheese"),
    ("cheddar", "cheddar-cheese", "Cheddar Cheese"),
    ("tasty", "cheddar-cheese", "Cheddar Cheese"),
    ("colby", "colby-cheese", "Colby Cheese"),
    ("feta", "feta-cheese", "Feta Cheese"),
    ("fetta", "feta-cheese", "Feta Cheese"),
    ("halloumi", "halloumi-cheese", "Halloumi Cheese"),
    ("haloumi", "halloumi-cheese", "Halloumi Cheese"),
    ("mozzarella", "mozzarella-cheese", "Mozzarella Cheese"),
    ("bocconcini", "mozzarella-cheese", "Mozzarella Cheese"),
    ("burrata", "mozzarella-cheese", "Mozzarella Cheese"),
    ("parmesan", "parmesan-cheese", "Parmesan Cheese"),
    ("grana padano", "parmesan-cheese", "Parmesan Cheese"),
    ("pecorino", "parmesan-cheese", "Parmesan Cheese"),
    ("ricotta", "ricotta-cheese", "Ricotta Cheese"),
    ("gouda", "gouda-cheese", "Gouda Cheese"),
    ("edam", "edam-cheese", "Edam Cheese"),
    ("provolone", "provolone-cheese", "Provolone Cheese"),
    ("swiss", "swiss-cheese", "Swiss Cheese"),
    ("jarlsberg", "swiss-cheese", "Swiss Cheese"),
    ("emmental", "swiss-cheese", "Swiss Cheese"),
    ("gruyere", "swiss-cheese", "Swiss Cheese"),
    ("manchego", "manchego-cheese", "Manchego Cheese"),
    ("mascarpone", "mascarpone-cheese", "Mascarpone Cheese"),
    ("paneer", "paneer-cheese", "Paneer Cheese"),
    ("havarti", "havarti-cheese", "Havarti Cheese"),
    ("fontina", "fontina-cheese", "Fontina Cheese"),
    ("monterey", "monterey-cheese", "Monterey Cheese"),
    ("pepper jack", "pepper-jack-cheese", "Pepper Jack Cheese"),
    ("red leicester", "red-leicester-cheese", "Red Leicester Cheese"),
    ("wensleydale", "wensleydale-cheese", "Wensleydale Cheese"),
    ("stilton", "blue-cheese", "Blue Cheese"),
    ("gorgonzola", "blue-cheese", "Blue Cheese"),
    ("roquefort", "blue-cheese", "Blue Cheese"),
    ("queso fresco", "queso-fresco-cheese", "Queso Fresco Cheese"),
    ("labneh", "labneh-cheese", "Labneh"),
)

_PRODUCE_ALIASES: tuple[tuple[tuple[str, ...], str, str], ...] = (
    (("lemons",), "lemons", "Lemons"),
    (("lemon",), "lemons", "Lemons"),
    (("limes",), "limes", "Limes"),
    (("lime",), "limes", "Limes"),
    (("mandarins",), "mandarins", "Mandarins"),
    (("mandarin",), "mandarins", "Mandarins"),
    (("capsicums",), "capsicums", "Capsicums"),
    (("capsicum",), "capsicums", "Capsicums"),
    (("chillies",), "chillies", "Chillies"),
    (("chilli",), "chillies", "Chillies"),
    (("leeks",), "leeks", "Leeks"),
    (("leek",), "leeks", "Leeks"),
    (("mango",), "mangoes", "Mangoes"),
    (("mangoes",), "mangoes", "Mangoes"),
    (("avocado",), "avocados", "Avocados"),
    (("avocados",), "avocados", "Avocados"),
    (("kiwifruit",), "kiwifruit", "Kiwifruit"),
    (("kiwi",), "kiwifruit", "Kiwifruit"),
    (("tomato",), "tomatoes", "Tomatoes"),
    (("tomatoes",), "tomatoes", "Tomatoes"),
    (("cucumber",), "cucumbers", "Cucumbers"),
    (("cucumbers",), "cucumbers", "Cucumbers"),
    (("zucchinis",), "zucchini", "Zucchini"),
    (("zucchini",), "zucchini", "Zucchini"),
    (("eggplants",), "eggplant", "Eggplant"),
    (("eggplant",), "eggplant", "Eggplant"),
    (("baby", "broccoli"), "broccolini", "Broccolini"),
    (("tenderstem", "broccoli"), "broccolini", "Broccolini"),
    (("broccoli",), "broccoli", "Broccoli"),
    (("broccolini",), "broccolini", "Broccolini"),
    (("cauliflower",), "cauliflower", "Cauliflower"),
    (("radishes",), "radishes", "Radishes"),
    (("radish",), "radishes", "Radishes"),
    (("beetroot",), "beetroot", "Beetroot"),
    (("fennel",), "fennel", "Fennel"),
    (("parsnips",), "parsnips", "Parsnips"),
    (("parsnip",), "parsnips", "Parsnips"),
    (("turnips",), "turnips", "Turnips"),
    (("turnip",), "turnips", "Turnips"),
    (("witlof",), "witlof", "Witlof"),
    (("endive",), "endive", "Endive"),
    (("carrots",), "carrots", "Carrots"),
    (("carrot",), "carrots", "Carrots"),
    (("spring", "onions"), "spring-onions", "Spring Onions"),
    (("spring", "onion"), "spring-onions", "Spring Onions"),
    (("onions",), "onions", "Onions"),
    (("onion",), "onions", "Onions"),
    (("sweet", "potatoes"), "sweet-potatoes", "Sweet Potatoes"),
    (("sweet", "potato"), "sweet-potatoes", "Sweet Potatoes"),
    (("potatoes",), "potatoes", "Potatoes"),
    (("potato",), "potatoes", "Potatoes"),
    (("pumpkins",), "pumpkin", "Pumpkin"),
    (("pumpkin",), "pumpkin", "Pumpkin"),
    (("lettuce",), "lettuce", "Lettuce"),
    (("spinach",), "spinach", "Spinach"),
    (("rocket",), "rocket", "Rocket"),
    (("corn",), "corn", "Corn"),
    (("apples",), "apples", "Apples"),
    (("apple",), "apples", "Apples"),
    (("bananas",), "bananas", "Bananas"),
    (("banana",), "bananas", "Bananas"),
    (("oranges",), "oranges", "Oranges"),
    (("orange",), "oranges", "Oranges"),
    (("pears",), "pears", "Pears"),
    (("pear",), "pears", "Pears"),
    (("peaches",), "peaches", "Peaches"),
    (("peach",), "peaches", "Peaches"),
    (("nectarines",), "nectarines", "Nectarines"),
    (("nectarine",), "nectarines", "Nectarines"),
    (("plums",), "plums", "Plums"),
    (("plum",), "plums", "Plums"),
    (("grapes",), "grapes", "Grapes"),
    (("grape",), "grapes", "Grapes"),
    (("strawberries",), "strawberries", "Strawberries"),
    (("strawberry",), "strawberries", "Strawberries"),
    (("apricots",), "apricots", "Apricots"),
    (("apricot",), "apricots", "Apricots"),
    (("papaya",), "papaya", "Papaya"),
    (("papayas",), "papaya", "Papayas"),
    (("lychees",), "lychees", "Lychees"),
    (("lychee",), "lychees", "Lychees"),
    (("blueberries",), "blueberries", "Blueberries"),
    (("blueberry",), "blueberries", "Blueberries"),
    (("raspberries",), "raspberries", "Raspberries"),
    (("raspberry",), "raspberries", "Raspberries"),
    (("watermelon",), "watermelon", "Watermelon"),
    (("rockmelon",), "melon", "Melon"),
    (("rockmelons",), "melon", "Melon"),
    (("melon",), "melon", "Melon"),
    (("pineapple",), "pineapple", "Pineapple"),
    (("mushrooms",), "mushrooms", "Mushrooms"),
    (("mushroom",), "mushrooms", "Mushrooms"),
    (("celery",), "celery", "Celery"),
    (("sugar", "snap", "peas"), "sugar-snap-peas", "Sugar Snap Peas"),
    (("snow", "peas"), "snow-peas", "Snow Peas"),
    (("beans",), "beans", "Beans"),
    (("peas",), "peas", "Peas"),
    (("cherries",), "cherries", "Cherries"),
    (("cherry",), "cherries", "Cherries"),
    (("blackberries",), "blackberries", "Blackberries"),
    (("blackberry",), "blackberries", "Blackberries"),
    (("dragon fruit",), "dragon-fruit", "Dragon Fruit"),
    (("pak choy",), "pak-choy", "Pak Choy"),
    (("bok choy",), "pak-choy", "Pak Choy"),
    (("asparagus",), "asparagus", "Asparagus"),
    (("brussels sprouts",), "brussels-sprouts", "Brussels Sprouts"),
    (("cabbage",), "cabbage", "Cabbage"),
    (("coleslaw",), "coleslaw", "Coleslaw"),
    (("slaw",), "coleslaw", "Coleslaw"),
    (("stir fry",), "stir-fry-vegetables", "Stir-Fry Vegetables"),
    (("shallots",), "shallots", "Shallots"),
    (("shallot",), "shallots", "Shallots"),
    (("eschallots",), "shallots", "Shallots"),
    (("eschallot",), "shallots", "Shallots"),
    (("eschalots",), "shallots", "Shallots"),
    (("eschalot",), "shallots", "Shallots"),
    (("eshallots",), "shallots", "Shallots"),
    (("eshallot",), "shallots", "Shallots"),
    (("echalotes",), "shallots", "Shallots"),
    (("echalote",), "shallots", "Shallots"),
    (("basil",), "basil", "Basil"),
    (("mint",), "mint", "Mint"),
    (("parsley",), "parsley", "Parsley"),
    (("coriander",), "coriander", "Coriander"),
    (("chives",), "chives", "Chives"),
    (("chive",), "chives", "Chives"),
    (("dill",), "dill", "Dill"),
    (("rosemary",), "rosemary", "Rosemary"),
    (("thyme",), "thyme", "Thyme"),
    (("oregano",), "oregano", "Oregano"),
    (("sage",), "sage", "Sage"),
    (("tarragon",), "tarragon", "Tarragon"),
    (("herbs",), "fresh-herbs", "Fresh Herbs"),
    (("herb",), "fresh-herbs", "Fresh Herbs"),
)

# Some historical aliases were written as a single space-delimited string.
# Normalise them into token tuples so multi-word produce aliases (dragon
# fruit, pak choy, snow peas, ...) actually match product tokens.
_PRODUCE_ALIASES = tuple(
    (tuple(" ".join(phrase).split()), slug, display)
    for phrase, slug, display in _PRODUCE_ALIASES
)
_GENERIC_CHEESE_GUARD = (
    "frozen",
    "pizza",
    "pie",
    "sauce",
    "season",
    "ready",
    "meal",
    "chips",
    "crisps",
    "cracker",
    "crackers",
    "biscuit",
    "biscuits",
    "snack",
    "bread",
    "muffin",
    "cake",
    "macaroni",
    "pasta",
    "noodle",
    "noodles",
    "risotto",
    "twisties",
    "dip",
    "ball",
    "balls",
    "puff",
    "pastry",
    "croissant",
    "soup",
    "salad",
    "burger",
    "taco",
    "wrap",
    "toastie",
    "quiche",
    "omelette",
    "strudel",
    "roll",
    "rolls",
)

# Established plural family names that generic/leaf fallbacks must reuse.
_CANONICAL_TYPE_FAMILIES: dict[str, tuple[str, str]] = {
    "biscuit": ("biscuits", "Biscuits & Cookies"),
    "cookie": ("biscuits", "Biscuits & Cookies"),
    "cookies": ("biscuits", "Biscuits & Cookies"),
    "egg": ("eggs", "Eggs"),
    "nut": ("nuts", "Nuts & Dried Fruit"),
    "olive": ("olives", "Olives"),
    "sausage": ("sausages", "Sausages"),
    "pretzel": ("pretzels", "Pretzels"),
    "pretzels": ("pretzels", "Pretzels"),
    "shortbread": ("shortbread", "Shortbread"),
    "crispbread": ("crackers", "Crackers & Crispbread"),
    "crispbreads": ("crackers", "Crackers & Crispbread"),
    "custard": ("custard", "Custard"),
    "caper": ("capers", "Capers"),
    "capers": ("capers", "Capers"),
    "lychee": ("lychees", "Lychees"),
    "lychees": ("lychees", "Lychees"),
    "seaweed": ("seaweed", "Seaweed"),
    "couscous": ("couscous", "Cous Cous"),
    "cous cous": ("couscous", "Cous Cous"),
    "apricot": ("apricots", "Apricots"),
    "apricots": ("apricots", "Apricots"),
    "papaya": ("papaya", "Papaya"),
    "papayas": ("papaya", "Papaya"),
    "octopus": ("seafood", "Seafood"),
    "stock": ("stock", "Stock"),
    "broth": ("stock", "Stock"),
    "tomato paste": ("tomato-paste", "Tomato Paste"),
    "sundried tomatoes": ("sundried-tomatoes", "Sundried Tomatoes"),
    "sesame snaps": ("sesame-snaps", "Sesame Snaps"),
    "snack multipack": ("snack-multipack", "Snack Multipacks"),
}

_FAMILY_CATEGORY_OVERRIDES: dict[str, str] = {
    "ready-meals": "pantry",
    "baking": "pantry",
    "cake-decorating": "pantry",
    "cakes-and-cheesecakes": "bakery",
    "protein-bars": "pantry",
    "biscuits": "pantry",
    "cookie": "pantry",
    "chocolate": "pantry",
    "crackers": "pantry",
    "cracker": "pantry",
    "pretzels": "pantry",
    "pretzel": "pantry",
    "popcorn": "pantry",
    "corn-chips": "pantry",
    "potato-chips": "pantry",
    "tortilla-chips": "pantry",
    "vegetable-chips": "pantry",
    "coffee": "pantry",
    "coffee-mix": "pantry",
    "coffee-capsules": "pantry",
    "instant-coffee": "pantry",
    "iced-coffee": "pantry",
    "tea": "pantry",
    "tea-bags": "pantry",
    "iced-tea": "pantry",
    "herbal-tea": "pantry",
    "hot-chocolate": "pantry",
    "energy-drink": "pantry",
    "sports-drink": "pantry",
    "soft-drink": "pantry",
    "probiotic-drink": "pantry",
    "health-shot": "pantry",
    "protein-powder": "pantry",
    "sports-nutrition": "pantry",
    "alcohol-free-beer": "pantry",
    "beer": "pantry",
    "sesame-snaps": "pantry",
    "snack-multipack": "pantry",
    "seaweed": "pantry",
    "capers": "pantry",
    "couscous": "pantry",
    "custard": "dairy",
    "stock": "pantry",
    "margarine": "dairy",
    "shortbread": "pantry",
    "tomato-paste": "pantry",
    "sundried-tomatoes": "pantry",
    "paste": "pantry",
    "dip": "pantry",
    "chicken-kyivs": "protein",
    "seafood": "protein",
    "canned-seafood": "pantry",
    "tteokbokki": "pantry",
    "sugar": "pantry",
    "desiccated-coconut": "pantry",
    "fried-shallots": "pantry",
    "seasoning-powder": "pantry",
    "biscuit-sticks": "pantry",
    "waffle-cones": "pantry",
    "yeast-spread": "pantry",
    "crepes": "bakery",
    "breakfast-cereal": "pantry",
}

_PASTA_TYPES = frozenset(
    {
        "pasta",
        "fettuccine",
        "linguine",
        "pappardelle",
        "tagliatelle",
        "spaghetti",
        "penne",
        "fusilli",
        "rigatoni",
        "macaroni",
        "lasagne",
        "lasagna",
        "ravioli",
        "tortellini",
        "gnocchi",
        "cannelloni",
        "vermicelli",
        "orzo",
        "orecchiette",
        "ziti",
        "fregola",
    }
)

_PRODUCE_BLOCKED_TYPES = frozenset(
    {
        "butter",
        "cheese",
        "milk",
        "cream",
        "egg",
        "eggs",
        "chocolate",
        "sugar",
        "honey",
        "bacon",
        "chicken",
        "beef",
        "pork",
        "lamb",
        "ham",
        "bread",
        "pasta",
        "rice",
        "sauce",
        "oil",
        "vinegar",
        "curry",
        "flour",
    }
)

_NON_FOOD_LEAF_HINTS = (
    "health and beauty",
    "household",
    "cleaning",
    "laundry",
    "clothing",
    "stationery",
    "kitchen",
    "home improvement",
    "home and garden",
    "homewares",
    "automotive",
    "garden",
    "pets",
    "baby",
    "toys",
    "skincare",
    "skin care",
    "hair care",
    "oral care",
    "dental care",
    "cosmetics",
    "makeup",
    "make up",
    "fragrance",
    "personal care",
    "personal-care",
    "shaving",
    "shower and bath",
    "sun protection",
    "deodorant",
    "liquorland",
)

_PET_PATH_RE = re.compile(r"\bpets?\b")
_PET_TITLE_RE = re.compile(
    r"\b(?:pet food|pet treats?|dog food|cat food|dog treats?|cat treats?|"
    r"kitten|puppy|dog chews?|cat litter|dog biscuits?|cat biscuits?|"
    r"pet milk|dog milk|cat milk|dog roll|cat roll|dog mince|cat mince|"
    r"dog accessories?|cat accessories?)\b",
    re.IGNORECASE,
)

# Explicit food families that retailers occasionally shelve under a
# health/supplement aisle. These remain comparable despite the mapped aisle.
# Match leaves exactly: broad prefixes would catch e.g. "Tea Towels & Aprons".
_FOOD_AISLE_EXCEPTION_LEAVES = frozenset(
    {
        "protein bar",
        "protein bars",
        "protein bars and balls",
        "snack bar",
        "snack bars",
        "cereal bars",
        "cereal bars and nutritional snacks",
        "breakfast cereal",
        "breakfast cereals",
        "sports nutrition",
        "protein powder",
        "muesli",
        "muesli and oats",
        "tea",
        "tea bags",
        "iced tea",
        "iced teas",
        "herbal tea",
        "green tea",
        "black tea",
        "coffee",
        "coffee beans",
        "coffee capsules and accessories",
        "ground coffee",
        "instant coffee",
    }
)

_NON_FOOD_TITLE_WORDS = frozenset(
    {
        "shampoo",
        "conditioner",
        "deodorant",
        "antiperspirant",
        "moisturiser",
        "moisturizer",
        "cleanser",
        "sunscreen",
        "sunblock",
        "serum",
        "lotion",
        "mascara",
        "lipstick",
        "foundation",
        "concealer",
        "makeup",
        "perfume",
        "cologne",
        "detergent",
        "bleach",
        "sanitiser",
        "sanitizer",
        "disinfectant",
    }
)
_NON_FOOD_TITLE_PHRASES = (
    "face cream",
    "hand cream",
    "body cream",
    "night cream",
    "day cream",
    "eye cream",
    "moisturising cream",
    "moisturizing cream",
    "anti age",
    "anti-age",
    "shaving cream",
    "sun cream",
    "face wash",
    "hand wash",
    "body wash",
    "hair oil",
    "rose hip oil",
    "rosehip oil",
    "essential oil",
    "massage oil",
    "body oil",
    "baby oil",
    "scented oil",
    "cuticle oil",
    "air freshener",
    "room spray",
    "fabric spray",
    "bar soap",
    "hand soap",
    "body lotion",
    "hand lotion",
)


def _normalize_category_path(category_path: str | None) -> str:
    lowered = (category_path or "").lower().replace("&", " and ")
    return re.sub(r"\s+", " ", lowered).strip()


def _is_non_food_path(path_lower: str) -> bool:
    return any(hint in path_lower for hint in _NON_FOOD_LEAF_HINTS)


def _is_food_aisle_exception(leaf: str) -> bool:
    normalized = re.sub(r"\s+", " ", leaf.strip())
    return normalized in _FOOD_AISLE_EXCEPTION_LEAVES


def _is_non_food_title(raw_name: str) -> bool:
    lowered = (raw_name or "").lower().replace("-", " ")
    if any(phrase in lowered for phrase in _NON_FOOD_TITLE_PHRASES):
        return True
    return bool(set(_tokens(lowered)) & _NON_FOOD_TITLE_WORDS)

_NAME_MEASURE_BLOCKED_HINTS = _NON_FOOD_LEAF_HINTS + (
    "household",
    "health",
    "beauty",
    "cleaning",
    "laundry",
    "pet",
    "personal care",
    "personal-care",
    "storage",
)

_FRIES_PROTEIN_TOKENS = frozenset(
    {
        "chicken",
        "prawn",
        "prawns",
        "fish",
        "seafood",
        "beef",
        "pork",
        "lamb",
        "bacon",
        "ham",
        "turkey",
        "salmon",
        "tuna",
        "crab",
        "squid",
        "tofu",
        "egg",
        "eggs",
    }
)

_PREPARED_DISH_TOKENS = frozenset(
    {
        "quiche",
        "pie",
        "tart",
        "soup",
        "sauce",
        "risotto",
        "pasta",
        "noodles",
        "pizza",
        "salad",
        "wrap",
        "frittata",
        "omelette",
        "bake",
        "baked",
        "meal",
        "ready",
    }
)

_PROCESSED_PRODUCE_TOKENS = frozenset(
    {
        "crispy",
        "fried",
        "paste",
        "powder",
        "dried",
        "pickle",
        "pickled",
        "salt",
        "seasoning",
        "oil",
        "granule",
        "granules",
        "flake",
        "flakes",
        "roasted",
        "baked",
        "cooked",
        "sauce",
    }
)


def _leaf_text(category_path: str | None) -> str:
    if not category_path:
        return ""
    parts = [part.strip() for part in category_path.split(">") if part.strip()]
    return parts[-1].lower() if parts else ""


def _infer_category(
    category_path: str | None,
    tokens: set[str],
    *,
    non_food_path: bool = False,
) -> str:
    from_path = _category_from_path(category_path)
    if from_path:
        return from_path
    if category_path:
        lowered = _normalize_category_path(category_path)
        if non_food_path:
            return "other"
        if any(
            k in lowered
            for k in (
                "fruit & vegetables",
                "fruit and vegetables",
                "fruit and vegetable",
                "fruits vegetables",
                "fruit vegetables",
                "fresh fruits",
                "fresh vegetables",
                "fresh herbs",
                "produce",
            )
        ):
            return "produce"
        if any(
            k in lowered
            for k in (
                "dairy",
                "yoghurt",
                "yogurt",
                "cheese",
                "milk",
                "eggs",
                "butter",
                "cream",
            )
        ):
            return "dairy"
        if any(
            k in lowered
            for k in (
                "meat",
                "seafood",
                "poultry",
                "smallgoods",
                "deli",
            )
        ):
            return "protein"
        if re.search(r"\b(bakery|bread|breads|flatbread|flatbreads)\b", lowered):
            return "bakery"
        if any(
            k in lowered
            for k in (
                "grocery",
                "pantry",
                "frozen",
                "drinks",
                "confectionery",
                "snacks",
            )
        ):
            return "pantry"
    for category, hints in _CATEGORY_HINTS:
        if tokens & hints:
            return category
    return "other"


def _find_type(tokens: list[str]) -> tuple[str | None, list[str]]:
    """Match the product head noun, preferring the right-most (and longest) phrase.

    Product titles put modifiers/ingredients before the head noun
    ("No Added Sugar Yogurt"), so a bare keyword scan can mistake an ingredient
    such as "sugar" for the product type.
    """
    best: tuple[tuple[int, int], tuple[str, ...], int] | None = None
    for phrase in _TYPE_PHRASES:
        width = len(phrase)
        if width > len(tokens):
            continue
        for index in range(len(tokens) - width + 1):
            if tuple(tokens[index : index + width]) != phrase:
                continue
            key = (index + width, width)
            if best is None or key > best[0]:
                best = (key, phrase, index)
    if best is None:
        return None, tokens
    _key, phrase, index = best
    remaining = tokens[:index] + tokens[index + len(phrase) :]
    if phrase in (("yogurt",), ("yoghurt",)):
        return "yoghurt", remaining
    return " ".join(phrase), remaining


def _title_tokens(tokens: list[str]) -> str:
    return " ".join(token.capitalize() for token in tokens if token)


_NON_PLURAL_S_WORDS = {
    "asparagus",
    "bass",
    "beans",
    "chassis",
    "chips",
    "citrus",
    "couscous",
    "crisps",
    "gas",
    "glass",
    "grass",
    "greens",
    "hummus",
    "molasses",
    "news",
    "noodles",
    "oats",
    "peas",
    "series",
    "species",
}
_IRREGULAR_SINGULARS = {
    "berries": "berry",
    "blackberries": "blackberry",
    "blueberries": "blueberry",
    "cherries": "cherry",
    "chillies": "chilli",
    "cranberries": "cranberry",
    "fries": "fry",
    "mangoes": "mango",
    "potatoes": "potato",
    "raspberries": "raspberry",
    "strawberries": "strawberry",
    "tomatoes": "tomato",
}
_COORDINATORS = {"&", "and", "or", "with"}


def _singularize_word(word: str) -> str:
    """Conservatively singularize a fallback family head word."""
    if not word.isalpha() or word in _NON_PLURAL_S_WORDS:
        return word
    if word in _IRREGULAR_SINGULARS:
        return _IRREGULAR_SINGULARS[word]
    if word.endswith(("ches", "shes", "sses", "xes", "zes")):
        return word[:-2]
    if word.endswith("s") and not word.endswith(("ss", "us", "is")):
        return word[:-1]
    return word


def _singularize_phrase(phrase: str) -> str:
    words = phrase.split()
    if not words:
        return phrase
    words[-1] = _singularize_word(words[-1])
    return " ".join(words)


def _canonical_type_family(phrase: str) -> tuple[str, str]:
    normalized = _singularize_phrase(phrase)
    return _CANONICAL_TYPE_FAMILIES.get(
        normalized, (normalized.replace(" ", "-"), normalized.title())
    )


def _canonical_leaf(leaf: str) -> tuple[str, str]:
    """Normalize simple leaf names without rewriting coordinated aisles."""
    words = leaf.split()
    if not words or any("," in word or word in _COORDINATORS for word in words):
        return _slugify(leaf), leaf.title()
    return _canonical_type_family(leaf)


for _phrase, _slug, _display in _PRODUCE_ALIASES:
    _raw_phrase = " ".join(_phrase)
    _CANONICAL_TYPE_FAMILIES.setdefault(_raw_phrase, (_slug, _display))
    _CANONICAL_TYPE_FAMILIES.setdefault(
        _singularize_phrase(_raw_phrase), (_slug, _display)
    )


def _search_aliases(name: str, extra_terms: list[str] | None = None) -> list[str]:
    terms: list[str] = []
    for term in [name, *(extra_terms or [])]:
        if not term:
            continue
        lowered = term.lower().strip()
        if lowered and lowered not in terms:
            terms.append(lowered)
        if "yoghurt" in lowered:
            alias = lowered.replace("yoghurt", "yogurt")
            if alias not in terms:
                terms.append(alias)
        if "yogurt" in lowered:
            alias = lowered.replace("yogurt", "yoghurt")
            if alias not in terms:
                terms.append(alias)
    return terms[:30]


def semantic_spec(
    *,
    name: str,
    brand: str | None = None,
    category_path: str | None = None,
    pack_quantity: Decimal | float | int | str | None = None,
    pack_unit: str | None = None,
    size_text: str | None = None,
) -> SemanticSpec | None:
    """Derive a comparable family spec for a retail product.

    Family identity is product type + meaningful style/variety only; flavors,
    claims, brand and pack form are flexible variant attributes. Returns None
    when no reliable pack conversion or recognized product family is available
    (the product stays searchable but ungrouped).
    """
    raw_name = name or ""
    working = _strip_sizes(raw_name)
    raw_tokens = set(_tokens(working))
    tokens = _tokens(working)

    leaf = _leaf_text(category_path)
    path_lower = _normalize_category_path(category_path)
    if _PET_PATH_RE.search(path_lower) or _PET_TITLE_RE.search(raw_name):
        return None
    raw_non_food_path = _is_non_food_path(path_lower)
    food_aisle_exception = raw_non_food_path and _is_food_aisle_exception(leaf)
    non_food_path = raw_non_food_path and not food_aisle_exception
    hard_non_food_path = non_food_path
    if not raw_non_food_path and _is_non_food_title(raw_name):
        return None

    brand_tokens = _tokens(brand or "")
    removable_brand_tokens = tuple(
        token for token in brand_tokens if token not in _TYPE_WORD_SET
    )
    if removable_brand_tokens:
        tokens, _ = _remove_phrase_tokens(tokens, removable_brand_tokens)

    category = _infer_category(
        category_path,
        set(tokens) | set(_tokens(raw_name)),
        non_food_path=non_food_path,
    )
    title_food_cue = bool(set(tokens) & _FOOD_MEASURE_TITLE_TOKENS)
    name_measure_allowed = (category != "other" or title_food_cue) and not (
        any(hint in path_lower for hint in _NAME_MEASURE_BLOCKED_HINTS)
        and not title_food_cue
    )
    explicit_quantity, explicit_unit = _explicit_name_measure(raw_name)
    if explicit_quantity is None and size_text:
        explicit_quantity, explicit_unit = _explicit_name_measure(size_text)
    base_quantity, base_unit = base_measure(pack_quantity, pack_unit)
    if (base_quantity is None or base_unit is None) and size_text:
        count_match = _COUNT_SIZE_RE.search(size_text)
        if count_match:
            count_value = (
                Decimal(count_match.group(1)) if count_match.group(1) else Decimal("1")
            )
            base_quantity, base_unit = base_measure(count_value, count_match.group(2))
    if (base_quantity is None or base_unit is None) and name_measure_allowed:
        if explicit_quantity is not None and explicit_unit is not None:
            base_quantity, base_unit = explicit_quantity, explicit_unit
    if base_quantity is None or base_unit is None:
        return None
    if name_measure_allowed:
        if base_unit == "each" and explicit_quantity is not None and explicit_unit is not None:
            # Retailers often emit a generic count pack ("1 each" or "4 pack
            # each") even when the title states the true net weight/volume
            # (e.g. "4 x 125g" or "30 Pack 510g").
            base_quantity, base_unit = explicit_quantity, explicit_unit
        elif (
            base_unit in ("kg", "L")
            and explicit_quantity is not None
            and explicit_unit is not None
            and explicit_unit != base_unit
            and category != "produce"
        ):
            # Prefer an explicit title litre/kilo measure over a generic
            # mass/volume unit hint on packaged goods (e.g. almond milk
            # listed as 1kg when the carton is 1L, or coffee listed in L).
            base_quantity, base_unit = explicit_quantity, explicit_unit
        elif (
            base_unit in ("kg", "L")
            and base_quantity == Decimal("1")
            and explicit_quantity is not None
            and explicit_unit == base_unit
            and explicit_quantity != Decimal("1")
            and category != "produce"
        ):
            base_quantity, base_unit = explicit_quantity, explicit_unit
        elif (
            base_unit in ("kg", "L")
            and base_quantity == Decimal("1")
            and _NAME_EACH_RE.search(raw_name)
            and explicit_quantity is None
        ):
            base_quantity, base_unit = Decimal("1"), "each"

    type_tokens, after_type = _find_type(tokens)
    after_flavor, flavors = _extract_phrases(after_type, _FLAVOR_PHRASES)
    after_attributes, attributes = _extract_phrases(after_flavor, _ATTRIBUTE_PHRASES)
    _flavor_remainder, token_flavors = _extract_phrases(tokens, _FLAVOR_PHRASES)
    qualifiers = [
        token for token in after_attributes if token not in _FILLER_WORDS and not token.isdigit()
    ]
    flavors_sorted = sorted(dict.fromkeys([*flavors, *token_flavors]))
    attributes_sorted = sorted(dict.fromkeys(attributes))
    lower_title = " " + " ".join(tokens) + " "

    def has(*words: str) -> bool:
        return all(word in tokens for word in words)

    def has_phrase(phrase: str) -> bool:
        return f" {phrase} " in lower_title

    def finish(
        slug: str,
        display: str,
        *,
        family_category: str | None = None,
        style: str | None = None,
        variety: str | None = None,
        form: str | None = None,
        extra_flavors: list[str] | None = None,
        confidence: Decimal | None = None,
    ) -> SemanticSpec:
        family_cat = (
            family_category
            or _FAMILY_CATEGORY_OVERRIDES.get(_slugify(slug), category)
        )
        if hard_non_food_path:
            family_cat = "other"
        variants: dict[str, Any] = {}
        slug_parts = set(_slugify(slug).split("-"))

        def flavor_is_family(flavor: str) -> bool:
            parts = flavor.split()
            if not parts:
                return True
            return all(
                any(
                    slug_part == part
                    or slug_part.startswith(part)
                    or part.startswith(slug_part)
                    for slug_part in slug_parts
                )
                for part in parts
            )

        all_flavors = list(flavors_sorted)
        if extra_flavors:
            all_flavors.extend(extra_flavors)
        all_flavors = sorted(
            dict.fromkeys(
                item
                for item in all_flavors
                if item and not flavor_is_family(item)
            )
        )
        if all_flavors:
            variants["flavor"] = ", ".join(all_flavors)
        clean_claims = [
            claim
            for claim in attributes_sorted
            if claim not in all_flavors and not flavor_is_family(claim)
        ]
        if clean_claims:
            variants["claims"] = clean_claims
        if variety:
            variants["variety"] = variety
        if form:
            variants["form"] = form
        if style:
            variants["style"] = style
        conf = confidence if confidence is not None else (
            AUTO_CONFIDENCE if family_cat != "other" else LOW_CONFIDENCE
        )
        if hard_non_food_path:
            conf = LOW_CONFIDENCE
        display_name = display
        search_bits = [
            display_name,
            slug.replace("-", " "),
            *all_flavors,
            *clean_claims,
            *qualifiers,
            family_cat,
        ]
        if "yoghurt" in slug or "yogurt" in slug:
            search_bits.extend(["yoghurt", "yogurt"])
        search_terms = _search_aliases(display_name, search_bits)
        return SemanticSpec(
            slug=_slugify(slug),
            name=display_name,
            category=family_cat,
            default_unit=base_unit,
            base_quantity=base_quantity,
            base_unit=base_unit,
            confidence=conf,
            search_terms=search_terms,
            attributes={
                "semantic": {
                    "family": slug,
                    "type": display_name.lower(),
                    "qualifiers": qualifiers,
                    "flavors": all_flavors,
                    "attributes": attributes_sorted,
                    "category": family_cat,
                    "confidence": float(conf),
                }
            },
            variant=variants,
        )

    snack_flavor_tokens = {
        token for token in tokens if token in _FLAVOR_NON_TYPE_WORDS
    }

    # 0) Mislabeled household/appliance products can appear under food
    # aisles; trust the title product noun and keep them non-comparable.
    if "frother" in tokens:
        return finish(
            "kitchen-appliance",
            "Kitchen Appliance",
            family_category="other",
            confidence=LOW_CONFIDENCE,
        )
    if any(word in tokens for word in ("cleaner", "cleaners", "detergent", "bleach")):
        if "toilet" in tokens:
            return finish(
                "toilet-cleaner",
                "Toilet Cleaner",
                family_category="other",
                confidence=LOW_CONFIDENCE,
            )
        return finish(
            "household-cleaner",
            "Household Cleaner",
            family_category="other",
            confidence=LOW_CONFIDENCE,
        )

    # 0a) Frozen desserts / ice cream beat brownie, biscuit, cream and
    # flavour head nouns ("Ice Cream Chocolate Fudge Brownie").
    frozen_leaf_cues = (
        "ice cream",
        "ice-cream",
        "frozen dessert",
        "frozen desserts",
        "frozen treat",
        "frozen treats",
        "gelato",
        "sorbet",
        "ice confection",
        "ice lolly",
        "ice lollies",
        "icy pole",
        "icy poles",
        "ice block",
        "ice blocks",
    )
    frozen_title_cue = (
        ("ice" in tokens and "cream" in tokens)
        or any(word in tokens for word in ("gelato", "sorbet"))
        or has_phrase("frozen dessert")
        or has_phrase("frozen desserts")
        or (
            "frozen" in tokens
            and any(
                word in tokens
                for word in (
                    "dessert",
                    "desserts",
                    "ice",
                    "yoghurt",
                    "yogurt",
                    "cone",
                    "cones",
                    "tub",
                    "tubs",
                    "sandwich",
                    "sandwiches",
                )
            )
        )
    )
    frozen_path_cue = any(cue in path_lower for cue in frozen_leaf_cues)
    if not non_food_path and (frozen_title_cue or frozen_path_cue):
        if not (
            "ice" in tokens
            and "cream" in tokens
            and any(word in tokens for word in ("cone", "cones", "wafer", "wafers"))
            and not frozen_path_cue
        ):
            return finish("ice-cream", "Ice Cream", family_category="dairy")

    # 0b) Protein shakes, smoothies and liquid breakfast drinks beat bar,
    # protein-bar and flavour tokens regardless of aisle naming.
    liquid_breakfast_cue = (
        ("liquid" in tokens and "breakfast" in tokens)
        or (
            "breakfast" in tokens
            and any(word in tokens for word in ("drink", "shake", "smoothie", "pouch", "bottle"))
        )
        or (
            "up" in tokens
            and "go" in tokens
            and (
                "breakfast" in tokens
                or "liquid" in tokens
                or any(word in tokens for word in ("drink", "shake", "smoothie"))
                or "breakfast" in leaf
                or "breakfast" in path_lower
            )
        )
    )
    protein_shake_cue = (
        "protein" in tokens
        and any(
            word in tokens
            for word in (
                "shake",
                "shakes",
                "smoothie",
                "smoothies",
                "drink",
                "drinks",
                "beverage",
                "beverages",
                "rtd",
            )
        )
    ) or any(
        key in leaf
        for key in ("protein shake", "protein shakes", "protein smoothie", "protein drink")
    )
    smoothie_cue = any(word in tokens for word in ("smoothie", "smoothies")) and not any(
        word in tokens for word in ("bowl", "bowls", "ice", "frozen")
    )
    if not non_food_path:
        if liquid_breakfast_cue:
            return finish("liquid-breakfast", "Liquid Breakfast", family_category="pantry")
        if protein_shake_cue:
            return finish("protein-shake", "Protein Shake", family_category="pantry")
        if smoothie_cue:
            return finish("smoothie", "Smoothie", family_category="pantry")

    # 0c) Plant milks (including chocolate/oat milk products with flavour
    # words such as "brownie") must not fall into bakery or confectionery
    # families later in the cascade. Avoid capturing dishes that merely use
    # coconut/almond milk as an ingredient.
    milk_path = "milk" in leaf or "milk" in path_lower or "dairy" in path_lower
    plant_milk_dish_guard = {
        "soup",
        "curry",
        "stew",
        "pie",
        "pasta",
        "noodle",
        "noodles",
        "rice",
        "chicken",
        "beef",
        "pork",
        "fish",
        "seafood",
        "prawn",
        "prawns",
        "ready",
        "meal",
        "meals",
        "bake",
        "baked",
        "cake",
        "cakes",
        "muffin",
        "muffins",
        "biscuit",
        "biscuits",
        "cookie",
        "cookies",
        "bread",
        "cereal",
        "muesli",
        "bar",
        "bars",
        "brownie",
        "brownies",
        "smoothie",
        "sorbet",
        "gelato",
        "ice",
    }
    if not non_food_path:
        if (
            "oat" in tokens
            and "chocolate" in tokens
            and "brownie" in tokens
            and (
                "vitasoy" in brand_tokens
                or any(key in path_lower for key in ("drink", "beverage", "lifestyle"))
                or milk_path
            )
        ):
            return finish("oat-milk", "Oat Milk", family_category="dairy")
        plant_milk_allowed = milk_path or not (
            set(tokens) & plant_milk_dish_guard
        )
        if plant_milk_allowed:
            if (
                has_phrase("almond milk")
                or ("almond" in tokens and ("milk" in tokens or "almond milk" in leaf))
            ):
                return finish("almond-milk", "Almond Milk", family_category="dairy")
            if (
                has_phrase("soy milk")
                or ("soy" in tokens and ("milk" in tokens or "soy milk" in leaf))
            ):
                return finish("soy-milk", "Soy Milk", family_category="dairy")
            if (
                has_phrase("oat milk")
                or (
                    "oat" in tokens
                    and ("milk" in tokens or "oat milk" in leaf or milk_path)
                )
            ):
                return finish("oat-milk", "Oat Milk", family_category="dairy")
            if (
                has_phrase("coconut milk")
                or ("coconut" in tokens and "milk" in tokens)
            ):
                return finish("coconut-milk", "Coconut Milk", family_category="dairy")

    # 0d) Fermented / specialty staples with distinctive names.
    if not non_food_path:
        if "kimchi" in tokens or type_tokens == "kimchi":
            return finish("kimchi", "Kimchi", family_category="pantry")
        if "mochi" in tokens or type_tokens == "mochi":
            return finish("mochi", "Mochi", family_category="pantry")
        if "mirin" in tokens and category != "protein" and not any(
            word in tokens
            for word in ("chicken", "beef", "pork", "lamb", "salmon", "fish", "glaze", "sauce", "marinade")
        ):
            return finish("mirin", "Mirin", family_category="pantry")
        if "miso" in tokens and category != "protein" and not any(
            word in tokens
            for word in (
                "chicken",
                "beef",
                "pork",
                "lamb",
                "salmon",
                "fish",
                "prawn",
                "prawns",
                "tofu",
                "glaze",
                "sauce",
                "marinade",
                "dressing",
            )
        ):
            return finish("miso", "Miso", family_category="pantry")
        if any(word in tokens for word in ("pocky", "pepero")) or (
            bool(set(tokens) & {"biscuit", "biscuits"})
            and bool(set(tokens) & {"stick", "sticks"})
        ):
            return finish(
                "biscuit-sticks", "Biscuit Sticks", family_category="pantry"
            )
        if (
            any(word in tokens for word in ("shallot", "shallots"))
            and any(word in tokens for word in ("fried", "crispy", "roasted", "toasted"))
            and category != "protein"
            and not any(
                word in tokens
                for word in ("chicken", "beef", "pork", "lamb", "salmon", "fish", "soup", "sauce")
            )
        ):
            return finish(
                "fried-shallots", "Fried Shallots", family_category="pantry"
            )
        if any(word in tokens for word in ("waffle", "waffles")) and any(
            word in tokens for word in ("cone", "cones")
        ):
            return finish(
                "waffle-cones", "Waffle Cones", family_category="pantry"
            )
        if (
            (any(word in tokens for word in ("vegemite", "marmite", "promite")) or (
                "yeast" in tokens and "extract" in tokens
            ))
            and not any(
                key in leaf or key in path_lower
                for key in ("snack", "cracker", "biscuit", "chip", "crisp")
            )
            and "shapes" not in tokens
        ):
            return finish(
                "yeast-spread", "Yeast Spread", family_category="pantry"
            )
        if (
            "risotto" in tokens
            and "rice" not in tokens
            and not any(
                word in tokens
                for word in (
                    "ball",
                    "balls",
                    "cake",
                    "cakes",
                    "chip",
                    "chips",
                    "crisp",
                    "crisps",
                    "cracker",
                    "crackers",
                )
            )
        ):
            return finish("ready-meals", "Ready Meals", family_category="pantry")
        if (
            any(word in tokens for word in ("crepe", "crepes"))
            and not any(word in tokens for word in ("mix", "cake", "cakes"))
        ):
            return finish("crepes", "Crepes", family_category="bakery")
        if (
            "powder" in tokens
            and any(
                word in tokens
                for word in ("chicken", "beef", "stock", "bouillon", "seasoning")
            )
            and not any(
                word in tokens
                for word in (
                    "protein",
                    "baking",
                    "custard",
                    "milk",
                    "drink",
                    "shake",
                    "cocoa",
                    "chocolate",
                )
            )
        ):
            return finish(
                "seasoning-powder",
                "Seasoning Powder",
                family_category="pantry",
            )
        if (
            type_tokens == "sugar"
            and category in ("pantry", "other")
            and not any(
                word in tokens
                for word in (
                    "free",
                    "zero",
                    "no",
                    "reduced",
                    "less",
                    "diet",
                    "lite",
                    "light",
                    "peas",
                    "pea",
                    "snap",
                    "mint",
                    "mints",
                    "lolly",
                    "lollies",
                    "candy",
                    "gummy",
                    "chocolate",
                    "biscuit",
                    "biscuits",
                    "cookie",
                    "cookies",
                    "cereal",
                    "muesli",
                    "bar",
                    "bars",
                    "soft",
                    "drink",
                    "drinks",
                    "ale",
                    "cola",
                    "soda",
                    "coffee",
                    "tea",
                )
            )
        ):
            return finish(
                "sugar", "Sugar & Sweeteners", family_category="pantry"
            )
        if (
            type_tokens == "coconut"
            and category != "produce"
            and not any(
                word in tokens
                for word in (
                    "oil",
                    "milk",
                    "cream",
                    "water",
                    "sugar",
                    "flour",
                    "vinegar",
                    "sauce",
                    "yoghurt",
                    "yogurt",
                    "ice",
                    "chocolate",
                    "bar",
                    "bars",
                    "drink",
                    "drinks",
                    "rough",
                    "cake",
                    "cakes",
                    "biscuit",
                    "biscuits",
                    "cookie",
                    "cookies",
                    "macaroon",
                    "macaroons",
                )
            )
            and not any(
                key in leaf or key in path_lower
                for key in (
                    "confection",
                    "sweets",
                    "chocolate",
                    "snack",
                    "bakery",
                    "biscuit",
                    "cracker",
                    "cake",
                )
            )
        ):
            return finish(
                "desiccated-coconut",
                "Desiccated Coconut",
                family_category="pantry",
            )
        if (
            "power" in tokens
            and "grain" in tokens
            and not any(
                word in tokens for word in ("bread", "breads", "loaf", "cracker", "crackers", "chips", "crisps")
            )
        ):
            return finish(
                "breakfast-cereal",
                "Breakfast Cereal",
                family_category="pantry",
            )
        if (
            "yopro" in brand_tokens
            or "yopro" in raw_tokens
            or (category == "dairy" and "perform" in tokens)
        ):
            if flavors_sorted:
                return finish(
                    "flavoured-yoghurt",
                    "Flavoured Yoghurt",
                    family_category="dairy",
                    style="flavoured",
                )
            return finish(
                "natural-yoghurt",
                "Natural Yoghurt",
                family_category="dairy",
                style="natural",
            )

    # 0) Soups and stir-fry mixes take precedence over pasta/noodle/fry tokens.
    if not non_food_path and ("soup" in tokens or type_tokens == "soup"):
        return finish("soup", "Soup", family_category="pantry")
    if (
        not non_food_path
        and "stir" in tokens
        and "fry" in tokens
        and (
            any(word in tokens for word in ("vegetable", "vegetables", "mix"))
            or "vegetable" in leaf
            or "stir-fry" in leaf
        )
    ):
        return finish("stir-fry-vegetables", "Stir-Fry Vegetables", family_category="produce")

    if not non_food_path:
        if (
            any(word in tokens for word in ("stock", "broth"))
            and not any(
                word in tokens
                for word in (
                    "noodle",
                    "noodles",
                    "pasta",
                    "rice",
                    "soup",
                    "cake",
                    "biscuit",
                    "cookie",
                )
            )
        ):
            return finish("stock", "Stock", family_category="pantry")
        if (
            any(word in tokens for word in ("tomato", "tomatoes"))
            and "paste" in tokens
        ):
            return finish("tomato-paste", "Tomato Paste", family_category="pantry")
        if (
            ("sundried" in tokens or ("sun" in tokens and "dried" in tokens))
            and any(word in tokens for word in ("tomato", "tomatoes"))
        ):
            return finish(
                "sundried-tomatoes", "Sundried Tomatoes", family_category="pantry"
            )
        if "couscous" in tokens or tokens.count("cous") >= 2:
            return finish("couscous", "Cous Cous", family_category="pantry")
        if any(word in tokens for word in ("tteokbokki", "topokki")):
            return finish("tteokbokki", "Tteokbokki", family_category="pantry")
        if (
            "sesame" in tokens
            and any(word in tokens for word in ("snap", "snaps"))
            and not any(word in tokens for word in ("pea", "peas"))
        ):
            return finish("sesame-snaps", "Sesame Snaps", family_category="pantry")
        if any(
            word in tokens for word in ("seaweed", "nori", "kombu", "wakame")
        ) and not any(
            word in tokens
            for word in (
                "cracker",
                "crackers",
                "chip",
                "chips",
                "crisps",
                "biscuit",
                "biscuits",
                "soup",
                "noodle",
                "noodles",
                "rice",
            )
        ):
            return finish("seaweed", "Seaweed", family_category="pantry")
        if any(word in tokens for word in ("capers", "caper")):
            return finish("capers", "Capers", family_category="pantry")
        if "custard" in tokens and not any(
            word in tokens
            for word in (
                "apple",
                "tart",
                "pie",
                "slice",
                "slices",
                "bun",
                "cake",
                "pastry",
                "bread",
            )
        ):
            return finish("custard", "Custard", family_category="dairy")
        if "shortbread" in tokens:
            return finish("shortbread", "Shortbread", family_category="pantry")
        if any(word in tokens for word in ("crispbread", "crispbreads")):
            return finish(
                "crackers", "Crackers & Crispbread", family_category="pantry"
            )
        if (
            any(word in tokens for word in ("pretzel", "pretzels"))
            and not any(
                word in tokens
                for word in (
                    "bun",
                    "buns",
                    "roll",
                    "rolls",
                    "bread",
                    "loaf",
                    "bagel",
                    "bagels",
                )
            )
        ):
            return finish(
                "pretzels",
                "Pretzels",
                family_category="pantry",
                extra_flavors=sorted(snack_flavor_tokens),
            )
        if (
            "crinkle" in tokens
            and "cut" in tokens
            and (
                "multipack" in tokens
                or any(word in tokens for word in ("chips", "crisps"))
                or any(key in leaf for key in ("snack", "chips", "crisps"))
            )
        ):
            return finish("potato-chips", "Potato Chips", family_category="pantry")
        if (
            "snack" in tokens
            and (
                any(word in tokens for word in ("faves", "favourites", "favorites", "variety"))
                or (
                    "multipack" in tokens
                    and not any(
                        word in tokens
                        for word in ("pretzel", "pretzels", "bar", "bars", "chips", "crisps")
                    )
                )
            )
        ):
            return finish(
                "snack-multipack", "Snack Multipacks", family_category="pantry"
            )
        if any(word in tokens for word in ("baked",)) and any(
            word in tokens for word in ("bean", "beans")
        ):
            return finish(
                "baked-beans", "Baked Beans & Spaghetti", family_category="pantry"
            )
        if "refried" in tokens and any(word in tokens for word in ("bean", "beans")):
            return finish("refried-beans", "Refried Beans", family_category="pantry")
        if (
            "leaf" in tokens
            and any(word in tokens for word in ("mix", "blend", "salad", "leaves"))
            and not any(word in tokens for word in ("tea", "coffee"))
        ):
            return finish("lettuce", "Lettuce", family_category="produce")

    prepared_guard = {"chips", "crisps", "flavour", "flavoured", "flavor", "flavored", "dip", "sauce"}
    if not non_food_path and not (set(tokens) & prepared_guard):
        if "butter" in tokens and "chicken" in tokens:
            return finish("ready-meals", "Ready Meals", family_category="pantry")
        if "beans" in tokens and "butter" in tokens:
            return finish("canned-beans", "Canned Beans & Legumes", family_category="pantry")
        if "pickle" in tokens or "pickles" in tokens:
            return finish("pickles", "Pickled Vegetables", family_category="pantry")
        if (
            "sandwich" in tokens
            and any(word in tokens for word in ("slice", "slices"))
            and category != "protein"
            and not any(key in leaf for key in ("meat", "deli", "smallgoods"))
        ):
            return finish("pickles", "Pickled Vegetables", family_category="pantry")
        if category == "produce" and "leaf" in tokens and "mix" in tokens:
            return finish("lettuce", "Lettuce", family_category="produce")

    # 1) Snack / protein / cereal bars first, before flavor words like yoghurt/chocolate.
    if not non_food_path:
        frozen_bar_context = (
            "frozen" in tokens
            or any(key in leaf for key in ("frozen", "ice cream"))
            or ("ice" in tokens and "cream" in tokens)
        )
        if (
            "protein bars" in leaf
            or has("protein", "bar")
            or has("protein", "bars")
            or ("protein" in tokens and ("bar" in tokens or "bars" in tokens))
        ):
            return finish("protein-bars", "Protein Bars", family_category="pantry", form="bar")
        if (
            not frozen_bar_context
            and any(
                word in tokens for word in ("bar", "bars", "slice", "slices")
            )
            and (
                bool(set(tokens) & {"milo", "ovaltine", "horlicks"})
                or "malt" in tokens
                or "malted" in tokens
            )
        ):
            return finish("snack-bars", "Snack Bars", family_category="pantry", form="bar")
        if not frozen_bar_context and (
            "cereal bars" in leaf
            or "breakfast snacks" in leaf
            or (
                any(word in tokens for word in ("bar", "bars", "slice", "slices"))
                and any(
                    word in lower_title
                    for word in (
                        "muesli",
                        "energy",
                        "oat",
                        "nut",
                        "fruit",
                        "snack",
                        "cereal",
                        "breakfast",
                    )
                )
                and "chocolate" not in leaf
            )
        ):
            return finish("snack-bars", "Snack Bars", family_category="pantry", form="bar")
        if (
            not frozen_bar_context
            and ("bar" in tokens or "bars" in tokens)
            and type_tokens is None
            and "chocolate" not in tokens
        ):
            return finish("snack-bars", "Snack Bars", family_category="pantry", form="bar")

    if (
        not non_food_path
        and "carbonara" in tokens
        and not any(
            word in tokens
            for word in ("sauce", "dressing", "chips", "crisps", "cracker", "crackers")
        )
    ):
        return finish("ready-meals", "Ready Meals", family_category="pantry")

    # 1b) Prepared pasta/risotto meals before ingredient-type families like cheese.
    if not non_food_path:
        ready_meal_leaf = any(
            key in leaf for key in ("ready", "frozen meal", "ready meal")
        )
        pasta_words = any(
            word in tokens
            for word in (
                "macaroni",
                "risotto",
                "pasta",
                "noodle",
                "noodles",
                "gnocchi",
                "ravioli",
                "tortellini",
            )
        )
        if (
            "cheese" in tokens
            and (
                any(word in tokens for word in ("macaroni", "risotto"))
                or (ready_meal_leaf and pasta_words)
                or ("bake" in tokens and pasta_words)
            )
            and not any(key in leaf for key in ("sauce", "dressing", "salad"))
        ):
            return finish("ready-meals", "Ready Meals", family_category="pantry")

    # 1c) Pasta shapes (including egg pasta and fresh lasagne sheets) and noodles.
    if not non_food_path:
        ready_meal_leaf = any(
            key in leaf for key in ("ready", "frozen meal", "ready meal")
        ) or any(
            key in path_lower
            for key in (
                "ready to eat",
                "ready meal",
                "frozen meal",
                "convenience meal",
                "chilled meal",
            )
        )
        prepared_pasta = (
            ready_meal_leaf
            or "soup" in tokens
            or "canned" in path_lower
            or "herbs and spices" in path_lower
            or "seasoning" in path_lower
            or any(
                key in leaf
                for key in (
                    "sauce",
                    "dressing",
                    "salad",
                    "meal",
                    "soup",
                    "convenience",
                    "herb",
                    "spice",
                    "seasoning",
                )
            )
            or any(
                word in tokens
                for word in (
                    "sauce",
                    "salad",
                    "tomato",
                    "canned",
                    "baked",
                    "curry",
                    "meal",
                    "bowl",
                    "stew",
                    "casserole",
                    "seasoning",
                    "seasoned",
                )
            )
        )
        pasta_type = type_tokens in _PASTA_TYPES or (
            type_tokens is None and any(word in tokens for word in _PASTA_TYPES)
        )
        if pasta_type and not prepared_pasta:
            return finish("pasta", "Pasta", family_category="pantry")
        if pasta_type and prepared_pasta:
            if "soup" in tokens or "soup" in leaf:
                return finish("soup", "Soup", family_category="pantry")
            if "canned" in path_lower or "tinned" in path_lower:
                if any(
                    word in tokens
                    for word in ("tuna", "salmon", "fish", "seafood", "sardine", "sardines", "mackerel")
                ):
                    return finish("canned-seafood", "Canned Seafood", family_category="pantry")
            elif ready_meal_leaf or any(
                word in tokens for word in ("curry", "meal", "bowl", "stew", "casserole")
            ):
                return finish("ready-meals", "Ready Meals", family_category="pantry")
        if (
            "noodle" in tokens
            or "noodles" in tokens
            or "ramen" in tokens
        ) and "soup" not in tokens:
            if "sauce" in leaf:
                pass
            elif "ramen" in tokens:
                fresh_ramen = (
                    any(key in leaf or key in path_lower for key in ("fresh", "chilled"))
                    and not any(word in tokens for word in ("instant", "cup", "bowl"))
                )
                if fresh_ramen:
                    return finish("noodles", "Noodles", family_category="pantry")
                return finish(
                    "instant-noodles",
                    "Instant Noodles & Meals",
                    family_category="pantry",
                )
            elif (
                any(word in tokens for word in ("bowl", "bowls", "cup", "cups", "instant"))
                or any(key in leaf for key in ("instant", "bowl", "cup"))
            ):
                return finish("instant-noodles", "Instant Noodles & Meals", family_category="pantry")
            elif not ready_meal_leaf and not any(
                key in leaf for key in ("ready", "frozen meal")
            ):
                return finish("noodles", "Noodles", family_category="pantry")

    # 1d) Hot potato fries / wedges; protein-based fries stay protein.
    if not non_food_path and not any(
        word in tokens for word in _FRIES_PROTEIN_TOKENS
    ):
        frozen_potato_leaf = (
            "frozen" in path_lower
            and any(
                key in leaf
                for key in ("chip", "chips", "fries", "fry", "wedges", "potato")
            )
        ) or any(
            key in leaf
            for key in (
                "frozen potato",
                "chips and wedges",
                "potato wedges",
                "wedges",
            )
        )
        lattice_cue = "lattice" in tokens and (
            "frozen" in path_lower
            or any(
                key in leaf or key in path_lower
                for key in ("chip", "chips", "fries", "wedges", "potato")
            )
            or bool(set(tokens) & {"chips", "fries", "wedges", "potato"})
            or (
                {"birds", "eye"} <= set(tokens)
                or {"birds", "eye"} <= set(brand_tokens)
                or "birdseye" in raw_tokens
                or "birdseye" in brand_tokens
            )
        )
        if type_tokens == "fries" or "fries" in tokens or frozen_potato_leaf or lattice_cue:
            return finish("fries", "Fries", family_category="pantry")

    # 2) Yoghurt families: Greek / Natural / Flavoured; flavor is a variant.
    if "yoghurt" in tokens or "yogurt" in tokens:
        if "greek" in tokens:
            return finish("greek-yoghurt", "Greek Yoghurt", family_category="dairy", style="greek")
        if "flavoured" in leaf or "flavoured" in tokens or "flavored" in tokens or flavors_sorted:
            return finish(
                "flavoured-yoghurt",
                "Flavoured Yoghurt",
                family_category="dairy",
                style="flavoured",
            )
        return finish("natural-yoghurt", "Natural Yoghurt", family_category="dairy", style="natural")

    # 3) Cheese varieties are separate families; form/claims are variants.
    if not non_food_path:
        if "snacking cheese" in leaf:
            return finish("cheese-snack", "Cheese Snack", family_category="dairy", form="snack")
        pizza_cheese_product = (
            "pizza" in tokens
            and "cheese" in tokens
            and category == "dairy"
            and any(
                word in tokens
                for word in ("shredded", "shred", "grated", "grate")
            )
        )
        cheese_guard = (
            any(key in leaf or key in lower_title for key in _GENERIC_CHEESE_GUARD)
            and "pizza" not in tokens
            or (
                "pizza" in tokens
                and not pizza_cheese_product
                and any(key in leaf or key in lower_title for key in _GENERIC_CHEESE_GUARD)
            )
        ) and not ("cream cheese" in lower_title and "spread" in leaf)
        cheese_variety = next(
            (
                (needle, slug, display)
                for needle, slug, display in CHEESE_VARIETIES
                if needle in lower_title
            ),
            None,
        )
        cheese_context = category == "dairy" or (
            cheese_variety is not None
            and not any(
                key in leaf
                for key in (
                    "snack",
                    "chips",
                    "crisps",
                    "cracker",
                    "ready",
                    "pasta",
                    "sauce",
                )
            )
        )
        if (
            ("cheese" in tokens or cheese_variety is not None)
            and not cheese_guard
            and cheese_context
        ):
            combined = f"{leaf} {lower_title}"
            matched = cheese_variety or next(
                (
                    (needle, slug, display)
                    for needle, slug, display in CHEESE_VARIETIES
                    if needle in combined
                ),
                None,
            )
            if matched is not None:
                _needle, slug, display = matched
                form = None
                if "block" in combined:
                    form = "block"
                elif "slice" in combined or "sliced" in combined:
                    form = "slices"
                elif "grated" in combined or "shredded" in combined:
                    form = "grated"
                elif "snack" in combined:
                    form = "snack"
                elif "portion" in combined:
                    form = "portion"
                return finish(slug, display, family_category="dairy", form=form)
            return finish("cheese", "Cheese", family_category="dairy")

    # 3b) Biscuits and cookies keep one pantry family even on mislabelled paths.
    if not non_food_path and (
        any(word in tokens for word in ("cookie", "cookies", "biscuit", "biscuits"))
        or any(
            key in leaf
            for key in (
                "biscuits and cookies",
                "biscuit cookies",
                "cookies and donuts",
                "cookies",
                "biscuits",
            )
        )
    ) and not any(
        word in tokens
        for word in (
            "cereal",
            "muesli",
            "ice",
            "frozen",
            "yoghurt",
            "yogurt",
            "soup",
            "mix",
            "dough",
        )
    ):
        return finish("biscuits", "Biscuits & Cookies", family_category="pantry")

    # 4) Chips / crisps / crackers — split by product type, flavor stays variant.
    if not non_food_path and (
        any(
            key in leaf
            for key in (
                "crisps",
                "potato chips",
                "corn chips",
                "chips corn chips",
                "rice and corn snacks",
                "chips",
                "popcorn",
                "pretzels",
                "crackers",
                "cracker",
            )
        )
        or "twisties" in tokens
        or "cracker" in tokens
        or "crackers" in tokens
    ):
        if "corn chips" in leaf or "corn chips" in lower_title or "doritos" in tokens or "nacho" in tokens:
            return finish("corn-chips", "Corn Chips", extra_flavors=sorted(snack_flavor_tokens))
        if "tortilla" in tokens:
            return finish("tortilla-chips", "Tortilla Chips", extra_flavors=sorted(snack_flavor_tokens))
        if "popcorn" in tokens:
            return finish("popcorn", "Popcorn", extra_flavors=sorted(snack_flavor_tokens))
        if "pretzel" in tokens:
            return finish("pretzels", "Pretzels", extra_flavors=sorted(snack_flavor_tokens))
        is_veggie = any(
            key in lower_title
            for key in ("vege chips", "veggie chips", "vegetable chips", "sweet potato", "veggie ring", "veggie rings")
        ) or ("veggie" in tokens or "vege" in tokens or "vegetable" in tokens)
        if is_veggie:
            return finish("vegetable-chips", "Vegetable Chips", extra_flavors=sorted(snack_flavor_tokens))
        if "potato chips" in leaf and "cheese" in tokens and "balls" in tokens:
            return finish("corn-chips", "Corn Chips", extra_flavors=sorted(snack_flavor_tokens))
        if "crackers crisp breads" in leaf:
            return finish("crackers", "Crackers & Crispbread")
        if any(
            word in lower_title
            for word in (
                "cracker",
                "crackers",
                "crispbread",
                "lavosh",
                "shapes",
                "jatz",
                "water cracker",
                "rice cracker",
            )
        ) or (
            "crisps and crackers" in leaf
            and "chip" not in lower_title
            and "crisps" not in lower_title
        ):
            return finish("crackers", "Crackers & Crispbread")
        if "chips" in lower_title or "crisps" in lower_title or "potato" in tokens or "potato chips" in leaf:
            return finish("potato-chips", "Potato Chips", extra_flavors=sorted(snack_flavor_tokens))
        if "rice and corn snacks" in leaf:
            return finish("corn-chips", "Corn Chips", extra_flavors=sorted(snack_flavor_tokens))
        if "cracker" in leaf or "crackers" in leaf or "crispbread" in leaf or "crispbreads" in leaf:
            return finish("cracker", "Cracker")
        if (
            "twisties" in tokens
            or "twisties" in raw_tokens
            or any(
                key in leaf
                for key in ("corn snacks", "rice and corn snacks", "corn chips")
            )
        ):
            return finish("corn-chips", "Corn Chips", extra_flavors=sorted(snack_flavor_tokens))
        return None

    # 5) Bread / bakery families.
    if not non_food_path and (
        "breadcrumbs" in tokens
        or "breadcrumb" in tokens
        or ("bread" in tokens and ("crumbs" in tokens or "crumb" in tokens))
    ):
        return finish("breadcrumbs", "Breadcrumbs", family_category="pantry")
    bread_is_compound = False
    if not non_food_path and "crackers crisp breads" not in leaf:
        if (
            "mix" in tokens
            and any(
                word in tokens
                for word in (
                    "bread",
                    "cake",
                    "muffin",
                    "pancake",
                    "brownie",
                    "cookie",
                    "biscuit",
                )
            )
        ):
            return finish("baking-mix", "Baking Mix", family_category="pantry")
        if type_tokens in ("croissant", "croissants"):
            return finish("croissants", "Croissants", family_category="bakery")
        if type_tokens in ("pastry", "pastries", "danish", "danishes"):
            return finish("pastry", "Pastry", family_category="bakery")
        if type_tokens in ("brownie", "brownies"):
            return finish("brownies", "Brownies", family_category="bakery")
        if (
            any(
                key in leaf
                for key in (
                    "bread",
                    "bakery",
                    "wrap and flatbread",
                    "rolls and bagels",
                    "rolls",
                    "bagels",
                    "buns",
                )
            )
            or (
                any(word in tokens for word in ("bun", "buns", "slider", "sliders"))
                and category != "protein"
            )
            or "sourdough" in tokens
            or has_phrase("garlic bread")
            or type_tokens in ("bread", "sourdough", "loaf")
        ):
            if "sourdough" in tokens or "sourdough" in leaf:
                variety = next(
                    (word for word in ("white", "multigrain", "wholemeal", "rye") if word in tokens),
                    None,
                )
                return finish("sourdough", "Sourdough", family_category="bakery", variety=variety)
            if "garlic" in tokens and "bread" in tokens:
                return finish("garlic-bread", "Garlic Bread", family_category="bakery")
            if "breadcrumbs" in tokens or "breadcrumb" in tokens:
                return finish("breadcrumbs", "Breadcrumbs", family_category="pantry")
            if "naan" in tokens:
                return finish("naan", "Naan", family_category="bakery")
            if "breadstick" in tokens or "breadsticks" in tokens:
                return finish("breadsticks", "Breadsticks", family_category="pantry")
            if (
                "flatbread" in tokens
                or "wrap" in tokens
                or "tortilla" in tokens
                or "pita" in tokens
                or "pitta" in tokens
                or ("lebanese" in tokens and "bread" in tokens)
            ):
                return finish("flatbread", "Flatbread & Wraps", family_category="bakery")
            if (
                any(key in leaf for key in ("rolls", "bagels", "buns"))
                or any(
                    word in tokens
                    for word in (
                        "roll",
                        "rolls",
                        "bagel",
                        "bagels",
                        "bun",
                        "buns",
                        "slider",
                        "sliders",
                    )
                )
            ):
                return finish("bread-rolls", "Bread Rolls & Bagels", family_category="bakery")
            bread_head = False
            if "bread" in tokens:
                bread_index = tokens.index("bread")
                trailing = tokens[bread_index + 1 :]
                bread_blocking = {
                    "mix",
                    "brownie",
                    "brownies",
                    "cake",
                    "cakes",
                    "pudding",
                    "pie",
                    "pickles",
                    "pickle",
                    "crumbs",
                    "crumb",
                    "buns",
                    "bun",
                    "rolls",
                    "roll",
                    "pizza",
                    "sauce",
                    "chips",
                    "crisps",
                    "snack",
                    "snacks",
                    "floss",
                    "candy",
                }
                sweet_modifiers = {
                    "banana",
                    "date",
                    "carrot",
                    "zucchini",
                    "pumpkin",
                    "chocolate",
                    "cinnamon",
                    "walnut",
                }
                bread_head = not any(
                    word in bread_blocking for word in trailing
                ) and not any(word in sweet_modifiers for word in tokens)
                if not bread_head:
                    bread_is_compound = True
            if (
                bread_head
                or type_tokens == "loaf"
                or (
                    "loaf" in tokens
                    and not any(
                        word in tokens
                        for word in ("banana", "date", "chocolate", "fruit")
                    )
                )
            ):
                variety = next(
                    (
                        word
                        for word in (
                            "white",
                            "wholemeal",
                            "multigrain",
                            "grain",
                            "rye",
                            "seeded",
                            "low carb",
                        )
                        if word in tokens
                    ),
                    None,
                )
                return finish("bread", "Bread", family_category="bakery", variety=variety)

    if (
        not non_food_path
        and not bread_is_compound
        and type_tokens is None
        and leaf
        in (
            "bakery",
            "breads",
            "bread",
            "sliced breads",
            "speciality breads",
            "speciality breads rolls",
        )
    ):
        return finish("bakery", "Bakery", family_category="bakery")

    if not non_food_path:
        if "spring" in tokens and (
            type_tokens in ("roll", "rolls")
            or any(word in tokens for word in ("roll", "rolls"))
        ):
            return finish("spring-rolls", "Spring Rolls", family_category="pantry")
        if "fruit" in tokens and type_tokens in ("roll", "rolls"):
            return finish("fruit-rolls", "Fruit Rolls", family_category="pantry")

    # 6) Pasta sauces and condiment sauces.
    if not non_food_path:
        if "pasta sauces" in leaf or "pasta sauce" in lower_title:
            if "pesto" in tokens:
                return finish("pesto", "Pesto")
            variety = next(
                (
                    value.title()
                    for value in (
                        "bolognese",
                        "bolognaise",
                        "carbonara",
                        "arrabbiata",
                        "marinara",
                        "basilico",
                        "napoletana",
                    )
                    if value in tokens
                ),
                None,
            )
            if "passata" in tokens and "pasta sauce" not in lower_title:
                return finish("passata", "Passata")
            if "pizza" in lower_title:
                return finish("pizza-sauce", "Pizza Sauce")
            return finish("pasta-sauce", "Pasta Sauce", variety=variety)
        if "mayonnaise" in leaf or has("mayonnaise"):
            return finish("mayonnaise", "Mayonnaise")
        if "dressings" in leaf and ("dressing" in tokens or "salad" in tokens):
            return finish("salad-dressing", "Salad Dressing")
        if "soy" in tokens and "sauce" in tokens:
            return finish("soy-sauce", "Soy Sauce")
        if any(key in leaf for key in ("sauces", "gravy and stocks", "stocks gravy")):
            if "gravy" in tokens or "stock" in tokens or "gravy" in leaf or "stocks" in leaf:
                if "stock" in tokens or "stock" in leaf:
                    return finish("stock", "Stock")
                return finish("gravy", "Gravy")
            if "tomato" in tokens and ("sauce" in tokens or "bbq" in lower_title):
                return finish("tomato-sauce", "Tomato Sauce")
            return finish("sauce", "Sauce")

        if "relish" in tokens:
            return finish("relish", "Chutney & Relish", family_category="pantry")
        if "curry" in tokens and ("leaves" in tokens or "leaf" in tokens):
            if category == "produce":
                return finish("fresh-herbs", "Fresh Herbs", family_category="produce")
        if (
            "curry" in tokens
            and type_tokens in ("curry", None)
            and not any(word in tokens for word in ("powder", "seasoning", "leaves", "leaf", "sauce"))
            and not any(key in leaf for key in ("ready", "frozen meal", "ready meal"))
        ):
            return finish("curry", "Curry", family_category="pantry")

        if type_tokens == "quinoa" or ("quinoa" in tokens and type_tokens is None):
            return finish("quinoa", "Quinoa", family_category="pantry")
        if "pesto" in tokens and (
            type_tokens == "pesto" or type_tokens is None or "pesto" in leaf
        ):
            return finish("pesto", "Pesto", family_category="pantry")

        if not non_food_path and "paste" in tokens:
            return finish("paste", "Pastes", family_category="pantry")
        if (
            not non_food_path
            and any(word in tokens for word in ("dip", "dips", "hummus", "houmous", "tzatziki"))
            and not any(key in leaf for key in ("chip", "chips", "crisps"))
        ):
            return finish("dip", "Dip & Pate", family_category="pantry")

        # 6b) Chilled desserts, malted drinks and soft drinks before
        # chocolate/milk flavors.
        prepared_rice = (
            "canned" in path_lower
            or any(
                key in path_lower
                for key in (
                    "ready to eat",
                    "ready meal",
                    "frozen meal",
                    "convenience meal",
                    "chilled meal",
                )
            )
            or any(
                key in leaf
                for key in (
                    "ready",
                    "frozen meal",
                    "ready meal",
                    "convenience",
                    "soup",
                    "meal",
                )
            )
            or any(
                word in tokens
                for word in (
                    "curry",
                    "soup",
                    "stew",
                    "casserole",
                    "meal",
                    "bowl",
                    "salad",
                    "pasta",
                    "noodles",
                )
            )
        )
        if type_tokens == "rice" and not prepared_rice and not any(
            word in tokens
            for word in (
                "vinegar",
                "oil",
                "milk",
                "drink",
                "paper",
                "cake",
                "cakes",
                "cracker",
                "crackers",
                "noodle",
                "noodles",
                "flour",
                "puff",
                "puffs",
                "bubble",
                "bubbles",
            )
        ):
            return finish("rice", "Rice", family_category="pantry")
        if type_tokens == "rice" and prepared_rice:
            if "soup" in tokens or "soup" in leaf:
                return finish("soup", "Soup", family_category="pantry")
            if "canned" in path_lower or "tinned" in path_lower:
                if any(
                    word in tokens
                    for word in ("tuna", "salmon", "fish", "seafood", "sardine", "sardines", "mackerel")
                ):
                    return finish("canned-seafood", "Canned Seafood", family_category="pantry")
            else:
                return finish("ready-meals", "Ready Meals", family_category="pantry")
        if type_tokens in ("mousse", "mousses"):
            return finish("mousse", "Mousse")
        if type_tokens in ("pudding", "puddings"):
            return finish("pudding", "Pudding")
        kitkat_cue = (
            "kitkat" in raw_tokens
            or "kitkat" in brand_tokens
            or "kit kat" in raw_name.lower()
        )
        milo_block_cue = "milo" in raw_tokens and any(
            word in tokens for word in ("block", "chunky")
        )
        chocolate_cue = kitkat_cue or "chocolate" in tokens or milo_block_cue
        cereal_cue = "cereal" in tokens or type_tokens in ("cereal", "muesli", "oats")
        malted_cue = any(
            token in raw_tokens for token in ("milo", "ovaltine", "horlicks")
        ) or (
            ("malt" in tokens or "malted" in tokens)
            and any(
                word in tokens
                for word in ("drink", "powder", "milk", "beverage", "pouch", "tin")
            )
        )
        if (
            malted_cue
            and not chocolate_cue
            and not cereal_cue
            and "bar" not in tokens
            and "bars" not in tokens
        ):
            return finish("malted-drink", "Malted Drink", family_category="pantry")
        if malted_cue and cereal_cue and not chocolate_cue:
            family_leaf = re.sub(r"\s*&\s*", " and ", leaf)
            if family_leaf in LEAF_FAMILIES:
                slug, display = LEAF_FAMILIES[family_leaf]
                return finish(slug, display, family_category="pantry")
            return finish("cereal", "Cereal", family_category="pantry")

        # 6c) Soft drinks, sodas, ginger ale and functional drinks.
        if (
            not non_food_path
            and "energy" in tokens
            and "drink" in tokens
        ):
            return finish("energy-drink", "Energy Drink", family_category="pantry")
        if (
            not non_food_path
            and "sports" in tokens
            and "drink" in tokens
        ):
            return finish("sports-drink", "Sports Drink", family_category="pantry")
        if (
            not non_food_path
            and any(word in tokens for word in ("shot", "shots"))
            and not any(
                word in tokens
                for word in (
                    "coffee",
                    "espresso",
                    "chocolate",
                    "whisky",
                    "whiskey",
                    "vodka",
                    "tequila",
                    "rum",
                    "gin",
                )
            )
            and category != "protein"
        ):
            return finish("health-shot", "Health Shots", family_category="pantry")
        soft_drink_cue = (
            ("soft" in tokens and "drink" in tokens)
            or any(word in tokens for word in ("cola", "soda", "lemonade"))
            or ("ginger" in tokens and "ale" in tokens)
            or "jarritos" in tokens
            or "jarritos" in brand_tokens
            or "jarritos" in raw_tokens
        )
        snack_aisle_guard = any(
            key in leaf
            for key in (
                "confection",
                "sweets",
                "lollies",
                "lolly",
                "chocolate",
                "snack",
                "biscuit",
                "cracker",
            )
        ) or any(
            word in tokens
            for word in (
                "gummy",
                "lolly",
                "lollies",
                "candy",
                "chocolate",
                "cake",
                "cakes",
                "biscuit",
                "biscuits",
                "cookie",
                "cookies",
                "sorbet",
                "ice",
            )
        )
        if (
            soft_drink_cue
            and not snack_aisle_guard
            and not any(word in tokens for word in ("sauce", "bbq", "glaze", "marinade", "dressing"))
            and not ("soda" in tokens and "water" in tokens and "cola" not in tokens)
        ):
            return finish("soft-drink", "Soft Drink", family_category="pantry")
        if (
            any(
                "biotic" in token and not token.startswith("anti")
                for token in tokens
            )
            and not snack_aisle_guard
            and not any(word in tokens for word in ("yoghurt", "yogurt", "powder"))
        ):
            return finish("probiotic-drink", "Probiotic Drink", family_category="pantry")
        if (
            any(word in tokens for word in ("electrolyte", "electrolytes", "hydration"))
            and not snack_aisle_guard
            and not any(word in tokens for word in ("yoghurt", "yogurt"))
        ):
            return finish("sports-drink", "Sports Drink", family_category="pantry")
        if (
            any(word in tokens for word in ("beer", "lager"))
            and not any(
                word in tokens
                for word in (
                    "ginger",
                    "root",
                    "battered",
                    "batter",
                    "fish",
                    "chicken",
                    "chips",
                    "crisps",
                    "pie",
                    "bread",
                    "sausage",
                    "onion",
                )
            )
        ):
            if (
                ("alcohol" in tokens and "free" in tokens)
                or ("non" in tokens and "alcoholic" in tokens)
                or "alcohol-free" in raw_name.lower()
            ):
                return finish(
                    "alcohol-free-beer", "Alcohol-Free Beer", family_category="pantry"
                )
            return finish("beer", "Beer", family_category="pantry")

        # 7) Chocolate, before milk/chocolate-flavored products.
        if "hot chocolate" in lower_title or "drinking chocolate" in lower_title:
            return finish("hot-chocolate", "Hot Chocolate")
        if "chocolate spreads" in leaf:
            return finish("chocolate-spread", "Chocolate Spread")
        chocolate_leaf = (
            "chocolate" in leaf
            and not any(key in leaf for key in ("tea", "coffee", "hot", "spread"))
        ) or leaf in {
            "chocolate bars",
            "chocolate blocks",
            "chocolate share packs",
            "chocolate multipacks",
            "boxed chocolates",
            "chocolate",
        }
        if chocolate_leaf or kitkat_cue or milo_block_cue or (
            "chocolate" in tokens
            and any(key in leaf for key in ("confectionery", "snack", "sweets", "boxed", "multipacks"))
            and not (
                "milk" in tokens
                and any(word in tokens for word in ("flavoured", "flavored"))
            )
        ):
            form = None
            if "block" in leaf or "block" in tokens:
                form = "block"
            elif "share" in leaf:
                form = "share pack"
            elif "multipack" in leaf:
                form = "multipack"
            elif "box" in leaf:
                form = "box"
            elif "bar" in leaf or "bar" in tokens:
                form = "bar"
            variety = next(
                (word for word in ("milk", "dark", "white") if word in tokens),
                None,
            )
            return finish("chocolate", "Chocolate", form=form, variety=variety)

        # 8) Creams / dairy blends / milk / eggs / butter.
        if (
            "dairy" in tokens
            and "free" not in tokens
            and any(word in tokens for word in ("blend", "spreadable"))
        ):
            return finish("dairy-blend", "Dairy Blend", family_category="dairy")
        cream_non_dairy_guard = any(
            word in tokens
            for word in ("dip", "dips", "sauce", "sauces", "dressing", "chips", "crisps", "cracker", "crackers")
        )
        if (
            type_tokens == "coconut cream" or (has_phrase("coconut cream") and type_tokens is None)
        ) and category != "bakery":
            return finish("coconut-cream", "Coconut Cream", family_category="pantry")
        if type_tokens == "sour cream" and not cream_non_dairy_guard:
            return finish("sour-cream", "Sour Cream", family_category="dairy")
        if (
            type_tokens == "cream"
            and "tartar" not in tokens
            and not cream_non_dairy_guard
            and not ("milk" in tokens and ("milk" in leaf or "milk" in path_lower))
        ):
            return finish("cream", "Cream", family_category="dairy")

        milk_phrase_head = has_phrase("milk chocolate") or type_tokens == "milk chocolate"
        if "milk" in tokens and not milk_phrase_head:
            if has_phrase("almond milk"):
                return finish("almond-milk", "Almond Milk", family_category="dairy")
            if has_phrase("soy milk"):
                return finish("soy-milk", "Soy Milk", family_category="dairy")
            if has_phrase("oat milk"):
                return finish("oat-milk", "Oat Milk", family_category="dairy")
            if has_phrase("coconut milk"):
                return finish("coconut-milk", "Coconut Milk", family_category="dairy")
            milk_context = (
                "milk" in leaf
                or "dairy" in path_lower
                or any(key in leaf for key in ("long life milk", "flavoured milk"))
            )
            flavoured_milk = (
                "flavoured milk" in leaf
                or "flavoured" in tokens
                or "flavored" in tokens
                or bool(flavors_sorted)
                or "iced coffee" in leaf
            )
            if milk_context or flavoured_milk:
                if flavoured_milk:
                    return finish("flavoured-milk", "Flavoured Milk", family_category="dairy")
                return finish("milk", "Milk", family_category="dairy")

        egg_tokens = "egg" in tokens or "eggs" in tokens
        if egg_tokens:
            egg_snack_context = (
                "chocolate" in tokens
                or any(
                    key in leaf
                    for key in (
                        "confectionery",
                        "sweets",
                        "chocolate",
                        "lolly",
                        "lollies",
                        "snack",
                    )
                )
                or any(token in raw_tokens for token in ("kinder", "easter"))
            )
            if (
                type_tokens in ("egg", "eggs")
                and (category == "dairy" or "egg" in leaf or "eggs" in leaf)
                and not egg_snack_context
            ):
                return finish("eggs", "Eggs", family_category="dairy")
            if egg_snack_context:
                if (
                    "chocolate" in tokens
                    or "chocolate" in leaf
                    or any(token in raw_tokens for token in ("kinder", "easter"))
                ):
                    return finish("chocolate", "Chocolate", family_category="pantry")
                return finish("confectionery", "Confectionery", family_category="pantry")

        if "peanut" in tokens and "butter" in tokens:
            return finish("peanut-butter", "Peanut Butter", family_category="pantry")

        spread_cue = (
            type_tokens == "butter"
            or any(
                word in tokens
                for word in ("margarine", "buttery", "spread", "spreads", "spreadable")
            )
        )
        if (
            spread_cue
            and not (
                set(tokens)
                & {
                    "peanut",
                    "body",
                    "cocoa",
                    "shea",
                    "nut",
                    "chocolate",
                    "cheese",
                    "cream",
                    "dip",
                    "dips",
                    "hummus",
                    "tahini",
                    "jam",
                    "pesto",
                    "vegemite",
                    "marmite",
                    "avocado",
                    "garlic",
                    "oil",
                    "fruit",
                    "berry",
                    "honey",
                }
            )
            and (
                category == "dairy"
                or "butter" in leaf
                or "margarine" in leaf
                or "spread" in leaf
                or any(word in tokens for word in ("buttery", "spread", "spreads", "spreadable"))
            )
        ):
            if any(
                word in tokens
                for word in ("margarine", "buttery", "spread", "spreads", "spreadable")
            ) or "margarine" in leaf:
                return finish("margarine", "Margarine & Spreads", family_category="dairy")
            return finish("butter", "Butter", family_category="dairy")

        # 9) Produce / protein families from the title type.
        if (
            not non_food_path
            and "protein" in tokens
            and not any(
                word in tokens
                for word in (
                    "bar",
                    "bars",
                    "shake",
                    "shakes",
                    "smoothie",
                    "smoothies",
                    "drink",
                    "drinks",
                    "beverage",
                    "yoghurt",
                    "yogurt",
                    "cookie",
                    "cookies",
                    "ball",
                    "balls",
                    "bite",
                    "bites",
                    "cereal",
                    "muesli",
                    "bread",
                    "pasta",
                    "noodles",
                    "pancake",
                    "pancakes",
                    "granola",
                    "porridge",
                )
            )
            and (
                "powder" in tokens
                or any(
                    key in path_lower
                    for key in (
                        "sports nutrition",
                        "sports-nutrition",
                        "health food",
                        "health foods",
                        "protein powder",
                        "supplement",
                        "supplements",
                    )
                )
                or (
                    category in ("other", "pantry")
                    and any(key in leaf for key in ("sports", "nutrition", "protein", "health"))
                )
                or type_tokens is None
            )
        ):
            return finish("protein-powder", "Protein Powder", family_category="pantry")
        if any(word in tokens for word in ("kyiv", "kyivs", "kiev", "kievs")):
            return finish("chicken-kyivs", "Chicken Kyivs", family_category="protein")
        if type_tokens in ("cake", "cakes") and (
            "fish" in leaf
            or any(word in tokens for word in ("fish", "salmon", "tuna", "prawn", "seafood"))
        ):
            return finish("fish-cakes", "Fish Cakes", family_category="protein")
        if "meatball" in tokens or "meatballs" in tokens:
            return finish("meatballs", "Meatballs", family_category="protein")
        prepared_dish_tokens = set(tokens) & _PREPARED_DISH_TOKENS
        processed_produce_tokens = set(tokens) & _PROCESSED_PRODUCE_TOKENS
        if "asparagus" in tokens and not prepared_dish_tokens:
            return finish("asparagus", "Asparagus", family_category="produce")
        if (
            ("shallot" in tokens or "shallots" in tokens)
            and category == "produce"
            and not processed_produce_tokens
        ):
            return finish("shallots", "Shallots", family_category="produce")
        canned_title_context = not non_food_path and (
            "canned" in path_lower
            or "tinned" in path_lower
            or "canned" in tokens
            or "tinned" in tokens
        )
        if canned_title_context and not any(
            word in tokens for word in ("soup", "sauce")
        ):
            if any(
                word in tokens
                for word in (
                    "tuna",
                    "salmon",
                    "sardine",
                    "sardines",
                    "mackerel",
                    "herring",
                    "anchovy",
                    "anchovies",
                    "pilchard",
                    "pilchards",
                    "fish",
                    "seafood",
                    "prawn",
                    "prawns",
                    "crab",
                    "oyster",
                    "oysters",
                    "mussel",
                    "mussels",
                    "squid",
                    "calamari",
                )
            ):
                return finish(
                    "canned-seafood", "Canned Seafood", family_category="pantry"
                )
            if any(
                word in tokens
                for word in (
                    "chicken",
                    "beef",
                    "pork",
                    "ham",
                    "spam",
                    "luncheon",
                    "meat",
                    "meatball",
                    "meatballs",
                    "sausage",
                    "sausages",
                    "frankfurt",
                    "frankfurts",
                    "turkey",
                )
            ):
                return finish(
                    "canned-meat", "Canned Meat & Meals", family_category="pantry"
                )
        if any(
            word in tokens
            for word in (
                "sardines",
                "sardine",
                "anchovy",
                "anchovies",
                "pilchards",
                "pilchard",
                "mackerel",
                "herring",
            )
        ) and (
            category in ("pantry", "other")
            or any(
                word in tokens
                for word in ("springwater", "spring", "brine", "canned", "tinned", "smoked")
            )
        ):
            return finish(
                "canned-seafood", "Canned Seafood", family_category="pantry"
            )
        if category == "produce":
            for phrase, slug, display in _PRODUCE_ALIASES:
                if slug in ("shallots", "asparagus") and (
                    processed_produce_tokens or prepared_dish_tokens
                ):
                    continue
                if _remove_phrase_tokens(tokens, phrase)[1]:
                    return finish(slug, display, family_category="produce")
        if category == "protein":
            if "sausage" in tokens or "sausages" in tokens:
                return finish("sausages", "Sausages", family_category="protein")
            if any(
                word in tokens for word in ("frankfurt", "frankfurts")
            ):
                return finish(
                    "frankfurts", "Frankfurts", family_category="protein"
                )
            if "mince" in tokens:
                return finish("mince", "Mince", family_category="protein")
            protein_head = next(
                (
                    word
                    for word in (
                        "salmon",
                        "tuna",
                        "chicken",
                        "beef",
                        "pork",
                        "lamb",
                        "bacon",
                        "ham",
                        "turkey",
                        "fish",
                    )
                    if word in tokens
                ),
                None,
            )
            if protein_head is not None:
                return finish(
                    protein_head,
                    protein_head.title(),
                    family_category="protein",
                )
        if (
            any(
                word in tokens
                for word in (
                    "octopus",
                    "squid",
                    "calamari",
                    "mussels",
                    "mussel",
                    "oysters",
                    "oyster",
                    "scallops",
                    "scallop",
                    "clams",
                    "clam",
                    "crab",
                    "lobster",
                    "seafood",
                    "sardine",
                    "sardines",
                    "mackerel",
                    "herring",
                    "anchovy",
                    "anchovies",
                )
            )
            and not any(
                word in tokens
                for word in (
                    "chips",
                    "crisps",
                    "cracker",
                    "crackers",
                    "sauce",
                    "soup",
                    "flavour",
                    "flavoured",
                    "flavor",
                    "flavored",
                )
            )
        ):
            return finish("seafood", "Seafood", family_category="protein")
        if (
            any(word in tokens for word in ("prawn", "prawns", "shrimp", "shrimps"))
            and not any(word in tokens for word in ("cracker", "crackers", "chip", "chips", "crisps"))
            and (
                category == "protein"
                or "seafood" in leaf
                or "prawn" in leaf
                or "seafood" in path_lower
                or "meat" in path_lower
                or "deli" in path_lower
            )
        ):
            return finish("prawns", "Prawns", family_category="protein")
        if type_tokens and category in ("produce", "protein"):
            if "sausage" in tokens or "sausages" in tokens:
                return finish("sausages", "Sausages", family_category="protein")
            if "mince" in tokens:
                return finish("mince", "Mince", family_category="protein")
            protein_head = next(
                (
                    word
                    for word in (
                        "salmon",
                        "tuna",
                        "chicken",
                        "beef",
                        "pork",
                        "lamb",
                        "bacon",
                        "ham",
                        "turkey",
                        "fish",
                    )
                    if word in tokens
                ),
                None,
            )
            if protein_head is not None:
                return finish(
                    protein_head,
                    protein_head.title(),
                    family_category="protein",
                )
            if type_tokens in ("salmon", "tuna", "chicken", "beef", "pork", "lamb", "bacon", "ham"):
                return finish(
                    type_tokens.replace(" ", "-"),
                    type_tokens.title(),
                    family_category="protein" if type_tokens in ("salmon", "tuna", "chicken", "beef", "pork", "lamb", "bacon", "ham") else category,
                )
            if category == "produce" and type_tokens not in _PRODUCE_BLOCKED_TYPES:
                canonical_slug, canonical_display = _canonical_type_family(type_tokens)
                return finish(canonical_slug, canonical_display)

        if "cordial" in tokens:
            return finish("cordial", "Cordial", family_category="pantry")
        if "kombucha" in tokens:
            return finish("kombucha", "Kombucha", family_category="pantry")
        if (
            "ginger" in tokens
            and "beer" in tokens
            and not any(
                word in tokens
                for word in ("cordial", "syrup", "squash", "concentrate", "mixer", "powder")
            )
        ):
            return finish("ginger-beer", "Ginger Beer", family_category="pantry")

        # 10) Coffee / tea / infusions.
        if "infusion" in tokens or "infusions" in tokens or (
            "herbal" in tokens and ("tea" in tokens or "infusions" in tokens)
        ):
            return finish("herbal-tea", "Herbal Tea", family_category="pantry")
        if (
            any(word in tokens for word in ("latte", "cappuccino", "mocha"))
            and "milk" not in tokens
            and "iced" not in tokens
            and not any(key in leaf for key in ("capsule", "capsules", "beans", "ground"))
        ):
            return finish("coffee-mix", "Coffee Mix", family_category="pantry")
        if (
            "lazzio" in brand_tokens
            or "lazzio" in raw_tokens
            or (
                "luxe" in tokens
                and "reserve" in tokens
                and "tea" not in tokens
                and "chocolate" not in tokens
            )
        ):
            return finish("coffee", "Coffee", family_category="pantry")
        if "coffee" in leaf and "instant coffee" in leaf:
            return finish("instant-coffee", "Instant Coffee")
        if "coffee capsules" in leaf:
            return finish("coffee-capsules", "Coffee Capsules")
        if "iced coffee" in leaf:
            return finish("iced-coffee", "Iced Coffee")
        if "coffee" in leaf and not any(key in leaf for key in ("tea coffee", "chocolate")):
            return finish("coffee", "Coffee")
        if "tea bags" in leaf:
            return finish("tea-bags", "Tea Bags")
        if "iced teas" in leaf:
            return finish("iced-tea", "Iced Tea")
        hot_drink_guard = {
            "cake",
            "cakes",
            "muffin",
            "muffins",
            "biscuit",
            "biscuits",
            "cookie",
            "cookies",
            "cracker",
            "crackers",
            "bread",
            "loaf",
            "pastry",
            "pastries",
            "scone",
            "scones",
            "scroll",
            "scrolls",
            "brownie",
            "brownies",
            "slice",
            "slices",
            "sauce",
            "dressing",
            "yoghurt",
            "yogurt",
            "ice",
            "chocolate",
            "bar",
            "bars",
            "cereal",
            "muesli",
            "oats",
            "granola",
            "candy",
            "lolly",
            "lollies",
            "gummy",
            "rub",
            "scrub",
        }
        if (
            "coffee" in tokens
            and "tea" not in tokens
            and not (set(tokens) & hot_drink_guard)
        ):
            if "capsule" in tokens or "capsules" in tokens:
                return finish("coffee-capsules", "Coffee Capsules")
            return finish("coffee", "Coffee")
        if (
            "tea" in tokens
            and "coffee" not in tokens
            and "chocolate" not in tokens
            and not (set(tokens) & hot_drink_guard)
        ):
            if "bags" in tokens:
                return finish("tea-bags", "Tea Bags")
            return finish("tea", "Tea")

        # 11) Oils and vinegars.
        non_food_oil_tokens = {
            "essential",
            "baby",
            "massage",
            "body",
            "hair",
            "motor",
            "engine",
            "machine",
            "lubricant",
            "lubricating",
        }
        if not non_food_path and (
            "oils and vinegar" in leaf
            or "oils-vinegars" in leaf
            or "oil" in leaf
            or "vinegar" in leaf
            or (
                any(word in tokens for word in ("oil", "vinegar"))
                and not (set(tokens) & non_food_oil_tokens)
            )
        ):
            if "vinegar" in tokens:
                return finish("vinegar", "Vinegar")
            if has_phrase("extra virgin olive oil") or ("extra" in tokens and "virgin" in tokens and "olive" in tokens):
                return finish("extra-virgin-olive-oil", "Extra Virgin Olive Oil")
            if "olive" in tokens and "oil" in tokens:
                return finish("olive-oil", "Olive Oil")
            if "oil" in tokens:
                return finish("cooking-oil", "Cooking Oil")

        if (
            any(word in tokens for word in ("lychee", "lychees"))
            and not any(
                word in tokens
                for word in (
                    "tea",
                    "drink",
                    "drinks",
                    "juice",
                    "yoghurt",
                    "yogurt",
                    "ice",
                    "sorbet",
                    "gummy",
                    "lolly",
                    "lollies",
                    "candy",
                    "chocolate",
                    "cake",
                    "tart",
                )
            )
        ):
            if category == "produce":
                return finish("lychees", "Lychees", family_category="produce")
            return finish("canned-fruit", "Canned Fruit", family_category="pantry")

        # 12) Honey / nuts / dried fruit / snack mixes / jerky.
        if not non_food_path:
            honey_guard = {
                "yoghurt",
                "yogurt",
                "chicken",
                "pork",
                "beef",
                "lamb",
                "ham",
                "sausage",
                "sausages",
                "sauce",
                "dressing",
                "marinade",
                "mustard",
                "soy",
                "ice",
                "cream",
                "milk",
                "cereal",
                "muesli",
                "bar",
                "bars",
                "biscuit",
                "biscuits",
                "cookie",
                "cookies",
                "cake",
                "cakes",
                "bread",
                "tea",
            }
            if (
                "honey" in tokens
                and (type_tokens == "honey" or "honey" in leaf)
                and not (set(tokens) & honey_guard)
            ):
                return finish("honey", "Honey", family_category="pantry")
            if "mix" in tokens and any(
                word in tokens for word in ("cowboy", "party", "trail", "snack")
            ):
                return finish("snack-mix", "Snack Mix", family_category="pantry")

        if any(key in leaf for key in ("nuts", "dried fruit", "jerky")):
            if "jerky" in tokens:
                return finish("jerky", "Jerky")
            if any(
                word in tokens
                for word in ("sultanas", "raisins", "prunes", "dates", "apricots", "cranberries", "dried")
            ):
                return finish("dried-fruit", "Dried Fruit")
            return finish("nuts", "Nuts & Dried Fruit")

        if not non_food_path and category in ("pantry", "other"):
            if "jerky" in tokens:
                return finish("jerky", "Jerky")
            dried_tokens = {
                "sultanas",
                "raisins",
                "prunes",
                "apricots",
                "cranberries",
                "cranberry",
                "sultana",
                "raisin",
                "prune",
                "apricot",
            }
            dried_fruit_words = {
                "mango",
                "mangoes",
                "pineapple",
                "apple",
                "apples",
                "banana",
                "bananas",
                "pear",
                "pears",
                "peach",
                "peaches",
                "cherry",
                "cherries",
                "berry",
                "berries",
                "fig",
                "figs",
                "date",
                "dates",
            }
            if (set(tokens) & dried_tokens) or (
                "dried" in tokens and bool(set(tokens) & dried_fruit_words)
            ):
                return finish("dried-fruit", "Dried Fruit", family_category="pantry")
            nut_tokens = {
                "walnut",
                "walnuts",
                "cashew",
                "cashews",
                "pecan",
                "pecans",
                "pistachio",
                "pistachios",
                "hazelnut",
                "hazelnuts",
                "macadamia",
                "macadamias",
                "almond",
                "almonds",
                "peanut",
                "peanuts",
            }
            nut_guard = {
                "milk",
                "butter",
                "oil",
                "chocolate",
                "bar",
                "bars",
                "biscuit",
                "biscuits",
                "cookie",
                "cookies",
                "cake",
                "cakes",
                "bread",
                "muesli",
                "cereal",
                "sauce",
                "dressing",
                "satay",
                "stir",
                "salad",
            }
            nut_hits = sorted(set(tokens) & nut_tokens)
            if nut_hits and not (set(tokens) & nut_guard):
                nut_word = nut_hits[-1]
                canonical_slug, canonical_display = _canonical_type_family(nut_word)
                return finish(canonical_slug, canonical_display, family_category="pantry")

        # Household/personal-care products can occasionally appear under a
        # mislabelled food aisle in retailer data; trust the title head type.
        non_food_title = {
            "dishwashing",
            "laundry",
            "shampoo",
            "conditioner",
            "toothpaste",
            "toothbrush",
            "deodorant",
            "cleaner",
            "detergent",
            "bleach",
            "sanitiser",
            "sanitizer",
        }
        if tokens and set(tokens) & non_food_title and type_tokens:
            canonical_slug, canonical_display = _canonical_type_family(type_tokens)
            return finish(
                canonical_slug,
                canonical_display,
                family_category="other",
                confidence=LOW_CONFIDENCE,
            )

    if any(key in path_lower for key in ("sports nutrition", "sports-nutrition")):
        return finish("sports-nutrition", "Sports Nutrition", family_category="pantry")

    # 13) Explicit leaf family aliases.
    family_leaf = re.sub(r"\s*&\s*", " and ", leaf)
    if family_leaf in LEAF_FAMILIES:
        slug, display = LEAF_FAMILIES[family_leaf]
        form = None
        if "chocolate" in leaf:
            if "block" in leaf:
                form = "block"
            elif "share" in leaf:
                form = "share pack"
            elif "bar" in leaf:
                form = "bar"
            elif "multipack" in leaf:
                form = "multipack"
            elif "box" in leaf:
                form = "box"
        return finish(slug, display, form=form)

    # 13b) Generic canned-food aisle products use title clues when the leaf is
    # not one of the specific canned_* leaf families above.
    canned_context = (
        not non_food_path
        and (
            "canned" in path_lower
            or "tinned" in path_lower
            or "canned" in tokens
            or "tinned" in tokens
        )
    )
    if canned_context and type_tokens is None:
        if "refried" in tokens or "refried" in lower_title:
            return finish("refried-beans", "Refried Beans", family_category="pantry")
        if any(
            word in tokens
            for word in (
                "bean",
                "beans",
                "lentil",
                "lentils",
                "chickpea",
                "chickpeas",
            )
        ):
            return finish("canned-beans", "Canned Beans & Legumes", family_category="pantry")
        if any(
            word in tokens
            for word in (
                "pineapple",
                "peach",
                "peaches",
                "pear",
                "pears",
                "cherry",
                "cherries",
                "berry",
                "berries",
                "apricot",
                "apricots",
                "fruit",
                "plum",
                "plums",
                "mango",
                "mangoes",
                "lychee",
                "lychees",
            )
        ):
            return finish("canned-fruit", "Canned Fruit", family_category="pantry")
        if any(
            word in tokens
            for word in (
                "beetroot",
                "carrot",
                "carrots",
                "peas",
                "corn",
                "potato",
                "potatoes",
                "mushroom",
                "mushrooms",
                "asparagus",
                "olive",
                "olives",
                "tomato",
                "tomatoes",
                "vegetable",
                "vegetables",
            )
        ):
            return finish("canned-vegetables", "Canned Vegetables", family_category="pantry")
        if any(
            word in tokens
            for word in (
                "meat",
                "ham",
                "spam",
                "chicken",
                "beef",
                "pork",
                "sausage",
                "sausages",
                "stacker",
                "stackers",
            )
        ):
            return finish("canned-meat", "Canned Meat & Meals", family_category="pantry")

    # 14) Generic aisles or unrecognized leaves: only use recognized head types.
    if not non_food_path and leaf in GENERIC_LEAVES:
        blocked = {
            "chicken",
            "beef",
            "bacon",
            "cheese",
            "chocolate",
            "sugar",
            "honey",
            "milk",
            "butter",
            "cream",
            "egg",
            "eggs",
            "potato",
            "potatoes",
            "tomato",
            "tomatoes",
            "bread",
        }
        if (
            type_tokens
            and type_tokens not in blocked
            and type_tokens not in _PASTA_TYPES
        ):
            canonical_slug, canonical_display = _canonical_type_family(type_tokens)
            return finish(canonical_slug, canonical_display)

    if (
        not non_food_path
        and category in ("pantry", "other")
        and any(
            word in tokens
            for word in ("bean", "beans", "chickpea", "chickpeas", "lentil", "lentils")
        )
        and not any(
            word in tokens
            for word in (
                "jelly",
                "chocolate",
                "coffee",
                "vanilla",
                "cocoa",
                "lolly",
                "lollies",
                "candy",
                "gummy",
                "green",
                "french",
                "butter",
            )
        )
        and not any(
            key in leaf
            for key in (
                "confection",
                "sweets",
                "lollies",
                "chocolate",
                "snack",
                "coffee",
                "biscuit",
                "cracker",
            )
        )
    ):
        if "refried" in tokens:
            return finish("refried-beans", "Refried Beans", family_category="pantry")
        if "baked" in tokens:
            return finish(
                "baked-beans", "Baked Beans & Spaghetti", family_category="pantry"
            )
        return finish(
            "canned-beans", "Canned Beans & Legumes", family_category="pantry"
        )

    canonical_slug, canonical_display = _canonical_leaf(leaf)
    if bread_is_compound and canonical_slug == "bread":
        return None
    if leaf and leaf not in GENERIC_LEAVES and not non_food_path:
        return finish(canonical_slug, canonical_display)

    if leaf and leaf not in GENERIC_LEAVES and non_food_path:
        return finish(
            canonical_slug,
            canonical_display,
            confidence=LOW_CONFIDENCE,
        )

    return None


@dataclass
class GroupRebuildSummary:
    groups_created: int = 0
    groups_updated: int = 0
    memberships_created: int = 0
    memberships_updated: int = 0


def _merge_terms(existing: list[str] | None, additions: list[str]) -> list[str]:
    merged: list[str] = []
    for value in [*(existing or []), *additions]:
        lowered = str(value).lower().strip()
        if lowered and lowered not in merged:
            merged.append(lowered)
    return merged[:60]


class _GroupBuilder:
    def __init__(self, session: Session, *, load_all: bool = True):
        self.session = session
        self.groups = (
            list(session.scalars(select(ProductGroup).order_by(ProductGroup.slug)).all())
            if load_all
            else []
        )
        self.by_slug = {group.slug: group for group in self.groups}
        self.by_id = {group.id: group for group in self.groups}
        self.summary = GroupRebuildSummary()

    def _lookup_slug(self, slug: str) -> ProductGroup | None:
        if slug in self.by_slug:
            return self.by_slug[slug]
        group = self.session.scalars(
            select(ProductGroup).where(ProductGroup.slug == slug)
        ).first()
        if group is not None:
            self.by_slug[group.slug] = group
            self.by_id[group.id] = group
            if group not in self.groups:
                self.groups.append(group)
        return group

    def resolve(
        self,
        spec: SemanticSpec,
        *,
        source: str,
    ) -> ProductGroup | None:
        base_slug = spec.slug
        slug = base_slug
        name = spec.name
        group = self._lookup_slug(base_slug)
        if (
            group is not None
            and group.category != spec.category
            and (group.category == "other" or spec.category == "other")
        ):
            # Never fold low-confidence/non-grocery families into a comparable
            # grocery family that happens to share a slug.
            return None
        if group is not None and group.default_unit != spec.default_unit:
            non_comparable = (
                spec.category == "other"
                or spec.confidence < COMPARABLE_CONFIDENCE
            )
            if non_comparable:
                return None
            unit_slug = f"{base_slug}-{spec.default_unit.lower()}"
            unit_group = self._lookup_slug(unit_slug)
            name = f"{spec.name} ({spec.default_unit})"
            if unit_group is not None and unit_group.default_unit == spec.default_unit:
                group = unit_group
                slug = unit_slug
                name = unit_group.name
            else:
                group = None
                slug = unit_slug
                if unit_group is not None:
                    suffix = 2
                    while self._lookup_slug(f"{slug}-{suffix}") is not None:
                        suffix += 1
                    slug = f"{slug}-{suffix}"
        if group is None:
            group = ProductGroup(
                id=new_uuid(),
                slug=slug,
                name=name,
                category=spec.category,
                default_unit=spec.default_unit,
                search_terms=spec.search_terms,
                attributes=spec.attributes,
                source=source,
                active=True,
            )
            self.session.add(group)
            self.groups.append(group)
            self.by_slug[group.slug] = group
            self.by_id[group.id] = group
            self.summary.groups_created += 1
            return group

        changed = False
        if group.source == "auto" and source == "auto":
            if group.name != name or group.category != spec.category or group.search_terms != spec.search_terms:
                group.name = name
                group.category = spec.category
                group.search_terms = _merge_terms(spec.search_terms, [name])
                group.attributes = spec.attributes
                changed = True
        else:
            merged = _merge_terms(group.search_terms, spec.search_terms + [spec.name])
            if merged != (group.search_terms or []):
                group.search_terms = merged
                changed = True
        if group.default_unit != spec.default_unit:
            group.default_unit = spec.default_unit
            changed = True
        if not group.active:
            group.active = True
            changed = True
        if changed:
            self.summary.groups_updated += 1
        return group

    def resolve_gtin(
        self, sku: RetailerSku, spec: SemanticSpec, gtin: str
    ) -> ProductGroup:
        slug = f"gtin-{_slugify(gtin, 120)}"
        group = self._lookup_slug(slug)
        if group is None:
            group = ProductGroup(
                id=new_uuid(),
                slug=slug,
                name=sku.name,
                category=spec.category,
                default_unit=spec.default_unit,
                search_terms=_search_aliases(
                    sku.name, [sku.brand or "", gtin, spec.category]
                ),
                attributes={"gtin": gtin},
                source="auto",
                active=True,
            )
            self.session.add(group)
            self.groups.append(group)
            self.by_slug[group.slug] = group
            self.by_id[group.id] = group
            self.summary.groups_created += 1
            return group
        merged = _merge_terms(
            group.search_terms,
            [sku.name, sku.brand or "", gtin, spec.category],
        )
        if merged != (group.search_terms or []):
            group.search_terms = merged
            self.summary.groups_updated += 1
        attrs = dict(group.attributes or {})
        if attrs.get("gtin") != gtin:
            attrs["gtin"] = gtin
            group.attributes = attrs
            self.summary.groups_updated += 1
        if group.default_unit != spec.default_unit:
            group.default_unit = spec.default_unit
            self.summary.groups_updated += 1
        if not group.active:
            group.active = True
            self.summary.groups_updated += 1
        return group

    def upsert_membership(
        self,
        group: ProductGroup,
        sku: RetailerSku,
        *,
        base_quantity: Decimal,
        base_unit: str,
        confidence: Decimal,
        source: str,
        notes: str | None = None,
        attributes: dict[str, Any] | None = None,
        existing: ProductGroupMembership | None = None,
        lookup_existing: bool = True,
    ) -> ProductGroupMembership:
        membership = existing
        if membership is None and lookup_existing:
            membership = self.session.scalars(
                select(ProductGroupMembership).where(
                    ProductGroupMembership.group_id == group.id,
                    ProductGroupMembership.retailer_sku_id == sku.id,
                )
            ).first()
        values = {
            "base_quantity": base_quantity,
            "base_unit": base_unit,
            "confidence": confidence,
            "source": source,
            "is_primary": True,
            "active": True,
            "notes": notes,
            "attributes": attributes or {},
        }
        if membership is None:
            membership = ProductGroupMembership(
                id=new_uuid(),
                group_id=group.id,
                retailer_sku_id=sku.id,
                **values,
            )
            self.session.add(membership)
            self.summary.memberships_created += 1
            return membership
        changed = False
        for key, value in values.items():
            if getattr(membership, key) != value:
                setattr(membership, key, value)
                changed = True
        if changed:
            self.summary.memberships_updated += 1
        return membership


def _rebuild_groups_incremental(
    session: Session, sku_ids: Iterable[Any]
) -> GroupRebuildSummary:
    ids = list({sku_id for sku_id in sku_ids if sku_id is not None})
    builder = _GroupBuilder(session, load_all=False)
    if not ids:
        return builder.summary
    touched_gtins = {
        normalize_gtin(gtin)
        for gtin in session.scalars(
            select(RetailerSku.gtin).where(
                RetailerSku.id.in_(ids), RetailerSku.gtin.is_not(None)
            )
        ).all()
        if normalize_gtin(gtin)
    }
    active_gtin_rows = session.execute(
        select(RetailerSku.id, RetailerSku.gtin).where(
            RetailerSku.active.is_(True), RetailerSku.gtin.is_not(None)
        )
    ).all()
    normalized_active_gtins = {
        row_id: gtin
        for row_id, raw_gtin in active_gtin_rows
        if (gtin := normalize_gtin(raw_gtin))
    }
    if touched_gtins:
        extra_ids = {
            row_id
            for row_id, gtin in normalized_active_gtins.items()
            if gtin in touched_gtins
        }
        ids = list(set(ids) | extra_ids)
    skus = session.scalars(select(RetailerSku).where(RetailerSku.id.in_(ids))).all()
    memberships = session.scalars(
        select(ProductGroupMembership).where(
            ProductGroupMembership.retailer_sku_id.in_(ids)
        )
    ).all()
    memberships_by_sku: dict[Any, list[ProductGroupMembership]] = {}
    for membership in memberships:
        memberships_by_sku.setdefault(membership.retailer_sku_id, []).append(membership)

    gtin_counts: dict[str, int] = {}
    for gtin in normalized_active_gtins.values():
        gtin_counts[gtin] = gtin_counts.get(gtin, 0) + 1
    shared_gtins = {gtin for gtin, count in gtin_counts.items() if count >= 2}

    affected_groups: set[Any] = set()
    for sku in skus:
        existing_for_sku = memberships_by_sku.get(sku.id, [])
        if not sku.active:
            for membership in existing_for_sku:
                if membership.source in AUTO_SOURCES and membership.active:
                    membership.active = False
                    affected_groups.add(membership.group_id)
                    builder.summary.memberships_updated += 1
            continue
        if any(
            membership.active and membership.source in ("curated", "manual")
            for membership in existing_for_sku
        ):
            continue
        if (sku.attributes or {}).get("grouping_override") == EXCLUDE_OVERRIDE:
            for membership in existing_for_sku:
                if membership.source in AUTO_SOURCES and membership.active:
                    membership.active = False
                    affected_groups.add(membership.group_id)
                    builder.summary.memberships_updated += 1
            continue
        spec = semantic_spec(
            name=sku.name,
            brand=sku.brand,
            category_path=sku.category_path,
            pack_quantity=sku.pack_quantity,
            pack_unit=sku.pack_unit,
            size_text=sku.size_text,
        )
        if spec is None:
            for membership in existing_for_sku:
                if membership.source in AUTO_SOURCES and membership.active:
                    membership.active = False
                    affected_groups.add(membership.group_id)
                    builder.summary.memberships_updated += 1
            continue
        normalized_gtin = normalized_active_gtins.get(sku.id)
        if normalized_gtin and normalized_gtin in shared_gtins:
            group = builder.resolve_gtin(sku, spec, normalized_gtin)
            membership_source = "gtin"
            confidence = GTIN_CONFIDENCE
        else:
            group = builder.resolve(spec, source="auto")
            membership_source = "auto"
            confidence = spec.confidence
        if group is None:
            for membership in existing_for_sku:
                if membership.source in AUTO_SOURCES and membership.active:
                    membership.active = False
                    affected_groups.add(membership.group_id)
                    builder.summary.memberships_updated += 1
            continue
        for membership in existing_for_sku:
            if (
                membership.source in AUTO_SOURCES
                and membership.active
                and membership.group_id != group.id
            ):
                membership.active = False
                affected_groups.add(membership.group_id)
                builder.summary.memberships_updated += 1
        builder.upsert_membership(
            group,
            sku,
            base_quantity=spec.base_quantity,
            base_unit=spec.base_unit,
            confidence=confidence,
            source=membership_source,
            notes=None,
            attributes=spec.variant,
            existing=next(
                (
                    membership
                    for membership in existing_for_sku
                    if membership.group_id == group.id
                    and membership.source in AUTO_SOURCES
                ),
                None,
            ),
            lookup_existing=False,
        )
        affected_groups.add(group.id)

    session.flush()
    for group_id in affected_groups:
        group = session.get(ProductGroup, group_id)
        if group is None:
            continue
        count = session.scalar(
            select(func.count())
            .select_from(ProductGroupMembership)
            .where(
                ProductGroupMembership.group_id == group_id,
                ProductGroupMembership.active.is_(True),
                ProductGroupMembership.base_quantity.is_not(None),
            )
        ) or 0
        wanted = count > 0
        if group.active != wanted:
            group.active = wanted
            builder.summary.groups_updated += 1
    _refresh_group_scope_counts(session, affected_groups)
    session.flush()
    return builder.summary


def _refresh_group_scope_counts(
    session: Session, group_ids: Iterable[Any] | None = None
) -> None:
    """Maintain the cached member/comparable counts used by the catalogue."""
    ids = None if group_ids is None else {gid for gid in group_ids if gid is not None}
    if ids is not None and not ids:
        return
    member_stmt = (
        select(ProductGroupMembership.group_id, func.count())
        .where(
            ProductGroupMembership.active.is_(True),
            ProductGroupMembership.base_quantity.is_not(None),
        )
    )
    if ids is not None:
        member_stmt = member_stmt.where(ProductGroupMembership.group_id.in_(ids))
    member_counts = dict(
        session.execute(member_stmt.group_by(ProductGroupMembership.group_id)).all()
    )
    comparable_stmt = (
        select(ProductGroupMembership.group_id, func.count())
        .join(ProductGroup, ProductGroupMembership.group_id == ProductGroup.id)
        .join(RetailerSku, ProductGroupMembership.retailer_sku_id == RetailerSku.id)
        .join(Retailer, RetailerSku.retailer_id == Retailer.id)
        .join(CurrentPrice, CurrentPrice.retailer_sku_id == RetailerSku.id)
        .join(Location, Location.id == CurrentPrice.location_id)
        .where(
            ProductGroupMembership.active.is_(True),
            ProductGroupMembership.base_quantity.is_not(None),
            ProductGroupMembership.confidence >= COMPARABLE_CONFIDENCE,
            ProductGroupMembership.base_unit == ProductGroup.default_unit,
            ProductGroup.active.is_(True),
            RetailerSku.active.is_(True),
            Retailer.active.is_(True),
            Location.is_default.is_(True),
        )
    )
    if ids is not None:
        comparable_stmt = comparable_stmt.where(
            ProductGroupMembership.group_id.in_(ids)
        )
    comparable_counts = dict(
        session.execute(
            comparable_stmt.group_by(ProductGroupMembership.group_id)
        ).all()
    )
    group_stmt = select(ProductGroup).where(ProductGroup.active.is_(True))
    if ids is not None:
        group_stmt = group_stmt.where(ProductGroup.id.in_(ids))
    for group in session.scalars(group_stmt).all():
        members = int(member_counts.get(group.id, 0))
        comparable = int(comparable_counts.get(group.id, 0))
        if group.member_count != members:
            group.member_count = members
        if group.comparable_offer_count != comparable:
            group.comparable_offer_count = comparable


def rebuild_groups(
    session: Session, *, sku_ids: Iterable[Any] | None = None
) -> GroupRebuildSummary:
    """Sync curated groups and auto groups.

    With ``sku_ids`` only those products are regrouped (fast path used after a
    single page/product ingestion). Without it a full reconciliation runs.
    """
    if sku_ids is not None:
        return _rebuild_groups_incremental(session, sku_ids)
    builder = _GroupBuilder(session)

    # 1) Curated groups and memberships are seeded state (`cheapchop seed load`);
    # rebuilds preserve them unchanged and lock their SKUs out of auto groups.
    all_memberships = list(session.scalars(select(ProductGroupMembership)).all())
    memberships_by_sku: dict[Any, list[ProductGroupMembership]] = {}
    for membership in all_memberships:
        memberships_by_sku.setdefault(membership.retailer_sku_id, []).append(membership)

    locked_skus = {
        membership.retailer_sku_id
        for membership in all_memberships
        if membership.active and membership.source in ("curated", "manual")
    }

    active_skus = session.scalars(
        select(RetailerSku)
        .where(RetailerSku.active.is_(True))
        .order_by(RetailerSku.retailer_id, RetailerSku.external_sku)
    ).all()
    normalized_gtin_by_sku = {
        sku.id: normalize_gtin(sku.gtin)
        for sku in active_skus
        if normalize_gtin(sku.gtin)
    }
    gtin_counts: dict[str, int] = {}
    for gtin in normalized_gtin_by_sku.values():
        gtin_counts[gtin] = gtin_counts.get(gtin, 0) + 1
    shared_gtins = {gtin for gtin, count in gtin_counts.items() if count >= 2}
    for sku in active_skus:
        existing_for_sku = memberships_by_sku.get(sku.id, [])
        if sku.id in locked_skus:
            continue
        if (sku.attributes or {}).get("grouping_override") == EXCLUDE_OVERRIDE:
            for membership in existing_for_sku:
                if membership.source in AUTO_SOURCES and membership.active:
                    membership.active = False
                    builder.summary.memberships_updated += 1
            continue
        spec = semantic_spec(
            name=sku.name,
            brand=sku.brand,
            category_path=sku.category_path,
            pack_quantity=sku.pack_quantity,
            pack_unit=sku.pack_unit,
            size_text=sku.size_text,
        )
        if spec is None:
            for membership in existing_for_sku:
                if membership.source in AUTO_SOURCES and membership.active:
                    membership.active = False
                    builder.summary.memberships_updated += 1
            continue
        normalized_gtin = normalized_gtin_by_sku.get(sku.id)
        if normalized_gtin and normalized_gtin in shared_gtins:
            group = builder.resolve_gtin(sku, spec, normalized_gtin)
            membership_source = "gtin"
            confidence = GTIN_CONFIDENCE
        else:
            group = builder.resolve(spec, source="auto")
            membership_source = "auto"
            confidence = spec.confidence
        if group is None:
            for membership in existing_for_sku:
                if membership.source in AUTO_SOURCES and membership.active:
                    membership.active = False
                    builder.summary.memberships_updated += 1
            continue
        for membership in existing_for_sku:
            if (
                membership.source in AUTO_SOURCES
                and membership.active
                and membership.group_id != group.id
            ):
                membership.active = False
                builder.summary.memberships_updated += 1
        builder.upsert_membership(
            group,
            sku,
            base_quantity=spec.base_quantity,
            base_unit=spec.base_unit,
            confidence=confidence,
            source=membership_source,
            notes=None,
            attributes=spec.variant,
            existing=next(
                (
                    membership
                    for membership in existing_for_sku
                    if membership.group_id == group.id
                    and membership.source in AUTO_SOURCES
                ),
                None,
            ),
            lookup_existing=False,
        )

    session.flush()

    # 3) A group is visible only while it has at least one active, measurable membership.
    active_counts = dict(
        session.execute(
            select(ProductGroupMembership.group_id, func.count(ProductGroupMembership.id))
            .where(
                ProductGroupMembership.active.is_(True),
                ProductGroupMembership.base_quantity.is_not(None),
            )
            .group_by(ProductGroupMembership.group_id)
        ).all()
    )
    for group in builder.groups:
        wanted = active_counts.get(group.id, 0) > 0
        if group.active != wanted:
            group.active = wanted
            builder.summary.groups_updated += 1
    session.flush()
    _refresh_group_scope_counts(session)
    session.flush()
    prune_inactive_auto_groups(session)
    return builder.summary


def prune_inactive_auto_groups(session: Session) -> dict[str, int]:
    """Remove orphaned auto groups left behind as products move between families.

    Full rebuilds can turn thousands of one-off auto groups inactive. They are
    never listed or searchable, but keeping them (and their inactive
    memberships) bloats the group tables and slows every catalogue scan.
    Curated groups, merged tombstones, and groups with active or manual/curated
    memberships are retained.
    """
    prune_condition = (
        ProductGroup.active.is_(False),
        ProductGroup.source == "auto",
        ProductGroup.attributes["merged_into"].astext.is_(None),
        ~select(ProductGroupMembership.id)
        .where(
            ProductGroupMembership.group_id == ProductGroup.id,
            or_(
                ProductGroupMembership.active.is_(True),
                ProductGroupMembership.source.in_(("manual", "curated")),
            ),
        )
        .exists(),
    )
    inactive_ids = select(ProductGroup.id).where(*prune_condition)
    membership_result = session.execute(
        delete(ProductGroupMembership).where(
            ProductGroupMembership.group_id.in_(inactive_ids),
            ProductGroupMembership.active.is_(False),
        )
    )
    group_result = session.execute(delete(ProductGroup).where(*prune_condition))
    session.flush()
    return {
        "groups_removed": int(group_result.rowcount or 0),
        "memberships_removed": int(membership_result.rowcount or 0),
    }


def _sku_by_public_id(session: Session, public_id: str) -> RetailerSku:
    if "_" not in public_id:
        raise ValueError(f"invalid product public id: {public_id}")
    retailer_id, external_sku = public_id.split("_", 1)
    sku = session.scalars(
        select(RetailerSku).where(
            RetailerSku.retailer_id == retailer_id,
            RetailerSku.external_sku == external_sku,
        )
    ).first()
    if sku is None:
        raise ValueError(f"product not found: {public_id}")
    return sku


def _refresh_group_active(session: Session, group: ProductGroup) -> None:
    count = session.scalar(
        select(func.count())
        .select_from(ProductGroupMembership)
        .where(
            ProductGroupMembership.group_id == group.id,
            ProductGroupMembership.active.is_(True),
            ProductGroupMembership.base_quantity.is_not(None),
        )
    ) or 0
    group.active = count > 0


def assign_sku_to_group(
    session: Session,
    *,
    public_id: str,
    group_slug: str,
    confidence: Decimal = Decimal("1.0000"),
    notes: str | None = None,
) -> tuple[RetailerSku, ProductGroup]:
    sku = _sku_by_public_id(session, public_id)
    group = session.scalars(
        select(ProductGroup).where(ProductGroup.slug == group_slug)
    ).first()
    if group is None:
        raise ValueError(f"group not found: {group_slug}")
    spec = semantic_spec(
        name=sku.name,
        brand=sku.brand,
        category_path=sku.category_path,
        pack_quantity=sku.pack_quantity,
        pack_unit=sku.pack_unit,
        size_text=sku.size_text,
    )
    if spec is None:
        raise ValueError(f"product has no measurable pack size: {public_id}")
    if spec.default_unit != group.default_unit:
        raise ValueError(
            f"unit mismatch: {public_id} is {spec.default_unit}, group is {group.default_unit}"
        )
    memberships = session.scalars(
        select(ProductGroupMembership).where(
            ProductGroupMembership.retailer_sku_id == sku.id
        )
    ).all()
    target: ProductGroupMembership | None = None
    affected_groups = {group.id}
    for membership in memberships:
        if membership.group_id == group.id:
            target = membership
            continue
        if membership.active:
            membership.active = False
            affected_groups.add(membership.group_id)
    if target is None:
        target = ProductGroupMembership(
            group_id=group.id,
            retailer_sku_id=sku.id,
            base_quantity=spec.base_quantity,
            base_unit=spec.base_unit,
            confidence=confidence,
            source="manual",
            is_primary=True,
            active=True,
            notes=notes,
            attributes=spec.variant,
        )
        session.add(target)
    else:
        target.base_quantity = spec.base_quantity
        target.base_unit = spec.base_unit
        target.confidence = confidence
        target.source = "manual"
        target.is_primary = True
        target.active = True
        target.notes = notes
        target.attributes = spec.variant
    attrs = dict(sku.attributes or {})
    attrs.pop("grouping_override", None)
    sku.attributes = attrs
    group.active = True
    session.flush()
    _refresh_group_scope_counts(session, affected_groups)
    session.flush()
    return sku, group


def unassign_sku_grouping(session: Session, *, public_id: str) -> RetailerSku:
    sku = _sku_by_public_id(session, public_id)
    memberships = session.scalars(
        select(ProductGroupMembership).where(
            ProductGroupMembership.retailer_sku_id == sku.id,
            ProductGroupMembership.active.is_(True),
            ProductGroupMembership.source.in_(AUTO_SOURCES + ("manual",)),
        )
    ).all()
    affected = {membership.group_id for membership in memberships}
    for membership in memberships:
        membership.active = False
    attrs = dict(sku.attributes or {})
    attrs["grouping_override"] = EXCLUDE_OVERRIDE
    sku.attributes = attrs
    session.flush()
    for group in session.scalars(
        select(ProductGroup).where(ProductGroup.id.in_(affected))
    ).all():
        _refresh_group_active(session, group)
    _refresh_group_scope_counts(session, affected)
    session.flush()
    return sku


def merge_groups(
    session: Session, *, source_slug: str, target_slug: str
) -> dict[str, int]:
    if source_slug == target_slug:
        raise ValueError("source and target groups must differ")
    source = session.scalars(
        select(ProductGroup).where(ProductGroup.slug == source_slug)
    ).first()
    target = session.scalars(
        select(ProductGroup).where(ProductGroup.slug == target_slug)
    ).first()
    if source is None:
        raise ValueError(f"group not found: {source_slug}")
    if target is None:
        raise ValueError(f"group not found: {target_slug}")
    if source.default_unit != target.default_unit:
        raise ValueError(
            f"unit mismatch: {source.slug} is {source.default_unit}, "
            f"{target.slug} is {target.default_unit}"
        )
    moved = 0
    collapsed = 0
    source_memberships = session.scalars(
        select(ProductGroupMembership).where(
            ProductGroupMembership.group_id == source.id,
            ProductGroupMembership.active.is_(True),
        )
    ).all()
    target_by_sku = {
        m.retailer_sku_id: m
        for m in session.scalars(
            select(ProductGroupMembership).where(
                ProductGroupMembership.group_id == target.id
            )
        ).all()
    }
    for membership in source_memberships:
        existing = target_by_sku.get(membership.retailer_sku_id)
        if existing is not None:
            existing.active = True
            if membership.confidence > existing.confidence:
                existing.confidence = membership.confidence
            membership.active = False
            collapsed += 1
        else:
            membership.group_id = target.id
            target_by_sku[membership.retailer_sku_id] = membership
            moved += 1
    attrs = dict(source.attributes or {})
    attrs["merged_into"] = target.slug
    source.attributes = attrs
    source.active = False
    _refresh_group_active(session, target)
    session.flush()
    _refresh_group_scope_counts(session, (target.id, source.id))
    session.flush()
    return {"moved": moved, "collapsed": collapsed}


def audit_groups(session: Session) -> dict[str, Any]:
    _refresh_group_scope_counts(session)
    session.flush()
    groups = session.scalars(
        select(ProductGroup).where(ProductGroup.active.is_(True))
    ).all()
    active_memberships = session.scalars(
        select(ProductGroupMembership).where(
            ProductGroupMembership.active.is_(True),
            ProductGroupMembership.base_quantity.is_not(None),
        )
    ).all()
    members_by_group: dict[Any, list[ProductGroupMembership]] = {}
    for membership in active_memberships:
        members_by_group.setdefault(membership.group_id, []).append(membership)
    comparable_group_ids = set(
        session.scalars(
            select(ProductGroupMembership.group_id)
            .distinct()
            .join(ProductGroup, ProductGroupMembership.group_id == ProductGroup.id)
            .join(RetailerSku, ProductGroupMembership.retailer_sku_id == RetailerSku.id)
            .join(Retailer, RetailerSku.retailer_id == Retailer.id)
            .join(CurrentPrice, CurrentPrice.retailer_sku_id == RetailerSku.id)
            .join(Location, Location.id == CurrentPrice.location_id)
            .where(
                ProductGroupMembership.active.is_(True),
                ProductGroupMembership.base_quantity.is_not(None),
                ProductGroupMembership.confidence >= COMPARABLE_CONFIDENCE,
                ProductGroupMembership.base_unit == ProductGroup.default_unit,
                RetailerSku.active.is_(True),
                Retailer.active.is_(True),
                Location.is_default.is_(True),
            )
        ).all()
    )
    listed = 0
    singleton_auto = 0
    comparable_groups = 0
    similar_only_groups = 0
    gtin_groups = 0
    for group in groups:
        members = members_by_group.get(group.id, [])
        has_comparable = group.id in comparable_group_ids
        is_listed = group.source == "curated" or (
            len(members) >= 2 and has_comparable
        )
        if is_listed:
            listed += 1
        if group.source != "curated" and len(members) < 2:
            singleton_auto += 1
        if is_listed and has_comparable:
            comparable_groups += 1
        elif members and not has_comparable:
            similar_only_groups += 1
        if (group.attributes or {}).get("gtin"):
            gtin_groups += 1
    active_products = session.scalar(
        select(func.count()).select_from(RetailerSku).where(RetailerSku.active.is_(True))
    ) or 0
    grouped_products = session.scalar(
        select(func.count(func.distinct(ProductGroupMembership.retailer_sku_id)))
        .select_from(ProductGroupMembership)
        .join(RetailerSku, RetailerSku.id == ProductGroupMembership.retailer_sku_id)
        .where(
            RetailerSku.active.is_(True),
            ProductGroupMembership.active.is_(True),
        )
    ) or 0
    excluded = session.scalar(
        select(func.count())
        .select_from(RetailerSku)
        .where(
            RetailerSku.active.is_(True),
            RetailerSku.attributes["grouping_override"].astext == EXCLUDE_OVERRIDE,
        )
    ) or 0
    manual_memberships = sum(
        1 for m in active_memberships if m.source == "manual"
    )
    curated_memberships = sum(
        1 for m in active_memberships if m.source == "curated"
    )
    low_confidence_memberships = sum(
        1 for m in active_memberships if m.confidence < COMPARABLE_CONFIDENCE
    )
    comparable_memberships = sum(
        1 for m in active_memberships if m.confidence >= COMPARABLE_CONFIDENCE
    )
    largest_groups = [
        {
            "slug": group.slug,
            "name": group.name,
            "category": group.category,
            "members": len(members_by_group.get(group.id, [])),
        }
        for group in sorted(
            groups,
            key=lambda g: (-len(members_by_group.get(g.id, [])), g.slug),
        )[:10]
        if members_by_group.get(group.id)
    ]
    ungrouped_rows = session.execute(
        select(RetailerSku.retailer_id, func.count())
        .where(
            RetailerSku.active.is_(True),
            ~select(ProductGroupMembership.id)
            .where(
                ProductGroupMembership.retailer_sku_id == RetailerSku.id,
                ProductGroupMembership.active.is_(True),
            )
            .exists(),
        )
        .group_by(RetailerSku.retailer_id)
        .order_by(RetailerSku.retailer_id)
    ).all()
    ungrouped_by_retailer = {retailer_id: int(count) for retailer_id, count in ungrouped_rows}
    merged_groups = session.scalar(
        select(func.count())
        .select_from(ProductGroup)
        .where(ProductGroup.attributes["merged_into"].astext.is_not(None))
    ) or 0
    return {
        "active_groups": len(groups),
        "listed_groups": listed,
        "singleton_auto_groups": singleton_auto,
        "comparable_groups": comparable_groups,
        "similar_only_groups": similar_only_groups,
        "gtin_groups": gtin_groups,
        "active_products": int(active_products),
        "grouped_products": int(grouped_products),
        "ungrouped_products": int(active_products) - int(grouped_products),
        "ungrouped_by_retailer": ungrouped_by_retailer,
        "excluded_products": int(excluded),
        "manual_memberships": manual_memberships,
        "curated_groups": sum(1 for g in groups if g.source == "curated"),
        "curated_memberships": curated_memberships,
        "comparable_memberships": comparable_memberships,
        "low_confidence_memberships": low_confidence_memberships,
        "merged_groups": int(merged_groups),
        "largest_groups": largest_groups,
    }


def review_grouping(session: Session, *, limit: int = 50) -> dict[str, Any]:
    """List correction candidates for the operator review loop."""
    low_confidence_rows = session.execute(
        select(
            RetailerSku.retailer_id,
            RetailerSku.external_sku,
            RetailerSku.name,
            ProductGroup.slug,
            ProductGroup.name,
            ProductGroupMembership.confidence,
            ProductGroupMembership.source,
        )
        .join(ProductGroup, ProductGroup.id == ProductGroupMembership.group_id)
        .join(RetailerSku, RetailerSku.id == ProductGroupMembership.retailer_sku_id)
        .where(
            ProductGroupMembership.active.is_(True),
            ProductGroupMembership.base_quantity.is_not(None),
            ProductGroupMembership.confidence < COMPARABLE_CONFIDENCE,
            RetailerSku.active.is_(True),
        )
        .order_by(
            ProductGroupMembership.confidence.asc(),
            RetailerSku.retailer_id,
            RetailerSku.external_sku,
        )
        .limit(limit)
    ).all()
    low_confidence = [
        {
            "public_id": f"{retailer_id}_{external_sku}",
            "name": sku_name,
            "group_slug": group_slug,
            "group_name": group_name,
            "confidence": float(confidence),
            "source": source,
        }
        for (
            retailer_id,
            external_sku,
            sku_name,
            group_slug,
            group_name,
            confidence,
            source,
        ) in low_confidence_rows
    ]

    multi_rows = session.execute(
        select(
            RetailerSku.id,
            RetailerSku.retailer_id,
            RetailerSku.external_sku,
            RetailerSku.name,
            func.count(func.distinct(ProductGroupMembership.group_id)).label("group_count"),
        )
        .join(ProductGroupMembership, ProductGroupMembership.retailer_sku_id == RetailerSku.id)
        .where(
            RetailerSku.active.is_(True),
            ProductGroupMembership.active.is_(True),
            ProductGroupMembership.base_quantity.is_not(None),
        )
        .group_by(
            RetailerSku.id,
            RetailerSku.retailer_id,
            RetailerSku.external_sku,
            RetailerSku.name,
        )
        .having(func.count(func.distinct(ProductGroupMembership.group_id)) > 1)
        .order_by(RetailerSku.retailer_id, RetailerSku.external_sku)
        .limit(limit)
    ).all()
    multi_ids = [row[0] for row in multi_rows]
    groups_by_sku: dict[Any, list[str]] = {}
    if multi_ids:
        for sku_id, slug in session.execute(
            select(ProductGroupMembership.retailer_sku_id, ProductGroup.slug)
            .join(ProductGroup, ProductGroup.id == ProductGroupMembership.group_id)
            .where(
                ProductGroupMembership.retailer_sku_id.in_(multi_ids),
                ProductGroupMembership.active.is_(True),
            )
            .order_by(ProductGroup.slug)
        ).all():
            groups_by_sku.setdefault(sku_id, []).append(slug)
    multiple_groups = [
        {
            "public_id": f"{retailer_id}_{external_sku}",
            "name": name,
            "groups": groups_by_sku.get(sku_id, []),
            "group_count": int(group_count),
        }
        for sku_id, retailer_id, external_sku, name, group_count in multi_rows
    ]

    ungrouped_filter = (
        RetailerSku.active.is_(True),
        ~select(ProductGroupMembership.id)
        .where(
            ProductGroupMembership.retailer_sku_id == RetailerSku.id,
            ProductGroupMembership.active.is_(True),
        )
        .exists(),
    )
    ungrouped_count = session.scalar(
        select(func.count()).select_from(RetailerSku).where(*ungrouped_filter)
    ) or 0
    ungrouped_sample = [
        {
            "public_id": f"{sku.retailer_id}_{sku.external_sku}",
            "name": sku.name,
            "retailer_id": sku.retailer_id,
        }
        for sku in session.scalars(
            select(RetailerSku)
            .where(*ungrouped_filter)
            .order_by(RetailerSku.retailer_id, RetailerSku.external_sku)
            .limit(min(limit, 20))
        ).all()
    ]
    return {
        "low_confidence": low_confidence,
        "multiple_groups": multiple_groups,
        "ungrouped_count": int(ungrouped_count),
        "ungrouped_sample": ungrouped_sample,
    }
