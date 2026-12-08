"""Table D: cross-RI field comparison for ACTRIS, ICOS and DEIMS/eLTER, built from committed files only.

One row per concept. A concept row holds at most one field per RI, with that RI's field name, path(s),
status and record fill rate. The field inventory is the 117-row Table A skeleton (``baseline_117`` true)
plus every further populated path of the widened ICOS fetch (``baseline_117`` false); a field that was
not in Table A is never silently merged into the baseline.

``match_basis`` says how the fields of a multi-RI row were put together:

* ``exact_name``              the RIs use the same field name (string equality); says nothing about meaning.
* ``proposed_by_similarity``  MiniLM similarity of field names proposed it (unreviewed). A pair is proposed
                              only when each field is the other's best match in its RI (mutual best), and a
                              group of three only when all three pairs are such proposals.
* ``hand_checked``            a person confirmed the pair(s) in ``data/mappings/table_d_hand_checked.csv``.

Only ``hand_checked`` counts as cross-RI agreement. Nothing starts as hand_checked, and a row that mixes a
hand-checked pair with a weaker link is never labelled hand_checked. A field that no other RI matches is a
single-RI row and has an empty ``match_basis`` (there is no cross-RI claim to qualify).

Inputs (all committed)::

    outputs/site_terms_fields.csv            Table A, 117 fields
    outputs/widened_fetch_paths.csv          widened ICOS/ACTRIS paths and record counts
    outputs/widened_fetch_table_a_rows.csv   widened counts per Table A row
    outputs/table_e_fill_rates.csv           DEIMS fill rates (20 Finnish sites)
    outputs/table_d_similarity.csv           optional: MiniLM name similarity of every cross-RI pair, written
                                             by ``scripts/table_d_similarity.py`` (needs huggingface.co, run it
                                             locally). Without it the three committed
                                             ``outputs/field_similarity_*.csv`` tables are used; they cover
                                             the 117 baseline fields only.
    data/mappings/table_d_hand_checked.csv   hand decisions (header only until a person fills it)

Outputs: ``outputs/table_d_concepts.csv`` (the table), ``outputs/table_d_review_pairs.csv`` (one row per
pair to check, in review order, with blank decision columns), ``outputs/table_d_run.json`` and
``outputs/table_d_note.md``. ``--baseline-only`` rebuilds everything from the 117 fields alone (files get the
suffix ``_baseline117``), which is the other reading of the open 117-versus-widened question.

Only field names, paths, statuses and counts are written: no field value, no definition text, no contact
data. Fields whose path is a contact field are listed as ``excluded_by_rule`` and never enter similarity.

    python scripts/build_table_d.py [--baseline-only]
    python scripts/build_table_d.py --name-splits                          # writes the split-name scan file
    python scripts/build_table_d.py --similarity-variant name_split        # needs outputs/table_d_similarity_name_split.csv

``--similarity-variant name_split`` is a second, clearly separate text variant: the field name is split into
words (``hasMeanAnnualTemp`` -> ``has mean annual temp``) before MiniLM embeds it, see ``split_field_name``.
It reads ``outputs/table_d_similarity_name_split.csv`` (written locally by
``scripts/table_d_similarity.py --variant name_split``), writes only files with the suffix ``_name_split``,
never touches the outputs of the plain-name run, and leaves every decision in the hand-checked file as it is:
a decided pair stays decided and the pairs file marks each other proposal ``new`` or ``also_in_name_run``.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
from itertools import combinations
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from scripts import widened_field_coverage as cov  # noqa: E402

OUT = ROOT / "outputs"
TABLE_A = OUT / "site_terms_fields.csv"
WIDENED_PATHS = OUT / "widened_fetch_paths.csv"
WIDENED_ROWS = OUT / "widened_fetch_table_a_rows.csv"
TABLE_E_FILL = OUT / "table_e_fill_rates.csv"
SIM_FULL = OUT / "table_d_similarity.csv"
SIM_NAME_SPLIT = OUT / "table_d_similarity_name_split.csv"
NAME_SPLITS = OUT / "table_d_field_name_splits.csv"
PAIRS_NAME_RUN = OUT / "table_d_review_pairs.csv"   # the plain-name run, kept unchanged by the variants
VARIANTS = ("name", "name_split")
SIM_COMMITTED = {("DEIMS", "ICOS"): OUT / "field_similarity_deims_icos.csv",
                 ("DEIMS", "ACTRIS"): OUT / "field_similarity_deims_actris.csv",
                 ("ICOS", "ACTRIS"): OUT / "field_similarity_icos_actris.csv"}
HAND = ROOT / "data" / "mappings" / "table_d_hand_checked.csv"
HAND_COLUMNS = ["ri_a", "field_a", "ri_b", "field_b", "decision", "evidence", "checked_by", "checked_at"]

RIS = ("DEIMS", "ICOS", "ACTRIS")
RI_RANK = {ri: i for i, ri in enumerate(RIS)}
# human-facing name; the internal key (CSV values, column names) stays DEIMS. eLTER is the research
# infrastructure, DEIMS-SDR the multi-network registry that serves its site records.
RI_LABEL = {"DEIMS": "eLTER (via DEIMS-SDR)"}


def ri_label(ri: str) -> str:
    return RI_LABEL.get(ri, ri)

BASES = ("exact_name", "proposed_by_similarity", "hand_checked")
BASIS_RANK = {"hand_checked": 3, "exact_name": 2, "proposed_by_similarity": 1}
FETCH_DATE = "2026-12-07"

# Review batches. Batch 2 = meteorology and soil. Batch 1 = core site metadata and, by decision of 8 Dec 2026,
# everything else (so every multi-RI row is reviewed in batch 1 or 2); such fields carry the reason
# ``other_folded_into_batch_1``. First matching rule wins; the rule is written to the row (``batch_reason``)
# so the assignment can be audited. Rules look at the field name only.
MET_SOIL_RULES = [("meteorology_soil", r"airtemperature|precipitation|meanannual|soil|radiation|humidity|wind")]
CORE_RULES = [
    ("elevation", r"elevation|altitude|_alt\b|ebas_station_alt"),
    ("dates", r"year(established|closed)|labelingdate|operationalperiod|operational_since|discontinued"
              r"|^active$"),
    ("identifiers", r"identifier|sitecode|stationid|atcid|etcid|otcid|wigosid|gawid|id\.prefix|id\.suffix"
                    r"|^uri$|_uri$|^general\.status\.uri$|ebas_station_code"),
    ("names", r"sitename|shortname|^name$|hasname|^title$|ebas_station_name"),
    ("location", r"coordinates|^haslatitude$|^haslongitude$|latitude|longitude|geographic\.|countrycode|"
                 r"country_code|^location|^spatial$|spatialcoverage|timezone|wmo_region|extra_metadata|ebas_station_(lat|lon)"),
    ("site_characteristics", r"sitetype|facility_type|stationclass|rdf-syntax-ns#type|general\.status|ecosystem|"
                             r"landuse|biome|climatezone|habitat|landform|geology|vegetation|hydrology|"
                             r"biogeographical|protectionlevel|identifier_type|"
                             r"actris_national_facility|lterSiteClassification"),
]
CONTACT_RE = re.compile(r"contact|hasemail|email", re.I)
BATCH_RANK = {"1": 0, "2": 1}
FOLDED_REASON = "other_folded_into_batch_1"


def classify_field(name: str) -> tuple[str, str, str]:
    """``(topic_class, review_batch, reason)`` for one field name."""
    low = name.lower()
    for reason, pat in MET_SOIL_RULES:
        if re.search(pat, low):
            return "meteorology_soil", "2", reason
    for reason, pat in CORE_RULES:
        if re.search(pat.lower(), low):
            return "core_site_metadata", "1", reason
    return "other", "1", FOLDED_REASON


def batch_of_classes(classes) -> tuple[str, str]:
    """A pair or row goes to batch 2 if any field is meteorology/soil, else batch 1 if any is core."""
    classes = set(classes)
    if "meteorology_soil" in classes:
        return "2", "meteorology_soil"
    if "core_site_metadata" in classes:
        return "1", "core_site_metadata"
    return "1", FOLDED_REASON


# ---------------------------------------------------------------------------------------------------
# name splitting (the ``name_split`` text variant)

_CAMEL_LOWER_UPPER = re.compile(r"(?<=[a-z0-9])(?=[A-Z])")
_CAMEL_ACRONYM = re.compile(r"(?<=[A-Z])(?=[A-Z][a-z])")
SPLIT_RULE = ("array markers such as [0] are dropped; a break is put at lower-to-upper case changes "
              "(siteName -> site Name) and after an upper-case run (WMORegion -> WMO Region); every run of "
              "characters other than letters and digits (. _ - # / [ ]) separates words; words that are only "
              "digits are dropped (the 22 of 22-rdf-syntax-ns); everything is lower-cased; no abbreviation is "
              "expanded and no word is added or removed otherwise")


def split_field_name(name: str) -> str:
    """The ``name_split`` text of a field name, e.g. ``hasMeanAnnualTemp`` -> ``has mean annual temp``."""
    s = re.sub(r"\[\d*\]", " ", name)
    s = _CAMEL_ACRONYM.sub(" ", _CAMEL_LOWER_UPPER.sub(" ", s))
    words = [w.lower() for w in re.split(r"[^A-Za-z0-9]+", s) if w and not w.isdigit()]
    return " ".join(words)


def name_split_table(fields: pd.DataFrame) -> pd.DataFrame:
    """One row per field: the split text and how many fields share it (for scanning by eye)."""
    out = fields[["ri", "field", "baseline_117", "similarity_eligible"]].copy()
    out["split_text"] = out.field.map(split_field_name)
    out["n_fields_with_same_split_text"] = out.split_text.map(out.split_text.value_counts())
    return out.reset_index(drop=True)


# ---------------------------------------------------------------------------------------------------
# field inventory

def _icos_concept(path: str) -> str:
    """Table A's naming for an ICOS predicate: the last segment of the URI (``dcat#theme``)."""
    return path.rstrip("/").rsplit("/", 1)[-1]


