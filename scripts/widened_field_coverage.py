"""Compare the field paths of the pilot caches with the widened ICOS and ACTRIS fetches.

Reads the widened raw caches written by ``fetch_icos_station_properties.py`` and
``fetch_actris_facility_details.py`` (plus the ACTRIS list cache) and the committed
Table A (``outputs/site_terms_fields.csv``) and allowlist. It writes three new files and
changes nothing that already exists:

* ``outputs/widened_fetch_paths.csv``: every field path found, how many records carry it
  and how many carry a non-empty value; the same two counts for the paired Finnish records
  (``same_place == yes`` rows of ``outputs/finland_candidates_labelled.csv``).
* ``outputs/widened_fetch_table_a_rows.csv``: for each ICOS and ACTRIS row of Table A, the
  status written there and what the widened fetch shows. Table A itself is not edited.
* ``outputs/widened_fetch_run.json``: endpoints, checksums, retrieval times and the counts.

Only paths and counts are written: no field value from any source, so no contact data.
A path counts as "with value" when the value is not null, not an empty string or list, and
not the literal string ``None`` (the 19 Oct audit treats that string as missing).

    python scripts/widened_field_coverage.py
"""
from __future__ import annotations

import json
import subprocess
import sys
from collections import Counter, defaultdict
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
ICOS_DIR = ROOT / "data" / "raw" / "icos_station_properties"
ACTRIS_DIR = ROOT / "data" / "raw" / "actris_facility_details"
ACTRIS_LIST = ROOT / "data" / "raw" / "actris_facilities.json"
TABLE_A = ROOT / "outputs" / "site_terms_fields.csv"
ALLOWLIST = ROOT / "outputs" / "site_terms_field_allowlist.csv"
LABELLED = ROOT / "outputs" / "finland_candidates_labelled.csv"
OUT_PATHS = ROOT / "outputs" / "widened_fetch_paths.csv"
OUT_ROWS = ROOT / "outputs" / "widened_fetch_table_a_rows.csv"
OUT_RUN = ROOT / "outputs" / "widened_fetch_run.json"


def has_value(value) -> bool:
    if value is None:
        return False
    if isinstance(value, str):
        return value.strip() not in ("", "None")
    if isinstance(value, (list, dict)):
        return len(value) > 0
    return True


def walk_paths(obj, prefix: str = ""):
    """Yield ``(path, value)`` for every dict key; list items share one ``[]`` path.

    Same path convention as ``extract_site_terms_field_allowlist.walk`` (parents are yielded
    too), but over the whole record instead of the first three list items.
    """
    if isinstance(obj, dict):
        for key, value in obj.items():
            path = f"{prefix}.{key}" if prefix else key
            yield path, value
            yield from walk_paths(value, path)
    elif isinstance(obj, list):
        for item in obj:
            yield from walk_paths(item, f"{prefix}[]")


def record_path_flags(record: dict) -> dict[str, bool]:
    """``{path: any value non-empty}`` for one record."""
    flags: dict[str, bool] = {}
    for path, value in walk_paths(record):
        flags[path] = flags.get(path, False) or has_value(value)
    return flags


def local_name(uri: str) -> str:
    return uri.rsplit("#", 1)[1] if "#" in uri else uri.rstrip("/").rsplit("/", 1)[-1]


def icos_records(cache_dir: Path) -> dict[str, dict[str, list]]:
    """``{station uri: {predicate uri: [object values]}}`` from the cached pages."""
    out: dict[str, dict[str, list]] = defaultdict(lambda: defaultdict(list))
    for page in sorted(cache_dir.glob("page_*.json")):
        for b in json.loads(page.read_text(encoding="utf-8"))["results"]["bindings"]:
            out[b["uri"]["value"]][b["p"]["value"]].append(b["o"]["value"])
    return out


def actris_records(detail_dir: Path) -> dict[str, dict]:
    return {p.stem: json.loads(p.read_text(encoding="utf-8")) for p in sorted(detail_dir.glob("*.json"))
            if p.name != "manifest.json"}


