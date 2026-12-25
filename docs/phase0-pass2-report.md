# Phase 0 live feasibility probe — pass 2

- Generated: 2026-12-25T22:58:45.969050+00:00
- Method: plain HTTP GET, polite delay, personal-use risk posture, no challenge bypass
- Delay between requests: 1.5s
- This is pass 2 (time-separated second probe; ~9 h 25 m after pass 1). Coles returned usable pages at this pass after being challenge-blocked in pass 1; ALDI remained stable. See `docs/phase0-report.md` for comparison and gate status.

## Request results

| Check | Status | Bytes | Result |
| --- | ---: | ---: | --- |
| coles_robots | 200 | 1561 | robots.txt |
| coles_on_special | 200 | 757312 | ok · __NEXT_DATA__ |
| coles_product_page | 200 | 589477 | ok · __NEXT_DATA__ |
| coles_search_mangoes | 200 | 678320 | ok · __NEXT_DATA__ |
| aldi_robots | 200 | 973 | robots.txt |
| aldi_category_fruits_vegetables | 200 | 705514 | ok · 30 tiles |
| aldi_product_page | 200 | 550376 | ok · product page |
| aldi_search_mangoes | 200 | 739826 | ok · 30 tiles |

## 24-item coverage (keyword match from probe pages)

- Coles items seen: 12/24
- ALDI items seen: 10/24
- Seen at both: 7/24

| Canonical item | Coles | ALDI | Both |
| --- | --- | --- | --- |
| mangoes | yes | yes | yes |
| strawberries | yes | yes | yes |
| cucumbers | yes | yes | yes |
| truss-tomatoes | yes | yes | yes |
| baby-cos-lettuce | yes | yes | yes |
| brown-onions | yes | no | no |
| carisma-potatoes | yes | yes | yes |
| kent-pumpkin | yes | no | no |
| eggplant | no | no | no |
| yellow-nectarines | yes | no | no |
| hass-avocado | no | yes | no |
| sweet-corn | no | no | no |
| zucchini | no | no | no |
| chicken-thigh | no | no | no |
| eggs | no | no | no |
| greek-yoghurt | yes | no | no |
| mozzarella | no | no | no |
| sourdough | no | no | no |
| olive-oil | no | yes | no |
| jasmine-rice | yes | yes | yes |
| diced-tomatoes | no | yes | no |
| black-beans | no | no | no |
| mini-tortillas | no | no | no |
| pasta-spirals | yes | no | no |

## Notes

- Keyword matching is deliberately conservative/simple; it shows whether titles from this limited probe mention each ingredient, not whether every retailer offer is mapped.
- Search/listing paths are attempted only under the personal-use risk posture; a challenge response is a failure, never something to defeat.
- Before enabling a scheduled source, run this probe again later in the day and confirm the working paths still respond.
- No terms/robots guarantee is made. See the design document's data/terms section.