def build_fields(table_a: pd.DataFrame, widened_paths: pd.DataFrame, widened_rows: pd.DataFrame,
                 deims_fill: pd.DataFrame, baseline_only: bool = False) -> pd.DataFrame:
    """One row per (RI, field): baseline Table A rows plus the widened ICOS paths outside Table A."""
    wide = widened_rows.set_index(["ri", "canonical_concept"])
    fill_e = deims_fill.set_index(["ri", "canonical_concept"])
    rows = []
    claimed: set[tuple[str, str]] = set()
    for r in table_a.itertuples():
        paths = widened_paths[widened_paths.ri == r.ri]
        if r.ri == "ICOS":
            hit = paths[paths.path.map(lambda p: cov.match_icos(r.canonical_concept, p))]
        elif r.ri == "ACTRIS":
            hit = paths[paths.path.map(lambda p: cov.match_actris(r.canonical_concept, p))]
        else:
            hit = paths.iloc[0:0]
        claimed.update((r.ri, p) for p in hit.path)
        listed = [p for p, n in zip(hit.path, hit.n_with_value) if int(n) > 0]
        field_paths = listed if listed else [x for x in str(r.ri_field_path).split("|") if x]
        n_with = n_total = None
        if r.status != "excluded_by_rule":
            if r.ri == "DEIMS":
                if (r.ri, r.canonical_concept) in fill_e.index:
                    f = fill_e.loc[(r.ri, r.canonical_concept)]
                    n_with, n_total = int(f.n_records_with_value), int(f.n_records_total)
            else:
                w = wide.loc[(r.ri, r.canonical_concept)]
                n_with, n_total = int(w.n_records_with_value), int(w.n_records_total)
        # a row with no populated widened path (declared-but-empty ACTRIS fields) shows its Table A path, counts 0 paths
        rows.append(_field_row(r.ri, r.canonical_concept, field_paths, r.status, n_with, n_total, True,
                               n_paths=len(listed) if r.ri != "DEIMS" else len(field_paths)))
    if not baseline_only:
        for p in widened_paths[widened_paths.ri == "ICOS"].itertuples():
            if ("ICOS", p.path) in claimed or int(p.n_with_value) == 0:
                continue
            concept = _icos_concept(p.path)
            contact = bool(CONTACT_RE.search(concept))
            rows.append(_field_row("ICOS", concept, [p.path], "excluded_by_rule" if contact else "populated",
                                   None if contact else int(p.n_with_value),
                                   None if contact else int(p.n_records_total), False))
    df = pd.DataFrame(rows)
    dup = df[df.duplicated(["ri", "field"], keep=False)]
    if len(dup):
        raise ValueError(f"duplicate (ri, field) in the inventory: {dup[['ri', 'field']].values.tolist()}")
    cls = [classify_field(f) for f in df.field]
    df["topic_class"], df["field_batch"], df["batch_reason"] = zip(*cls) if cls else ([], [], [])
    df["similarity_eligible"] = ~df.field.map(lambda f: bool(CONTACT_RE.search(f)))
    df["ri_rank"] = df.ri.map(RI_RANK)
    return df.sort_values(["ri_rank", "field"], kind="stable").reset_index(drop=True)


