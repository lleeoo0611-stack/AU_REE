import json
from hashlib import sha256

import pytest

from ingestion.sarig import AGENCY, CATALOGUE
from resolution.catalogue_replay import catalogue_snapshot, load_leases


def snapshot(tmp_path, term, title="Alpha"):
    row = dict(
        private=False,
        state="active",
        organization=dict(name=AGENCY),
        id="key",
        name="report",
        title=title,
        resources=[dict(id="res", format="PDF", url="https://example.org/a.pdf")],
    )
    body = json.dumps(dict(success=True, result=dict(count=1, results=[row])))
    data = json.dumps(dict(endpoint=CATALOGUE, term=term, start=0, response=body)).encode()
    digest = sha256(data).hexdigest()
    (tmp_path / digest).write_bytes(data)
    return dict(total=1, unique=1, pages=[dict(sha256=digest, records=1, start=0)])


def test_repeated_search_lead_preserves_both_provenances(tmp_path):
    manifest = {k: snapshot(tmp_path, k) for k in ["Alpha", "Beta"]}
    records = catalogue_snapshot(tmp_path, manifest)
    assert len(records) == 1
    item = records["key"]
    assert sorted(item.origins) == ["Alpha", "Beta"]
    assert item.record.resources[0].id == "res"
    manifest["Beta"] = snapshot(tmp_path, "Beta", "Changed")
    with pytest.raises(ValueError, match="conflicting"):
        catalogue_snapshot(tmp_path, manifest)


@pytest.mark.parametrize("fault", ["start", "missing", "hash", "switched", "duplicate", "total"])
def test_missing_or_changed_page_fails_closed(tmp_path, fault):
    item = snapshot(tmp_path, "Alpha")
    if fault == "start":
        item["pages"][0]["start"] = 3
    if fault == "total":
        item["total"] = 3
    if fault == "hash":
        (tmp_path / item["pages"][0]["sha256"]).write_bytes(b"{}")
    if fault == "missing":
        item["pages"].clear()
    if fault == "duplicate":
        item["pages"] *= 2
    with pytest.raises(ValueError):
        catalogue_snapshot(tmp_path, {"Other" if fault == "switched" else "Alpha": item})


def test_layer_control_rejects_crs_loss_truncation_and_wrong_hash(tmp_path):
    path = tmp_path / "sa.json"
    data = dict(
        numberMatched=1,
        numberReturned=0,
        features=[],
        crs=dict(properties=dict(name="urn:ogc:def:crs:EPSG::7844")),
    )
    for fault in ["partial", "crs", "digest"]:
        if fault == "crs":
            data["numberMatched"] = 0
            data["crs"]["properties"]["name"] = "EPSG:4326"
        path.write_text(json.dumps(data))
        with pytest.raises(ValueError):
            load_leases(
                path,
                "0" * 64 if fault == "digest" else sha256(path.read_bytes()).hexdigest(),
                set(),
            )
