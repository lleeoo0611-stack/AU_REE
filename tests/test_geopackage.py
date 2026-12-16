"""Full publication gate with synthetic, registered sources only."""

import json
import sqlite3
from contextlib import closing
from datetime import datetime, timedelta
from decimal import Decimal as D
from pathlib import Path
from uuid import UUID, uuid4, uuid5

import pytest
from pypdf import PdfWriter
from shapely.geometry import LineString, Point, box

from gis.crs import GRS80
from gis.spatial_analyzer import nearest_km, overlap_pct
from graph.networkx_store import NetworkXStore
from ingestion.registry import Publication, Registry
from storage.repository import Repository
from storage.snapshot import Snapshot


def legacy_history(repo, sample, choice="APPROVED"):
    """Simulate archived receipts only in old-schema fixtures, never in production."""
    from storage.approval import ReviewDecision, fingerprint, rules

    history = repo.prior_decisions()
    for version in sample.versions:
        key = version.estimate.estimate_set_id
        history.append(
            ReviewDecision(
                decision_id=uuid4(),
                estimate_set_id=key,
                resources={r.resource_id: r.evidence_ids for r in version.rows},
                reviewer="fixture",
                reason="archived synthetic receipt",
                decision=choice,
                reviewed_at=AT,
                candidate_hash=fingerprint(sample, version),
                rule_version=rules(),
                historical_only=key in sample.historical_only,
            )
        )
    repo.prior_decisions = lambda: list(history)


def authorize_fixture(repo, sample):
    from gis.coverage import attest

    sample.coverage = [
        attest(sample, sample.projects[0].project_id, "PORT", "fixture", "complete synthetic layer")
    ]
    legacy_history(repo, sample)


AT = datetime.fromisoformat("2025-05-01T07:00:00+00:00")
LIMITS = dict(u_limit=D(10), th_limit=D(20))
FIELDS = {
    "tonnage_mt": ("Tonnes", "100.00", "Mt"),
    "treo_ppm": ("TREO", "1000", "ppm"),
    "mreo_ppm": ("MREO", "250.1", "ppm"),
    "u_ppm": ("U", "9", "ppm"),
    "th_ppm": ("Th", "19", "ppm"),
    "contained_treo_kt": ("Contained TREO", "100", "kt"),
}


@pytest.fixture
def sample(tmp_path):
    d = json.loads(Path("tests/fixtures/domain/examples.json").read_text())
    pdf = PdfWriter()
    pdf.add_blank_page(100, 100)
    pdf.write(tmp_path / "test.pdf")
    event = Registry(tmp_path).register(
        tmp_path,
        "test.pdf",
        Publication.model_validate_json(
            json.dumps(
                dict(
                    provider="test",
                    event_key="one",
                    title="example",
                    published_at=AT.isoformat(),
                    source_url="https://example.org",
                    rights=dict(
                        license_status="VERIFIED", basis="synthetic", acquire=True, retain=True
                    ),
                )
            )
        ),
    )
    doc = str(event.document.document_id)
    s = d["EstimateSet"] | dict(
        document_id=doc, is_primary_scenario=True, validation_status="APPROVED"
    )
    p = d["Project"]["project_id"]
    dep = d["Deposit"] | dict(geometry=d["Project"]["geometry"])
    proofs = [
        d["Evidence"]
        | dict(
            document_id=doc,
            field_name=k,
            column_header=h,
            raw_value=v,
            raw_unit=u,
            normalized_value=v,
            normalized_unit=u,
            evidence_id=str(uuid5(UUID(doc), k)),
        )
        for k, (h, v, u) in FIELDS.items()
    ]
    proofs.append(
        d["Evidence"]
        | dict(
            document_id=doc,
            field_name="deposit_name",
            raw_value="D",
            raw_unit=None,
            column_header="Deposit",
        )
    )
    r = (
        d["MineralResource"]
        | {k: v for k, (_, v, _) in FIELDS.items()}
        | dict(
            mreo_definition=["Nd2O3", "Pr6O11"],
            evidence_ids=[e["evidence_id"] for e in proofs[:-1]],
            validation_status="APPROVED",
        )
    )
    lon, lat, _ = GRS80.fwd(121, -28, 90, 200000)
    port = d["Infrastructure"] | dict(
        infrastructure_type="PORT",
        infrastructure_id=str(uuid4()),
        geometry=dict(type="Point", coordinates=[lon, lat]),
    )
    snapshot = Snapshot.model_validate_json(
        json.dumps(
            dict(
                as_of=AT.isoformat(),
                events=[event.model_dump(mode="json")],
                projects=[d["Project"]],
                companies=[d["Company"]],
                deposits=[dep],
                tenements=[d["Tenement"]],
                infrastructure=[d["Infrastructure"], port],
                evidence=proofs,
                versions=[
                    dict(estimate=s, coverage=["A"], rows=[r], table_type="MINERAL_RESOURCE")
                ],
                hosts=[
                    dict(
                        project_id=p, deposit_id=dep["deposit_id"], evidence_ids=dep["evidence_ids"]
                    )
                ],
                owns=[dict(company_id=d["Company"]["company_id"], project_id=p)],
                covers=[
                    dict(
                        project_id=p,
                        tenement_id=d["Tenement"]["tenement_id"],
                        match_method="verified",
                        match_status="VERIFIED",
                    )
                ],
            )
        )
    )

    from gis.coverage import attest

    snapshot.coverage = [
        attest(snapshot, snapshot.projects[0].project_id, "PORT", "fixture", "synthetic")
    ]
    return snapshot