def _field_row(ri, field, paths, status, n_with, n_total, baseline, n_paths=None):
    n_paths = len(paths) if n_paths is None else n_paths
    return {"ri": ri, "field": field, "field_paths": "|".join(paths), "n_paths": n_paths, "status": status,
            "n_with_value": n_with, "n_records_total": n_total,
            "fill_rate": round(n_with / n_total, 4) if n_with is not None and n_total else None,
            "baseline_117": baseline}


# ---------------------------------------------------------------------------------------------------
# similarity and proposals

def load_similarity(fields: pd.DataFrame, use_full: bool = True, variant: str = "name",
                    sim_file: Path | None = None) -> tuple[pd.DataFrame, str]:
    """Long table ``ri_a, field_a, ri_b, field_b, minilm_name_sim`` in RI order, plus its source label.

    For ``variant="name_split"`` the file holds ``minilm_name_split_sim``; it is loaded under the internal name
    ``minilm_name_sim`` so the proposal logic is shared, and the pairs file renames it back when written.
    """
    if variant == "name_split":
        path = sim_file or SIM_NAME_SPLIT
        if not path.exists():
            sys.exit(f"missing {path.name}: run `python scripts/table_d_similarity.py --variant name_split` "
                     "locally (needs huggingface.co) first")
        sim = pd.read_csv(path, keep_default_na=False).rename(columns={"minilm_name_split_sim": "minilm_name_sim"})
        source = rel_path(path)
    elif use_full and SIM_FULL.exists():
        sim, source = pd.read_csv(SIM_FULL, keep_default_na=False), "outputs/table_d_similarity.csv"
    else:
        parts = []
        for pair, path in SIM_COMMITTED.items():
            if path.exists():
                parts.append(pd.read_csv(path, keep_default_na=False)[["ri_a", "field_a", "ri_b", "field_b",
                                                                        "minilm_name_sim"]])
        sim = pd.concat(parts, ignore_index=True) if parts else pd.DataFrame(
            columns=["ri_a", "field_a", "ri_b", "field_b", "minilm_name_sim"])
        source = "outputs/field_similarity_*.csv (committed, 117 baseline fields only)"
    known = set(zip(fields.ri, fields.field))
    sim = sim[[(a, fa) in known and (b, fb) in known
               for a, fa, b, fb in zip(sim.ri_a, sim.field_a, sim.ri_b, sim.field_b)]].copy()
    sim["minilm_name_sim"] = sim.minilm_name_sim.astype(float)
    return sim.reset_index(drop=True), source


def mutual_best_pairs(sim: pd.DataFrame, eligible: set[tuple[str, str]]) -> list[dict]:
    """Pairs ``(a, b)`` where b is a's best match in b's RI and a is b's best match in a's RI."""
    out = []
    sim = sim[[(a, fa) in eligible and (b, fb) in eligible
               for a, fa, b, fb in zip(sim.ri_a, sim.field_a, sim.ri_b, sim.field_b)]]
    for (ri_a, ri_b), part in sim.groupby(["ri_a", "ri_b"], sort=True):
        best_for_a = _rank_table(part, "field_a", "field_b")
        best_for_b = _rank_table(part, "field_b", "field_a")
        for r in part.itertuples():
            ra, rb = best_for_a[(r.field_a, r.field_b)], best_for_b[(r.field_b, r.field_a)]
            if ra == 1 and rb == 1:
                out.append({"ri_a": ri_a, "field_a": r.field_a, "ri_b": ri_b, "field_b": r.field_b,
                            "minilm_name_sim": float(r.minilm_name_sim), "rank_a_to_b": ra, "rank_b_to_a": rb})
    return out


def _rank_table(part: pd.DataFrame, own: str, other: str) -> dict[tuple[str, str], int]:
    ranks = {}
    for f, g in part.groupby(own, sort=True):
        ordered = g.sort_values(["minilm_name_sim", other], ascending=[False, True], kind="stable")
        for i, o in enumerate(ordered[other], start=1):
            ranks[(f, o)] = i
    return ranks


def rank_of(sim: pd.DataFrame, ri_a: str, field_a: str, ri_b: str, field_b: str) -> tuple[int | None, int | None]:
    part = sim[(sim.ri_a == ri_a) & (sim.ri_b == ri_b)]
    if part.empty:
        return None, None
    ra = _rank_table(part[part.field_a == field_a], "field_a", "field_b").get((field_a, field_b))
    rb = _rank_table(part[part.field_b == field_b], "field_b", "field_a").get((field_b, field_a))
    return ra, rb


# ---------------------------------------------------------------------------------------------------
# hand decisions

