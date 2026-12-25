(function () {
  "use strict";

  const DATA = window.CHEAPCHOP_DATA;

  const stores = DATA.stores;
  const storeById = Object.fromEntries(stores.map((s) => [s.id, s]));
  const categoriesById = Object.fromEntries(DATA.categories.map((c) => [c.id, c]));
  const recipeById = Object.fromEntries(DATA.recipes.map((r) => [r.id, r]));
  const ALL_RECIPE_IDS = DATA.recipes.map((r) => r.id);

  const MODES = [
    { id: "smart", label: "Smart 2-stop" },
    { id: "split", label: "Cheapest split" },
    { id: "one", label: "One-stop" },
  ];

  const state = {
    concept: ["edit", "market", "sorted"].includes(location.hash.slice(1))
      ? location.hash.slice(1)
      : "edit",
    excluded: new Set(),
    recipes: new Set(ALL_RECIPE_IDS),
    editExpanded: new Set(),
    marketMode: "smart",
    marketCategory: "all",
    marketExpanded: new Set(),
    sortedMode: "smart",
    sortedStep: 1,
    ticked: new Set(),
  };

  let currentMarket = null;
  let currentSorted = null;

  // ── Small helpers ────────────────────────────────────────────────────────

  const round2 = (n) => Math.round((n + Number.EPSILON) * 100) / 100;
  const fmt = (n) => "$" + round2(Number(n)).toFixed(2);
  const plural = (n, word) => (n === 1 ? word : word + "s");
  const storeName = (id) => storeById[id].name;

  function toggleSet(set, id) {
    if (set.has(id)) set.delete(id);
    else set.add(id);
  }

  function lowestStore(item) {
    let best = null;
    let highest = null;
    for (const s of stores) {
      const p = item.prices[s.id];
      if (!p) continue;
      if (!best || p.price < best.price - 0.0001) best = { store: s.id, price: p.price };
      if (!highest || p.price > highest.price + 0.0001) highest = { store: s.id, price: p.price };
    }
    return {
      store: best.store,
      price: best.price,
      highPrice: highest.price,
      saving: round2(highest.price - best.price),
    };
  }

  // ── Basket maths ─────────────────────────────────────────────────────────

  function computeCore(items) {
    const oneTotals = stores.map((s) => ({
      store: s.id,
      total: round2(items.reduce((sum, item) => sum + item.prices[s.id].price, 0)),
    }));

    let oneBest = { ...oneTotals[0] };
    for (const rec of oneTotals) {
      if (rec.total < oneBest.total - 0.0001) oneBest = { ...rec };
    }

    const split = {
      total: 0,
      byStore: {},
      counts: {},
      picks: {},
      stops: [],
      mode: "split",
      label: "Cheapest split",
    };
    for (const s of stores) {
      split.byStore[s.id] = 0;
      split.counts[s.id] = 0;
    }
    for (const item of items) {
      const low = lowestStore(item);
      split.picks[item.id] = low.store;
      split.total = round2(split.total + low.price);
      split.byStore[low.store] = round2(split.byStore[low.store] + low.price);
      split.counts[low.store] += 1;
    }
    split.stops = stores.filter((s) => split.counts[s.id] > 0).map((s) => s.id);
    split.sub = split.stops.length ? split.stops.map(storeName).join(" + ") : "No stops yet";

    const pairs = [];
    for (let i = 0; i < stores.length; i += 1) {
      for (let j = i + 1; j < stores.length; j += 1) {
        const a = stores[i].id;
        const b = stores[j].id;
        let total = 0;
        const byStore = { [a]: 0, [b]: 0 };
        const counts = { [a]: 0, [b]: 0 };
        const picks = {};

        for (const item of items) {
          const pa = item.prices[a].price;
          const pb = item.prices[b].price;
          const pick = pa <= pb + 0.0001 ? a : b;
          const price = item.prices[pick].price;
          total = round2(total + price);
          byStore[pick] = round2(byStore[pick] + price);
          counts[pick] += 1;
          picks[item.id] = pick;
        }

        pairs.push({
          mode: "smart",
          stores: [a, b],
          label: "Smart 2-stop",
          sub: `${storeName(a)} + ${storeName(b)}`,
          total,
          byStore,
          counts,
          picks,
          stops: [a, b].filter((id) => counts[id] > 0),
        });
      }
    }

    const storeOrder = stores.map((s) => s.id);
    pairs.sort((x, y) => {
      if (Math.abs(x.total - y.total) > 0.001) return x.total - y.total;
      return storeOrder.indexOf(x.stores[0]) - storeOrder.indexOf(y.stores[0]) ||
        storeOrder.indexOf(x.stores[1]) - storeOrder.indexOf(y.stores[1]);
    });

    return { items, oneTotals, oneBest, split, pairs, bestPair: pairs[0] };
  }

  function planFromCore(core, mode) {
    if (mode === "split") {
      return { ...core.split, core };
    }

    if (mode === "one") {
      if (!core.items.length) {
        return {
          mode: "one",
          label: "One-stop",
          sub: "No stops yet",
          total: 0,
          picks: {},
          byStore: {},
          counts: {},
          stops: [],
          core,
        };
      }
      const id = core.oneBest.store;
      const total = core.oneBest.total;
      return {
        mode: "one",
        label: "One-stop",
        sub: storeName(id),
        total,
        picks: Object.fromEntries(core.items.map((item) => [item.id, id])),
        byStore: { [id]: total },
        counts: { [id]: core.items.length },
        stops: [id],
        core,
      };
    }

    if (!core.items.length) {
      return {
        mode: "smart",
        label: "Smart 2-stop",
        sub: "Coles + ALDI",
        total: 0,
        picks: {},
        byStore: {},
        counts: {},
        stops: [],
        core,
      };
    }

    return { ...core.bestPair, core };
  }

  function makePlan(items, mode) {
    return planFromCore(computeCore(items), mode);
  }

  function stopsBySpend(plan) {
    return plan.stops
      .slice()
      .sort((a, b) => (plan.byStore[b] || 0) - (plan.byStore[a] || 0));
  }

  function pickedPrice(item, plan) {
    const id = plan.picks[item.id];
    return id ? item.prices[id].price : 0;
  }

  function pantryCarryOver(items, plan) {
    return round2(
      items.reduce((sum, item) => {
        if (!plan.picks[item.id]) return sum;
        if (item.category !== "pantry") return sum;
        return sum + pickedPrice(item, plan);
      }, 0)
    );
  }

  function savingFromAddingStore(items, plan, candidateId) {
    if (!items.length || plan.stops.includes(candidateId)) return 0;
    const nextStops = [...plan.stops, candidateId];
    const nextTotal = round2(
      items.reduce(
        (sum, item) =>
          sum + Math.min(...nextStops.map((id) => item.prices[id].price)),
        0
      )
    );
    return round2(plan.total - nextTotal);
  }

  function planNarrative(plan) {
    const core = plan.core;

    if (!core.items.length) {
      return "Nothing in the basket yet — add a dinner or tick an item back in.";
    }

    const one = core.oneBest;
    const pair = core.bestPair;
    const split = core.split;
    const oneName = storeName(one.store);
    const pairNames = pair.stores.map(storeName).join(" + ");

    if (plan.mode === "smart") {
      const extraVsSplit = round2(plan.total - split.total);
      const lessThanOne = round2(one.total - plan.total);
      const splitCompare =
        extraVsSplit > 0.004
          ? `only ${fmt(extraVsSplit)} more than chasing every cheapest item across ${split.stops.length} stores`
          : `the same as chasing every cheapest item across ${split.stops.length} stores`;
      return `Two stops (${pairNames}) total ${fmt(plan.total)}. That's ${fmt(lessThanOne)} less than the best one-stop (${oneName}) and ${splitCompare}.`;
    }

    if (plan.mode === "split") {
      const extraStops = Math.max(0, split.stops.length - pair.stops.length);
      const extraCost = round2(pair.total - split.total);
      if (extraStops === 0 || extraCost <= 0.004) {
        return `Every item at its lowest price: ${fmt(plan.total)} across ${split.stops.length} ${plural(split.stops.length, "store")} — the same stops as the smart two-stop.`;
      }
      return `Every item at its lowest price: ${fmt(plan.total)} across ${split.stops.length} ${plural(split.stops.length, "store")}. That's ${fmt(one.total - plan.total)} below the best one-stop, but it adds ${extraStops} ${plural(extraStops, "stop")} to save just ${fmt(extraCost)} more than the smart two-stop.`;
    }

    const pairSaving = round2(one.total - pair.total);
    if (pairSaving <= 0.004) {
      return `One trolley at ${oneName}: ${fmt(plan.total)}. One stop is already the best plan for this basket.`;
    }
    return `One trolley at ${oneName}: ${fmt(plan.total)}. A two-stop shop (${pairNames}) would save another ${fmt(pairSaving)}.`;
  }

  function basketItems() {
    return DATA.items.filter((item) => !state.excluded.has(item.id));
  }

  function sortedRequired(item) {
    return item.always || item.recipes.some((id) => state.recipes.has(id));
  }

  function sortedItems() {
    return DATA.items.filter(
      (item) => !state.excluded.has(item.id) && sortedRequired(item)
    );
  }

  // ── Edit recipes (rendered once; native <details> keeps its open state) ──

  function renderEditRecipes() {
    const el = document.getElementById("edit-recipes");
    if (!el) return;

    el.innerHTML = DATA.recipes
      .map(
        (r) => `<article class="recipe-card">
  <div class="recipe-card__art tone-${r.tone}">
    <span class="recipe-card__slot">${r.slot} · Dinner ${r.num}</span>
    <span class="recipe-card__emoji" aria-hidden="true">${r.emoji}</span>
    <span class="recipe-card__time">${r.time}</span>
  </div>
  <div class="recipe-card__body">
    <h3 class="recipe-card__title">${r.title}</h3>
    <p class="recipe-card__desc">${r.description}</p>
    <div class="recipe-card__meta"><span>⏱ ${r.time}</span><span>${r.serves}</span></div>
    <div class="chip-row">${r.uses.map((u) => `<span class="chip">${u}</span>`).join("")}</div>
    <details class="recipe-card__details">
      <summary>Method</summary>
      <ol>${r.steps.map((step) => `<li>${step}</li>`).join("")}</ol>
    </details>
  </div>
</article>`
      )
      .join("");
  }

  // ── Concept A: The Weekly Edit ───────────────────────────────────────────

  function compareStripHtml(item, off, plan) {
    const low = lowestStore(item);
    const cells = stores
      .map((s) => {
        const p = item.prices[s.id];
        const isLow = Math.abs(p.price - low.price) < 0.005;
        const isPick = !off && plan.picks[item.id] === s.id;
        return `<div class="compare-cell ${isLow ? "is-low" : ""} ${isPick ? "is-pick" : ""}">
  <div class="compare-cell__top">
    <span class="compare-cell__store"><i class="store-dot" style="background:${s.color}"></i>${s.name}</span>
    ${isLow ? '<span class="micro-tag micro-tag--low">Lowest</span>' : ""}
  </div>
  <div class="compare-cell__price">${fmt(p.price)}</div>
  <div class="compare-cell__basis">${p.basis}</div>
  <div class="compare-cell__status ${p.status}">${p.status === "live" ? "Live price" : "Draft price"}</div>
  ${isPick ? '<div class="compare-cell__pick">Your buy in this plan</div>' : ""}
</div>`;
      })
      .join("");
    return `<div class="compare-strip">${cells}</div>`;
  }

  function updateEdit(displayItems, items, plan) {
    const core = plan.core;
    const heroTotal = document.getElementById("edit-hero-total");
    const heroStores = document.getElementById("edit-hero-stores");
    const heroOneStop = document.getElementById("edit-hero-onestop");
    const heroSave = document.getElementById("edit-hero-save");

    if (heroTotal) heroTotal.textContent = fmt(plan.total);
    if (heroStores) {
      heroStores.textContent = items.length
        ? `${plan.sub} · ${items.length} ${plural(items.length, "item")}`
        : "Nothing in the basket";
    }
    if (heroOneStop) heroOneStop.textContent = fmt(core.oneBest.total);
    if (heroSave) {
      const diff = round2(core.oneBest.total - plan.total);
      heroSave.textContent = diff > 0.004 ? `${fmt(diff)} vs one-stop` : "Best one-stop";
    }

    // Basket list — show every item so excluded ones can be ticked back on.
    const listEl = document.getElementById("edit-basket-list");
    if (listEl) {
      let html = "";
      for (const cat of DATA.categories) {
        const catItems = displayItems.filter((item) => item.category === cat.id);
        if (!catItems.length) continue;

        html += `<section class="basket-cat">
  <div class="basket-cat__head"><h3>${cat.label}</h3><span>${cat.sub} · ${catItems.length} ${plural(catItems.length, "item")}</span></div>`;

        for (const item of catItems) {
          const off = state.excluded.has(item.id);
          const expanded = state.editExpanded.has(item.id);
          const pickId = plan.picks[item.id];
          const pickStore = pickId ? storeById[pickId] : null;
          const price = pickId
            ? item.prices[pickId].price
            : lowestStore(item).price;

          html += `<div class="basket-item ${off ? "is-off" : ""} ${expanded ? "is-expanded" : ""}">
  <div class="basket-item__row">
    <input class="basket-check" type="checkbox" data-action="edit-check" data-id="${item.id}" data-focus-key="edit-check-${item.id}" ${off ? "" : "checked"} aria-label="Include ${item.name} in the basket">
    <span class="basket-item__emoji" aria-hidden="true">${item.emoji}</span>
    <div class="basket-item__info">
      <div class="basket-item__name">${item.name} <span class="basket-item__variety">· ${item.variety}</span></div>
      <div class="basket-item__qty">Buy ${item.qtyLong}<span class="basket-item__why"> — ${item.why}</span></div>
    </div>
    <div class="basket-item__buy">
      <span class="basket-item__price">${fmt(price)}</span>
      <span class="basket-item__store">${pickStore ? `<i class="store-dot" style="background:${pickStore.color}"></i>${pickStore.name}${off ? " · removed" : ""}` : "Removed"}</span>
      <button type="button" class="link-btn" data-action="toggle-edit-detail" data-id="${item.id}" data-focus-key="edit-detail-${item.id}" aria-expanded="${expanded}">${expanded ? "Hide prices" : "Compare prices"} ${expanded ? "↑" : "↓"}</button>
    </div>
  </div>
  ${expanded ? compareStripHtml(item, off, plan) : ""}
</div>`;
        }

        html += "</section>";
      }
      listEl.innerHTML =
        html ||
        '<p class="micro">Everything is unchecked. Tick items back on — or switch to Step 1 in another concept — to rebuild the basket.</p>';
    }

    // Basket receipt
    const receiptEl = document.getElementById("edit-basket-receipt");
    if (receiptEl) {
      const stopRows = stopsBySpend(plan)
        .map((id) => {
          const s = storeById[id];
          return `<div class="receipt-store">
  <i class="store-dot" style="background:${s.color}"></i>
  <span class="receipt-store__name">${s.name}</span>
  <span class="receipt-store__count">${plan.counts[id]} ${plural(plan.counts[id], "item")}</span>
  <strong>${fmt(plan.byStore[id])}</strong>
</div>`;
        })
        .join("");
      const pantry = pantryCarryOver(items, plan);

      receiptEl.innerHTML = `<div class="basket-receipt__head">
  <span class="eyebrow">Your basket</span>
  <span class="pill pill--ink">${plan.label}</span>
</div>
<div class="basket-receipt__total">${fmt(plan.total)}</div>
<div class="basket-receipt__sub">${items.length ? `${plan.sub} · ${items.length} ${plural(items.length, "item")}` : "Nothing in the basket yet"}</div>
<div class="receipt-stores">${stopRows || '<span class="micro">No stops yet.</span>'}</div>
<div class="receipt-rule"></div>
<div class="kv"><span>Best one-stop</span><span>${fmt(core.oneBest.total)} <small>${storeName(core.oneBest.store)}</small></span></div>
<div class="kv"><span>Cheapest every item</span><span>${fmt(core.split.total)} <small>${core.split.stops.length} ${plural(core.split.stops.length, "store")}</small></span></div>
<div class="kv"><span>Pantry carry-over</span><span>${fmt(pantry)}</span></div>
<div class="basket-receipt__actions">
  <button type="button" class="btn btn--ink btn--full" data-action="edit-copy" data-focus-key="edit-copy">Copy basket list</button>
  <a class="btn btn--ghost btn--full" href="#edit-shop">Where to shop ↓</a>
</div>
<p class="micro">Live prices captured from Coles &amp; ALDI on 25 Dec 2026 are marked “live”. Everything else is a draft estimate for this concept.</p>`;
    }

    // Where to shop cards
    const plansEl = document.getElementById("edit-plans");
    const splitEl = document.getElementById("edit-shop-split");
    if (plansEl) {
      const smart = planFromCore(core, "smart");
      const one = planFromCore(core, "one");
      const split = planFromCore(core, "split");
      const smartExtraStops = Math.max(0, split.stops.length - smart.stops.length);
      const oneDiff = round2(one.total - smart.total);
      const splitDiff = round2(smart.total - split.total);

      const smartDesc = items.length
        ? `${smart.stops.length} ${plural(smart.stops.length, "stop")} · ${fmt(core.oneBest.total - smart.total)} less than the best one-stop`
        : "Nothing in the basket yet";
      const oneDesc = items.length
        ? `1 stop · ${oneDiff > 0.004 ? `${fmt(oneDiff)} more than the smart two-stop` : "matches the smart plan"}`
        : "Nothing in the basket yet";
      const splitDesc = items.length
        ? `${split.stops.length} ${plural(split.stops.length, "stop")} · ${splitDiff > 0.004 ? `${fmt(splitDiff)} less than smart, for ${smartExtraStops} extra ${plural(smartExtraStops, "stop")}` : "same price as smart"}`
        : "Nothing in the basket yet";

      plansEl.innerHTML = `<article class="plan-card plan-card--dark">
  <div class="plan-card__top"><span class="eyebrow">The smart shop</span><span class="pill pill--yellow">Recommended</span></div>
  <div class="plan-card__total">${fmt(smart.total)}</div>
  <div class="plan-card__stores">${smart.sub}</div>
  <p>${smartDesc}. ${items.length ? "Most of the saving comes from buying Coles produce specials and doing the rest at ALDI." : ""}</p>
  <button type="button" class="btn btn--paper btn--full" data-action="edit-copy" data-focus-key="edit-copy-plan" ${items.length ? "" : "disabled"}>Copy this plan</button>
</article>
<article class="plan-card">
  <div class="plan-card__top"><span class="eyebrow">One-stop</span></div>
  <div class="plan-card__total">${fmt(one.total)}</div>
  <div class="plan-card__stores">${one.sub}</div>
  <p>${oneDesc}. ${items.length ? "The easiest option if you only want one trolley — and still cheaper than a Coles-only or Woolworths-only shop." : ""}</p>
</article>
<article class="plan-card">
  <div class="plan-card__top"><span class="eyebrow">Every item at its lowest</span></div>
  <div class="plan-card__total">${fmt(split.total)}</div>
  <div class="plan-card__stores">${split.sub}</div>
  <p>${splitDesc}. ${items.length ? "The table stakes: four stops to shave off the last few dollars." : ""}</p>
</article>`;

      if (splitEl) {
        splitEl.innerHTML = smart.stops
          .slice()
          .sort((a, b) => smart.byStore[b] - smart.byStore[a])
          .map((id) => {
            const s = storeById[id];
            const its = items.filter((item) => smart.picks[item.id] === id);
            return `<div class="split-card">
  <div class="split-card__head">
    <span class="store-dot big" style="background:${s.color}"></span>
    <h3>${s.name}</h3>
    <span class="pill pill--paper">${its.length} ${plural(its.length, "item")}</span>
    <strong>${fmt(smart.byStore[id])}</strong>
  </div>
  <p class="split-card__role">${s.role}</p>
  <div class="chip-row">${its.map((item) => `<span class="chip">${item.name}</span>`).join("")}</div>
</div>`;
          })
          .join("");
      }
    }
  }

  // ── Concept B: The Market Table ──────────────────────────────────────────

  function marketSummaryHtml(plan) {
    const core = plan.core;
    const modes = MODES.map(
      (m) => `<button type="button" class="${plan.mode === m.id ? "is-active" : ""}" data-action="market-mode" data-mode="${m.id}" data-focus-key="market-mode-${m.id}" aria-pressed="${plan.mode === m.id}">${m.label}</button>`
    ).join("");

    const storePills = stopsBySpend(plan)
      .map((id) => {
        const s = storeById[id];
        return `<span class="summary-store"><i class="store-dot" style="background:${s.color}"></i>${s.name}<strong>${fmt(plan.byStore[id])}</strong></span>`;
      })
      .join("");

    return `<div class="market-summary__top">
  <div>
    <span class="market-summary__label">Your shop · ${DATA.meta.weekShort}</span>
    <h2 class="market-summary__total">${fmt(plan.total)}</h2>
    <p class="market-summary__plan">${plan.label}${plan.sub ? ` · ${plan.sub}` : ""}${core.items.length ? ` · ${core.items.length} ${plural(core.items.length, "item")}` : ""}</p>
  </div>
  <div class="mode-switch" role="group" aria-label="Shopping mode">${modes}</div>
</div>
<p class="market-summary__insight">${planNarrative(plan)}</p>
<div class="summary-stores">${storePills || '<span class="summary-store">No stops yet</span>'}</div>`;
  }

  function marketRailHtml() {
    const total = DATA.items.length;
    const catButtons = [`<button type="button" class="rail-cat ${state.marketCategory === "all" ? "is-active" : ""}" data-action="market-cat" data-cat="all" data-focus-key="market-cat-all"><span>All items</span><span class="rail-cat__count">${total}</span></button>`]
      .concat(
        DATA.categories.map((cat) => {
          const count = DATA.items.filter((item) => item.category === cat.id).length;
          return `<button type="button" class="rail-cat ${state.marketCategory === cat.id ? "is-active" : ""}" data-action="market-cat" data-cat="${cat.id}" data-focus-key="market-cat-${cat.id}"><span>${cat.label}</span><span class="rail-cat__count">${count}</span></button>`;
        })
      )
      .join("");

    return `<div class="rail-card">
  <div class="rail-title">Contents</div>
  ${catButtons}
</div>
<div class="rail-card">
  <div class="rail-title">Legend</div>
  <div class="rail-legend">
    <div class="legend-line"><span class="legend-swatch legend-swatch--low"></span><span>Lowest price for that item</span></div>
    <div class="legend-line"><span class="legend-swatch legend-swatch--pick"></span><span>Your buy in the current mode</span></div>
    <div class="legend-line"><span class="status-dot live"></span><span>Live price captured 25 Dec 2026</span></div>
    <div class="legend-line"><span class="status-dot draft"></span><span>Draft estimate for this concept</span></div>
  </div>
</div>
<div class="rail-card rail-data">
  <div class="rail-title">Data health</div>
  <p><strong>${DATA.meta.liveCount} of ${DATA.meta.priceCount}</strong> prices were captured live from Coles and ALDI on 25 Dec 2026. The rest are draft estimates.</p>
  <button type="button" class="link-btn" data-action="open-notes" data-focus-key="rail-notes">Read the data notes →</button>
</div>`;
  }

  function marketDetailHtml(item, low) {
    const tags = [];
    if (item.always) tags.push(item.recipes.length ? "Breakfast / staple" : "Staple");
    for (const rid of item.recipes) {
      const r = recipeById[rid];
      if (r) tags.push(`${r.slot} · ${r.title}`);
    }

    const sourceRows = stores
      .map((s) => {
        const p = item.prices[s.id];
        const isLow = Math.abs(p.price - low.price) < 0.005;
        return `<li class="${isLow ? "is-low" : ""}">
  <span class="source-store"><i class="store-dot" style="background:${s.color}"></i>${s.name}</span>
  <span class="source-price">${fmt(p.price)}<small>${p.basis}</small></span>
  <span class="source-tag ${p.status}">${p.status}</span>
  <span class="source-text">${p.source}</span>
</li>`;
      })
      .join("");

    return `<div class="market-detail" id="detail-${item.id}">
  <div class="market-detail__why">
    <div class="detail-label">Why it’s here</div>
    <p>${item.why}</p>
    <div class="chip-row">${tags.map((t) => `<span class="chip">${t}</span>`).join("")}</div>
  </div>
  <div class="market-detail__prices">
    <div class="detail-label">Price notes</div>
    <ul class="source-list">${sourceRows}</ul>
  </div>
</div>`;
  }

  function marketTableHtml(items, plan) {
    const cats =
      state.marketCategory === "all"
        ? DATA.categories
        : DATA.categories.filter((cat) => cat.id === state.marketCategory);

    let body = "";

    for (const cat of cats) {
      const its = items.filter((item) => item.category === cat.id);
      if (!its.length) continue;

      body += `<tbody>
<tr class="cat-row"><td colspan="8"><span>${cat.label}</span><span>${cat.sub} · ${its.length} ${plural(its.length, "item")}</span></td></tr>`;

      for (const item of its) {
        const off = state.excluded.has(item.id);
        const expanded = state.marketExpanded.has(item.id);
        const low = lowestStore(item);
        const pickId = off ? null : plan.picks[item.id];

        const priceCells = stores
          .map((s) => {
            const p = item.prices[s.id];
            const isLow = Math.abs(p.price - low.price) < 0.005;
            const isPick = pickId === s.id;
            return `<td class="price-cell ${isLow ? "is-cheapest" : ""} ${isPick ? "is-picked" : ""}">
  <div class="price-inner">
    <span class="price-main">${fmt(p.price)}</span>
    <span class="price-basis">${p.basis}</span>
    <span class="price-status ${p.status}"><i class="status-dot ${p.status}"></i>${p.status === "live" ? "live" : "draft"}</span>
  </div>
</td>`;
          })
          .join("");

        const bestHtml = `<span class="low-line">Low: <strong>${storeName(low.store)}</strong> · save ${fmt(low.saving)}</span>
<span class="buy-line">${pickId ? `Buy: <strong>${storeName(pickId)}</strong>` : "Removed from basket"}</span>`;

        body += `<tr class="market-row ${off ? "is-off" : ""}">
  <td class="check-col"><input type="checkbox" class="market-check" data-action="market-check" data-id="${item.id}" data-focus-key="market-check-${item.id}" ${off ? "" : "checked"} aria-label="Include ${item.name} in the basket"></td>
  <td class="item-cell">
    <button type="button" class="item-btn" data-action="toggle-market-detail" data-id="${item.id}" data-focus-key="market-detail-${item.id}" aria-expanded="${expanded}" aria-controls="detail-${item.id}">
      <span class="item-emoji" aria-hidden="true">${item.emoji}</span>
      <span class="item-text"><span class="item-name">${item.name}</span><span class="item-variety">${item.variety}</span></span>
      <span class="item-chevron" aria-hidden="true">${expanded ? "−" : "+"}</span>
    </button>
  </td>
  <td class="qty-cell">${item.qty}</td>
  ${priceCells}
  <td class="best-cell">${bestHtml}</td>
</tr>`;

        if (expanded) {
          body += `<tr class="detail-row"><td colspan="8">${marketDetailHtml(item, low)}</td></tr>`;
        }
      }

      body += "</tbody>";
    }

    if (!body) {
      body = `<tbody><tr><td colspan="8" style="padding:22px;text-align:center;color:#6d7f72;font-size:12.5px;">Nothing in this section.</td></tr></tbody>`;
    }

    return `<table class="market-table">
  <thead>
    <tr>
      <th class="col-check"><span class="sr-only">Include</span></th>
      <th class="col-item">Item</th>
      <th class="col-qty">Qty</th>
      ${stores.map((s) => `<th class="col-price">${s.name}</th>`).join("")}
      <th class="col-best">Cheapest / your buy</th>
    </tr>
  </thead>
  ${body}
</table>`;
  }

  function updateMarket(items, plan) {
    const summaryEl = document.getElementById("market-summary");
    if (summaryEl) summaryEl.innerHTML = marketSummaryHtml(plan);

    const railEl = document.getElementById("market-rail");
    if (railEl) railEl.innerHTML = marketRailHtml();

    const titleEl = document.getElementById("market-toolbar-title");
    if (titleEl) {
      const catLabel =
        state.marketCategory === "all"
          ? "All items"
          : categoriesById[state.marketCategory].label;
      const catSub =
        state.marketCategory === "all"
          ? `${DATA.items.length} items · ${plan.stops.length} ${plural(plan.stops.length, "stop")} in ${plan.label.toLowerCase()}`
          : `${categoriesById[state.marketCategory].sub} · ${items.filter((i) => i.category === state.marketCategory).length} items`;
      titleEl.innerHTML = `<h2>${catLabel}</h2><span>${catSub}</span>`;
    }

    const copyBtn = document.getElementById("market-copy");
    if (copyBtn) copyBtn.disabled = items.length === 0;

    const tableEl = document.getElementById("market-table");
    if (tableEl) tableEl.innerHTML = marketTableHtml(DATA.items, plan);
  }

  // ── Concept C: Week, Sorted ──────────────────────────────────────────────

  function modeSwitchHtml(mode, action, prefix) {
    return `<div class="mode-switch mode-switch--dark" role="group" aria-label="Shopping plan">${MODES.map(
      (m) => `<button type="button" class="${mode === m.id ? "is-active" : ""}" data-action="${action}" data-mode="${m.id}" data-focus-key="${prefix}-mode-${m.id}" aria-pressed="${mode === m.id}">${m.label}</button>`
    ).join("")}</div>`;
  }

  function sortedMiniHtml(items, plan) {
    const core = plan.core;
    const saving = round2(core.oneBest.total - plan.total);
    return `<div class="sorted-mini__top">
  <span class="eyebrow eyebrow--yellow">This week’s plan</span>
  <span class="pill pill--dark-soft">${plan.label}</span>
</div>
<div class="sorted-mini__total">${fmt(plan.total)}</div>
<div class="sorted-mini__stores">${items.length ? `${plan.sub} · ${items.length} ${plural(items.length, "item")}` : "Your basket is empty"}</div>
<div class="sorted-mini__meta">
  <span>Best one-stop ${fmt(core.oneBest.total)}</span>
  <span>${saving > 0.004 ? `Save <strong>${fmt(saving)}</strong>` : "One stop only"}</span>
</div>`;
  }

  function sortedStep1Html() {
    const count = state.recipes.size;

    const cards = DATA.recipes
      .map((r) => {
        const active = state.recipes.has(r.id);
        return `<button type="button" class="pick-card ${active ? "is-selected" : ""}" data-action="sorted-recipe" data-id="${r.id}" data-focus-key="sorted-recipe-${r.id}" aria-pressed="${active}">
  <span class="pick-card__art tone-${r.tone}">
    <span class="pick-card__slot">${r.slot} · ${r.time}</span>
    <span class="pick-card__emoji" aria-hidden="true">${r.emoji}</span>
    <span class="pick-check" aria-hidden="true">${active ? "✓" : ""}</span>
  </span>
  <span class="pick-card__body">
    <span class="pick-card__title">${r.title}</span>
    <span class="pick-card__desc">${r.description}</span>
    <span class="pick-card__meta"><span>${r.serves}</span><span>${r.uses.length} ingredients</span></span>
    <span class="chip-row">${r.uses.map((u) => `<span class="chip chip--dark">${u}</span>`).join("")}</span>
  </span>
</button>`;
      })
      .join("");

    const hint =
      count === 0
        ? "No dinners selected — your basket will be breakfast and staples only."
        : count === 1
        ? "One dinner selected — add another, or keep it simple."
        : "Tip: two dinners cover two lunches, so four dinners is a light week of cooking.";

    return `<div class="sorted-stage__head">
  <div>
    <span class="eyebrow eyebrow--yellow">Step 1 · Pick dinners</span>
    <h2>What are we cooking?</h2>
    <p>Four easy summer dinners. Turn off anything that doesn’t appeal; breakfast and staples stay in.</p>
  </div>
  <span class="sorted-count-pill">${count} of ${DATA.recipes.length} dinners</span>
</div>
<div class="pick-grid">${cards}</div>
<div class="sorted-breakfast">
  <span aria-hidden="true">🥣</span>
  <div>
    <strong>Breakfast + staples are always in</strong>
    <p>Yoghurt, strawberries, nectarines, mango, eggs, sourdough, potatoes and olive oil. The basket adapts as you toggle dinners above.</p>
  </div>
</div>
<div class="sorted-actions">
  <span class="sorted-hint">${hint}</span>
  <button type="button" class="btn btn--yellow" data-action="sorted-step" data-step="2" data-focus-key="sorted-next-2">Build my basket →</button>
</div>`;
  }

  function sortedStep2Html(items, plan) {
    const core = plan.core;
    const pantry = pantryCarryOver(items, plan);

    const receiptRows = stopsBySpend(plan)
      .map((id) => {
        const s = storeById[id];
        return `<div class="sorted-receipt__row">
  <i class="store-dot" style="background:${s.color}"></i>
  <span>${s.name}</span>
  <span>${plan.counts[id]} ${plural(plan.counts[id], "item")}</span>
  <strong>${fmt(plan.byStore[id])}</strong>
</div>`;
      })
      .join("");

    const groups = stopsBySpend(plan)
      .map((id) => {
        const s = storeById[id];
        const its = items.filter((item) => plan.picks[item.id] === id);

        const rows = its
          .map(
            (item) => `<div class="sorted-item">
  <input type="checkbox" data-action="sorted-check" data-id="${item.id}" data-focus-key="sorted-check-${item.id}" checked aria-label="Include ${item.name}">
  <span class="sorted-item__emoji" aria-hidden="true">${item.emoji}</span>
  <div class="sorted-item__info">
    <div class="sorted-item__name">${item.name} <span>· ${item.variety}</span></div>
    <div class="sorted-item__why">${item.why}</div>
  </div>
  <div class="sorted-item__price">${fmt(item.prices[id].price)}</div>
</div>`
          )
          .join("");

        return `<div class="sorted-store-group">
  <div class="sorted-store-group__head">
    <span class="store-heading"><i class="store-dot big" style="background:${s.color}"></i>${s.name}</span>
    <span class="store-total">${its.length} ${plural(its.length, "item")} · ${fmt(plan.byStore[id])}</span>
  </div>
  ${rows}
</div>`;
      })
      .join("");

    const removed =
      state.excluded.size > 0
        ? `<div class="sorted-removed">
  <span>${state.excluded.size} ${plural(state.excluded.size, "item")} removed from the basket.</span>
  <button type="button" class="link-btn link-btn--light" data-action="restore-items" data-focus-key="sorted-restore">Restore all</button>
</div>`
        : "";

    const empty = items.length
      ? ""
      : `<div class="sorted-empty">Nothing in the basket yet. ${state.recipes.size === 0 ? "Pick a dinner in step 1" : "Restore removed items below"} to get started.</div>`;

    return `<div class="sorted-stage__head">
  <div>
    <span class="eyebrow eyebrow--yellow">Step 2 · Your basket</span>
    <h2>${items.length} ${plural(items.length, "item")}, sorted.</h2>
    <p>${items.length ? `${plan.label}${plan.sub ? ` · ${plan.sub}` : ""}. Uncheck anything you already have; the total updates.` : "Your basket is empty right now."}</p>
  </div>
  ${modeSwitchHtml(state.sortedMode, "sorted-mode", "sorted")}
</div>
<div class="sorted-two-col">
  <div class="sorted-list">
    ${empty}
    ${groups}
    ${removed}
  </div>
  <aside class="sorted-receipt">
    <span class="eyebrow eyebrow--yellow">Your total</span>
    <div class="sorted-receipt__total">${fmt(plan.total)}</div>
    <div class="sorted-receipt__sub">${plan.label}${plan.sub ? ` · ${plan.sub}` : ""}</div>
    <div class="sorted-receipt__list">${receiptRows || '<div class="sorted-receipt__sub">No stops yet</div>'}</div>
    <div class="sorted-receipt__rule"></div>
    <div class="sorted-kv"><span>Best one-stop</span><span>${fmt(core.oneBest.total)} <small>${storeName(core.oneBest.store)}</small></span></div>
    <div class="sorted-kv"><span>Split every item</span><span>${fmt(core.split.total)} <small>${core.split.stops.length} ${plural(core.split.stops.length, "stop")}</small></span></div>
    <div class="sorted-kv"><span>Pantry carry-over</span><span>${fmt(pantry)}</span></div>
    <div class="sorted-receipt__actions">
      <button type="button" class="btn btn--yellow btn--full" data-action="sorted-step" data-step="3" data-focus-key="sorted-next-3" ${items.length ? "" : "disabled"}>Where to shop →</button>
      <button type="button" class="btn btn--ghost-light btn--full" data-action="sorted-copy" data-focus-key="sorted-copy" ${items.length ? "" : "disabled"}>Copy basket list</button>
      <button type="button" class="link-btn link-btn--light" data-action="sorted-step" data-step="1" data-focus-key="sorted-back-1">← Change dinners</button>
    </div>
  </aside>
</div>`;
  }

  function sortedStep3Html(items, plan) {
    const totalItems = items.length;
    const tickedCount = items.filter((item) => state.ticked.has(item.id)).length;
    const pct = totalItems ? Math.round((tickedCount / totalItems) * 100) : 0;

    const cards = stopsBySpend(plan)
      .map((id, idx) => {
        const s = storeById[id];
        const its = items.filter((item) => plan.picks[item.id] === id);
        const count = its.length;

        const rows = its
          .map((item) => {
            const ticked = state.ticked.has(item.id);
            return `<button type="button" class="tick-item ${ticked ? "is-ticked" : ""}" data-action="sorted-tick" data-id="${item.id}" data-focus-key="sorted-tick-${item.id}" aria-pressed="${ticked}">
  <span class="tick-box" aria-hidden="true">${ticked ? "✓" : ""}</span>
  <span class="tick-info"><strong>${item.name}</strong><small>${item.qtyLong} · ${item.why}</small></span>
  <span class="tick-price">${fmt(item.prices[id].price)}</span>
</button>`;
          })
          .join("");

        return `<div class="shop-card">
  <div class="shop-card__head">
    <div>
      <span class="shop-card__role">${idx === 0 ? "Main shop" : "Top-up"}</span>
      <h3><i class="store-dot big" style="background:${s.color}"></i>${s.name}</h3>
    </div>
    <div class="shop-card__total">${fmt(plan.byStore[id])}<small>${count} ${plural(count, "item")}</small></div>
  </div>
  <div class="tick-list">${rows}</div>
</div>`;
      })
      .join("");

    const extras = stores
      .filter((s) => !plan.stops.includes(s.id))
      .map((s) => ({ s, save: savingFromAddingStore(items, plan, s.id) }))
      .sort((a, b) => b.save - a.save);

    const extraHtml =
      items.length && extras.length
        ? `<div class="extra-stops">${extras
            .map(
              ({ s, save }) => `<div class="extra-stop">
  <div>
    <strong><i class="store-dot" style="background:${s.color}"></i>Add ${s.name}?</strong>
    <p>${save > 0.004 ? `Would save ${fmt(save)} — for one more stop.` : "No extra saving in this basket right now."}</p>
  </div>
  <span class="extra-stop__tag ${save > 0.004 ? "" : "is-zero"}">${save > 0.004 ? `+${fmt(save)} saved` : "not worth it"}</span>
</div>`
            )
            .join("")}</div>`
        : "";

    const body =
      totalItems === 0
        ? `<div class="sorted-empty">Nothing to shop for yet. Go back to step 2 and restore an item, or add a dinner in step 1.</div>`
        : `<div class="sorted-progress">
  <span>${tickedCount} of ${totalItems} ticked off</span>
  <div class="sorted-progress__track"><div class="sorted-progress__fill" style="width:${pct}%"></div></div>
  <span>${pct}%</span>
</div>
<div class="shop-grid">${cards}</div>
<div class="sorted-insight">
  <strong>Why this plan</strong>
  <p>${planNarrative(plan)}</p>
</div>
${extraHtml}`;

    const heading =
      totalItems === 0
        ? "Nothing to shop for yet."
        : plan.stops.length <= 1
        ? "One trolley, done."
        : `${plan.stops.length} stops, ${fmt(plan.total)}.`;

    const sub =
      totalItems === 0
        ? "Go back and add a dinner or restore items."
        : "Tick things off as they go in the trolley. The list is ordered by where you’ll buy.";

    return `<div class="sorted-stage__head">
  <div>
    <span class="eyebrow eyebrow--yellow">Step 3 · Your shop</span>
    <h2>${heading}</h2>
    <p>${sub}</p>
  </div>
  ${modeSwitchHtml(state.sortedMode, "sorted-mode", "sorted")}
</div>
${body}
<div class="sorted-actions">
  <button type="button" class="btn btn--ghost-light" data-action="sorted-step" data-step="2" data-focus-key="sorted-back-2">← Back to basket</button>
  <div class="sorted-actions__group">
    <button type="button" class="btn btn--ghost-light" data-action="sorted-copy" data-focus-key="sorted-copy" ${totalItems ? "" : "disabled"}>Copy shop list</button>
    <button type="button" class="btn btn--yellow" data-action="sorted-start-over" data-focus-key="sorted-start-over">Start over</button>
  </div>
</div>`;
  }

  function updateSorted(items, plan) {
    const miniEl = document.getElementById("sorted-mini");
    if (miniEl) miniEl.innerHTML = sortedMiniHtml(items, plan);

    document.querySelectorAll(".sorted-step").forEach((btn) => {
      const step = Number(btn.dataset.step);
      btn.classList.toggle("is-active", step === state.sortedStep);
      btn.classList.toggle("is-done", step < state.sortedStep);
      btn.setAttribute("aria-current", step === state.sortedStep ? "step" : "false");
    });

    const stageEl = document.getElementById("sorted-stage");
    if (stageEl) {
      stageEl.innerHTML =
        state.sortedStep === 1
          ? sortedStep1Html()
          : state.sortedStep === 2
          ? sortedStep2Html(items, plan)
          : sortedStep3Html(items, plan);
    }
  }

  // ── Focus-preserving full render ─────────────────────────────────────────

  function renderAll() {
    const active = document.activeElement;
    const focusKey =
      active && active.getAttribute ? active.getAttribute("data-focus-key") : null;

    document.querySelectorAll(".concept").forEach((el) => {
      el.hidden = el.id !== `concept-${state.concept}`;
    });

    document.querySelectorAll('[data-action="concept"]').forEach((btn) => {
      const on = btn.dataset.concept === state.concept;
      btn.classList.toggle("is-active", on);
      btn.setAttribute("aria-current", on ? "page" : "false");
    });

    const editItems = basketItems();
    const editPlan = planFromCore(computeCore(editItems), "smart");
    updateEdit(DATA.items, editItems, editPlan);

    const marketItems = basketItems();
    const marketPlan = planFromCore(computeCore(marketItems), state.marketMode);
    currentMarket = { items: marketItems, plan: marketPlan };
    updateMarket(marketItems, marketPlan);

    const sItems = sortedItems();
    const sortedPlan = planFromCore(computeCore(sItems), state.sortedMode);
    currentSorted = { items: sItems, plan: sortedPlan };
    updateSorted(sItems, sortedPlan);

    if (focusKey) {
      const next = Array.from(document.querySelectorAll("[data-focus-key]")).find(
        (el) => el.dataset.focusKey === focusKey
      );
      if (next && !next.disabled) {
        next.focus({ preventScroll: true });
      }
    }
  }

  // ── Copy list / toast ────────────────────────────────────────────────────

  let toastTimer = null;

  function showToast(message) {
    const toast = document.getElementById("toast");
    if (!toast) return;
    toast.textContent = message;
    toast.classList.add("is-visible");
    clearTimeout(toastTimer);
    toastTimer = setTimeout(() => toast.classList.remove("is-visible"), 3000);
  }

  async function copyText(text) {
    try {
      if (navigator.clipboard && typeof navigator.clipboard.writeText === "function") {
        await navigator.clipboard.writeText(text);
        return true;
      }
    } catch (err) {
      // fall through to the textarea copy below
    }

    try {
      const ta = document.createElement("textarea");
      ta.value = text;
      ta.setAttribute("readonly", "");
      ta.style.position = "fixed";
      ta.style.top = "-1000px";
      ta.style.opacity = "0";
      document.body.appendChild(ta);
      ta.select();
      const ok = document.execCommand("copy");
      document.body.removeChild(ta);
      return ok;
    } catch (err) {
      return false;
    }
  }

  function buildListText(items, plan) {
    const lines = [
      `cheapchop — ${DATA.meta.weekShort} (${DATA.meta.household}, ${DATA.meta.location})`,
      `${plan.label}${plan.sub ? `: ${plan.sub}` : ""} — ${fmt(plan.total)}`,
      "",
    ];

    const stopIds = stopsBySpend(plan);
    for (const id of stopIds) {
      const s = storeById[id];
      lines.push(`${s.name} — ${fmt(plan.byStore[id])} (${plan.counts[id]} ${plural(plan.counts[id], "item")})`);
      const its = items.filter((item) => plan.picks[item.id] === id);
      for (const item of its) {
        lines.push(`  □ ${item.name} (${item.qtyLong}) — ${fmt(item.prices[id].price)}`);
      }
      lines.push("");
    }

    lines.push(`Total: ${fmt(plan.total)}`);
    lines.push(
      `Prototype snapshot (${DATA.meta.capturedAt}): live cells captured from Coles/ALDI; other prices are draft estimates.`
    );
    return lines.join("\n");
  }

  async function copyBasketList(source) {
    let items;
    let plan;

    if (source === "edit") {
      items = basketItems();
      plan = makePlan(items, "smart");
    } else if (source === "market") {
      if (!currentMarket) return;
      items = currentMarket.items;
      plan = currentMarket.plan;
    } else {
      if (!currentSorted) return;
      items = currentSorted.items;
      plan = currentSorted.plan;
    }

    if (!items.length) {
      showToast("Nothing to copy yet — your basket is empty.");
      return;
    }

    const text = buildListText(items, plan);
    const ok = await copyText(text);
    if (ok) {
      showToast(`Copied the ${plan.label.toLowerCase()} shop list.`);
    } else {
      openCopyFallback(text);
    }
  }

  // ── Dialog ───────────────────────────────────────────────────────────────

  const notesDialog = document.getElementById("notes-modal");
  const copyDialog = document.getElementById("copy-modal");
  const copyTextarea = document.getElementById("copy-textarea");

  function openNotes() {
    if (!notesDialog) return;
    if (typeof notesDialog.showModal === "function") notesDialog.showModal();
    else notesDialog.setAttribute("open", "");
    const closeBtn = notesDialog.querySelector(".notes-modal__close");
    if (closeBtn) closeBtn.focus({ preventScroll: true });
  }

  function closeNotes() {
    if (!notesDialog) return;
    if (typeof notesDialog.close === "function") notesDialog.close();
    else notesDialog.removeAttribute("open");
  }

  function openCopyFallback(text) {
    if (!copyDialog || !copyTextarea) return;
    copyTextarea.value = text;
    if (typeof copyDialog.showModal === "function") copyDialog.showModal();
    else copyDialog.setAttribute("open", "");
    copyTextarea.focus({ preventScroll: true });
    copyTextarea.select();
  }

  function closeCopy() {
    if (!copyDialog) return;
    if (typeof copyDialog.close === "function") copyDialog.close();
    else copyDialog.removeAttribute("open");
  }

  if (notesDialog) {
    notesDialog.addEventListener("click", (event) => {
      if (event.target === notesDialog) notesDialog.close();
    });
  }

  if (copyDialog) {
    copyDialog.addEventListener("click", (event) => {
      if (event.target === copyDialog) copyDialog.close();
    });
  }

  // ── Concept switching ────────────────────────────────────────────────────

  function setConcept(id) {
    if (!["edit", "market", "sorted"].includes(id)) return;
    state.concept = id;
    try {
      history.replaceState(null, "", `#${id}`);
    } catch (err) {
      location.hash = id;
    }
    renderAll();
    window.scrollTo(0, 0);
  }

  function startOver() {
    state.recipes = new Set(ALL_RECIPE_IDS);
    state.excluded.clear();
    state.ticked.clear();
    state.sortedMode = "smart";
    state.sortedStep = 1;
  }

  // ── Event handling (delegated so re-renders don’t lose listeners) ────────

  document.addEventListener("click", (event) => {
    const target = event.target.closest("[data-action]");
    if (!target) return;

    const action = target.dataset.action;

    switch (action) {
      case "concept":
        setConcept(target.dataset.concept);
        break;
      case "open-notes":
        openNotes();
        break;
      case "close-notes":
        closeNotes();
        break;
      case "close-copy":
        closeCopy();
        break;
      case "toggle-edit-detail":
        toggleSet(state.editExpanded, target.dataset.id);
        renderAll();
        break;
      case "toggle-market-detail":
        toggleSet(state.marketExpanded, target.dataset.id);
        renderAll();
        break;
      case "market-mode":
        state.marketMode = target.dataset.mode;
        renderAll();
        break;
      case "market-cat":
        state.marketCategory = target.dataset.cat;
        renderAll();
        break;
      case "sorted-mode":
        state.sortedMode = target.dataset.mode;
        renderAll();
        break;
      case "sorted-recipe":
        toggleSet(state.recipes, target.dataset.id);
        renderAll();
        break;
      case "sorted-step":
        state.sortedStep = Number(target.dataset.step);
        renderAll();
        break;
      case "sorted-start-over":
        startOver();
        renderAll();
        break;
      case "sorted-tick":
        toggleSet(state.ticked, target.dataset.id);
        renderAll();
        break;
      case "restore-items":
        state.excluded.clear();
        renderAll();
        break;
      case "edit-copy":
        copyBasketList("edit");
        break;
      case "market-copy":
        copyBasketList("market");
        break;
      case "sorted-copy":
        copyBasketList("sorted");
        break;
      default:
        // Checkbox clicks land here (their change event does the work).
        break;
    }
  });

  document.addEventListener("change", (event) => {
    const target = event.target.closest("input[data-action]");
    if (!target) return;

    const action = target.dataset.action;
    const id = target.dataset.id;
    if (!id) return;

    if (
      action === "edit-check" ||
      action === "market-check" ||
      action === "sorted-check"
    ) {
      if (target.checked) state.excluded.delete(id);
      else state.excluded.add(id);
      renderAll();
    }
  });

  // ── Boot ─────────────────────────────────────────────────────────────────

  renderEditRecipes();
  renderAll();
})();
