"""Offline tests for the widened ICOS and ACTRIS raw-field fetches and their coverage table.

Fixtures (retrieved 2026-12-07, nothing mocked):

* ``tests/data/icos_station_properties_sample.json``: the rows the widened SPARQL query returned
  for two stations (ES_FI-Hyy, AS_SMR). The free-text ``description`` / ``rdfs:comment`` rows were
  dropped, ``dcat:theme`` was cut to two rows per station, and the ``hasEmail`` rows (a contact
  value that eleven other stations carry) were never copied.
* ``tests/data/actris_facility_detail_sample.json``: three records returned by
  ``GET /api/facilities/{facilityId}`` (ko6m, xbi0, bwkw), unchanged.

The network is never touched: ``requests`` is replaced by small fakes.
"""
import hashlib
import importlib.util
import json
import re
import sys
from pathlib import Path

import pandas as pd
import pytest

ROOT = Path(__file__).resolve().parents[1]
DATA = Path(__file__).parent / "data"


def _load(name):
    spec = importlib.util.spec_from_file_location(name, ROOT / "scripts" / f"{name}.py")
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


icos_fetch = _load("fetch_icos_station_properties")
actris_fetch = _load("fetch_actris_facility_details")
cov = _load("widened_field_coverage")

EMAIL = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")


@pytest.fixture(scope="module")
def icos_rows():
    return json.loads((DATA / "icos_station_properties_sample.json").read_text(encoding="utf-8"))["results"]["bindings"]


@pytest.fixture(scope="module")
def actris_sample():
    return json.loads((DATA / "actris_facility_detail_sample.json").read_text(encoding="utf-8"))


def test_fixtures_carry_no_email_or_contact_data():
    for name in ("icos_station_properties_sample.json", "actris_facility_detail_sample.json"):
        text = (DATA / name).read_text(encoding="utf-8")
        assert not [m for m in EMAIL.findall(text) if not m.endswith("@example.invalid")]
        assert "contact_person" not in text and "hasEmail" not in text and "orcid" not in text.lower()


# ---------------------------------------------------------------- ICOS fetch

class _FakeSparql:
    """Serves the fixture rows page by page, like the real endpoint's limit/offset."""

    def __init__(self, rows):
        self.rows, self.calls = rows, 0

    def __call__(self, query):
        self.calls += 1
        limit = int(re.search(r"limit (\d+)", query).group(1))
        offset = int(re.search(r"offset (\d+)", query).group(1))
        page = {"head": {"vars": ["uri", "p", "o"]}, "results": {"bindings": self.rows[offset:offset + limit]}}
        return json.dumps(page).encode("utf-8")


def test_icos_query_asks_for_every_predicate_and_pages_deterministically():
    q = icos_fetch.QUERY.format(limit=10, offset=20)
    assert "?uri ?p ?o" in q and "cpmeta:hasStationId" in q
    assert "order by str(?uri) str(?p) str(?o)" in q and "limit 10" in q and "offset 20" in q


def test_icos_fetch_pages_are_cached_verbatim_with_checksums(tmp_path, monkeypatch, icos_rows):
    fake = _FakeSparql(icos_rows)
    monkeypatch.setattr(icos_fetch, "_post", fake)
    body = icos_fetch.fetch_pages(tmp_path, page_size=25)
    assert len(body["pages"]) == 3 and body["n_rows"] == len(icos_rows) == 58
    for page in body["pages"]:
        raw = (tmp_path / page["file"]).read_bytes()
        assert hashlib.sha256(raw).hexdigest() == page["sha256"] and len(raw) == page["bytes"]
        assert page["retrieved_at"]
    assert "?uri ?p ?o" in body["query"] and body["endpoint"].endswith("/sparql")
    assert icos_fetch.duplicate_rows(tmp_path) == 0
    assert json.loads((tmp_path / "manifest.json").read_text())["n_rows"] == 58


def test_icos_fetch_reuses_cache_and_offline_requires_it(tmp_path, monkeypatch, icos_rows):
    fake = _FakeSparql(icos_rows)
    monkeypatch.setattr(icos_fetch, "_post", fake)
    icos_fetch.fetch_pages(tmp_path, page_size=30)
    calls = fake.calls
    again = icos_fetch.fetch_pages(tmp_path, offline=True, page_size=30)
    assert fake.calls == calls and again["n_rows"] == 58
    with pytest.raises(FileNotFoundError):
        icos_fetch.fetch_pages(tmp_path / "empty", offline=True)


def test_icos_duplicate_rows_are_detected(tmp_path, icos_rows):
    (tmp_path / "page_0001.json").write_text(json.dumps({"results": {"bindings": icos_rows[:5]}}))
    (tmp_path / "page_0002.json").write_text(json.dumps({"results": {"bindings": icos_rows[3:8]}}))
    assert icos_fetch.duplicate_rows(tmp_path) == 2


