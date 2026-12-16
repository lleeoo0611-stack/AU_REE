"""Synthetic fixtures only. No PDF service, client, credentials or weights."""

from hashlib import sha256

import pytest

from evaluation.vertify_pilot import check_fields, excerpt, seal


def test_page_and_lines():
    assert excerpt("a\nb\fc\nd\ne", 2, 2, 3) == "d\ne"
    with pytest.raises(ValueError):
        excerpt("a", 1, 1, 2)
    with pytest.raises(ValueError):
        excerpt("a", 0, 1, 1)


def test_reference_and_literal_source_required():
    good = {"tonnage_mt": "20", "treo_pct": "0.85", "contained_t": "170,000"}
    case = dict(fields=list(good), reference=seal(good))
    assert check_fields(case, good, "Indicated 20 0.85 170,000") == "MASS_PASS"
    assert check_fields(case, good, "Indicated 201 0.85 170,000") == "SOURCE_CONFLICT"
    assert check_fields(case, dict(good, treo_pct="0.8"), "20 0.8 170,000") == "REFERENCE_MISMATCH"
    bad = dict(good, contained_t="171")
    assert check_fields(dict(case, reference=seal(bad)), bad, "20 0.85 171") == "MASS_CONFLICT"
    assert seal({"a": "b"}) == sha256(b'{"a":"b"}').hexdigest()


def test_cerium_and_candidate_selection():
    from evaluation.vertify_pilot import candidates

    bad = dict(treo_ppm="700", treo_no_ce_ppm="790")
    case = dict(fields=list(bad), target="Indicated only", reference=seal(bad))
    assert check_fields(case, bad, "700 790") == "TREO_CONFLICT"
    assert candidates(case, "Total 200 400\nIndicated 77 1,234.00") == ["77", "1,234.00"]
    assert (
        check_fields(dict(fields=["n"], reference=seal({"n": "200"})), {"n": "200"}, "1,200")
        == "SOURCE_CONFLICT"
    )


def test_pilot_links_and_scope():
    import json
    from pathlib import Path

    from evaluation.vertify_pilot_gis import CONFIG, LOCK

    projects = json.loads(CONFIG.read_bytes())["projects"]
    original = json.loads(Path("config/pilot.json").read_bytes())["candidates"]
    observations = json.loads(LOCK.with_name("pilot_observations.json").read_bytes())
    assert len(projects) == len({p["project_id"] for p in projects}) == 17
    assert observations["use"] == "OBSERVATION_ONLY"
    for case, old, obs in zip(projects, original, observations["projects"], strict=True):
        assert case["project_id"] == old["project_id"] == obs["project_id"]
        assert not case["independent_holdout"] and case["exclusion"]
        ids = case["claim"]["ids"]
        assert len(ids) == len(set(ids)) and set(ids) == set(obs["titles"])
        assert (
            case["url"].startswith("https://") and len(bytes.fromhex(case["document_sha256"])) == 32
        )
        assert case["page"] > 0 and 0 < case["lines"][0] <= case["lines"][1]
        if "IN_TERM" in obs["titles"].values():
            assert set(obs["nearest"]) == {"port", "rail", "grid"}
            assert all(float(d["km"]) >= 0 for d in obs["nearest"].values())
        else:
            assert obs["nearest"] is None and obs["missing_reason"]


def test_unverified_and_proxy_titles():
    from datetime import date

    from shapely.geometry import Point, box

    from gis.research import resolve

    at = date(2026, 12, 16)
    p = dict(
        tenement_status="Active",
        tenement_start_date="2025-01-01Z",
        tenement_expiry_date="2026-01-01Z",
    )
    titles = {"EL1": dict(properties=p, geometry=box(115, -32, 116, -31).__geo_interface__)}
    claim = dict(ids=["EL1", "EL2"], site="abc")
    assert resolve(claim, titles, {}, at) == ({"EL1": "DATE_CONFLICT", "EL2": "NO_MATCH"}, None)
    p["tenement_expiry_date"] = "2028-12-31Z"
    with pytest.raises(ValueError, match="outside"):
        resolve(claim, titles, {"abc": Point(110, -34)}, at)
    site = Point(115.1, -31.5)
    assert resolve(claim, titles, {"abc": site}, at)[1] == site


