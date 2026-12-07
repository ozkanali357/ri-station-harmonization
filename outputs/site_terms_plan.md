# Site and facility terms — plan (first version)

**Status:** PM-approved 2026-11-11, with changes. Committed as `outputs/site_terms_plan.md`. Implementation begins after PM verifies this file on origin.

## 1. Purpose

Deliver the first artifact from the 11 Nov supervisor meeting: a table of **site and facility terms across DEIMS, ICOS, ACTRIS**, covering the 20 Finnish DEIMS sites and their ICOS/ACTRIS pair records.

This is the field-level "site and facility terms approach" the supervisor asked to see first. **The SKOS cross-walk and the "which RI describes the site best" comparison come after the supervisor reviews this table.**

Not observations/variables. Site metadata.

## 2. Scope

- **Sites:** 20 Finnish DEIMS sites (`outputs/deims_networks_finland.csv`) plus their paired ICOS/ACTRIS records in `outputs/finland_candidates_labelled.csv`. **The pairing is proposed, not confirmed (#4 still open).** This is stated in every table header.
- **Starting field list:** the 117 fields in `outputs/final_field_comparison.csv` (DEIMS 81, ICOS 20, ACTRIS 16). All 117 appear in Table A with an `in_scope` flag column; nothing is dropped. Expanding to `outputs/all_schema_fields.csv` is deferred until the supervisor has seen this table.
- **No refetch, no widening** (per PM 2026-11-11). Cached data only. The field allowlist (`outputs/site_terms_field_allowlist.csv`) is built in Step 1 on this branch — **not yet built at the time of this plan commit.**

## 3. Data sources (existing, no fetch)

- DEIMS: `data/raw/deims_detail/*.json` (20 sites; top-level keys `title, id, type, created, changed, attributes`), `data/raw/deims_sites.json`
- ICOS: `data/raw/icos_stations_page_*.json`
- ACTRIS: `data/raw/actris_facilities.json`
- Field list: `outputs/final_field_comparison.csv`
- Site list: `outputs/deims_networks_finland.csv`
- Pairing: `outputs/finland_candidates_labelled.csv`

## 4. Deliverables

### Table A — field specification (primary)

`outputs/site_terms_fields.csv` — one row per (canonical concept, RI) for all 117 fields.

Columns:
- `canonical_concept` — reused verbatim from `final_field_comparison.csv`
- `ri` — DEIMS / ICOS / ACTRIS
- `ri_field_path` — API path or schema location
- `ri_field_name` — field name as published by that RI
- `data_type` — string / number / geometry / controlled_value / definition
- `controlled_vocabulary` — URI (e.g. EnvThes concept) if the field has one
- `controlled_values_observed` — values observed in the 20 sites (only for fields on the explicit allowlist; see §6)
- `definition` — per-RI rules; see §8
- `in_scope` — bool; `true` if the field is in scope for later cross-walk
- `status` — one of:
  - `populated` — Table B has values for this field
  - `not_in_cached_response` — the cached source does not return this field (per PM 2026-11-11). Ensures no RI reads as "lacks the field" — it's the cache that lacks it, not the RI.
    Superseded for ICOS and ACTRIS after the widened fetch of 2026-12-07 (`scripts/refresh_table_a_status.py`): every such row is now `populated` (a record has a non-empty value), `empty_in_source` (the source declares the field, no record has a value) or `not_offered` (no such path, not declared). `not_in_cached_response` no longer appears in `site_terms_fields.csv`.
  - `excluded_by_rule` — the field **is** in the cached data but was demoted by an allowlist rule (prose / contact / container / URL / geometry / narrative-over-80-chars). Distinguishes "deliberately not committed" from "missing."
- `licence` — per-RI, see §9

**Field-specific notes for Table A:**
- ACTRIS `extra_metadata.insitu.ebas_station_lat` and `ebas_station_lon` form a **second coordinate pair** (EBAS/EMEP reporting). They are kept alongside `location.coordinates`, not merged with it, and are not treated as duplicates.
- ACTRIS `extra_metadata.insitu.ebas_station_alt` is an **ACTRIS-specific EBAS altitude field**, kept as a numeric value and **not** merged with a general `elevation` field.
- ACTRIS `actris_nf_uri` and `gawid_uri` are **identifiers**, not URL fields (the URL-field rule targets `url`/`value` last segments). `gawid_uri` carries the "None"-as-missing rule in Table B (above).

### Table B — per-site values and aggregate counts (supporting)

`outputs/site_terms_values.csv` — one row per `(site, field, value)` for ACTRIS (`158` rows across `9` `same_place == 'yes'` facilities (proposed labels)), and aggregate count rows (`site_id` = `ALL_20_DEIMS_SITES` or `ALL_16_ICOS_PAIRED_STATIONS`, `value` = `n=... distinct=...`) for DEIMS (`55` aggregate count rows) and ICOS (`7` aggregate count rows).

Columns: `ri`, `site_id`, `canonical_concept`, `field_path`, `value`, `value_source`.

**Built only from the explicit allowlist (§6).** DEIMS covers all `20` Finnish sites (`outputs/deims_networks_finland.csv`, of which `11` are referenced in the `30` `same_place == "yes"` pairs (proposed labels)) as the site-level baseline of the comparison. ICOS and ACTRIS records are restricted to `same_place == "yes"` pairs (proposed labels, `30` rows covering `16` ICOS stations and `9` ACTRIS facilities) in `finland_candidates_labelled.csv`; unreviewed/unclear pairs are excluded so unreviewed or non-matching pairs do not feed supervisor-facing tables. In the public committed CSV, observed values are included for ACTRIS (`ACTRIS facilities API, cached response; vocabularies CC0; facility-record licence not verified`) only, while DEIMS and ICOS are emitted as aggregate count rows (`n=... distinct=...`, matching Table A); full per-site exploded values for local supervisor demos are written only to a gitignored `*_LOCAL.csv` file. Coordinates from DEIMS `geographic.coordinates` (`POINT(lon lat)`) and ACTRIS `location.coordinates` (`[lon, lat, alt]`) are parsed to numeric lat/lon and emitted as separate `.lat` and `.lon` rows within the 6-column schema (`value` stored as a numeric string). Polygon/bbox geometry is never committed.

**Data-quality note (`gawid_uri`):** 45 ACTRIS records carry the literal string `None` as `gawid_uri` (19 Oct audit). Table B treats the literal `None` as **missing** — it is a data-quality defect at source, not a value.

### Table C — HTML view

`outputs/site_terms_view.html` — Table A rendered readable. Table B shown as collapsible `<details>` sections, one per field, listing per-site values.

Generated by `scripts/render_site_terms_html.py` (same reproducibility contract as `scripts/dictionary_html.py` from #17).

### Deferred

- Table D — SKOS cross-walk across RIs. After supervisor reviews A+B.
- Table E — "which RI describes best" score. After crosswalk.
- Zenodo field-spec comparison. Supervisor marked as "after steps".

## 5. Schema decisions

- Canonical concept names come **verbatim** from `final_field_comparison.csv` so this table is a strict superset of the field-comparison work.
- `in_scope` = `false` is used for fields that exist in the source but are out of scope for the supervisor's site/facility ask (e.g. contact fields, non-site metadata). Nothing is removed; the flag lets the supervisor toggle inclusion in the HTML.
- `data_type = definition` marks the field whose value is a definition of the concept (rather than a data value). Per-RI rules for its content are in §8.

## 6. Field allowlist — explicit, not keyword-based

Table B is built from an **explicit allowlist** of field paths.

The allowlist is itself a reviewed artifact: `outputs/site_terms_field_allowlist.csv`, one row per (`ri`, `field_path`, `in_allowlist` bool, `notes`). It is populated in **Step 1** (enumerate all field paths seen in the cached data for the 20 sites, then decide in/out per field) and reviewed before Step 3.

Why allowlist, not keyword denylist: a keyword test on field names misses prose in fields whose names don't contain "description" / "summary" / "abstract". An allowlist only includes what was deliberately reviewed.

Second guard: **`max_value_length = 80` characters.** Any individual value in Table B longer than 80 chars (as well as non-scalar `dict` or multi-element container structures without an allowlisted leaf) is skipped at build time and logged with per-path skip counts in the run report (`outputs/site_terms_values_run.json`), rather than aborting or modifying the reviewed allowlist.

## 7. What is excluded

- **DEIMS free text** — summary, abstract, description, any narrative field. Never committed. Also never committed: site-manager names and emails from the detail records.
- **Raw polygon WKT / vertex coordinates** — local-only, never committed (PM 2026-11-11). Derived numbers only (area, boundary yes/no).
- **ICOS and ACTRIS free text** — excluded from committed tables. **This is a precaution, not a licence finding** — it is not a statement about their licence. The licence status for ICOS and ACTRIS is stated in §9 and in each table header.
- **Any value longer than 80 characters** — rejected at build time.

## 8. Definition column per RI

The `definition` column in Table A is populated per RI:

| RI | Content |
|---|---|
| DEIMS | `[FLAGGED: pending licence provenance - EnvThes scheme: http://vocabs.lter-europe.net/EnvThes/]` (same marker as #17) |
| EnvThes | same marker (this is the source for eLTER site-description terms) |
| ACTRIS | Actual text from `ACTRIS_vocabulary.ttl` (CC0 1.0, confirmed) |
| ICOS | Actual text, with per-row licence note: *"ontology CC0 (cc:license, ICOS ERIC 2024); per-concept licence not stated; ICOS licence page not verified by us"* |

## 9. Per-RI licence handling

Every committed table header cites the per-RI licence state:

- **DEIMS:** `DEIMS site metadata, CC BY-NC 4.0, https://deims.org/terms` — this feeds the **open supervisor decision** on how the thesis cites DEIMS. PM flagged it as a legal question they cannot decide. The wording deliberately avoids the substring `deims-sdr`: `scripts/dictionary_html.py` (from #17) rejects any output containing `deims-sdr` as a hard guard against DEIMS definition text; the site-terms HTML renderer will adopt the same guard.
- **ACTRIS:** `CC0 1.0 (confirmed, scheme file + TTL) for vocabularies; ACTRIS facilities API, cached response; facility-record licence not verified`
- **ICOS:** `ontology CC0 (cc:license, ICOS ERIC 2024); per-concept licence not stated; ICOS licence page not verified by us`

**ICOS coverage note:** the cached SPARQL query returns only 8 keys per station (`uri, stationId, name, lat, lon, elevation, country, wigos`), so only 7 of 20 canonical ICOS fields have values. Any comparison claim about "which RI describes best" must say this is a property of the cached query, not of ICOS itself. Widening the query is a scope decision, not part of this plan.
- **EnvThes:** `CC BY 4.0 per scheme file; LICENSE file 404; third-party source tags (Henderson's / GEMET / NCIT) require provenance checks`

## 10. Tests

`tests/test_site_terms_fields.py`:
- 117 canonical concepts from `final_field_comparison.csv` all appear with `in_scope` set
- `definition` column matches the §8 per-RI rules (marker for DEIMS+EnvThes; text for ACTRIS+ICOS)
- no cell contains `POLYGON(`, `POINT(`, `LINESTRING(`, `MULTIPOLYGON(` (second guard)
- no cell matches manager-email pattern (second guard)
- licence citation present in each per-RI output header

`tests/test_site_terms_values.py`:
- every row's `field_path` appears in `site_terms_field_allowlist.csv` with `in_allowlist = true` (allowlist guard)
- every `value` length ≤ 80 (length guard)
- no WKT, no emails
- ICOS/ACTRIS rows only for pairs in `finland_candidates_labelled.csv`
- `(site, field)` uniqueness within RI

`tests/test_site_terms_html.py`:
- byte-identical regeneration from the CSVs (same contract as `scripts/dictionary_html.py` in #17)
- header shows total rows / in-scope / filled / empty per RI
- header shows the "proposed, not confirmed (#4)" note
- header shows the per-RI licence lines from §9

## 11. Open questions for supervisor (not PM)

Ask at the next meeting:

1. **117-field skeleton vs full `all_schema_fields.csv`** — start with 117 and expand if you want more coverage?
2. **Wohner et al. 2022 and Deng et al. 2024** — both now uploaded to the Library. Which sections matter for "hierarchy, connection of data models"? (Do not cite before you answer.)
3. **DEIMS citation in the thesis** — CC BY-NC 4.0, attribution required; how do you want the thesis to cite DEIMS records?
4. **Site-manager names and emails** — excluded from committed tables. You may want them for local analysis; they will be in a git-ignored local file if useful.

## 12. Execution model

- **Local only.** The raw cache (`data/raw/deims_detail/`, `data/raw/icos_stations_page_*.json`, `data/raw/actris_facilities.json`) is gitignored and only present on Ali's machine. Scripts run locally.
- **No cloud thread.** PM will brief the existing worker only after the pushed tip is up, and only for read-only verification.
- **A clean clone cannot regenerate Tables A or B.** The raw caches (`data/raw/deims_detail/`, `data/raw/icos_stations_page_*.json`, `data/raw/actris_facilities.json`) are gitignored and only present on Ali's local machine. The worker can verify committed outputs, tests, and greps, but cannot regenerate from raw. Reproducibility from raw is verified locally only.
- **Verification scope for the worker:** greps, email scan, WKT scan, free-text scan, allowlist adherence, byte-identical HTML regeneration, `pytest -q` on a clean checkout.
- **Merge only after worker verification passes.**

## 13. Not in this plan

- SKOS cross-walk across RIs (deferred to Table D; will reuse the SKOS relation vocabulary from the Library note `references/skos_mapping_relations.md` — **Library-only, not tracked in the repo**) 
- Similarity scoring between RIs (Table E)
- Zenodo field-spec comparison ("after steps" per supervisor)
- Any refetch or widening beyond the 20 cached Finnish sites
- Any change to `outputs/final_field_comparison.csv`, `outputs/dictionary_*`, or the files from #16 / #17
- Any commitment of WKT, vertex coordinates, DEIMS free text, or site-manager names/emails

## 14. Implementation steps

1. **Step 1 — enumerate field paths.** Walk `data/raw/deims_detail/*.json` (attributes), `data/raw/icos_stations_page_*.json`, `data/raw/actris_facilities.json`. Produce `outputs/site_terms_field_allowlist.csv` with all paths + `in_allowlist` + `notes`. This is a reviewed artifact — **built in Step 1, not built at the time of this plan commit**; PM reviews before Step 3.
2. **Step 2 — Table A.** `scripts/extract_site_terms.py` reads the 117 fields from `final_field_comparison.csv` + the raw cache. Writes `outputs/site_terms_fields.csv`.
3. **Step 3 — Table B.** `scripts/build_site_terms_values.py` reads the allowlist + raw cache. Writes `outputs/site_terms_values.csv`. Enforces the length guard.
4. **Step 4 — HTML.** `scripts/render_site_terms_html.py` renders A+B with collapsible B sections.
5. **Step 5 — Tests.** All three test modules.
6. **Step 6 — Push, worker verifies, merge.**

Each step is a separate commit on `thread/site-terms`. Plan changes go in the plan file, not in a new PR, until the first table lands.
