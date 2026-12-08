"""MiniLM name similarity for every cross-RI field pair of Table D. RUN THIS LOCALLY.

This is the one step of Table D that needs ``huggingface.co`` (the cloud workers cannot reach it): it loads
the MiniLM model pinned in ``scripts/field_model_pin.json`` and embeds the field names. Everything else in
``scripts/build_table_d.py`` runs from committed files. No other model is used.

Method: the text of a field is its name exactly as in Table D (the same ``name_text`` rule as
``scripts/compare_fields.py``: no splitting of camelCase or dots, no definition). Names are embedded once,
L2-normalised, and the cosine similarity of every pair of fields from two different RIs is computed by a
plain matrix product (exact brute force over all pairs, no approximate index). Contact fields (ICOS
``hasEmail``, ``dcat#contactPoint``) are left out. It covers the 117 baseline fields and the 23 widened ICOS
paths, so the 117 x 117 part can be checked against the committed pinned run:

    pip install -e ".[dev]" sentence-transformers   # the versions in scripts/field_model_pin.json
    python scripts/table_d_similarity.py
    python scripts/build_table_d.py

The model load follows ``scripts/compare_fields.py``: it refuses to run when the installed library versions
differ from the pin, and re-hashes the pinned weight files (``--allow-version-drift`` and
``--allow-unverified-snapshot`` are recorded in the manifest, as there). After computing, every baseline pair
is compared with the three committed ``outputs/field_similarity_*.csv`` tables (4 decimals); if any
difference exceeds ``--tolerance`` (default 0.0005) nothing is written and the exit code is 3, because the
run then is not the pinned one.

Writes ``outputs/table_d_similarity.csv`` (``ri_a, field_a, ri_b, field_b, minilm_name_sim``; ``ri_a`` before
``ri_b`` in the order DEIMS, ICOS, ACTRIS) and ``outputs/table_d_similarity_run.json``. A similarity of field
names is not evidence that two fields mean the same.

Second text variant, ``--variant name_split``::

    python scripts/table_d_similarity.py --variant name_split
    python scripts/build_table_d.py --similarity-variant name_split

The same pinned MiniLM, the same exact brute-force cosine over every cross-RI pair, but each field name is
first split into words (``hasMeanAnnualTemp`` -> ``has mean annual temp``; rule in
``build_table_d.split_field_name``, every split in ``outputs/table_d_field_name_splits.csv``). It writes
``outputs/table_d_similarity_name_split.csv`` (score column ``minilm_name_split_sim``) and
``outputs/table_d_similarity_name_split_run.json`` and never touches the plain-name files. The comparison with
the committed 3,236 baseline pairs does not apply to split text, so the same run also embeds the plain names and
requires those to reproduce the committed pinned run (same tolerance, exit 3 otherwise); only then are the split
scores written. A split text is still a name-only lead.
"""
from __future__ import annotations

import argparse
import json
import platform
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from scripts import build_table_d as td  # noqa: E402
from scripts import compare_fields as cf  # noqa: E402

OUT_PAIRS = ROOT / "outputs" / "table_d_similarity.csv"
OUT_RUN = ROOT / "outputs" / "table_d_similarity_run.json"
OUT_PAIRS_SPLIT = td.SIM_NAME_SPLIT
OUT_RUN_SPLIT = ROOT / "outputs" / "table_d_similarity_name_split_run.json"
COLUMNS = ["ri_a", "field_a", "ri_b", "field_b", "minilm_name_sim"]
SPLIT_COLUMNS = ["ri_a", "field_a", "ri_b", "field_b", "minilm_name_split_sim"]

Embedder = Callable[[list[str]], np.ndarray]


