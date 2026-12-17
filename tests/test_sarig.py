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
