"""Offline tests for the Table A status refresh and the Table E script.

Everything is built from small frames and from ``tests/data/deims_detail_sample.json`` (real DEIMS
detail records, three sites). The network and the git-ignored raw caches are never touched.
"""
import importlib.util
import json
import sys
from pathlib import Path

import pandas as pd
import pytest

ROOT = Path(__file__).resolve().parents[1]
DATA = Path(__file__).parent / "data"


def _load(name):
    sys.path.insert(0, str(ROOT))
    spec = importlib.util.spec_from_file_location(name, ROOT / "scripts" / f"{name}.py")
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


refresh = _load("refresh_table_a_status")
te = _load("build_table_e")

A_COLS = ["canonical_concept", "ri", "ri_field_path", "ri_field_name", "data_type", "controlled_vocabulary",
          "controlled_values_observed", "definition", "in_scope", "status", "licence"]


def _row(ri, concept, status, path="", in_scope=True):
    return {"canonical_concept": concept, "ri": ri, "ri_field_path": path, "ri_field_name": concept,
            "data_type": "unknown", "controlled_vocabulary": "", "controlled_values_observed": "",
            "definition": "", "in_scope": in_scope, "status": status, "licence": ""}


def _wide(ri, concept, n_with, matching, total):
    return {"ri": ri, "canonical_concept": concept, "status_in_table_a": "", "matching_paths": matching,
            "n_records_with_value": n_with, "n_records_total": total, "n_paired_with_value": 0,
            "n_paired_total": 0, "widened_fetch_result": "", "change": ""}


def _path(ri, path, n_with, total):
    return {"ri": ri, "stage": "", "path": path, "local_name": "", "n_records": n_with, "n_with_value": n_with,
            "n_records_total": total, "n_paired": 0, "n_paired_with_value": 0, "n_paired_total": 0}


# ---- status logic -------------------------------------------------------------------------------

@pytest.mark.parametrize("n_with,paths,declared,expected", [
    (5, 1, False, "populated"),
    (1, 0, False, "populated"),
    (0, 1, False, "empty_in_source"),   # path exists, never a value
    (0, 0, True, "empty_in_source"),    # declared by the schema, absent from every record
    (0, 0, False, "not_offered"),
])
def test_classify_status(n_with, paths, declared, expected):
    assert refresh.classify_status(n_with, paths, declared) == expected


def _small_inputs():
    table_a = pd.DataFrame([
        _row("ICOS", "hasAtcId", "not_in_cached_response"),
        _row("ICOS", "hasName", "populated", "name"),
        _row("ACTRIS", "description", "not_in_cached_response"),
        _row("ACTRIS", "ghost", "not_in_cached_response"),
        _row("ACTRIS", "name", "populated", "name"),
        _row("DEIMS", "general.siteName", "populated", "attributes.general.siteName"),
        _row("DEIMS", "general.abstract", "excluded_by_rule", "attributes.general.abstract"),
    ], columns=A_COLS)
    wide = pd.DataFrame([
        _wide("ICOS", "hasAtcId", 78, 1, 541), _wide("ICOS", "hasName", 541, 1, 541),
        _wide("ACTRIS", "description", 0, 0, 1524), _wide("ACTRIS", "ghost", 0, 0, 1524),
        _wide("ACTRIS", "name", 1524, 1, 1524)])
    paths = pd.DataFrame([_path("ICOS", "http://meta.icos-cp.eu/ontologies/cpmeta/hasAtcId", 78, 541),
                          _path("ACTRIS", "name", 1524, 1524)])
    return table_a, wide, paths


