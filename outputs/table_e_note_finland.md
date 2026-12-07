# Table E (Finland-only): record fill rates (single fetch dated 2026-12-07)

Rule: `country == 'FI'` OR coordinates inside bounding box `lat` [59.8, 70.1], `lon` [19.5, 31.6] (Natural Earth 10m Finland + Aland bounds, rounded outward). DEIMS stays at the 20 Finnish sites.

## Filter breakdown

- DEIMS: 20 Finnish sites
- ICOS: 37 kept of 541 (`country == 'FI'`: 25, in box: 36)
- ACTRIS: 82 kept of 1524 (`country == 'FI'`: 42, in box: 81)

| RI | records | populated rows | median fill rate | rows at 100% | rows below 50% |
|---|---|---|---|---|---|
| DEIMS | 20 | 64 | 65.0% | 13 | 22 |
| ICOS | 37 | 20 | 48.6% | 6 | 10 |
| ACTRIS | 82 | 13 | 100.0% | 10 | 2 |
