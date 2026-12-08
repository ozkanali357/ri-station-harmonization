# Table E (Finland-only): record fill rates (single fetch dated 2026-12-07)

Headline rule: `country == 'FI'` for ICOS and ACTRIS, and the 20 Finnish sites for eLTER (via DEIMS-SDR).

## Box-only country breakdown

Bounding box: `lat` [59.8, 70.1], `lon` [19.5, 31.6]. All box-only records (`in_box` and `country != 'FI'`) are foreign:

- ICOS box-only (12): {'NO': 1, 'RU': 1, 'SE': 10}, IDs: NO-Ikr, RBD, SE-Deg, SE-HfM, SE-Hmr, SE-Ros, SE-Srj, SE-Svb, SE-Trb, SVB, SVB, VKV
- ACTRIS box-only (40): {'NO': 26, 'RU': 6, 'SE': 8}, IDs: 0DD6, 25s8, 2MWO, 2bq0, 2mgh, 3ZTQ, 4703, 4C57, 4xxq, 5ADZ, 5L6H, 5UMB, 5ig6, 619g, 6INV, 6RUQ, 9YMZ, F8PA, FT63, IMS3, K0ZY, KOIL, KZ7H, LU0B, LZMC, MWS9, MYV6, P8A9, QSSM, W5LR, WNHO, WWJ2, ZJ8C, egaw, ep5f, fq8c, g9ef, gzxp, lkwe, srss

## 1. Headline rule: country == 'FI'

| RI | records | populated rows | median fill rate | rows at 100% | rows below 50% |
|---|---|---|---|---|---|
| eLTER (via DEIMS-SDR) | 20 | 64 | 65.0% | 13 | 22 |
| ICOS | 25 | 20 | 62.0% | 6 | 4 |
| ACTRIS | 42 | 13 | 100.0% | 10 | 2 |

## 2. Sensitivity check: country == 'FI' OR in bounding box

| RI | records | populated rows | median fill rate | rows at 100% | rows below 50% |
|---|---|---|---|---|---|
| eLTER (via DEIMS-SDR) | 20 | 64 | 65.0% | 13 | 22 |
| ICOS | 37 | 20 | 48.6% | 6 | 10 |
| ACTRIS | 82 | 13 | 100.0% | 10 | 2 |
