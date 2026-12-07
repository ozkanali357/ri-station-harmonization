"""Refresh the ICOS and ACTRIS statuses of Table A (outputs/site_terms_fields.csv).

Run it AFTER ``build_site_terms_fields.py``: that builder only knows the pilot caches and still
writes ``not_in_cached_response`` for fields it could not see. This script replaces every such
status using the widened-fetch counts that are already committed
(``outputs/widened_fetch_table_a_rows.csv`` and ``outputs/widened_fetch_paths.csv``, written by
``widened_field_coverage.py`` from the raw caches). It needs no raw cache and no network.

Status vocabulary (one row = one canonical concept in one RI):

* ``populated``         at least one record has a non-empty value (``None``, ``""`` and null do not count)
* ``empty_in_source``   the source declares the field (a path exists in the records, or the ACTRIS
                        OpenAPI ``Facility`` schema lists it) but no record has a value
* ``not_offered``       no such path in the source and the schema does not list it
* ``excluded_by_rule``  DEIMS only, unchanged: present, but withheld from the public tables by the
                        prose/contact/geometry rule of ``extract_site_terms_field_allowlist.py``

DEIMS rows are not touched. A row that cannot be classified (no widened-fetch row for it) is
listed and the script stops without writing anything.

Only paths, counts and field names are written; no field value from any source.

    python scripts/refresh_table_a_status.py --actris-openapi PATH/actris_openapi.json   # first run
    python scripts/refresh_table_a_status.py                                           # later runs

The OpenAPI document is not in the repository (the Library copy carries a contact address). Its
``Facility`` property names are kept in ``outputs/table_a_declared_fields.csv``, which later runs read.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import sys
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from scripts import widened_field_coverage as cov  # noqa: E402

TABLE_A = ROOT / "outputs" / "site_terms_fields.csv"
WIDENED_ROWS = ROOT / "outputs" / "widened_fetch_table_a_rows.csv"
WIDENED_PATHS = ROOT / "outputs" / "widened_fetch_paths.csv"
DECLARED = ROOT / "outputs" / "table_a_declared_fields.csv"
RUN_JSON = ROOT / "outputs" / "table_a_status_refresh_run.json"

STATUSES = ("populated", "empty_in_source", "not_offered", "excluded_by_rule")
DECLARED_COLUMNS = ["ri", "field", "declared_in", "schema_version", "source_sha256"]


def classify_status(n_with_value: int, n_matching_paths: int, declared: bool) -> str:
    """Status for a field that is not excluded by rule."""
    if n_with_value > 0:
        return "populated"
    if n_matching_paths > 0 or declared:
        return "empty_in_source"
    return "not_offered"


def declared_from_openapi(openapi_path: Path) -> pd.DataFrame:
    """Names of the ``Facility`` schema properties of an ACTRIS OpenAPI document."""
    raw = openapi_path.read_bytes()
    doc = json.loads(raw)
    props = doc["components"]["schemas"]["Facility"]["properties"]
    version = doc.get("info", {}).get("version", "")
    sha = hashlib.sha256(raw).hexdigest()
    return pd.DataFrame(
        [{"ri": "ACTRIS", "field": name, "declared_in": "OpenAPI components.schemas.Facility.properties",
          "schema_version": version, "source_sha256": sha} for name in props],
        columns=DECLARED_COLUMNS,
    )


def _matcher(ri: str):
    return cov.match_icos if ri == "ICOS" else cov.match_actris


def refresh(table_a: pd.DataFrame, widened_rows: pd.DataFrame, widened_paths: pd.DataFrame,
            declared: dict[str, set[str]]) -> tuple[pd.DataFrame, list[dict], list[dict]]:
    """Return ``(new Table A, changes, unclassified)``; DEIMS rows pass through unchanged."""
    out = table_a.copy()
    changes: list[dict] = []
    unclassified: list[dict] = []
    wide = widened_rows.set_index(["ri", "canonical_concept"])
    for idx, row in table_a.iterrows():
        if row.ri == "DEIMS":
            if row.status not in ("populated", "excluded_by_rule"):
                unclassified.append({"ri": row.ri, "canonical_concept": row.canonical_concept,
                                     "status": row.status, "reason": "DEIMS needs the raw detail cache"})
            continue
        key = (row.ri, row.canonical_concept)
        if key not in wide.index:
            unclassified.append({"ri": row.ri, "canonical_concept": row.canonical_concept,
                                 "status": row.status, "reason": "no widened-fetch row"})
            continue
        w = wide.loc[key]
        is_declared = row.canonical_concept in declared.get(row.ri, set())
        new = classify_status(int(w.n_records_with_value), int(w.matching_paths), is_declared)
        sub = widened_paths[widened_paths.ri == row.ri]
        hits = sub[sub.path.map(lambda p: _matcher(row.ri)(row.canonical_concept, p))]
        if new == "populated":
            path = "|".join(hits[hits.n_with_value > 0].path) or row.ri_field_path
        elif len(hits):
            path = "|".join(hits.path)
        else:
            path = row.canonical_concept if is_declared else ""
        if row.status == "populated" and new == "populated":
            path = row.ri_field_path  # already described by the pilot builder; keep as is
        if (row.status, row.ri_field_path) != (new, path):
            out.at[idx, "status"] = new
            out.at[idx, "ri_field_path"] = path
        if row.status != new:
            changes.append({"ri": row.ri, "canonical_concept": row.canonical_concept,
                            "from": row.status, "to": new, "n_with_value": int(w.n_records_with_value),
                            "n_total": int(w.n_records_total)})
    return out, changes, unclassified


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--actris-openapi", type=Path, help="ACTRIS OpenAPI JSON; writes outputs/table_a_declared_fields.csv")
    args = ap.parse_args(argv)

    for needed in (TABLE_A, WIDENED_ROWS, WIDENED_PATHS):
        if not needed.exists():
            sys.exit(f"missing {needed.relative_to(ROOT)}")
    if args.actris_openapi:
        decl_df = declared_from_openapi(args.actris_openapi)
    elif DECLARED.exists():
        decl_df = pd.read_csv(DECLARED, keep_default_na=False)
    else:
        sys.exit(f"missing {DECLARED.relative_to(ROOT)}: pass --actris-openapi once")
    declared = {ri: set(g.field) for ri, g in decl_df.groupby("ri")}

    table_a = pd.read_csv(TABLE_A, keep_default_na=False)
    new, changes, unclassified = refresh(
        table_a, pd.read_csv(WIDENED_ROWS, keep_default_na=False),
        pd.read_csv(WIDENED_PATHS, keep_default_na=False), declared)
    if unclassified:
        print("cannot classify (nothing written):", file=sys.stderr)
        for u in unclassified:
            print(f"  {u}", file=sys.stderr)
        return 1

    decl_df.to_csv(DECLARED, index=False)
    new.to_csv(TABLE_A, index=False)
    counts = new.groupby(["ri", "status"]).size().rename("n").reset_index().to_dict("records")
    RUN_JSON.write_text(json.dumps({
        "script": "scripts/refresh_table_a_status.py",
        "inputs": ["outputs/widened_fetch_table_a_rows.csv", "outputs/widened_fetch_paths.csv",
                   "outputs/table_a_declared_fields.csv"],
        "status_vocabulary": list(STATUSES),
        "rows": int(len(new)),
        "status_counts": counts,
        "changes": changes,
        "deims_rows_changed": 0,
        "not_in_cached_response_left": int((new.status == "not_in_cached_response").sum()),
    }, indent=2) + "\n", encoding="utf-8")
    print(f"wrote {TABLE_A.relative_to(ROOT)}: {len(new)} rows, {len(changes)} status changes")
    print(new.groupby(["ri", "status"]).size().to_string())
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