def count_paths(flag_by_record: dict[str, dict[str, bool]], paired: set[str]) -> pd.DataFrame:
    n_with, n_val, p_with, p_val = Counter(), Counter(), Counter(), Counter()
    for rid, flags in flag_by_record.items():
        for path, nonempty in flags.items():
            n_with[path] += 1
            n_val[path] += nonempty
            if rid in paired:
                p_with[path] += 1
                p_val[path] += nonempty
    n_total = len(flag_by_record)
    n_paired = len(paired & set(flag_by_record))
    rows = [{"path": p, "n_records": n_with[p], "n_with_value": n_val[p], "n_records_total": n_total,
             "n_paired": p_with[p], "n_paired_with_value": p_val[p], "n_paired_total": n_paired}
            for p in sorted(n_with)]
    return pd.DataFrame(rows)


def _norm_actris(p: str) -> str:
    return p.strip().lower()


def match_actris(canonical: str, path: str) -> bool:
    c, p = _norm_actris(canonical), _norm_actris(path)
    return p == c or p.startswith(c + ".")


def match_icos(canonical: str, predicate_uri: str) -> bool:
    """Same rule as Table A: namespace and a leading ``has`` are dropped, case ignored."""
    def norm(s: str) -> str:
        s = local_name(s) if ("/" in s or "#" in s) else s
        if "#" in s:
            s = s.split("#", 1)[1]
        s = s[3:] if s.startswith("has") and len(s) > 3 else s
        return s.lower()
    return norm(canonical) == norm(predicate_uri)


def paired_ids(labelled: pd.DataFrame) -> dict[str, set[str]]:
    yes = labelled[labelled.same_place == "yes"]
    out = {"ICOS": set(), "ACTRIS": set()}
    for side in ("a", "b"):
        for ri in out:
            out[ri] |= set(yes.loc[yes[f"ri_{side}"] == ri, f"record_id_{side}"].astype(str))
    return out


def rows_for_table_a(table_a: pd.DataFrame, counts: dict[str, pd.DataFrame]) -> pd.DataFrame:
    rows = []
    for _, row in table_a[table_a.ri.isin(["ICOS", "ACTRIS"])].iterrows():
        df = counts[row.ri]
        match = match_icos if row.ri == "ICOS" else match_actris
        hit = df[df.path.map(lambda p: match(row.canonical_concept, p))]
        n_total, n_paired_total = int(df.n_records_total.iloc[0]), int(df.n_paired_total.iloc[0])
        # a Table A concept can match several paths (ACTRIS extra_metadata.*): take the best covered one
        n_with = int(hit.n_with_value.max()) if len(hit) else 0
        n_pair = int(hit.n_paired_with_value.max()) if len(hit) else 0
        before = row.status
        if n_with > 0:
            after = "populated"
        elif len(hit):
            after = "present_but_always_empty"
        else:
            after = "absent_from_all_records"
        rows.append({"ri": row.ri, "canonical_concept": row.canonical_concept, "status_in_table_a": before,
                     "matching_paths": len(hit), "n_records_with_value": n_with, "n_records_total": n_total,
                     "n_paired_with_value": n_pair, "n_paired_total": n_paired_total,
                     "widened_fetch_result": after,
                     "change": f"{before} -> {after}"})
    return pd.DataFrame(rows)


def unmatched_paths(table_a: pd.DataFrame, counts: dict[str, pd.DataFrame]) -> dict[str, list[str]]:
    """Fetched paths that no Table A row of the same RI matches (outside the 117-field skeleton)."""
    out = {}
    for ri, match in (("ICOS", match_icos), ("ACTRIS", match_actris)):
        concepts = table_a.loc[table_a.ri == ri, "canonical_concept"].tolist()
        out[ri] = [p for p in counts[ri].path if not any(match(c, p) for c in concepts)]
    return out


def _git_rev() -> str | None:
    try:
        return subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=ROOT, text=True).strip()
    except Exception:  # pragma: no cover
        return None