def test_refresh_replaces_every_not_in_cached_response():
    table_a, wide, paths = _small_inputs()
    out, changes, unclassified = refresh.refresh(table_a, wide, paths, {"ACTRIS": {"description"}})
    assert unclassified == []
    status = dict(zip(zip(out.ri, out.canonical_concept), out.status))
    assert status[("ICOS", "hasAtcId")] == "populated"
    assert status[("ACTRIS", "description")] == "empty_in_source"   # declared, always absent
    assert status[("ACTRIS", "ghost")] == "not_offered"             # not declared, no path
    assert "not_in_cached_response" not in set(out.status)
    assert {c["canonical_concept"] for c in changes} == {"hasAtcId", "description", "ghost"}
    row = out[(out.ri == "ICOS") & (out.canonical_concept == "hasAtcId")].iloc[0]
    assert row.ri_field_path.endswith("/hasAtcId")


def test_refresh_leaves_deims_and_existing_populated_rows_alone():
    table_a, wide, paths = _small_inputs()
    out, _, _ = refresh.refresh(table_a, wide, paths, {})
    pd.testing.assert_frame_equal(out[out.ri == "DEIMS"], table_a[table_a.ri == "DEIMS"])
    kept = out[(out.ri == "ICOS") & (out.canonical_concept == "hasName")].iloc[0]
    assert (kept.status, kept.ri_field_path) == ("populated", "name")


def test_refresh_populated_row_that_turns_empty_is_reclassified():
    table_a, wide, paths = _small_inputs()
    wide.loc[(wide.ri == "ICOS") & (wide.canonical_concept == "hasName"), ["n_records_with_value"]] = 0
    out, changes, _ = refresh.refresh(table_a, wide, paths, {})
    assert out[(out.ri == "ICOS") & (out.canonical_concept == "hasName")].status.iloc[0] == "empty_in_source"
    assert any(c["from"] == "populated" and c["to"] == "empty_in_source" for c in changes)


def test_refresh_lists_rows_it_cannot_classify():
    table_a, wide, paths = _small_inputs()
    wide = wide[wide.canonical_concept != "ghost"]
    table_a.loc[len(table_a)] = _row("DEIMS", "general.x", "not_in_cached_response")
    _, _, unclassified = refresh.refresh(table_a, wide, paths, {})
    assert {(u["ri"], u["canonical_concept"]) for u in unclassified} == {("ACTRIS", "ghost"), ("DEIMS", "general.x")}


def test_declared_from_openapi(tmp_path):
    doc = {"info": {"version": "v3"}, "components": {"schemas": {"Facility": {"properties": {
        "identifier": {"type": "string"}, "description": {"type": "string"}}}}}}
    f = tmp_path / "openapi.json"
    f.write_text(json.dumps(doc))
    df = refresh.declared_from_openapi(f)
    assert list(df.field) == ["identifier", "description"]
    assert set(df.schema_version) == {"v3"} and df.source_sha256.str.len().eq(64).all()
    assert list(df.columns) == refresh.DECLARED_COLUMNS


# ---- Table E ------------------------------------------------------------------------------------

def _table_e_a():
    return pd.DataFrame([
        _row("DEIMS", "general.siteName", "populated", "attributes.general.siteName"),
        _row("DEIMS", "general.abstract", "excluded_by_rule"),
        _row("ICOS", "identifier", "populated"),
        _row("ICOS", "hasAtcId", "populated"),
        _row("ACTRIS", "identifier", "populated"),
        _row("ACTRIS", "description", "empty_in_source"),
    ], columns=A_COLS)


def test_row_coverage_uses_both_denominators():
    a = _table_e_a()
    a.loc[a.canonical_concept == "general.abstract", "in_scope"] = False
    cov = te.row_coverage(a).set_index("ri")
    assert cov.loc["DEIMS", "rows_own"] == 2 and cov.loc["DEIMS", "rows_in_scope"] == 1
    assert cov.loc["DEIMS", "coverage_of_own_rows"] == 0.5
    assert cov.loc["DEIMS", "coverage_of_in_scope_rows"] == 1.0
    assert cov.loc["ACTRIS", "empty_in_source"] == 1 and cov.loc["ICOS", "coverage_of_own_rows"] == 1.0


