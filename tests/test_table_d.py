"""Offline tests for Table D (cross-RI field matches) and the Table E ``--concept-map`` filter.

Small frames for the logic; the committed inputs for the end-to-end checks. The network, the pinned MiniLM
weights and the git-ignored raw caches are never touched: the local similarity step is tested with a toy
embedder that only stands in for the model, never for results.
"""
import importlib.util
import re
import sys
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

ROOT = Path(__file__).resolve().parents[1]


def _load(name):
    sys.path.insert(0, str(ROOT))
    spec = importlib.util.spec_from_file_location(name, ROOT / "scripts" / f"{name}.py")
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


td = _load("build_table_d")
sim_mod = _load("table_d_similarity")
te = _load("build_table_e")

HAND_COLS = td.HAND_COLUMNS


def _fields(spec):
    """spec: list of (ri, field, baseline)."""
    rows = [td._field_row(ri, f, [f], "populated", 5, 10, base) for ri, f, base in spec]
    df = pd.DataFrame(rows)
    cls = [td.classify_field(f) for f in df.field]
    df["topic_class"], df["field_batch"], df["batch_reason"] = zip(*cls)
    df["similarity_eligible"] = ~df.field.map(lambda f: bool(td.CONTACT_RE.search(f)))
    df["ri_rank"] = df.ri.map(td.RI_RANK)
    return df


def _sim(rows):
    return pd.DataFrame(rows, columns=["ri_a", "field_a", "ri_b", "field_b", "minilm_name_sim"])


def _hand(rows):
    return pd.DataFrame(rows, columns=HAND_COLS)


# ---- classification and batches -------------------------------------------------------------------

@pytest.mark.parametrize("name,cls,batch", [
    ("geographic.coordinates", "core_site_metadata", "1"),
    ("geographic.elevation.avg", "core_site_metadata", "1"),
    ("general.yearEstablished", "core_site_metadata", "1"),
    ("hasStationId", "core_site_metadata", "1"),
    ("general.siteType", "core_site_metadata", "1"),
    ("environmentalCharacteristics.airTemperature.unit", "meteorology_soil", "2"),
    ("hasMeanAnnualPrecip", "meteorology_soil", "2"),
    ("environmentalCharacteristics.soils", "meteorology_soil", "2"),
    ("infrastructure.accessType", "other", "1"),
    ("hasFunding", "other", "1"),
])
def test_classify_field(name, cls, batch):
    c, b, _ = td.classify_field(name)
    assert (c, b) == (cls, batch)


def test_pair_batch_prefers_meteorology_soil():
    assert td.batch_of_classes(["core_site_metadata", "meteorology_soil"])[0] == "2"
    assert td.batch_of_classes(["other", "core_site_metadata"])[0] == "1"
    assert td.batch_of_classes(["other", "other"]) == ("1", td.FOLDED_REASON)


# ---- proposals -------------------------------------------------------------------------------------

def test_mutual_best_requires_both_directions():
    sim = _sim([("DEIMS", "a1", "ICOS", "b1", 0.9), ("DEIMS", "a1", "ICOS", "b2", 0.8),
                ("DEIMS", "a2", "ICOS", "b1", 0.95), ("DEIMS", "a2", "ICOS", "b2", 0.1)])
    eligible = {("DEIMS", "a1"), ("DEIMS", "a2"), ("ICOS", "b1"), ("ICOS", "b2")}
    got = {(p["field_a"], p["field_b"]) for p in td.mutual_best_pairs(sim, eligible)}
    assert got == {("a2", "b1")}                      # a1's best (b1) prefers a2: not mutual


def test_mutual_best_skips_ineligible_fields():
    sim = _sim([("DEIMS", "a1", "ICOS", "hasEmail", 0.99), ("DEIMS", "a1", "ICOS", "b2", 0.2)])
    got = td.mutual_best_pairs(sim, {("DEIMS", "a1"), ("ICOS", "b2")})
    assert [(p["field_a"], p["field_b"]) for p in got] == [("a1", "b2")]


# ---- grouping --------------------------------------------------------------------------------------

