import json
import sqlite3
from contextlib import closing
from decimal import Decimal

import pytest

from contracts.snapshot import Snapshot
from gis.coverage import attest
from storage.migrations import CURRENT
from test_geopackage import LIMITS, legacy_history
from test_geopackage import repo as repo
from test_geopackage import sample as sample


def review(repo, s, choice="APPROVED"):
    legacy_history(repo, s, choice)


def test_unverified_distances_are_observations_only(repo, sample):
    sample.coverage = []
    review(repo, sample)
    store = repo.publish(sample)
    assert not store.query_projects(**LIMITS)
    with closing(sqlite3.connect(repo.path)) as db:
        assert db.execute("SELECT dist_port_km FROM project_features").fetchone() == (None,)
        assert db.execute(
            "SELECT count(*) FROM infrastructure_distances WHERE coverage_status='PARTIAL' AND eligible_for_mcda=0"
        ).fetchone() == (2,)
        assert db.execute("SELECT version FROM schema_migrations").fetchone() == (CURRENT,)
    before = repo.path.read_bytes()
    assert not repo.migrate()
    assert before == repo.path.read_bytes()


def test_stale_coverage_and_control_windows(repo, sample):
    sample.infrastructure[-1].source_version = "changed"
    with pytest.raises(ValueError, match="coverage"):
        repo.publish(sample)
    sample.sources["WA_port"] = "a" * 64
    with pytest.raises(ValueError, match="control"):
        attest(sample, sample.projects[0].project_id, "PORT", "test", "fixture")


def test_historical_approval_only(repo, sample):
    sample.historical_only = [sample.versions[0].estimate.estimate_set_id]
    review(repo, sample)
    repo.publish(sample)
    assert repo.audit().coverage == Decimal(1)
    assert not repo.query_projects(**LIMITS)


def test_legacy_rejection_and_stale_hash(repo, sample):
    with pytest.raises(ValueError, match="APPROVAL_REQUIRED"):
        repo.publish(sample)
    assert not hasattr(repo, "decide")
    review(repo, sample)
    repo.prior_decisions()[0].candidate_hash = "0" * 64
    with pytest.raises(ValueError, match="APPROVAL_REQUIRED"):
        repo.publish(sample)
    review(repo, sample, "REJECTED")
    with pytest.raises(ValueError, match="APPROVAL_REQUIRED"):
        repo.publish(sample)
    assert len(repo.prior_decisions()) == 2
    review(repo, sample)
    sample.evidence[0].raw_value = "100.000"
    with pytest.raises(ValueError, match="APPROVAL_REQUIRED"):
        repo.publish(sample)
    assert not repo.path.exists()


def test_future_schema_refused(repo, sample):
    review(repo, sample)
    repo.publish(sample)
    with closing(sqlite3.connect(repo.path)) as db, db:
        db.execute("UPDATE schema_migrations SET version=999")
    before = repo.path.read_bytes()
    with pytest.raises(ValueError, match="schema"):
        repo.migrate()
    assert before == repo.path.read_bytes()


def test_query_jurisdictions(repo, sample):
    sample.projects[0].state = sample.tenements[0].jurisdiction = "SA"
    sample.coverage = [attest(sample, sample.projects[0].project_id, "PORT", "test", "fixture")]
    review(repo, sample)
    repo.publish(sample)
    assert not repo.query_projects(**LIMITS)
    assert len(repo.query_projects(states=frozenset({"SA"}), **LIMITS)) == 1


def test_pipeline_approval_boundary_and_resume(repo, sample, tmp_path):
    from au_ree.cli import main
    from extraction.pipeline import store_layout, store_ocr

    entry = sample.events[0]
    digest = entry.document.sha256
    s = sample.model_copy(deep=True)
    s.coverage = []
    s.events = []
    s.evidence = s.evidence[-1:]
    s.deposits[0].deposit_name = s.evidence[0].raw_value = "Example North"
    est = s.versions.pop().estimate
    est.validation_status = "PENDING"
    job = dict(
        occurrence_id=str(entry.occurrence_id),
        context=dict(
            project="Example",
            deposit="Example North",
            estimate=est.model_dump(mode="json"),
            table_type="MINERAL_RESOURCE",
            oxide_basis="TREO",
        ),
        page_number=1,
        table_id="table1",
        row=1,
    )
    recipe = tmp_path / "recipe.json"
    recipe.write_text(
        json.dumps(
            dict(
                entry=dict(
                    filename="test.pdf",
                    sha256=digest,
                    publication=entry.publication.model_dump(mode="json"),
                ),
                base=s.model_dump(mode="json"),
                jobs=[job],
                coverage=["A"],
            )
        )
    )
    rows = [
        ("Category", "Indicated"),
        ("Tonnes (kt)", "100,000"),
        ("TREO (%)", "1.2"),
        ("Contained TREO (kt)", "1200"),
    ]
    grid = [
        dict(
            text=val,
            column_header=i == 0,
            start_row_offset_idx=i,
            end_row_offset_idx=i + 1,
            start_col_offset_idx=j,
            end_col_offset_idx=j + 1,
        )
        for j, pair in enumerate(rows)
        for i, val in enumerate(pair)
    ]
    layout = dict(
        origin={"binary_hash": int(digest[-16:], 16)},
        pages={"1": dict(page_no=1, size={"width": 100, "height": 200})},
        texts=[],
        pictures=[],
        tables=[
            dict(
                self_ref="table1",
                prov=[dict(page_no=1, bbox=dict(l=0, t=0, r=100, b=120, coord_origin="TOPLEFT"))],
                data=dict(num_rows=2, num_cols=4, table_cells=grid),
            )
        ],
    )
    store_layout(tmp_path / digest, layout, digest, 1)
    store_ocr(tmp_path / digest, digest, {})
    out = tmp_path / "candidate.json"
    common = ["--root", str(tmp_path)]
    args = [
        "pipeline",
        "run",
        *common,
        "--recipe",
        str(recipe),
        "--directory",
        str(tmp_path),
        "--run",
        str(tmp_path),
        "--output",
        str(out),
        "--offline",
    ]
    main(args)
    before = out.read_bytes()
    main(args)
    assert out.read_bytes() == before
    candidate = Snapshot.model_validate_json(before)
    assert candidate.versions[0].rows[0].validation_status == "VALIDATED"
    assert not repo.path.exists()
    target = [*common, "--candidate", str(out)]
    main(["validate", *target])
    with pytest.raises(ValueError, match="UNVERIFIED_EXTRACTION"):
        main(["publish", *target, "--run", str(tmp_path)])
    assert not repo.path.exists()
    main(["review", *target])
    assert not hasattr(repo, "decide")
    assert repo.queue.path.is_file()