def test_service_integrity(tmp_path):
    import json

    from shapely.geometry import Point

    from evaluation.vertify_pilot_gis import layer

    lock = {}

    def put(key, data):
        raw = json.dumps(data).encode()
        (tmp_path / (key + ".json")).write_bytes(raw)
        lock[key] = dict(sha256=sha256(raw).hexdigest())

    put("port-ids", dict(objectIds=[3, 7]))
    doc = dict(
        crs=dict(properties=dict(name="EPSG:7844")),
        features=[dict(properties=dict(objectid=3), geometry=Point(115, -32).__geo_interface__)],
    )
    put("port0", doc)
    with pytest.raises(ValueError, match="Incomplete"):
        layer(tmp_path, lock, "port")
    put("port-ids", dict(objectIds=[3]))
    assert list(layer(tmp_path, lock, "port")) == [3]
    doc["crs"]["properties"]["name"] = "EPSG:3857"
    put("port0", doc)
    with pytest.raises(ValueError, match="Invalid"):
        layer(tmp_path, lock, "port")
    (tmp_path / "port0.json").write_text("{}")
    with pytest.raises(ValueError, match="Changed"):
        layer(tmp_path, lock, "port")


def test_external_data_minimization_and_exactness():
    from evaluation.vertify_public_titles import compare, public_fields

    first = public_fields(dict(fmt_tenid="E 80/0123", tenstatus="LIVE", holder="secret"))
    second = public_fields(
        dict(tenement_label="EL 3333", tenement_status="Active", operators="secret")
    )
    assert "secret" not in str([first, second])
    rows = [dict(id="E80/123", status="LIVE"), dict(id="EL3333", status="Active")]
    assert compare(rows, [first, second]) == ["E80/123", "EL3333"]
    assert compare(rows[::-1], [first, second]) == []
    assert compare(rows[:1], [first, second]) == []


def test_cannot_relabel_a_failed_extraction():
    from evaluation.summarize_pilot import verify_record

    fields = {"tonnage_mt": "20"}
    case = dict(
        document_sha256="a" * 64,
        project_id="project",
        page=5,
        fields=list(fields),
        reference=seal(fields),
    )
    model = {"small": "m"}
    record = dict(
        case,
        model_sha256=seal(model),
        source_sha256=sha256(b"20").hexdigest(),
        fields={"tonnage_mt": "2"},
        status="MASS_PASS",
    )
    with pytest.raises(ValueError, match="result mismatch"):
        verify_record(case, record, "20", model)
    with pytest.raises(ValueError, match="Unexpected"):
        verify_record(case, record, "2", model)
    assert (
        verify_record(case, dict(record, fields=fields, status="LITERAL_ONLY"), "20", model)
        == "LITERAL_ONLY"
    )


def test_recorded_run_matches_pinned_inputs():
    import json
    from collections import Counter

    from evaluation.vertify_pilot_gis import CONFIG, LOCK

    audit = json.loads(LOCK.with_name("pilot_metrics.json").read_bytes())
    assert audit["manifest_sha256"] == sha256(CONFIG.read_bytes()).hexdigest()
    assert audit["layers_sha256"] == sha256(LOCK.read_bytes()).hexdigest()
    assert [row["project_id"] for row in audit["windows"]] == [
        case["project_id"] for case in json.loads(CONFIG.read_bytes())["projects"]
    ]
    for k in ("baseline", "constrained"):
        assert Counter(row[k] for row in audit["windows"]) == audit["summary"][k]
    assert all(
        set(row) == {"project_id", "source_sha256", "baseline", "constrained"}
        for row in audit["windows"]
    )
    public = audit["public_titles"]
    assert sum(r["matches"] for r in public["requests"]) == public["after_retry"]
    assert public["first_pass"] <= public["after_retry"] <= public["records"]