def test_concepts_exact_name_and_summary():
    c = te.concept_table(_table_e_a()).set_index("concept_group")
    assert c.loc["identifier", "n_ris_populated"] == 2 and c.loc["identifier", "n_ris_with_row"] == 2
    assert c.loc["description", "n_ris_populated"] == 0 and c.loc["description", "ACTRIS_status"] == "empty_in_source"
    assert c.loc["general.abstract", "DEIMS_status"] == "excluded_by_rule"
    assert te.concept_summary(c.reset_index()) == {"0": 2, "1": 2, "2": 1, "3": 0}


def test_concepts_with_hand_made_map_reach_three_ris():
    cmap = pd.DataFrame([("DEIMS", "general.siteName", "site name"), ("ICOS", "identifier", "site name"),
                         ("ACTRIS", "identifier", "site name")], columns=["ri", "canonical_concept", "concept_group"])
    c = te.concept_table(_table_e_a(), cmap).set_index("concept_group")
    assert c.loc["site name", "n_ris_populated"] == 3


def test_fill_rates_from_widened_counts_and_deims_records(tmp_path):
    sample = json.loads((DATA / "deims_detail_sample.json").read_text(encoding="utf-8"))
    records = list(sample.values())
    a = pd.DataFrame([
        _row("DEIMS", "general.siteName", "populated", "attributes.general.siteName"),
        _row("DEIMS", "general.never", "populated", "attributes.general.never"),
        _row("ICOS", "hasAtcId", "populated"),
        _row("ACTRIS", "description", "empty_in_source"),
    ], columns=A_COLS)
    counts = te.deims_fill_counts(a, records)
    assert counts["general.never"] == 0
    wide = pd.DataFrame([_wide("ICOS", "hasAtcId", 78, 1, 541)])
    fill = te.fill_rates(a, wide, counts, len(records)).set_index("canonical_concept")
    assert fill.loc["hasAtcId", "n_records_with_value"] == 78 and fill.loc["hasAtcId", "fill_rate"] == round(78 / 541, 4)
    assert fill.loc["general.never", "fill_rate"] == 0.0
    assert fill.loc["general.siteName", "n_records_total"] == 3
    assert "description" not in fill.index   # only populated rows have a fill rate


def test_fill_rates_deims_blank_without_raw_cache():
    a = _table_e_a()
    wide = pd.DataFrame([_wide("ICOS", "identifier", 155, 1, 541), _wide("ICOS", "hasAtcId", 78, 1, 541),
                         _wide("ACTRIS", "identifier", 1524, 1, 1524)])
    fill = te.fill_rates(a, wide, None, None)
    d = fill[fill.ri == "DEIMS"]
    assert d.fill_rate.isna().all() and d.n_records_total.isna().all()
    assert fill[fill.ri == "ICOS"].fill_rate.notna().all()


def test_has_value_ignores_literal_none_and_empty():
    flags = te.cov.record_path_flags({"a": "None", "b": "", "c": [], "d": None, "e": "x", "f": [{"g": "y"}]})
    assert not any(flags[k] for k in ("a", "b", "c", "d"))
    assert flags["e"] and flags["f[].g"]


def test_main_writes_outputs_and_flags_missing_deims_cache(tmp_path, monkeypatch, capsys):
    a = _table_e_a()
    a_path, wide_path, run_path = tmp_path / "a.csv", tmp_path / "w.csv", tmp_path / "run.json"
    a.to_csv(a_path, index=False)
    pd.DataFrame([_wide("ICOS", "identifier", 155, 1, 541), _wide("ICOS", "hasAtcId", 78, 1, 541),
                  _wide("ACTRIS", "identifier", 1524, 1, 1524),
                  _wide("ACTRIS", "description", 0, 0, 1524)]).to_csv(wide_path, index=False)
    run_path.write_text(json.dumps({"records": {"ICOS_stations": 541, "ACTRIS_facilities": 1524},
                                    "paths_outside_table_a": {"ICOS": {"n": 23}}}))
    for name, value in {"TABLE_A": a_path, "WIDENED_ROWS": wide_path, "WIDENED_RUN": run_path,
                        "RAW_DEIMS": tmp_path / "absent",
                        "OUT_COVERAGE": tmp_path / "cov.csv", "OUT_CONCEPTS": tmp_path / "con.csv",
                        "OUT_FILL": tmp_path / "fill.csv", "OUT_NOTE": tmp_path / "note.md",
                        "OUT_RUN": tmp_path / "out_run.json"}.items():
        monkeypatch.setattr(te, name, value)
    assert te.main([]) == 0
    run = json.loads((tmp_path / "out_run.json").read_text())
    assert run["records_in_fetch"] == {"DEIMS": None, "ICOS": 541, "ACTRIS": 1524}
    assert run["concepts_by_n_ris_populated"]["2"] == 1
    assert len(run["not_computed"]) == 1 and "deims_detail" in run["not_computed"][0]
    note = (tmp_path / "note.md").read_text()
    assert "Not computed" in note and "Single fetch dated 2026-12-07" in note and "nan" not in note
    assert "@" not in note