def test_legacy_migration_with_rollback(repo, monkeypatch):
    from uuid import NAMESPACE_URL, uuid5

    from graph.networkx_store import NetworkXStore
    from storage.geopackage import checksum
    from test_geopackage import AT

    s = Snapshot(as_of=AT)
    repo.publish(s)
    old_id = uuid5(NAMESPACE_URL, "ree:v3.1:" + s.legacy_digest)
    # Recreate legacy database layout in a temporary synthetic database only.
    with closing(sqlite3.connect(repo.path)) as db, db:
        db.row_factory = sqlite3.Row
        for name in ("schema_migrations", "review_decisions"):
            db.execute(f"DROP TABLE {name}")
            db.execute("DELETE FROM gpkg_contents WHERE table_name=?", (name,))
        for name in ("coverage", "historical_only"):
            db.execute(f"ALTER TABLE snapshot_metadata DROP COLUMN {name}")
        for name in ("coverage_status", "eligible_for_mcda"):
            db.execute(f"ALTER TABLE infrastructure_distances DROP COLUMN {name}")
        db.execute(
            "UPDATE snapshot_metadata SET source_hash=?,snapshot_id=?",
            (s.legacy_digest, str(old_id)),
        )
        db.execute("UPDATE snapshot_metadata SET content_hash=?", (checksum(db),))
    legacy = repo.path.read_bytes()
    with monkeypatch.context() as m:

        def interrupt(*args):
            raise RuntimeError("halt")

        m.setattr(NetworkXStore, "rebuild", interrupt)
        with pytest.raises(RuntimeError, match="halt"):
            repo.migrate()
    assert repo.path.read_bytes() == legacy
    assert repo.migrate() and not repo.migrate()
    assert repo.load(old_id) == repo.load() == s
    assert (repo.archive / f"{old_id}.gpkg").read_bytes() == legacy


def test_untrusted_graph_distance_cannot_be_enabled(repo, sample):
    from storage.geopackage import read

    sample.coverage = []
    review(repo, sample)
    graph = repo.publish(sample)
    with closing(sqlite3.connect(repo.path)) as db:
        db.row_factory = sqlite3.Row
        _, spatial = read(db)
    for row in spatial["infrastructure_distances"]:
        row.update(coverage_status="VERIFIED", eligible_for_mcda=1)
    with pytest.raises(ValueError, match="coverage"):
        graph.rebuild(sample, spatial)
    assert not graph.query_projects(**LIMITS)


def test_pending_input_queued_via_cli(repo, sample, tmp_path):
    from au_ree.cli import main

    sample.versions[0].rows[0].validation_status = "PENDING"
    path = tmp_path / "pending.json"
    path.write_text(sample.model_dump_json())
    with pytest.raises(ValueError):
        main(["publish", "--root", str(tmp_path), "--candidate", str(path)])
    assert not repo.path.exists()
    assert repo.queue.path.exists()


def test_benchmark_smoke():
    from au_ree.benchmark import benchmark

    result = benchmark(2, 1)
    assert result["projects"] == 2
    assert result["nodes"] == 6
    assert result["bytes"] > 0


def test_version_cli_preserves_historical_and_document_ids(repo, sample, capsys):
    from au_ree.cli import main

    e = sample.versions[0].estimate
    sample.historical_only = [e.estimate_set_id]
    review(repo, sample)
    repo.publish(sample)
    before = repo.path.read_bytes()
    main(["versions", "--root", str(repo.root)])
    report = json.loads(capsys.readouterr().out)
    assert report["snapshot_id"] == str(sample.snapshot_id)
    [entry] = report["versions"]
    assert entry["document_id"] == str(e.document_id)
    assert entry["disposition"] == "HISTORICAL_ONLY" and not entry["included_rows"]
    assert repo.path.read_bytes() == before
