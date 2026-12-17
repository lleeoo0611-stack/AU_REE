import json
from hashlib import sha256

import httpx
import pytest

from ingestion.sarig import main, records, replay, search, title_service

WFS = "https://services.sarig.sa.gov.au/vector/mineral_tenements/wfs"
ENTRY = {
    "id": "info",
    "name": "mineral-exploration-production-tenements",
    "title": "Tenements SA",
    "organization": {"name": "department-for-energy-and-mining"},
    "notes": "Mineral and opal",
    "metadata_modified": "2025-03-01",
    "license_url": "http://creativecommons.org/licenses/by/4.0/",
    "resources": [{"url": WFS + "?service=wfs&request=GetCapabilities"}],
}


def response(items):
    return json.dumps({"success": True, "result": {"count": len(items), "results": items}}).encode()


def test_official_service_match_and_bound_cache(tmp_path):
    def answer(request):
        assert request.url.host == "data.sa.gov.au" and request.url.params["q"] == "sarig"
        return httpx.Response(200, content=response([ENTRY]))

    with httpx.Client(transport=httpx.MockTransport(answer)) as client:
        digest = search(client, tmp_path)
    [record] = replay(tmp_path, digest)
    assert title_service(record) == WFS and record.id == "info"
    assert record.license == ENTRY["license_url"] and record.modified == ENTRY["metadata_modified"]
    main(
        [
            "--directory",
            str(tmp_path),
            "--sha256",
            digest,
            "--query",
            "opal",
            "--output",
            str(tmp_path / "leads.json"),
        ]
    )
    assert len(json.loads((tmp_path / "leads.json").read_text())["matches"]) == 1
    (tmp_path / digest).write_bytes(b"{}")
    with pytest.raises(ValueError, match="digest"):
        replay(tmp_path, digest)


def test_iso_metadata_import_only_no_permission_inference(tmp_path):
    xml = b'<mdb:MD_Metadata xmlns:mdb="http://standards.iso.org/iso/19115/-3/mdb/2.0"><metadataIdentifier><code>SA-01</code></metadataIdentifier><identificationInfo><title>Clay REE</title><abstract>Drilling</abstract></identificationInfo><CI_OnlineResource><linkage><URL>https://pid.sarig.sa.gov.au/example</URL></linkage></CI_OnlineResource></mdb:MD_Metadata>'
    [item] = records(xml)
    assert item.title == "Clay REE" and item.id == "SA-01" and not item.license
    assert title_service(item) is None and len(item.links) == 1
    path = tmp_path / "export.xml"
    path.write_bytes(xml)
    main(
        [
            "--directory",
            str(tmp_path),
            "--import-file",
            str(path),
            "--output",
            str(tmp_path / "out"),
        ]
    )
    assert (tmp_path / sha256(xml).hexdigest()).read_bytes() == xml


@pytest.mark.parametrize(
    "bad",
    [
        b"<!DOCTYPE a><a/>",
        b"<html></html>",
        response([ENTRY, ENTRY]),
        b'{"success":true,"result":{"count":1,"results":[]}}',
    ],
)
def test_sarig_malformed_or_partial_inventory(bad):
    with pytest.raises(ValueError):
        records(bad)


@pytest.mark.parametrize(
    "change",
    [
        {"resources": [{"url": WFS + ".invalid"}]},
        {"license_url": None},
        {"name": "unrelated"},
        {"organization": {"name": "unrelated"}},
    ],
)
def test_no_auto_adoption_from_untrusted_records(change):
    assert not any(title_service(item) for item in records(response([ENTRY | change])))


def test_sarig_ckan_uses_official_service_and_preserves_paging(tmp_path):
    from ingestion.sarig import catalogue_search

    entry = dict(
        ENTRY,
        name="mesac1",
        record_no="mesac1",
        tenement=["EL 123"],
        private=False,
        state="active",
        abstract="Clay deposit",
        publication_date="01/04/2000",
        resources=[dict(id="asset", url="https://example.org/doc.pdf")],
    )

    def answer(request):
        assert (
            request.url.host == "catalog.sarig.sa.gov.au"
            and request.url.path == "/api/3/action/package_search"
        )
        assert request.url.params["q"] == '"clay"' and request.url.params["start"] == "1"
        assert (
            request.url.params["sort"] == "name asc" and "AU-REE" in request.headers["User-Agent"]
        )
        return httpx.Response(
            200, json={"success": True, "result": {"count": 2, "results": [entry]}}
        )

    with httpx.Client(transport=httpx.MockTransport(answer)) as client:
        digest = catalogue_search(client, tmp_path, "clay", 1)
    [record] = replay(tmp_path, digest)
    assert record.tenements == ("EL 123",) and record.record_no == "mesac1"
    assert record.source == "SARIG_CKAN" and record.abstract == "Clay deposit"
    assert record.links == ("https://example.org/doc.pdf",) and not title_service(record)
    target = tmp_path / "matches"
    main(["--sha256", digest, "--directory", str(tmp_path), "--output", str(target)])
    output = json.loads(target.read_bytes())
    assert output["page"] == dict(term="clay", start=1, count=2, next_start=None)
    assert output["discovery_only"]


@pytest.mark.parametrize(
    "change", [{"private": True}, {"state": "deleted"}, {"organization": {}}, {"tenement": "EL 1"}]
)
def test_sarig_refuses_unconfirmed_authority_or_malformed_rights(tmp_path, change):
    from ingestion.sarig import catalogue_search

    entry = dict(ENTRY, private=False, state="active", tenement=[]) | change
    with (
        httpx.Client(
            transport=httpx.MockTransport(
                lambda req: httpx.Response(200, content=response([entry]))
            )
        ) as client,
        pytest.raises(ValueError),
    ):
        catalogue_search(client, tmp_path, "ree", 0)
    assert not list(tmp_path.iterdir())


def test_catalogue_windows_cover_the_sa_pilot_and_do_not_assume_title_matches():
    from pathlib import Path

    from ingestion.intake import read_json
    from ingestion.sarig import PAGE_SIZE

    inventory = read_json(Path(__file__).with_name("evaluation") / "sarig_search.json")
    assert set(inventory) == {
        p["project_name"]
        for p in read_json(Path("config/pilot.json"))["candidates"]
        if p["state"] == "SA"
    }
    evidence = set()
    for term in inventory.values():
        start = 0
        for page in term["pages"]:
            assert page["start"] == start and 0 < page["records"] <= PAGE_SIZE
            assert 0 <= page["title_hits"] <= page["records"]
            assert 0 <= page["with_tenement"] <= page["records"]
            start += page["records"]
            assert len(bytes.fromhex(page["sha256"])) == 32 and page["sha256"] not in evidence
            evidence.add(page["sha256"])
        assert start == term["unique"] == term["total"]


def test_live_window_announces_partial_results(tmp_path):
    from ingestion.sarig import PAGE_SIZE, catalogue_search

    batch = [dict(ENTRY, id=str(i), state="active", private=False) for i in range(PAGE_SIZE)]
    payload = {"success": True, "result": {"count": PAGE_SIZE + 2, "results": batch}}
    with httpx.Client(
        transport=httpx.MockTransport(lambda _: httpx.Response(200, json=payload))
    ) as client:
        digest = catalogue_search(client, tmp_path, "rare earth")
    target = tmp_path / "next"
    main(["--directory", str(tmp_path), "--sha256", digest, "--output", str(target)])
    assert json.loads(target.read_bytes())["page"]["next_start"] == PAGE_SIZE