def load_hand_checked(path: Path, fields: pd.DataFrame, all_fields: pd.DataFrame | None = None) -> pd.DataFrame:
    """Validated hand decisions. A row counts only when decision is yes/no and checked_by/checked_at are set."""
    if not path.exists():
        return pd.DataFrame(columns=HAND_COLUMNS)
    df = pd.read_csv(path, keep_default_na=False, dtype=str)
    missing = [c for c in HAND_COLUMNS if c not in df.columns]
    if missing:
        raise ValueError(f"{path.name}: missing columns {missing}")
    df = df[HAND_COLUMNS]
    df = df[(df != "").any(axis=1)]
    ref = all_fields if all_fields is not None else fields
    known = set(zip(ref.ri, ref.field))
    for r in df.itertuples():
        if r.decision not in ("yes", "no"):
            raise ValueError(f"{path.name}: decision must be yes or no, got {r.decision!r}")
        if not r.checked_by or not r.checked_at:
            raise ValueError(f"{path.name}: checked_by and checked_at are required "
                             f"({r.ri_a}:{r.field_a} / {r.ri_b}:{r.field_b})")
        for ri, f in ((r.ri_a, r.field_a), (r.ri_b, r.field_b)):
            if (ri, f) not in known:
                raise ValueError(f"{path.name}: unknown field {ri}:{f}")
        if r.ri_a == r.ri_b:
            raise ValueError(f"{path.name}: a pair must join two different RIs ({r.ri_a}:{r.field_a})")
    active = set(zip(fields.ri, fields.field))
    keep = [((r.ri_a, r.field_a) in active) and ((r.ri_b, r.field_b) in active) for r in df.itertuples()]
    return df[keep].reset_index(drop=True)


def rel_path(p: Path) -> str:
    return str(p.relative_to(ROOT)) if p.is_relative_to(ROOT) else p.name


def _key(ri: str, field: str) -> tuple[str, str]:
    return (ri, field)


def _pair_key(a: tuple[str, str], b: tuple[str, str]) -> frozenset:
    return frozenset((a, b))


# ---------------------------------------------------------------------------------------------------
# grouping

def build_groups(fields: pd.DataFrame, proposals: list[dict], hand: pd.DataFrame) -> dict:
    """Group fields into concept rows. Returns ``{"groups": [...], "exact_pairs": [...]}``.

    Phase 1 hand-checked ``yes`` pairs (a group must be complete: every pair of its fields decided yes);
    phase 2 exact field-name matches; phase 3 proposed pairs by falling similarity, merging two groups
    only if the RIs are disjoint and every cross-RI pair between them is a proposed or exact pair.
    A hand-checked group is never extended and a hand-checked ``no`` pair never ends up in one row.
    """
    keys = [_key(r, f) for r, f in zip(fields.ri, fields.field)]
    group_of: dict[tuple[str, str], int] = {k: i for i, k in enumerate(keys)}
    members: dict[int, list[tuple[str, str]]] = {i: [k] for i, k in enumerate(keys)}
    basis: dict[int, str] = {}
    frozen: set[int] = set()
    hand_no = {_pair_key(_key(r.ri_a, r.field_a), _key(r.ri_b, r.field_b)) for r in hand.itertuples()
               if r.decision == "no"}
    hand_yes = [(_key(r.ri_a, r.field_a), _key(r.ri_b, r.field_b)) for r in hand.itertuples()
                if r.decision == "yes"]

    def merge(g1: int, g2: int, new_basis: str) -> int:
        for k in members[g2]:
            group_of[k] = g1
        members[g1] += members.pop(g2)
        basis.pop(g2, None)
        basis[g1] = new_basis
        return g1

    # phase 1: hand yes
    yes_edges = {_pair_key(a, b) for a, b in hand_yes}
    for pk in yes_edges & hand_no:
        raise ValueError(f"hand-checked file says both yes and no for {sorted(pk)}")
    for a, b in sorted(hand_yes):
        ga, gb = group_of[a], group_of[b]
        if ga != gb:
            merge(ga, gb, "hand_checked")
        basis[group_of[a]] = "hand_checked"
    for g in {group_of[k] for pair in hand_yes for k in pair}:
        ris = [k[0] for k in members[g]]
        if len(set(ris)) != len(ris):
            raise ValueError(f"hand-checked group has two fields of one RI: {sorted(members[g])}")
        for x, y in combinations(members[g], 2):
            if _pair_key(x, y) not in yes_edges:
                raise ValueError("hand-checked group is not complete: add a yes row for "
                                 f"{sorted((x, y))} or a no row to split it")
        frozen.add(g)

    # phase 2: exact names
    by_name: dict[str, list[tuple[str, str]]] = {}
    for k in keys:
        by_name.setdefault(k[1], []).append(k)
    exact_pairs = []
    for name, ks in sorted(by_name.items()):
        ks = [k for k in ks if group_of[k] not in frozen]
        if len({k[0] for k in ks}) < 2:
            continue
        for a, b in combinations(sorted(ks, key=lambda k: RI_RANK[k[0]]), 2):
            if a[0] != b[0] and _pair_key(a, b) not in hand_no:
                exact_pairs.append((a, b))
    edge_set = {_pair_key(a, b) for a, b in exact_pairs}
    for a, b in exact_pairs:
        ga, gb = group_of[a], group_of[b]
        if ga != gb and not ({k[0] for k in members[ga]} & {k[0] for k in members[gb]}):
            merge(ga, gb, "exact_name")

    # phase 3: proposals
    for p in proposals:
        edge_set.add(_pair_key(_key(p["ri_a"], p["field_a"]), _key(p["ri_b"], p["field_b"])))
    edge_set -= hand_no
    exact_groups = {g for g, b in basis.items() if b == "exact_name"}  # a proposal never extends an exact-name row
    for p in sorted(proposals, key=lambda p: (-p["minilm_name_sim"], RI_RANK[p["ri_a"]], p["field_a"], p["field_b"])):
        a, b = _key(p["ri_a"], p["field_a"]), _key(p["ri_b"], p["field_b"])
        ga, gb = group_of[a], group_of[b]
        if ga == gb or ga in frozen or gb in frozen or ga in exact_groups or gb in exact_groups \
                or _pair_key(a, b) in hand_no:
            continue
        if {k[0] for k in members[ga]} & {k[0] for k in members[gb]}:
            continue
        if all(_pair_key(x, y) in edge_set for x in members[ga] for y in members[gb]):
            merge(ga, gb, "proposed_by_similarity")
    groups = [{"members": sorted(ms, key=lambda k: RI_RANK[k[0]]), "basis": basis.get(g, "") if len(ms) > 1 else ""}
              for g, ms in members.items()]
    return {"groups": groups, "exact_pairs": exact_pairs}