def test_main_refuses_leftover_not_in_cached_response(tmp_path, monkeypatch):
    a = _table_e_a()
    a.loc[0, "status"] = "not_in_cached_response"
    a.to_csv(tmp_path / "a.csv", index=False)
    (tmp_path / "w.csv").write_text("ri\n")
    (tmp_path / "run.json").write_text("{}")
    monkeypatch.setattr(te, "TABLE_A", tmp_path / "a.csv")
    monkeypatch.setattr(te, "WIDENED_ROWS", tmp_path / "w.csv")
    monkeypatch.setattr(te, "WIDENED_RUN", tmp_path / "run.json")
    with pytest.raises(SystemExit, match="not_in_cached_response"):
        te.main([])


# ---- committed outputs --------------------------------------------------------------------------

def test_committed_table_a_has_no_unclassified_rows():
    a = pd.read_csv(ROOT / "outputs" / "site_terms_fields.csv", keep_default_na=False)
    assert len(a) == 117
    assert "not_in_cached_response" not in set(a.status)
    assert set(a.status) <= set(refresh.STATUSES)
    counts = a.groupby(["ri", "status"]).size().to_dict()
    assert counts == {("ACTRIS", "empty_in_source"): 3, ("ACTRIS", "populated"): 13,
                      ("DEIMS", "excluded_by_rule"): 17, ("DEIMS", "populated"): 64,
                      ("ICOS", "populated"): 20}


def test_committed_table_e_outputs_hold_no_emails_or_values():
    import re
    email = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")
    for name in ("table_e_row_coverage.csv", "table_e_concepts.csv", "table_e_fill_rates.csv",
                 "table_e_note.md", "table_e_run.json", "table_a_declared_fields.csv"):
        assert not email.search((ROOT / "outputs" / name).read_text(encoding="utf-8")), name


def test_finland_filter_keeps_fi_country_and_box_only():
    P = te.ICOS_CPMETA
    icos = {
        "u_fi": {P + "countryCode": ["FI"], P + "hasLatitude": ["59.78"], P + "hasLongitude": ["21.37"]},
        "u_box": {P + "countryCode": ["SE"], P + "hasLatitude": ["64.25"], P + "hasLongitude": ["19.77"]},
        "u_out": {P + "countryCode": ["DE"], P + "hasLatitude": ["51.0"], P + "hasLongitude": ["10.0"]},
    }
    fi_i, un_i, st_i = te.filter_icos_finland(icos)
    assert set(fi_i) == {"u_fi"} and set(un_i) == {"u_fi", "u_box"}
    actris = {
        "a_fi": {"country_code": "FI", "location": {"coordinates": [21.38, 59.78]}},
        "a_box": {"country_code": "SE", "location": {"coordinates": [19.77, 64.25]}},
        "a_out": {"country_code": "AT", "location": {"coordinates": [12.96, 47.05]}},
    }
    fi_a, un_a, st_a = te.filter_actris_finland(actris)
    assert set(fi_a) == {"a_fi"} and set(un_a) == {"a_fi", "a_box"}