def test_exact_name_group_and_nothing_starts_hand_checked():
    f = _fields([("ICOS", "identifier", True), ("ACTRIS", "identifier", True), ("DEIMS", "x", True)])
    out = td.build_groups(f, [], _hand([]))
    bases = {tuple(m[0] for m in g["members"]): g["basis"] for g in out["groups"]}
    assert bases[("ICOS", "ACTRIS")] == "exact_name"
    assert bases[("DEIMS",)] == ""
    assert all(g["basis"] != "hand_checked" for g in out["groups"])


def _prop(ra, fa, rb, fb, s):
    return {"ri_a": ra, "field_a": fa, "ri_b": rb, "field_b": fb, "minilm_name_sim": s,
            "rank_a_to_b": 1, "rank_b_to_a": 1}


def test_three_way_group_needs_all_three_pairs():
    f = _fields([("DEIMS", "a", True), ("ICOS", "b", True), ("ACTRIS", "c", True)])
    two = [_prop("DEIMS", "a", "ICOS", "b", 0.9), _prop("ICOS", "b", "ACTRIS", "c", 0.8)]
    groups = td.build_groups(f, two, _hand([]))["groups"]
    assert sorted(len(g["members"]) for g in groups) == [1, 2]       # no chaining a-b-c
    three = two + [_prop("DEIMS", "a", "ACTRIS", "c", 0.7)]
    groups = td.build_groups(f, three, _hand([]))["groups"]
    assert [len(g["members"]) for g in groups] == [3]
    assert groups[0]["basis"] == "proposed_by_similarity"


def test_proposal_never_extends_exact_name_row():
    f = _fields([("DEIMS", "a", True), ("ICOS", "identifier", True), ("ACTRIS", "identifier", True)])
    props = [_prop("DEIMS", "a", "ICOS", "identifier", 0.9), _prop("DEIMS", "a", "ACTRIS", "identifier", 0.9)]
    groups = td.build_groups(f, props, _hand([]))["groups"]
    by_size = sorted(len(g["members"]) for g in groups)
    assert by_size == [1, 2]
    two = next(g for g in groups if len(g["members"]) == 2)
    assert two["basis"] == "exact_name"


def test_one_field_per_ri_in_a_row():
    f = _fields([("DEIMS", "a", True), ("ICOS", "b1", True), ("ICOS", "b2", True)])
    props = [_prop("DEIMS", "a", "ICOS", "b1", 0.9), _prop("DEIMS", "a", "ICOS", "b2", 0.8)]
    groups = td.build_groups(f, props, _hand([]))["groups"]
    assert all(len({m[0] for m in g["members"]}) == len(g["members"]) for g in groups)


def test_hand_checked_yes_makes_a_frozen_row_and_no_blocks_proposal():
    f = _fields([("DEIMS", "a", True), ("ICOS", "b", True), ("ACTRIS", "c", True)])
    hand = _hand([("DEIMS", "a", "ICOS", "b", "yes", "both landing pages checked", "ali", "2026-12-08")])
    props = [_prop("DEIMS", "a", "ACTRIS", "c", 0.9), _prop("ICOS", "b", "ACTRIS", "c", 0.9)]
    groups = td.build_groups(f, props, hand)["groups"]
    bases = {frozenset(m[0] for m in g["members"]): g["basis"] for g in groups}
    assert bases[frozenset({"DEIMS", "ICOS"})] == "hand_checked"      # not extended by c
    no = _hand([("DEIMS", "a", "ICOS", "b", "no", "different things", "ali", "2026-12-08")])
    groups = td.build_groups(f, [_prop("DEIMS", "a", "ICOS", "b", 0.9)], no)["groups"]
    assert [len(g["members"]) for g in groups] == [1, 1, 1]


def test_incomplete_hand_checked_group_is_refused():
    f = _fields([("DEIMS", "a", True), ("ICOS", "b", True), ("ACTRIS", "c", True)])
    hand = _hand([("DEIMS", "a", "ICOS", "b", "yes", "e", "ali", "2026-12-08"),
                  ("ICOS", "b", "ACTRIS", "c", "yes", "e", "ali", "2026-12-08")])
    with pytest.raises(ValueError, match="not complete"):
        td.build_groups(f, [], hand)