def test_icos_fixture_predicates_and_station_grouping(tmp_path, icos_rows):
    (tmp_path / "page_0001.json").write_text(json.dumps({"results": {"bindings": icos_rows}}))
    recs = cov.icos_records(tmp_path)
    assert set(recs) == {"http://meta.icos-cp.eu/resources/stations/ES_FI-Hyy",
                         "http://meta.icos-cp.eu/resources/stations/AS_SMR"}
    hyy = {cov.local_name(p) for p in recs["http://meta.icos-cp.eu/resources/stations/ES_FI-Hyy"]}
    assert {"hasEtcId", "hasMeanAnnualTemp", "hasSpatialCoverage", "type", "label"} <= hyy
    assert "hasAtcId" not in hyy and "hasAtcId" in {cov.local_name(p) for p in recs["http://meta.icos-cp.eu/resources/stations/AS_SMR"]}


# -------------------------------------------------------------- ACTRIS fetch

class _FakeResponse:
    def __init__(self, content, status=200):
        self.content, self.status = content, status

    def raise_for_status(self):
        if self.status >= 400:
            import requests
            raise requests.HTTPError(f"{self.status} error")


class _FakeSession:
    def __init__(self, store):
        self.store, self.urls = store, []

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def get(self, url, headers=None, timeout=None):
        self.urls.append(url)
        key = url.rsplit("/", 1)[-1]
        if key in self.store:
            return _FakeResponse(self.store[key])
        return _FakeResponse(b"not found", 404)


def _store(actris_sample):
    return {k: json.dumps(v, ensure_ascii=False).encode("utf-8") for k, v in actris_sample.items()}


def test_actris_detail_endpoint_is_found_in_the_openapi_document():
    assert actris_fetch.detail_endpoint_declared({"paths": {"/api/facilities/{facilityId}": {"get": {}}}})
    assert not actris_fetch.detail_endpoint_declared({"paths": {"/api/facilities": {"get": {}}}})
    assert not actris_fetch.detail_endpoint_declared({})


def test_actris_facility_ids_are_unique_and_ordered(actris_sample):
    recs = [{"identifier": "b"}, {"identifier": "a"}, {"identifier": "b"}, {"name": "no id"}]
    assert actris_fetch.facility_ids(recs) == ["b", "a"]


def test_actris_detail_fetch_caches_bytes_verbatim_and_records_failures(tmp_path, monkeypatch, actris_sample):
    store = _store(actris_sample)
    session = _FakeSession(store)
    monkeypatch.setattr(actris_fetch.requests, "Session", lambda: session)
    body = actris_fetch.fetch_details(["ko6m", "xbi0", "gone", "bwkw"], offline=False, folder=tmp_path, pause=0, workers=2)
    assert body["n_requested"] == 4 and body["n_cached"] == 3
    assert [f["id"] for f in body["failures"]] == ["gone"] and "HTTPError" in body["failures"][0]["error"]
    for page in body["pages"]:
        raw = (tmp_path / page["file"]).read_bytes()
        assert raw == store[page["id"]] and hashlib.sha256(raw).hexdigest() == page["sha256"]
        assert page["retrieved_at"]
    assert all(u.startswith("https://prod-actris-md.nilu.no/api/facilities/") for u in session.urls)
    assert json.loads((tmp_path / "manifest.json").read_text())["n_cached"] == 3


def test_actris_detail_fetch_reuses_cache_and_offline_never_fetches(tmp_path, monkeypatch, actris_sample):
    session = _FakeSession(_store(actris_sample))
    monkeypatch.setattr(actris_fetch.requests, "Session", lambda: session)
    actris_fetch.fetch_details(["ko6m", "xbi0"], offline=False, folder=tmp_path, pause=0)
    n = len(session.urls)
    body = actris_fetch.fetch_details(["ko6m", "xbi0", "bwkw"], offline=True, folder=tmp_path)
    assert len(session.urls) == n and body["n_cached"] == 2
    assert body["failures"] == [{"id": "bwkw", "error": "missing in cache (--offline)"}]
    assert all(p["retrieved_at"] for p in body["pages"])  # kept from the first run


def test_actris_detail_path_quotes_odd_ids(tmp_path):
    assert actris_fetch.detail_path("a/b c", tmp_path).name == "a%2Fb%20c.json"


# ------------------------------------------------------------ coverage logic

def test_walk_paths_matches_the_pilot_allowlist_convention(actris_sample):
    paths = {p for p, _ in cov.walk_paths(actris_sample["xbi0"])}
    assert len(paths) == 23  # the 23 ACTRIS paths of the committed allowlist, from the same record type
    assert "extra_metadata.insitu.ebas_station_alt" in paths and "location.bbox" in paths


def test_has_value_treats_none_string_empty_and_null_as_missing():
    assert not any(cov.has_value(v) for v in (None, "", "  ", "None", [], {}))
    assert all(cov.has_value(v) for v in ("x", 0, 0.0, False, ["a"], {"k": 1}))