def main() -> int:
    for needed in (ICOS_DIR / "manifest.json", ACTRIS_DIR / "manifest.json", ACTRIS_LIST, TABLE_A, ALLOWLIST, LABELLED):
        if not needed.exists():
            sys.exit(f"missing {needed.relative_to(ROOT)} (raw caches are git-ignored: run the two fetch scripts first)")
    paired = paired_ids(pd.read_csv(LABELLED, keep_default_na=False))
    table_a = pd.read_csv(TABLE_A, keep_default_na=False)
    allow = pd.read_csv(ALLOWLIST, keep_default_na=False)

    icos = icos_records(ICOS_DIR)
    icos_flags = {u: {p: any(has_value(o) for o in objs) for p, objs in preds.items()} for u, preds in icos.items()}
    actris = actris_records(ACTRIS_DIR)
    actris_flags = {i: record_path_flags(r) for i, r in actris.items()}
    list_records = json.loads(ACTRIS_LIST.read_text(encoding="utf-8"))
    list_flags = {r["identifier"]: record_path_flags(r) for r in list_records}

    counts = {"ICOS": count_paths(icos_flags, paired["ICOS"]), "ACTRIS": count_paths(actris_flags, paired["ACTRIS"])}
    list_counts = count_paths(list_flags, paired["ACTRIS"])

    out = pd.concat([counts["ICOS"].assign(ri="ICOS", stage="widened_station_properties"),
                     counts["ACTRIS"].assign(ri="ACTRIS", stage="facility_detail_all_records")])
    out["local_name"] = [local_name(p) if r == "ICOS" else "" for p, r in zip(out.path, out.ri)]
    out = out[["ri", "stage", "path", "local_name", "n_records", "n_with_value", "n_records_total",
               "n_paired", "n_paired_with_value", "n_paired_total"]]
    out.to_csv(OUT_PATHS, index=False)

    rows = rows_for_table_a(table_a, counts)
    rows.to_csv(OUT_ROWS, index=False)

    def n_allow(ri):
        return int((allow.ri == ri).sum())
    icos_manifest = json.loads((ICOS_DIR / "manifest.json").read_text(encoding="utf-8"))
    actris_manifest = json.loads((ACTRIS_DIR / "manifest.json").read_text(encoding="utf-8"))
    times = sorted(p["retrieved_at"] for p in actris_manifest["pages"] if p.get("retrieved_at"))
    run = {
        "git_revision": _git_rev(),
        "paths_before_in_committed_allowlist": {ri: n_allow(ri) for ri in ("DEIMS", "ICOS", "ACTRIS")},
        "paths_before_note": "ICOS = 8 SPARQL variable names; ACTRIS = paths of the first list record; DEIMS = paths of the cached detail records (first three list items per list).",
        "paths_after": {"ICOS": int(len(counts["ICOS"])), "ACTRIS_detail_all_records": int(len(counts["ACTRIS"])),
                        "ACTRIS_list_all_records": int(len(list_counts)), "DEIMS": "not refetched"},
        "records": {"ICOS_stations": len(icos), "ACTRIS_facilities": len(actris),
                    "ICOS_paired_in_raw": int(counts["ICOS"].n_paired_total.iloc[0]), "ICOS_paired_expected": len(paired["ICOS"]),
                    "ACTRIS_paired_in_raw": int(counts["ACTRIS"].n_paired_total.iloc[0]), "ACTRIS_paired_expected": len(paired["ACTRIS"])},
        "actris_detail_identical_to_list_record": sum(1 for r in list_records if actris.get(r["identifier"]) == r),
        "paths_outside_table_a": {ri: {"n": len(v), "paths": v} for ri, v in unmatched_paths(table_a, counts).items()},
        "table_a_changes": rows.groupby(["ri", "change"]).size().rename("n").reset_index().to_dict("records"),
        "icos_fetch": {"endpoint": icos_manifest["endpoint"], "n_rows": icos_manifest["n_rows"],
                       "pages": [{k: p[k] for k in ("file", "sha256", "bytes", "retrieved_at", "n_rows")} for p in icos_manifest["pages"]],
                       "query": icos_manifest["query"]},
        "actris_fetch": {"endpoint": actris_manifest["endpoint"], "n_requested": actris_manifest["n_requested"],
                         "n_cached": actris_manifest["n_cached"], "n_failures": len(actris_manifest["failures"]),
                         "first_retrieved_at": times[0] if times else None, "last_retrieved_at": times[-1] if times else None,
                         "list": actris_manifest.get("list"),
                         "detail_sha256_list_file": "outputs/widened_fetch_actris_detail_checksums.csv"},
    }
    OUT_RUN.write_text(json.dumps(run, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    pd.DataFrame([{"id": p["id"], "sha256": p["sha256"], "bytes": p["bytes"], "retrieved_at": p["retrieved_at"]}
                  for p in actris_manifest["pages"]]).to_csv(ROOT / "outputs" / "widened_fetch_actris_detail_checksums.csv", index=False)
    print(json.dumps({k: run[k] for k in ("paths_before_in_committed_allowlist", "paths_after", "records", "table_a_changes")}, indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