# ---------------------------------------------------------------------------------------------------
# tables

def review_pairs(fields: pd.DataFrame, sim: pd.DataFrame, proposals: list[dict], exact_pairs: list,
                 hand: pd.DataFrame, group_ids: dict[tuple[str, str], str]) -> pd.DataFrame:
    f = fields.set_index(["ri", "field"])
    sim_lookup = {(a, fa, b, fb): s for a, fa, b, fb, s in
                  zip(sim.ri_a, sim.field_a, sim.ri_b, sim.field_b, sim.minilm_name_sim)}
    rows: dict[frozenset, dict] = {}
    for p in proposals:
        a, b = _key(p["ri_a"], p["field_a"]), _key(p["ri_b"], p["field_b"])
        rows[_pair_key(a, b)] = {"a": a, "b": b, "basis": "proposed_by_similarity",
                                 "sim": p["minilm_name_sim"], "ra": p["rank_a_to_b"], "rb": p["rank_b_to_a"]}
    for a, b in exact_pairs:
        a, b = sorted((a, b), key=lambda k: RI_RANK[k[0]])
        s = sim_lookup.get((a[0], a[1], b[0], b[1]))
        ra, rb = rank_of(sim, a[0], a[1], b[0], b[1]) if s is not None else (None, None)
        rows[_pair_key(a, b)] = {"a": a, "b": b, "basis": "exact_name", "sim": s, "ra": ra, "rb": rb}
    for r in hand.itertuples():
        a, b = _key(r.ri_a, r.field_a), _key(r.ri_b, r.field_b)
        if RI_RANK[a[0]] > RI_RANK[b[0]]:
            a, b = b, a
        s = sim_lookup.get((a[0], a[1], b[0], b[1]))
        ra, rb = rank_of(sim, a[0], a[1], b[0], b[1]) if s is not None else (None, None)
        rows[_pair_key(a, b)] = {"a": a, "b": b, "basis": "hand_checked", "sim": s, "ra": ra, "rb": rb,
                                 "decision": r.decision, "evidence": r.evidence, "by": r.checked_by,
                                 "at": r.checked_at}
    out = []
    for v in rows.values():
        a, b = v["a"], v["b"]
        batch, reason = batch_of_classes([f.loc[a].topic_class, f.loc[b].topic_class])
        in_row = group_ids.get(a) if group_ids.get(a) == group_ids.get(b) else ""
        out.append({"ri_a": a[0], "field_a": a[1], "ri_b": b[0], "field_b": b[1],
                    "match_basis": v["basis"], "minilm_name_sim": v["sim"], "rank_a_to_b": v["ra"],
                    "rank_b_to_a": v["rb"], "review_batch": batch, "batch_reason": reason,
                    "baseline_117": bool(f.loc[a].baseline_117 and f.loc[b].baseline_117),
                    "in_concept_row": in_row or "",
                    "decision": v.get("decision", ""), "evidence": v.get("evidence", ""),
                    "checked_by": v.get("by", ""), "checked_at": v.get("at", "")})
    df = pd.DataFrame(out, columns=PAIR_COLUMNS[1:])
    if df.empty:
        df.insert(0, "review_order", pd.Series(dtype="int64"))
        return df
    df["_b"] = df.review_batch.map(BATCH_RANK)
    df["_x"] = df.match_basis.map(lambda x: 0 if x == "exact_name" else 1)
    df["_s"] = -df.minilm_name_sim.fillna(-9).astype(float)
    df = df.sort_values(["_b", "_x", "_s", "ri_a", "field_a", "ri_b", "field_b"], kind="stable").drop(
        columns=["_b", "_x", "_s"]).reset_index(drop=True)
    df.insert(0, "review_order", range(1, len(df) + 1))
    return df


PAIR_COLUMNS = ["review_order", "ri_a", "field_a", "ri_b", "field_b", "match_basis", "minilm_name_sim",
                "rank_a_to_b", "rank_b_to_a", "review_batch", "batch_reason", "baseline_117",
                "in_concept_row", "decision", "evidence", "checked_by", "checked_at"]