def test_hand_file_needs_decision_and_reviewer(tmp_path):
    f = _fields([("DEIMS", "a", True), ("ICOS", "b", True)])
    p = tmp_path / "h.csv"
    p.write_text(",".join(HAND_COLS) + "\nDEIMS,a,ICOS,b,yes,ev,,\n")
    with pytest.raises(ValueError, match="checked_by"):
        td.load_hand_checked(p, f)
    p.write_text(",".join(HAND_COLS) + "\nDEIMS,a,ICOS,b,maybe,ev,ali,2026-12-08\n")
    with pytest.raises(ValueError, match="yes or no"):
        td.load_hand_checked(p, f)
    p.write_text(",".join(HAND_COLS) + "\nDEIMS,a,ICOS,zzz,yes,ev,ali,2026-12-08\n")
    with pytest.raises(ValueError, match="unknown field"):
        td.load_hand_checked(p, f)
    p.write_text(",".join(HAND_COLS) + "\n")
    assert td.load_hand_checked(p, f).empty


# ---- the committed inputs --------------------------------------------------------------------------

@pytest.fixture(scope="module")
def built():
    return td.build_all(write=False)


def test_counts_on_committed_inputs(built):
    c = built["run"]["counts"]
    assert (c["rows_total"], c["baseline_total"], c["outside_baseline_total"]) == (140, 117, 23)
    assert {ri: x["rows"] for ri, x in c["per_ri"].items()} == {"DEIMS": 81, "ICOS": 43, "ACTRIS": 16}
    assert {ri: x["paths_listed"] for ri, x in c["per_ri"].items()} == {"DEIMS": 81, "ICOS": 44, "ACTRIS": 22}
    assert c["paths_listed_total"] == 147
    assert c["rows_by_basis"]["hand_checked"] == 4 and built["run"]["hand_checked_rows"] == 27


def test_every_field_is_in_exactly_one_row_and_basis_is_valid(built):
    t, f = built["table"], built["fields"]
    seen = [(ri, r[f"{ri}_field"]) for _, r in t.iterrows() for ri in td.RIS if r[f"{ri}_field"]]
    assert len(seen) == len(set(seen)) == len(f)
    assert set(t.match_basis) <= {"", *td.BASES}
    assert (t[t.n_ris == 1].match_basis == "").all() and (t[t.n_ris > 1].match_basis != "").all()
    assert t.concept_id.is_unique


def test_baseline_117_flag_reproduces_the_117_reading(built):
    f = built["fields"]
    base_only = td.build_all(baseline_only=True, write=False)
    assert len(base_only["fields"]) == 117
    key = ["ri", "field", "field_paths", "status", "n_with_value", "fill_rate"]
    a = f[f.baseline_117][key].reset_index(drop=True)
    b = base_only["fields"][key].reset_index(drop=True)
    pd.testing.assert_frame_equal(a, b)
    assert not base_only["table"].baseline_117.eq(False).any()


def test_contact_paths_are_withheld_and_never_scored(built):
    f = built["fields"].set_index(["ri", "field"])
    for name in ("hasEmail", "dcat#contactPoint"):
        row = f.loc[("ICOS", name)]
        assert row.status == "excluded_by_rule" and pd.isna(row.fill_rate) and not row.similarity_eligible
    pairs = built["pairs"]
    assert not ((pairs.field_a.isin(["hasEmail", "dcat#contactPoint"]))
                | (pairs.field_b.isin(["hasEmail", "dcat#contactPoint"]))).any()


def test_excluded_by_rule_rows_have_no_fill_rate(built):
    f = built["fields"]
    assert f[f.status == "excluded_by_rule"].fill_rate.isna().all()


def test_no_row_or_pair_is_unbatched_and_note_uses_the_elter_label(built):
    p, t = built["pairs"], built["table"]
    assert set(p.review_batch) <= {"1", "2"}
    assert set(t[(t.n_ris > 1) & (t.match_basis != "hand_checked")].review_batch) <= {"1", "2"}
    note = td.build_note(t, built["fields"], built["run"], "")
    assert "unbatched" not in note and "| eLTER (via DEIMS-SDR) |" in note and "| DEIMS |" not in note
    assert "DEIMS" not in " ".join(w for w in note.split() if w.startswith("|DEIMS"))