@pytest.fixture
def repo(tmp_path):
    return Repository(tmp_path)


def test_round_trip_kpi06_t18(repo, sample):
    authorize_fixture(repo, sample)
    store = repo.publish(sample)
    assert repo.audit().coverage == 1
    assert repo.audit().resources == 1
    assert repo.audit().covered == 1
    assert repo.load() == sample
    (hit,) = repo.query_projects(**LIMITS)
    assert hit.mreo_ratio == D(".2501") and hit.dist_port_km == 200
    assert hit.tonnage_mt == 100
    rid = sample.versions[0].rows[0].resource_id
    proof = store.neighbors(rid, "SUPPORTED_BY")
    assert len(proof) == 6 and len(store.get_subgraph([rid, *proof])) == 7
    assert store.get_node(rid) == sample.versions[0].rows[0]
    assert store.query_projects(**LIMITS) == [hit]
    assert repo.rebuild().query_projects(**LIMITS) == [hit]
    before = repo.path.read_bytes()
    repo.publish(sample)
    assert repo.path.read_bytes() == before
    with closing(sqlite3.connect(repo.path)) as db:
        assert db.execute("pragma application_id").fetchone() == (0x47504B47,)
        assert db.execute("pragma foreign_key_check").fetchall() == []
        assert db.execute(
            "select count(*) from gpkg_geometry_columns where srs_id=7844"
        ).fetchone() == (4,)
        assert db.execute("select count(*) from resource_evidence").fetchone() == (6,)
        assert db.execute("select tonnage_mt from mineral_resources").fetchone() == ("100.00",)
        assert db.execute("select count(*) from spatial_features").fetchone() == (1,)


@pytest.mark.parametrize(
    "bad",
    [
        "empty",
        "unresolved",
        "unlocated",
        "foreign",
        "unit",
        "raw",
        "page",
        "field",
        "derived",
        "swap",
        "pending",
        "unapproved",
        "duplicate",
        "null_reason",
        "mass",
        "mreo",
        "unknown",
        "status",
        "parent",
        "orphan",
        "forged",
        "missing",
        "tampered",
    ],
)
def test_kpi07_t11_fail_closed(repo, sample, bad):
    repo.publish(Snapshot(as_of=AT))
    before = repo.path.read_bytes()
    v = sample.versions[0]
    r = v.rows[0]
    e = sample.evidence[0]
    match bad:
        case "empty":
            r.evidence_ids = []
        case "unresolved":
            r.evidence_ids[0] = uuid4()
        case "unlocated":
            e.table_id = None
        case "foreign":
            e.document_id = uuid4()
        case "unit":
            e.raw_unit = "oz"
        case "raw":
            e.raw_value = "90"
        case "page":
            e.page_number = 2
        case "field":
            e.field_name = "u_ppm"
        case "derived":
            e.extraction_method = "DERIVED"
        case "swap":
            sample.evidence[1].column_header = "TREO - CeO2"
        case "pending":
            r.validation_status = "PENDING"
        case "unapproved":
            v.estimate.validation_status = "VALIDATED"
        case "duplicate":
            v.rows.append(r)
        case "null_reason":
            r.contained_treo_kt = None
            r.evidence_ids.pop()
        case "mass":
            r.contained_treo_kt = D(120)
        case "mreo":
            r.mreo_ppm = D(1001)
        case "unknown":
            v.estimate.is_primary_scenario = None
        case "status":
            sample.covers[0].match_status = "CONFLICT"
        case "parent":
            r.estimate_set_id = uuid4()
        case "orphan":
            sample.hosts[0].project_id = uuid4()
        case "forged":
            sample.events[0].document.sha256 = "f" * 64
        case "missing":
            r.evidence_ids.pop(2)
        case "tampered":
            (repo.root / sample.events[0].document.local_path).write_bytes(b"changed")
    with pytest.raises((ValueError, sqlite3.IntegrityError)):
        repo.publish(sample)
    assert before == repo.path.read_bytes()
    assert repo.audit().coverage is None
    assert repo.audit().resources == 0
    assert len(json.loads(repo.queue.path.read_text())) >= 1
    assert list(repo.path.parent.glob("*.gpkg")) == [repo.path]


