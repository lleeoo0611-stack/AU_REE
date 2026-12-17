import pytest

from au_ree.research_audit import page_signals, research_sources
from ingestion.national_roster import load_roster
from ingestion.registry import Registry


@pytest.fixture
def roster():
    return load_roster()


def test_resource_screen_requires_unique_project_on_page(roster):
    m = {p.name: p.project_id for p in roster.projects}
    ids = {m["Goschen"], m["Goschen Central"]}
    row = "Measured Mineral Resource of 15 Mt at 1100 ppm TREO"
    signals = page_signals(
        ["Goschen Central\n" + row, "Goschen and Nowie\n" + row, "Goschen\n" + row, row],
        ids,
        roster,
    )
    assert [(s["page"], s["project_id"], s["status"]) for s in signals] == [
        (1, None, "AMBIGUOUS_PROJECT"),
        (2, None, "AMBIGUOUS_PROJECT"),
        (3, str(m["Goschen"]), "LITERAL_ONLY"),
        (4, None, "NO_UNIQUE_LINK"),
    ]
    assert not page_signals(["Goschen measured 15 Mt at 100 ppm U"], ids, roster)
    assert page_signals(["Nowie\n" + row], ids, roster)[0]["project_id"] is None


def test_mentions_are_not_mass_validation(roster):
    p = next(p for p in roster.projects if p.name == "Goschen")
    rows = page_signals(
        ["Goschen Mineral Resources Measured tonnage (Mt) TREO ppm"], {p.project_id}, roster
    )
    assert rows[0]["status"] == "MENTION_ONLY"
    assert rows[0]["page"] == 1


def test_research_sources_do_not_open_reserved_or_unlinked_docs(roster, tmp_path, monkeypatch):
    from types import SimpleNamespace as Object

    reg = Registry(tmp_path)
    pub = Object(
        published_at=Object(date=lambda: roster.as_of), source_url="https://example.org/report.pdf"
    )
    receipt = Object(document=Object(sha256="0" * 64), publication=pub)
    monkeypatch.setattr(reg, "current_research", lambda: [(receipt, "", [])])
    assert not research_sources(reg, roster)
    monkeypatch.setattr(reg, "current_research", lambda: [(receipt, "", roster.reserved[:1])])
    with pytest.raises(ValueError, match="Ineligible"):
        research_sources(reg, roster)


def test_frozen_cross_state_replay(roster):
    import csv
    import json
    from hashlib import sha256
    from pathlib import Path
    from uuid import UUID

    from pydantic import TypeAdapter

    from gis.national import load_plan
    from ingestion.issuer_releases import Release

    folder = Path("tests/evaluation")
    manifest = TypeAdapter(list[Release]).validate_json(
        (folder / "issuer_releases.json").read_bytes()
    )
    assert len({r.uid for r in manifest}) == len(manifest) == 9
    assert len({r.sha256 for r in manifest if r.kind != "EXISTING"}) == 8
    controls = json.loads((folder / "research_controls.json").read_bytes())
    for name, digest in controls["inputs"].items():
        path = folder / name if (folder / name).is_file() else Path("config") / name
        assert sha256(path.read_bytes()).hexdigest() == digest
    assert not controls["eligible_for_mcda"]
    assert controls["pilot_nearest_agree"] == 17
    assert controls["documents_scanned"] == 169 and controls["pages"] == 7184
    assert sum(controls["signals"].values()) == 267
    assert controls["title_status"] == {
        "IN_TERM": 27,
        "NO_MATCH": 1,
        "HOLDER_CONFLICT": 1,
        "DATE_CONFLICT": 1,
    }
    assert sum(len(c.titles) for c in load_plan().claims) == sum(controls["title_status"].values())

    def read(name):
        with (folder / name).open() as f:
            records = list(csv.DictReader(f))
        result = {UUID(row["project_id"]): row for row in records}
        assert result.keys() == roster.index.keys() and len(records) == len(result)
        return result

    rows = read("cross_state_gaps.csv")
    original = read("national_gaps.csv")
    additions = {(pid, r.sha256) for r in manifest for pid in r.pages}
    assert len(additions) == 12
    for pid, row in rows.items():
        assert int(row["documents"]) == int(original[pid]["documents"]) + sum(
            k == pid for k, h in additions
        )
        assert int(row["candidate_pages"]) == sum(
            int(row[k]) for k in ("mention_only", "literal_only", "mass_checked", "conflict")
        )
        assert bool(row["origin"]) != bool(row["spatial_gap"])
        if pid in roster.reserved:
            assert row["spatial_gap"] == row["discovery_gap"] == "RESERVED"
            assert row["candidate_pages"] == row["documents"] == "0"
    assert sum(int(r["documents"]) for r in rows.values()) == 222
    assert sum(bool(r["origin"]) for r in rows.values()) == 29
    assert (
        sum(int(r["mass_checked"]) for r in rows.values()) == controls["signals"]["MASS_PASS"] == 8
    )
    assert sum(r["area_gap"] == "INVALID_PROJECTED_GEOMETRY" for r in rows.values()) == 3