def test_review_order_is_batch_one_first(built):
    p = built["pairs"]
    rank = p.review_batch.map(td.BATCH_RANK)
    assert rank.is_monotonic_increasing
    assert list(p.review_order) == list(range(1, len(p) + 1))
    assert p.decision.isin(["", "yes", "no"]).all() and ((p.decision == "") == (p.checked_by == "")).all()


def test_no_email_address_or_definition_text_in_outputs(built, tmp_path):
    t = built["table"].to_csv(index=False) + built["pairs"].to_csv(index=False)
    assert not re.search(r"[A-Za-z0-9._-]+@[A-Za-z0-9.-]+\.[a-z]+", t)
    assert "FLAGGED" not in t
    assert "definition" not in " ".join(built["table"].columns).lower()


def test_hand_checked_only_from_hand_file(tmp_path):
    p = tmp_path / "h.csv"
    p.write_text(",".join(HAND_COLS) + "\nICOS,identifier,ACTRIS,identifier,yes,landing pages,ali,2026-12-08\n")
    res = td.build_all(hand_path=p, write=False)
    t = res["table"]
    assert (t.match_basis == "hand_checked").sum() == 1
    row = t[t.match_basis == "hand_checked"].iloc[0]
    assert (row.ICOS_field, row.ACTRIS_field) == ("identifier", "identifier") and row.review_order == ""


# ---- local similarity step --------------------------------------------------------------------------

def _toy_embed(texts):
    """Stands in for MiniLM in tests only: character-count vectors."""
    return np.array([[t.lower().count(c) for c in "abcdefghijklmnopqrstuvwxyz"] for t in texts], dtype=float)


def test_cross_ri_similarity_is_exact_brute_force_over_all_pairs():
    f = _fields([("DEIMS", "alpha", True), ("DEIMS", "beta", True), ("ICOS", "alpha", True),
                 ("ICOS", "hasEmail", False), ("ACTRIS", "gamma", True)])
    out = sim_mod.cross_ri_similarity(f, _toy_embed)
    assert len(out) == 2 * 1 + 2 * 1 + 1 * 1             # DEIMS-ICOS, DEIMS-ACTRIS, ICOS-ACTRIS; hasEmail left out
    assert not out.field_b.eq("hasEmail").any() and not out.field_a.eq("hasEmail").any()
    same = out[(out.field_a == "alpha") & (out.field_b == "alpha")].minilm_name_sim.iloc[0]
    assert same == 1.0
    assert (out.ri_a.map(td.RI_RANK) < out.ri_b.map(td.RI_RANK)).all()


def test_regression_check_flags_a_drift(tmp_path):
    new = _sim([("DEIMS", "a", "ICOS", "b", 0.5), ("DEIMS", "a", "ICOS", "c", 0.2)])
    old = tmp_path / "old.csv"
    old.write_text("ri_a,field_a,ri_b,field_b,minilm_name_sim\nDEIMS,a,ICOS,b,0.5001\nDEIMS,a,ICOS,c,0.2\n")
    ok = sim_mod.regression_check(new, {("DEIMS", "ICOS"): old}, 0.0005)
    assert ok["ok"] and ok["pairs_compared"] == 2
    old.write_text("ri_a,field_a,ri_b,field_b,minilm_name_sim\nDEIMS,a,ICOS,b,0.6\nDEIMS,a,ICOS,c,0.2\n")
    assert not sim_mod.regression_check(new, {("DEIMS", "ICOS"): old}, 0.0005)["ok"]


# ---- Table E --concept-map ----------------------------------------------------------------------------

def _table_d_file(tmp_path):
    cols = ["concept_id", "match_basis"] + [f"{ri}_field" for ri in td.RIS]
    rows = [["TD-001", "hand_checked", "geographic.country", "countryCode", "country_code"],
            ["TD-002", "proposed_by_similarity", "general.siteName", "title", ""],
            ["TD-003", "exact_name", "", "identifier", "identifier"],
            ["TD-004", "", "general.abstract", "", ""]]
    p = tmp_path / "d.csv"
    pd.DataFrame(rows, columns=cols).to_csv(p, index=False)
    return p


