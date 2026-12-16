import json
from pathlib import Path

import httpx
import pytest

from gis.pilot import inputs, run
from ingestion.gis_client import catalog
from ingestion.pilot import Pilot
from resolution.entity_matcher import Claim


def test_sample():
    pilot = Pilot.model_validate_json(Path("config/pilot.json").read_bytes())
    claims = inputs(Path("tests/fixtures/gis/schedules.json"))
    assert len(claims) == 83
    assert {c.project_id for c in claims} == {
        p.project_id for p in pilot.candidates if p.split == "development"
    }
    assert len({(c.state, c.number) for c in claims}) == 83


def test_replay(tmp_path, monkeypatch):
    from datetime import date, datetime

    from ingestion import gis_client

    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            return cls(2026, 12, 16, 8, tzinfo=tz)

    monkeypatch.setattr(gis_client, "datetime", Clock)
    pilot = Pilot.model_validate_json(Path("config/pilot.json").read_bytes())
    claims = [
        Claim.model_validate_json(
            json.dumps(
                dict(
                    project_id=str(p.project_id),
                    state=p.state,
                    label=p.project_name,
                    number="EL123" if p.state == "SA" else "M09/123",
                    status="Active" if p.state == "SA" else "Live",
                    reported_on="2026-06-30",
                    published_on="2026-10-01",
                    document_sha256="a" * 64,
                    page=1,
                )
            )
        )
        for p in pilot.candidates[:2]
    ]

    def handle(req):
        for layer, source in catalog().layers.items():
            if str(req.url).split("?")[0] == source.url:
                if layer in ("sa", "wa"):
                    return httpx.Response(
                        200, content=Path(f"tests/fixtures/gis/{layer}.geojson").read_bytes()
                    )
                from uuid import NAMESPACE_URL, uuid5

                from pyproj import Transformer

                x, y = map(float, req.url.params["geometry"].split(",")[:2])
                transformer = Transformer.from_crs(7844, source.epsg, always_xy=True)
                pt = transformer.transform(x, y)
                geometry = (
                    {"type": "Point", "coordinates": pt}
                    if layer == "port"
                    else {
                        "type": "LineString",
                        "coordinates": [pt, transformer.transform(x + 0.01, y)],
                    }
                )
                return httpx.Response(
                    200,
                    json={
                        "type": "FeatureCollection",
                        "crs": {"properties": {"name": f"EPSG:{source.epsg}"}},
                        "features": [
                            {
                                "type": "Feature",
                                "properties": {
                                    "name": "a",
                                    "feature_name": "b",
                                    "globalid": str(uuid5(NAMESPACE_URL, str(req.url))),
                                    "longitude": x,
                                    "latitude": y,
                                },
                                "geometry": geometry,
                            }
                        ],
                    },
                )
        pytest.fail("Unexpected source")

    with pytest.raises(FileNotFoundError):
        run(pilot, claims, tmp_path)
    result = run(pilot, claims, tmp_path, live=True, transport=httpx.MockTransport(handle))
    assert result == run(pilot, claims, tmp_path)
    assert result["projects"][-1]["missing_reason"] == "SOURCE_UNAVAILABLE"
    assert result["projects"][-1]["missing_detail"] == "NO_SCHEDULE"
    with pytest.raises(ValueError, match="snapshot date"):
        run(pilot, claims, tmp_path, as_of=date(2026, 6, 30))
    assert result["matched"] == 2 and result["uncovered"] == 15
    assert len(result["snapshots"]) == 8
    with pytest.raises(FileExistsError):
        run(pilot, claims, tmp_path, live=True)
    with pytest.raises(ValueError, match="scope"):
        run(pilot, claims[:1] + [claims[1].model_copy(update={"number": "M09/124"})], tmp_path)


def test_missing_claim_fields(tmp_path):
    path = tmp_path / "schedules.json"
    path.write_text('[{"numbers":[]}]')
    with pytest.raises(ValueError):
        inputs(path)