@pytest.mark.parametrize("change", ["u", "th", "port", "ratio", "state", "u_limit", "th_limit"])
def test_t17_t18_strict(repo, sample, change):
    r = sample.versions[0].rows[0]
    limits = LIMITS.copy()
    if change in {"u", "th"}:
        field = change + "_ppm"
        setattr(r, field, None)
        r.evidence_ids.remove(next(e.evidence_id for e in sample.evidence if e.field_name == field))
        sample.missing[r.resource_id] = {field: "NOT_REPORTED"}
    if change == "port":
        sample.infrastructure[-1].geometry.coordinates = GRS80.fwd(121, -28, 90, 200010)[:2]
    if change == "ratio":
        r.mreo_ppm = sample.evidence[2].normalized_value = D(250)
        sample.evidence[2].raw_value = "250"
    if change == "state":
        sample.projects[0].state = sample.tenements[0].jurisdiction = "SA"
    if change.endswith("_limit"):
        limits[change] -= 1
    authorize_fixture(repo, sample)
    repo.publish(sample)
    assert not repo.query_projects(**limits)


def test_t23(repo, sample, monkeypatch):
    authorize_fixture(repo, sample)
    repo.publish(sample)
    old = repo.path.read_bytes()

    def fail(*args):
        raise RuntimeError("interrupted")

    monkeypatch.setattr(NetworkXStore, "rebuild", fail)
    sample.as_of += timedelta(days=1)
    with pytest.raises(RuntimeError, match="interrupted"):
        authorize_fixture(repo, sample)
        repo.publish(sample)
    assert repo.path.read_bytes() == old
    assert repo.load().as_of == AT
    assert list(repo.path.parent.glob("*.gpkg")) == [repo.path]


def test_t16():
    study = [box(120, -29, 121, -28)]
    a, b = box(120, -29, 120.4, -28), box(120.3, -29, 120.7, -28)
    assert float(overlap_pct(study * 2, [a, b, a])) == pytest.approx(70, abs=0.002)
    assert overlap_pct(study, None) is None
    assert overlap_pct(study, []) == 0
    assert overlap_pct([Point(120, -28)], [a]) is None


def test_geodesic_segment_and_cross_zone():
    p = Point(119.9, -28)
    rail = LineString([(120.1, -29), (120.1, -27)])
    assert float(nearest_km(p, rail)) == pytest.approx(19.672, abs=0.01)
    assert nearest_km(box(119, -29, 121, -27), rail) == 0


def add_revision(repo, sample, old, tonnes, *, primary=True, category="INDICATED", replace=True):
    from validation.selection import Version

    event = sample.events[-1]
    if replace:
        event = Registry(repo.root).register(
            repo.root,
            "test.pdf",
            event.publication.model_copy(
                update=dict(event_key=str(uuid4()), published_at=sample.as_of)
            ),
        )
        sample.events.append(event)
    est = old.estimate.model_copy(
        update=dict(
            estimate_set_id=uuid4(),
            published_at=sample.as_of,
            is_primary_scenario=primary,
            supersedes_id=old.estimate.estimate_set_id if replace else None,
            scenario_id="base" if primary else "alternate",
        )
    )
    row = old.rows[0].model_copy(
        update=dict(
            estimate_set_id=est.estimate_set_id,
            resource_id=uuid4(),
            evidence_ids=[],
            tonnage_mt=D(tonnes),
            contained_treo_kt=D(tonnes),
            category=category,
        )
    )
    for e in list(sample.evidence):
        if e.evidence_id in old.rows[0].evidence_ids:
            value = getattr(row, e.field_name)
            proof = e.model_copy(
                update=dict(
                    evidence_id=uuid4(),
                    raw_value=str(value),
                    normalized_value=value,
                    row_label=category,
                )
            )
            row.evidence_ids.append(proof.evidence_id)
            sample.evidence.append(proof)
    v = Version(estimate=est, table_type="MINERAL_RESOURCE", coverage=["A"], rows=[row])
    sample.versions.append(v)
    return v