def test_concept_map_reads_only_hand_checked_rows(tmp_path):
    cmap, info = te.load_concept_map(_table_d_file(tmp_path))
    assert set(cmap.concept_group) == {"TD-001"}
    assert set(zip(cmap.ri, cmap.canonical_concept)) == {("DEIMS", "geographic.country"), ("ICOS", "countryCode"),
                                                         ("ACTRIS", "country_code")}
    assert info["hand_checked_rows"] == 1
    assert info["ignored_rows_by_basis"] == {"proposed_by_similarity": 1, "exact_name": 1, "(empty)": 1}


def test_concept_map_refuses_a_file_without_match_basis(tmp_path):
    p = tmp_path / "legacy.csv"
    pd.DataFrame([["ICOS", "x", "g"]], columns=["ri", "canonical_concept", "concept_group"]).to_csv(p, index=False)
    with pytest.raises(SystemExit):
        te.load_concept_map(p)


def test_table_e_notes_label_the_ri_as_elter_but_keep_the_key():
    assert te.ri_label("DEIMS") == "eLTER (via DEIMS-SDR)" and te.ri_label("ICOS") == "ICOS"
    cov = te.row_coverage(pd.DataFrame([{"canonical_concept": "x", "ri": "DEIMS", "status": "populated",
                                         "in_scope": True}]))
    assert list(cov.ri[:1]) == ["DEIMS"]                                # CSV key unchanged


def test_default_table_e_grouping_is_unchanged_without_a_map():
    a = pd.DataFrame([{"canonical_concept": "identifier", "ri": ri, "status": "populated"} for ri in ("ICOS", "ACTRIS")])
    c = te.concept_table(a)
    assert list(c.concept_group) == ["identifier"] and int(c.n_ris_populated.iloc[0]) == 2


def test_baseline_only_filters_non_baseline_hand_checked_pairs(tmp_path):
    p = tmp_path / "h.csv"
    rows = [
        "ICOS,identifier,ACTRIS,identifier,yes,baseline pair,ali,2026-12-08",
        "DEIMS,general.abstract,ACTRIS,description,yes,baseline pair,ali,2026-12-08",
        "DEIMS,general.abstract,ICOS,description,yes,touches non-baseline ICOS:description,ali,2026-12-08",
        "ICOS,description,ACTRIS,description,yes,touches non-baseline ICOS:description,ali,2026-12-08",
    ]
    p.write_text(",".join(HAND_COLS) + "\n" + "\n".join(rows) + "\n")
    res = td.build_all(baseline_only=True, hand_path=p, write=False)
    assert res["run"]["hand_checked_rows"] == 2
    hc = res["table"][res["table"].match_basis == "hand_checked"]
    assert len(hc) == 2


# ---- name_split text variant -----------------------------------------------------------------------------

@pytest.mark.parametrize("name,expected", [
    ("hasMeanAnnualTemp", "has mean annual temp"),
    ("hasMeanAnnualPrecip", "has mean annual precip"),
    ("hasMeanAnnualRadiation", "has mean annual radiation"),
    ("22-rdf-syntax-ns#type", "rdf syntax ns type"),
    ("rdf-schema#label", "rdf schema label"),
    ("dcat#contactPoint", "dcat contact point"),
    ("general.siteName", "general site name"),
    ("affiliation.networks[0].network.id.prefix", "affiliation networks network id prefix"),
    ("environmentalCharacteristics.airTemperature.monthlyAverage",
     "environmental characteristics air temperature monthly average"),
    ("environmentalCharacteristics.ecosystemType[0].uri", "environmental characteristics ecosystem type uri"),
    ("projectRelated.lter.lterSiteClassification", "project related lter lter site classification"),
    ("extra_metadata", "extra metadata"),
    ("identifier", "identifier"),
])
def test_split_field_name(name, expected):
    assert td.split_field_name(name) == expected


def test_acronym_runs_are_kept_together():
    assert td.split_field_name("WMORegionCode") == "wmo region code"


