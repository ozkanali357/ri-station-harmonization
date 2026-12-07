"""Fetch every direct property of every ICOS station resource (raw baseline widening, step 2 of 2).

The pilot query in ``src/ri_harmonize/sources.py`` asks for 8 named variables per station
(a map-matching query). This script asks for all of them: for every resource that has a
``cpmeta:hasStationId`` it returns each ``?p ?o`` pair, one SPARQL row per triple, in
deterministic ordered pages. Objects that are resources (for example a contact point or a
spatial coverage) are returned as URIs only; nothing is dereferenced.

Each page is cached byte-for-byte in ``data/raw/icos_station_properties/page_NNNN.json``
(git-ignored) next to a ``manifest.json`` with the endpoint, the exact query text, the
retrieval time and the SHA-256 and size of every page.

    python scripts/fetch_icos_station_properties.py            # fetch if not cached
    python scripts/fetch_icos_station_properties.py --offline  # only check the cache
"""
from __future__ import annotations

import argparse
import hashlib
import json
from datetime import datetime, timezone
from pathlib import Path

import requests

ROOT = Path(__file__).resolve().parents[1]
ICOS_SPARQL = "https://meta.icos-cp.eu/sparql"
UA = {"User-Agent": "ri-station-harmonization/0.1 (MSc thesis pilot; contact via GitHub)"}
TIMEOUT = 120
PAGE_SIZE = 5000
CACHE_DIR = ROOT / "data" / "raw" / "icos_station_properties"
MANIFEST = CACHE_DIR / "manifest.json"

QUERY = """
prefix cpmeta: <http://meta.icos-cp.eu/ontologies/cpmeta/>
select ?uri ?p ?o
where {{
  ?uri cpmeta:hasStationId ?stationId .
  ?uri ?p ?o .
}}
order by str(?uri) str(?p) str(?o)
limit {limit}
offset {offset}
"""


def _now() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def _sha256(raw: bytes) -> str:
    return hashlib.sha256(raw).hexdigest()


def page_name(page_no: int) -> str:
    return f"page_{page_no:04d}.json"


def _post(query: str) -> bytes:
    response = requests.post(
        ICOS_SPARQL, data={"query": query},
        headers={"Accept": "application/sparql-results+json", **UA}, timeout=TIMEOUT,
    )
    response.raise_for_status()
    raw = response.content
    json.loads(raw)
    return raw


def bindings(raw: bytes) -> list[dict]:
    return json.loads(raw).get("results", {}).get("bindings", [])


def fetch_pages(cache_dir: Path = CACHE_DIR, offline: bool = False, page_size: int = PAGE_SIZE) -> dict:
    """Fetch (or reuse) the pages and write the manifest; return the manifest body."""
    cache_dir.mkdir(parents=True, exist_ok=True)
    pages, fetched = [], False
    previous = {}
    manifest_path = cache_dir / "manifest.json"
    if manifest_path.exists():
        previous = {p["file"]: p for p in json.loads(manifest_path.read_text(encoding="utf-8")).get("pages", [])}
    page_no = 0
    while True:
        page_no += 1
        name = page_name(page_no)
        path = cache_dir / name
        query = QUERY.format(limit=page_size, offset=(page_no - 1) * page_size)
        if path.exists():
            raw, retrieved_at = path.read_bytes(), previous.get(name, {}).get("retrieved_at")
        elif offline:
            raise FileNotFoundError(f"{path} is missing and --offline was requested.")
        else:
            raw, retrieved_at, fetched = _post(query), _now(), True
            path.write_bytes(raw)
        pages.append({"file": name, "sha256": _sha256(raw), "bytes": len(raw), "retrieved_at": retrieved_at,
                      "n_rows": len(bindings(raw)), "offset": (page_no - 1) * page_size})
        if len(bindings(raw)) < page_size:
            break
    body = {
        "endpoint": ICOS_SPARQL, "checksum_of": "raw response bytes", "page_size": page_size,
        "query": QUERY.strip(), "complete": True, "n_rows": sum(p["n_rows"] for p in pages), "pages": pages,
    }
    manifest_path.write_text(json.dumps(body, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return body


def duplicate_rows(cache_dir: Path = CACHE_DIR) -> int:
    """Count repeated (uri, p, o) rows across pages (non-zero means the paging moved under us)."""
    seen, dup = set(), 0
    for path in sorted(cache_dir.glob("page_*.json")):
        for b in bindings(path.read_bytes()):
            key = (b["uri"]["value"], b["p"]["value"], b["o"]["value"])
            dup += key in seen
            seen.add(key)
    return dup


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--offline", action="store_true", help="read the cache only; never touch the network")
    args = ap.parse_args(argv)
    body = fetch_pages(offline=args.offline)
    dup = duplicate_rows()
    print(f"{len(body['pages'])} pages, {body['n_rows']} rows, duplicate rows across pages: {dup}")
    return 1 if dup else 0


if __name__ == "__main__":
    raise SystemExit(main())
