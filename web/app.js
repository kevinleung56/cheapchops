"use strict";

(() => {
  // ── Configuration and constants ─────────────────────────────────────────
  const CONFIG = Object.assign({ apiBase: "" }, window.CHEAPCHOP_CONFIG || {});
  const API_BASE = String(CONFIG.apiBase || "").replace(/\/+$/, "");
  const LIST_KEY = "cheapchop.list.v2";
  const LEGACY_LIST_KEY = "cheapchop.list.v1";
  const WATCH_KEY = "cheapchop.watch.v1";

  const CATEGORY_LABELS = {
    produce: "Produce",
    protein: "Protein",
    dairy: "Dairy",
    bakery: "Bakery",
    pantry: "Pantry",
    other: "Other"
  };
  const CATEGORY_ORDER = ["produce", "protein", "dairy", "bakery", "pantry"];
  const PRODUCT_RESULTS_INITIAL = 4;

  const EMOJI = {
    mangoes: "🥭",
    strawberries: "🍓",
    cucumbers: "🥒",
    "truss-tomatoes": "🍅",
    "baby-cos-lettuce": "🥬",
    "brown-onions": "🧅",
    "carisma-potatoes": "🥔",
    "kent-pumpkin": "🎃",
    eggplant: "🍆",
    "yellow-nectarines": "🍑",
    "hass-avocado": "🥑",
    "sweet-corn": "🌽",
    zucchini: "🥒",
    "chicken-thigh": "🍗",
    eggs: "🥚",
    "greek-yoghurt": "🥣",
    mozzarella: "🧀",
    sourdough: "🍞",
    "olive-oil": "🫒",
    "jasmine-rice": "🍚",
    "diced-tomatoes": "🥫",
    "black-beans": "🫘",
    "mini-tortillas": "🌮",
    "pasta-spirals": "🍝"
  };

  const RETAILER_NAMES = {
    coles: "Coles",
    aldi: "ALDI",
    woolworths: "Woolworths",
    iga: "IGA"
  };
  const RETAILER_COLORS = {
    coles: "#d54335",
    aldi: "#1d4ed8",
    woolworths: "#16824b",
    iga: "#9b3b4c"
  };
  const FALLBACK_STORE_COLOR = "#5b625e";

  const ICON_PATHS = {
    search: '<circle cx="11" cy="11" r="6.5"/><path d="m16 16 4 4"/>',
    close: '<path d="m6 6 12 12M18 6 6 18"/>',
    plus: '<path d="M12 5v14M5 12h14"/>',
    check: '<path d="m5 12.5 4.2 4.2L19 7"/>',
    lock: '<rect x="5" y="10" width="14" height="10" rx="2"/><path d="M8 10V7a4 4 0 0 1 8 0v3"/>',
    refresh: '<path d="M20 11a8 8 0 1 0-2.3 6.7"/><path d="M20 5v6h-6"/>',
    external: '<path d="M14 5h5v5M19 5l-8 8"/><path d="M11 7H7a2 2 0 0 0-2 2v8a2 2 0 0 0 2 2h8a2 2 0 0 0 2-2v-4"/>',
    basket: '<path d="M6 8h12l-1 12H7L6 8Z"/><path d="M9 8V6a3 3 0 0 1 6 0v2"/>',
    info: '<circle cx="12" cy="12" r="9"/><path d="M12 11v5m0-8h.01"/>',
    download: '<path d="M12 3v12m0 0 4-4m-4 4-4-4M5 19h14"/>',
    arrow: '<path d="M5 12h14m-5-5 5 5-5 5"/>',
    alert: '<path d="M12 4 3.5 19h17L12 4Z"/><path d="M12 10v4m0 2.5h.01"/>'
  };

  const icon = (name) => `<svg class="icon" viewBox="0 0 24 24" aria-hidden="true">${ICON_PATHS[name] || ""}</svg>`;

  // ── Small helpers ───────────────────────────────────────────────────────
  const escapeMap = { "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" };
  const esc = (value) => String(value ?? "").replace(/[&<>"']/g, (ch) => escapeMap[ch]);
  const $ = (selector, root = document) => root.querySelector(selector);
  const $$ = (selector, root = document) => Array.from(root.querySelectorAll(selector));

  function titleCase(value) {
    return String(value ?? "")
      .split(/[\s_-]+/)
      .filter(Boolean)
      .map((part) => part.charAt(0).toUpperCase() + part.slice(1))
      .join(" ");
  }

  function categoryLabel(category) {
    return CATEGORY_LABELS[category] || titleCase(category || "other");
  }

  function categoryRank(category) {
    const normalized = String(category || "").trim().toLowerCase();
    if (normalized === "other") return CATEGORY_ORDER.length + 2;
    if (!normalized || normalized === "unknown") return CATEGORY_ORDER.length + 1;
    const index = CATEGORY_ORDER.indexOf(normalized);
    return index === -1 ? CATEGORY_ORDER.length : index;
  }

  function retailerName(id, fallback = "") {
    return RETAILER_NAMES[id] || fallback || titleCase(id || "retailer");
  }

  function retailerColor(id) {
    return RETAILER_COLORS[id] || FALLBACK_STORE_COLOR;
  }

  function money(cents) {
    const value = Number(cents);
    if (!Number.isFinite(value)) return "—";
    return `$${(value / 100).toFixed(2)}`;
  }

  function plural(count, one, many = `${one}s`) {
    return `${count} ${count === 1 ? one : many}`;
  }

  function nullableCents(value) {
    if (value == null || value === "") return null;
    const amount = Number(value);
    return Number.isFinite(amount) && amount >= 0 ? Math.round(amount) : null;
  }

  function specialVariantCount(item) {
    const raw = Number(item?.variant_count);
    return Number.isFinite(raw) && raw > 1 ? Math.floor(raw) : 1;
  }

  // ── 30-day price intelligence helpers ───────────────────────────────────
  function normalizePriceStats(raw) {
    if (!raw || typeof raw !== "object") return null;
    const low = nullableCents(raw.low_cents);
    const high = nullableCents(raw.high_cents);
    const typical = nullableCents(raw.typical_cents);
    const average = nullableCents(raw.average_cents);
    const days = Number(raw.days);
    const sampleDays = raw.sample_days == null ? null : Number(raw.sample_days);
    if (low == null && typical == null) return null;
    if (sampleDays != null && Number.isFinite(sampleDays) && sampleDays <= 0) return null;
    return {
      days: Number.isFinite(days) && days > 0 ? Math.round(days) : 30,
      basis: raw.basis || "",
      base_unit: raw.base_unit || "",
      low_cents: low,
      high_cents: high,
      average_cents: average,
      typical_cents: typical,
      sample_days: sampleDays != null && Number.isFinite(sampleDays) ? sampleDays : null,
      is_lowest_now: Boolean(raw.is_lowest_now)
    };
  }

  function stats30dSummaryText(stats, suffix = "") {
    if (!stats) return "";
    const parts = [];
    if (stats.low_cents != null) parts.push(`${stats.days}-day low ${money(stats.low_cents)}${suffix}`);
    if (stats.typical_cents != null) parts.push(`typical ${money(stats.typical_cents)}${suffix}`);
    return parts.join(" · ");
  }

  function offerStats30dBadge(offer) {
    const stats = normalizePriceStats(offer?.stats_30d);
    if (!stats) return "";
    const price = Number(offer?.price_cents);
    if (!Number.isFinite(price)) return "";
    if (stats.low_cents != null && price <= stats.low_cents) {
      return '<span class="badge badge--stat-low">30-day low</span>';
    }
    if (stats.typical_cents != null && price <= stats.typical_cents) {
      return '<span class="badge badge--stat-typical">30-day typical</span>';
    }
    return "";
  }

  function stats30dRowMarkup(stats, { basis = "pack_price", currentCents = null, unit = "" } = {}) {
    const normalized = normalizePriceStats(stats);
    if (!normalized) return "";
    const suffix = basis === "unit_price" ? `/${normalized.base_unit || unit || "unit"}` : "";
    const summary = stats30dSummaryText(normalized, suffix);
    if (!summary) return "";
    const lowest =
      normalized.is_lowest_now ||
      (currentCents != null && normalized.low_cents != null && Number(currentCents) <= normalized.low_cents);
    return `<div class="stats-30d" role="note" aria-label="${esc(String(normalized.days))}-day price summary">
      <span class="stats-30d__text">${esc(summary)}</span>
      ${lowest ? `<span class="badge badge--stat-low">Lowest in ${esc(String(normalized.days))} days</span>` : ""}
    </div>`;
  }

  function safeExternalUrl(value) {
    if (!value) return null;
    try {
      const url = new URL(value);
      return url.protocol === "https:" || url.protocol === "http:" ? url.href : null;
    } catch {
      return null;
    }
  }

  function imageFrameMarkup(url, { className = "", imgClass = "", fallback = "🛒" } = {}) {
    const src = safeExternalUrl(url);
    const classes = [className, src ? "image-frame" : ""].filter(Boolean).join(" ");
    const img = src
      ? `<img${imgClass ? ` class="${esc(imgClass)}"` : ""} src="${esc(src)}" alt="" loading="lazy" decoding="async" referrerpolicy="no-referrer" onerror="this.closest('.image-frame')?.classList.add('is-fallback');this.remove();">`
      : "";
    return `<span class="${classes}" aria-hidden="true">${img}<span class="image-fallback">${esc(fallback)}</span></span>`;
  }

  function dateLabel(value) {
    if (!value) return "";
    const parsed = new Date(`${value}T12:00:00+11:00`);
    if (Number.isNaN(parsed.getTime())) return String(value);
    try {
      return new Intl.DateTimeFormat("en-AU", {
        timeZone: "Australia/Sydney",
        weekday: "short",
        day: "numeric",
        month: "short"
      }).format(parsed);
    } catch {
      return String(value);
    }
  }

  function absoluteTime(iso) {
    const date = new Date(iso);
    if (Number.isNaN(date.getTime())) return "Unknown time";
    try {
      return new Intl.DateTimeFormat("en-AU", {
        timeZone: "Australia/Sydney",
        day: "numeric",
        month: "short",
        year: "numeric",
        hour: "numeric",
        minute: "2-digit"
      }).format(date);
    } catch {
      return date.toLocaleString();
    }
  }

  function timeAgo(iso, now = Date.now()) {
    const timestamp = Date.parse(iso);
    if (!Number.isFinite(timestamp)) return "unknown";
    const diff = now - timestamp;
    if (diff < 0) {
      const minutes = Math.ceil(-diff / 60000);
      if (minutes < 60) return `in ${minutes} min`;
      const hours = Math.ceil(minutes / 60);
      if (hours < 24) return `in ${hours} h`;
      return `on ${absoluteTime(iso)}`;
    }
    if (diff < 45000) return "just now";
    const minutes = Math.floor(diff / 60000);
    if (minutes < 60) return `${minutes} min ago`;
    const hours = Math.floor(minutes / 60);
    if (hours < 24) return `${hours} h ago`;
    const days = Math.floor(hours / 24);
    if (days < 14) return `${days} d ago`;
    return absoluteTime(iso);
  }

  function timeAgoEl(iso) {
    if (!iso) return "never";
    return `<time datetime="${esc(iso)}" data-time-ago="${esc(iso)}" title="${esc(absoluteTime(iso))}">${esc(timeAgo(iso))}</time>`;
  }

  function refreshTimeLabels() {
    $$("[data-time-ago]").forEach((node) => {
      node.textContent = timeAgo(node.getAttribute("data-time-ago"));
    });
  }

  // ── Pack size formatting ──────────────────────────────────────────────
  const GENERIC_SIZE_VALUES = new Set([
    "",
    "each",
    "ea",
    "1 each",
    "1 ea",
    "per each",
    "per ea",
    "unit",
    "1 unit"
  ]);

  function isGenericSizeText(value) {
    const normalized = String(value ?? "")
      .trim()
      .toLowerCase()
      .replace(/\./g, "")
      .replace(/\s+/g, " ");
    return GENERIC_SIZE_VALUES.has(normalized);
  }

  function formatSizeQuantity(value) {
    const quantity = Number(value);
    if (!Number.isFinite(quantity) || quantity <= 0) return "";
    return String(Math.round(quantity * 1000) / 1000);
  }

  function canonicalSizeUnit(unit) {
    const normalized = String(unit ?? "")
      .trim()
      .toLowerCase()
      .replace(/\./g, "")
      .replace(/\s+/g, "");
    switch (normalized) {
      case "g":
      case "gm":
      case "gms":
      case "gram":
      case "grams":
        return "g";
      case "kg":
      case "kgs":
      case "kilogram":
      case "kilograms":
        return "kg";
      case "ml":
      case "millilitre":
      case "millilitres":
      case "milliliter":
      case "milliliters":
        return "mL";
      case "l":
      case "litre":
      case "litres":
      case "liter":
      case "liters":
        return "L";
      case "each":
      case "ea":
      case "unit":
      case "units":
        return "each";
      case "pack":
      case "packs":
      case "pk":
        return "pack";
      default:
        return String(unit ?? "").trim();
    }
  }

  function formatPackQuantity(packQuantity, packUnit) {
    const unit = canonicalSizeUnit(packUnit);
    if (!unit) return "";
    const quantity = Number(packQuantity);
    const display = formatSizeQuantity(quantity);
    if (!display) return "";
    if (unit === "each") {
      if (quantity === 1) return "";
      if (Number.isInteger(quantity)) return `${display} pack`;
      return `${display} each`;
    }
    if (unit === "pack") {
      return quantity === 1 ? "1 pack" : `${display} pack`;
    }
    if (unit === "g" && quantity >= 1000) {
      return `${formatSizeQuantity(quantity / 1000)} kg`;
    }
    if (unit === "mL" && quantity >= 1000) {
      return `${formatSizeQuantity(quantity / 1000)} L`;
    }
    return `${display} ${unit}`;
  }

  function compactSizeText(value) {
    return String(value ?? "")
      .toLowerCase()
      .replace(/×/g, "x")
      .replace(/[^a-z0-9.]+/g, "");
  }

  function nameIncludesSize(name, sizeLabel) {
    const compactName = compactSizeText(name);
    const compactSize = compactSizeText(sizeLabel);
    return compactSize.length >= 2 && compactName.endsWith(compactSize);
  }

  function formatPackSize(item, name = "") {
    if (!item) return "";
    const rawSize = String(item.size_text ?? "").trim();
    const readableSize = rawSize && !isGenericSizeText(rawSize) ? rawSize : "";
    const label = readableSize || formatPackQuantity(item.pack_quantity, item.pack_unit);
    if (!label) return "";
    return nameIncludesSize(name, label) ? "" : label;
  }

  // ── Unit-family variants ────────────────────────────────────────────────
  function unitVariants(item) {
    const raw = Array.isArray(item?.unit_variants) ? item.unit_variants : [];
    return raw.filter(
      (variant) =>
        variant &&
        typeof variant.slug === "string" &&
        variant.slug.trim()
    );
  }

  function unitVariantCount(item) {
    return unitVariants(item).length;
  }

  function unitVariantLabel(variant) {
    const unit = canonicalSizeUnit(variant?.default_unit || "each") || "each";
    return `per ${unit}`;
  }

  function unitVariantSelectorMarkup(item, activeSlug) {
    const variants = unitVariants(item);
    if (variants.length < 2) return "";
    return `<div class="unit-variants">
      <span class="rail-label">Pack unit</span>
      <div class="unit-variant-list" role="group" aria-label="Compare pack units">
        ${variants
          .map((variant) => {
            const active = variant.slug === activeSlug;
            const label = unitVariantLabel(variant);
            return `<button type="button" class="unit-variant-chip ${active ? "is-active" : ""}" data-action="select-unit-variant" data-slug="${esc(variant.slug)}" aria-pressed="${active}" title="${esc(variant.name || label)}">${esc(label)}</button>`;
          })
          .join("")}
      </div>
    </div>`;
  }

  // ── Group sheet offer helpers ───────────────────────────────────────────
  const RETAILER_ORDER = ["coles", "aldi", "woolworths", "iga"];
  const FRESHNESS_RANK = { fresh: 0, unavailable: 1, stale: 2, expired: 3 };
  const VARIANT_LABELS = {
    flavor: "Flavour",
    variety: "Variety",
    form: "Form",
    claims: "Attribute",
    style: "Style"
  };
  const VARIANT_FACET_ORDER = ["flavor", "variety", "form", "claims"];
  const OFFER_SORT_LABELS = {
    unit: "Unit price",
    pack: "Pack price",
    store: "Store"
  };
  const OFFER_INITIAL_LIMIT = 12;
  const OFFER_PAGE_STEP = 25;
  const OFFER_TOP_PICKS_MIN = 8;

  function retailerRank(id) {
    const index = RETAILER_ORDER.indexOf(id);
    return index === -1 ? 99 : index;
  }

  function isFreshOffer(offer) {
    return Boolean(offer) && offer.freshness === "fresh" && offer.availability !== "unavailable";
  }

  function isComparableOffer(offer) {
    return isFreshOffer(offer) && offer.is_comparable !== false;
  }

  function compareOffers(a, b) {
    return (
      Number(a.unit_price_cents) - Number(b.unit_price_cents) ||
      Number(a.price_cents) - Number(b.price_cents) ||
      retailerRank(a.retailer_id) - retailerRank(b.retailer_id) ||
      String(a.public_id || "").localeCompare(String(b.public_id || ""))
    );
  }

  function comparePackOffers(a, b) {
    return (
      Number(a.price_cents) - Number(b.price_cents) ||
      Number(a.unit_price_cents) - Number(b.unit_price_cents) ||
      retailerRank(a.retailer_id) - retailerRank(b.retailer_id) ||
      String(a.public_id || "").localeCompare(String(b.public_id || ""))
    );
  }

  function freshnessLabel(freshness) {
    switch (freshness) {
      case "fresh":
        return "Fresh";
      case "stale":
        return "Stale — excluded";
      case "expired":
        return "Expired — excluded";
      case "unavailable":
        return "Unavailable";
      default:
        return titleCase(freshness || "unknown");
    }
  }

  function variantValues(offer, key) {
    const raw = offer?.variant?.[key];
    if (Array.isArray(raw)) {
      return raw.map((value) => String(value).trim()).filter(Boolean);
    }
    if (typeof raw === "string" && raw.trim()) {
      if (key === "flavor" || key === "claims") {
        return raw.split(",").map((value) => value.trim()).filter(Boolean);
      }
      return [raw.trim()];
    }
    return [];
  }

  function offerMatchesQuery(offer, query) {
    const tokens = String(query || "").toLowerCase().split(/\s+/).filter(Boolean);
    if (!tokens.length) return true;
    const haystack = [
      offer?.name,
      offer?.brand,
      offer?.size_text,
      offer?.promotion_label,
      formatPackSize(offer || {}, offer?.name || ""),
      ...VARIANT_FACET_ORDER.flatMap((key) => variantValues(offer, key))
    ]
      .filter(Boolean)
      .join(" ")
      .toLowerCase();
    return tokens.every((token) => haystack.includes(token));
  }

  function offerMatchesVariantFilters(offer, variantFilters = {}) {
    return Object.entries(variantFilters || {}).every(
      ([key, value]) => !value || variantValues(offer, key).includes(value)
    );
  }

  function offerMatchesSheetFilters(offer, filters = {}) {
    const store = filters.store || "all";
    if (store !== "all" && offer?.retailer_id !== store) return false;
    if (!offerMatchesQuery(offer, filters.query || "")) return false;
    return offerMatchesVariantFilters(offer, filters.variantFilters || {});
  }

  function sheetStoreCounts(offers, filters = {}) {
    const counts = new Map();
    for (const offer of offers || []) {
      if (!offerMatchesQuery(offer, filters.query || "")) continue;
      if (!offerMatchesVariantFilters(offer, filters.variantFilters || {})) continue;
      const id = offer?.retailer_id;
      if (id) counts.set(id, (counts.get(id) || 0) + 1);
    }
    return counts;
  }

  function sheetVariantFacets(offers, filters = {}) {
    const store = filters.store || "all";
    const base = (offers || []).filter(
      (offer) =>
        (store === "all" || offer?.retailer_id === store) &&
        offerMatchesQuery(offer, filters.query || "")
    );
    const facets = [];
    for (const key of VARIANT_FACET_ORDER) {
      const counts = new Map();
      for (const offer of base) {
        for (const value of variantValues(offer, key)) {
          counts.set(value, (counts.get(value) || 0) + 1);
        }
      }
      if (counts.size >= 2) {
        facets.push({
          key,
          label: VARIANT_LABELS[key] || titleCase(key),
          values: [...counts.entries()].sort((a, b) => b[1] - a[1] || a[0].localeCompare(b[0]))
        });
      }
    }
    return facets;
  }

  function sortSheetOffers(offers, sortMode = "unit") {
    const sorted = [...(offers || [])];
    const byFreshness = (a, b) =>
      (FRESHNESS_RANK[a?.freshness] ?? 9) - (FRESHNESS_RANK[b?.freshness] ?? 9);
    if (sortMode === "pack") {
      sorted.sort((a, b) => byFreshness(a, b) || comparePackOffers(a, b));
    } else if (sortMode === "store") {
      sorted.sort(
        (a, b) =>
          byFreshness(a, b) ||
          retailerRank(a?.retailer_id) - retailerRank(b?.retailer_id) ||
          compareOffers(a, b)
      );
    } else {
      sorted.sort((a, b) => byFreshness(a, b) || compareOffers(a, b));
    }
    return sorted;
  }

  function sheetTopPicks(offers, filters = {}, sortMode = "unit") {
    const activeVariantFilters = Object.values(filters.variantFilters || {}).filter(Boolean);
    const hasControls =
      Boolean(String(filters.query || "").trim()) ||
      (filters.store || "all") !== "all" ||
      activeVariantFilters.length > 0 ||
      sortMode !== "unit";
    if (hasControls) return { visible: false, best: null, byStore: [], total: 0 };
    const freshComparable = (offers || []).filter(isComparableOffer).sort(compareOffers);
    if (freshComparable.length < OFFER_TOP_PICKS_MIN) {
      return { visible: false, best: null, byStore: [], total: freshComparable.length };
    }
    const best = freshComparable[0] || null;
    const byStoreMap = new Map();
    for (const offer of freshComparable) {
      if (!byStoreMap.has(offer.retailer_id)) byStoreMap.set(offer.retailer_id, offer);
    }
    const byStore = [...byStoreMap.values()].sort(
      (a, b) =>
        retailerRank(a.retailer_id) - retailerRank(b.retailer_id) ||
        String(a.retailer_id || "").localeCompare(String(b.retailer_id || ""))
    );
    return { visible: true, best, byStore, total: freshComparable.length };
  }

  function windowOffers(offers, limit) {
    const list = offers || [];
    const total = list.length;
    const requested = Number(limit);
    const size = Number.isFinite(requested) && requested > 0 ? Math.floor(requested) : OFFER_INITIAL_LIMIT;
    const visible = list.slice(0, size);
    return {
      visible,
      total,
      showing: visible.length,
      hasMore: total > visible.length
    };
  }

  function focusWindowLimit(offers, limit, focusOfferId) {
    const requested = Number(limit);
    const base = Number.isFinite(requested) && requested > 0 ? Math.floor(requested) : OFFER_INITIAL_LIMIT;
    if (!focusOfferId) return base;
    const index = (offers || []).findIndex((offer) => offer?.public_id === focusOfferId);
    return index >= base ? index + 1 : base;
  }

  function shouldAutoOpenSimilar({ hasActiveFilters = false, comparableCount = 0, similarCount = 0, dismissed = false } = {}) {
    return Boolean(hasActiveFilters && Number(comparableCount) === 0 && Number(similarCount) > 0 && !dismissed);
  }

  // ── Specials and recipe helpers ─────────────────────────────────────────
  const SPECIALS_SORT_LABELS = {
    discount: "Biggest discount",
    unit: "Lowest unit price",
    ending: "Ending soon"
  };

  const GROUP_SORT_LABELS = {
    browse: "Browse order",
    name: "Name A–Z",
    unit: "Cheapest unit price",
    offers: "Most offers",
    recent: "Recently checked"
  };

  function buildSpecialsParams({
    q = "",
    sort = "discount",
    retailer = "all",
    category = "all",
    offset = 0,
    limit = 60
  } = {}) {
    const params = new URLSearchParams({
      limit: String(limit),
      offset: String(offset),
      sort: SPECIALS_SORT_LABELS[sort] ? sort : "discount"
    });
    const query = String(q || "").trim();
    if (query) params.set("q", query);
    if (retailer && retailer !== "all") params.set("retailer", retailer);
    if (category && category !== "all") params.set("category", category);
    return params.toString();
  }

  function recipeIngredientSlugs(recipe) {
    const ingredients = Array.isArray(recipe?.ingredients) ? recipe.ingredients : [];
    return [
      ...new Set(
        ingredients
          .map((item) => item?.group_slug)
          .filter((slug) => typeof slug === "string" && slug.trim())
      )
    ];
  }

  function missingRecipeSlugs(recipe, list) {
    const saved = listSlugSet(list);
    return recipeIngredientSlugs(recipe).filter((slug) => !saved.has(slug));
  }

  function encodeSharedList(list) {
    return normalizeListEntries(list)
      .slice()
      .sort((a, b) => a.slug.localeCompare(b.slug))
      .map((entry) => `${entry.slug}:${clampListQuantity(entry.quantity)}`)
      .join(",");
  }

  function parseSharedList(raw) {
    const entries = [];
    const seen = new Set();
    for (const part of String(raw || "").split(",")) {
      const pieces = part.trim().split(":");
      if (!pieces.length) continue;
      const slug = String(pieces[0] || "").trim().toLowerCase();
      if (!/^[a-z0-9][a-z0-9-]{0,159}$/.test(slug) || seen.has(slug)) continue;
      const quantity = clampListQuantity(Number(pieces[1] || 1));
      seen.add(slug);
      entries.push({ slug, quantity });
      if (entries.length >= 100) break;
    }
    return entries;
  }

  function buildListShareUrl() {
    const value = encodeSharedList(state.list);
    if (!value) return `${location.origin}${location.pathname}${location.search}#/list`;
    const query = new URLSearchParams({ items: value }).toString();
    return `${location.origin}${location.pathname}${location.search}#/list?${query}`;
  }

  // ── List quantities and multibuy helpers ───────────────────────────────
  const LIST_QUANTITY_MAX = 99;

  function clampListQuantity(value) {
    const number = Math.floor(Number(value));
    if (!Number.isFinite(number)) return 1;
    return Math.min(LIST_QUANTITY_MAX, Math.max(1, number));
  }

  function normalizeListEntries(raw) {
    if (!Array.isArray(raw)) return [];
    const bySlug = new Map();
    for (const entry of raw) {
      let slug = "";
      let quantity = 1;
      if (typeof entry === "string") {
        slug = entry;
      } else if (entry && typeof entry === "object" && typeof entry.slug === "string") {
        slug = entry.slug;
        quantity = clampListQuantity(entry.quantity);
      }
      slug = slug.trim();
      if (!slug || bySlug.has(slug)) continue;
      bySlug.set(slug, { slug, quantity });
    }
    return [...bySlug.values()];
  }

  function listSlugSet(list) {
    const saved = new Set();
    for (const entry of Array.isArray(list) ? list : []) {
      if (typeof entry === "string" && entry) saved.add(entry);
      else if (entry && typeof entry.slug === "string" && entry.slug) saved.add(entry.slug);
    }
    return saved;
  }

  function listEntry(slug) {
    if (!slug || !Array.isArray(state?.list)) return null;
    return state.list.find((entry) => entry.slug === slug) || null;
  }

  function listQuantity(slug) {
    const entry = listEntry(slug);
    return entry ? clampListQuantity(entry.quantity) : 1;
  }

  function isInList(slug) {
    return Boolean(listEntry(slug));
  }

  function totalListQuantity(list = state.list) {
    return (Array.isArray(list) ? list : []).reduce(
      (sum, entry) => sum + clampListQuantity(entry?.quantity),
      0
    );
  }

  function multibuyLabel(offer) {
    const quantity = Number(offer?.multibuy_quantity);
    const total = Number(offer?.multibuy_total_cents);
    if (!Number.isFinite(quantity) || quantity <= 0 || !Number.isFinite(total) || total <= 0) return "";
    return `${quantity} for ${money(total)}`;
  }

  function offerCostForQuantity(offer, quantity) {
    const qty = clampListQuantity(quantity);
    const price = Number(offer?.price_cents);
    const unitPrice = Number.isFinite(price) && price >= 0 ? Math.round(price) : 0;
    const singleTotal = unitPrice * qty;
    const bundleQuantity = Number(offer?.multibuy_quantity);
    const bundleTotal = Number(offer?.multibuy_total_cents);
    let total = singleTotal;
    let bundles = 0;
    let multibuyApplied = false;
    if (
      Number.isFinite(bundleQuantity) &&
      bundleQuantity > 0 &&
      Number.isFinite(bundleTotal) &&
      bundleTotal > 0 &&
      qty >= bundleQuantity
    ) {
      bundles = Math.floor(qty / bundleQuantity);
      const remainder = qty % bundleQuantity;
      const candidate = bundles * Math.round(bundleTotal) + remainder * unitPrice;
      if (candidate < singleTotal) {
        total = candidate;
        multibuyApplied = true;
      }
    }
    return {
      quantity: qty,
      priceCents: unitPrice,
      singleTotalCents: singleTotal,
      totalCents: total,
      multibuyApplied,
      bundles,
      bundleQuantity: Number.isFinite(bundleQuantity) && bundleQuantity > 0 ? bundleQuantity : 0,
      bundleTotalCents: Number.isFinite(bundleTotal) && bundleTotal > 0 ? Math.round(bundleTotal) : 0,
      savingsCents: singleTotal - total
    };
  }

  function multibuyPlanNote(offer, cost) {
    const label = multibuyLabel(offer);
    if (!label) return "";
    if (cost?.multibuyApplied) {
      const prefix = cost.bundles > 1 ? `${cost.bundles} × ` : "";
      return `${prefix}${label} applied`;
    }
    const bundleQuantity = cost?.bundleQuantity || Number(offer?.multibuy_quantity) || 0;
    if (cost && cost.quantity >= bundleQuantity) {
      return `${label} · not cheaper than singles`;
    }
    return `${label} · needs ${bundleQuantity}`;
  }

  function compareOffersForQuantity(a, b, quantity = 1) {
    const diff = offerCostForQuantity(a, quantity).totalCents - offerCostForQuantity(b, quantity).totalCents;
    return diff || comparePackOffers(a, b);
  }

  // ── Storage and state ───────────────────────────────────────────────────
  const storage = {
    get(key) {
      try {
        return window.localStorage.getItem(key);
      } catch {
        return null;
      }
    },
    set(key, value) {
      try {
        window.localStorage.setItem(key, value);
      } catch {
        // Private mode or storage full: the app still works for this visit.
      }
    },
    remove(key) {
      try {
        window.localStorage.removeItem(key);
      } catch {
        // Ignore storage failures.
      }
    }
  };

  function loadSavedList() {
    const saved = storage.get(LIST_KEY);
    if (saved != null) {
      storage.remove(LEGACY_LIST_KEY);
      try {
        const raw = JSON.parse(saved);
        return Array.isArray(raw) ? normalizeListEntries(raw) : [];
      } catch {
        return [];
      }
    }
    const legacyRaw = storage.get(LEGACY_LIST_KEY);
    if (legacyRaw == null) return [];
    let legacy = [];
    try {
      legacy = JSON.parse(legacyRaw);
    } catch {
      legacy = [];
    }
    const migrated = normalizeListEntries(Array.isArray(legacy) ? legacy : []);
    storage.set(LIST_KEY, JSON.stringify(migrated));
    storage.remove(LEGACY_LIST_KEY);
    return migrated;
  }

  function loadSavedWatch() {
    try {
      const raw = JSON.parse(storage.get(WATCH_KEY) || "[]");
      if (!Array.isArray(raw)) return [];
      return raw.filter(
        (entry) =>
          entry &&
          typeof entry.slug === "string" &&
          Number.isFinite(Number(entry.targetCents)) &&
          Number(entry.targetCents) > 0
      );
    } catch {
      return [];
    }
  }

  function saveWatch() {
    storage.set(WATCH_KEY, JSON.stringify(state.watch));
    updateWatchBadges();
    updateWatchCardMarkers();
  }

  function watchFor(slug) {
    return state.watch.find((entry) => entry.slug === slug) || null;
  }

  function updateWatchBadges() {
    const count = Array.isArray(state.watch) ? state.watch.length : 0;
    $$(".js-watch-count").forEach((node) => {
      node.textContent = String(count);
      node.hidden = count === 0;
    });
  }

  function watchBadgeText(slug) {
    const watching = watchFor(slug);
    return watching ? `Watching ≤ ${money(watching.targetCents)}` : "";
  }

  function updateWatchCardMarkers() {
    $$("[data-watch-badge]").forEach((node) => {
      const slug = node.getAttribute("data-watch-badge");
      const text = watchBadgeText(slug);
      node.textContent = text;
      node.hidden = !text;
    });
  }

  function watchNowSuffix(entry) {
    const item = getItem(entry.slug);
    const cheapest = item?.cheapest;
    return cheapest && isFreshOffer(cheapest) ? ` · now ${money(cheapest.price_cents)}` : "";
  }

  function showWatchError(message) {
    if (!els.watchError) return;
    const hasMessage = Boolean(message);
    els.watchError.textContent = hasMessage ? message : "";
    els.watchError.hidden = !hasMessage;
    if (els.watchInput) {
      if (hasMessage) els.watchInput.setAttribute("aria-invalid", "true");
      else els.watchInput.removeAttribute("aria-invalid");
    }
  }

  function watchesMarkup() {
    if (!state.watch.length) {
      return `<p class="micro">No price watches yet. Open any product group and choose <strong>Watch price</strong> to set a target.</p>`;
    }
    return `<ul class="watch-list">
      ${state.watch
        .map(
          (entry) => `<li class="watch-item">
            <div class="watch-item__text">
              <strong>${esc(entry.name)}</strong>
              <span class="micro">Alert at or below ${money(entry.targetCents)}${watchNowSuffix(entry)}</span>
            </div>
            <div class="watch-actions">
              <button type="button" class="btn btn-outline btn-compact" data-action="watch-item" data-slug="${esc(entry.slug)}" data-name="${esc(entry.name)}">Edit</button>
              <button type="button" class="btn btn-ghost btn-compact" data-action="remove-watch" data-slug="${esc(entry.slug)}">Remove</button>
            </div>
          </li>`
        )
        .join("")}
    </ul>`;
  }

  function refreshWatchUi() {
    if (els.itemDialog && els.itemDialog.open) {
      if (state.route.name === "product" && state.currentProductId) {
        renderProductDialogBody(state.currentProductId);
      } else if (state.currentItemSlug) {
        renderItemDialogBody(state.currentItemSlug);
      }
    }
    const list = $("#watch-list");
    if (list) list.innerHTML = watchesMarkup();
    const listWatch = $("#list-watch-list");
    if (listWatch) listWatch.innerHTML = watchesMarkup();
    updateWatchBadges();
    updateWatchCardMarkers();
  }

  function openWatchDialog(slug, name) {
    if (!els.watchDialog || !slug) return;
    const existing = watchFor(slug);
    const displayName = name || existing?.name || "this product group";
    els.watchSlug.value = slug;
    els.watchName.value = displayName;
    if (els.watchTitle) els.watchTitle.textContent = `Watch ${displayName}`;
    if (els.watchLead) {
      els.watchLead.textContent = `Set a target price for ${displayName}. You’ll get an alert when a fresh comparable price is at or below it.`;
    }
    els.watchInput.value = existing ? (Number(existing.targetCents) / 100).toFixed(2) : "";
    els.watchRemove.hidden = !existing;
    showWatchError("");
    if (!els.watchDialog.open) {
      els.watchDialog.showModal();
      document.documentElement.classList.add("modal-open");
    }
    requestAnimationFrame(() => {
      els.watchInput.focus();
      els.watchInput.select();
    });
  }

  function closeWatchDialog() {
    if (els.watchDialog && els.watchDialog.open) els.watchDialog.close();
  }

  function removeWatch(slug) {
    if (!slug) return;
    const existing = watchFor(slug);
    if (!existing) return;
    state.watch = state.watch.filter((entry) => entry.slug !== slug);
    saveWatch();
    toast("Price watch removed");
    refreshWatchUi();
  }

  function removeWatchFromForm() {
    const slug = els.watchSlug?.value;
    closeWatchDialog();
    if (slug) removeWatch(slug);
  }

  function saveWatchFromForm() {
    const slug = (els.watchSlug?.value || "").trim();
    const name = (els.watchName?.value || "").trim() || "this product group";
    if (!slug) return;
    let raw = String(els.watchInput?.value || "")
      .trim()
      .replace(/^A?\$?\s*/i, "");
    if (/^\d+,\d{1,2}$/.test(raw)) raw = raw.replace(",", ".");
    raw = raw.replace(/,/g, "");
    if (!raw) {
      showWatchError("Enter a target price, or choose Remove watch to delete this watch.");
      els.watchInput.focus();
      return;
    }
    const value = Number(raw);
    if (!Number.isFinite(value) || value <= 0) {
      showWatchError("Enter a valid target price, e.g. 4.50.");
      els.watchInput.focus();
      els.watchInput.select();
      return;
    }
    const targetCents = Math.round(value * 100);
    const existing = watchFor(slug);
    state.watch = [
      ...state.watch.filter((entry) => entry.slug !== slug),
      { slug, name, targetCents }
    ];
    saveWatch();
    closeWatchDialog();
    toast(existing ? `Watch updated: ${name} at ${money(targetCents)}` : `Watching ${name} at ${money(targetCents)}`);
    refreshWatchUi();
    if ("Notification" in window && Notification.permission === "default") {
      try {
        const result = Notification.requestPermission();
        if (result && typeof result.catch === "function") result.catch(() => {});
      } catch {
        // Notification permission is optional; saving the watch still succeeds.
      }
    }
    checkWatches();
  }

  async function checkWatches() {
    if (!state.watch.length) return;
    for (const entry of state.watch) {
      const key = `${entry.slug}:${entry.targetCents}`;
      if (state.watchAlerted.has(key)) continue;
      let cheapest = null;
      const item = getItem(entry.slug);
      if (item && item.cheapest && isFreshOffer(item.cheapest)) {
        cheapest = item.cheapest;
      } else {
        try {
          const data = await api(`/v1/groups/${encodeURIComponent(entry.slug)}/prices`);
          cheapest = data?.cheapest || null;
        } catch {
          continue;
        }
      }
      if (cheapest && isFreshOffer(cheapest) && Number(cheapest.price_cents) <= entry.targetCents) {
        state.watchAlerted.add(key);
        const message = `${entry.name} is ${money(cheapest.price_cents)} at ${retailerName(cheapest.retailer_id, cheapest.retailer_name)} (target ${money(entry.targetCents)})`;
        toast(message);
        if ("Notification" in window && Notification.permission === "granted") {
          try {
            new Notification("cheapchop price alert", { body: message });
          } catch {
            // Notification failure should not break the catalogue.
          }
        }
      }
    }
  }

  function parseRoute() {
    const raw = String(location.hash || "").replace(/^#\/?/, "");
    const queryIndex = raw.indexOf("?");
    const pathPart = queryIndex === -1 ? raw : raw.slice(0, queryIndex);
    const queryPart = queryIndex === -1 ? "" : raw.slice(queryIndex + 1);
    const parts = pathPart.split("/").filter(Boolean);
    const params = new URLSearchParams(queryPart);
    if (parts[0] === "item" && parts[1]) {
      let slug = parts[1];
      try {
        slug = decodeURIComponent(slug);
      } catch {
        // Keep the raw value if the URL is malformed.
      }
      return { name: "item", slug };
    }
    if (parts[0] === "product" && parts[1]) {
      let publicId = parts[1];
      try {
        publicId = decodeURIComponent(publicId);
      } catch {
        // Keep the raw value if the URL is malformed.
      }
      return { name: "product", publicId };
    }
    if (parts[0] === "list") {
      const route = { name: "list" };
      const items = params.get("items");
      if (items) route.items = items;
      return route;
    }
    if (parts[0] === "data") return { name: "data" };
    if (parts[0] === "specials") {
      const route = { name: "specials" };
      const q = params.get("q");
      if (q) route.q = q;
      const sort = params.get("sort");
      if (sort && SPECIALS_SORT_LABELS[sort]) route.sort = sort;
      const retailer = params.get("retailer");
      if (retailer && retailer !== "all") route.retailer = retailer;
      const category = params.get("category");
      if (category && category !== "all") route.category = category;
      return route;
    }
    if (parts[0] === "recipes") return { name: "recipes" };
    const route = { name: "catalogue" };
    const q = params.get("q");
    if (q) route.q = q;
    const category = params.get("category");
    if (category && category !== "all") route.category = category;
    const sort = params.get("sort");
    if (sort && sort !== "browse" && GROUP_SORT_LABELS[sort]) route.sort = sort;
    return route;
  }

  function hashForRoute(route) {
    if (!route) return "#/";
    if (route.name === "item") return `#/item/${encodeURIComponent(route.slug)}`;
    if (route.name === "product") return `#/product/${encodeURIComponent(route.publicId)}`;
    if (route.name === "list") {
      if (route.items) {
        return `#/list?${new URLSearchParams({ items: String(route.items) }).toString()}`;
      }
      return "#/list";
    }
    if (route.name === "data") return "#/data";
    if (route.name === "specials") {
      const params = new URLSearchParams();
      const q = String(route.q || "").trim();
      if (q) params.set("q", q);
      if (route.sort && route.sort !== "discount" && SPECIALS_SORT_LABELS[route.sort]) params.set("sort", route.sort);
      if (route.retailer && route.retailer !== "all") params.set("retailer", route.retailer);
      if (route.category && route.category !== "all") params.set("category", route.category);
      const query = params.toString();
      return query ? `#/specials?${query}` : "#/specials";
    }
    if (route.name === "recipes") return "#/recipes";
    const params = new URLSearchParams();
    const q = String(route.q || "").trim();
    if (q) params.set("q", q);
    if (route.category && route.category !== "all") params.set("category", route.category);
    if (route.sort && route.sort !== "browse" && GROUP_SORT_LABELS[route.sort]) params.set("sort", route.sort);
    const query = params.toString();
    return query ? `#/?${query}` : "#/";
  }

  function routesEqual(a, b) {
    if (!a || !b) return false;
    const normalize = (route) => ({
      name: route.name || "",
      slug: route.slug || "",
      publicId: route.publicId || "",
      q: String(route.q || "").trim(),
      items: route.name === "list" ? String(route.items || "") : "",
      sort:
        route.name === "catalogue"
          ? route.sort && route.sort !== "browse" ? route.sort : ""
          : route.sort && route.sort !== "discount" ? route.sort : "",
      retailer: route.retailer && route.retailer !== "all" ? route.retailer : "",
      category: route.category && route.category !== "all" ? route.category : ""
    });
    const left = normalize(a);
    const right = normalize(b);
    return Object.keys(left).every((key) => left[key] === right[key]);
  }

  function applyRouteFilters(route) {
    if (!route) return;
    if (route.name === "catalogue") {
      state.query = route.q || "";
      state.category = route.category || "all";
      state.groupSort = GROUP_SORT_LABELS[route.sort] ? route.sort : "browse";
      return;
    }
    if (route.name === "list" && route.items) {
      const entries = parseSharedList(route.items);
      if (entries.length) {
        state.list = entries;
        state.compare = { key: null, status: "idle", data: null, error: null };
        state.lastListModel = null;
        saveList();
        updateListBadges();
        try {
          history.replaceState(history.state, "", "#/list");
        } catch {
          // Ignore URL cleanup failures.
        }
        state.route = { name: "list" };
      }
    }
    if (route.name === "specials") {
      state.specialsQuery = route.q || "";
      state.specialsSort = route.sort && SPECIALS_SORT_LABELS[route.sort] ? route.sort : "discount";
      state.specialsRetailer = route.retailer || "all";
      state.specialsCategory = route.category || "all";
    }
  }

  function syncRouteHash(route) {
    if (!route) return;
    const hash = hashForRoute(route);
    state.route = route;
    if (location.hash === hash) return;
    try {
      history.replaceState(history.state, "", hash);
    } catch {
      // Ignore history failures; state still carries the current filters.
    }
  }

  function syncCatalogueHash() {
    syncRouteHash({
      name: "catalogue",
      q: state.query.trim(),
      category: state.category,
      sort: state.groupSort
    });
  }

  function syncSpecialsHash() {
    syncRouteHash({
      name: "specials",
      q: state.specialsQuery.trim(),
      sort: state.specialsSort,
      retailer: state.specialsRetailer,
      category: state.specialsCategory
    });
  }

  class ApiError extends Error {
    constructor(message, { status = 0, code = "error" } = {}) {
      super(message);
      this.name = "ApiError";
      this.status = status;
      this.code = code;
    }
  }

  const state = {
    route: parseRoute(),
    currentView: null,
    currentItemSlug: null,
    currentProductId: null,
    itemFromApp: false,
    itemReturnHash: "#/",
    suppressItemDialogClose: false,
    loading: true,
    refreshing: false,
    refreshQueued: false,
    items: null,
    groupTotal: 0,
    categoryFacets: null,
    groupPageSize: 60,
    groupsLoading: false,
    groupSearchSeq: 0,
    groupSearchTimer: null,
    sources: null,
    inventory: null,
    itemsError: null,
    sourcesError: null,
    runs: null,
    runsLoading: false,
    runsError: null,
    runsSeq: 0,
    runsExpanded: false,
    specials: null,
    specialsTotal: 0,
    specialsRetailers: [],
    specialsCategories: [],
    specialsRetailer: "all",
    specialsCategory: "all",
    specialsQuery: "",
    specialsSort: "discount",
    specialsLoading: false,
    specialsError: null,
    specialsSeq: 0,
    specialsSearchSeq: 0,
    specialsSearchTimer: null,
    recipes: null,
    recipesLoading: false,
    recipesError: null,
    recipesSeq: 0,
    openRecipeSlugs: new Set(),
    focusSearchAfterRender: false,
    catalogueSummary: null,
    dialogItems: new Map(),
    offlineCopy: false,
    online: typeof navigator.onLine === "boolean" ? navigator.onLine : true,
    query: "",
    category: "all",
    groupSort: "browse",
    productResults: [],
    productResultsExpanded: false,
    productSearchStatus: "idle",
    productSearchError: null,
    productSearchQuery: "",
    productSearchSeq: 0,
    productSearchTimer: null,
    priceCache: new Map(),
    pricePromises: new Map(),
    listPriceCache: new Map(),
    listPricePromises: new Map(),
    cacheEpoch: 0,
    list: loadSavedList(),
    watch: loadSavedWatch(),
    watchAlerted: new Set(),
    variantFilters: {},
    offerSearch: "",
    offerStore: "all",
    offerSort: "unit",
    offerLimit: OFFER_INITIAL_LIMIT,
    similarLimit: OFFER_INITIAL_LIMIT,
    similarOpen: false,
    similarAutoDismissed: false,
    focusOfferId: null,
    focusOfferScrolled: false,
    pendingSheetContext: null,
    compare: { key: null, status: "idle", data: null, error: null },
    planMode: "smart",
    lastListModel: null,
    deferredInstall: null,
    toastTimer: null
  };

  // ── DOM references ──────────────────────────────────────────────────────
  const els = {
    app: $("#app"),
    itemDialog: $("#item-dialog"),
    itemDialogContent: $("#item-dialog-content"),
    itemDialogClose: $("#item-dialog-close"),
    watchDialog: $("#watch-dialog"),
    watchForm: $("#watch-form"),
    watchSlug: $("#watch-slug"),
    watchName: $("#watch-name"),
    watchTitle: $("#watch-title"),
    watchLead: $("#watch-lead"),
    watchInput: $("#watch-target-input"),
    watchError: $("#watch-error"),
    watchRemove: $("#watch-remove"),
    watchCancel: $("#watch-cancel"),
    watchClose: $("#watch-dialog-close"),
    installButton: $("#install-button"),
    offlineBanner: $("#offline-banner"),
    offlineBannerText: $("#offline-banner-text"),
    offlinePill: $("#offline-pill"),
    retryButton: $("#retry-button"),
    toast: $("#toast")
  };

  // ── API ─────────────────────────────────────────────────────────────────
  function updateOfflineUi() {
    const offline = state.online === false;
    const saved = state.offlineCopy;
    const show = offline || saved;
    els.offlineBanner.hidden = !show;
    els.offlinePill.hidden = !show;
    if (show) {
      els.offlineBannerText.textContent = offline
        ? "You’re offline — showing saved data where available."
        : "Showing saved data from your last successful visit.";
      els.offlinePill.textContent = offline ? "Offline" : "Saved data";
    }
  }

  async function api(path) {
    const headers = { Accept: "application/json" };

    let response;
    try {
      response = await fetch(`${API_BASE}${path}`, { headers, cache: "no-store" });
    } catch (error) {
      if (error && error.name === "AbortError") throw error;
      throw new ApiError(
        "Could not reach the catalogue API. Check your connection, or that the server is running.",
        { code: "network" }
      );
    }

    const cacheFlag = response.headers.get("X-Cheapchop-Cache");
    if (cacheFlag === "hit") {
      state.offlineCopy = true;
    } else if (cacheFlag === "miss" || state.online) {
      state.offlineCopy = false;
    }
    updateOfflineUi();

    if (!response.ok) {
      let payload = null;
      try {
        payload = await response.json();
      } catch {
        // Non-JSON error body.
      }
      throw new ApiError(payload?.error?.message || `The API returned ${response.status}.`, {
        status: response.status,
        code: payload?.error?.code || "http_error"
      });
    }

    try {
      return await response.json();
    } catch {
      throw new ApiError("The API returned an invalid response.", { code: "invalid_response" });
    }
  }

  function errorMessage(error) {
    if (error instanceof ApiError) return error.message;
    return "Something went wrong while loading data.";
  }

  // ── List persistence and badges ─────────────────────────────────────────
  function saveList() {
    storage.set(
      LIST_KEY,
      JSON.stringify(state.list.map((entry) => ({ slug: entry.slug, quantity: clampListQuantity(entry.quantity) })))
    );
    updateListBadges();
  }

  function updateListBadges() {
    const count = totalListQuantity();
    $$(".js-list-count").forEach((node) => {
      node.textContent = String(count);
      node.hidden = count === 0;
    });
  }

  function getItem(slug) {
    if (state.dialogItems.has(slug)) return state.dialogItems.get(slug);
    if (!Array.isArray(state.items)) return null;
    return state.items.find((item) => item.slug === slug) || null;
  }

  function normalizeCatalogueSummary(summary) {
    if (!summary || typeof summary !== "object") return null;
    if (
      summary.listed_groups == null ||
      summary.comparable_groups == null ||
      summary.comparable_offers == null
    ) {
      return null;
    }
    const listed = Number(summary.listed_groups);
    const comparableGroups = Number(summary.comparable_groups);
    const comparableOffers = Number(summary.comparable_offers);
    if (![listed, comparableGroups, comparableOffers].every(Number.isFinite)) return null;
    return {
      listed_groups: listed,
      comparable_groups: comparableGroups,
      comparable_offers: comparableOffers
    };
  }

  function normalizeGroup(group) {
    return {
      ...group,
      mapped_offer_count:
        (Number(group.offer_count) || 0) + (Number(group.similar_count) || 0)
    };
  }

  function findKnownUnitVariants(slug) {
    const candidates = [
      getItem(slug),
      ...(Array.isArray(state.items) ? state.items : []),
      ...state.dialogItems.values()
    ];
    for (const candidate of candidates) {
      const variants = unitVariants(candidate);
      if (variants.length > 1 && variants.some((variant) => variant.slug === slug)) {
        return variants;
      }
    }
    return [];
  }

  function mergeUnitVariantsFromPriceData(slug, data) {
    const responseVariants = unitVariants(data?.group);
    const variants = responseVariants.length > 1 ? responseVariants : findKnownUnitVariants(slug);
    if (variants.length < 2) return;
    const existing = getItem(slug);
    if (existing) {
      existing.unit_variants = variants;
      return;
    }
    const group = data?.group;
    if (group && group.slug === slug) {
      state.dialogItems.set(slug, normalizeGroup({ ...group, unit_variants: variants }));
    }
  }

  function groupQueryString(offset = 0) {
    const params = new URLSearchParams({
      limit: String(state.groupPageSize),
      offset: String(offset),
      collapse_units: "true"
    });
    if (state.query.trim()) params.set("q", state.query.trim());
    if (state.category && state.category !== "all") params.set("category", state.category);
    if (state.groupSort && state.groupSort !== "browse" && GROUP_SORT_LABELS[state.groupSort]) {
      params.set("sort", state.groupSort);
    }
    return params.toString();
  }

  async function fetchGroupsPage({ append = false } = {}) {
    const seq = ++state.groupSearchSeq;
    state.groupsLoading = true;
    if (state.currentView === "catalogue") updateCatalogueResults();
    try {
      const data = await api(`/v1/groups?${groupQueryString(append ? (state.items || []).length : 0)}`);
      if (seq !== state.groupSearchSeq) return;
      const groups = (Array.isArray(data.groups) ? data.groups : []).map(normalizeGroup);
      state.items = append ? [...(state.items || []), ...groups] : groups;
      state.groupTotal = Number(data.total) || state.items.length;
      if (!append) {
        if (!state.query.trim() && state.category === "all") {
          state.catalogueSummary = normalizeCatalogueSummary(data.summary);
        }
        if (Array.isArray(data.categories)) state.categoryFacets = data.categories;
      }
      state.itemsError = null;
      state.loading = false;
    } catch (error) {
      if (seq !== state.groupSearchSeq) return;
      toast(errorMessage(error));
    } finally {
      if (seq === state.groupSearchSeq) {
        state.groupsLoading = false;
        if (state.currentView === "catalogue") {
          updateCatalogueResults();
        }
      }
    }
  }

  function queueGroupReload(delay = 220) {
    if (state.groupSearchTimer) clearTimeout(state.groupSearchTimer);
    state.groupSearchTimer = setTimeout(() => {
      state.groupSearchTimer = null;
      fetchGroupsPage({ append: false });
    }, delay);
  }

  function filteredItems() {
    const items = Array.isArray(state.items) ? state.items : [];
    const query = state.query.trim().toLowerCase();
    return items.filter((item) => {
      if (state.category !== "all" && item.category !== state.category) return false;
      if (!query) return true;
      const haystack = [item.name, item.slug, item.category, ...(item.search_terms || [])]
        .join(" ")
        .toLowerCase();
      return haystack.includes(query);
    });
  }

  function orderedCategories() {
    let source;
    if (Array.isArray(state.categoryFacets) && state.categoryFacets.length) {
      source = state.categoryFacets.map((facet) => facet.category);
    } else {
      const present = new Set((state.items || []).map((item) => item.category));
      source = CATEGORY_ORDER.filter((category) => present.has(category));
      for (const category of present) {
        if (!source.includes(category)) source.push(category);
      }
    }
    return [...new Set(source.filter((category) => category != null && category !== ""))]
      .map((category, index) => ({ category, index }))
      .sort((a, b) => categoryRank(a.category) - categoryRank(b.category) || a.index - b.index)
      .map((entry) => entry.category);
  }

  // ── Price slots and lazy loading ────────────────────────────────────────
  function bestFreshOffer(offers) {
    const fresh = (offers || []).filter(isComparableOffer).sort(comparePackOffers);
    return fresh[0] || null;
  }

  function freshOfferMarkup(offer) {
    const store = retailerName(offer.retailer_id, offer.retailer_name);
    return `<span class="price-from">from <strong>${money(offer.price_cents)}</strong></span>
      <span class="price-store"><i class="store-dot" style="--store-color:${retailerColor(offer.retailer_id)}"></i>${money(offer.unit_price_cents)}/${esc(offer.base_unit)} · ${esc(store)}</span>`;
  }

  function priceSlotMarkup(slug, mappedCount) {
    const item = getItem(slug);
    const comparable = item
      ? Number(item.offer_count ?? item.mapped_offer_count) || 0
      : Number(mappedCount) || 0;
    const similar = item ? Number(item.similar_count) || 0 : 0;
    if (!comparable && !similar) {
      return '<span class="price-none">No prices yet</span>';
    }
    const cached = state.priceCache.get(slug);
    if (cached && cached.status === "ready") {
      const offers = cached.data?.offers || [];
      const offer = bestFreshOffer(offers);
      if (offer) return freshOfferMarkup(offer);
      const similarCached = cached.data?.similar || [];
      if (comparable) {
        return `<span class="price-none">${offers.length ? "No fresh price" : "No comparable price"}</span><span class="price-store">${similarCached.length ? `${similarCached.length} similar` : "See older offers"}</span>`;
      }
      return `<span class="price-none">Similar only</span><span class="price-store">${plural(similarCached.length, "product")}</span>`;
    }
    const inline = item?.cheapest;
    if (inline && isFreshOffer(inline)) return freshOfferMarkup(inline);
    if (comparable) {
      return `<span class="price-none">No fresh price</span><span class="price-store">See offers${similar ? ` · ${similar} similar` : ""}</span>`;
    }
    return `<span class="price-none">Similar only</span><span class="price-store">Not confirmed equivalent</span>`;
  }

  function refreshPriceSlots(slug) {
    const item = getItem(slug);
    const mappedCount = item ? item.mapped_offer_count : 0;
    $$("[data-price-slug]").forEach((node) => {
      if (node.getAttribute("data-price-slug") !== slug) return;
      node.innerHTML = priceSlotMarkup(slug, mappedCount);
    });
  }

  function afterPriceChange(slug) {
    refreshPriceSlots(slug);
    if (state.route.name === "item" && state.route.slug === slug && els.itemDialog.open) {
      renderItemDialogBody(slug);
    }
  }

  function ensurePrice(slug, { force = false } = {}) {
    if (!slug) return Promise.resolve();
    const item = getItem(slug);
    const totalOffers = item
      ? (Number(item.offer_count ?? item.mapped_offer_count) || 0) + (Number(item.similar_count) || 0)
      : 0;
    if (!force && item && totalOffers === 0) return Promise.resolve();

    const cached = state.priceCache.get(slug);
    if (!force && cached) {
      if (cached.status === "loading" || cached.status === "error") {
        return state.pricePromises.get(slug) || Promise.resolve();
      }
      if (cached.status === "ready") return Promise.resolve();
    }

    if (force) {
      state.priceCache.delete(slug);
      state.pricePromises.delete(slug);
    }

    const epoch = state.cacheEpoch;
    state.priceCache.set(slug, { status: "loading" });
    afterPriceChange(slug);

    const promise = api(`/v1/groups/${encodeURIComponent(slug)}/prices`)
      .then((data) => {
        if (epoch !== state.cacheEpoch) return;
        mergeUnitVariantsFromPriceData(slug, data);
        state.priceCache.set(slug, { status: "ready", data });
        state.pricePromises.delete(slug);
        afterPriceChange(slug);
      })
      .catch((error) => {
        if (epoch !== state.cacheEpoch) return;
        state.priceCache.set(slug, {
          status: "error",
          message: errorMessage(error)
        });
        state.pricePromises.delete(slug);
        afterPriceChange(slug);
      });

    state.pricePromises.set(slug, promise);
    return promise;
  }

  let priceObserver = null;

  function observePriceCards() {
    if (priceObserver) priceObserver.disconnect();
    const cards = $$(".item-card[data-mapped='true']");
    if (!cards.length) return;

    if (!("IntersectionObserver" in window)) {
      cards.forEach((card) => ensurePrice(card.dataset.slug));
      return;
    }

    priceObserver = new IntersectionObserver(
      (entries) => {
        for (const entry of entries) {
          if (!entry.isIntersecting) continue;
          priceObserver.unobserve(entry.target);
          ensurePrice(entry.target.dataset.slug);
        }
      },
      { rootMargin: "180px 0px" }
    );
    cards.forEach((card) => priceObserver.observe(card));
  }

  // ── Catalogue view ──────────────────────────────────────────────────────
  function categoryButtonsMarkup() {
    const items = state.items || [];
    const counts = new Map();
    if (Array.isArray(state.categoryFacets) && state.categoryFacets.length) {
      for (const facet of state.categoryFacets) counts.set(facet.category, Number(facet.count) || 0);
    } else {
      for (const item of items) counts.set(item.category, (counts.get(item.category) || 0) + 1);
    }
    const allCount = Array.isArray(state.categoryFacets) && state.categoryFacets.length
      ? state.categoryFacets.reduce((sum, facet) => sum + (Number(facet.count) || 0), 0)
      : Number(state.groupTotal) || items.length;
    const buttons = [
      `<button type="button" class="category-button" data-filter-category="all" aria-pressed="${state.category === "all"}">
        <span>All items</span><span class="cat-count">${allCount}</span>
      </button>`
    ];
    for (const category of orderedCategories()) {
      buttons.push(`<button type="button" class="category-button" data-filter-category="${esc(category)}" aria-pressed="${state.category === category}">
        <span>${esc(categoryLabel(category))}</span><span class="cat-count">${counts.get(category) || 0}</span>
      </button>`);
    }
    return buttons.join("");
  }

  function itemCardMarkup(item) {
    const mapped = Number(item.mapped_offer_count) || 0;
    const comparable = Number(item.offer_count ?? mapped) || 0;
    const similar = Number(item.similar_count) || 0;
    const variantCount = unitVariantCount(item);
    const emoji = EMOJI[item.slug] || "🛒";
    const watchText = watchBadgeText(item.slug);
    const badge = comparable ? `${comparable} comparable` : similar ? `${similar} similar` : "No prices";
    const label = comparable
      ? `${item.name} — view ${plural(comparable, "comparable offer")}${similar ? ` and ${plural(similar, "similar product")}` : ""}`
      : similar
        ? `${item.name} — view ${plural(similar, "similar product")}`
        : `${item.name} — no prices yet`;
    const art = imageFrameMarkup(item.cheapest?.image_url, {
      className: "item-card__art",
      imgClass: "item-card__img",
      fallback: emoji
    });
    return `<button type="button" class="item-card" data-slug="${esc(item.slug)}" data-mapped="${mapped > 0}" aria-label="${esc(label)}">
      <span class="item-card__top">
        <span class="item-card__cat">${esc(categoryLabel(item.category))}</span>
        <span class="item-card__mapped ${mapped ? "" : "is-empty"}">${esc(badge)}</span>
      </span>
      ${art}
      <span class="item-card__name">${esc(item.name)}</span>
      <span class="item-card__unit">per ${esc(item.default_unit)} · ${variantCount > 1 ? `${variantCount} units` : item.source === "curated" ? "curated group" : "auto group"}</span>
      <span class="item-card__watch" data-watch-badge="${esc(item.slug)}" ${watchText ? "" : "hidden"}>${esc(watchText)}</span>
      <span class="item-card__price" data-price-slug="${esc(item.slug)}">${priceSlotMarkup(item.slug, mapped)}</span>
    </button>`;
  }

  function heroMarkup(items) {
    const mappedItems = items.filter((item) => Number(item.offer_count ?? item.mapped_offer_count) > 0).length;
    const totalMappings = items.reduce((sum, item) => sum + (Number(item.offer_count ?? item.mapped_offer_count) || 0), 0);
    const summary = state.catalogueSummary;
    const totalGroups = summary ? summary.listed_groups : Number(state.groupTotal) || items.length;
    const comparableGroups = summary ? summary.comparable_groups : mappedItems;
    const comparableOffers = summary ? summary.comparable_offers : totalMappings;
    let sourceValue = "—";
    let sourceNote = "source health unavailable";
    if (Array.isArray(state.sources)) {
      if (!state.sources.length) {
        sourceValue = "0";
        sourceNote = "no runs recorded yet";
      } else {
        const succeeded = state.sources.filter((source) => source.last_status === "succeeded").length;
        const latest = state.sources
          .map((source) => source.last_success_at)
          .filter(Boolean)
          .sort()
          .pop();
        sourceValue = `${succeeded}/${state.sources.length}`;
        sourceNote = latest ? `last success ${timeAgo(latest)}` : "no successful run yet";
      }
    }

    return `<section class="hero" aria-labelledby="hero-title">
      <div class="hero-copy">
        <p class="eyebrow"><span class="pulse-dot" aria-hidden="true"></span>Sydney · catalogue prices with provenance</p>
        <h1 id="hero-title">Know what’s cheap <em>before</em> the list.</h1>
        <p class="hero-dek">Confirmed retailer packs, normalised unit prices and honest freshness. Every offer shows when it was last checked and where it came from — never a guessed shelf price.</p>
      </div>
      <div class="hero-stats" aria-label="Catalogue at a glance">
        <div class="stat-tile">
          <span class="stat-label">Product groups</span>
          <strong>${totalGroups}</strong>
          <span class="stat-note">listed for browsing</span>
        </div>
        <div class="stat-tile">
          <span class="stat-label">Comparable groups</span>
          <strong>${comparableGroups}</strong>
          <span class="stat-note">${plural(comparableOffers, "comparable offer")}</span>
        </div>
        <div class="stat-tile">
          <span class="stat-label">Sources healthy</span>
          <strong>${esc(sourceValue)}</strong>
          <span class="stat-note">${esc(sourceNote)}</span>
        </div>
      </div>
    </section>`;
  }

  function catalogueMarkup() {
    const items = Array.isArray(state.items) ? state.items : [];
    return `${heroMarkup(items)}
      <section class="catalogue-section" aria-labelledby="catalogue-heading">
        <div class="catalogue-top">
          <div class="catalogue-title">
            <p class="eyebrow">Catalogue</p>
            <h2 id="catalogue-heading">What do you need this week?</h2>
          </div>
          <div class="catalogue-tools">
            <label class="search-field" for="catalogue-search">
              ${icon("search")}
              <span class="sr-only">Search groceries</span>
              <input id="catalogue-search" type="search" placeholder="Search groceries, brands or a barcode…" value="${esc(state.query)}" autocomplete="off" enterkeyhint="search" aria-keyshortcuts="/">
              <button type="button" class="search-clear" data-action="clear-search" aria-label="Clear search" ${state.query ? "" : "hidden"}>${icon("close")}</button>
            </label>
            <label class="offer-sort catalogue-sort">
              <span class="sr-only">Sort product groups</span>
              <select id="catalogue-sort" aria-label="Sort product groups">
                ${Object.entries(GROUP_SORT_LABELS)
                  .map(
                    ([value, label]) =>
                      `<option value="${value}" ${state.groupSort === value ? "selected" : ""}>${esc(label)}</option>`
                  )
                  .join("")}
              </select>
            </label>
          </div>
        </div>
        <div class="catalogue-layout">
          <aside class="filter-rail" aria-label="Catalogue filters">
            <div class="rail-card">
              <p class="rail-label">Browse by aisle</p>
              <div class="category-list" role="group" aria-label="Filter by category">
                ${categoryButtonsMarkup()}
              </div>
            </div>
            <div class="rail-note">
              <p class="rail-label">Reading a price</p>
              <p><strong>Pack price</strong> is what you pay for one pack. <strong>Unit price</strong> normalises by kg, L or each so different pack sizes compare fairly.</p>
              <p>Stale offers stay visible on an item but are left out of comparisons.</p>
            </div>
          </aside>
          <div class="catalogue-main">
            <section class="product-results-section" id="product-results-section" aria-label="Matching retailer products" hidden>
              <div class="offers-head">
                <h3>Matching retailer products</h3>
                <span class="micro" id="product-results-meta" aria-live="polite"></span>
              </div>
              <div class="product-results" id="product-results"></div>
            </section>
            <div class="catalogue-meta" id="catalogue-meta" aria-live="polite"></div>
            <div class="item-grid" id="item-grid"></div>
          </div>
        </div>
      </section>`;
  }

  function updateCatalogueResults() {
    if (state.currentView !== "catalogue") return;
    const grid = $("#item-grid");
    const meta = $("#catalogue-meta");
    if (!grid || !meta) return;

    const filtered = filteredItems();
    const total = Number(state.groupTotal) || (Array.isArray(state.items) ? state.items.length : 0);
    const filtersActive = Boolean(state.query.trim()) || state.category !== "all";
    const categoryText = state.category === "all" ? "all aisles" : categoryLabel(state.category);
    const loadMore = (state.items || []).length < total
      ? `<button type="button" class="btn btn-outline" data-action="load-more-groups" ${state.groupsLoading ? "disabled" : ""}>${state.groupsLoading ? "Loading…" : `Load more groups (${(state.items || []).length} of ${total})`}</button>`
      : "";
    const sortText =
      state.groupSort && state.groupSort !== "browse"
        ? `Sorted: ${GROUP_SORT_LABELS[state.groupSort] || "Browse order"}`
        : "Sorted for browsing";
    meta.innerHTML = `<span><strong>${(state.items || []).length}</strong> of ${total} groups${filtersActive ? ` · ${esc(categoryText)}` : ""}</span>
      <span class="meta-sort">${loadMore || esc(sortText)}</span>`;

    const categoryButtons = $$("[data-filter-category]");
    categoryButtons.forEach((button) => {
      button.setAttribute("aria-pressed", String(button.getAttribute("data-filter-category") === state.category));
    });

    renderProductResults();
    if (!filtered.length) {
      grid.innerHTML = `<div class="inline-empty">
        <span class="inline-empty__art" aria-hidden="true">🔎</span>
        <h3>Nothing matches that yet.</h3>
        <p>Try a different ingredient or clear the filters to see the whole catalogue.</p>
        <button type="button" class="btn btn-outline" data-action="clear-filters">Clear filters</button>
      </div>`;
      return;
    }

    grid.innerHTML = filtered.map(itemCardMarkup).join("");
  }

  function productCardMarkup(product) {
    const current = product.current;
    const fresh = current && current.freshness === "fresh" && current.availability !== "unavailable" && current.is_comparable !== false;
    const store = retailerName(product.retailer_id, product.retailer_name);
    const group = product.group_slug ? getItem(product.group_slug) : null;
    const price = fresh
      ? `<span class="product-result__price">${money(current.price_cents)}</span><span class="product-result__unit">${store}${current.valid_until ? "" : ""}</span>`
      : `<span class="product-result__price product-result__price--none">${current ? "No fresh price" : "No price"}</span>`;
    const meta = [
      store,
      product.brand,
      formatPackSize(product, product.name),
      product.group_name ? `Group: ${product.group_name}` : null
    ]
      .filter(Boolean)
      .join(" · ");
    const url = safeExternalUrl(product.product_url);
    const action = group
      ? `<button type="button" class="product-result__link" data-action="open-item" data-slug="${esc(group.slug)}" data-store="${esc(product.retailer_id)}" data-offer-id="${esc(product.public_id)}">Compare ${icon("arrow")}</button>`
      : url
        ? `<a class="product-result__link" href="${esc(url)}" target="_blank" rel="noopener noreferrer">View product ${icon("external")}</a>`
        : "";
    return `<article class="product-result">
      ${imageFrameMarkup(product.image_url, {
        className: "product-result__thumb",
        imgClass: "product-result__image",
        fallback: "🛒"
      })}
      <div class="product-result__main">
        <button type="button" class="product-result__name" data-action="open-product" data-public-id="${esc(product.public_id)}">${esc(product.name)}</button>
        <span class="micro">${esc(meta)}</span>
      </div>
      <div class="product-result__side">
        ${price}
        <button type="button" class="product-result__link" data-action="open-product" data-public-id="${esc(product.public_id)}">Details ${icon("arrow")}</button>
        ${action}
      </div>
    </article>`;
  }

  function renderProductResults() {
    const section = $("#product-results-section");
    const container = $("#product-results");
    const meta = $("#product-results-meta");
    if (!section || !container || !meta) return;
    const query = state.query.trim();
    if (query.length < 2) {
      section.hidden = true;
      container.innerHTML = "";
      return;
    }
    section.hidden = false;
    if (state.productSearchStatus === "loading") {
      meta.textContent = "Searching products…";
      container.innerHTML = "";
      return;
    }
    if (state.productSearchStatus === "error") {
      meta.textContent = state.productSearchError || "Product search unavailable";
      container.innerHTML = "";
      return;
    }
    const results = Array.isArray(state.productResults) ? state.productResults : [];
    const expanded = Boolean(state.productResultsExpanded);
    const visible = expanded ? results : results.slice(0, PRODUCT_RESULTS_INITIAL);
    const toggle =
      results.length > PRODUCT_RESULTS_INITIAL
        ? `<button type="button" class="btn btn-ghost btn-compact product-results__toggle" data-action="toggle-product-results" aria-expanded="${expanded}">${expanded ? "Show fewer" : `Show all ${results.length}`}</button>`
        : "";
    meta.textContent = `${results.length} matching retailer product${results.length === 1 ? "" : "s"}${results.length > PRODUCT_RESULTS_INITIAL ? ` · showing ${visible.length}` : ""}`;
    container.innerHTML = results.length
      ? `${visible.map(productCardMarkup).join("")}${toggle}`
      : '<p class="micro">No retailer products matched that search.</p>';
  }

  function scheduleProductSearch(query) {
    if (state.productSearchTimer) clearTimeout(state.productSearchTimer);
    const trimmed = String(query || "").trim();
    if (trimmed !== state.productSearchQuery) {
      state.productSearchQuery = trimmed;
      state.productResultsExpanded = false;
    }
    const seq = ++state.productSearchSeq;
    if (trimmed.length < 2) {
      state.productResults = [];
      state.productSearchStatus = "idle";
      state.productSearchError = null;
      renderProductResults();
      return;
    }
    state.productSearchStatus = "loading";
    renderProductResults();
    state.productSearchTimer = setTimeout(() => {
      api(`/v1/products?q=${encodeURIComponent(trimmed)}&limit=24`)
        .then((data) => {
          if (seq !== state.productSearchSeq) return;
          state.productResults = Array.isArray(data.products) ? data.products : [];
          state.productSearchStatus = "ready";
          state.productSearchError = null;
          renderProductResults();
        })
        .catch((error) => {
          if (seq !== state.productSearchSeq) return;
          state.productResults = [];
          state.productSearchStatus = "error";
          state.productSearchError = errorMessage(error);
          renderProductResults();
        });
    }, 250);
  }

  function bindCatalogueControls() {
    if (state.currentView !== "catalogue") return;
    const input = $("#catalogue-search");
    if (!input) return;

    const sortSelect = $("#catalogue-sort");
    if (sortSelect) {
      sortSelect.addEventListener("change", () => {
        state.groupSort = GROUP_SORT_LABELS[sortSelect.value] ? sortSelect.value : "browse";
        syncCatalogueHash();
        fetchGroupsPage({ append: false });
      });
    }

    input.addEventListener("input", () => {
      state.query = input.value;
      syncCatalogueHash();
      const clear = $(".search-clear");
      if (clear) clear.hidden = !state.query;
      updateCatalogueResults();
      queueGroupReload();
      scheduleProductSearch(state.query);
    });

    input.addEventListener("keydown", (event) => {
      if (event.key === "Escape" && state.query) {
        event.stopPropagation();
        state.query = "";
        syncCatalogueHash();
        input.value = "";
        const clear = $(".search-clear");
        if (clear) clear.hidden = true;
        updateCatalogueResults();
        queueGroupReload(0);
        scheduleProductSearch("");
      }
    });
  }

  // ── Item detail dialog ──────────────────────────────────────────────────
  function listToggleLabel(slug) {
    const inList = isInList(slug);
    return inList ? `${icon("check")} In my list` : `${icon("plus")} Add to my list`;
  }

  function updateListToggleButtons(slug) {
    const inList = isInList(slug);
    $$("[data-action='toggle-list']").forEach((button) => {
      if (button.getAttribute("data-slug") !== slug) return;
      button.classList.toggle("btn-ink", inList);
      button.classList.toggle("btn-outline", !inList);
      button.setAttribute("aria-pressed", String(inList));
      button.innerHTML = listToggleLabel(slug);
    });
  }

  function variantChipsMarkup(offer) {
    const values = [];
    const seen = new Set();
    for (const [key, label] of Object.entries(VARIANT_LABELS)) {
      if (key === "style") continue;
      for (const value of variantValues(offer, key)) {
        const text = `${label}: ${titleCase(value)}`;
        if (!seen.has(text)) {
          seen.add(text);
          values.push(`<span class="badge badge--variant">${esc(text)}</span>`);
        }
      }
    }
    return values.join("");
  }

  function offerCardMarkup(offer, cheapestId, bestLabel = "Best unit price") {
    const color = retailerColor(offer.retailer_id);
    const fresh = isFreshOffer(offer);
    const best = Boolean(cheapestId && offer.public_id === cheapestId);
    const isSimilar = !cheapestId && !best && offer.confidence != null && Number(offer.confidence) < 0.75;
    const store = retailerName(offer.retailer_id, offer.retailer_name);
    const freshness = ["fresh", "stale", "expired", "unavailable"].includes(offer.freshness)
      ? offer.freshness
      : "unavailable";
    const packBits = [];
    if (offer.brand) packBits.push(offer.brand);
    const packSize = formatPackSize(offer, offer.name);
    if (packSize) packBits.push(packSize);

    const chips = [];
    if (best) {
      chips.push(`<span class="badge badge--best">${esc(bestLabel)}</span>`);
    }
    if (offer.offer_kind === "promotion") {
      chips.push(`<span class="badge badge--promo">${esc(offer.promotion_label || offer.promotion_type || "Special")}</span>`);
    }
    if (offer.multibuy_quantity && offer.multibuy_total_cents) {
      chips.push(`<span class="badge badge--multibuy">${esc(offer.multibuy_quantity)} for ${money(offer.multibuy_total_cents)}</span>`);
    }
    const statsBadge = offerStats30dBadge(offer);
    if (statsBadge) chips.push(statsBadge);
    if (offer.availability && offer.availability !== "in_stock" && offer.availability !== "unavailable") {
      chips.push(`<span class="badge badge--unavailable">${esc(titleCase(offer.availability))}</span>`);
    }
    if (isSimilar) {
      chips.push(`<span class="badge badge--similar">Similar · ${Math.round(Number(offer.confidence) * 100)}%</span>`);
    }
    if (offer.freshness_tier === "catalogue") {
      chips.push(
        offer.is_comparable === false
          ? '<span class="badge badge--similar">Catalogue snapshot &gt;7d · not compared</span>'
          : '<span class="badge badge--similar">Catalogue snapshot</span>'
      );
    }
    const variantChips = variantChipsMarkup(offer);

    const url = safeExternalUrl(offer.product_url);
    const link = url
      ? `<a class="offer-link" href="${esc(url)}" target="_blank" rel="noopener noreferrer">View at ${esc(store)} ${icon("external")}</a>`
      : "";
    const source = offer.source_type === "manual" ? "Manual entry" : "Retailer page";
    const regular =
      offer.regular_price_cents && offer.regular_price_cents > offer.price_cents
        ? `<span class="offer-was">was ${money(offer.regular_price_cents)}</span>`
        : "";
    const focused = Boolean(state.focusOfferId && offer.public_id === state.focusOfferId);
    const offerThumb = imageFrameMarkup(offer.image_url, {
      className: "offer-thumb",
      imgClass: "offer-thumb__image",
      fallback: "🛒"
    });
    return `<li class="offer-row ${fresh ? "" : "is-muted"} ${best ? "is-best" : ""} ${focused ? "is-focused" : ""}" data-offer-id="${esc(offer.public_id)}" style="--store-color:${color}">
      <div class="offer-row__main">
        ${offerThumb}
        <div class="offer-row__text">
          <div class="offer-row__meta">
            <span class="store-name"><i class="store-dot" aria-hidden="true"></i>${esc(store)}</span>
            ${fresh ? "" : `<span class="freshness-pill freshness-pill--${freshness}">${esc(freshnessLabel(offer.freshness))}</span>`}
            <span class="offer-row__checked">checked ${timeAgoEl(offer.last_checked_at || offer.observed_at)}</span>
          </div>
          <div class="offer-row__name">${esc(offer.name)}${packBits.length ? `<span>${esc(packBits.join(" · "))}</span>` : ""}</div>
          ${chips.length || variantChips ? `<div class="offer-row__chips">${chips.join("")}${variantChips}</div>` : ""}
        </div>
      </div>
      <div class="offer-row__price">
        <strong>${money(offer.price_cents)}</strong>
        <span>${money(offer.unit_price_cents)} / ${esc(offer.base_unit)}</span>
        ${regular}
      </div>
      <div class="offer-row__foot">
        <span class="offer-provenance">${esc(source)} · ${esc(offer.location_name || "Catalogue")} · ${esc(offer.store_context || "catalogue")}</span>
        ${link}
      </div>
    </li>`;
  }

  function offersMarkup(data) {
    const offers = Array.isArray(data?.offers) ? data.offers.slice() : [];
    const similar = Array.isArray(data?.similar) ? data.similar.slice() : [];
    if (!offers.length && !similar.length) {
      return `<div class="inline-empty inline-empty--compact">
        <span class="inline-empty__art" aria-hidden="true">🧾</span>
        <h3>No offers recorded yet.</h3>
        <p>This group has retailer products, but no current price snapshot. The next successful ingestion will fill this in.</p>
      </div>`;
    }

    const query = String(state.offerSearch || "");
    const store = state.offerStore || "all";
    const sortMode = OFFER_SORT_LABELS[state.offerSort] ? state.offerSort : "unit";
    const sortLabel = OFFER_SORT_LABELS[sortMode];
    const variantFilters = state.variantFilters || {};
    const activeVariantFilters = Object.entries(variantFilters).filter(([, value]) => Boolean(value));
    const filters = { query, store, variantFilters };
    const hasActiveFilters = Boolean(query.trim()) || store !== "all" || activeVariantFilters.length > 0;
    const facetBase = offers.length ? offers : similar;
    const storeCounts = sheetStoreCounts(facetBase, { query, variantFilters });
    const storeIdSet = new Set(facetBase.map((offer) => offer?.retailer_id).filter(Boolean));
    if (store !== "all") storeIdSet.add(store);
    const storeIds = [...storeIdSet].sort(
      (a, b) => retailerRank(a) - retailerRank(b) || a.localeCompare(b)
    );
    const totalMatches = [...storeCounts.values()].reduce((sum, count) => sum + count, 0);
    const storeChipMarkup = storeIds
      .map((id) => {
        const count = storeCounts.get(id) || 0;
        const selected = store === id;
        return `<button type="button" class="offer-chip ${selected ? "is-active" : ""}" data-action="filter-offer-store" data-value="${esc(id)}" aria-pressed="${selected}">${esc(retailerName(id))}<span>${count}</span></button>`;
      })
      .join("");
    const facets = sheetVariantFacets(facetBase, { query, store });
    const facetChipMarkup = facets
      .map((facet) => {
        const values = facet.values
          .map(([value, count]) => {
            const selected = variantFilters[facet.key] === value;
            return `<button type="button" class="offer-chip ${selected ? "is-active" : ""}" data-action="filter-variant" data-key="${esc(facet.key)}" data-value="${esc(value)}" aria-pressed="${selected}">${esc(titleCase(value))}<span>${count}</span></button>`;
          })
          .join("");
        return `<span class="offer-chip-sep" aria-hidden="true"></span><span class="offer-chip-label">${esc(facet.label)}</span>${values}`;
      })
      .join("");
    const totalItems = offers.length + similar.length;
    const toolbar = `<div class="offer-toolbar">
      <div class="offer-toolbar__row">
        <label class="offer-search">
          <span class="sr-only">Search offers in this group</span>
          ${icon("search")}
          <input type="search" data-offer-search value="${esc(query)}" placeholder="Search ${totalItems} offers…" autocomplete="off" spellcheck="false">
        </label>
        <label class="offer-sort">
          <span class="sr-only">Sort offers</span>
          <select data-offer-sort aria-label="Sort offers">
            ${Object.entries(OFFER_SORT_LABELS)
              .map(
                ([value, label]) =>
                  `<option value="${value}" ${sortMode === value ? "selected" : ""}>Sort: ${esc(label)}</option>`
              )
              .join("")}
          </select>
        </label>
      </div>
      <div class="offer-chip-row" role="group" aria-label="Filter offers by store or variant">
        <button type="button" class="offer-chip ${store === "all" ? "is-active" : ""}" data-action="filter-offer-store" data-value="all" aria-pressed="${store === "all"}">All stores<span>${totalMatches}</span></button>
        ${storeChipMarkup}
        ${facetChipMarkup}
        ${hasActiveFilters ? '<button type="button" class="offer-clear" data-action="clear-offer-filters">Clear filters</button>' : ""}
      </div>
    </div>`;

    const filteredOffers = offers.filter((offer) => offerMatchesSheetFilters(offer, filters));
    const filteredSimilar = similar.filter((offer) => offerMatchesSheetFilters(offer, filters));
    if (!filteredOffers.length && !filteredSimilar.length) {
      return `${toolbar}
        <div class="inline-empty inline-empty--compact">
          <span class="inline-empty__art" aria-hidden="true">🧺</span>
          <h3>No offers match these filters.</h3>
          <p>Try a different search, store or variant, or clear the filters to see everything in this group.</p>
          <button type="button" class="btn btn-outline btn-compact" data-action="clear-offer-filters">Clear filters</button>
        </div>`;
    }

    const statsRow = stats30dRowMarkup(data?.stats_30d, {
      basis: "unit_price",
      unit: offers[0]?.base_unit || similar[0]?.base_unit || ""
    });
    const picks = sheetTopPicks(offers, filters, sortMode);
    const topPicksMarkup = picks.visible && picks.best
      ? (() => {
          const byStore = picks.byStore.length > 1
            ? `<div class="store-picks" aria-label="Cheapest by store">
                <span class="store-picks__label">Cheapest by store</span>
                ${picks.byStore
                  .map((offer) => {
                    const storeName = retailerName(offer.retailer_id, offer.retailer_name);
                    return `<span class="store-pick" title="${esc(offer.name)} · ${money(offer.price_cents)}"><i class="store-dot" style="--store-color:${retailerColor(offer.retailer_id)}" aria-hidden="true"></i>${esc(storeName)} <strong>${money(offer.unit_price_cents)}/${esc(offer.base_unit)}</strong></span>`;
                  })
                  .join("")}
              </div>`
            : "";
          return `<section class="top-picks" aria-label="Top picks">
            <div class="offers-head offers-head--picks">
              <h3>Top picks</h3>
              <span class="micro">Best value first · ${picks.total} fresh comparable</span>
            </div>
            <ul class="offers-list offers-list--compact">
              ${offerCardMarkup(picks.best, picks.best.public_id, "Best overall")}
            </ul>
            ${byStore}
          </section>`;
        })()
      : "";

    const sorted = sortSheetOffers(filteredOffers, sortMode);
    const cheapest = filteredOffers.filter(isComparableOffer).sort(compareOffers)[0] || null;
    const cheapestId = cheapest ? cheapest.public_id : null;
    const effectiveLimit = focusWindowLimit(sorted, state.offerLimit || OFFER_INITIAL_LIMIT, state.focusOfferId);
    const windowed = windowOffers(sorted, effectiveLimit);
    const sortNote =
      sortMode === "pack" ? "ranked by pack price" : sortMode === "store" ? "grouped by store" : "ranked by unit price";
    let comparableMarkup = "";
    if (sorted.length) {
      const moreMarkup = windowed.hasMore
        ? `<div class="offers-more">
            <button type="button" class="btn btn-outline btn-compact" data-action="show-more-offers">Show ${Math.min(OFFER_PAGE_STEP, windowed.total - windowed.showing)} more offers</button>
            <small>Showing ${windowed.showing} → ${Math.min(windowed.showing + OFFER_PAGE_STEP, windowed.total)} of ${windowed.total}</small>
          </div>`
        : "";
      comparableMarkup = `<div class="offers-head offers-head--all">
          <h3>All offers</h3>
          <span class="micro" aria-live="polite">Showing ${windowed.showing} of ${windowed.total}${hasActiveFilters ? " matching" : ""} · ${sortNote}</span>
        </div>
        <ul class="offers-list offers-list--compact">
          ${windowed.visible.map((offer) => offerCardMarkup(offer, cheapestId)).join("")}
        </ul>${moreMarkup}`;
    } else {
      comparableMarkup = `<div class="inline-empty inline-empty--compact">
          <span class="inline-empty__art" aria-hidden="true">🧪</span>
          <h3>${hasActiveFilters ? "No comparable offers match these filters." : "No high-confidence equivalents yet."}</h3>
          <p>Products below are similar, but not confirmed as the same item, so they are left out of price comparisons.</p>
        </div>`;
    }

    const similarSorted = sortSheetOffers(filteredSimilar, "unit");
    const similarAutoCondition = shouldAutoOpenSimilar({
      hasActiveFilters,
      comparableCount: sorted.length,
      similarCount: similarSorted.length,
      dismissed: false
    });
    const similarExpanded = similarAutoCondition ? !state.similarAutoDismissed : state.similarOpen;
    const similarHeading = hasActiveFilters
      ? "Similar products matching your filters"
      : "Similar products";
    const similarWindow = windowOffers(similarSorted, state.similarLimit || OFFER_INITIAL_LIMIT);
    const similarMore = similarWindow.hasMore
      ? `<div class="offers-more">
          <button type="button" class="btn btn-outline btn-compact" data-action="show-more-similar">Show ${Math.min(OFFER_PAGE_STEP, similarWindow.total - similarWindow.showing)} more similar products</button>
          <small>Showing ${similarWindow.showing} → ${Math.min(similarWindow.showing + OFFER_PAGE_STEP, similarWindow.total)} of ${similarWindow.total}</small>
        </div>`
      : "";
    const similarMarkup = similarSorted.length
      ? `<div class="similar-block">
          <button type="button" class="similar-toggle" data-action="toggle-similar" data-auto-open="${similarAutoCondition ? "true" : "false"}" aria-expanded="${similarExpanded ? "true" : "false"}">
            <span aria-live="polite">${similarExpanded ? "▾" : "▸"} ${similarHeading} (${similarSorted.length})</span>
            <span class="micro">Lower confidence · not compared as equivalent</span>
          </button>
          ${
            similarExpanded
              ? `<ul class="offers-list offers-list--compact offers-list--similar">
                  ${similarWindow.visible.map((offer) => offerCardMarkup(offer, null)).join("")}
                </ul>${similarMore}`
              : ""
          }
        </div>`
      : "";
    return `${toolbar}${statsRow}${topPicksMarkup}${comparableMarkup}${similarMarkup}
      <p class="sheet-footnote">${icon("info")} Comparable offers are ranked by unit price, then pack price (or the sort you choose). Lower-confidence products are shown as similar only and never used for the cheapest price. Catalogue observations are not guaranteed shelf prices or stock. <button type="button" class="text-link price-help-trigger" data-action="open-price-help">How to read a price</button></p>`;
  }

  function resetOfferSheetState() {
    state.variantFilters = {};
    state.offerSearch = "";
    state.offerStore = "all";
    state.offerSort = "unit";
    state.offerLimit = OFFER_INITIAL_LIMIT;
    state.similarLimit = OFFER_INITIAL_LIMIT;
    state.similarOpen = false;
    state.similarAutoDismissed = false;
    state.focusOfferId = null;
    state.focusOfferScrolled = false;
  }

  function focusSheetControl(selector, match = null) {
    if (!els.itemDialogContent) return false;
    const nodes = $$(selector, els.itemDialogContent);
    const target = match
      ? nodes.find((node) =>
          Object.entries(match).every(([key, value]) => node.getAttribute(key) === value)
        )
      : nodes[0];
    if (!target) return false;
    target.focus();
    return true;
  }

  function scrollFocusedOfferIntoView() {
    if (!state.focusOfferId || state.focusOfferScrolled || !els.itemDialogContent) return;
    if (!els.itemDialogContent.querySelector(".offer-row.is-focused")) return;
    state.focusOfferScrolled = true;
    const scroll = () => {
      const node = els.itemDialogContent?.querySelector(".offer-row.is-focused");
      if (node && typeof node.scrollIntoView === "function") {
        node.scrollIntoView({ block: "center" });
      }
    };
    if (typeof requestAnimationFrame === "function") requestAnimationFrame(scroll);
    else scroll();
  }

  function renderItemDialogBody(slug) {
    if (!els.itemDialogContent) return;
    const item = getItem(slug);
    const sheetInner = els.itemDialogContent.closest(".sheet-inner");
    const sameSlug = els.itemDialogContent.dataset.renderedSlug === slug;
    const keepScroll = sameSlug && sheetInner ? sheetInner.scrollTop : 0;
    if (!item) {
      document.title = "Item not found — cheapchop";
      els.itemDialogContent.innerHTML = `<div class="inline-empty">
        <span class="inline-empty__art" aria-hidden="true">🧭</span>
        <h2 id="item-dialog-title">Item not found</h2>
        <p>There is no product group with the slug <code>${esc(slug)}</code> in this catalogue.</p>
        <button type="button" class="btn btn-ink" data-action="close-item-dialog">Back to the catalogue</button>
      </div>`;
      els.itemDialogContent.dataset.renderedSlug = "";
      return;
    }

    document.title = `${item.name} — cheapchop`;
    const comparable = Number(item.offer_count ?? item.mapped_offer_count) || 0;
    const similar = Number(item.similar_count) || 0;
    const mapped = comparable + similar;
    const inList = isInList(slug);
    const emoji = EMOJI[item.slug] || "🛒";
    const cached = state.priceCache.get(slug);

    let body = "";
    if (mapped === 0) {
      body = `<div class="inline-empty inline-empty--compact">
        <span class="inline-empty__art" aria-hidden="true">🧺</span>
        <h3>No retailer offers for this group yet.</h3>
        <p>Products without a measurable pack size or matching category stay searchable as individual retailer products, but are not grouped for comparison.</p>
      </div>`;
    } else if (!cached || cached.status === "loading") {
      body = `<div class="loading-card loading-card--inline"><span class="spinner" aria-hidden="true"></span><p>Checking fresh offers…</p></div>`;
    } else if (cached.status === "error") {
      body = `<div class="inline-empty inline-empty--compact">
        <span class="inline-empty__art" aria-hidden="true">📡</span>
        <h3>Couldn’t load offers.</h3>
        <p>${esc(cached.message)}</p>
        <div class="inline-empty__actions">
          <button type="button" class="btn btn-outline" data-action="retry-item-price" data-slug="${esc(slug)}">${icon("refresh")} Try again</button>
        </div>
      </div>`;
    } else {
      body = offersMarkup(cached.data);
    }

    const watching = watchFor(slug);
    const watchButton = `<button type="button" class="btn btn-outline" data-action="watch-item" data-slug="${esc(slug)}" data-name="${esc(item.name)}">${watching ? `Watching ≤ ${money(watching.targetCents)}` : "Watch price"}</button>`;
    const unitSelector = unitVariantSelectorMarkup(item, slug);
    const dialogImage =
      item.cheapest?.image_url ||
      (cached?.data?.offers || []).find((offer) => safeExternalUrl(offer.image_url))?.image_url ||
      "";
    const sheetArt = imageFrameMarkup(dialogImage, {
      className: "item-sheet-art",
      imgClass: "item-sheet-img",
      fallback: emoji
    });
    els.itemDialogContent.innerHTML = `<div class="item-sheet-head">
        ${sheetArt}
        <div class="item-sheet-intro">
          <p class="eyebrow">${esc(categoryLabel(item.category))} · compared per ${esc(item.default_unit)}</p>
          <h2 id="item-dialog-title">${esc(item.name)}</h2>
          <p class="sheet-lead">${comparable
            ? `${plural(comparable, "comparable offer")}${similar ? ` plus ${plural(similar, "similar product")} shown separately` : ""}. Fresh offers are ranked by unit price; older offers stay visible for reference.`
            : similar
              ? `${plural(similar, "similar product")} found, but confidence is too low to treat them as equivalent. They are listed for reference only.`
              : "This product group has no retailer offers yet."}</p>
          ${unitSelector}
          <div class="item-sheet-actions">
            <button type="button" class="btn ${inList ? "btn-ink" : "btn-outline"}" data-action="toggle-list" data-slug="${esc(slug)}" aria-pressed="${inList}">${listToggleLabel(slug)}</button>
            ${watchButton}
            <button type="button" class="btn btn-outline" data-action="share-link" data-share-title="${esc(item.name)}">Share</button>
          </div>
        </div>
      </div>
      ${body}`;
    els.itemDialogContent.dataset.renderedSlug = slug;
    if (sheetInner) sheetInner.scrollTop = keepScroll;
    scrollFocusedOfferIntoView();
  }

  async function openItemDialog(slug) {
    const pending = state.pendingSheetContext;
    state.pendingSheetContext = null;
    const reopening = els.itemDialog && !els.itemDialog.open;
    if (reopening || (state.currentItemSlug && state.currentItemSlug !== slug)) {
      resetOfferSheetState();
    }
    if (pending && pending.slug === slug) {
      resetOfferSheetState();
      state.offerStore = pending.store || "all";
      state.focusOfferId = pending.offerId || null;
      state.focusOfferScrolled = false;
    }
    state.currentItemSlug = slug;
    if (!els.itemDialog.open) {
      els.itemDialog.showModal();
      document.documentElement.classList.add("modal-open");
    }
    if (!getItem(slug)) {
      els.itemDialogContent.innerHTML = `<div class="loading-card loading-card--inline"><span class="spinner" aria-hidden="true"></span><p>Checking fresh offers…</p></div>`;
      try {
        const data = await api(`/v1/groups/${encodeURIComponent(slug)}/prices`);
        if (state.currentItemSlug !== slug) return;
        const group = data?.group;
        if (!group) throw new ApiError("That product group could not be found.", { status: 404 });
        state.dialogItems.set(slug, normalizeGroup(group));
        state.priceCache.set(slug, { status: "ready", data });
        state.pricePromises.delete(slug);
        mergeUnitVariantsFromPriceData(slug, data);
      } catch (error) {
        if (state.currentItemSlug !== slug) return;
        els.itemDialogContent.innerHTML = `<div class="inline-empty">
          <span class="inline-empty__art" aria-hidden="true">🧭</span>
          <h2 id="item-dialog-title">Group unavailable</h2>
          <p>${esc(errorMessage(error))}</p>
          <button type="button" class="btn btn-ink" data-action="close-item-dialog">Close</button>
        </div>`;
        return;
      }
    }
    renderItemDialogBody(slug);
    const item = getItem(slug);
    const totalOffers = item
      ? (Number(item.offer_count ?? item.mapped_offer_count) || 0) + (Number(item.similar_count) || 0)
      : 0;
    if (item && totalOffers > 0) {
      const cached = state.priceCache.get(slug);
      if (!cached || cached.status === "idle") ensurePrice(slug);
    }
  }

  function selectUnitVariant(slug) {
    if (!slug || slug === state.currentItemSlug) return;
    state.variantFilters = {};
    resetOfferSheetState();
    const hash = `#/item/${encodeURIComponent(slug)}`;
    if (location.hash !== hash) {
      try {
        history.replaceState(history.state, "", hash);
      } catch {
        location.hash = hash;
        return;
      }
    }
    state.route = parseRoute();
    openItemDialog(slug);
  }

  function historySparklineMarkup(points, baseUnit) {
    const usable = (points || [])
      .filter((point) => Number.isFinite(Number(point.unit_price_cents)))
      .map((point) => ({
        at: point.observed_at,
        value: Number(point.unit_price_cents),
        label: point.promotion_label || point.promotion_type || ""
      }));
    if (usable.length < 2) {
      return `<p class="micro">Not enough price history yet${usable.length === 1 ? " — one observation recorded." : "."}</p>`;
    }
    const width = 520;
    const height = 120;
    const padX = 12;
    const padY = 14;
    const values = usable.map((point) => point.value);
    const min = Math.min(...values);
    const max = Math.max(...values);
    const span = max - min || 1;
    const coords = usable.map((point, index) => {
      const x = padX + (index / (usable.length - 1)) * (width - padX * 2);
      const y = height - padY - ((point.value - min) / span) * (height - padY * 2);
      return `${x.toFixed(1)},${y.toFixed(1)}`;
    });
    return `<div class="history-chart" aria-label="Price history chart">
      <svg viewBox="0 0 ${width} ${height}" role="img" aria-label="Unit price history">
        <polyline fill="none" stroke="var(--accent)" stroke-width="3" stroke-linejoin="round" stroke-linecap="round" points="${coords.join(" ")}"></polyline>
      </svg>
      <div class="history-chart__meta">
        <span>${usable.length} observations · last 6 months</span>
        <span>Low ${money(Math.round(min))}/${esc(baseUnit || "unit")} · High ${money(Math.round(max))}/${esc(baseUnit || "unit")}</span>
      </div>
    </div>`;
  }

  async function renderProductDialogBody(publicId) {
    if (!els.itemDialogContent) return;
    state.currentProductId = publicId;
    document.title = "Retailer product — cheapchop";
    els.itemDialogContent.innerHTML = `<div class="loading-card loading-card--inline"><span class="spinner" aria-hidden="true"></span><p>Loading product details…</p></div>`;
    let detail;
    let history;
    try {
      const [detailResult, historyResult] = await Promise.all([
        api(`/v1/products/${encodeURIComponent(publicId)}`),
        api(`/v1/products/${encodeURIComponent(publicId)}/history?days=180`)
      ]);
      detail = detailResult;
      history = historyResult;
    } catch (error) {
      els.itemDialogContent.innerHTML = `<div class="inline-empty">
        <span class="inline-empty__art" aria-hidden="true">🧾</span>
        <h2 id="item-dialog-title">Product unavailable</h2>
        <p>${esc(errorMessage(error))}</p>
        <button type="button" class="btn btn-ink" data-action="close-item-dialog">Back to the catalogue</button>
      </div>`;
      return;
    }
    document.title = `${detail.name} — cheapchop`;
    const current = detail.current;
    const fresh = current && current.freshness === "fresh";
    const store = retailerName(detail.retailer_id, detail.retailer_name);
    const external = safeExternalUrl(detail.product_url);
    const detailArt = imageFrameMarkup(detail.image_url, {
      className: "item-sheet-art",
      imgClass: "item-sheet-img",
      fallback: "🧾"
    });
    const watchSlug = detail.group_slug || null;
    const watching = watchSlug ? watchFor(watchSlug) : null;
    const lifecycle = detail.lifecycle_status || "active";
    const lifecycleBadge = lifecycle !== "active"
      ? `<span class="badge badge--unavailable">${esc(titleCase(lifecycle))}${detail.removal_reason ? ` · ${esc(detail.removal_reason)}` : ""}</span>`
      : "";
    const tierNote = current?.freshness_tier === "catalogue"
      ? (current.is_comparable === false
          ? "Catalogue snapshot older than 7 days · shown for reference, excluded from cheapest comparisons"
          : "Catalogue snapshot (bulk browse) · within 7-day comparison window")
      : "Tracked offer · refreshed on the short tracked-item cadence";
    const priceMarkup = current
      ? `<div class="product-detail__price">
          <strong>${money(current.price_cents)}</strong>
          <span>${esc(freshnessLabel(current.freshness))} · ${esc(tierNote)}</span>
        </div>`
      : `<p class="micro">No current price recorded.</p>`;
    const groupActions = detail.group_slug
      ? `${getItem(detail.group_slug) ? `<button type="button" class="btn btn-outline" data-action="open-item" data-slug="${esc(detail.group_slug)}" data-store="${esc(detail.retailer_id)}" data-offer-id="${esc(detail.public_id)}">View group</button>` : ""}
         <button type="button" class="btn btn-outline" data-action="watch-item" data-slug="${esc(detail.group_slug)}" data-name="${esc(detail.group_name || detail.name)}">${watching ? `Watching ≤ ${money(watching.targetCents)}` : "Watch price"}</button>`
      : "";
    const packSize = formatPackSize(detail, detail.name);
    const detailMeta = [detail.brand, packSize].filter(Boolean).join(" · ");
    const productStats = stats30dRowMarkup(history?.stats_30d, {
      basis: "pack_price",
      currentCents: current?.price_cents
    });
    els.itemDialogContent.innerHTML = `<div class="item-sheet-head">
        ${detailArt}
        <div class="item-sheet-intro">
          <p class="eyebrow">${esc(store)} · ${esc(detail.external_sku)}</p>
          <h2 id="item-dialog-title">${esc(detail.name)}</h2>
          <p class="sheet-lead">${detailMeta ? `${esc(detailMeta)} · ` : ""}${detail.group_name ? `Group: ${esc(detail.group_name)}` : "Not yet grouped"} ${lifecycleBadge}</p>
          <div class="item-sheet-actions">
            ${external ? `<a class="btn btn-ink" href="${esc(external)}" target="_blank" rel="noopener noreferrer">View at ${esc(store)} ${icon("external")}</a>` : ""}
            ${groupActions}
            <button type="button" class="btn btn-outline" data-action="share-link" data-share-title="${esc(detail.name)}">Share</button>
          </div>
        </div>
      </div>
      <div class="product-detail">
        ${priceMarkup}
        ${productStats}
        <h3>Price history</h3>
        ${historySparklineMarkup(history.points || [], history.points?.[0]?.base_unit)}
        <p class="sheet-footnote">${icon("info")} Unit prices are normalised from recorded pack sizes. Lifecycle: ${esc(lifecycle)}${detail.missing_since ? ` since ${esc(absoluteTime(detail.missing_since))}` : ""}. Catalogue observations are not guaranteed shelf prices or stock. <button type="button" class="text-link price-help-trigger" data-action="open-price-help">How to read a price</button></p>
      </div>`;
  }

  function openProductDialog(publicId) {
    state.currentProductId = publicId;
    if (!els.itemDialog.open) {
      els.itemDialog.showModal();
      document.documentElement.classList.add("modal-open");
    }
    renderProductDialogBody(publicId);
  }

  function closeItemDialogSilently() {
    if (!els.itemDialog.open) return;
    state.suppressItemDialogClose = true;
    els.itemDialog.close();
  }

  // ── List / comparison view ──────────────────────────────────────────────
  function currentListKey() {
    return state.list
      .map((entry) => entry.slug)
      .sort()
      .join(",");
  }

  function bestOfferForRetailer(record, retailerId) {
    return record.offersByRetailer.get(retailerId) || null;
  }

  function makePlan(kind, label, picks) {
    const groupsByStore = new Map();
    let total = 0;
    for (const { record, offer } of picks) {
      const quantity = clampListQuantity(record.quantity);
      const cost = offerCostForQuantity(offer, quantity);
      total += cost.totalCents;
      if (!groupsByStore.has(offer.retailer_id)) groupsByStore.set(offer.retailer_id, []);
      groupsByStore.get(offer.retailer_id).push({ item: record.item, offer, quantity, cost });
    }
    const storeIds = [...groupsByStore.keys()].sort(
      (a, b) => retailerRank(a) - retailerRank(b) || a.localeCompare(b)
    );
    const groups = storeIds.map((retailerId) => {
      const items = groupsByStore.get(retailerId);
      return {
        retailerId,
        name: retailerName(retailerId, items[0]?.offer?.retailer_name),
        color: retailerColor(retailerId),
        items,
        subtotal: items.reduce((sum, entry) => sum + entry.cost.totalCents, 0)
      };
    });
    return { kind, label, total, groups, storeIds };
  }

  function buildListModel(data) {
    const comparisons = Array.isArray(data?.comparisons) ? data.comparisons : [];
    const records = [];
    const missing = [];
    const seen = new Set();

    for (const result of comparisons) {
      const item = result.item || { slug: "", name: "Unknown item", category: "other" };
      const slug = item.slug;
      const quantity = listQuantity(slug);
      const offersByRetailer = new Map();
      for (const offer of result.offers || []) {
        if (!isComparableOffer(offer)) continue;
        const existing = offersByRetailer.get(offer.retailer_id);
        if (!existing || compareOffersForQuantity(offer, existing, quantity) < 0) {
          offersByRetailer.set(offer.retailer_id, offer);
        }
      }
      // List estimates buy the requested quantity of each item, so pick the lowest
      // total pack spend at that quantity (bundle prices included when cheaper).
      // Item detail still ranks by unit price to show best value per kg/L/each.
      const cheapest =
        [...offersByRetailer.values()].sort((a, b) => compareOffersForQuantity(a, b, quantity))[0] || null;
      const record = {
        item,
        quantity,
        cheapest,
        offersByRetailer,
        loadError: result.load_error || null
      };
      records.push(record);
      seen.add(slug);
      if (!cheapest) missing.push(record);
    }

    for (const entry of state.list) {
      const slug = entry?.slug;
      if (!slug || seen.has(slug)) continue;
      const item = getItem(slug) || { slug, name: titleCase(slug), category: "other" };
      missing.push({
        item,
        quantity: clampListQuantity(entry.quantity),
        cheapest: null,
        offersByRetailer: new Map(),
        loadError: null
      });
    }

    const priced = records.filter((record) => Boolean(record.cheapest));
    const storeSet = new Set();
    for (const record of priced) {
      for (const storeId of record.offersByRetailer.keys()) storeSet.add(storeId);
    }
    const allStores = [...storeSet].sort(
      (a, b) => retailerRank(a) - retailerRank(b) || a.localeCompare(b)
    );

    let split = null;
    let one = null;
    let smart = null;

    if (priced.length) {
      split = makePlan(
        "split",
        "Cheapest split",
        priced.map((record) => ({ record, offer: record.cheapest }))
      );

      const oneCandidates = [];
      for (const storeId of allStores) {
        const picks = priced.map((record) => ({
          record,
          offer: bestOfferForRetailer(record, storeId)
        }));
        if (picks.every((pick) => Boolean(pick.offer))) {
          oneCandidates.push({
            storeId,
            picks,
            total: picks.reduce(
              (sum, p) => sum + offerCostForQuantity(p.offer, p.record.quantity).totalCents,
              0
            )
          });
        }
      }
      oneCandidates.sort(
        (a, b) => a.total - b.total || retailerRank(a.storeId) - retailerRank(b.storeId)
      );
      if (oneCandidates.length) {
        one = makePlan("one", "Best one stop", oneCandidates[0].picks);
      }

      const pairCandidates = [];
      for (let i = 0; i < allStores.length; i += 1) {
        for (let j = i + 1; j < allStores.length; j += 1) {
          const a = allStores[i];
          const b = allStores[j];
          const picks = [];
          let valid = true;
          for (const record of priced) {
            const offerA = bestOfferForRetailer(record, a);
            const offerB = bestOfferForRetailer(record, b);
            let chosen = null;
            if (offerA && offerB) {
              chosen = compareOffersForQuantity(offerA, offerB, record.quantity) <= 0 ? offerA : offerB;
            } else {
              chosen = offerA || offerB;
            }
            if (!chosen) {
              valid = false;
              break;
            }
            picks.push({ record, offer: chosen });
          }
          if (!valid) continue;
          const total = picks.reduce(
            (sum, p) => sum + offerCostForQuantity(p.offer, p.record.quantity).totalCents,
            0
          );
          const used = new Set(picks.map((pick) => pick.offer.retailer_id));
          pairCandidates.push({ picks, total, stops: used.size, a, b });
        }
      }
      if (!pairCandidates.length && oneCandidates.length) {
        // Only one store has offers at all; the one-stop plan is the best up-to-two-stop result.
        smart = { ...one, kind: "smart", label: "One stop covers it" };
      } else if (pairCandidates.length) {
        pairCandidates.sort(
          (x, y) => x.total - y.total || x.stops - y.stops || retailerRank(x.a) - retailerRank(y.a) || retailerRank(x.b) - retailerRank(y.b)
        );
        const best = pairCandidates[0];
        const plan = makePlan(
          "smart",
          best.stops <= 1 ? "One stop covers it" : "Best two stops",
          best.picks
        );
        smart = plan;
      }
    }

    return { records, missing, priced, plans: { smart, split, one } };
  }

  function activeListModel() {
    if (!state.compare || state.compare.status !== "ready") return null;
    if (state.compare.key !== currentListKey()) return null;
    return buildListModel(state.compare.data);
  }

  function ensureCompare() {
    if (state.currentView !== "list" || !state.list.length) return;
    const key = currentListKey();
    if (state.compare.key === key) {
      if (state.compare.status === "loading" || state.compare.status === "ready") return;
      if (state.compare.status === "error") return;
    }
    state.compare = { key, status: "loading", data: null, error: null };
    fetchCompare(key);
  }

  function fetchListGroupPrices(slug) {
    if (state.listPriceCache.has(slug)) {
      return Promise.resolve(state.listPriceCache.get(slug));
    }
    if (state.listPricePromises.has(slug)) {
      return state.listPricePromises.get(slug);
    }
    const cached = state.priceCache.get(slug);
    if (cached?.status === "ready" && cached.data) {
      state.listPriceCache.set(slug, cached.data);
      return Promise.resolve(cached.data);
    }
    const epoch = state.cacheEpoch;
    const promise = api(`/v1/groups/${encodeURIComponent(slug)}/prices`)
      .then((data) => {
        if (epoch === state.cacheEpoch) {
          state.listPriceCache.set(slug, data);
          mergeUnitVariantsFromPriceData(slug, data);
          if (!state.priceCache.has(slug) || state.priceCache.get(slug)?.status !== "ready") {
            state.priceCache.set(slug, { status: "ready", data });
            state.pricePromises.delete(slug);
          }
        }
        state.listPricePromises.delete(slug);
        return data;
      })
      .catch((error) => {
        state.listPricePromises.delete(slug);
        throw error;
      });
    state.listPricePromises.set(slug, promise);
    return promise;
  }

  function fetchCompare(key) {
    const requestedEntries = state.list.map((entry) => ({ slug: entry.slug }));
    state.compare = { key, status: "loading", data: null, error: null };
    Promise.allSettled(
      requestedEntries.map((entry) => fetchListGroupPrices(entry.slug))
    )
      .then((results) => {
        if (state.compare.key !== key) return;
        const comparisons = requestedEntries.map((entry, index) => {
          const fallbackItem = getItem(entry.slug) || {
            slug: entry.slug,
            name: titleCase(entry.slug),
            category: "other",
            default_unit: "each"
          };
          const result = results[index];
          if (!result || result.status !== "fulfilled") {
            return {
              item: fallbackItem,
              offers: [],
              cheapest: null,
              load_error: result ? errorMessage(result.reason) : "No price data"
            };
          }
          const data = result.value || {};
          const group = data.group && typeof data.group === "object" ? data.group : null;
          return {
            item: group ? { ...fallbackItem, ...group } : fallbackItem,
            offers: Array.isArray(data.offers) ? data.offers : [],
            cheapest: data.cheapest || null,
            load_error: null
          };
        });
        state.compare = { key, status: "ready", data: { comparisons }, error: null };
        if (state.currentView === "list" && state.route.name !== "item") {
          renderMain("list", { preserveScroll: true });
        }
      })
      .catch((error) => {
        if (state.compare.key !== key) return;
        state.compare = { key, status: "error", data: null, error: errorMessage(error) };
        if (state.currentView === "list" && state.route.name !== "item") {
          renderMain("list", { preserveScroll: true });
        }
      });
  }

  function planSavingsMarkup(plan, plans) {
    if (plan.kind === "one") {
      return '<span class="save-pill save-pill--neutral">Best single-store trolley</span>';
    }
    if (plans.one && plan.total < plans.one.total) {
      return `<span class="save-pill">Saves ${money(plans.one.total - plan.total)} vs best one-stop</span>`;
    }
    if (plans.one && plan.total === plans.one.total) {
      return '<span class="save-pill save-pill--neutral">Same total as best one-stop</span>';
    }
    if (plans.one) {
      return `<span class="save-pill save-pill--neutral">${money(plan.total - plans.one.total)} more than best one-stop</span>`;
    }
    return '<span class="save-pill save-pill--neutral">No single store covers every item</span>';
  }

  function quantityStepperMarkup(item, quantity) {
    const qty = clampListQuantity(quantity);
    const name = item?.name || item?.slug || "item";
    const slug = item?.slug || "";
    return `<div class="qty-stepper" role="group" aria-label="Quantity for ${esc(name)}">
      <button type="button" class="qty-step" data-action="decrement-list-quantity" data-slug="${esc(slug)}" aria-label="Decrease ${esc(name)} quantity" ${qty <= 1 ? "disabled" : ""}>−</button>
      <span class="qty-value" aria-label="Quantity ${qty}">${qty}</span>
      <button type="button" class="qty-step" data-action="increment-list-quantity" data-slug="${esc(slug)}" aria-label="Increase ${esc(name)} quantity" ${qty >= LIST_QUANTITY_MAX ? "disabled" : ""}>+</button>
    </div>`;
  }

  function planMarkup(plan, plans) {
    return `<div class="plan-summary">
        <div>
          <p class="eyebrow">${esc(plan.label)}</p>
          <div class="plan-total" aria-live="polite">${money(plan.total)}</div>
          <p class="plan-stops">${icon("basket")} ${plural(plan.groups.length, "stop")} · ${esc(plan.groups.map((group) => group.name).join(" + "))}</p>
        </div>
        <div class="plan-compare">
          ${planSavingsMarkup(plan, plans)}
          <span class="micro">Requested quantities · bundle prices applied where eligible · lowest pack price at each eligible stop</span>
        </div>
      </div>
      <div class="store-groups">
        ${plan.groups.map((group) => `<section class="store-group" style="--store-color:${group.color}" aria-label="${esc(group.name)} items">
          <header class="store-group__head">
            <span class="store-name store-name--large"><i class="store-dot" aria-hidden="true"></i>${esc(group.name)}</span>
            <span class="store-group__sum">${plural(group.items.length, "item")} · <strong>${money(group.subtotal)}</strong></span>
          </header>
          <ul class="store-items">
            ${group.items.map(({ item, offer, quantity, cost: entryCost }) => {
              const packSize = formatPackSize(offer, offer.name);
              const qty = clampListQuantity(quantity);
              const cost = entryCost || offerCostForQuantity(offer, qty);
              const bundleNote = offer.multibuy_quantity && offer.multibuy_total_cents
                ? ` · <span class="mini-tag mini-tag--bundle${cost.multibuyApplied ? " is-applied" : ""}">${esc(multibuyPlanNote(offer, cost))}</span>`
                : "";
              const unitLine = qty > 1 ? `${qty} × ${money(offer.price_cents)}` : money(offer.price_cents);
              return `<li class="store-item">
              <div class="store-item__main">
                <button type="button" class="store-item__name" data-action="open-item" data-slug="${esc(item.slug)}" data-store="${esc(group.retailerId)}" data-offer-id="${esc(offer.public_id)}">${esc(item.name)}</button>
                <span class="store-item__meta">${esc(offer.name)}${packSize ? ` · ${esc(packSize)}` : ""} · ${money(offer.unit_price_cents)}/${esc(offer.base_unit)} · qty ${qty}${offer.offer_kind === "promotion" ? ' · <span class="mini-tag">Special</span>' : ""}${bundleNote}</span>
              </div>
              <div class="store-item__side">
                <div class="store-item__pricing">
                  <span class="store-item__price">${money(cost.totalCents)}</span>
                  <span class="store-item__calc">${esc(unitLine)}${cost.multibuyApplied ? ` · ${money(cost.savingsCents)} saved` : ""}</span>
                </div>
                ${quantityStepperMarkup(item, qty)}
                <button type="button" class="icon-button icon-button--small" data-action="remove-from-list" data-slug="${esc(item.slug)}" aria-label="Remove ${esc(item.name)} from my list">${icon("close")}</button>
              </div>
            </li>`;
            }).join("")}
          </ul>
        </section>`).join("")}
      </div>`;
  }

  function missingMarkup(missing) {
    if (!missing.length) return "";
    return `<section class="unpriced-panel" aria-labelledby="unpriced-title">
      <div class="unpriced-head">
        <div>
          <p class="eyebrow">Needs a price check</p>
          <h3 id="unpriced-title">${plural(missing.length, "item")} without a fresh price</h3>
        </div>
        <p class="micro">These stay on your list, but are left out of the estimates until an offer is fresh.</p>
      </div>
      <ul class="unpriced-list">
        ${missing.map((record) => {
          const qty = clampListQuantity(record.quantity);
          const reason = record.loadError ? `Couldn’t load prices: ${record.loadError}` : "No fresh in-stock offer";
          return `<li>
          <button type="button" class="store-item__name" data-action="open-item" data-slug="${esc(record.item.slug)}">${esc(record.item.name)}</button>
          <span class="micro" title="${esc(reason)}">${esc(record.loadError ? "Couldn’t load prices" : "No fresh in-stock offer")}</span>
          ${quantityStepperMarkup(record.item, qty)}
          <button type="button" class="icon-button icon-button--small" data-action="remove-from-list" data-slug="${esc(record.item.slug)}" aria-label="Remove ${esc(record.item.name)} from my list">${icon("close")}</button>
        </li>`;
        }).join("")}
      </ul>
    </section>`;
  }

  function listResultsMarkup() {
    if (!state.list.length) {
      return `<div class="empty-state">
        <span class="empty-state__art" aria-hidden="true">🧺</span>
        <p class="eyebrow">Nothing in the basket yet</p>
        <h2>Build a shortlist from the catalogue.</h2>
        <p>Add ingredients you actually need. We’ll compare fresh comparable offers and show the cheapest split, best one-stop and best two-stop shop.</p>
        <a class="btn btn-ink" href="#/">${icon("arrow")} Browse the catalogue</a>
      </div>`;
    }

    const key = currentListKey();
    const compare = state.compare;
    if (!compare || compare.key !== key || compare.status === "loading" || compare.status === "idle") {
      return `<div class="loading-card"><span class="spinner" aria-hidden="true"></span><p>Comparing fresh prices for your list…</p></div>`;
    }
    if (compare.status === "error") {
      return `<div class="inline-empty">
        <span class="inline-empty__art" aria-hidden="true">📡</span>
        <h3>Couldn’t compare your list.</h3>
        <p>${esc(compare.error)}</p>
        <button type="button" class="btn btn-ink" data-action="retry-compare">${icon("refresh")} Try again</button>
      </div>`;
    }

    const model = activeListModel();
    state.lastListModel = model || null;
    if (!model) return "";

    const modeDefs = [
      { id: "smart", label: "Best mix", plan: model.plans.smart },
      { id: "split", label: "Cheapest split", plan: model.plans.split },
      { id: "one", label: "One stop", plan: model.plans.one }
    ];
    let mode = state.planMode;
    if (!model.plans[mode]) mode = ["smart", "split", "one"].find((id) => model.plans[id]) || "smart";
    state.planMode = mode;
    const plan = model.plans[mode] || null;

    if (!plan) {
      return `${missingMarkup(model.missing) || `<div class="inline-empty"><span class="inline-empty__art" aria-hidden="true">🧾</span><h3>No fresh prices yet.</h3><p>Every item on your list is missing a fresh comparable offer. Check back after the next ingestion.</p></div>`}`;
    }

    return `<div class="plan-tabs" role="group" aria-label="Shopping plan style">
        ${modeDefs.map((def) => `<button type="button" class="plan-tab ${def.id === mode ? "is-active" : ""}" data-plan-mode="${def.id}" aria-pressed="${def.id === mode}" ${def.plan ? "" : "disabled"} title="${def.plan ? "" : "Not available with the current fresh prices"}">${def.label}</button>`).join("")}
      </div>
      <p class="plan-help micro">Best mix uses up to two stores. Cheapest split picks the lowest pack cost per item. One stop keeps everything at a single store.</p>
      ${planMarkup(plan, model.plans)}
      ${missingMarkup(model.missing)}
      <p class="list-footnote">${icon("info")} Estimate reflects requested quantities and applies bundle prices where eligible, picking the lowest pack price at each eligible store; unit prices show pack value. Prices are not guaranteed shelf prices or stock. <button type="button" class="text-link price-help-trigger" data-action="open-price-help">How to read a price</button></p>`;
  }

  function listViewMarkup() {
    const count = totalListQuantity();
    const itemCount = state.list.length;
    return `<section class="page-view list-view" aria-labelledby="list-heading">
      <div class="page-heading">
        <div>
          <p class="eyebrow">Your weekly shortlist</p>
          <h1 id="list-heading">My list ${count ? `<span class="heading-count">${count}</span>` : ""}</h1>
          <p class="page-dek">Pick a plan that matches how many shops you’ll actually do. Every estimate uses fresh offers only${itemCount ? ` · ${plural(itemCount, "item")}` : ""}.</p>
        </div>
        <div class="page-actions">
          <button type="button" class="btn btn-outline" data-action="copy-list" ${count ? "" : "disabled"}>${icon("basket")} Copy list</button>
          <button type="button" class="btn btn-outline" data-action="share-list" ${count ? "" : "disabled"}>Share list</button>
          <button type="button" class="btn btn-outline" data-action="print-list" ${count ? "" : "disabled"}>Print</button>
          <button type="button" class="btn btn-ghost" data-action="clear-list" ${count ? "" : "disabled"}>Clear</button>
        </div>
      </div>
      ${listResultsMarkup()}
      <section class="info-card list-watches" aria-labelledby="list-watches-title">
        <div class="panel-heading">
          <div>
            <p class="eyebrow">Price watches</p>
            <h2 id="list-watches-title">Watches in this browser</h2>
          </div>
        </div>
        <div id="list-watch-list">${watchesMarkup()}</div>
        <p class="micro">Targets stay in local storage. Open a watched group to edit its target.</p>
      </section>
    </section>`;
  }

  function syncCompareAfterListRemoval(slug) {
    if (!state.list.length) {
      state.compare = { key: null, status: "idle", data: null, error: null };
      state.lastListModel = null;
      return;
    }
    if (!state.compare || state.compare.status !== "ready" || !state.compare.data) return;
    const comparisons = (state.compare.data.comparisons || []).filter(
      (result) => result.item?.slug !== slug
    );
    state.compare = {
      ...state.compare,
      key: currentListKey(),
      data: { ...state.compare.data, comparisons }
    };
  }

  function removeListItem(slug) {
    if (!isInList(slug)) return;
    state.list = state.list.filter((entry) => entry.slug !== slug);
    syncCompareAfterListRemoval(slug);
    saveList();
    const item = getItem(slug);
    toast(`${item?.name || "Item"} removed from your list`);
    if (state.currentView === "list") {
      renderMain("list", { preserveScroll: true });
    }
  }

  function adjustListItemQuantity(slug, delta) {
    const entry = listEntry(slug);
    if (!entry) return;
    const current = clampListQuantity(entry.quantity);
    const nextQuantity = clampListQuantity(current + Number(delta || 0));
    if (nextQuantity === current) return;
    const item = getItem(slug);
    state.list = state.list.map((candidate) =>
      candidate.slug === slug ? { ...candidate, quantity: nextQuantity } : candidate
    );
    saveList();
    toast(`${item?.name || titleCase(slug)} quantity ${nextQuantity}`);
    if (state.currentView === "list") {
      renderMain("list", { preserveScroll: true });
      const action = Number(delta) > 0 ? "increment-list-quantity" : "decrement-list-quantity";
      const button = $$(`[data-action="${action}"]`).find(
        (node) => node.getAttribute("data-slug") === slug
      );
      if (button && !button.disabled) button.focus();
    }
  }

  function clearList() {
    if (!state.list.length) return;
    if (state.list.length > 2 && !window.confirm("Clear every item from your list?")) return;
    state.list = [];
    state.compare = { key: null, status: "idle", data: null, error: null };
    state.lastListModel = null;
    saveList();
    toast("List cleared");
    if (state.currentView === "list") renderMain("list", { preserveScroll: true });
  }

  function toggleListItem(slug) {
    if (!slug) return;
    const item = getItem(slug);
    if (isInList(slug)) {
      state.list = state.list.filter((entry) => entry.slug !== slug);
      syncCompareAfterListRemoval(slug);
      toast(`${item?.name || "Item"} removed from your list`);
    } else {
      state.list = [...state.list, { slug, quantity: 1 }];
      toast(`${item?.name || "Item"} added to your list`);
    }
    saveList();
    updateListToggleButtons(slug);
    // Keep the list/compare cache honest; the underlying view refreshes when the sheet closes.
  }

  function buildCopyText() {
    const lines = ["cheapchop shopping list", ""];
    const model = activeListModel();
    const modePlans = model ? model.plans : {};
    let plan = modePlans[state.planMode] || null;
    if (!plan && model) plan = ["smart", "split", "one"].map((id) => modePlans[id]).find(Boolean) || null;

    if (plan) {
      lines.push(`${plan.label}: ${money(plan.total)} · ${plan.groups.map((group) => group.name).join(" + ")}`);
      for (const group of plan.groups) {
        lines.push("", `${group.name} — ${money(group.subtotal)}`);
        for (const { item, offer, quantity, cost: entryCost } of group.items) {
          const packSize = formatPackSize(offer, offer.name);
          const qty = clampListQuantity(quantity);
          const cost = entryCost || offerCostForQuantity(offer, qty);
          const bundleNote = cost.multibuyApplied && offer.multibuy_quantity && offer.multibuy_total_cents
            ? ` · ${multibuyLabel(offer)} applied`
            : "";
          lines.push(`- ${item.name} × ${qty}: ${offer.name}${packSize ? ` (${packSize})` : ""} — ${money(cost.totalCents)} (${money(offer.unit_price_cents)}/${offer.base_unit})${bundleNote}`);
        }
      }
      if (model.missing.length) {
        lines.push("", "No fresh price yet:");
        for (const record of model.missing) {
          lines.push(`- ${record.item.name} × ${clampListQuantity(record.quantity)}`);
        }
      }
    } else {
      for (const entry of state.list) {
        const slug = entry.slug;
        const item = getItem(slug);
        lines.push(`- ${item ? item.name : titleCase(slug)} × ${clampListQuantity(entry.quantity)}`);
      }
    }
    lines.push("", "Estimate reflects requested quantities and applies bundle prices where eligible at the lowest pack price; catalogue prices are not guaranteed shelf prices or stock.");
    return lines.join("\n");
  }

  function fallbackCopy(text) {
    const area = document.createElement("textarea");
    area.value = text;
    area.setAttribute("readonly", "");
    area.style.position = "fixed";
    area.style.top = "0";
    area.style.left = "-9999px";
    document.body.appendChild(area);
    area.focus();
    area.select();
    let ok = false;
    try {
      ok = document.execCommand("copy");
    } catch {
      ok = false;
    }
    area.remove();
    return ok;
  }

  async function copyTextToClipboard(text) {
    let copied = false;
    if (navigator.clipboard && window.isSecureContext) {
      try {
        await navigator.clipboard.writeText(text);
        copied = true;
      } catch {
        copied = false;
      }
    }
    if (!copied) copied = fallbackCopy(text);
    return copied;
  }

  async function copyList() {
    if (!state.list.length) return;
    const text = buildCopyText();
    const copied = await copyTextToClipboard(text);
    if (copied) {
      toast("Shopping list copied to clipboard");
    } else {
      window.prompt("Copy your shopping list", text);
    }
  }

  async function shareUrl(url, { title = "cheapchop", text = "" } = {}) {
    if (typeof navigator.share === "function") {
      try {
        await navigator.share({ title, text: text || title, url });
        return;
      } catch (error) {
        if (error && error.name === "AbortError") return;
      }
    }
    const copied = await copyTextToClipboard(url);
    if (copied) {
      toast("Link copied to clipboard");
    } else {
      window.prompt("Copy this link", url);
    }
  }

  async function shareCurrentUrl(options = {}) {
    return shareUrl(location.href, options);
  }

  // ── Data / status view ──────────────────────────────────────────────────
  function sourceStatusClass(status) {
    return ["succeeded", "partial", "failed", "running"].includes(status) ? status : "neutral";
  }

  function sourceStatusLabel(status) {
    if (status === "succeeded") return "Succeeded";
    if (status === "partial") return "Partial";
    if (status === "failed") return "Failed";
    if (status === "running") return "Running";
    return titleCase(status || "unknown");
  }

  function formatMinutes(minutes) {
    if (minutes == null) return "Date-based";
    const value = Number(minutes);
    if (!Number.isFinite(value)) return "—";
    if (value % 60 === 0) return `${value / 60} h`;
    return `${(value / 60).toFixed(1)} h`;
  }

  function inventoryParts(inventory) {
    const total = Number(inventory?.total) || 0;
    const fresh = Number(inventory?.fresh) || 0;
    const byTier = inventory?.by_tier || {};
    const tierParts = ["tracked", "catalogue", "manual"]
      .filter((key) => Number(byTier[key]?.total) > 0)
      .map((key) => `${Number(byTier[key]?.fresh) || 0}/${Number(byTier[key]?.total) || 0} ${key}`);
    return { total, fresh, tierText: tierParts.join(" · ") };
  }

  function inventorySummary(inventory) {
    const parts = inventoryParts(inventory);
    if (!parts.total) return "No current prices";
    return `${parts.fresh} fresh / ${parts.total} current${parts.tierText ? ` · ${parts.tierText}` : ""}`;
  }

  function sourceNeedsAttention(source) {
    if (!source) return false;
    if (["failed", "blocked", "partial"].includes(source.last_status)) return true;
    const schedule = source.schedule;
    return Boolean(
      schedule && schedule.cooldown_until && Date.parse(schedule.cooldown_until) > Date.now()
    );
  }

  function sweepProgressText(sweep) {
    if (!sweep || !Number(sweep.expected_pages)) return "";
    const done = Number(sweep.succeeded_pages) || 0;
    const total = Number(sweep.expected_pages) || 0;
    const percent = Math.round((done / total) * 100);
    const label = sweep.status === "complete"
      ? "Crawl complete"
      : sweep.status === "running" ? "Crawl in progress" : "Last crawl";
    return `${label}: ${done}/${total} pages (${percent}%)`;
  }

  function sourceRunSummary(run) {
    if (!run) return "No run recorded";
    const catalogue = Number(run.catalogue_offer_count) || 0;
    const tracked = Number(run.tracked_offer_count) || 0;
    const manual = Number(run.manual_offer_count) || 0;
    const parts = [];
    if (catalogue + tracked + manual > 0) {
      parts.push(`${catalogue} catalogue`);
      parts.push(`${tracked} tracked`);
      if (manual > 0) parts.push(`${manual} manual`);
    } else {
      parts.push(plural(run.offer_count || 0, "offer"));
    }
    parts.push(plural(run.request_count || 0, "request"));
    parts.push(plural(run.error_count || 0, "error"));
    return parts.join(" · ");
  }

  function sourceCardMarkup(source) {
    const status = sourceStatusClass(source.last_status);
    const sourceName = source.source_id === "manual" ? "Manual entries" : titleCase(source.source_id);
    const storeName = retailerName(source.retailer_id);
    const run = source.latest_run;
    const runSummary = sourceRunSummary(run);
    const windowText = source.stale_after_minutes == null ? "Manual date-based" : `${formatMinutes(source.stale_after_minutes)} window`;
    const schedule = source.schedule || null;
    const cooling = Boolean(
      schedule && schedule.cooldown_until && Date.parse(schedule.cooldown_until) > Date.now()
    );
    const sweepText = sweepProgressText(source.latest_sweep);
    const inventory = inventoryParts(source.inventory);
    const attention = sourceNeedsAttention(source);
    const inventoryValue = inventory.total
      ? `${inventory.fresh.toLocaleString()} fresh`
      : "No prices";
    const inventoryMicro = inventory.total
      ? `${inventory.total.toLocaleString()} current${inventory.tierText ? ` · ${inventory.tierText}` : ""}`
      : "Waiting for the first price run";
    const scheduleMarkup = schedule
      ? `<div class="source-schedule">
          <p class="schedule-line"><span>Next scheduled check</span><strong>${schedule.next_attempt_at ? timeAgoEl(schedule.next_attempt_at) : "not scheduled"}</strong></p>
          ${cooling ? `<p class="schedule-hold">${icon("alert")} Backing off until ${timeAgoEl(schedule.cooldown_until)} · tier ${esc(schedule.cooldown_level)}</p>` : ""}
          <p class="micro">Last scheduler outcome: ${esc(schedule.last_outcome || "none")}${schedule.last_request_key ? ` · ${esc(schedule.last_request_key)}` : ""} · ${esc(schedule.runs_succeeded)}/${esc(schedule.runs_attempted)} runs succeeded${schedule.runs_blocked ? ` · ${esc(schedule.runs_blocked)} blocked` : ""}</p>
        </div>`
      : "";
    return `<article class="source-card${attention ? " source-card--attention" : ""}">
      <header class="source-card__head">
        <div>
          <p class="eyebrow">Source · ${esc(source.source_id)}</p>
          <h3>${esc(storeName)} ${source.source_id === "manual" ? '<span class="soft-tag">manual</span>' : source.source_id !== source.retailer_id ? `<span class="source-sub">${esc(titleCase(source.source_id))}</span>` : ""}</h3>
        </div>
        <span class="status-pill status-pill--${status}">${esc(sourceStatusLabel(source.last_status))}</span>
      </header>
      <div class="source-primary">
        <div class="source-primary__metric source-primary__metric--inventory">
          <span class="source-metric-label">Inventory</span>
          <strong>${esc(inventoryValue)}</strong>
          <span class="micro">${esc(inventoryMicro)}</span>
        </div>
        <div class="source-primary__metric">
          <span class="source-metric-label">Freshness window</span>
          <strong>${esc(windowText)}</strong>
          <span class="micro">last success ${timeAgoEl(source.last_success_at)}</span>
        </div>
        <div class="source-primary__metric">
          <span class="source-metric-label">Latest run</span>
          <strong>${run ? esc(plural(Number(run.offer_count) || 0, "offer")) : "No run yet"}</strong>
          <span class="micro">${run ? `${esc(plural(Number(run.request_count) || 0, "request"))} · ${esc(plural(Number(run.error_count) || 0, "error"))}` : "Waiting for first ingestion"}</span>
        </div>
      </div>
      ${source.message ? `<p class="source-message">${esc(source.message)}</p>` : ""}
      ${cooling && schedule ? `<p class="schedule-hold">${icon("alert")} Backing off until ${timeAgoEl(schedule.cooldown_until)} · tier ${esc(schedule.cooldown_level)}</p>` : ""}
      ${sweepText ? `<p class="source-sweep">${esc(sweepText)}</p>` : ""}
      <details class="source-details">
        <summary>Schedule &amp; run details</summary>
        <dl class="source-stats">
          <div><dt>Last attempt</dt><dd>${timeAgoEl(source.last_attempt_at)}</dd></div>
          <div><dt>Last success</dt><dd>${timeAgoEl(source.last_success_at)}</dd></div>
          <div><dt>Freshness window</dt><dd>${esc(windowText)}</dd></div>
          <div><dt>Inventory</dt><dd>${esc(inventorySummary(source.inventory))}</dd></div>
          <div><dt>Latest run</dt><dd>${esc(runSummary)}</dd></div>
        </dl>
        ${run ? `<p class="source-run">${run.replay_of_run_id ? "Replay" : "Run"} <code>${esc(String(run.id).slice(0, 8))}</code>${run.finished_at ? ` finished ${timeAgoEl(run.finished_at)}` : ""} · parser v${esc(run.parser_version)}</p>` : ""}
        ${scheduleMarkup}
      </details>
    </article>`;
  }

  function sourcesMarkup() {
    if (state.sourcesError && !Array.isArray(state.sources)) {
      return `<div class="inline-empty inline-empty--compact">
        <span class="inline-empty__art" aria-hidden="true">📡</span>
        <h3>Couldn’t load source health.</h3>
        <p>${esc(state.sourcesError)}</p>
        <button type="button" class="btn btn-outline" data-action="refresh-data">${icon("refresh")} Try again</button>
      </div>`;
    }
    const sources = Array.isArray(state.sources) ? state.sources : [];
    if (!sources.length) {
      return `<div class="inline-empty inline-empty--compact">
        <span class="inline-empty__art" aria-hidden="true">🗂️</span>
        <h3>No source health rows yet.</h3>
        <p>Run an ingestion with <code>cheapchop ingest run</code> to populate per-source health and latest run stats.</p>
      </div>`;
    }
    return `<div class="source-grid">
      ${sources.map(sourceCardMarkup).join("")}
    </div>
    <p class="micro source-legend"><strong>Catalogue</strong> = bulk browse products; <strong>tracked</strong> = curated or manually tracked items refreshed for comparisons; <strong>manual</strong> = hand-entered prices.</p>
    ${state.sourcesError ? `<p class="source-warning">${icon("alert")} ${esc(state.sourcesError)}</p>` : ""}`;
  }

  function dataHealthMarkup() {
    const inventory = inventoryParts(state.inventory);
    const sources = Array.isArray(state.sources) ? state.sources : [];
    const healthy = sources.filter((source) => sourceStatusClass(source.last_status) === "succeeded").length;
    const attention = sources.filter(sourceNeedsAttention).length;
    const latestRun =
      (Array.isArray(state.runs) && state.runs[0]) ||
      sources
        .map((source) => source.latest_run)
        .filter(Boolean)
        .sort((a, b) => String(b.started_at || "").localeCompare(String(a.started_at || "")))[0] ||
      null;
    const latestTitle = latestRun
      ? `${runSourceLabel(latestRun)} · ${sourceStatusLabel(latestRun.status)}`
      : "No runs yet";
    const latestMeta = latestRun
      ? [
          latestRun.started_at ? timeAgoEl(latestRun.started_at) : "",
          plural(Number(latestRun.offer_count) || 0, "offer"),
          plural(Number(latestRun.error_count) || 0, "error")
        ]
          .filter(Boolean)
          .join(" · ")
      : "Waiting for the first ingestion";
    return `<section class="data-health" aria-label="System health summary">
      <div class="data-health__item data-health__item--coverage">
        <p class="data-kicker">Catalogue coverage</p>
        <p class="data-health__value">${inventory.total ? `${inventory.fresh.toLocaleString()} <span>fresh / ${inventory.total.toLocaleString()} current</span>` : "No current prices"}</p>
        <p class="micro">${esc(inventory.tierText || "Prices will appear after the first successful ingestion.")}</p>
      </div>
      <div class="data-health__item">
        <p class="data-kicker">Sources</p>
        <p class="data-health__value">${sources.length ? `${healthy}/${sources.length} <span>healthy</span>` : "—"}</p>
        <p class="micro">${sources.length ? (attention ? `${attention} need${attention === 1 ? "s" : ""} attention` : "Every source is healthy") : "No source rows yet"}</p>
      </div>
      <div class="data-health__item">
        <p class="data-kicker">Latest run</p>
        <p class="data-health__value">${esc(latestTitle)}</p>
        <p class="micro">${esc(latestMeta)}</p>
      </div>
    </section>`;
  }

  function runSourceLabel(run) {
    const id = String(run?.source_id || "");
    if (!id) return "Unknown source";
    if (id === "manual") return "Manual entries";
    return titleCase(id);
  }

  function runOfferDetail(run) {
    const catalogue = Number(run?.catalogue_offer_count) || 0;
    const tracked = Number(run?.tracked_offer_count) || 0;
    const manual = Number(run?.manual_offer_count) || 0;
    const total = Number(run?.offer_count) || catalogue + tracked + manual;
    const bits = [];
    if (catalogue + tracked + manual > 0) {
      if (catalogue) bits.push(`${catalogue} catalogue`);
      if (tracked) bits.push(`${tracked} tracked`);
      if (manual) bits.push(`${manual} manual`);
    }
    return { total, detail: bits.join(" · ") };
  }

  function runRowMarkup(run) {
    const status = sourceStatusClass(run?.status);
    const offers = runOfferDetail(run);
    const errors = Number(run?.error_count) || 0;
    const runId = String(run?.id || "").slice(0, 8);
    return `<tr>
      <td class="run-cell run-cell--source" data-label="Source">
        <span class="run-source">${esc(runSourceLabel(run))}</span>
        <span class="micro run-meta"><code>${esc(runId)}</code>${run?.replay_of_run_id ? " · replay" : ""} · parser v${esc(run?.parser_version ?? "?")}</span>
      </td>
      <td class="run-cell" data-label="Status"><span class="status-pill status-pill--${status}">${esc(sourceStatusLabel(run?.status))}</span></td>
      <td class="run-cell" data-label="Started">
        <span class="run-time">${timeAgoEl(run?.started_at)}</span>
        ${run?.finished_at ? `<span class="micro run-meta">finished ${timeAgoEl(run.finished_at)}</span>` : `<span class="micro run-meta">in progress</span>`}
      </td>
      <td class="run-cell" data-label="Offers">
        <strong>${esc(String(offers.total))}</strong>
        ${offers.detail ? `<span class="micro run-meta">${esc(offers.detail)}</span>` : ""}
      </td>
      <td class="run-cell" data-label="Errors">${errors ? `<span class="run-errors">${esc(String(errors))}</span>` : "0"}</td>
    </tr>`;
  }

  function runsMarkup() {
    if (state.runsError && !Array.isArray(state.runs)) {
      return `<div class="inline-empty inline-empty--compact">
        <span class="inline-empty__art" aria-hidden="true">📜</span>
        <h3>Couldn’t load recent runs.</h3>
        <p>${esc(state.runsError)}</p>
        <button type="button" class="btn btn-outline" data-action="retry-runs">${icon("refresh")} Try again</button>
      </div>`;
    }
    if (state.runs === null) {
      return `<div class="loading-card loading-card--inline"><span class="spinner" aria-hidden="true"></span><p>Loading recent ingestion runs…</p></div>`;
    }
    const runs = Array.isArray(state.runs) ? state.runs : [];
    if (!runs.length) {
      return `<div class="inline-empty inline-empty--compact">
        <span class="inline-empty__art" aria-hidden="true">📜</span>
        <h3>No ingestion runs recorded yet.</h3>
        <p>Recent runs will appear here after the next scheduled or manual ingestion.</p>
      </div>${state.runsError ? `<p class="source-warning">${icon("alert")} ${esc(state.runsError)}</p>` : ""}`;
    }
    const visible = state.runsExpanded ? runs : runs.slice(0, 8);
    const hiddenCount = runs.length - visible.length;
    const toggle =
      runs.length > 8
        ? `<div class="runs-actions">
            <button type="button" class="btn btn-outline btn-compact" data-action="toggle-runs" aria-expanded="${state.runsExpanded ? "true" : "false"}">${state.runsExpanded ? `Show fewer runs` : `Show all ${runs.length} runs${hiddenCount ? "" : ""}`}</button>
          </div>`
        : "";
    return `<div class="runs-table-wrap" role="region" aria-label="Recent ingestion runs" tabindex="0">
      <table class="runs-table">
        <thead>
          <tr><th scope="col">Source</th><th scope="col">Status</th><th scope="col">Started</th><th scope="col">Offers</th><th scope="col">Errors</th></tr>
        </thead>
        <tbody>
          ${visible.map(runRowMarkup).join("")}
        </tbody>
      </table>
    </div>${toggle}
    ${state.runsError ? `<p class="source-warning">${icon("alert")} ${esc(state.runsError)}</p>` : ""}`;
  }

  async function fetchRuns() {
    const seq = ++state.runsSeq;
    state.runsLoading = true;
    state.runsError = null;
    const panel = $("#runs-panel");
    if (panel) panel.innerHTML = runsMarkup();
    try {
      const data = await api("/v1/runs?limit=20");
      if (seq !== state.runsSeq) return;
      state.runs = Array.isArray(data?.runs) ? data.runs : [];
      state.runsError = null;
    } catch (error) {
      if (seq !== state.runsSeq) return;
      state.runsError = errorMessage(error);
    } finally {
      if (seq === state.runsSeq) {
        state.runsLoading = false;
        const target = $("#runs-panel");
        if (target) target.innerHTML = runsMarkup();
      }
    }
  }

  function ensureRunsLoaded() {
    if (state.runs === null && !state.runsLoading && !state.runsError) fetchRuns();
  }

  function dataViewMarkup() {
    return `<section class="page-view data-view" aria-labelledby="data-heading">
      <div class="page-heading data-heading">
        <div>
          <p class="eyebrow">Data &amp; operations</p>
          <h1 id="data-heading">Where the prices come from.</h1>
          <p class="page-dek">Source health, freshness rules and the provenance behind every estimate. A failed run never makes an old price fresher.</p>
        </div>
        <div class="page-actions">
          <button type="button" class="btn btn-outline" data-action="refresh-data">${icon("refresh")} Refresh data</button>
        </div>
      </div>
      <div class="data-main">
        ${dataHealthMarkup()}
        <section class="data-panel" aria-labelledby="sources-title">
          <div class="panel-heading">
            <div>
              <p class="eyebrow">Source health</p>
              <h2 id="sources-title">Source status</h2>
            </div>
            <span class="micro">One row per source and retailer; expand for run and schedule detail. Manual entries never overwrite automated health.</span>
          </div>
          ${sourcesMarkup()}
        </section>
        <section class="data-panel data-panel--runs" aria-labelledby="runs-title">
          <div class="panel-heading">
            <div>
              <p class="eyebrow">Ingestion history</p>
              <h2 id="runs-title">Recent ingestion runs</h2>
            </div>
            <span class="micro">Newest first · offers and errors per run.</span>
          </div>
          <div id="runs-panel" aria-live="polite">${runsMarkup()}</div>
        </section>
        <div class="data-reference-grid">
          <section class="info-card" aria-labelledby="watches-title">
            <p class="eyebrow">Price watches</p>
            <h2 id="watches-title">Watches in this browser</h2>
            <div id="watch-list">${watchesMarkup()}</div>
            <p class="micro">Targets stay in local storage. After catalogue refreshes the app checks the latest fresh comparable price and alerts you at or below your target.</p>
          </section>
          <section class="info-card">
            <p class="eyebrow">Freshness rules</p>
            <h2>When a price is fresh</h2>
            <ul class="rule-list">
              <li><strong>Automated offers</strong> stay fresh for the source window after a successful check — 30 hours for tracked items, while bulk catalogue offers use their source window (ALDI 6 hours, IGA Shop 15 hours, Woolworths 14 hours, Coles 36 hours). A failed run lets them age out.</li>
              <li><strong>Manual entries</strong> stay fresh through <code>valid_until</code> when set, otherwise for 14 days from <code>observed_at</code>. Re-importing unchanged YAML doesn’t reset the clock.</li>
              <li><strong>Promotions without an end date</strong> expire at the next Tuesday 23:59 Australia/Sydney. Multibuy offers are shown and list estimates apply bundle prices where eligible; offer ranking uses the single-pack unit price.</li>
            </ul>
            <p class="micro"><button type="button" class="text-link price-help-trigger" data-action="open-price-help">How to read a price</button></p>
          </section>
          <section class="info-card">
            <p class="eyebrow">This app</p>
            <h2>Install &amp; offline reading</h2>
            <div class="info-actions">
              <button type="button" class="btn btn-outline" data-action="install-app" ${state.deferredInstall ? "" : "hidden"}>${icon("download")} Install app</button>
            </div>
            <p class="micro">On iPhone or iPad use <strong>Share → Add to Home Screen</strong>. On desktop use the install control in the address bar if your browser offers it. Offline reads show the last data this device fetched and are clearly marked as saved data.</p>
            <p class="micro">Catalogue observations, not binding offers or stock guarantees. Not affiliated with any retailer.</p>
          </section>
        </div>
      </div>
    </section>`;
  }

  // ── Error / loading states ──────────────────────────────────────────────
  function loadingMarkup(text = "Loading the catalogue…") {
    return `<section class="loading-state"><div class="loading-card"><span class="spinner" aria-hidden="true"></span><p>${esc(text)}</p></div></section>`;
  }

  function errorStateMarkup() {
    return `<section class="state-page">
      <div class="state-card">
        <span class="state-art" aria-hidden="true">📡</span>
        <p class="eyebrow">Connection problem</p>
        <h1>Couldn’t load the catalogue.</h1>
        <p>${esc(state.itemsError || "The catalogue API did not respond.")}</p>
        <div class="state-actions">
          <button type="button" class="btn btn-ink" data-action="refresh-data">${icon("refresh")} Try again</button>
        </div>
        <p class="micro">Running locally? Start the API with <code>cheapchop serve</code>, then reload this page.</p>
      </div>
    </section>`;
  }

  function emptyCatalogueMarkup() {
    return `${heroMarkup([])}
      <section class="catalogue-section">
        <div class="empty-state">
          <span class="empty-state__art" aria-hidden="true">🌱</span>
          <p class="eyebrow">Catalogue is empty</p>
          <h2>No product groups yet.</h2>
          <p>Load the seed catalogue on the server with <code>cheapchop db upgrade</code> and <code>cheapchop seed load</code>, then refresh.</p>
          <button type="button" class="btn btn-ink" data-action="refresh-data">${icon("refresh")} Refresh data</button>
        </div>
      </section>`;
  }

  // ── Weekly specials ────────────────────────────────────────────────────
  function specialsQueryString(offset = 0) {
    return buildSpecialsParams({
      q: state.specialsQuery,
      sort: state.specialsSort,
      retailer: state.specialsRetailer,
      category: state.specialsCategory,
      offset
    });
  }

  function clearSpecialsSearch({ focus = true } = {}) {
    if (state.specialsSearchTimer) {
      clearTimeout(state.specialsSearchTimer);
      state.specialsSearchTimer = null;
    }
    state.specialsSearchSeq += 1;
    state.specialsQuery = "";
    syncSpecialsHash();
    const input = $("#specials-search");
    if (input) {
      input.value = "";
      if (focus) input.focus();
    }
    const clear = $("#specials-search-clear");
    if (clear) clear.hidden = true;
    fetchSpecials({ append: false });
  }

  async function fetchSpecials({ append = false } = {}) {
    if (state.specialsSearchTimer) {
      clearTimeout(state.specialsSearchTimer);
      state.specialsSearchTimer = null;
    }
    state.specialsSearchSeq += 1;
    const seq = ++state.specialsSeq;
    const offset = append ? (state.specials || []).length : 0;
    if (!append) state.specials = null;
    state.specialsLoading = true;
    state.specialsError = null;
    updateSpecialsView();
    try {
      const data = await api(`/v1/specials?${specialsQueryString(offset)}`);
      if (seq !== state.specialsSeq) return;
      const rows = Array.isArray(data.specials) ? data.specials : [];
      state.specials = append ? [...(state.specials || []), ...rows] : rows;
      state.specialsTotal = Number(data.total) || state.specials.length;
      state.specialsRetailers = Array.isArray(data.retailers) ? data.retailers : [];
      state.specialsCategories = Array.isArray(data.categories) ? data.categories : [];
    } catch (error) {
      if (seq !== state.specialsSeq) return;
      state.specialsError = errorMessage(error);
    } finally {
      if (seq === state.specialsSeq) {
        state.specialsLoading = false;
        if (state.currentView === "specials") updateSpecialsView();
      }
    }
  }

  function ensureSpecialsLoaded() {
    if (state.specials === null && !state.specialsLoading && !state.specialsError) {
      fetchSpecials();
    }
  }

  function bindSpecialsControls() {
    if (state.currentView !== "specials") return;
    const input = $("#specials-search");
    if (input) {
      input.addEventListener("input", () => {
        state.specialsQuery = input.value;
        syncSpecialsHash();
        state.specialsSeq += 1;
        const clear = $("#specials-search-clear");
        if (clear) clear.hidden = !state.specialsQuery;
        if (state.specialsSearchTimer) clearTimeout(state.specialsSearchTimer);
        const searchSeq = ++state.specialsSearchSeq;
        state.specialsSearchTimer = setTimeout(() => {
          state.specialsSearchTimer = null;
          if (searchSeq !== state.specialsSearchSeq) return;
          fetchSpecials({ append: false });
        }, 250);
      });
      input.addEventListener("keydown", (event) => {
        if (event.key === "Escape" && state.specialsQuery) {
          event.stopPropagation();
          clearSpecialsSearch();
        }
      });
    }
    const select = $("#specials-sort");
    if (select) {
      select.addEventListener("change", () => {
        state.specialsSort = SPECIALS_SORT_LABELS[select.value] ? select.value : "discount";
        syncSpecialsHash();
        fetchSpecials({ append: false });
      });
    }
  }

  function specialsViewMarkup() {
    return `<section class="page-view specials-view" aria-labelledby="specials-heading">
      <div class="page-heading">
        <div>
          <p class="eyebrow">Weekly specials</p>
          <h1 id="specials-heading">What’s on special this week.</h1>
          <p class="page-dek">Fresh, comparable promotions grouped by store and category. Dates come from each retailer’s own offer — Coles and Locali IGA specials often share a Wednesday–Tuesday rollover, so always check the end date shown on each card.</p>
        </div>
        <div class="page-actions">
          <button type="button" class="btn btn-outline" data-action="refresh-specials">${icon("refresh")} Refresh specials</button>
        </div>
      </div>
      <div class="specials-sticky">
        <div class="specials-controls">
          <label class="search-field specials-search" for="specials-search">
            ${icon("search")}
            <span class="sr-only">Search specials</span>
            <input id="specials-search" type="search" placeholder="Search specials, e.g. mango or pasta…" value="${esc(state.specialsQuery)}" autocomplete="off" enterkeyhint="search" aria-keyshortcuts="/">
            <button type="button" class="search-clear" id="specials-search-clear" data-action="clear-specials-search" aria-label="Clear specials search" ${state.specialsQuery ? "" : "hidden"}>${icon("close")}</button>
          </label>
          <label class="offer-sort specials-sort">
            <span class="sr-only">Sort specials</span>
            <select id="specials-sort" aria-label="Sort specials">
              ${Object.entries(SPECIALS_SORT_LABELS)
                .map(
                  ([value, label]) =>
                    `<option value="${value}" ${state.specialsSort === value ? "selected" : ""}>${esc(label)}</option>`
                )
                .join("")}
            </select>
          </label>
        </div>
        <div id="specials-filters" class="specials-filters"></div>
      </div>
      <div id="specials-meta" class="catalogue-meta" aria-live="polite"></div>
      <div id="specials-grid" class="specials-grid"></div>
    </section>`;
  }

  function specialExpiryMarkup(item) {
    if (!item.valid_until) {
      return '<span class="badge badge--similar">No end date in source</span>';
    }
    const full = `Ends ${dateLabel(item.valid_until)}`;
    const today = new Date();
    const startOfToday = new Date(today.getFullYear(), today.getMonth(), today.getDate());
    const endDate = new Date(`${item.valid_until}T00:00:00`);
    const days = Math.round((endDate.getTime() - startOfToday.getTime()) / 86400000);
    if (!Number.isFinite(days)) {
      return `<span class="badge badge--similar">${esc(full)}</span>`;
    }
    if (days < 0) {
      return `<span class="badge badge--ending" title="${esc(full)}">Ended</span>`;
    }
    if (days === 0) {
      return `<span class="badge badge--ending" title="${esc(full)}">Ends today</span>`;
    }
    if (days === 1) {
      return `<span class="badge badge--ending" title="${esc(full)}">Ends tomorrow</span>`;
    }
    if (days <= 3) {
      return `<span class="badge badge--ending-soft" title="${esc(full)}">Ends in ${days} days</span>`;
    }
    return `<span class="badge badge--similar" title="${esc(full)}">${esc(full)}</span>`;
  }

  function specialCardMarkup(item) {
    const store = retailerName(item.retailer_id, item.retailer_name);
    const color = retailerColor(item.retailer_id);
    const discount = item.discount_percent != null
      ? `-${Math.round(Number(item.discount_percent))}%`
      : item.promotion_label || item.promotion_type || "Special";
    const was = item.regular_price_cents && Number(item.regular_price_cents) > Number(item.price_cents)
      ? `<span class="special-card__was">was ${money(item.regular_price_cents)}</span>`
      : "";
    const checked = item.last_checked_at || item.observed_at;
    const variantCount = specialVariantCount(item);
    const variantBadge = variantCount > 1
      ? `<span class="badge badge--variants">${esc(variantCount)} options at this price</span>`
      : "";
    const packSize = formatPackSize(item, item.name);
    const specialMeta = [item.brand, packSize].filter(Boolean).join(" · ");
    const url = safeExternalUrl(item.product_url);
    const storeLink = url
      ? `<a class="btn btn-ghost btn-compact" href="${esc(url)}" target="_blank" rel="noopener noreferrer">View at ${esc(store)} ${icon("external")}</a>`
      : "";
    const groupButton = item.group_slug
      ? `<button type="button" class="btn btn-outline btn-compact" data-action="open-item" data-slug="${esc(item.group_slug)}" data-store="${esc(item.retailer_id)}" data-offer-id="${esc(item.public_id)}">View group ${icon("arrow")}</button>`
      : "";
    return `<article class="special-card" style="--store-color:${color}">
      <div class="special-card__top">
        ${imageFrameMarkup(item.image_url, {
          className: "special-card__thumb",
          imgClass: "special-card__img",
          fallback: "🏷️"
        })}
        <div class="special-card__head">
          <span class="special-card__store"><i class="store-dot" aria-hidden="true"></i>${esc(store)}</span>
          <span class="special-card__group">${esc(item.group_name || categoryLabel(item.group_category))}</span>
          <h2 class="special-card__name">${esc(item.name)}</h2>
          <span class="special-card__meta">${esc(specialMeta)}</span>
        </div>
      </div>
      <div class="special-card__price">
        <span class="special-card__discount">${esc(discount)}</span>
        <strong>${money(item.price_cents)}</strong>
        ${was}
        <span class="special-card__unit">${money(item.unit_price_cents)}/${esc(item.base_unit)}</span>
      </div>
      <div class="special-card__chips">
        <span class="badge badge--promo">${esc(item.promotion_label || item.promotion_type || "Special")}</span>
        ${variantBadge}
        ${specialExpiryMarkup(item)}
      </div>
      <div class="special-card__foot">
        <span class="micro">Checked ${timeAgoEl(checked)} · ${esc(item.location_name || "Catalogue")}</span>
        <div class="special-card__actions">
          ${storeLink}
          ${groupButton}
        </div>
      </div>
    </article>`;
  }

  function updateSpecialsView() {
    if (state.currentView !== "specials") return;
    const filters = $("#specials-filters");
    const meta = $("#specials-meta");
    const grid = $("#specials-grid");
    if (!filters || !meta || !grid) return;
    if (state.specialsError && !(state.specials || []).length) {
      filters.innerHTML = "";
      meta.innerHTML = "";
      grid.innerHTML = `<div class="inline-empty">
        <span class="inline-empty__art" aria-hidden="true">🏷️</span>
        <h3>Couldn’t load specials.</h3>
        <p>${esc(state.specialsError)}</p>
        <button type="button" class="btn btn-outline" data-action="retry-specials">${icon("refresh")} Try again</button>
      </div>`;
      return;
    }
    if (state.specials === null) {
      filters.innerHTML = "";
      meta.innerHTML = "";
      grid.innerHTML = `<div class="loading-card loading-card--inline"><span class="spinner" aria-hidden="true"></span><p>Loading this week’s specials…</p></div>`;
      return;
    }
    const specials = state.specials;
    const totalAllRetailers = state.specialsRetailers.reduce((sum, row) => sum + (Number(row.count) || 0), 0);
    const totalAllCategories = state.specialsCategories.reduce((sum, row) => sum + (Number(row.count) || 0), 0);
    const retailerRows = state.specialsRetailers.map((row) => ({
      id: row.retailer_id,
      name: retailerName(row.retailer_id, row.retailer_name),
      count: row.count
    }));
    if (
      state.specialsRetailer !== "all" &&
      !retailerRows.some((row) => row.id === state.specialsRetailer)
    ) {
      retailerRows.push({
        id: state.specialsRetailer,
        name: retailerName(state.specialsRetailer),
        count: 0
      });
    }
    const categoryRows = state.specialsCategories.map((row) => ({
      id: row.category,
      name: categoryLabel(row.category),
      count: row.count
    }));
    if (
      state.specialsCategory !== "all" &&
      !categoryRows.some((row) => row.id === state.specialsCategory)
    ) {
      categoryRows.push({
        id: state.specialsCategory,
        name: categoryLabel(state.specialsCategory),
        count: 0
      });
    }
    const retailerButtons = [
      { id: "all", name: "All stores", count: totalAllRetailers || state.specialsTotal },
      ...retailerRows
    ];
    const categoryButtons = [
      { id: "all", name: "All aisles", count: totalAllCategories || state.specialsTotal },
      ...categoryRows
    ];
    filters.innerHTML = `<div class="specials-filter-row">
        <span class="rail-label">Store</span>
        <div class="category-list" role="group" aria-label="Filter specials by store">
          ${retailerButtons.map((row) => `<button type="button" class="category-button" data-action="filter-specials-retailer" data-value="${esc(row.id)}" aria-pressed="${state.specialsRetailer === row.id}"><span>${esc(row.name)}</span><span class="cat-count">${Number(row.count) || 0}</span></button>`).join("")}
        </div>
      </div>
      <div class="specials-filter-row">
        <span class="rail-label">Aisle</span>
        <div class="category-list" role="group" aria-label="Filter specials by aisle">
          ${categoryButtons.map((row) => `<button type="button" class="category-button" data-action="filter-specials-category" data-value="${esc(row.id)}" aria-pressed="${state.specialsCategory === row.id}"><span>${esc(row.name)}</span><span class="cat-count">${Number(row.count) || 0}</span></button>`).join("")}
        </div>
      </div>`;
    const loadMore = specials.length < state.specialsTotal
      ? `<button type="button" class="btn btn-outline" data-action="load-more-specials" ${state.specialsLoading ? "disabled" : ""}>${state.specialsLoading ? "Loading…" : `Load more specials (${specials.length} of ${state.specialsTotal})`}</button>`
      : "";
    const sortLabel = SPECIALS_SORT_LABELS[state.specialsSort] || SPECIALS_SORT_LABELS.discount;
    meta.innerHTML = `<span><strong>${specials.length}</strong> of ${state.specialsTotal} specials${state.specialsError ? ` · ${esc(state.specialsError)}` : ""}</span>
      <span class="meta-sort">${loadMore || esc(sortLabel)}</span>`;
    if (!specials.length) {
      const hasFilters =
        Boolean(String(state.specialsQuery || "").trim()) ||
        state.specialsRetailer !== "all" ||
        state.specialsCategory !== "all";
      grid.innerHTML = `<div class="inline-empty">
        <span class="inline-empty__art" aria-hidden="true">🏷️</span>
        <h3>${hasFilters ? "No fresh specials match your search and filters." : "No fresh specials match those filters."}</h3>
        <p>Try another search, store or aisle. Older catalogue snapshots are excluded from comparisons.</p>
        <button type="button" class="btn btn-outline" data-action="clear-specials-filters">Clear search &amp; filters</button>
      </div>`;
      return;
    }
    grid.innerHTML = specials.map(specialCardMarkup).join("");
  }

  // ── Recipes ────────────────────────────────────────────────────────────
  async function fetchRecipes() {
    const seq = ++state.recipesSeq;
    state.recipesLoading = true;
    state.recipesError = null;
    updateRecipesView();
    try {
      const data = await api("/v1/recipes");
      if (seq !== state.recipesSeq) return;
      state.recipes = Array.isArray(data.recipes) ? data.recipes : [];
    } catch (error) {
      if (seq !== state.recipesSeq) return;
      state.recipesError = errorMessage(error);
    } finally {
      if (seq === state.recipesSeq) {
        state.recipesLoading = false;
        if (state.currentView === "recipes") updateRecipesView();
      }
    }
  }

  function ensureRecipesLoaded() {
    if (state.recipes === null && !state.recipesLoading && !state.recipesError) {
      fetchRecipes();
    }
  }

  function recipesViewMarkup() {
    return `<section class="page-view recipes-view" aria-labelledby="recipes-heading">
      <div class="page-heading">
        <div>
          <p class="eyebrow">Recipes</p>
          <h1 id="recipes-heading">One recipe from each shop.</h1>
          <p class="page-dek">Seasonal and specials-led ideas built from real catalogue groups. Ingredient prices are live fresh-offer estimates from that shop; check pack sizes and availability before you buy.</p>
        </div>
        <div class="page-actions">
          <button type="button" class="btn btn-outline" data-action="refresh-recipes">${icon("refresh")} Refresh recipes</button>
        </div>
      </div>
      <div id="recipes-grid" class="recipes-grid"></div>
    </section>`;
  }

  function recipeCardMarkup(recipe) {
    const store = retailerName(recipe.retailer_id, recipe.retailer_name);
    const color = retailerColor(recipe.retailer_id);
    const portionCents = nullableCents(recipe.estimated_portion_total_cents);
    const ingredientList = Array.isArray(recipe.ingredients) ? recipe.ingredients : [];
    const hasPortionEstimate =
      portionCents != null ||
      ingredientList.some((item) => nullableCents(item.portion_cost_cents) != null);
    const metaBits = [
      recipe.servings ? `Serves ${recipe.servings}` : null,
      recipe.prep_minutes != null ? `Prep ${recipe.prep_minutes} min` : null,
      recipe.cook_minutes != null ? `Cook ${recipe.cook_minutes} min` : null,
      portionCents != null ? `Recipe portion ≈ ${money(portionCents)}` : null,
      recipe.estimated_total_cents != null ? `Pack cost ≈ ${money(recipe.estimated_total_cents)}` : null
    ].filter(Boolean);
    const ingredientSlugs = recipeIngredientSlugs(recipe);
    const missingSlugs = missingRecipeSlugs(recipe, state.list);
    const addToListLabel =
      missingSlugs.length === 0
        ? `${icon("check")} All ingredients in my list`
        : missingSlugs.length === ingredientSlugs.length
          ? `${icon("plus")} Add ingredients to my list`
          : `${icon("plus")} Add ${missingSlugs.length} missing ingredient${missingSlugs.length === 1 ? "" : "s"}`;
    const addToListButton = ingredientSlugs.length
      ? `<div class="recipe-card__actions">
          <button type="button" class="btn btn-outline btn-compact" data-action="add-recipe-to-list" data-slugs="${esc(ingredientSlugs.join(","))}" ${missingSlugs.length ? "" : "disabled"}>${addToListLabel}</button>
        </div>`
      : "";
    const featured = (recipe.featured_items || []).map((item) => {
      const price = item.offer ? `<strong>${money(item.offer.price_cents)}</strong>` : "";
      return `<button type="button" class="recipe-feature" data-action="open-item" data-slug="${esc(item.group_slug)}" data-store="${esc(recipe.retailer_id)}"${item.offer ? ` data-offer-id="${esc(item.offer.public_id)}"` : ""}>
        <span>${esc(item.group_name || item.group_slug)}</span>
        ${item.reason ? `<em>${esc(item.reason)}</em>` : ""}
        ${price}
      </button>`;
    }).join("");
    const ingredients = ingredientList.map((item) => {
      const offer = item.offer;
      const qty = [item.quantity, item.note].filter(Boolean).join(" · ");
      const packSize = offer ? formatPackSize(offer, offer.name) : "";
      const detailLine = [qty, packSize].filter(Boolean).join(" · ");
      const ingredientPortion = nullableCents(item.portion_cost_cents);
      const portionLine = ingredientPortion != null
        ? `<span class="recipe-ingredient__portion">Portion ≈ ${money(ingredientPortion)}</span>`
        : "";
      const price = offer
        ? `<strong>${money(offer.price_cents)}${ingredientPortion != null ? '<span class="recipe-ingredient__label">pack</span>' : ""}</strong>
           ${portionLine}
           <span>${money(offer.unit_price_cents)}/${esc(offer.base_unit)}${offer.regular_price_cents && Number(offer.regular_price_cents) > Number(offer.price_cents) ? ` · was ${money(offer.regular_price_cents)}` : ""}${offer.valid_until ? ` · ends ${esc(dateLabel(offer.valid_until))}` : ""}</span>`
        : `${portionLine}<span class="price-none">No fresh ${esc(store)} offer</span>`;
      return `<li class="recipe-ingredient">
        ${imageFrameMarkup(offer?.image_url, {
          className: "recipe-ingredient__thumb",
          imgClass: "recipe-ingredient__img",
          fallback: "🥄"
        })}
        <div class="recipe-ingredient__text">
          <button type="button" class="recipe-link" data-action="open-item" data-slug="${esc(item.group_slug)}" data-store="${esc(recipe.retailer_id)}"${offer ? ` data-offer-id="${esc(offer.public_id)}"` : ""}>${esc(item.group_name || item.group_slug)}</button>
          ${detailLine ? `<span>${esc(detailLine)}</span>` : ""}
        </div>
        <div class="recipe-ingredient__price">${price}</div>
      </li>`;
    }).join("");
    const steps = (recipe.steps || []).map((step) => `<li>${esc(step)}</li>`).join("");
    const packNote = hasPortionEstimate
      ? `Portion estimate is the estimated share of each pack used in this recipe; pack cost buys one full pack of each ingredient at ${esc(store)} — you pay for full packs in store.`
      : `Pack cost estimate buys one full pack of each ingredient at ${esc(store)} — it is not the cost of the recipe portion.`;
    const footnoteLead = hasPortionEstimate
      ? "The recipe portion estimate reflects the share of each pack used; the pack cost buys one full pack of each ingredient and is what you pay in store."
      : "The pack cost buys one full pack of each ingredient and is not the cost of the recipe portion.";
    const open = state.openRecipeSlugs?.has(recipe.slug);
    const disclosureSummary = [
      "Ingredients & method",
      plural(ingredientList.length, "ingredient"),
      portionCents != null ? `Portion ≈ ${money(portionCents)}` : ""
    ]
      .filter(Boolean)
      .join(" · ");
    return `<article class="recipe-card" style="--store-color:${color}">
      <header class="recipe-card__head">
        <div class="recipe-card__store">
          <span class="store-name"><i class="store-dot" aria-hidden="true"></i>${esc(store)}</span>
          <span class="badge badge--similar">${esc(recipe.source === "agent-seed" ? "Seeded recipe idea" : recipe.source || "Recipe")}</span>
        </div>
        <h2>${esc(recipe.title)}</h2>
        <p class="recipe-card__description">${esc(recipe.description)}</p>
        <div class="recipe-card__meta">${metaBits.map((bit) => `<span>${esc(bit)}</span>`).join("")}</div>
      </header>
      ${addToListButton}
      ${featured ? `<div class="recipe-featured" aria-label="Featured ingredients">${featured}</div>` : ""}
      <details class="recipe-disclosure" data-recipe-slug="${esc(recipe.slug)}" ${open ? "open" : ""}>
        <summary>
          <span>Ingredients &amp; method</span>
          <span class="micro">${esc(disclosureSummary)}</span>
        </summary>
        <div class="recipe-card__body">
          <section class="recipe-panel" aria-label="Ingredients">
            <h3>Ingredients <span class="micro">live at ${esc(store)}</span></h3>
            <ul class="recipe-ingredients">${ingredients}</ul>
            <p class="recipe-pack-note micro">${packNote}</p>
          </section>
          <section class="recipe-panel" aria-label="Method">
            <h3>Method</h3>
            <ol class="recipe-steps">${steps}</ol>
          </section>
        </div>
        <p class="sheet-footnote">${icon("info")} Seeded recipe idea grounded in real catalogue groups. Prices are fresh comparable catalogue estimates at ${esc(store)}, not guaranteed shelf prices or stock. ${footnoteLead} ${recipe.generated_at ? `Generated ${esc(absoluteTime(recipe.generated_at))}.` : ""} <button type="button" class="text-link price-help-trigger" data-action="open-price-help">How to read a price</button></p>
      </details>
    </article>`;
  }

  function updateRecipesView() {
    if (state.currentView !== "recipes") return;
    const grid = $("#recipes-grid");
    if (!grid) return;
    if (state.recipesError && state.recipes === null) {
      grid.innerHTML = `<div class="inline-empty">
        <span class="inline-empty__art" aria-hidden="true">🍳</span>
        <h3>Couldn’t load recipes.</h3>
        <p>${esc(state.recipesError)}</p>
        <button type="button" class="btn btn-outline" data-action="retry-recipes">${icon("refresh")} Try again</button>
      </div>`;
      return;
    }
    if (state.recipes === null) {
      grid.innerHTML = `<div class="loading-card loading-card--inline"><span class="spinner" aria-hidden="true"></span><p>Loading this week’s recipes…</p></div>`;
      return;
    }
    if (!state.recipes.length) {
      grid.innerHTML = `<div class="inline-empty">
        <span class="inline-empty__art" aria-hidden="true">🍳</span>
        <h3>No recipes yet.</h3>
        <p>Seed the initial recipes on the server with <code>cheapchop recipes seed</code>.</p>
      </div>`;
      return;
    }
    grid.innerHTML = state.recipes.map(recipeCardMarkup).join("");
  }

  // ── Main render and routing ─────────────────────────────────────────────
  function titleForView(view) {
    if (view === "list") return "My list — cheapchop";
    if (view === "data") return "Data & source health — cheapchop";
    if (view === "specials") return "Weekly specials — cheapchop";
    if (view === "recipes") return "Recipes — cheapchop";
    return "cheapchop — Sydney grocery price guide";
  }

  function setActiveNav(view) {
    $$("[data-nav-link]").forEach((node) => {
      const active = node.getAttribute("data-nav-link") === view;
      node.classList.toggle("is-active", active);
      if (active) node.setAttribute("aria-current", "page");
      else node.removeAttribute("aria-current");
    });
  }

  function renderMain(view, { preserveScroll = false } = {}) {
    const name = ["catalogue", "list", "data", "specials", "recipes"].includes(view) ? view : "catalogue";
    const previousView = state.currentView;
    const scrollY = window.scrollY;
    state.currentView = name;
    setActiveNav(name);
    document.title = titleForView(name);

    let html;
    if (state.loading && !state.items) {
      html = loadingMarkup();
    } else if (name === "data") {
      html = dataViewMarkup();
    } else if (name === "list") {
      html = listViewMarkup();
    } else if (name === "specials") {
      html = specialsViewMarkup();
    } else if (name === "recipes") {
      html = recipesViewMarkup();
    } else if (state.itemsError && !Array.isArray(state.items)) {
      html = errorStateMarkup();
    } else if (Array.isArray(state.items) && !state.items.length) {
      html = emptyCatalogueMarkup();
    } else {
      html = catalogueMarkup();
    }

    els.app.innerHTML = html;
    updateInstallButtons();
    if (name === "catalogue" && state.focusSearchAfterRender) {
      state.focusSearchAfterRender = false;
      requestAnimationFrame(() => {
        const searchInput = $("#catalogue-search");
        if (searchInput) searchInput.focus();
      });
    }

    if (name === "specials") {
      bindSpecialsControls();
      updateSpecialsView();
      ensureSpecialsLoaded();
    }
    if (name === "recipes") {
      updateRecipesView();
      ensureRecipesLoaded();
    }
    if (name === "data") {
      ensureRunsLoaded();
    }
    if (name === "catalogue" && !(state.loading && !state.items) && Array.isArray(state.items) && state.items.length) {
      bindCatalogueControls();
      updateCatalogueResults();
      if (state.query.trim().length >= 2 && state.productSearchStatus === "idle") {
        scheduleProductSearch(state.query);
      }
    }
    if (name === "list" && state.list.length) {
      ensureCompare();
    }

    if (preserveScroll || previousView === name) {
      requestAnimationFrame(() => window.scrollTo(0, scrollY));
    }
  }

  function isOverlayRoute(route) {
    return Boolean(route) && (route.name === "item" || route.name === "product");
  }

  function handleInitialRoute() {
    state.route = parseRoute();
    applyRouteFilters(state.route);
    if (state.route.name === "item") {
      renderMain("catalogue");
      openItemDialog(state.route.slug);
      return;
    }
    if (state.route.name === "product") {
      renderMain("catalogue");
      openProductDialog(state.route.publicId);
      return;
    }
    renderMain(state.route.name);
  }

  function handleHashChange() {
    const previous = state.route;
    const next = parseRoute();
    if (routesEqual(previous, next)) {
      return;
    }
    state.route = next;

    if (next.name === "item" || next.name === "product") {
      if (!isOverlayRoute(previous)) {
        state.itemFromApp = Boolean(previous && previous.name !== "item" && previous.name !== "product");
        state.itemReturnHash = previous ? hashForRoute(previous) : "#/";
      }
      if (!state.currentView) {
        state.currentView = "catalogue";
      }
      if (next.name === "item") {
        openItemDialog(next.slug);
      } else {
        openProductDialog(next.publicId);
      }
      return;
    }

    const wasCatalogue = previous.name === "catalogue";
    const wasSpecials = previous.name === "specials";
    const catalogueFiltersChanged =
      (previous.q || "") !== (next.q || "") ||
      (previous.category || "all") !== (next.category || "all") ||
      (previous.sort || "browse") !== (next.sort || "browse");
    const specialsFiltersChanged =
      (previous.q || "") !== (next.q || "") ||
      (previous.sort || "discount") !== (next.sort || "discount") ||
      (previous.retailer || "all") !== (next.retailer || "all") ||
      (previous.category || "all") !== (next.category || "all");
    if (next.name === "catalogue" || next.name === "specials" || next.name === "list") {
      applyRouteFilters(next);
    }
    if (next.name === "specials" && (!wasSpecials || specialsFiltersChanged)) {
      fetchSpecials({ append: false });
    }

    const previousWasOverlay = isOverlayRoute(previous);
    closeItemDialogSilently();
    const sameView = state.currentView === next.name;
    renderMain(next.name, { preserveScroll: previousWasOverlay && sameView });
    if (next.name === "catalogue" && (!wasCatalogue || catalogueFiltersChanged)) {
      fetchGroupsPage({ append: false });
      scheduleProductSearch(state.query);
    }
    if (!previousWasOverlay || !sameView) window.scrollTo({ top: 0, behavior: "auto" });
  }

  function onItemDialogClose() {
    if (els.itemDialogContent) els.itemDialogContent.dataset.renderedSlug = "";
    if (!els.watchDialog || !els.watchDialog.open) {
      document.documentElement.classList.remove("modal-open");
    }
    if (state.suppressItemDialogClose) {
      state.suppressItemDialogClose = false;
      return;
    }
    if (!isOverlayRoute(state.route)) return;
    if (state.itemFromApp) {
      history.back();
    } else {
      location.replace("#/");
    }
  }

  // ── Data loading ────────────────────────────────────────────────────────
  async function refreshData({ initial = false } = {}) {
    if (state.refreshing) {
      state.refreshQueued = true;
      return;
    }
    if (initial) {
      state.route = parseRoute();
      applyRouteFilters(state.route);
    }
    state.refreshing = true;
    state.loading = true;
    state.itemsError = null;
    state.sourcesError = null;
    state.runsError = null;
    state.runsLoading = false;
    state.cacheEpoch += 1;
    state.priceCache.clear();
    state.pricePromises.clear();
    state.listPriceCache.clear();
    state.listPricePromises.clear();
    state.dialogItems.clear();
    state.specialsSeq += 1;
    state.specialsSearchSeq += 1;
    if (state.specialsSearchTimer) {
      clearTimeout(state.specialsSearchTimer);
      state.specialsSearchTimer = null;
    }
    state.specials = null;
    state.specialsTotal = 0;
    state.specialsLoading = false;
    state.specialsError = null;
    state.recipesSeq += 1;
    state.recipes = null;
    state.recipesLoading = false;
    state.recipesError = null;
    state.productResults = [];
    state.productSearchStatus = "idle";
    state.productSearchError = null;
    state.productSearchSeq += 1;
    state.groupSearchSeq += 1;
    state.groupsLoading = false;
    if (!state.query.trim() && state.category === "all") state.catalogueSummary = null;
    state.compare = { key: null, status: "idle", data: null, error: null };
    state.lastListModel = null;
    const hadItems = Array.isArray(state.items);
    const scrollY = window.scrollY;

    if (!hadItems && !initial) {
      renderMain(isOverlayRoute(state.route) ? "catalogue" : state.route.name);
    }

    try {
      const [itemsResult, sourcesResult, runsResult] = await Promise.allSettled([
        api(`/v1/groups?${groupQueryString(0)}`),
        api("/v1/sources"),
        api("/v1/runs?limit=20")
      ]);

      if (itemsResult.status === "fulfilled") {
        const groups = Array.isArray(itemsResult.value.groups)
          ? itemsResult.value.groups
          : [];
        state.items = groups.map(normalizeGroup);
        state.groupTotal = Number(itemsResult.value.total) || state.items.length;
        if (!state.query.trim() && state.category === "all") {
          state.catalogueSummary = normalizeCatalogueSummary(itemsResult.value.summary);
        }
        if (Array.isArray(itemsResult.value.categories)) {
          state.categoryFacets = itemsResult.value.categories;
        }
        state.itemsError = null;
      } else {
        state.itemsError = errorMessage(itemsResult.reason);
      }

      if (sourcesResult.status === "fulfilled") {
        state.sources = Array.isArray(sourcesResult.value.sources) ? sourcesResult.value.sources : [];
        state.inventory = sourcesResult.value.inventory || null;
        state.sourcesError = null;
      } else {
        state.sourcesError = errorMessage(sourcesResult.reason);
      }

      if (runsResult.status === "fulfilled") {
        state.runs = Array.isArray(runsResult.value?.runs) ? runsResult.value.runs : [];
        state.runsError = null;
      } else {
        state.runsError = errorMessage(runsResult.reason);
      }
    } finally {
      state.loading = false;
      state.refreshing = false;
    }

    updateOfflineUi();

    if (state.refreshQueued) {
      state.refreshQueued = false;
      return refreshData({ initial: initial || state.currentView === null });
    }

    if (initial) {
      handleInitialRoute();
      return;
    }

    state.route = parseRoute();
    if (state.route.name === "item") {
      const underlying = state.currentView || "catalogue";
      renderMain(underlying, { preserveScroll: true });
      openItemDialog(state.route.slug);
    } else if (state.route.name === "product") {
      const underlying = state.currentView || "catalogue";
      renderMain(underlying, { preserveScroll: true });
      openProductDialog(state.route.publicId);
    } else {
      renderMain(state.route.name, { preserveScroll: true });
    }
    checkWatches();
    requestAnimationFrame(() => window.scrollTo(0, scrollY));
  }

  // ── Toast, install prompt ───────────────────────────────────────────────
  function toast(message) {
    if (!els.toast) return;
    els.toast.textContent = message;
    els.toast.classList.add("is-visible");
    if (state.toastTimer) clearTimeout(state.toastTimer);
    state.toastTimer = setTimeout(() => {
      els.toast.classList.remove("is-visible");
      state.toastTimer = null;
    }, 2600);
  }

  function updateInstallButtons() {
    if (els.installButton) els.installButton.hidden = !state.deferredInstall;
    $$("[data-action='install-app']").forEach((button) => {
      button.hidden = !state.deferredInstall;
    });
  }

  async function promptInstall() {
    const promptEvent = state.deferredInstall;
    if (!promptEvent) return;
    state.deferredInstall = null;
    updateInstallButtons();
    promptEvent.prompt();
    try {
      const choice = await promptEvent.userChoice;
      if (choice && choice.outcome === "accepted") toast("cheapchop is being installed");
    } catch {
      // The browser dismissed the prompt.
    }
  }

  // ── Event handlers ──────────────────────────────────────────────────────
  function handleAction(actionEl, event) {
    const action = actionEl.getAttribute("data-action");
    switch (action) {
      case "clear-search": {
        event.preventDefault();
        state.query = "";
        syncCatalogueHash();
        const input = $("#catalogue-search");
        if (input) {
          input.value = "";
          input.focus();
        }
        const clear = $(".search-clear");
        if (clear) clear.hidden = true;
        updateCatalogueResults();
        queueGroupReload(0);
        scheduleProductSearch("");
        break;
      }
      case "clear-filters": {
        event.preventDefault();
        state.query = "";
        state.category = "all";
        syncCatalogueHash();
        const input = $("#catalogue-search");
        if (input) input.value = "";
        const clear = $(".search-clear");
        if (clear) clear.hidden = true;
        updateCatalogueResults();
        queueGroupReload(0);
        scheduleProductSearch("");
        break;
      }
      case "load-more-groups": {
        event.preventDefault();
        if (!state.groupsLoading) fetchGroupsPage({ append: true });
        break;
      }
      case "toggle-product-results": {
        event.preventDefault();
        state.productResultsExpanded = !state.productResultsExpanded;
        renderProductResults();
        const toggle = $('#product-results [data-action="toggle-product-results"]');
        if (toggle) toggle.focus();
        break;
      }
      case "refresh-data": {
        event.preventDefault();
        refreshData();
        break;
      }
      case "refresh-specials": {
        event.preventDefault();
        fetchSpecials({ append: false });
        break;
      }
      case "retry-specials": {
        event.preventDefault();
        state.specialsError = null;
        fetchSpecials({ append: false });
        break;
      }
      case "filter-specials-retailer": {
        event.preventDefault();
        state.specialsRetailer = actionEl.getAttribute("data-value") || "all";
        syncSpecialsHash();
        fetchSpecials({ append: false });
        break;
      }
      case "filter-specials-category": {
        event.preventDefault();
        state.specialsCategory = actionEl.getAttribute("data-value") || "all";
        syncSpecialsHash();
        fetchSpecials({ append: false });
        break;
      }
      case "clear-specials-search": {
        event.preventDefault();
        clearSpecialsSearch();
        break;
      }
      case "clear-specials-filters": {
        event.preventDefault();
        if (state.specialsSearchTimer) {
          clearTimeout(state.specialsSearchTimer);
          state.specialsSearchTimer = null;
        }
        state.specialsSearchSeq += 1;
        state.specialsQuery = "";
        state.specialsRetailer = "all";
        state.specialsCategory = "all";
        state.specialsSort = "discount";
        syncSpecialsHash();
        const input = $("#specials-search");
        if (input) input.value = "";
        const clear = $("#specials-search-clear");
        if (clear) clear.hidden = true;
        const select = $("#specials-sort");
        if (select) select.value = "discount";
        fetchSpecials({ append: false });
        break;
      }
      case "load-more-specials": {
        event.preventDefault();
        if (!state.specialsLoading) fetchSpecials({ append: true });
        break;
      }
      case "refresh-recipes": {
        event.preventDefault();
        state.recipesError = null;
        fetchRecipes();
        break;
      }
      case "retry-recipes": {
        event.preventDefault();
        state.recipesError = null;
        fetchRecipes();
        break;
      }
      case "filter-variant": {
        event.preventDefault();
        const key = actionEl.getAttribute("data-key");
        const value = actionEl.getAttribute("data-value");
        if (!key || !value) break;
        const next = { ...(state.variantFilters || {}) };
        if (next[key] === value) delete next[key];
        else next[key] = value;
        state.variantFilters = next;
        state.offerLimit = OFFER_INITIAL_LIMIT;
        state.similarLimit = OFFER_INITIAL_LIMIT;
        state.similarAutoDismissed = false;
        if (state.currentItemSlug) {
          renderItemDialogBody(state.currentItemSlug);
          if (!focusSheetControl('[data-action="filter-variant"]', { "data-key": key, "data-value": value })) {
            focusSheetControl("[data-offer-search]");
          }
        }
        break;
      }
      case "clear-variants": {
        event.preventDefault();
        state.variantFilters = {};
        state.offerLimit = OFFER_INITIAL_LIMIT;
        state.similarLimit = OFFER_INITIAL_LIMIT;
        state.similarAutoDismissed = false;
        if (state.currentItemSlug) {
          renderItemDialogBody(state.currentItemSlug);
          focusSheetControl("[data-offer-search]");
        }
        break;
      }
      case "filter-offer-store": {
        event.preventDefault();
        const storeValue = actionEl.getAttribute("data-value") || "all";
        state.offerStore = storeValue;
        state.offerLimit = OFFER_INITIAL_LIMIT;
        state.similarLimit = OFFER_INITIAL_LIMIT;
        state.similarAutoDismissed = false;
        if (state.currentItemSlug) {
          renderItemDialogBody(state.currentItemSlug);
          focusSheetControl('[data-action="filter-offer-store"]', { "data-value": storeValue });
        }
        break;
      }
      case "clear-offer-filters": {
        event.preventDefault();
        state.offerSearch = "";
        state.offerStore = "all";
        state.variantFilters = {};
        state.offerLimit = OFFER_INITIAL_LIMIT;
        state.similarLimit = OFFER_INITIAL_LIMIT;
        state.similarAutoDismissed = false;
        if (state.currentItemSlug) {
          renderItemDialogBody(state.currentItemSlug);
          focusSheetControl("[data-offer-search]");
        }
        break;
      }
      case "show-more-offers": {
        event.preventDefault();
        state.offerLimit = (Number(state.offerLimit) || OFFER_INITIAL_LIMIT) + OFFER_PAGE_STEP;
        if (state.currentItemSlug) renderItemDialogBody(state.currentItemSlug);
        break;
      }
      case "toggle-similar": {
        event.preventDefault();
        const autoOpen = actionEl.getAttribute("data-auto-open") === "true";
        if (autoOpen) state.similarAutoDismissed = !state.similarAutoDismissed;
        else state.similarOpen = !state.similarOpen;
        if (state.currentItemSlug) {
          renderItemDialogBody(state.currentItemSlug);
          focusSheetControl(".similar-toggle");
        }
        break;
      }
      case "show-more-similar": {
        event.preventDefault();
        state.similarLimit = (Number(state.similarLimit) || OFFER_INITIAL_LIMIT) + OFFER_PAGE_STEP;
        if (state.currentItemSlug) renderItemDialogBody(state.currentItemSlug);
        break;
      }
      case "open-item": {
        event.preventDefault();
        const slug = actionEl.getAttribute("data-slug");
        if (!slug) break;
        const store = actionEl.getAttribute("data-store");
        const offerId = actionEl.getAttribute("data-offer-id");
        if (store || offerId) {
          state.pendingSheetContext = {
            slug,
            store: store || "all",
            offerId: offerId || null
          };
        } else {
          state.pendingSheetContext = null;
        }
        if (location.hash === `#/item/${encodeURIComponent(slug)}`) {
          handleHashChange();
        } else {
          location.hash = `#/item/${encodeURIComponent(slug)}`;
        }
        break;
      }
      case "open-product": {
        event.preventDefault();
        const publicId = actionEl.getAttribute("data-public-id");
        if (!publicId) break;
        const hash = `#/product/${encodeURIComponent(publicId)}`;
        if (location.hash === hash) handleHashChange();
        else location.hash = hash;
        break;
      }
      case "select-unit-variant": {
        event.preventDefault();
        const slug = actionEl.getAttribute("data-slug");
        if (slug) selectUnitVariant(slug);
        break;
      }
      case "watch-item": {
        event.preventDefault();
        openWatchDialog(
          actionEl.getAttribute("data-slug"),
          actionEl.getAttribute("data-name") || "this product group"
        );
        break;
      }
      case "remove-watch": {
        event.preventDefault();
        removeWatch(actionEl.getAttribute("data-slug"));
        break;
      }
      case "toggle-list": {
        event.preventDefault();
        toggleListItem(actionEl.getAttribute("data-slug"));
        break;
      }
      case "retry-item-price": {
        event.preventDefault();
        ensurePrice(actionEl.getAttribute("data-slug"), { force: true });
        break;
      }
      case "copy-list": {
        event.preventDefault();
        copyList();
        break;
      }
      case "share-list": {
        event.preventDefault();
        shareUrl(buildListShareUrl(), {
          title: "My cheapchop list",
          text: "cheapchop shopping list"
        });
        break;
      }
      case "print-list": {
        event.preventDefault();
        window.print();
        break;
      }
      case "open-price-help": {
        event.preventDefault();
        openPriceHelpDialog();
        break;
      }
      case "clear-list": {
        event.preventDefault();
        clearList();
        break;
      }
      case "remove-from-list": {
        event.preventDefault();
        removeListItem(actionEl.getAttribute("data-slug"));
        break;
      }
      case "increment-list-quantity": {
        event.preventDefault();
        adjustListItemQuantity(actionEl.getAttribute("data-slug"), 1);
        break;
      }
      case "decrement-list-quantity": {
        event.preventDefault();
        adjustListItemQuantity(actionEl.getAttribute("data-slug"), -1);
        break;
      }
      case "share-link": {
        event.preventDefault();
        shareCurrentUrl({
          title: actionEl.getAttribute("data-share-title") || document.title,
          text: "cheapchop price details"
        });
        break;
      }
      case "retry-runs": {
        event.preventDefault();
        fetchRuns();
        break;
      }
      case "toggle-runs": {
        event.preventDefault();
        state.runsExpanded = !state.runsExpanded;
        const panel = $("#runs-panel");
        if (panel) panel.innerHTML = runsMarkup();
        const toggleButton = $$('[data-action="toggle-runs"]')[0];
        if (toggleButton) toggleButton.focus();
        break;
      }
      case "retry-compare": {
        event.preventDefault();
        const key = currentListKey();
        if (key) fetchCompare(key);
        break;
      }
      case "add-recipe-to-list": {
        event.preventDefault();
        const slugs = String(actionEl.getAttribute("data-slugs") || "")
          .split(",")
          .map((slug) => slug.trim())
          .filter(Boolean);
        const savedSlugs = listSlugSet(state.list);
        const missing = [...new Set(slugs)].filter((slug) => !savedSlugs.has(slug));
        if (!missing.length) {
          toast("All ingredients are already in your list");
          break;
        }
        state.list = [...state.list, ...missing.map((slug) => ({ slug, quantity: 1 }))];
        saveList();
        updateListBadges();
        toast(`${missing.length} ingredient${missing.length === 1 ? "" : "s"} added to your list`);
        updateRecipesView();
        break;
      }
      case "install-app": {
        event.preventDefault();
        promptInstall();
        break;
      }
      case "close-item-dialog": {
        event.preventDefault();
        const fromApp = state.itemFromApp;
        if (els.itemDialog.open) {
          state.suppressItemDialogClose = true;
          els.itemDialog.close();
        }
        if (fromApp) history.back();
        else location.replace("#/");
        break;
      }
      default:
        break;
    }
  }

  function bindEvents() {
    document.addEventListener("click", (event) => {
      const target = event.target instanceof Element ? event.target : null;
      if (!target) return;

      const actionEl = target.closest("[data-action]");
      if (actionEl) {
        handleAction(actionEl, event);
        return;
      }

      const categoryEl = target.closest("[data-filter-category]");
      if (categoryEl) {
        event.preventDefault();
        state.category = categoryEl.getAttribute("data-filter-category") || "all";
        syncCatalogueHash();
        updateCatalogueResults();
        queueGroupReload(0);
        return;
      }

      const modeEl = target.closest("[data-plan-mode]");
      if (modeEl) {
        event.preventDefault();
        if (modeEl.disabled) return;
        state.planMode = modeEl.getAttribute("data-plan-mode") || "smart";
        if (state.currentView === "list") renderMain("list", { preserveScroll: true });
        return;
      }

      const card = target.closest(".item-card[data-slug]");
      if (card) {
        event.preventDefault();
        const slug = card.getAttribute("data-slug");
        const hash = `#/item/${encodeURIComponent(slug)}`;
        if (location.hash === hash) {
          handleHashChange();
        } else {
          location.hash = hash;
        }
      }
    });

    window.addEventListener("hashchange", handleHashChange);

    window.addEventListener("online", () => {
      state.online = true;
      updateOfflineUi();
      refreshData();
    });
    window.addEventListener("offline", () => {
      state.online = false;
      updateOfflineUi();
    });

    window.addEventListener("beforeinstallprompt", (event) => {
      event.preventDefault();
      state.deferredInstall = event;
      updateInstallButtons();
    });
    window.addEventListener("appinstalled", () => {
      state.deferredInstall = null;
      updateInstallButtons();
      toast("cheapchop installed");
    });

    if (els.installButton) {
      els.installButton.addEventListener("click", promptInstall);
    }
    if (els.retryButton) {
      els.retryButton.addEventListener("click", () => refreshData());
    }

    if (els.itemDialog) {
      els.itemDialog.addEventListener("close", onItemDialogClose);
      els.itemDialog.addEventListener("click", (event) => {
        if (event.target === els.itemDialog) els.itemDialog.close();
      });
      els.itemDialog.addEventListener("input", (event) => {
        const input = event.target?.closest?.("[data-offer-search]");
        if (!input || !state.currentItemSlug) return;
        const caret = typeof input.selectionStart === "number" ? input.selectionStart : null;
        state.offerSearch = input.value;
        state.offerLimit = OFFER_INITIAL_LIMIT;
        state.similarLimit = OFFER_INITIAL_LIMIT;
        state.similarAutoDismissed = false;
        renderItemDialogBody(state.currentItemSlug);
        const next = els.itemDialogContent.querySelector("[data-offer-search]");
        if (next) {
          next.focus();
          if (caret != null) {
            try {
              next.setSelectionRange(caret, caret);
            } catch {
              // Some input types do not expose selection ranges.
            }
          }
        }
      });
      els.itemDialog.addEventListener("change", (event) => {
        const select = event.target?.closest?.("[data-offer-sort]");
        if (!select || !state.currentItemSlug) return;
        const value = select.value;
        state.offerSort = OFFER_SORT_LABELS[value] ? value : "unit";
        state.offerLimit = OFFER_INITIAL_LIMIT;
        state.similarLimit = OFFER_INITIAL_LIMIT;
        renderItemDialogBody(state.currentItemSlug);
        const next = els.itemDialogContent.querySelector("[data-offer-sort]");
        if (next) next.focus();
      });
    }
    if (els.itemDialogClose) {
      els.itemDialogClose.addEventListener("click", () => {
        if (els.itemDialog.open) els.itemDialog.close();
      });
    }

    if (els.watchDialog) {
      els.watchDialog.addEventListener("close", () => {
        if (!els.itemDialog || !els.itemDialog.open) {
          document.documentElement.classList.remove("modal-open");
        }
      });
      els.watchDialog.addEventListener("click", (event) => {
        if (event.target === els.watchDialog) closeWatchDialog();
      });
    }
    if (els.watchClose) {
      els.watchClose.addEventListener("click", closeWatchDialog);
    }
    if (els.watchCancel) {
      els.watchCancel.addEventListener("click", closeWatchDialog);
    }
    if (els.watchRemove) {
      els.watchRemove.addEventListener("click", removeWatchFromForm);
    }
    if (els.watchForm) {
      els.watchForm.addEventListener("submit", (event) => {
        event.preventDefault();
        saveWatchFromForm();
      });
    }
    if (els.watchInput) {
      els.watchInput.addEventListener("input", () => showWatchError(""));
    }

    const priceHelpDialog = $("#price-help-dialog");
    if (priceHelpDialog) {
      priceHelpDialog.addEventListener("click", (event) => {
        if (event.target === priceHelpDialog) closePriceHelpDialog();
      });
      priceHelpDialog.addEventListener("close", () => {
        document.documentElement.classList.remove("modal-open");
      });
      const helpClose = $("#price-help-close");
      if (helpClose) helpClose.addEventListener("click", closePriceHelpDialog);
    }
    const updateReload = $("#update-reload");
    if (updateReload) updateReload.addEventListener("click", () => location.reload());
    const updateDismiss = $("#update-dismiss");
    if (updateDismiss) {
      updateDismiss.addEventListener("click", () => {
        const banner = $("#update-banner");
        if (banner) banner.hidden = true;
      });
    }
    document.addEventListener(
      "toggle",
      (event) => {
        const details = event.target;
        if (!(details instanceof HTMLDetailsElement)) return;
        if (!details.classList.contains("recipe-disclosure")) return;
        const slug = details.getAttribute("data-recipe-slug");
        if (!slug) return;
        if (details.open) state.openRecipeSlugs.add(slug);
        else state.openRecipeSlugs.delete(slug);
      },
      true
    );
    registerSearchShortcut();
    initThemeToggle();

    setInterval(refreshTimeLabels, 60000);
  }

  const THEME_STORAGE_KEY = "cheapchop.theme.v1";

  function currentTheme() {
    return document.documentElement.dataset.theme === "dark" ? "dark" : "light";
  }

  function applyTheme(theme, persist = false) {
    const resolved = theme === "dark" ? "dark" : "light";
    document.documentElement.dataset.theme = resolved;
    const button = $("#theme-toggle");
    if (button) {
      const next = resolved === "dark" ? "light" : "dark";
      button.setAttribute("aria-pressed", String(resolved === "dark"));
      button.setAttribute("aria-label", `Switch to ${next} theme`);
      button.setAttribute("title", `Switch to ${next} theme`);
    }
    const meta = document.querySelector('meta[name="theme-color"]');
    if (meta) meta.setAttribute("content", resolved === "dark" ? "#161411" : "#f3eddf");
    if (persist) {
      try {
        localStorage.setItem(THEME_STORAGE_KEY, resolved);
      } catch {
        // Storage may be unavailable in private mode.
      }
    }
  }

  function initThemeToggle() {
    applyTheme(currentTheme(), false);
    const button = $("#theme-toggle");
    if (button) {
      button.addEventListener("click", () => {
        applyTheme(currentTheme() === "dark" ? "light" : "dark", true);
      });
    }
    if (typeof window.matchMedia === "function") {
      const media = window.matchMedia("(prefers-color-scheme: dark)");
      const onChange = (event) => {
        try {
          if (localStorage.getItem(THEME_STORAGE_KEY)) return;
        } catch {
          // Ignore storage failures and follow the system theme.
        }
        applyTheme(event.matches ? "dark" : "light", false);
      };
      if (typeof media.addEventListener === "function") {
        media.addEventListener("change", onChange);
      }
    }
  }

  function showUpdateBanner() {
    const banner = $("#update-banner");
    if (banner) banner.hidden = false;
  }

  function openPriceHelpDialog() {
    const dialog = $("#price-help-dialog");
    if (!dialog) return;
    if (!dialog.open) dialog.showModal();
    document.documentElement.classList.add("modal-open");
  }

  function closePriceHelpDialog() {
    const dialog = $("#price-help-dialog");
    if (!dialog) return;
    if (dialog.open) dialog.close();
    document.documentElement.classList.remove("modal-open");
  }

  function registerSearchShortcut() {
    document.addEventListener("keydown", (event) => {
      if (event.key !== "/" || event.metaKey || event.ctrlKey || event.altKey) return;
      if (event.defaultPrevented) return;
      if (els.itemDialog?.open || els.watchDialog?.open || $("#price-help-dialog")?.open) return;
      const target = event.target;
      if (
        target instanceof HTMLElement &&
        (target.isContentEditable ||
          ["INPUT", "TEXTAREA", "SELECT"].includes(target.tagName))
      ) {
        return;
      }
      event.preventDefault();
      const currentInput =
        state.currentView === "specials" ? $("#specials-search") : $("#catalogue-search");
      if (currentInput) {
        currentInput.focus();
        if (typeof currentInput.select === "function") currentInput.select();
        return;
      }
      state.focusSearchAfterRender = true;
      if (state.currentView === "catalogue") {
        renderMain("catalogue");
      } else {
        location.hash = "#/";
      }
    });
  }

  function registerServiceWorker() {
    if (!("serviceWorker" in navigator)) return;
    const secure = location.protocol === "https:" || ["localhost", "127.0.0.1", "[::1]"].includes(location.hostname);
    if (!secure) return;
    window.addEventListener("load", () => {
      navigator.serviceWorker
        .register(new URL("./sw.js", document.baseURI).href)
        .then((registration) => {
          if (registration.waiting && navigator.serviceWorker.controller) showUpdateBanner();
          registration.addEventListener("updatefound", () => {
            const installing = registration.installing;
            if (!installing) return;
            installing.addEventListener("statechange", () => {
              if (installing.state === "installed" && navigator.serviceWorker.controller) {
                showUpdateBanner();
              }
            });
          });
        })
        .catch(() => {
          // The app still works online without the service worker.
        });
    });
  }

  function init() {
    updateListBadges();
    updateWatchBadges();
    updateWatchCardMarkers();
    updateOfflineUi();
    updateInstallButtons();
    bindEvents();
    registerServiceWorker();
    refreshData({ initial: true });
  }

  init();
})();