def test_every_committed_field_splits_to_words_and_the_scan_file_is_current():
    fields = td.load_fields(False)
    tab = td.name_split_table(fields)
    assert len(tab) == 140 and (tab.split_text != "").all()
    assert not tab.split_text.str.contains(r"[^a-z ]").any()          # lower-case letters and spaces only
    assert not tab.split_text.map(lambda t: any(w.isdigit() for w in t.split())).any()
    committed = pd.read_csv(td.NAME_SPLITS, keep_default_na=False)
    assert list(committed.field) == list(tab.field) and list(committed.split_text) == list(tab.split_text)
    # the three ICOS climate fields from the brief
    got = dict(zip(tab.field, tab.split_text))
    assert got["hasMeanAnnualTemp"] == "has mean annual temp" and got["hasMeanAnnualRadiation"] == "has mean annual radiation"


def _bow_embed(texts):
    """Test-only stand-in for MiniLM: bag of words over a fixed vocabulary. Never a result."""
    vocab = sorted({w for t in texts for w in t.split()} | {"x"})
    return np.array([[t.split().count(w) for w in vocab] for t in texts], dtype=float)


def test_split_variant_embeds_split_text_but_keys_pairs_by_field_name():
    f = _fields([("DEIMS", "general.siteName", True), ("ICOS", "site_name", True), ("ICOS", "hasEmail", False)])
    plain = sim_mod.cross_ri_similarity(f, _bow_embed)
    split = sim_mod.cross_ri_similarity(f, _bow_embed, text_fn=td.split_field_name)
    assert len(plain) == len(split) == 1                              # hasEmail left out in both
    assert split.field_a.iloc[0] == "general.siteName" and split.field_b.iloc[0] == "site_name"
    assert plain.minilm_name_sim.iloc[0] == 0.0                       # one unsplit token each, no overlap
    assert 0.0 < split.minilm_name_sim.iloc[0] < 1.0                  # shares the words "site name"


@pytest.fixture(scope="module")
def split_sim_file(tmp_path_factory):
    fields = td.load_fields(False)
    sim = sim_mod.cross_ri_similarity(fields, _bow_embed, text_fn=td.split_field_name)
    p = tmp_path_factory.mktemp("split") / "table_d_similarity_name_split.csv"
    sim.rename(columns={"minilm_name_sim": "minilm_name_split_sim"})[sim_mod.SPLIT_COLUMNS].to_csv(p, index=False)
    return p


def test_variant_keeps_every_hand_decision_and_labels_new_proposals(split_sim_file):
    default = td.build_all(write=False)
    res = td.build_all(write=False, variant="name_split", sim_file=split_sim_file)
    hand = pd.read_csv(td.HAND, keep_default_na=False)
    p = res["pairs"]
    assert "minilm_name_split_sim" in p.columns and "minilm_name_sim" not in p.columns
    keys = {(r.ri_a, r.field_a, r.ri_b, r.field_b): r for r in p.itertuples()}
    for h in hand.itertuples():                                       # decided pairs stay decided, with their text
        r = keys[(h.ri_a, h.field_a, h.ri_b, h.field_b)]
        assert (r.match_basis, r.decision, r.evidence, r.status_vs_name_run) == ("hand_checked", h.decision,
                                                                                h.evidence, "decided")
    proposed = p[p.match_basis != "hand_checked"]
    assert set(proposed.status_vs_name_run) <= {"new", "also_in_name_run"}
    # no proposal repeats a pair that was decided no
    no = {(h.ri_a, h.field_a, h.ri_b, h.field_b) for h in hand.itertuples() if h.decision == "no"}
    assert not any((r.ri_a, r.field_a, r.ri_b, r.field_b) in no for r in proposed.itertuples())
    # hand_checked groups are exactly the default run's
    cols = ["concept_label", "ris_present"]
    groups = lambda t: set(map(tuple, t[t.match_basis == "hand_checked"][cols].values))  # noqa: E731
    assert groups(res["table"]) == groups(default["table"]) and len(groups(default["table"])) == 4
    assert res["run"]["similarity_variant"] == "name_split" and "split_rule" in res["run"]["similarity"]
    contact = {"hasEmail", "dcat#contactPoint"}
    assert not (set(p.field_a) | set(p.field_b)) & contact


