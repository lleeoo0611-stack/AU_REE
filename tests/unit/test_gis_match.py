import json
from datetime import date
from pathlib import Path
from uuid import uuid4

import pytest

from gis.layers import tenement
from ingestion.pilot import Candidate
from resolution.entity_matcher import Claim, queue_reviews, resolve

DATE = date(2026, 12, 16)
PROJECT = Candidate(
    project_id=uuid4(),
    issuer="OLD",
    project_name="River",
    aliases=["Stream"],
    state="WA",
    development_stage="UNKNOWN",
    source_url="https://example.org/",
    scope="test",
    rank_exclusion="test",
    split="development",
)
ROW = json.loads(Path("tests/fixtures/gis/wa.geojson").read_text())["features"][0]


def claim(number="M09/123", **changes):
    return Claim(
        **(
            dict(
                project_id=PROJECT.project_id,
                label="Stream",
                state="WA",
                number=number,
                status="Live",
                reported_on=date(2026, 6, 30),
                published_on=date(2026, 9, 1),
                document_sha256="a" * 64,
                page=1,
            )
            | changes
        )
    )


def lease(n=123):
    return tenement(
        "WA", ROW | {"properties": ROW["properties"] | {"fmt_tenid": f"M 09/{n}"}}, "v1"
    )


def test_t02_t03():
    leases = [lease(i) for i in range(123, 126)]
    claims = [claim(f"M9/{i}") for i in range(123, 126)]
    result = resolve([PROJECT], claims, leases, DATE)
    assert result == resolve([PROJECT.model_copy(update={"issuer": "NEW"})], claims, leases, DATE)
    assert len({d.tenement_id for d in result}) == 3
    assert all(d.status == "MATCHED" and d.claim.project_id == PROJECT.project_id for d in result)


def test_many_to_many():
    other = PROJECT.model_copy(
        update={"project_id": uuid4(), "project_name": "Hill", "aliases": []}
    )
    rows = resolve(
        [PROJECT, other],
        [claim(), claim(project_id=other.project_id, label="Hill")],
        [lease()],
        DATE,
    )
    assert [d.tenement_id for d in rows] == [lease().tenement_id] * 2


@pytest.mark.parametrize(
    "reason,claims,leases",
    [
        ("NOT_FOUND", [claim("M09/999")], [lease()]),
        ("AMBIGUOUS", [claim()], [lease(), lease()]),
        ("STATUS_CONFLICT", [claim(status="Pending")], [lease()]),
        ("OUTSIDE_PERIOD", [claim()], [lease().model_copy(update={"valid_to": date(2026, 10, 1)})]),
        ("TYPE_CONFLICT", [claim()], [lease().model_copy(update={"tenement_type": "E"})]),
        ("NO_PERIOD", [claim()], [lease().model_copy(update={"valid_from": None})]),
        ("NOT_VISIBLE", [claim(published_on=date(2027, 1, 1))], [lease()]),
        ("STATE_CONFLICT", [claim(state="SA")], [lease()]),
        ("NAME_CONFLICT", [claim(label="Riverr")], [lease()]),
        ("INVALID_NUMBER", [claim("M??")], [lease()]),
        (
            "NOT_GRANTED",
            [claim(status="Pending")],
            [lease().model_copy(update={"tenement_status": "PENDING"})],
        ),
    ],
)
def test_unresolved(reason, claims, leases, tmp_path):
    rows = resolve([PROJECT], claims, leases, DATE)
    d = rows[0]
    assert d.status == "REVIEW_REQUIRED" and d.reason == reason and d.tenement_id is None
    if reason == "NAME_CONFLICT":
        assert PROJECT.project_id in d.suggestions
    path = tmp_path / "review_queue.json"
    queue_reviews(path, rows)
    queue_reviews(path, rows)
    assert len(json.loads(path.read_text())) == 1


def test_location_conflict():
    from schemas.spatial import Point

    relocated = PROJECT.model_copy(
        update={"geometry": Point(type="Point", coordinates=(124.0, -23.0))}
    )
    assert resolve([relocated], [claim()], [lease()], DATE)[0].reason == "LOCATION_CONFLICT"


def test_review_preserves_first_decision(tmp_path):
    path = tmp_path / "queue.json"
    results = resolve([PROJECT], [claim()], [], DATE)
    queue_reviews(path, results)
    reviewed = json.loads(path.read_text())
    reviewed[0]["status"] = "REJECTED"
    path.write_text(json.dumps(reviewed))
    queue_reviews(path, results)
    assert json.loads(path.read_text()) == reviewed


def test_only_complete_unambiguous_tenure_can_displace_history():
    project = PROJECT.model_copy(update={"aliases": ["North–River"]})
    c = claim(label="North-River Project")
    old = lease().model_copy(
        update={
            "valid_from": date(2000, 1, 1),
            "valid_to": date(2002, 1, 1),
            "source_layer_version": "older",
        }
    )
    match = resolve([project], [c], [old, lease()], DATE)[0]
    assert match.status == "MATCHED" and match.source_versions == ["older", "v1"]
    for end in (None, DATE, date(2026, 8, 1)):
        previous = old.model_copy(update={"valid_to": end})
        assert resolve([project], [c], [previous, lease()], DATE)[0].reason == "AMBIGUOUS"
    assert (
        resolve([project], [claim(label="North River")], [lease()], DATE)[0].reason
        == "NAME_CONFLICT"
    )
