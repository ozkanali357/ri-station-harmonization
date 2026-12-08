"""Table E: field completeness per research infrastructure, computed from Table A.

Reads the refreshed Table A (``outputs/site_terms_fields.csv``, see ``refresh_table_a_status.py``)
and the committed widened-fetch counts (``outputs/widened_fetch_table_a_rows.csv``). Writes:

* ``outputs/table_e_row_coverage.csv``  per RI, never blended: rows in Table A, rows with
  ``in_scope`` true, populated rows, and coverage against both denominators.
* ``outputs/table_e_concepts.csv``      per canonical concept: populated or not in each RI and in
  how many of the 3 RIs (headline view). Concepts are grouped by exact ``canonical_concept`` text
  unless ``--concept-map`` supplies a grouping. That option reads a Table D file
  (``outputs/table_d_concepts.csv``) and uses ONLY its ``hand_checked`` rows; rows with any other
  ``match_basis`` (``exact_name``, ``proposed_by_similarity``, empty) are ignored, and a file without a
  ``match_basis`` column is refused. Without the option nothing changes.
* ``outputs/table_e_fill_rates.csv``    per populated row: records with a value / records in the fetch.
* ``outputs/table_e_note.md`` and ``outputs/table_e_run.json``  the numbers above in prose, the caveats
  and what could not be computed.

Fill rates: ICOS and ACTRIS come from the committed widened-fetch counts. DEIMS needs the raw detail
cache ``data/raw/deims_detail/*.json`` (git-ignored); when it is absent the DEIMS fill-rate cells stay
empty and the note says so. Nothing is mocked or estimated.

Only paths and counts are written; no field value from any source, contact fields included.

    python scripts/build_table_e.py [--concept-map outputs/table_d_concepts.csv]
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from scripts import widened_field_coverage as cov  # noqa: E402

TABLE_A = ROOT / "outputs" / "site_terms_fields.csv"
WIDENED_ROWS = ROOT / "outputs" / "widened_fetch_table_a_rows.csv"
WIDENED_RUN = ROOT / "outputs" / "widened_fetch_run.json"
ICOS_DIR = cov.ICOS_DIR
ACTRIS_DIR = cov.ACTRIS_DIR
OUT_FILL_FINLAND = ROOT / "outputs" / "table_e_fill_rates_finland.csv"
OUT_NOTE_FINLAND = ROOT / "outputs" / "table_e_note_finland.md"
FINLAND_BOX = (59.8, 70.1, 19.5, 31.6)
ICOS_CPMETA = "http://meta.icos-cp.eu/ontologies/cpmeta/"
RAW_DEIMS = ROOT / "data" / "raw" / "deims_detail"
OUT_COVERAGE = ROOT / "outputs" / "table_e_row_coverage.csv"
OUT_CONCEPTS = ROOT / "outputs" / "table_e_concepts.csv"
OUT_FILL = ROOT / "outputs" / "table_e_fill_rates.csv"
OUT_NOTE = ROOT / "outputs" / "table_e_note.md"
OUT_RUN = ROOT / "outputs" / "table_e_run.json"

RIS = ("DEIMS", "ICOS", "ACTRIS")
# human-facing name of an RI; the internal key (CSV values, column names) stays DEIMS. eLTER is the research
# infrastructure, DEIMS-SDR is the multi-network registry that serves its site records.
RI_LABEL = {"DEIMS": "eLTER (via DEIMS-SDR)"}


def ri_label(ri: str) -> str:
    return RI_LABEL.get(ri, ri)

STATUSES = ("populated", "empty_in_source", "not_offered", "excluded_by_rule")
FETCH_DATE = "2026-12-07"


def load_concept_map(path: Path) -> tuple[pd.DataFrame, dict]:
    """Groups from the ``hand_checked`` rows of a Table D file: ``ri, canonical_concept, concept_group``.

    Table D has one row per concept with ``<RI>_field`` columns; every field of a hand_checked row is mapped
    to the row's ``concept_id``. Any other ``match_basis`` is ignored, never read as agreement.
    """
    df = pd.read_csv(path, keep_default_na=False, dtype=str)
    need = ["concept_id", "match_basis"] + [f"{ri}_field" for ri in RIS]
    missing = [c for c in need if c not in df.columns]
    if missing:
        sys.exit(f"{path}: not a Table D file (missing columns {missing}); --concept-map reads only the "
                 "hand_checked rows of outputs/table_d_concepts.csv")
    hand = df[df.match_basis == "hand_checked"]
    rows = [{"ri": ri, "canonical_concept": r[f"{ri}_field"], "concept_group": r["concept_id"]}
            for _, r in hand.iterrows() for ri in RIS if r[f"{ri}_field"]]
    info = {"hand_checked_rows": int(len(hand)),
            "ignored_rows_by_basis": {str(k): int(v) for k, v in df[df.match_basis != "hand_checked"]
                                      .match_basis.map(lambda b: b or "(empty)").value_counts().items()}}
    return pd.DataFrame(rows, columns=["ri", "canonical_concept", "concept_group"]), info


def _truthy(series: pd.Series) -> pd.Series:
    return series.astype(str).str.lower().isin({"true", "1", "yes"})


def row_coverage(table_a: pd.DataFrame) -> pd.DataFrame:
    """Per-RI row counts and coverage (populated rows over each denominator)."""
    rows = []
    for ri in RIS:
        sub = table_a[table_a.ri == ri]
        n_own = len(sub)
        n_scope = int(_truthy(sub.in_scope).sum())
        n_pop = int(((sub.status == "populated") & _truthy(sub.in_scope)).sum())
        row = {"ri": ri, "rows_own": n_own, "rows_in_scope": n_scope, "populated": n_pop}
        for s in STATUSES:
            row[s] = int((sub.status == s).sum())
        row["coverage_of_own_rows"] = round(n_pop / n_own, 4) if n_own else None
        row["coverage_of_in_scope_rows"] = round(n_pop / n_scope, 4) if n_scope else None
        rows.append(row)
    return pd.DataFrame(rows)


def concept_groups(table_a: pd.DataFrame, concept_map: pd.DataFrame | None) -> pd.DataFrame:
    """Add ``concept_group``: exact canonical_concept text, or the hand-made group where one is given."""
    out = table_a.copy()
    out["concept_group"] = out.canonical_concept
    if concept_map is not None and len(concept_map):
        lookup = {(r.ri, r.canonical_concept): r.concept_group for r in concept_map.itertuples()}
        out["concept_group"] = [lookup.get((r.ri, r.canonical_concept), r.canonical_concept)
                                for r in out.itertuples()]
    return out


def concept_table(table_a: pd.DataFrame, concept_map: pd.DataFrame | None = None) -> pd.DataFrame:
    """One row per concept group: status of the group in each RI and the number of RIs it is populated in."""
    grouped = concept_groups(table_a, concept_map)
    rows = []
    for group, sub in grouped.groupby("concept_group", sort=True):
        row = {"concept_group": group}
        n_pop = n_rows = 0
        for ri in RIS:
            part = sub[sub.ri == ri]
            if part.empty:
                row[f"{ri}_status"] = ""
                continue
            n_rows += 1
            # a group maps one or more rows of one RI; it is populated there if any row is
            status = "populated" if (part.status == "populated").any() else part.status.iloc[0]
            row[f"{ri}_status"] = status
            n_pop += status == "populated"
        row["n_ris_with_row"] = n_rows
        row["n_ris_populated"] = int(n_pop)
        rows.append(row)
    return pd.DataFrame(rows)


def concept_summary(concepts: pd.DataFrame) -> dict[str, int]:
    return {str(k): int((concepts.n_ris_populated == k).sum()) for k in range(4)}


def deims_fill_counts(table_a: pd.DataFrame, records: list[dict]) -> dict[str, int]:
    """``{canonical_concept: records with a non-empty value at any of the row's paths}`` for populated DEIMS rows."""
    flags = [cov.record_path_flags(r) for r in records]
    out = {}
    for row in table_a[(table_a.ri == "DEIMS") & (table_a.status == "populated")].itertuples():
        paths = [p for p in str(row.ri_field_path).split("|") if p]
        out[row.canonical_concept] = sum(any(f.get(p, False) for p in paths) for f in flags)
    return out


def load_deims_records(raw_dir: Path) -> list[dict]:
    return [json.loads(p.read_text(encoding="utf-8")) for p in sorted(raw_dir.glob("*.json"))
            if p.name != "manifest.json"]


def fill_rates(table_a: pd.DataFrame, widened_rows: pd.DataFrame, deims_counts: dict[str, int] | None,
               deims_total: int | None) -> pd.DataFrame:
    """One row per populated Table A row: records with a value over records fetched."""
    wide = widened_rows.set_index(["ri", "canonical_concept"])
    rows = []
    for r in table_a[table_a.status == "populated"].itertuples():
        if r.ri == "DEIMS":
            have = deims_counts.get(r.canonical_concept) if deims_counts is not None else None
            total = deims_total if deims_counts is not None else None
        else:
            w = wide.loc[(r.ri, r.canonical_concept)]
            have, total = int(w.n_records_with_value), int(w.n_records_total)
        rows.append({"ri": r.ri, "canonical_concept": r.canonical_concept, "n_records_with_value": have,
                     "n_records_total": total,
                     "fill_rate": round(have / total, 4) if have is not None and total else None})
    return pd.DataFrame(rows, columns=["ri", "canonical_concept", "n_records_with_value",
                                       "n_records_total", "fill_rate"])


def fill_summary(fill: pd.DataFrame) -> pd.DataFrame:
    rows = []
    for ri in RIS:
        sub = fill[(fill.ri == ri) & fill.fill_rate.notna()]
        rows.append({"ri": ri, "populated_rows_with_fill_rate": len(sub),
                     "median_fill_rate": round(float(sub.fill_rate.median()), 4) if len(sub) else None,
                     "rows_fill_rate_1": int((sub.fill_rate == 1).sum()),
                     "rows_fill_rate_below_0_5": int((sub.fill_rate < 0.5).sum())})
    return pd.DataFrame(rows)


def build_note(cov_df: pd.DataFrame, concepts: pd.DataFrame, summary: dict[str, int], fill: pd.DataFrame,
               fsum: pd.DataFrame, run: dict) -> str:
    L = []
    L.append(f"# Table E: field completeness per RI (single fetch dated {FETCH_DATE})\n")
    L.append("Generated by `scripts/build_table_e.py`; every number below is read from the files named in "
             "`outputs/table_e_run.json`.\n")
    L.append("## 1. Per-concept view (headline)\n")
    grouping = run["concept_grouping"]
    L.append(f"Grouping: {grouping}. {len(concepts)} concept groups.\n")
    L.append("| populated in n of the 3 RIs | concept groups |\n|---|---|")
    for k in "0123":
        L.append(f"| {k} | {summary[k]} |")
    shared = concepts[concepts.n_ris_with_row > 1]
    L.append("")
    L.append(f"Groups that have a row in more than one RI: {len(shared)}"
             + (f" ({', '.join(f'`{g}`' for g in shared.concept_group)})." if len(shared) else "."))
    L.append("")
    L.append("`canonical_concept` in Table A is each RI's own field name, reused verbatim from "
             "`final_field_comparison.csv`; no hand_checked cross-RI map is in the repository yet (Table D, `outputs/table_d_concepts.csv`). With "
             "exact-name grouping a group can be populated in more than one RI only when two RIs use the same "
             "field name, which does not show that the fields mean the same. The hand_checked rows of a Table D "
             "file can be passed with `--concept-map` and the table is recomputed.\n")
    L.append("## 2. Row coverage per RI (not blended)\n")
    L.append("| RI | rows | rows with in_scope true | populated | empty_in_source | not_offered | excluded_by_rule | populated / rows | populated / in-scope rows |")
    L.append("|---|---|---|---|---|---|---|---|---|")
    for r in cov_df.itertuples():
        L.append(f"| {ri_label(r.ri)} | {r.rows_own} | {r.rows_in_scope} | {r.populated} | {r.empty_in_source} | "
                 f"{r.not_offered} | {r.excluded_by_rule} | {r.coverage_of_own_rows:.1%} | {r.coverage_of_in_scope_rows:.1%} |")
    L.append("")
    if (cov_df.rows_own == cov_df.rows_in_scope).all():
        L.append("`in_scope` is true for every row of Table A, so the two denominators are equal; both are "
                 "reported because the question asked for both.\n")
    L.append("## 3. Record fill rate per populated row (secondary)\n")
    L.append("Records with a non-empty value divided by records in the fetch; per-row values are in "
             "`outputs/table_e_fill_rates.csv`.\n")
    L.append("| RI | records in fetch | populated rows with a fill rate | median fill rate | rows at 100% | rows below 50% |")
    L.append("|---|---|---|---|---|---|")
    for r in fsum.itertuples():
        total = run["records_in_fetch"].get(r.ri)
        med = "not computed" if pd.isna(r.median_fill_rate) else f"{r.median_fill_rate:.1%}"
        L.append(f"| {ri_label(r.ri)} | {total if total is not None else 'not computed'} | {r.populated_rows_with_fill_rate} | "
                 f"{med} | {r.rows_fill_rate_1} | {r.rows_fill_rate_below_0_5} |")
    L.append("")
    for item in run["not_computed"]:
        L.append(f"- Not computed: {item}")
    L.append("")
    L.append("## Caveats\n")
    L.append(f"- Single fetch dated {FETCH_DATE}; ICOS 541 stations, ACTRIS 1,524 facilities (committed counts in `outputs/widened_fetch_run.json`).")
    L.append("- Different populations: eLTER (via DEIMS-SDR) fill rates cover the 20 Finnish sites only, while ICOS (541 stations) and ACTRIS (1,524 facilities) cover the full widened fetch. Do not quote their medians side by side.")
    L.append("- Coverage means a path is present with a non-empty value (`None`, empty string and null do not count), not that the content is correct.")
    L.append("- DEIMS-SDR has a richer detail endpoint, so raw row counts compare API verbosity, not metadata quality.")
    L.append("- eLTER (via DEIMS-SDR) `excluded_by_rule` rows are present in the source but withheld by the prose/contact/geometry rule; they are not counted as populated, so eLTER (via DEIMS-SDR) coverage is a lower bound on what the source offers.")
    L.append("- ICOS and ACTRIS fill rates use the record counts of the widened fetch; for a concept that matches several paths (for example ACTRIS `extra_metadata`) the best-covered path is used.")
    L.append(f"- ICOS: {run['icos_paths_outside_table_a']} further raw paths of the widened fetch are outside the 117-row Table A and are not scored here.")
    L.append("- Contact fields are counted by presence only; no value appears in any Table E output.")
    return "\n".join(L) + "\n"


def _in_box(lat: float, lon: float) -> bool:
    return FINLAND_BOX[0] <= lat <= FINLAND_BOX[1] and FINLAND_BOX[2] <= lon <= FINLAND_BOX[3]


def filter_icos_finland(recs: dict) -> tuple[dict, dict, dict]:
    fi_kept, union_kept, box_only, n_box = {}, {}, [], 0
    for u, d in recs.items():
        cc = (d.get(ICOS_CPMETA + "countryCode") or [""])[0].strip().upper()
        la, lo = d.get(ICOS_CPMETA + "hasLatitude", []), d.get(ICOS_CPMETA + "hasLongitude", [])
        fi, box = cc == "FI", bool(la and lo) and _in_box(float(la[0]), float(lo[0]))
        n_box += box
        if fi: fi_kept[u] = d
        if fi or box: union_kept[u] = d
        if box and not fi:
            sid = (d.get(ICOS_CPMETA + "hasStationId") or [u.rsplit("/", 1)[-1]])[0]
            box_only.append((cc or "EMPTY", sid))
    by_cc = {k: sum(1 for c, _ in box_only if c == k) for k in sorted({c for c, _ in box_only})}
    return fi_kept, union_kept, {"total": len(recs), "country_fi": len(fi_kept), "in_box": n_box,
            "union": len(union_kept), "box_only_by_country": by_cc, "box_only_ids": sorted(s for _, s in box_only)}


def filter_actris_finland(recs: dict) -> tuple[dict, dict, dict]:
    fi_kept, union_kept, box_only, n_box = {}, {}, [], 0
    for fid, r in recs.items():
        cc = (r.get("country_code") or "").strip().upper()
        c = (r.get("location") or {}).get("coordinates") or []
        fi, box = cc == "FI", len(c) >= 2 and _in_box(float(c[1]), float(c[0]))
        n_box += box
        if fi: fi_kept[fid] = r
        if fi or box: union_kept[fid] = r
        if box and not fi: box_only.append((cc or "EMPTY", fid))
    by_cc = {k: sum(1 for c, _ in box_only if c == k) for k in sorted({c for c, _ in box_only})}
    return fi_kept, union_kept, {"total": len(recs), "country_fi": len(fi_kept), "in_box": n_box,
            "union": len(union_kept), "box_only_by_country": by_cc, "box_only_ids": sorted(s for _, s in box_only)}


def finland_widened_rows(table_a: pd.DataFrame, icos_kept: dict, actris_kept: dict) -> pd.DataFrame:
    icos_f = {u: {p: any(cov.has_value(o) for o in objs) for p, objs in preds.items()}
              for u, preds in icos_kept.items()}
    act_f = {i: cov.record_path_flags(r) for i, r in actris_kept.items()}
    counts = {"ICOS": cov.count_paths(icos_f, set()), "ACTRIS": cov.count_paths(act_f, set())}
    for ri, n in (("ICOS", len(icos_kept)), ("ACTRIS", len(actris_kept))):
        if counts[ri].empty:
            counts[ri] = pd.DataFrame([{"path": "", "n_records": 0, "n_with_value": 0, "n_records_total": n,
                                        "n_paired": 0, "n_paired_with_value": 0, "n_paired_total": 0}])
    return cov.rows_for_table_a(table_a, counts)


def _md_fill_table(fsum: pd.DataFrame, counts: dict[str, int | None]) -> list[str]:
    rows = ["| RI | records | populated rows | median fill rate | rows at 100% | rows below 50% |",
            "|---|---|---|---|---|---|"]
    for r in fsum.itertuples():
        tot = counts[r.ri]
        med = "not computed" if pd.isna(r.median_fill_rate) else f"{r.median_fill_rate:.1%}"
        rows.append(f"| {ri_label(r.ri)} | {tot if tot is not None else 'not computed'} | {r.populated_rows_with_fill_rate} | "
                    f"{med} | {r.rows_fill_rate_1} | {r.rows_fill_rate_below_0_5} |")
    return rows


def build_finland_note(f_fi: pd.DataFrame, f_un: pd.DataFrame, stats: dict[str, dict], deims_n: int | None) -> str:
    b0, b1, b2, b3 = FINLAND_BOX
    ic, ac = stats["ICOS"], stats["ACTRIS"]
    L = [f"# Table E (Finland-only): record fill rates (single fetch dated {FETCH_DATE})\n",
         "Headline rule: `country == 'FI'` for ICOS and ACTRIS, and the 20 Finnish sites for eLTER (via DEIMS-SDR).\n"]
    L.append("## Box-only country breakdown\n")
    L.append(f"Bounding box: `lat` [{b0}, {b1}], `lon` [{b2}, {b3}]. All box-only records (`in_box` and `country != 'FI'`) are foreign:\n")
    L.append(f"- ICOS box-only (12): {ic['box_only_by_country']}, IDs: {', '.join(ic['box_only_ids'])}")
    L.append(f"- ACTRIS box-only (40): {ac['box_only_by_country']}, IDs: {', '.join(ac['box_only_ids'])}\n")
    L.append("## 1. Headline rule: country == 'FI'\n")
    L.extend(_md_fill_table(f_fi, {"DEIMS": deims_n, "ICOS": ic["country_fi"], "ACTRIS": ac["country_fi"]}))
    L.append("\n## 2. Sensitivity check: country == 'FI' OR in bounding box\n")
    L.extend(_md_fill_table(f_un, {"DEIMS": deims_n, "ICOS": ic["union"], "ACTRIS": ac["union"]}))
    return "\n".join(L) + "\n"


def run_finland_only(table_a: pd.DataFrame, deims_counts: dict[str, int] | None, deims_total: int | None) -> int:
    for p in (ICOS_DIR / "manifest.json", ACTRIS_DIR / "manifest.json"):
        if not p.exists():
            sys.exit(f"missing {p.relative_to(ROOT)}")
    i_fi, i_un, ic = filter_icos_finland(cov.icos_records(ICOS_DIR))
    a_fi, a_un, ac = filter_actris_finland(cov.actris_records(ACTRIS_DIR))
    fill_fi = fill_rates(table_a, finland_widened_rows(table_a, i_fi, a_fi), deims_counts, deims_total)
    fill_un = fill_rates(table_a, finland_widened_rows(table_a, i_un, a_un), deims_counts, deims_total)
    f_fi, f_un = fill_summary(fill_fi), fill_summary(fill_un)
    fill_fi.to_csv(OUT_FILL_FINLAND, index=False)
    note = build_finland_note(f_fi, f_un, {"ICOS": ic, "ACTRIS": ac}, deims_total)
    OUT_NOTE_FINLAND.write_text(note, encoding="utf-8")
    print("Headline (country==FI):\n", f_fi.to_string(index=False))
    print("Union (FI or box):\n", f_un.to_string(index=False))
    return 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--concept-map", type=Path,
                    help="Table D file (outputs/table_d_concepts.csv); only its hand_checked rows are used (optional)")
    ap.add_argument("--finland-only", action="store_true")
    args = ap.parse_args(argv)

    for needed in (TABLE_A,):
        if not needed.exists():
            sys.exit(f"missing {needed.relative_to(ROOT)}")
    table_a = pd.read_csv(TABLE_A, keep_default_na=False)
    leftover = table_a[table_a.status == "not_in_cached_response"]
    if len(leftover):
        sys.exit(f"{len(leftover)} rows still have status not_in_cached_response: run scripts/refresh_table_a_status.py first")
    concept_map, map_info = (load_concept_map(args.concept_map) if args.concept_map else (None, None))

    not_computed, anomalies = [], []
    deims_counts = deims_total = None
    if list(RAW_DEIMS.glob("*.json")):
        records = load_deims_records(RAW_DEIMS)
        deims_total = len(records)
        deims_counts = deims_fill_counts(table_a, records)
        anomalies = [c for c, n in deims_counts.items() if n == 0]
    else:
        not_computed.append("eLTER (via DEIMS-SDR) fill rates: `data/raw/deims_detail/*.json` (git-ignored raw cache) is absent in this "
                            "checkout; run the script where it exists to fill the eLTER (via DEIMS-SDR) cells.")

    if args.finland_only:
        return run_finland_only(table_a, deims_counts, deims_total)
    for n in (WIDENED_ROWS, WIDENED_RUN):
        if not n.exists(): sys.exit(f"missing {n.relative_to(ROOT)}")
    widened_rows = pd.read_csv(WIDENED_ROWS, keep_default_na=False)
    widened_run = json.loads(WIDENED_RUN.read_text(encoding="utf-8"))
    cov_df = row_coverage(table_a)
    concepts = concept_table(table_a, concept_map)
    summary = concept_summary(concepts)
    fill = fill_rates(table_a, widened_rows, deims_counts, deims_total)
    fsum = fill_summary(fill)

    run = {
        "script": "scripts/build_table_e.py",
        "fetch_date": FETCH_DATE,
        "inputs": ["outputs/site_terms_fields.csv", "outputs/widened_fetch_table_a_rows.csv",
                   "outputs/widened_fetch_run.json"] + ([str(args.concept_map)] if args.concept_map else [])
                  + (["data/raw/deims_detail/*.json"] if deims_counts is not None else []),
        "concept_grouping": (f"hand_checked rows of `{args.concept_map.name}` ({map_info['hand_checked_rows']} rows; "
                             f"other match_basis values ignored: {map_info['ignored_rows_by_basis']})"
                             if args.concept_map else "exact `canonical_concept` text, no cross-RI map"),
        "records_in_fetch": {"DEIMS": deims_total,
                             "ICOS": widened_run["records"]["ICOS_stations"],
                             "ACTRIS": widened_run["records"]["ACTRIS_facilities"]},
        "icos_paths_outside_table_a": widened_run["paths_outside_table_a"]["ICOS"]["n"],
        "concept_groups": int(len(concepts)),
        "concepts_by_n_ris_populated": summary,
        "not_computed": not_computed,
        "deims_populated_rows_with_zero_records": anomalies,
    }
    cov_df.to_csv(OUT_COVERAGE, index=False)
    concepts.to_csv(OUT_CONCEPTS, index=False)
    fill.to_csv(OUT_FILL, index=False)
    OUT_RUN.write_text(json.dumps(run, indent=2) + "\n", encoding="utf-8")
    OUT_NOTE.write_text(build_note(cov_df, concepts, summary, fill, fsum, run), encoding="utf-8")
    print(cov_df.to_string(index=False))
    print("concept groups by number of RIs populated:", summary)
    print(fsum.to_string(index=False))
    for item in not_computed:
        print("NOT COMPUTED:", item)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
