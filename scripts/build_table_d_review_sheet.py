"""Review sheet for one batch of Table D pairs, built from committed Table D outputs only.

Reads ``outputs/table_d_review_pairs.csv`` and ``outputs/table_d_concepts.csv`` and writes
``outputs/table_d_review_sheet_batch<N>.csv`` (and a readable ``.md``): one row per pair in review order,
with both fields' paths, statuses and fill rates, the similarity score, ``match_basis``, ``review_batch``
and the ``baseline_117`` flags. Field names, paths, statuses and counts only: no value, no definition text,
no contact field.

Columns to fill by hand: ``decision`` (``yes``, ``no`` or ``unsure``), ``evidence``, ``checked_by``,
``checked_at`` (ISO date) and ``note``. The first eight columns are in the order of
``data/mappings/table_d_hand_checked.csv`` so a decided row can be copied across as it stands:

* ``yes``    -> a ``yes`` row in the hand-checked file; the next ``build_table_d.py`` makes the pair a
               ``hand_checked`` row, which ``build_table_e.py --concept-map`` then reads.
* ``no``     -> a ``no`` row; the pair is never proposed again.
* ``unsure`` -> NOT copied; the pair stays ``proposed_by_similarity`` / ``exact_name``.

A concept row with three RIs becomes ``hand_checked`` only if all three of its pairs are ``yes``; ``yes`` on
two of the three pairs without the third stops ``build_table_d.py`` with "hand-checked group is not complete".
``pair_id`` follows the current review order and can change when Table D is rebuilt; the hand-checked file
identifies a pair by ``ri_a, field_a, ri_b, field_b``, not by ``pair_id``.

    python scripts/build_table_d_review_sheet.py [--batch 1]
    python scripts/build_table_d_review_sheet.py --variant name_split      # the 21 new name_split pairs

``--variant name_split`` writes ``outputs/table_d_review_sheet_name_split_new.csv`` (and ``.md``): one row per
pair that the ``name_split`` run proposes and the plain-name run did not (``status_vs_name_run`` = ``new``), pair
ids ``S01``... so they cannot be confused with the batch 1 ids ``P01``.... It adds ``also_in_plain_name_run``, the
plain-name score, a ``caution`` column of short factual flags (see ``cautions``) and, for each pair, which other
pairs a ``yes`` would require or which existing hand-checked fields it would collide with (read from
``data/mappings/table_d_hand_checked.csv``, never written). ``decision`` is never pre-filled.

WARNING: regenerating a sheet that has been filled in overwrites the decisions. Fill a copy.
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from scripts import build_table_d as td  # noqa: E402

OUT = ROOT / "outputs"
PAIRS = OUT / "table_d_review_pairs.csv"
CONCEPTS = OUT / "table_d_concepts.csv"
FILL_IN = ["decision", "evidence", "checked_by", "checked_at", "note"]
COLUMNS = ["ri_a", "field_a", "ri_b", "field_b", "decision", "evidence", "checked_by", "checked_at",
           "pair_id", "review_order", "review_batch", "match_basis", "minilm_name_sim", "rank_a_to_b", "rank_b_to_a",
           "field_path_a", "field_path_b", "status_a", "status_b", "fill_rate_a", "fill_rate_b",
           "baseline_117_a", "baseline_117_b", "baseline_117_pair", "in_concept_row", "n_ris_in_row",
           "other_pairs_needed", "note"]
DECISIONS = ("yes", "no", "unsure")


def lookup(concepts: pd.DataFrame) -> dict[tuple[str, str], pd.Series]:
    out = {}
    for _, r in concepts.iterrows():
        for ri in td.RIS:
            if r[f"{ri}_field"]:
                out[(ri, r[f"{ri}_field"])] = r
    return out


def build_sheet(pairs: pd.DataFrame, concepts: pd.DataFrame, batch: str) -> pd.DataFrame:
    sub = pairs[pairs.review_batch.astype(str) == batch].sort_values("review_order")
    look = lookup(concepts)
    rows = []
    for p in sub.itertuples():
        a, b = look[(p.ri_a, p.field_a)], look[(p.ri_b, p.field_b)]
        row_a = a  # the concept row of side a, for the group size
        group_pairs = int(row_a.n_ris) * (int(row_a.n_ris) - 1) // 2 if p.in_concept_row else 0
        rows.append({
            "ri_a": p.ri_a, "field_a": p.field_a, "ri_b": p.ri_b, "field_b": p.field_b,
            "decision": "", "evidence": "", "checked_by": "", "checked_at": "",
            "pair_id": f"P{int(p.review_order):02d}", "review_order": int(p.review_order),
            "review_batch": p.review_batch, "match_basis": p.match_basis, "minilm_name_sim": p.minilm_name_sim,
            "rank_a_to_b": p.rank_a_to_b, "rank_b_to_a": p.rank_b_to_a,
            "field_path_a": a[f"{p.ri_a}_field_path"], "field_path_b": b[f"{p.ri_b}_field_path"],
            "status_a": a[f"{p.ri_a}_status"], "status_b": b[f"{p.ri_b}_status"],
            "fill_rate_a": a[f"{p.ri_a}_fill_rate"], "fill_rate_b": b[f"{p.ri_b}_fill_rate"],
            "baseline_117_a": a[f"{p.ri_a}_baseline_117"], "baseline_117_b": b[f"{p.ri_b}_baseline_117"],
            "baseline_117_pair": p.baseline_117, "in_concept_row": p.in_concept_row,
            "n_ris_in_row": int(row_a.n_ris) if p.in_concept_row else "",
            "other_pairs_needed": (group_pairs - 1) if group_pairs > 1 else "",
            "note": ""})
    df = pd.DataFrame(rows, columns=COLUMNS)
    contact = df[df.field_a.str.contains(td.CONTACT_RE) | df.field_b.str.contains(td.CONTACT_RE)]
    if len(contact):
        raise ValueError(f"contact field in review sheet: {contact[['field_a', 'field_b']].values.tolist()}")
    return df


# ---------------------------------------------------------------------------------------------------
# name_split sheet: the pairs the variant proposes that the plain-name run did not

PAIRS_SPLIT = OUT / "table_d_review_pairs_name_split.csv"
CONCEPTS_SPLIT = OUT / "table_d_concepts_name_split.csv"
SIM_PLAIN = OUT / "table_d_similarity.csv"
SPLIT_SHEET_COLUMNS = [
    "ri_a", "field_a", "ri_b", "field_b", "decision", "evidence", "checked_by", "checked_at",
    "pair_id", "review_order_in_name_split_file", "review_batch", "match_basis", "also_in_plain_name_run",
    "minilm_name_split_sim", "minilm_name_plain_sim", "rank_a_to_b", "rank_b_to_a",
    "field_path_a", "field_path_b", "status_a", "status_b", "fill_rate_a", "fill_rate_b",
    "baseline_117_a", "baseline_117_b", "baseline_117_pair", "in_concept_row", "n_ris_in_row",
    "other_pairs_needed", "other_pairs_list", "caution", "note"]
STATISTIC_WORDS = {"max", "min", "avg", "average", "mean", "yearly", "monthly"}
AXIS_WORDS = {"latitude", "longitude"}


def hand_yes_components(hand: pd.DataFrame) -> list[set[tuple[str, str]]]:
    """Fields linked by hand-checked ``yes`` pairs, as connected components."""
    comps: list[set] = []
    for r in hand[hand.decision == "yes"].itertuples():
        a, b = (r.ri_a, r.field_a), (r.ri_b, r.field_b)
        hit = [c for c in comps if a in c or b in c]
        merged = {a, b}.union(*hit) if hit else {a, b}
        comps = [c for c in comps if c not in hit] + [merged]
    return comps


def yes_requirements(a: tuple[str, str], b: tuple[str, str], hand: pd.DataFrame) -> dict:
    """What a ``yes`` on pair (a, b) needs: the other pairs of the resulting group, or the RI collision."""
    comps = hand_yes_components(hand)
    group = {a, b}
    for c in comps:
        if a in c or b in c:
            group |= c
    by_ri: dict[str, list[str]] = {}
    for ri, f in sorted(group, key=lambda k: (td.RI_RANK[k[0]], k[1])):
        by_ri.setdefault(ri, []).append(f)
    clash = {ri: fs for ri, fs in by_ri.items() if len(fs) > 1}
    decided_yes = {frozenset([(r.ri_a, r.field_a), (r.ri_b, r.field_b)]) for r in hand.itertuples()
                   if r.decision == "yes"}
    needed = []
    members = sorted(group, key=lambda k: (td.RI_RANK[k[0]], k[1]))
    for i, x in enumerate(members):
        for y in members[i + 1:]:
            if x[0] != y[0] and frozenset([x, y]) not in decided_yes and frozenset([x, y]) != frozenset([a, b]):
                needed.append(f"{x[0]}:{x[1]} ~ {y[0]}:{y[1]}")
    return {"needed": needed, "clash": clash}


def cautions(p, a: pd.Series, b: pd.Series, hand_rows: dict[tuple[str, str], str], req: dict) -> str:
    """Short factual flags from the table's own columns and the field names; none is a judgement of meaning."""
    out = []
    for side, ri, fld, row in (("A", p.ri_a, p.field_a, a), ("B", p.ri_b, p.field_b, b)):
        st, fr = row[f"{ri}_status"], row[f"{ri}_fill_rate"]
        label = f"{td.ri_label(ri)} {fld}"
        if st == "excluded_by_rule":
            out.append(f"{label} is withheld by rule (no fill rate)")
        elif st == "empty_in_source":
            out.append(f"{label} is empty in every record")
        elif fr != "" and float(fr) < 0.5:
            out.append(f"{label} fill rate {float(fr):.0%} (under 50%)")
        if (ri, fld) in hand_rows:
            out.append(f"{label} is already in hand_checked row {hand_rows[(ri, fld)]}")
    wa, wb = set(td.split_field_name(p.field_a).split()), set(td.split_field_name(p.field_b).split())
    if bool(wa & STATISTIC_WORDS) != bool(wb & STATISTIC_WORDS):
        stat_side = p.field_a if wa & STATISTIC_WORDS else p.field_b
        out.append(f"{stat_side} is a statistic (max/min/average) on one side only")
    if ({"coordinates"} <= wa and wb & AXIS_WORDS) or ({"coordinates"} <= wb and wa & AXIS_WORDS):
        out.append("coordinate pair against a single axis")
    if req["clash"]:
        out.append("a yes would put two fields of one RI in one row: "
                   + "; ".join(f"{td.ri_label(ri)} {' and '.join(fs)}" for ri, fs in req["clash"].items())
                   + " (existing decisions would have to be reopened)")
    elif req["needed"]:
        out.append(f"a yes also needs {len(req['needed'])} more pair(s) to complete the group")
    if p.in_concept_row == "":
        out.append("not placed in a concept row (a side is in another row)")
    return "; ".join(out)


