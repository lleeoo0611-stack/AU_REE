"""Stable identifiers, source evidence and holdout isolation across jurisdictions."""

from uuid import UUID

import pytest
from pydantic import ValidationError

from ingestion.intake import read_json
from ingestion.national_roster import CONFIG, ROSTER, STATES, NationalRoster, load_roster


def test_real_roster_preserves_all_pilot_ids_and_allows_coverage_gaps():
    roster = load_roster()
    assert set(roster.authorities) == set(STATES)
    pilot = read_json(CONFIG / "pilot.json")["candidates"]
    assert len(pilot) == 17 and len(roster.projects) >= 50
    assert sum(p.scope == "PROJECT" for p in roster.projects) >= 50
    for old in pilot:
        project = roster.index[UUID(old["project_id"])]
        assert (project.name, project.state, project.issuer) == (
            old["project_name"],
            old["state"],
            old["issuer"],
        )
    assert all(p.evidence and p.key for p in roster.projects)
    assert {p.state for p in roster.projects} >= {"NT", "NSW", "VIC", "WA", "SA", "QLD", "TAS"}
    assert any(p.geology == "UNKNOWN" for p in roster.projects)
    assert len(roster.reserved) >= 15
    assert all(roster.index[i].state in STATES for i in roster.reserved)


@pytest.mark.parametrize(
    "fault",
    [
        "evidence",
        "identity",
        "alias",
        "state",
        "issuer",
        "family",
        "date",
        "organization",
        "link",
        "key",
    ],
)
def test_invalid_identity_evidence_or_split_is_refused(fault):
    v = read_json(ROSTER)
    a = v["projects"][0]
    b = next(row for row in v["projects"][1:] if row["state"] == a["state"])
    h = next(r for r in v["projects"] if r["project_id"] in v["reserved"])
    if fault == "evidence":
        a["evidence"] = []
    if fault == "identity":
        a["project_id"] = b["project_id"]
    if fault == "alias":
        a["aliases"] = [b["name"].upper() + " project"]
    if fault == "state":
        a["state"] = "AU"
    if fault == "issuer":
        h["issuer"] = a["issuer"]
    if fault == "family":
        h["family"] = a["family"]
    if fault == "date":
        a["history"][0].update(start="2025-12-01", end="2020-01-01")
    if fault == "organization":
        a["history"][0]["kind"] = "AUTO"
    if fault == "key":
        a["key"] = "gswa/ "
    if fault == "link":
        a["evidence"][0]["source"] = "fake"
    import json

    with pytest.raises(ValidationError):
        NationalRoster.model_validate_json(json.dumps(v))


def test_reserve_is_bound_to_a_separate_versioned_inventory():
    from ingestion.national_roster import verify_reserve

    roster = load_roster()
    verify_reserve(roster)
    roster.reserved.pop()
    with pytest.raises(ValueError):
        verify_reserve(roster)