def test_t12_t13_t14_snapshots(repo, sample):
    old = sample.versions[0]
    r = old.rows[0]
    r.tonnage_mt = r.contained_treo_kt = D(80)
    for e in (sample.evidence[0], sample.evidence[5]):
        e.raw_value = "80"
        e.normalized_value = D(80)
    authorize_fixture(repo, sample)
    repo.publish(sample)
    saved = sample.model_copy(deep=True)
    sample.as_of += timedelta(days=10)
    new = add_revision(repo, sample, old, "100")
    add_revision(repo, sample, new, "60", primary=False, replace=False)
    authorize_fixture(repo, sample)
    graph = repo.publish(sample)
    assert repo.load(saved.snapshot_id) == saved
    assert graph.neighbors(new.estimate.estimate_set_id, "SUPERSEDES") == [
        old.estimate.estimate_set_id
    ]
    assert repo.query_projects(as_of=AT, **LIMITS)[0].tonnage_mt == 80
    assert repo.query_projects(**LIMITS)[0].tonnage_mt == 100
    with pytest.raises(ValueError, match="No visible"):
        repo.query_projects(as_of=AT - timedelta(days=1), **LIMITS)
    reserve = add_revision(repo, sample, new, "40", replace=False)
    reserve.table_type = "ORE_RESERVE"
    with pytest.raises(ValueError, match="UNAPPROVED_ESTIMATE"):
        repo.publish(sample)
    report = repo.audit(frozenset({reserve.rows[0].resource_id}))
    assert report.covered == report.resources == 3
    assert report.admitted_failures == 0
    assert repo.query_projects(**LIMITS)[0].tonnage_mt == 100


def test_t15(repo, sample):
    from validation.metrics import resource_metrics

    v = sample.versions[0]
    r = v.rows[0]
    r.tonnage_mt = r.contained_treo_kt = D(90)
    r.mreo_ppm = D(200)
    for e in sample.evidence[:-1]:
        e.normalized_value = getattr(r, e.field_name)
        e.raw_value = str(e.normalized_value)
    other = add_revision(repo, sample, v, "10", category="INFERRED", replace=False)
    row = other.rows[0]
    row.estimate_set_id = v.estimate.estimate_set_id
    row.mreo_ppm = D(600)
    for e in sample.evidence:
        if e.evidence_id in row.evidence_ids and e.field_name == "mreo_ppm":
            e.raw_value = "600"
            e.normalized_value = D(600)
    v.rows.append(row)
    sample.versions.pop()
    authorize_fixture(repo, sample)
    repo.publish(sample)
    assert resource_metrics(repo.load().versions[0].rows).mreo_ratio == D(".24")
    assert repo.query_projects(**LIMITS) == []


def test_t11_tamper_and_history(repo, sample):
    authorize_fixture(repo, sample)
    repo.publish(sample)
    sample.evidence[0].column_header = "Material"
    with pytest.raises(ValueError, match="HISTORY_CONFLICT"):
        repo.publish(sample)
    with closing(sqlite3.connect(repo.path)) as db, db:
        db.execute("DELETE FROM resource_evidence")
    with pytest.raises(ValueError, match="checksum"):
        repo.audit()
    with pytest.raises(ValueError, match="checksum"):
        repo.rebuild()


def test_not_reported_and_snapshot_overlap(repo, sample):
    from storage.snapshot import Overlay

    r = sample.versions[0].rows[0]
    r.contained_treo_kt = None
    r.evidence_ids.pop()
    sample.missing[r.resource_id] = {"contained_treo_kt": "NOT_REPORTED"}
    sample.overlays["application"] = Overlay(
        source_version="fixture", areas=[sample.tenements[0].geometry]
    )
    authorize_fixture(repo, sample)
    repo.publish(sample)
    assert repo.load() == sample
    with closing(sqlite3.connect(repo.path)) as db:
        overlap, agreement = db.execute(
            "SELECT application_overlap_pct,agreement_overlap_pct FROM project_features"
        ).fetchone()
        assert D(overlap) == 100 and agreement is None