def build_split_sheet(pairs: pd.DataFrame, concepts: pd.DataFrame, plain_sim: pd.DataFrame,
                      hand: pd.DataFrame) -> pd.DataFrame:
    new = pairs[pairs.status_vs_name_run == "new"].sort_values("review_order")
    look = lookup(concepts)
    hand_rows = {}
    for _, r in concepts[concepts.match_basis == "hand_checked"].iterrows():
        for ri in td.RIS:
            if r[f"{ri}_field"]:
                hand_rows[(ri, r[f"{ri}_field"])] = f"{r.concept_id} ({r.concept_label})"
    plain = {(r.ri_a, r.field_a, r.ri_b, r.field_b): float(r.minilm_name_sim) for r in plain_sim.itertuples()}
    rows = []
    for i, p in enumerate(new.itertuples(), start=1):
        a, b = look[(p.ri_a, p.field_a)], look[(p.ri_b, p.field_b)]
        req = yes_requirements((p.ri_a, p.field_a), (p.ri_b, p.field_b), hand)
        ps = plain.get((p.ri_a, p.field_a, p.ri_b, p.field_b))
        rows.append({
            "ri_a": p.ri_a, "field_a": p.field_a, "ri_b": p.ri_b, "field_b": p.field_b,
            "decision": "", "evidence": "", "checked_by": "", "checked_at": "",
            "pair_id": f"S{i:02d}", "review_order_in_name_split_file": int(p.review_order),
            "review_batch": p.review_batch, "match_basis": p.match_basis,
            "also_in_plain_name_run": "no",   # 'new' means the plain-name run did not propose it
            "minilm_name_split_sim": p.minilm_name_split_sim,
            "minilm_name_plain_sim": "" if ps is None else round(ps, 4),
            "rank_a_to_b": p.rank_a_to_b, "rank_b_to_a": p.rank_b_to_a,
            "field_path_a": a[f"{p.ri_a}_field_path"], "field_path_b": b[f"{p.ri_b}_field_path"],
            "status_a": a[f"{p.ri_a}_status"], "status_b": b[f"{p.ri_b}_status"],
            "fill_rate_a": a[f"{p.ri_a}_fill_rate"], "fill_rate_b": b[f"{p.ri_b}_fill_rate"],
            "baseline_117_a": a[f"{p.ri_a}_baseline_117"], "baseline_117_b": b[f"{p.ri_b}_baseline_117"],
            "baseline_117_pair": p.baseline_117, "in_concept_row": p.in_concept_row,
            "n_ris_in_row": int(a.n_ris) if p.in_concept_row else "",
            "other_pairs_needed": len(req["needed"]) if not req["clash"] else "",
            "other_pairs_list": " | ".join(req["needed"]),
            "caution": cautions(p, a, b, hand_rows, req), "note": ""})
    df = pd.DataFrame(rows, columns=SPLIT_SHEET_COLUMNS)
    contact = df[df.field_a.str.contains(td.CONTACT_RE) | df.field_b.str.contains(td.CONTACT_RE)]
    if len(contact):
        raise ValueError(f"contact field in review sheet: {contact[['field_a', 'field_b']].values.tolist()}")
    return df


