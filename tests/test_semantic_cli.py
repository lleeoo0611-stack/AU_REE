"""Read-only trial against the existing synthetic registered PDF and layout cache."""

import json
from datetime import date
from types import SimpleNamespace

import pytest

from au_ree.cli import main
from ingestion.registry import Publication, Registry
from test_batch_pipeline import document
from test_geopackage import sample as sample


def test_list_then_map_one_bound_table_without_touching_the_ledger(
    tmp_path, sample, monkeypatch, capsys
):
    from au_ree import semantic_audit

    root = tmp_path / "index"
    entry = document(tmp_path, sample, 0, external=False)["entry"]
    registry = Registry(root)
    receipt = registry.register(
        tmp_path,
        entry["filename"],
        Publication.model_validate_json(json.dumps(entry["publication"])),
    )
    project = sample.projects[0].project_id
    registry.link_research(receipt.occurrence_id, [project], json.dumps({"fixture": "synthetic"}))
    roster = SimpleNamespace(
        index={project: None}, reserved=[], as_of=date.max, protected_sources=(set(), set())
    )
    monkeypatch.setattr(semantic_audit, "load_roster", lambda: roster)
    ledger = root / "intake.sqlite"
    original = ledger.read_bytes()
    args = [
        "semantic",
        "--root",
        str(root),
        "--run",
        str(tmp_path),
        "--occurrence-id",
        str(receipt.occurrence_id),
    ]
    main(args)
    inventory = json.loads(capsys.readouterr().out)
    [source] = inventory["tables"]
    key = source["source_id"]
    assert "1200" not in str({k: v for k, v in source.items() if k != "source_id"})
    with pytest.raises(ValueError, match="SOURCE"):
        main([*args, "--source-id", "0" * 64])
    request = [*args, "--source-id", key]
    with pytest.raises(PermissionError):
        main([*request, "--mode", "live"])
    empty = dict(status="UNRESOLVED", quote=None, evidence_ids=[])
    response = dict(
        source_id=key,
        status="UNRESOLVED",
        table_type="UNKNOWN",
        table_evidence=[],
        project=empty,
        deposit=empty,
        scenario=empty,
        cutoff=empty,
        effective_date=empty,
        grade=dict(
            material="UNKNOWN",
            measurement="UNKNOWN",
            method="UNKNOWN",
            cerium="UNSPECIFIED",
            yttrium="UNSPECIFIED",
            scandium="UNSPECIFIED",
            evidence_ids=[],
        ),
        contained_status="UNRESOLVED",
        columns=[],
        rows=[],
    )
    fixtures = tmp_path / "tables"
    fixtures.mkdir()
    (fixtures / f"{key}.json").write_text(json.dumps(response))
    main([*request, "--fixtures", str(tmp_path)])
    result = json.loads(capsys.readouterr().out)
    assert result["status"] == "UNRESOLVED" and result["readings"] == 0
    assert result["trace"]["mode"] == "mock" and not result["publishable"]
    assert ledger.read_bytes() == original and not list(root.rglob("*.gpkg"))
    roster.reserved = [project]
    with pytest.raises(ValueError, match="Ineligible"):
        main(request)