def concept_table(fields: pd.DataFrame, groups: list[dict], pairs: pd.DataFrame, pending: set) -> pd.DataFrame:
    f = fields.set_index(["ri", "field"])
    pair_by_key = {}
    for r in pairs.itertuples():
        pair_by_key[_pair_key(_key(r.ri_a, r.field_a), _key(r.ri_b, r.field_b))] = r
    rows = []
    for g in groups:
        ms = g["members"]
        row = {"concept_label": " ~ ".join(m[1] for m in ms), "n_ris": len(ms),
               "ris_present": "|".join(m[0] for m in ms), "match_basis": g["basis"]}
        scores = []
        for x, y in combinations(ms, 2):
            r = pair_by_key.get(_pair_key(x, y))
            if r is not None and r.minilm_name_sim == r.minilm_name_sim and r.minilm_name_sim is not None:
                scores.append(f"{x[0]}~{y[0]}={float(r.minilm_name_sim):.4f}")
        row["pair_scores"] = "; ".join(scores)
        classes = [f.loc[m].topic_class for m in ms]
        row["topic_class"] = ("meteorology_soil" if "meteorology_soil" in classes else
                              "core_site_metadata" if "core_site_metadata" in classes else "other")
        row["baseline_117"] = bool(all(f.loc[m].baseline_117 for m in ms))
        row["similarity_pending"] = bool(any(m in pending for m in ms))
        batch = ""
        if len(ms) > 1 and g["basis"] != "hand_checked":
            batch, _ = batch_of_classes(classes)
        row["review_batch"] = batch
        for ri in RIS:
            m = next((m for m in ms if m[0] == ri), None)
            if m is None:
                row.update({f"{ri}_field": "", f"{ri}_field_path": "", f"{ri}_n_paths": "", f"{ri}_status": "",
                            f"{ri}_n_with_value": "", f"{ri}_n_records": "", f"{ri}_fill_rate": "",
                            f"{ri}_baseline_117": ""})
                continue
            x = f.loc[m]
            row.update({f"{ri}_field": m[1], f"{ri}_field_path": x.field_paths, f"{ri}_n_paths": int(x.n_paths),
                        f"{ri}_status": x.status,
                        f"{ri}_n_with_value": "" if pd.isna(x.n_with_value) else int(x.n_with_value),
                        f"{ri}_n_records": "" if pd.isna(x.n_records_total) else int(x.n_records_total),
                        f"{ri}_fill_rate": "" if pd.isna(x.fill_rate) else float(x.fill_rate),
                        f"{ri}_baseline_117": bool(x.baseline_117)})
        row["_max_sim"] = max([float(s.split("=")[1]) for s in scores], default=-9.0)
        rows.append(row)
    df = pd.DataFrame(rows)
    multi = df.n_ris > 1
    df["_review"] = multi & (df.match_basis != "hand_checked")
    df["_b"] = df.review_batch.map(lambda b: BATCH_RANK.get(b, 9))
    df["_x"] = df.match_basis.map(lambda b: 0 if b == "exact_name" else 1)
    df["_grp"] = df.n_ris.map(lambda n: 0 if n > 1 else 1)
    df = df.sort_values(["_grp", "_b", "_x", "_max_sim", "concept_label"],
                        ascending=[True, True, True, False, True], kind="stable").reset_index(drop=True)
    df.insert(0, "concept_id", [f"TD-{i:03d}" for i in range(1, len(df) + 1)])
    order, n = [], 0
    for flag in df["_review"]:
        n += int(bool(flag))
        order.append(n if flag else "")
    df.insert(df.columns.get_loc("review_batch") + 1, "review_order", order)
    return df.drop(columns=[c for c in df.columns if c.startswith("_")])


# ---------------------------------------------------------------------------------------------------
# note and run record

def _sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def build_note(table: pd.DataFrame, fields: pd.DataFrame, run: dict, suffix: str) -> str:
    c = run["counts"]
    title_note = {"_baseline117": " (117 baseline fields only)",
                  "_name_split": " (name-split similarity variant)"}.get(suffix, "")
    L = [f"# Table D: cross-RI field comparison{title_note} "
         f"(widened fetch dated {FETCH_DATE})\n",
         "Generated by `scripts/build_table_d.py`; every number below is read from the files named in "
         f"`outputs/table_d_run{suffix}.json`. Field names, paths, statuses and counts only: no field value, "
         "no definition text, no contact data.\n",
         "## Field and path counts\n",
         "| RI | concept rows | in the 117 baseline | outside it | raw paths listed | of which with a value / withheld by rule |",
         "|---|---|---|---|---|---|"]
    for ri in RIS:
        x = c["per_ri"][ri]
        L.append(f"| {ri_label(ri)} | {x['rows']} | {x['baseline_117']} | {x['outside_baseline']} | {x['paths_listed']} | "
                 f"{x['paths_with_value_or_withheld']} |")
    L.append(f"| **total** | **{c['rows_total']}** | {c['baseline_total']} | {c['outside_baseline_total']} | "
             f"**{c['paths_listed_total']}** | **{c['paths_with_value_or_withheld_total']}** |")
    L.append("")
    L.append(f"{c['rows_total']} field rows and {c['paths_listed_total']} raw paths "
             f"({c['paths_with_value_or_withheld_total']} with a value or withheld by rule). eLTER (via DEIMS-SDR) paths are the Table A paths "
             "(the DEIMS-SDR detail cache was not re-fetched); ICOS paths are the widened-fetch predicates; ACTRIS paths are "
             "the widened-fetch dotted paths, which Table A groups under `extra_metadata` and `location`. "
             "`outputs/site_terms_field_allowlist.csv` (an earlier path inventory, 180 rows) is not a basis for these counts. "
             "A total of 252 paths is not reproduced from the committed files.\n")
    L.append("## Concept rows by match basis\n")
    L.append("| match_basis | rows | note |\n|---|---|---|")
    for b in BASES:
        L.append(f"| {b} | {c['rows_by_basis'].get(b, 0)} | "
                 + {"exact_name": "same field name in two RIs; not evidence of the same meaning",
                    "proposed_by_similarity": "MiniLM name similarity, mutual best, unreviewed",
                    "hand_checked": "confirmed by a person; the only basis that counts as agreement"}[b] + " |")
    L.append(f"| (empty) | {c['rows_single_ri']} | single-RI rows: no other RI field proposed |")
    L.append("")
    best = run["similarity"]["best_score_by_ri_pair"]
    L.append("Similarity compares field names only and is weak evidence (best name score per RI pair in this build: "
             + ", ".join(f"{' vs '.join(ri_label(x) for x in k.split('~'))} {v:.4f}" for k, v in best.items())
             + "). A proposal is a reason to look at a pair, not a finding.\n")
    L.append("## Review batches (rows still to check)\n")
    L.append("| review_batch | meaning | rows |\n|---|---|---|")
    L.append(f"| 1 | core site metadata (identifiers, names, location, elevation, dates, site-level characteristics) and every other field that is not meteorology or soil | {c['review_rows_by_batch'].get('1', 0)} |")
    L.append(f"| 2 | meteorology and soil | {c['review_rows_by_batch'].get('2', 0)} |")
    L.append("")
    L.append("Batches come from keyword rules on field names (`MET_SOIL_RULES`, `CORE_RULES` in the script); the "
             "matching rule is in `batch_reason` of `outputs/table_d_review_pairs.csv` (`other_folded_into_batch_1` marks "
             "a pair whose fields match no rule). A pair goes to batch 2 if either field is meteorology/soil.\n")
    L.append("## Similarity input\n")
    L.append(f"Source: `{run['similarity']['source']}`. Fields without similarity scores: "
             f"{run['similarity']['fields_without_scores']} (they stay single-RI rows unless the exact-name rule joins "
             "them). " + run["similarity"]["next_step"] + "\n")
    L.append("## Caveats\n")
    L.append("- `baseline_117` is per field and per row (true only when every field of the row is in Table A). "
             "`--baseline-only` rebuilds the table from the 117 fields alone, so both readings are reproducible.")
    L.append("- Fill rates: eLTER (via DEIMS-SDR) covers the 20 Finnish sites; ICOS (541 stations) and ACTRIS (1,524 facilities) the full "
             "widened fetch. Do not compare them side by side. `excluded_by_rule` rows have no fill rate.")
    L.append(f"- {run['counts']['deims_populated_zero_fill']} eLTER (via DEIMS-SDR) rows are `populated` in Table A but have a fill rate of 0 "
             "in the committed Table E fill file; this is carried over unchanged (see `outputs/table_e_run.json`).")
    L.append("- ICOS `hasEmail` and `dcat#contactPoint` are contact paths: listed as `excluded_by_rule`, no fill rate, "
             "never entered into similarity.")
    L.append("- A proposal never extends an exact-name row: the pair stays in the review file instead.")
    L.append("- Each field is in exactly one concept row. A proposed pair that cannot join its row (the third RI "
             "does not agree) is still in `outputs/table_d_review_pairs.csv` with an empty `in_concept_row`.")
    L.append(f"- `data/mappings/table_d_hand_checked.csv` has {run['hand_checked_rows']} reviewed rows.")
    return "\n".join(L) + "\n"