def split_markdown(df: pd.DataFrame) -> str:
    L = [f"# Table D review sheet: new name_split pairs ({len(df)} pairs)\n",
         "Generated by `scripts/build_table_d_review_sheet.py --variant name_split` from "
         "`outputs/table_d_review_pairs_name_split.csv` and `outputs/table_d_concepts_name_split.csv`. Only pairs the "
         "split-name run proposes and the plain-name run did not; decided pairs are not listed. Fill `decision` "
         "(`yes`, `no`, `unsure`), `evidence`, `checked_by`, `checked_at` and `note` in the CSV. The scores compare "
         "split field names only; `caution` lists factual flags, not judgements.\n",
         "| pair | batch | split / plain score | side A | side B | fill A / B | caution |", "|---|---|---|---|---|---|---|"]
    def fr(x):
        return "" if x == "" else f"{float(x):.0%}"
    for r in df.itertuples():
        plain = "" if r.minilm_name_plain_sim == "" else f"{float(r.minilm_name_plain_sim):.4f}"
        L.append(f"| {r.pair_id} | {r.review_batch} | {float(r.minilm_name_split_sim):.4f} / {plain} | "
                 f"{td.ri_label(r.ri_a)}: `{r.field_a}` | {td.ri_label(r.ri_b)}: `{r.field_b}` | "
                 f"{fr(r.fill_rate_a)} / {fr(r.fill_rate_b)} | {r.caution} |")
    L.append("")
    return "\n".join(L)