def test_variant_writes_only_suffixed_files_and_leaves_plain_name_outputs_alone(split_sim_file, tmp_path, monkeypatch):
    monkeypatch.setattr(td, "OUT", tmp_path)
    td.build_all(write=True, variant="name_split", sim_file=split_sim_file)
    names = sorted(p.name for p in tmp_path.iterdir())
    assert names == ["table_d_concepts_name_split.csv", "table_d_note_name_split.md",
                     "table_d_review_pairs_name_split.csv", "table_d_run_name_split.json"]


def test_variant_needs_its_similarity_file_and_not_baseline_only(tmp_path):
    with pytest.raises(SystemExit):
        td.build_all(write=False, variant="name_split", sim_file=tmp_path / "missing.csv")
    with pytest.raises(ValueError, match="baseline-only"):
        td.build_all(baseline_only=True, write=False, variant="name_split")


# ---- name_split review sheet (new pairs only) -------------------------------------------------------------

sheet = _load("build_table_d_review_sheet")

def _split_sheet():
    pairs = pd.read_csv(sheet.PAIRS_SPLIT, keep_default_na=False, dtype=str)
    pairs["review_order"] = pairs.review_order.astype(int)
    concepts = pd.read_csv(sheet.CONCEPTS_SPLIT, keep_default_na=False)
    plain = pd.read_csv(sheet.SIM_PLAIN, keep_default_na=False)
    hand = pd.read_csv(td.HAND, keep_default_na=False, dtype=str)
    return sheet.build_split_sheet(pairs, concepts, plain, hand), pairs, hand


def test_split_sheet_has_only_new_pairs_and_never_prefills_a_decision():
    df, pairs, hand = _split_sheet()
    assert len(df) == int((pairs.status_vs_name_run == "new").sum())
    assert list(df.columns[:8]) == td.HAND_COLUMNS
    assert (df[["decision", "evidence", "checked_by", "checked_at", "note"]] == "").all().all()
    assert list(df.pair_id) == [f"S{i:02d}" for i in range(1, len(df) + 1)]
    decided = {(r.ri_a, r.field_a, r.ri_b, r.field_b) for r in hand.itertuples()}
    assert not any((r.ri_a, r.field_a, r.ri_b, r.field_b) in decided for r in df.itertuples())
    assert set(df.also_in_plain_name_run) == {"no"} and (df.minilm_name_plain_sim != "").all()
    assert not re.search(r"[A-Za-z0-9._-]+@[A-Za-z0-9.-]+\.[a-z]+", df.to_csv(index=False))
    assert not df.field_a.str.contains(td.CONTACT_RE).any() and not df.field_b.str.contains(td.CONTACT_RE).any()


def test_split_sheet_cautions_name_the_shape_differences():
    df, _, _ = _split_sheet()
    c = {(r.field_a, r.field_b): r.caution for r in df.itertuples()}
    assert "withheld by rule" in c[("general.relatedIdentifiers", "identifier")]
    assert "statistic" in c[("geographic.elevation.max", "hasElevation")]
    assert "coordinate pair against a single axis" in c[("geographic.coordinates", "hasLongitude")]
    assert "empty in every record" in c[("hasOperationalPeriod", "operational_since")]
    hn = c[("hasName", "name")]
    assert "already in hand_checked row" in hn and "two fields of one RI" in hn and "title" in hn
    assert c[("environmentalCharacteristics.airTemperature.yearlyAverage", "hasMeanAnnualTemp")] == ""


def test_yes_requirements_lists_the_missing_pairs_and_the_collisions():
    hand = pd.DataFrame([("ICOS", "identifier", "ACTRIS", "identifier", "yes", "e", "ali", "2026-12-08"),
                         ("ICOS", "title", "ACTRIS", "name", "yes", "e", "ali", "2026-12-08")], columns=HAND_COLS)
    req = sheet.yes_requirements(("DEIMS", "x"), ("ICOS", "identifier"), hand)
    assert req["needed"] == ["DEIMS:x ~ ACTRIS:identifier"] and not req["clash"]
    clash = sheet.yes_requirements(("ICOS", "hasName"), ("ACTRIS", "name"), hand)
    assert clash["clash"] == {"ICOS": ["hasName", "title"]}
    free = sheet.yes_requirements(("DEIMS", "a"), ("ICOS", "b"), hand)
    assert free == {"needed": [], "clash": {}}
