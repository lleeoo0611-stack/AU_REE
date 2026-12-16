import json
from pathlib import Path

import pytest

from ingestion.pilot import Pilot

SOURCE = Path("config/pilot.json")


def test_kpi18_pilot():
    pilot = Pilot.model_validate_json(SOURCE.read_bytes())
    assert 15 <= len(pilot.candidates) <= 20
    assert {p.state for p in pilot.candidates} == {"WA", "SA"}
    assert all(p.rank_exclusion for p in pilot.candidates)


@pytest.mark.parametrize("problem", ["duplicate", "small", "issuer_leak", "state", "url"])
def test_bad_manifest(problem):
    data = json.loads(SOURCE.read_bytes())
    projects = data["candidates"]
    match problem:
        case "duplicate":
            projects.append(projects[0])
        case "small":
            del projects[14:]
        case "issuer_leak":
            projects[2]["split"] = "validation"
        case "state":
            for p in projects:
                p["state"] = "WA"
        case "url":
            projects[0]["source_url"] = "file:///tmp/file"
    with pytest.raises(ValueError):
        Pilot.model_validate_json(json.dumps(data))