def cross_ri_similarity(fields: pd.DataFrame, embed: Embedder,
                        text_fn: Callable[[str], str] | None = None) -> pd.DataFrame:
    """Cosine similarity of the names of all fields of different RIs; exact, every pair, no index.

    ``text_fn`` turns a field name into the text that is embedded (default: the name itself); the pairs are
    still keyed by the field names.
    """
    f = fields[fields.similarity_eligible].reset_index(drop=True)
    texts = [text_fn(n) if text_fn else n for n in f.field]
    unique = sorted(set(texts))
    vec = dict(zip(unique, np.asarray(embed(unique), dtype=np.float64)))
    mat = np.array([vec[t] for t in texts])
    mat = mat / np.clip(np.linalg.norm(mat, axis=1, keepdims=True), 1e-12, None)
    sims = mat @ mat.T
    rank = f.ri.map(td.RI_RANK).to_numpy()
    rows = []
    for i in range(len(f)):
        for j in range(len(f)):
            if rank[i] < rank[j]:
                rows.append((f.ri[i], f.field[i], f.ri[j], f.field[j], round(float(sims[i, j]), 4)))
    out = pd.DataFrame(rows, columns=COLUMNS)
    return out.sort_values(["ri_a", "ri_b", "minilm_name_sim", "field_a", "field_b"],
                           ascending=[True, True, False, True, True], key=_ri_key, kind="stable").reset_index(drop=True)


def _ri_key(col: pd.Series) -> pd.Series:
    return col.map(td.RI_RANK) if col.name in ("ri_a", "ri_b") else col


def regression_check(new: pd.DataFrame, committed: dict[tuple[str, str], Path], tolerance: float) -> dict:
    """Compare the baseline pairs of ``new`` with the committed pinned tables."""
    key = {(a, fa, b, fb): s for a, fa, b, fb, s in zip(new.ri_a, new.field_a, new.ri_b, new.field_b,
                                                         new.minilm_name_sim)}
    n = 0
    worst = (0.0, None)
    missing = 0
    for path in committed.values():
        old = pd.read_csv(path, keep_default_na=False)
        for a, fa, b, fb, s in zip(old.ri_a, old.field_a, old.ri_b, old.field_b, old.minilm_name_sim):
            if (a, fa, b, fb) not in key:
                missing += 1
                continue
            d = abs(key[(a, fa, b, fb)] - float(s))
            n += 1
            if d > worst[0]:
                worst = (d, (a, fa, b, fb))
    return {"pairs_compared": n, "pairs_missing_in_new_run": missing, "max_abs_diff": round(worst[0], 6),
            "worst_pair": list(worst[1]) if worst[1] else None, "tolerance": tolerance,
            "ok": bool(missing == 0 and worst[0] <= tolerance and n > 0)}


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="MiniLM name similarity for Table D (run locally).")
    ap.add_argument("--allow-version-drift", action="store_true")
    ap.add_argument("--allow-unverified-snapshot", action="store_true")
    ap.add_argument("--tolerance", type=float, default=0.0005)
    ap.add_argument("--variant", choices=("name", "name_split"), default="name",
                    help="name (default, unchanged) or name_split (field names split into words first)")
    args = ap.parse_args(argv)

    pin = cf.load_pin()
    if pin.get("revision") is None:
        print("scripts/field_model_pin.json has no revision; this script never re-pins.", file=sys.stderr)
        return 2
    installed = cf.installed_versions()
    drift = cf.version_drift(pin["libraries"], installed)
    if drift and not args.allow_version_drift:
        print(f"Installed library versions differ from the pin: {json.dumps(drift)}", file=sys.stderr)
        return 2

    from sentence_transformers import SentenceTransformer

    cf.set_seed(pin["seed"])
    model = SentenceTransformer(pin["model"], revision=pin["revision"])
    commit = None
    try:
        commit = model[0].auto_model.config._commit_hash or None
    except (AttributeError, IndexError, TypeError):
        pass
    loaded, verification, weights_verified, error = cf.verify_loaded_model(commit, pin, args.allow_unverified_snapshot)
    if error:
        print(error, file=sys.stderr)
        return 2

    fields = td.load_fields(baseline_only=False)
    embed = lambda texts: model.encode(texts, show_progress_bar=False)  # noqa: E731
    pairs = cross_ri_similarity(fields, embed)          # plain names: the committed-run check applies to these
    check = regression_check(pairs, td.SIM_COMMITTED, args.tolerance)
    print(f"{len(fields)} fields, {len(pairs)} cross-RI pairs; baseline check vs committed run: {check}")
    if not check["ok"]:
        print("The baseline pairs do not reproduce the committed pinned run; nothing written.", file=sys.stderr)
        return 3
    if args.variant == "name_split":
        return _write_split(fields, embed, check, pin, installed, drift, loaded, verification, weights_verified, args)
    pairs.to_csv(OUT_PAIRS, index=False)
    manifest = {
        "timestamp_utc": datetime.now(timezone.utc).replace(microsecond=0).isoformat(),
        "script": "scripts/table_d_similarity.py",
        "method": "exact brute-force cosine of L2-normalised MiniLM embeddings of field names; every cross-RI pair",
        "fields": {ri: int(((fields.ri == ri) & fields.similarity_eligible).sum()) for ri in td.RIS},
        "fields_left_out_contact": sorted(f"{r}:{x}" for r, x, e in zip(fields.ri, fields.field,
                                                                         fields.similarity_eligible) if not e),
        "pairs": int(len(pairs)),
        "output": {"file": str(OUT_PAIRS.relative_to(ROOT)), "sha256": cf._sha256_file(OUT_PAIRS)},
        "baseline_check": check,
        "model": {"name": pin["model"], "revision_pinned": pin["revision"], "revision_loaded": loaded,
                  "revision_loaded_verification": verification, "weights_verified": weights_verified,
                  "allow_unverified_snapshot": bool(args.allow_unverified_snapshot)},
        "seed": pin["seed"],
        "pin_file": {"file": "scripts/field_model_pin.json", "sha256": cf._sha256_file(cf.PIN_FILE)},
        "library_versions": installed,
        "library_version_drift_from_pin": drift,
        "python": platform.python_version(),
        "platform": platform.platform(),
    }
    OUT_RUN.write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
    print(f"Wrote {OUT_PAIRS.relative_to(ROOT)} and {OUT_RUN.relative_to(ROOT)}. Next: python scripts/build_table_d.py")
    return 0