def test_record_path_flags_marks_none_string_gawid_as_empty(actris_sample):
    flags = cov.record_path_flags(actris_sample["bwkw"])
    assert flags["gawid_uri"] is False and flags["name"] is True
    assert "location" not in flags  # a mobile platform without a location block
    assert cov.record_path_flags(actris_sample["xbi0"])["gawid_uri"] is True


def test_actris_detail_records_in_fixture_have_no_contact_or_description_paths(actris_sample):
    for rec in actris_sample.values():
        paths = {p for p, _ in cov.walk_paths(rec)}
        assert not paths & {"description", "surroundings", "operational_since", "contact_person", "contact_organisation"}


def test_match_rules():
    assert cov.match_icos("hasAtcId", "http://meta.icos-cp.eu/ontologies/cpmeta/hasAtcId")
    assert cov.match_icos("22-rdf-syntax-ns#type", "http://www.w3.org/1999/02/22-rdf-syntax-ns#type")
    assert cov.match_icos("title", "http://purl.org/dc/terms/title")
    assert not cov.match_icos("hasName", "http://meta.icos-cp.eu/ontologies/cpmeta/hasStationId")
    assert cov.match_actris("location", "location.coordinates") and cov.match_actris("location", "location")
    assert not cov.match_actris("location", "locations")


def test_count_paths_and_table_a_rows(tmp_path, icos_rows, actris_sample):
    (tmp_path / "page_0001.json").write_text(json.dumps({"results": {"bindings": icos_rows}}))
    recs = cov.icos_records(tmp_path)
    flags = {u: {p: any(cov.has_value(o) for o in objs) for p, objs in preds.items()} for u, preds in recs.items()}
    paired = {"http://meta.icos-cp.eu/resources/stations/AS_SMR"}
    icos_counts = cov.count_paths(flags, paired)
    atc = icos_counts[icos_counts.path.str.endswith("hasAtcId")].iloc[0]
    assert (atc.n_records, atc.n_paired, atc.n_records_total, atc.n_paired_total) == (1, 1, 2, 1)
    actris_counts = cov.count_paths({i: cov.record_path_flags(r) for i, r in actris_sample.items()}, {"ko6m"})
    table_a = pd.DataFrame([
        {"ri": "ICOS", "canonical_concept": "hasAtcId", "status": "not_in_cached_response"},
        {"ri": "ICOS", "canonical_concept": "hasName", "status": "populated"},
        {"ri": "ICOS", "canonical_concept": "hasOtcId", "status": "not_in_cached_response"},
        {"ri": "ACTRIS", "canonical_concept": "description", "status": "not_in_cached_response"},
        {"ri": "ACTRIS", "canonical_concept": "gawid_uri", "status": "populated"},
        {"ri": "DEIMS", "canonical_concept": "ignored", "status": "populated"},
    ])
    rows = cov.rows_for_table_a(table_a, {"ICOS": icos_counts, "ACTRIS": actris_counts}).set_index("canonical_concept")
    assert len(rows) == 5
    assert rows.loc["hasAtcId", "change"] == "not_in_cached_response -> populated"
    assert rows.loc["hasName", "change"] == "populated -> populated"
    assert rows.loc["hasOtcId", "widened_fetch_result"] == "absent_from_all_records"
    assert rows.loc["description", "change"] == "not_in_cached_response -> absent_from_all_records"
    assert rows.loc["gawid_uri", "n_records_with_value"] == 2 and rows.loc["gawid_uri", "n_records_total"] == 3
    out = cov.unmatched_paths(table_a, {"ICOS": icos_counts, "ACTRIS": actris_counts})
    assert any(p.endswith("hasEtcId") for p in out["ICOS"]) and not any(p.endswith("hasAtcId") for p in out["ICOS"])


def test_paired_ids_use_same_place_yes_rows_only():
    df = pd.DataFrame([
        {"ri_a": "ACTRIS", "record_id_a": "k1", "ri_b": "eLTER", "record_id_b": "d1", "same_place": "yes"},
        {"ri_a": "ICOS", "record_id_a": "uri1", "ri_b": "eLTER", "record_id_b": "d2", "same_place": "yes"},
        {"ri_a": "eLTER", "record_id_a": "d3", "ri_b": "ICOS", "record_id_b": "uri2", "same_place": "no"},
        {"ri_a": "ACTRIS", "record_id_a": "k2", "ri_b": "eLTER", "record_id_b": "d4", "same_place": ""},
    ])
    assert cov.paired_ids(df) == {"ICOS": {"uri1"}, "ACTRIS": {"k1"}}


def test_a_synthetic_email_value_is_never_written_to_the_path_counts():
    recs = {"s1": {"http://meta.icos-cp.eu/ontologies/cpmeta/hasEmail": ["person@example.invalid"]}}
    flags = {u: {p: any(cov.has_value(o) for o in objs) for p, objs in preds.items()} for u, preds in recs.items()}
    csv = cov.count_paths(flags, set()).to_csv(index=False)
    assert "example.invalid" not in csv and "@" not in csv
