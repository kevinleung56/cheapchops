# Phase 0 live feasibility probe

- Generated: 2026-12-25T13:33:33.207048+00:00
- Method: plain HTTP GET, polite delay, personal-use risk posture, no challenge bypass
- Delay between requests: 1.5s
- This is pass 1. A full one-day gate needs a second pass several hours later to check stability.

## Gate decision (pass 1)

- **ALDI: passes first-pass technical access.** Category tiles, a product page and `/results` search all returned usable 200 responses through plain HTTP. Next step: measure real mapped coverage and repeat later in the day.
- **Coles: blocked at this pass; automated Coles ingestion is disabled by default.** Both `/on-special` and `/search/products?q=mangoes` returned a 5,871-byte JS bot-check/challenge page (HTTP 200). Earlier the same day, before this probe, `/on-special` and a product page had returned real data with `__NEXT_DATA__`; behaviour is intermittent. Per the design's personal-use risk posture, the challenge is recorded as a failure and **not bypassed**.
- **v1 default configuration:** ALDI adapter on; manual entries on; Coles adapter code remains ready but disabled in `config/sources.yml` until a later probe passes or the user explicitly enables it. Coles gaps are filled via manual entries (or an official API when one exists later).
- **Coverage so far (keyword match from limited first-pass pages):** Coles 0/24 (blocked), ALDI 10/24, seen at both 0/24. This is not full catalogue coverage: only one ALDI produce category plus a mango search were sampled. Earlier successful Coles snapshots (before block) show the parser works, but live access at probe time did not.

## Live ALDI ingestion verification (after pass 1)

- `cheapchop ingest run --source aldi` against local PostgreSQL: **succeeded — 5 requests, 5 raw snapshots, 150 offers, 0 errors, 150 new observations.**
- The fetched categories were fruits & vegetables, dairy/eggs/fridge, pantry, meat/seafood and bakery (five robots-permitted category URLs, five raw snapshots, 30 tiles each as served).
- Six real ALDI SKUs were mapped to canonical items with pack conversions; `cheapchop prices show` returned fresh offers, e.g.:
  - Mangoes (Kensington Pride Mango Each): **$1.99 each**, fresh.
  - Truss tomatoes (Gourmet Tomatoes 500 g): **$4.49 pack = $8.98/kg**, fresh.
  - Strawberries 250 g (0.25 kg base), olive oil 500 ml (0.5 L base), jasmine rice 1 kg, diced tomatoes 400 g (0.4 kg base) mapped as well.
- **Coverage limitation:** ALDI category pages returned 30 tiles per category in this pass; pagination/deeper category coverage and full 24-item mapping are not complete. Coles remained challenge-blocked and the Coles adapter is disabled in `config/sources.yml`.
- **Repeat live check:** a second real `ingest run --source aldi` later in the same session succeeded with 11 requests (5 categories + 6 direct mapped product pages), 150 offers, 0 errors, and 2 new observations. This confirms category-identity validation and direct product-page SKU matching against live pages, but it is still not the full time-separated second Phase 0 pass.
- **Gate ruling:** ALDI is left enabled for development use on the strength of pass 1 + repeat live ingestion; a second probe several hours later is still required before relying on unattended scheduling. Cost if wrong: a transient page change could fail a scheduled run, which shows in source health and ages prices stale — it cannot invent or refresh prices without a successful fetch.
- Raw snapshots live under local `data/raw/` (gitignored) and are not part of the public repository.

## Request results

| Check | Status | Bytes | Result |
| --- | ---: | ---: | --- |
| coles_robots | 200 | 1561 | robots.txt |
| coles_on_special | 200 | 5871 | challenge |
| coles_search_mangoes | 200 | 5871 | challenge |
| aldi_robots | 200 | 973 | robots.txt |
| aldi_category_fruits_vegetables | 200 | 705518 | ok · 30 tiles |
| aldi_product_page | 200 | 550379 | ok · product page |
| aldi_search_mangoes | 200 | 739838 | ok · 30 tiles |

## 24-item coverage (keyword match from probe pages)

- Coles items seen: 0/24
- ALDI items seen: 10/24
- Seen at both: 0/24

| Canonical item | Coles | ALDI | Both |
| --- | --- | --- | --- |
| mangoes | no | yes | no |
| strawberries | no | yes | no |
| cucumbers | no | yes | no |
| truss-tomatoes | no | yes | no |
| baby-cos-lettuce | no | yes | no |
| brown-onions | no | no | no |
| carisma-potatoes | no | yes | no |
| kent-pumpkin | no | no | no |
| eggplant | no | no | no |
| yellow-nectarines | no | no | no |
| hass-avocado | no | yes | no |
| sweet-corn | no | no | no |
| zucchini | no | no | no |
| chicken-thigh | no | no | no |
| eggs | no | no | no |
| greek-yoghurt | no | no | no |
| mozzarella | no | no | no |
| sourdough | no | no | no |
| olive-oil | no | yes | no |
| jasmine-rice | no | yes | no |
| diced-tomatoes | no | yes | no |
| black-beans | no | no | no |
| mini-tortillas | no | no | no |
| pasta-spirals | no | no | no |

## Notes

- Keyword matching is deliberately conservative/simple; it shows whether titles from this limited probe mention each ingredient, not whether every retailer offer is mapped.
- Search/listing paths are attempted only under the personal-use risk posture; a challenge response is a failure, never something to defeat.
- Before enabling a scheduled source, run this probe again later in the day and confirm the working paths still respond.
- No terms/robots guarantee is made. See the design document's data/terms section.