def to_markdown(df: pd.DataFrame, batch: str) -> str:
    L = [f"# Table D review sheet, batch {batch} ({len(df)} pairs)\n",
         "Generated by `scripts/build_table_d_review_sheet.py` from `outputs/table_d_review_pairs.csv` and "
         "`outputs/table_d_concepts.csv`. Fill `decision` (`yes`, `no`, `unsure`), `evidence`, `checked_by`, "
         "`checked_at` and `note` in the CSV, not here. Every pair below is unreviewed: `exact_name` means the "
         "same field name, `proposed_by_similarity` means MiniLM similarity of field names; neither is agreement.\n",
         "| pair | basis | score | side A | side B | fill A / B | in row |", "|---|---|---|---|---|---|---|"]
    def fr(x):
        return "" if x == "" else f"{float(x):.0%}"
    for r in df.itertuples():
        score = "" if r.minilm_name_sim == "" or pd.isna(r.minilm_name_sim) else f"{float(r.minilm_name_sim):.4f}"
        L.append(f"| {r.pair_id} | {r.match_basis} | {score} | {td.ri_label(r.ri_a)}: `{r.field_a}` ({r.status_a}) | "
                 f"{td.ri_label(r.ri_b)}: `{r.field_b}` ({r.status_b}) | {fr(r.fill_rate_a)} / {fr(r.fill_rate_b)} | "
                 f"{r.in_concept_row} |")
    L.append("")
    L.append("`other_pairs_needed` in the CSV: a row of three RIs becomes `hand_checked` only if all three of its "
             "pairs are `yes` (two `yes` and no third row stops the build). `unsure` rows are not copied to `data/mappings/table_d_hand_checked.csv`.")
    return "\n".join(L) + "\n"


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--batch", default="1")
    ap.add_argument("--variant", choices=("name", "name_split"), default="name")
    args = ap.parse_args(argv)
    if args.variant == "name_split":
        for p in (PAIRS_SPLIT, CONCEPTS_SPLIT, SIM_PLAIN, td.HAND):
            if not p.exists():
                sys.exit(f"missing {p.relative_to(ROOT)}")
        pairs = pd.read_csv(PAIRS_SPLIT, keep_default_na=False, dtype=str)
        pairs["review_order"] = pairs.review_order.astype(int)
        concepts = pd.read_csv(CONCEPTS_SPLIT, keep_default_na=False)
        hand = pd.read_csv(td.HAND, keep_default_na=False, dtype=str)
        df = build_split_sheet(pairs, concepts, pd.read_csv(SIM_PLAIN, keep_default_na=False), hand)
        df.to_csv(OUT / "table_d_review_sheet_name_split_new.csv", index=False)
        (OUT / "table_d_review_sheet_name_split_new.md").write_text(split_markdown(df), encoding="utf-8")
        print(f"name_split new pairs: {len(df)}; by batch {df.review_batch.value_counts().to_dict()}")
        return 0
    for p in (PAIRS, CONCEPTS):
        if not p.exists():
            sys.exit(f"missing {p.relative_to(ROOT)}")
    pairs = pd.read_csv(PAIRS, keep_default_na=False, dtype=str)
    pairs["review_order"] = pairs.review_order.astype(int)
    concepts = pd.read_csv(CONCEPTS, keep_default_na=False)
    df = build_sheet(pairs, concepts, args.batch)
    df.to_csv(OUT / f"table_d_review_sheet_batch{args.batch}.csv", index=False)
    (OUT / f"table_d_review_sheet_batch{args.batch}.md").write_text(to_markdown(df, args.batch), encoding="utf-8")
    print(f"batch {args.batch}: {len(df)} pairs; by basis {df.match_basis.value_counts().to_dict()}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