def load_fields(baseline_only: bool = False) -> pd.DataFrame:
    """The field inventory (117 Table A fields, plus the widened ICOS paths unless ``baseline_only``)."""
    for p in (TABLE_A, WIDENED_PATHS, WIDENED_ROWS, TABLE_E_FILL):
        if not p.exists():
            sys.exit(f"missing {p.relative_to(ROOT)}")
    table_a = pd.read_csv(TABLE_A, keep_default_na=False)
    left = table_a[table_a.status == "not_in_cached_response"]
    if len(left):
        sys.exit(f"{len(left)} Table A rows still have status not_in_cached_response")
    widened_paths = pd.read_csv(WIDENED_PATHS, keep_default_na=False)
    widened_rows = pd.read_csv(WIDENED_ROWS, keep_default_na=False)
    deims_fill = pd.read_csv(TABLE_E_FILL, keep_default_na=False)
    return build_fields(table_a, widened_paths, widened_rows, deims_fill, baseline_only)


def build_all(baseline_only: bool = False, hand_path: Path = HAND, write: bool = True, variant: str = "name",
              sim_file: Path | None = None) -> dict:
    if variant not in VARIANTS:
        raise ValueError(f"unknown similarity variant {variant!r}")
    if variant != "name" and baseline_only:
        raise ValueError("--baseline-only is the plain-name 117 reading; it cannot be combined with a variant")
    fields = load_fields(baseline_only)
    # the baseline reading uses the committed pinned run only, never the widened similarity file
    sim, sim_source = load_similarity(fields, use_full=not baseline_only, variant=variant, sim_file=sim_file)
    eligible = set(zip(fields.ri[fields.similarity_eligible], fields.field[fields.similarity_eligible]))
    sim_fields = set(zip(sim.ri_a, sim.field_a)) | set(zip(sim.ri_b, sim.field_b))
    all_fields = load_fields(False) if baseline_only else fields
    hand = load_hand_checked(hand_path, fields, all_fields=all_fields)
    proposals = mutual_best_pairs(sim, eligible)
    hand_no = {_pair_key(_key(r.ri_a, r.field_a), _key(r.ri_b, r.field_b)) for r in hand.itertuples()
               if r.decision == "no"}
    proposals = [p for p in proposals
                 if _pair_key(_key(p["ri_a"], p["field_a"]), _key(p["ri_b"], p["field_b"])) not in hand_no]
    grouped = build_groups(fields, proposals, hand)
    # provisional ids so the pairs file can name the row; final ids come from the sorted table below
    provisional = {}
    for i, g in enumerate(grouped["groups"]):
        for m in g["members"]:
            provisional[m] = f"g{i}"
    pairs = review_pairs(fields, sim, proposals, grouped["exact_pairs"], hand, provisional)
    pending_keys = {(ri, fld) for ri, fld, el in zip(fields.ri, fields.field, fields.similarity_eligible)
                    if el and (ri, fld) not in sim_fields}
    table = concept_table(fields, grouped["groups"], pairs, pending_keys)
    final_ids = {}
    for r in table.itertuples():
        for ri in RIS:
            fld = getattr(r, f"{ri}_field")
            if fld:
                final_ids[(ri, fld)] = r.concept_id
    pairs["in_concept_row"] = [final_ids[(a, fa)] if final_ids[(a, fa)] == final_ids[(b, fb)] else ""
                               for a, fa, b, fb in zip(pairs.ri_a, pairs.field_a, pairs.ri_b, pairs.field_b)]

    suffix = "_baseline117" if baseline_only else "" if variant == "name" else f"_{variant}"
    name_run_keys = None
    if variant != "name":
        # the plain-name run is the reference: which proposals are new, which were already there, which are decided
        prev = pd.read_csv(PAIRS_NAME_RUN, keep_default_na=False)
        name_run_keys = {_pair_key(_key(r.ri_a, r.field_a), _key(r.ri_b, r.field_b)) for r in prev.itertuples()}
        pairs["status_vs_name_run"] = [
            "decided" if b == "hand_checked" else
            "also_in_name_run" if _pair_key(_key(a, fa), _key(c, fb)) in name_run_keys else "new"
            for a, fa, c, fb, b in zip(pairs.ri_a, pairs.field_a, pairs.ri_b, pairs.field_b, pairs.match_basis)]
        pairs = pairs.rename(columns={"minilm_name_sim": "minilm_name_split_sim"})
    pending = sorted(f"{ri}:{fld}" for ri, fld in pending_keys)
    per_ri = {}
    for ri in RIS:
        sub = fields[fields.ri == ri]
        listed = int(sub.n_paths.sum())
        with_val = int(sub[sub.status.isin(["populated", "excluded_by_rule"])].n_paths.sum())
        per_ri[ri] = {"rows": int(len(sub)), "baseline_117": int(sub.baseline_117.sum()),
                      "outside_baseline": int((~sub.baseline_117).sum()), "paths_listed": listed,
                      "paths_with_value_or_withheld": with_val}
    review = table[(table.n_ris > 1) & (table.match_basis != "hand_checked")]
    counts = {
        "per_ri": per_ri,
        "rows_total": int(len(fields)),
        "baseline_total": int(fields.baseline_117.sum()),
        "outside_baseline_total": int((~fields.baseline_117).sum()),
        "paths_listed_total": int(sum(x["paths_listed"] for x in per_ri.values())),
        "paths_with_value_or_withheld_total": int(sum(x["paths_with_value_or_withheld"] for x in per_ri.values())),
        "concept_rows": int(len(table)),
        "rows_by_basis": {b: int((table.match_basis == b).sum()) for b in BASES},
        "rows_single_ri": int((table.n_ris == 1).sum()),
        "review_rows_by_batch": {k: int((review.review_batch == k).sum()) for k in ("1", "2")},
        "review_pairs": int(len(pairs)),
        "deims_populated_zero_fill": int(((fields.ri == "DEIMS") & (fields.status == "populated")
                                          & (fields.n_with_value == 0)).sum()),
    }
    if variant != "name":
        sim_inputs = [sim_file or SIM_NAME_SPLIT, PAIRS_NAME_RUN]
    else:
        sim_inputs = [SIM_FULL] if SIM_FULL.exists() and not baseline_only else \
            [p for p in SIM_COMMITTED.values() if p.exists()]
    inputs = [TABLE_A, WIDENED_PATHS, WIDENED_ROWS, TABLE_E_FILL] + sim_inputs + \
             ([hand_path] if hand_path.exists() else [])
    rel = rel_path
    run = {
        "script": "scripts/build_table_d.py",
        "fetch_date": FETCH_DATE,
        "mode": "baseline_117_only" if baseline_only else "baseline_117_plus_widened_icos_paths",
        **({"similarity_variant": variant} if variant != "name" else {}),
        "inputs": {rel(p): _sha(p) for p in inputs},
        "similarity": {
            "source": sim_source,
            "model": "sentence-transformers/all-MiniLM-L6-v2, pinned in scripts/field_model_pin.json; "
                     + ("field names split into words (see split_rule); still name-only" if variant != "name"
                        else "field names only"),
            **({"split_rule": SPLIT_RULE,
                "pairs_by_status_vs_name_run": {k: int(v) for k, v in pairs.status_vs_name_run.value_counts().items()},
                "name_run_proposals_not_proposed_here": int(sum(
                    1 for r in pd.read_csv(PAIRS_NAME_RUN, keep_default_na=False).itertuples()
                    if r.match_basis == "proposed_by_similarity"
                    and _pair_key(_key(r.ri_a, r.field_a), _key(r.ri_b, r.field_b))
                    not in {_pair_key(_key(a, fa), _key(c, fb)) for a, fa, c, fb in
                            zip(pairs.ri_a, pairs.field_a, pairs.ri_b, pairs.field_b)}))}
               if variant != "name" else {}),
            "proposal_rule": "mutual best match between two RIs; no threshold; groups of three need all three pairs",
            "best_score_by_ri_pair": {f"{a}~{b}": float(g.minilm_name_sim.max())
                                      for (a, b), g in sim.groupby(["ri_a", "ri_b"], sort=False)},
            "fields_without_scores": len(pending),
            "fields_without_scores_list": pending,
            "next_step": ("The 23 ICOS paths outside the baseline have no similarity scores: run "
                          "`python scripts/table_d_similarity.py` on a machine that can reach huggingface.co, then "
                          "`python scripts/build_table_d.py`." if pending and not baseline_only else
                          "Similarity covers every eligible field."),
        },
        "hand_checked_rows": int(len(hand)),
        "counts": counts,
    }
    if write:
        table.to_csv(OUT / f"table_d_concepts{suffix}.csv", index=False)
        pairs.to_csv(OUT / f"table_d_review_pairs{suffix}.csv", index=False)
        (OUT / f"table_d_run{suffix}.json").write_text(json.dumps(run, indent=2) + "\n", encoding="utf-8")
        (OUT / f"table_d_note{suffix}.md").write_text(build_note(table, fields, run, suffix), encoding="utf-8")
    return {"fields": fields, "table": table, "pairs": pairs, "run": run}


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--baseline-only", action="store_true",
                    help="build from the 117 Table A fields only; files get the suffix _baseline117")
    ap.add_argument("--similarity-variant", choices=VARIANTS, default="name",
                    help="name (default, unchanged) or name_split (fields split into words; files get _name_split)")
    ap.add_argument("--name-splits", action="store_true",
                    help="only write outputs/table_d_field_name_splits.csv (the split text of every field) and exit")
    args = ap.parse_args(argv)
    if args.name_splits:
        tab = name_split_table(load_fields(False))
        tab.to_csv(NAME_SPLITS, index=False)
        print(f"wrote {rel_path(NAME_SPLITS)}: {len(tab)} fields")
        return 0
    res = build_all(args.baseline_only, variant=args.similarity_variant)
    c = res["run"]["counts"]
    print(f"field rows {c['rows_total']} (baseline {c['baseline_total']}, outside {c['outside_baseline_total']}); "
          f"raw paths listed {c['paths_listed_total']}")
    print("concept rows", c["concept_rows"], "by basis", c["rows_by_basis"], "single-RI", c["rows_single_ri"])
    print("review rows by batch", c["review_rows_by_batch"], "pairs", c["review_pairs"])
    if res["run"]["similarity"]["fields_without_scores"]:
        print("NO SIMILARITY SCORES for", res["run"]["similarity"]["fields_without_scores"], "fields:",
              res["run"]["similarity"]["next_step"])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
