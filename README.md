# cheapchop — weekly basket concept draft

A local, no-build prototype of three ways to serve a week of groceries for one person in Sydney: seasonal produce, real specials where available, four dinners, and a per-item price comparison across Coles, ALDI, Woolworths and IGA.

**Open `prototype/index.html` in a browser.** Everything is static — no server, build step or dependencies. Use the top bar to switch between the three concepts and **Prototype notes** for the data and assumptions.

## The three experiences

- **A · The Weekly Edit** — editorial, read-first. A short “issue” with what’s good now, four summer dinners, a table-of-contents basket and a recommendation. Feels like being told what to buy.
- **B · The Market Table** — comparison-first. Every item and every store in one table, with three shopping modes (Smart 2-stop / Cheapest split / One-stop) and expandable price provenance. Feels like a precise shopping worksheet.
- **C · Week, Sorted** — guided, menu-first. Pick or turn off dinners, get a basket sorted by store, then work through a ticking-off shop list. Feels like a small concierge service.

All three share the same draft basket (24 items, week of 28 Dec 2026, one eater) and update live as you tick items or change modes.

## What the draft data shows

| Plan | Total | Stops | Verdict |
| --- | ---: | ---: | --- |
| Smart 2-stop (Coles + ALDI) | $88.28 | 2 | Recommended |
| Best one-stop (ALDI) | $93.29 | 1 | $5.01 more |
| Cheapest every item | $86.61 | 4 | Only $1.67 cheaper than smart, for two extra stops |

Coles earns its stop on produce specials; ALDI carries most of the pantry and everyday items; Woolworths has a few sharper specials; IGA only matters if it is nearby. The last stops chase small dollars — useful to show, rarely worth a detour.

## Data reality check (captured 25 Dec 2026)

- **Coles:** online specials and some product searches were reachable. **12 live prices** in the draft (10 produce specials, eggs, pasta).
- **ALDI:** grocery product listing was reachable. **2 live prices** in the draft (jasmine rice, diced tomatoes). Fresh prices are draft estimates.
- **Woolworths:** online shop showed a temporary outage notice; catalogue service unavailable at capture time. All prices draft.
- **IGA:** prices vary by store; catalogue embed returned a maintenance message. All prices draft.

**14 of 96 price cells are live captures; 82 are draft estimates** chosen to test the experience. Every live price exposes its source and capture note in the Market Table’s expanded rows. Totals are design material, not shopping advice.

Assumptions made for the draft: one eater, week of 28 Dec 2026, four dinners with leftovers for two lunches, breakfast and staples included, no loyalty discounts, delivery fees or travel costs.

## Files

- `prototype/index.html` — all three concepts and notes dialog
- `prototype/styles.css` — the three visual systems
- `prototype/data.js` — basket, recipes and price snapshot
- `prototype/app.js` — state, price-plan maths, rendering, interactions
- `docs/superpowers/specs/2026-12-25-cheapchop-catalogue-design.md` — catalogue-first technical design (pending approval)
- `README.md` — this overview

## Next decisions

1. Which experience feels closest — A, B or C, or a mix (e.g. C’s guided flow with B’s comparisons inside the basket)?
2. What should it assume about the person using it: household size, foods to avoid, how many nights they cook, and which stores are actually nearby?
3. How much control should the basket have — fully curated each week, or a first draft to edit?
4. Which data path is worth hardening first: reliable captures from the stores that expose data (Coles/ALDI), manual overrides for the rest, or a mix?
