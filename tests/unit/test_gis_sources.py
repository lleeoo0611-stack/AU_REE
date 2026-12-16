import json
from pathlib import Path

import httpx
import pytest

from ingestion.gis_client import catalog, fetch, query, read_features, replay

DATA = Path("tests/fixtures/gis/wa.geojson").read_bytes()


def test_wa_roundtrip(tmp_path):
    source = catalog().layers["wa"]
    params = query("wa", titles=["M 09/123"])

    def respond(request):
        assert request.url.params["where"] == "fmt_tenid IN ('M 09/123')"
        return httpx.Response(200, content=DATA)

    with httpx.Client(transport=httpx.MockTransport(respond)) as client:
        with pytest.raises(PermissionError):
            fetch(client, source, params, tmp_path)
        snap = fetch(client, source, params, tmp_path, live=True)
    assert replay(snap, tmp_path)[0]["properties"]["fmt_tenid"] == "M 09/123"
    (tmp_path / f"{snap.sha256}.geojson").write_bytes(DATA + b" ")
    with pytest.raises(ValueError, match="hash"):
        replay(snap, tmp_path)


def test_scope():
    assert query("sa", titles=["EL 6509"])["CQL_FILTER"] == "tenement_number IN (6509)"
    assert query("rail", bbox="114,-29,115,-28")["outSR"] == "3857"
    for k in ("wa", "sa"):
        with pytest.raises(ValueError):
            query(k, titles=["EL 123' OR 1=1"])
    with pytest.raises(ValueError):
        query("rail", bbox="114,-29,115")
    with pytest.raises(ValueError):
        query("port")


@pytest.mark.parametrize(
    "patch",
    [
        {"exceededTransferLimit": True},
        {"properties": {"exceededTransferLimit": True}},
        {"numberMatched": 2},
        {"crs": None},
        {"features": []},
        {"error": {"message": "refused"}},
    ],
)
def test_refuse_partial(patch):
    with pytest.raises(ValueError):
        read_features(json.dumps(json.loads(DATA) | patch).encode(), 7844)


def test_no_relabel():
    with pytest.raises(ValueError):
        read_features(DATA, 3857)


def test_deny_misconfigured_sources(tmp_path):
    original = Path("config/data_sources.yaml").read_text()
    path = tmp_path / "data_sources.yaml"
    for modified in (
        original.replace("CC BY 4.0", "UNKNOWN"),
        original.replace("epsg: 7844", "epsg: 9999"),
        original.replace("layers:", "layers: {}\nlayers:"),
    ):
        path.write_text(modified)
        with pytest.raises(ValueError):
            catalog(path)
