"""Fetch the ACTRIS per-facility detail records (raw baseline widening, step 1 of 2).

The facility list ``GET https://prod-actris-md.nilu.no/api/facilities`` is the summary
view. The service's own OpenAPI document (``/v3/api-docs``) declares the per-facility
call ``GET /api/facilities/{facilityId}``; this script uses exactly that call and reads
no field names from anywhere but the responses.

Every response is cached byte-for-byte in ``data/raw/actris_facility_details/<id>.json``
(git-ignored). ``data/raw/actris_facility_details/manifest.json`` records the endpoint,
the retrieval time, the SHA-256 and size of every response and any request that failed.
The detail schema also declares ``contact_person`` and ``contact_organisation``; the
raw cache is never committed and nothing in this repository reads those values.

    python scripts/fetch_actris_facility_details.py            # fetch what is missing
    python scripts/fetch_actris_facility_details.py --offline  # only check the cache
    python scripts/fetch_actris_facility_details.py --limit 5  # first five ids, to try it out
"""
from __future__ import annotations

import argparse
import hashlib
import json
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import quote

import requests

ROOT = Path(__file__).resolve().parents[1]
ACTRIS_API = "https://prod-actris-md.nilu.no"
LIST_URL = ACTRIS_API + "/api/facilities"
DETAIL_URL = ACTRIS_API + "/api/facilities/{facility_id}"
OPENAPI_URL = ACTRIS_API + "/v3/api-docs"
UA = {"User-Agent": "ri-station-harmonization/0.1 (MSc thesis pilot; contact via GitHub)"}
TIMEOUT = 60
PAUSE_SECONDS = 0.1
WORKERS = 4
RAW_DIR = ROOT / "data" / "raw"
LIST_CACHE = RAW_DIR / "actris_facilities.json"
DETAIL_DIR = RAW_DIR / "actris_facility_details"
MANIFEST = DETAIL_DIR / "manifest.json"


def _now() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def _sha256(raw: bytes) -> str:
    return hashlib.sha256(raw).hexdigest()


def detail_endpoint_declared(openapi: dict) -> bool:
    """True when the OpenAPI document declares ``GET /api/facilities/{facilityId}``."""
    return "get" in (openapi.get("paths", {}).get("/api/facilities/{facilityId}") or {})


def facility_ids(facilities: list[dict]) -> list[str]:
    """Unique facility identifiers from the list response, in list order."""
    seen, out = set(), []
    for rec in facilities:
        fid = rec.get("identifier")
        if isinstance(fid, str) and fid and fid not in seen:
            seen.add(fid)
            out.append(fid)
    return out


def detail_path(facility_id: str, folder: Path = DETAIL_DIR) -> Path:
    return folder / (quote(facility_id, safe="") + ".json")


def _get(url: str) -> requests.Response:
    response = requests.get(url, headers={"Accept": "application/json", **UA}, timeout=TIMEOUT)
    response.raise_for_status()
    return response


def load_list(offline: bool) -> tuple[list[dict], dict]:
    """The facility list: the cached bytes if present, else one fresh fetch cached verbatim."""
    info = {"endpoint": LIST_URL, "file": str(LIST_CACHE.relative_to(ROOT))}
    if LIST_CACHE.exists():
        raw = LIST_CACHE.read_bytes()
        info["source"] = "existing cache"
    elif offline:
        raise FileNotFoundError(f"{LIST_CACHE} is missing and --offline was requested.")
    else:
        raw = _get(LIST_URL).content
        LIST_CACHE.parent.mkdir(parents=True, exist_ok=True)
        LIST_CACHE.write_bytes(raw)
        info.update(source="fetched", retrieved_at=_now())
    data = json.loads(raw)
    if not isinstance(data, list):
        raise ValueError("ACTRIS facility list must be a JSON array")
    info.update(sha256=_sha256(raw), bytes=len(raw), n_records=len(data))
    return data, info


def _fetch_one(session: requests.Session, fid: str, pause: float) -> tuple[str, bytes | None, str | None]:
    """One detail request; returns (id, raw bytes, error text)."""
    time.sleep(pause)
    try:
        response = session.get(DETAIL_URL.format(facility_id=quote(fid, safe="")),
                               headers={"Accept": "application/json", **UA}, timeout=TIMEOUT)
        response.raise_for_status()
        raw = response.content
        if not isinstance(json.loads(raw), dict):
            raise ValueError("detail response is not a JSON object")
        return fid, raw, None
    except (requests.RequestException, ValueError) as exc:
        return fid, None, f"{type(exc).__name__}: {exc}"[:200]


def fetch_details(ids: list[str], offline: bool, folder: Path = DETAIL_DIR, pause: float = PAUSE_SECONDS,
                  workers: int = WORKERS) -> dict:
    """Fetch (or reuse) one detail record per id; return the manifest body.

    Missing records are requested by ``workers`` parallel connections, each waiting ``pause``
    seconds before every request. The manifest is written even if the run is interrupted.
    """
    folder.mkdir(parents=True, exist_ok=True)
    manifest_path = folder / "manifest.json"
    previous = {}
    if manifest_path.exists():
        previous = {p["id"]: p for p in json.loads(manifest_path.read_text(encoding="utf-8")).get("pages", [])}
    retrieved = {fid: previous.get(fid, {}).get("retrieved_at") for fid in ids}
    failures = []
    missing = [fid for fid in ids if not detail_path(fid, folder).exists()]
    try:
        if missing and offline:
            failures = [{"id": fid, "error": "missing in cache (--offline)"} for fid in missing]
        elif missing:
            with requests.Session() as session, ThreadPoolExecutor(max_workers=workers) as pool:
                for fid, raw, error in pool.map(lambda f: _fetch_one(session, f, pause), missing):
                    if error:
                        failures.append({"id": fid, "error": error})
                        continue
                    detail_path(fid, folder).write_bytes(raw)
                    retrieved[fid] = _now()
    finally:
        pages = []
        for fid in ids:
            path = detail_path(fid, folder)
            if path.exists():
                raw = path.read_bytes()
                pages.append({"id": fid, "file": path.name, "sha256": _sha256(raw), "bytes": len(raw),
                              "retrieved_at": retrieved[fid]})
        body = {
            "endpoint": DETAIL_URL, "checksum_of": "raw response bytes", "n_requested": len(ids),
            "n_cached": len(pages), "failures": failures, "pages": pages,
        }
        manifest_path.write_text(json.dumps(body, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return body


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--offline", action="store_true", help="read the cache only; never touch the network")
    ap.add_argument("--limit", type=int, default=0, help="only the first N facility ids (0 = all)")
    args = ap.parse_args(argv)

    if not args.offline:
        openapi = _get(OPENAPI_URL).json()
        if not detail_endpoint_declared(openapi):
            print("OpenAPI document does not declare GET /api/facilities/{facilityId}; stopping.", file=sys.stderr)
            return 2
    facilities, list_info = load_list(args.offline)
    ids = facility_ids(facilities)
    if args.limit:
        ids = ids[: args.limit]
    body = fetch_details(ids, args.offline)
    body["list"] = list_info
    DETAIL_DIR.mkdir(parents=True, exist_ok=True)
    MANIFEST.write_text(json.dumps(body, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    print(f"requested {body['n_requested']}, cached {body['n_cached']}, failed {len(body['failures'])}")
    return 1 if body["failures"] else 0


if __name__ == "__main__":
    raise SystemExit(main())