def _write_split(fields, embed, check, pin, installed, drift, loaded, verification, weights_verified, args) -> int:
    split = cross_ri_similarity(fields, embed, text_fn=td.split_field_name)
    split = split.rename(columns={"minilm_name_sim": "minilm_name_split_sim"})[SPLIT_COLUMNS]
    split.to_csv(OUT_PAIRS_SPLIT, index=False)
    manifest = {
        "timestamp_utc": datetime.now(timezone.utc).replace(microsecond=0).isoformat(),
        "script": "scripts/table_d_similarity.py --variant name_split",
        "variant": "name_split",
        "method": "exact brute-force cosine of L2-normalised MiniLM embeddings of SPLIT field names; every cross-RI pair",
        "split_rule": td.SPLIT_RULE,
        "split_table": "outputs/table_d_field_name_splits.csv",
        "fields": {ri: int(((fields.ri == ri) & fields.similarity_eligible).sum()) for ri in td.RIS},
        "pairs": int(len(split)),
        "output": {"file": str(OUT_PAIRS_SPLIT.relative_to(ROOT)), "sha256": cf._sha256_file(OUT_PAIRS_SPLIT)},
        "plain_name_check_vs_committed_run": check,
        "plain_name_outputs_changed": False,
        "model": {"name": pin["model"], "revision_pinned": pin["revision"], "revision_loaded": loaded,
                  "revision_loaded_verification": verification, "weights_verified": weights_verified,
                  "allow_unverified_snapshot": bool(args.allow_unverified_snapshot)},
        "seed": pin["seed"],
        "pin_file": {"file": "scripts/field_model_pin.json", "sha256": cf._sha256_file(cf.PIN_FILE)},
        "library_versions": installed,
        "library_version_drift_from_pin": drift,
        "python": platform.python_version(),
        "platform": platform.platform(),
    }
    OUT_RUN_SPLIT.write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
    print(f"Wrote {OUT_PAIRS_SPLIT.relative_to(ROOT)} and {OUT_RUN_SPLIT.relative_to(ROOT)}. "
          "Next: python scripts/build_table_d.py --similarity-variant name_split")
    return 0


if __name__ == "__main__":
    sys.exit(main())