def test_fk_rollback_and_fresh_replay(repo, sample):
    sample.deposits[0].evidence_ids = [uuid4()]
    with pytest.raises(sqlite3.IntegrityError):
        authorize_fixture(repo, sample)
        repo.publish(sample)
    assert not repo.path.exists()
    sample.deposits[0].evidence_ids = sample.hosts[0].evidence_ids
    authorize_fixture(repo, sample)
    repo.publish(sample.model_dump_json())
    assert repo.load() == sample


def test_audit_rechecks_registered_source_and_counts_failures(repo, sample):
    authorize_fixture(repo, sample)
    repo.publish(sample)
    rid = sample.versions[0].rows[0].resource_id
    assert repo.audit(frozenset({rid})).admitted_failures == 1
    assert repo.audit().admitted_failures is None
    assert repo.load(sample.snapshot_id) == sample
    (repo.root / sample.events[0].document.local_path).write_bytes(b"changed")
    with pytest.raises(ValueError):
        repo.audit()


def test_missing_order_and_immutable_graph(repo, sample):
    row = sample.versions[0].rows[0]
    sample.missing[row.resource_id] = {"treo_no_ce_ppm": "UNKNOWN", "ndpr_ppm": "NOT_REPORTED"}
    authorize_fixture(repo, sample)
    graph = repo.publish(sample)
    graph.get_node(row.resource_id).tonnage_mt = D(1)
    assert graph.query_projects(**LIMITS)[0].tonnage_mt == 100
    assert repo.load() == sample


def test_spatial_snapshot_declares_shape_even_without_points(repo, sample):
    sample.projects[0].geometry = None
    authorize_fixture(repo, sample)
    repo.publish(sample)
    with closing(sqlite3.connect(repo.path)) as db:
        assert db.execute(
            "SELECT geometry_type_name FROM gpkg_geometry_columns WHERE table_name='projects'"
        ).fetchone() == ("POINT",)
        assert db.execute(
            "SELECT type FROM pragma_table_info('projects') WHERE name='geometry'"
        ).fetchone() == ("POINT",)


def test_ambiguous_covers_fail_closed(repo, sample):
    sample.covers.append(sample.covers[0].model_copy())
    with pytest.raises((ValueError, sqlite3.IntegrityError)):
        authorize_fixture(repo, sample)
        repo.publish(sample)
    assert not repo.path.exists()


def test_unapproved_unlocated_has_queue_context(repo, sample):
    sample.versions[0].rows[0].evidence_ids = []
    with pytest.raises(ValueError):
        repo.publish(sample.model_dump_json())
    (entry,) = json.loads(repo.queue.path.read_text())
    assert entry["document_id"] == str(sample.events[0].document.document_id)
    assert entry["error_code"] == "INSUFFICIENT_EVIDENCE"


def test_geodesic_symmetric_reference():
    site = Point(119, -28)
    port = Point(121, -28)
    # Independent GRS80 inverse, rounded to 1 m.
    assert float(nearest_km(site, port)) == pytest.approx(196.722, abs=0.001)
    assert nearest_km(port, site) == nearest_km(site, port)


def test_conflicting_evidence_in_same_table(repo, sample):
    sample.evidence[1].row_label = "Inferred"
    with pytest.raises(ValueError, match="INSUFFICIENT_EVIDENCE"):
        repo.publish(sample)
    assert not repo.path.exists()


def test_bad_graph_origin_does_not_replace_valid_projection(repo, sample):
    from storage.geopackage import read

    authorize_fixture(repo, sample)
    graph = repo.publish(sample)
    with closing(sqlite3.connect(repo.path)) as db:
        db.row_factory = sqlite3.Row
        _, spatial = read(db)
    spatial["infrastructure_distances"][0]["origin_id"] = str(uuid4())
    with pytest.raises(ValueError, match="origin"):
        graph.rebuild(sample, spatial)
    assert graph.query_projects(**LIMITS) == repo.query_projects(**LIMITS)


@pytest.mark.parametrize("exclude_new", [True, False])
def test_history_filter_follows_revision_selection(repo, sample, exclude_new):
    old = sample.versions[0]
    sample.as_of += timedelta(days=2)
    new = add_revision(repo, sample, old, "120")
    sample.historical_only = [(new if exclude_new else old).estimate.estimate_set_id]
    authorize_fixture(repo, sample)
    graph = repo.publish(sample)
    hits = repo.rebuild().query_projects(**LIMITS)
    assert hits == graph.query_projects(**LIMITS)
    assert [hit.tonnage_mt for hit in hits] == ([] if exclude_new else [120])
