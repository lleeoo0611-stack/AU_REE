"""Registered synthetic PDFs, real parser caches and a socket-free Responses double."""

import json
import sqlite3
from hashlib import sha256
from types import SimpleNamespace
from uuid import uuid4

import pytest
from pypdf import PdfWriter
from pypdf.generic import DecodedStreamObject, DictionaryObject, NameObject

from au_ree.cli import main
from extraction.llm_provider import Provider
from extraction.pipeline import store_layout, store_ocr
from test_geopackage import repo as repo
from test_geopackage import sample as sample


def document(
    root,
    s,
    n,
    *,
    value="1200",
    external=True,
    second=False,
    suffix="",
    other=None,
    omitted="",
    spaced=False,
    omit_contained=False,
    section=False,
):
    company, project, deposit = s.companies[n], s.projects[n], s.deposits[n]
    title = f"{company.company_name} {project.project_name} {deposit.deposit_name} Mineral Resource 2025-03-01"
    title += suffix
    pdf = PdfWriter()
    page = pdf.add_blank_page(600, 600)
    font = DictionaryObject(
        {
            NameObject("/" + k): NameObject("/" + v)
            for k, v in dict(Type="Font", Subtype="Type1", BaseFont="Helvetica").items()
        }
    )
    page[NameObject("/Resources")] = DictionaryObject(
        {NameObject("/Font"): DictionaryObject({NameObject("/F"): font})}
    )
    stream = DecodedStreamObject()
    extra = "0 -20 Td (Inferred 100,000 1.2 1200) Tj" if second else ""
    tonnes = ("Tonnes (Mt)", "100") if spaced else ("Tonnes (kt)", "100,000")
    gap = "      " if spaced else " "
    header = gap.join(["Category", tonnes[0], "TREO (%)", "Contained TREO (kt)"])
    row = gap.join(["Indicated", tonnes[1], "1.2", value])
    if omit_contained:
        header = header.removesuffix(gap + "Contained TREO (kt)")
        row = row.removesuffix(gap + value)
    if section:
        row = row.replace("Indicated ", "Indicated) Tj 0 -20 Td (")
    stream.set_data(
        f"BT /F 10 Tf 10 500 Td ({title}) Tj 0 -20 Td ({header}) Tj 0 -20 Td ({row}) Tj {extra} {omitted} ET".encode()
    )
    page[NameObject("/Contents")] = pdf._add_object(stream)
    path = root / f"{n}.pdf"
    if other:
        another = pdf.add_blank_page(600, 600)
        another[NameObject("/Resources")] = page["/Resources"]
        data = DecodedStreamObject()
        data.set_data(stream.get_data().replace(title.encode(), other.encode()))
        another[NameObject("/Contents")] = pdf._add_object(data)
    pdf.write(path)
    digest = sha256(path.read_bytes()).hexdigest()
    pub = s.events[0].publication.model_dump(mode="json")
    pub.update(event_key=f"doc-{n}", title=title)
    pub["rights"]["external_llm_allowed"] = external
    grid = [
        dict(
            text=text,
            column_header=i == 0,
            start_row_offset_idx=i,
            end_row_offset_idx=i + 1,
            start_col_offset_idx=j,
            end_col_offset_idx=j + 1,
        )
        for j, pair in enumerate(
            [
                ("Category", "Indicated"),
                tonnes,
                ("TREO (%)", "1.2"),
                ("Contained TREO (kt)", "1200"),
            ]
        )
        for i, text in enumerate(pair)
    ]
    if omit_contained:
        grid = [cell for cell in grid if cell["start_col_offset_idx"] != 3]
    if section:
        for cell in grid:
            if cell["column_header"]:
                continue
            if cell["text"] == "Indicated":
                cell["end_col_offset_idx"] = 4
            else:
                cell["start_row_offset_idx"] = 2
                cell["end_row_offset_idx"] = 3
    if second:
        grid.extend(
            [
                dict(
                    c,
                    start_row_offset_idx=2,
                    end_row_offset_idx=3,
                    text="Inferred" if c["text"] == "Indicated" else c["text"],
                )
                for c in grid
                if not c["column_header"]
            ]
        )
    layout = dict(
        origin={"binary_hash": int(digest[-16:], 16)},
        pages={"1": dict(page_no=1, size=dict(width=600, height=600))},
        texts=[],
        pictures=[],
        tables=[
            dict(
                self_ref="table1",
                prov=[dict(page_no=1, bbox=dict(l=0, t=0, r=600, b=120, coord_origin="TOPLEFT"))],
                data=dict(
                    num_rows=3 if second or section else 2,
                    num_cols=3 if omit_contained else 4,
                    table_cells=grid,
                ),
            )
        ],
    )
    if other:
        layout["pages"]["2"] = dict(layout["pages"]["1"], page_no=2)
        table = layout["tables"][0]
        layout["tables"].append(
            dict(table, self_ref="table2", prov=[dict(table["prov"][0], page_no=2)])
        )
    store_layout(root / digest, layout, digest, len(pdf.pages))
    store_ocr(root / digest, digest, {})
    return dict(
        entry=dict(filename=path.name, sha256=digest, publication=pub),
        company_id=str(company.company_id),
        effective_date="2025-03-01",
        scenario_id="base",
        is_primary_scenario=True,
        resource_domain_id="A",
        oxide_basis="TREO",
    )


@pytest.fixture
def catalog(sample):
    sample.versions.clear()
    sample.coverage.clear()
    sample.evidence = sample.evidence[-1:]
    sample.deposits[0].deposit_name = sample.evidence[0].raw_value = "Example North"
    company = sample.companies[0].model_copy(
        update=dict(company_id=uuid4(), company_name="Other Ltd")
    )
    project = sample.projects[0].model_copy(update=dict(project_id=uuid4(), project_name="Other"))
    deposit = sample.deposits[0].model_copy(
        update=dict(deposit_id=uuid4(), deposit_name="Other South")
    )
    sample.companies.append(company)
    sample.projects.append(project)
    sample.deposits.append(deposit)
    sample.owns.append(
        sample.owns[0].model_copy(
            update=dict(company_id=company.company_id, project_id=project.project_id)
        )
    )
    sample.hosts.append(
        sample.hosts[0].model_copy(
            update=dict(project_id=project.project_id, deposit_id=deposit.deposit_id)
        )
    )
    return sample


@pytest.fixture
def sdk(monkeypatch):
    calls = []

    def respond(**kw):
        assert kw["store"] is False and kw["text"]["format"]["strict"]
        name = kw["text"]["format"]["name"]
        calls.append(name)
        data = dict(topic="RESOURCE", confidence="HIGH")
        if name == "Candidate":
            prompt = json.loads(kw["input"])
            data = {
                k: prompt[k] for k in ("project", "deposit", "scenario", "cutoff", "table_type")
            }
            data.update(
                category=prompt["label"].upper(),
                values=[
                    dict(field=k, header=h, value=v, unit=u)
                    for k, h, v, u in [
                        ("tonnage_mt", "Tonnes (Mt)", "100", "Mt")
                        if "Tonnes (Mt)" in kw["input"]
                        else ("tonnage_mt", "Tonnes (kt)", "100,000", "kt"),
                        ("treo_ppm", "TREO (%)", "1.2", "%"),
                        ("contained_treo_kt", "Contained TREO (kt)", "1200", "kt"),
                    ]
                ],
            )
        return SimpleNamespace(status="completed", output_text=json.dumps(data))

    original = Provider.__init__

    def init(self, *args, **kwargs):
        original(
            self,
            *args,
            **kwargs,
            client_factory=lambda: SimpleNamespace(responses=SimpleNamespace(create=respond)),
        )

    monkeypatch.setattr(Provider, "__init__", init)
    return calls


def batch(root, s, docs, mode="live", extra=()):
    manifest = root / "manifest.json"
    manifest.write_text(json.dumps(dict(base=s.model_dump(mode="json"), documents=docs)))
    argv = [
        "batch",
        "--root",
        str(root),
        "--manifest",
        str(manifest),
        "--run",
        str(root),
        "--directory",
        str(root),
        "--output",
        str(root / "batch"),
        "--mode",
        mode,
        *extra,
    ]
    try:
        main(argv)
    except SystemExit as e:
        assert e.code == 1
    return json.loads((root / "batch" / "results.json").read_text())["results"]


def test_batch_live_isolated_and_repeatable(tmp_path, catalog, repo, sdk):
    a, b = [document(tmp_path, catalog, i) for i in (0, 1)]
    bad = dict(a, entry=dict(a["entry"], filename="missing.pdf"))
    docs = [a, bad, b, a]
    results = batch(tmp_path, catalog, docs)
    assert [r["status"] for r in results] == ["PUBLISHED", "QUARANTINED", "PUBLISHED", "DUPLICATE"]
    assert len(list((tmp_path / "batch").glob("*/recipe.json"))) == 2
    assert repo.audit().covered == 2
    assert len(repo.load().tenements) == 1
    assert not repo.load().coverage
    with sqlite3.connect(repo.path) as db:
        assert all(
            json.loads(r[0])["reviewer"].startswith("system:")
            for r in db.execute("SELECT payload FROM review_decisions")
        )
    assert sdk == ["Route", "Candidate"] * 2
    digest = repo.load().digest
    batch(tmp_path, catalog, docs)
    assert repo.load().digest == digest and len(sdk) == 4


def test_original_pdf_disagreement_blocks_publication(tmp_path, catalog, repo, sdk):
    result = batch(tmp_path, catalog, [document(tmp_path, catalog, 0, value="999")])[0]
    assert result["status"] == "QUARANTINED" and repo.queue.path.exists()
    assert not repo.path.exists()


def test_rights_before_client(tmp_path, catalog, repo, sdk):
    result = batch(tmp_path, catalog, [document(tmp_path, catalog, 0, external=False)])[0]
    assert result["status"] == "QUARANTINED" and not sdk and not repo.path.exists()


def test_mock_never_publishes(tmp_path, catalog, repo, sdk):
    result = batch(tmp_path, catalog, [document(tmp_path, catalog, 0)], "mock")[0]
    assert result["status"] == "VALIDATED" and not sdk and not repo.path.exists()


@pytest.mark.parametrize("cmd", ["approve", "reject"])
def test_no_manual_override(cmd):
    with pytest.raises(SystemExit) as exc:
        main([cmd, "--help"])
    assert exc.value.code == 2


def test_gis_replay_and_historical_scope(tmp_path, catalog, repo, sdk, monkeypatch):
    from au_ree import batch as module

    gis = catalog.model_copy(deep=True)
    gis.sources["WA_port"] = "e" * 64
    catalog.tenements = []
    catalog.covers = []
    catalog.infrastructure = []
    monkeypatch.setattr(module, "replay", lambda root, schedules: gis)
    doc = document(tmp_path, catalog, 0)
    doc["historical_only"] = True
    result = batch(tmp_path, catalog, [doc], extra=["--gis-root", "gis", "--schedules", "claims"])[
        0
    ]
    assert result["status"] == "PUBLISHED"
    stored = repo.load()
    assert stored.covers == gis.covers and stored.tenements == gis.tenements
    assert stored.infrastructure == gis.infrastructure and stored.coverage == []
    assert stored.historical_only == [stored.versions[0].estimate.estimate_set_id]
    assert repo.audit().covered == 1
    main(["audit", "--root", str(tmp_path)])
    stored.historical_only = []
    with pytest.raises(ValueError, match="HISTORY_CONFLICT"):
        repo.publish_verified(stored, tmp_path)


def test_gis_conflicts(catalog):
    from datetime import timedelta

    from au_ree.batch import spatial_base

    gis = catalog.model_copy(deep=True)
    gis.projects[0].state = "SA"
    with pytest.raises(ValueError, match="GIS_PROJECT_CONFLICT"):
        spatial_base(catalog, gis)
    gis.as_of += timedelta(days=1)
    with pytest.raises(ValueError, match="GIS_CUTOFF_MISMATCH"):
        spatial_base(catalog, gis)


@pytest.mark.parametrize(
    "change",
    [
        {"is_primary_scenario": False},
        {"project_id": str(uuid4())},
        {"effective_date": "2027-01-01"},
    ],
)
def test_invalid_context_never_sent(tmp_path, catalog, repo, sdk, change):
    doc = document(tmp_path, catalog, 0)
    assert batch(tmp_path, catalog, [doc | change])[0]["status"] == "QUARANTINED"
    assert not sdk and not repo.path.exists()


def test_cannot_relabel_same_source_as_separate_domain(tmp_path, catalog, repo, sdk):
    doc = document(tmp_path, catalog, 0)
    results = batch(tmp_path, catalog, [doc, doc | dict(resource_domain_id="B")])
    assert [r["status"] for r in results] == ["PUBLISHED", "QUARANTINED"]
    assert repo.audit().resources == 1 and len(sdk) == 2


def test_mock_on_licensed_source_cannot_be_published(tmp_path, catalog, repo, sdk):
    batch(tmp_path, catalog, [document(tmp_path, catalog, 0)], "mock")
    (path,) = (tmp_path / "batch").glob("*/candidate.json")
    with pytest.raises(ValueError, match="UNVERIFIED_EXTRACTION"):
        main(["publish", "--candidate", str(path), "--root", str(tmp_path), "--run", str(tmp_path)])
    assert not sdk and not repo.path.exists()


def test_wrong_date_and_numeric_prefix(tmp_path, catalog, repo, sdk):
    doc = document(tmp_path, catalog, 0, value="1200.888")
    results = batch(tmp_path, catalog, [doc, doc | dict(effective_date="2024-10-10")])
    assert [r["reason"] for r in results] == ["PDF_ROW_MISMATCH", "PDF_SCOPE_UNCONFIRMED"]
    assert not repo.path.exists()


def test_existing_gis_can_take_new_catalog_and_document(tmp_path, catalog, repo, sdk):
    gis = catalog.model_copy(deep=True)
    gis.companies = []
    gis.owns = []
    gis.events = []
    gis.evidence = []
    gis.deposits = []
    gis.hosts = []
    repo.publish(gis)
    result = batch(tmp_path, catalog, [document(tmp_path, catalog, 0)])[0]
    assert result["status"] == "PUBLISHED"
    assert repo.load().covers == gis.covers
    assert repo.load(gis.snapshot_id) == gis


def test_ambiguous_tables_isolated_before_model(tmp_path, catalog, repo, sdk):
    from extraction.pipeline import store_layout, store_ocr

    doc = document(tmp_path, catalog, 0)
    folder = tmp_path / doc["entry"]["sha256"]
    layout = json.loads((folder / "layout.json").read_text())
    layout["tables"].append(dict(layout["tables"][0], self_ref="table2"))
    folder.rename(tmp_path / "original")
    store_layout(folder, layout, folder.name, 1)
    store_ocr(folder, folder.name, {})
    result = batch(tmp_path, catalog, [doc])[0]
    assert result["reason"] == "AMBIGUOUS_RESOURCE_TABLE"
    assert not sdk and not repo.path.exists()


def test_live_rejects_modified_candidate(tmp_path, catalog, repo, sdk, monkeypatch):
    from contracts.snapshot import Snapshot

    with monkeypatch.context() as patch:

        def interrupt(*args):
            raise RuntimeError("stop")

        patch.setattr("storage.repository.Repository.publish_verified", interrupt)
        batch(tmp_path, catalog, [document(tmp_path, catalog, 0)])
    (candidate_path,) = (tmp_path / "batch").glob("*/candidate.json")
    candidate = Snapshot.model_validate_json(candidate_path.read_bytes())
    candidate.versions[0].coverage = ["unverified"]
    with pytest.raises(ValueError, match="UNVERIFIED_EXTRACTION"):
        repo.publish_verified(candidate, tmp_path)
    assert not repo.path.exists()
    repo.publish_verified(candidate_path.read_bytes(), tmp_path)
    assert repo.audit().covered == 1


def test_all_rows_and_model_override(tmp_path, catalog, repo, sdk):
    doc = document(tmp_path, catalog, 0, second=True)
    result = batch(tmp_path, catalog, [doc], extra=["--model", "offline-double"])[0]
    assert result["status"] == "PUBLISHED" and result["jobs"] == 2
    s = repo.load()
    assert [r.category for r in s.versions[0].rows] == ["INDICATED", "INFERRED"]
    assert {e.model_id for e in s.evidence if e.field_name == "tonnage_mt"} == {"offline-double"}


def test_live_forbids_replay(tmp_path, catalog, repo, sdk):
    doc = document(tmp_path, catalog, 0)
    with pytest.raises(ValueError, match="forbids"):
        batch(tmp_path, catalog, [doc], extra=["--fixtures", str(tmp_path)])
    assert not sdk and not repo.path.exists()


@pytest.mark.parametrize(
    "alternate", ["2025-03-01 0.5% TREO cut-off", "2024-03-01 0.2% TREO cut-off"]
)
def test_select_only_verified_primary_page(tmp_path, catalog, repo, sdk, alternate):
    doc = document(
        tmp_path, catalog, 0, suffix=" cut-off 0.20% TREO", other="Mineral Resource " + alternate
    )
    doc.update(cutoff_value="0.2", cutoff_unit="%", cutoff_basis="TREO")
    result = batch(tmp_path, catalog, [doc])[0]
    assert result["status"] == "PUBLISHED", result
    assert result["native_pages"] == 2 and result["jobs"] == 1
    assert result["graph_counts"] == list(repo.rebuild().counts)
    assert sdk == ["Route", "Candidate"]
    assert {e.page_number for e in repo.load().evidence if e.field_name == "treo_ppm"} == {1}


@pytest.mark.parametrize(
    "suffix",
    [
        " 0.2 % TREO",
        " cut-off 0.2% TREO-CeO2",
        " cut-off 0.2% TREO and cut-off 0.4% TREO",
        " cut-off 0.2% TREO + Y2O3",
        " cut-off 0.2% TREO and 0.5% TREO",
        " cut-off 0.2% TREO on 2024-08-18",
    ],
)
def test_cutoff_requires_unique_original_declaration(tmp_path, catalog, repo, sdk, suffix):
    doc = document(tmp_path, catalog, 0, suffix=suffix)
    doc.update(cutoff_value="0.2", cutoff_unit="%", cutoff_basis="TREO")
    assert batch(tmp_path, catalog, [doc])[0]["reason"] == "PDF_SCOPE_UNCONFIRMED"
    assert not sdk and not repo.path.exists()


def test_missing_layout_row_blocks_live(tmp_path, catalog, repo, sdk):
    doc = document(tmp_path, catalog, 0, omitted="0 -20 Td (Inferred 100,000 1.2 1200) Tj")
    result = batch(tmp_path, catalog, [doc])[0]
    assert result["reason"] == "PDF_ROW_MISMATCH"
    assert not sdk and not repo.path.exists()


@pytest.mark.parametrize("fault", ["values", "page", "unit"])
def test_full_document_contradiction_blocks_before_model(
    tmp_path, catalog, repo, sdk, monkeypatch, fault
):
    from extraction.native_resources import Observation

    doc = document(tmp_path, catalog, 0, spaced=True)

    def contradiction(text):
        assert "Indicated" in text
        return [
            Observation(
                2 if fault == "page" else 1,
                3,
                "Indicated",
                "Mineral Resource",
                {},
                {
                    "tonnage_mt": "100",
                    "treo_pct": "2.1" if fault == "values" else "1.2",
                    "contained_t" if fault == "unit" else "contained_kt": "1200",
                },
            )
        ]

    monkeypatch.setattr("extraction.native_scope.scan", contradiction)
    result = batch(tmp_path, catalog, [doc])[0]
    assert result["native_candidates"] == 1 and result["reason"] in {
        "NATIVE_TABLE_CONFLICT",
        "AMBIGUOUS_RESOURCE_TABLE",
    }
    assert not sdk and not repo.path.exists()


def test_same_scope_repeated_across_pages_abstains(tmp_path, catalog, repo, sdk):
    doc = document(
        tmp_path, catalog, 0, other="Test Ltd Example Example North Mineral Resource 2025-03-01"
    )
    assert batch(tmp_path, catalog, [doc])[0]["reason"] == "AMBIGUOUS_RESOURCE_TABLE"
    assert not sdk and not repo.path.exists()


def test_positive_native_layout_and_model_agreement(tmp_path, catalog, repo, sdk):
    doc = document(tmp_path, catalog, 0, spaced=True)
    result = batch(tmp_path, catalog, [doc])[0]
    assert result["native_candidates"] == 1 and result["status"] == "PUBLISHED", result
    assert repo.audit().covered == 1


@pytest.mark.parametrize(
    "title",
    [
        " alternative scenario",
        " prior estimate",
        " sensitivity analysis",
        " peer comparison",
        " % of total HM",
        " soluble TREO",
        " exchangeable TREO",
        " TREO by ammonium sulphate extraction",
        " partial digestion TREO",
    ],
)
def test_untrusted_scenario_cannot_be_promoted_by_a_live_receipt(
    tmp_path, catalog, repo, sdk, title
):
    doc = document(tmp_path, catalog, 0, suffix=title)
    result = batch(tmp_path, catalog, [doc])[0]
    assert result["status"] == "QUARANTINED", result
    assert repo.queue.path.exists() and not repo.path.exists()


def test_verified_publication_binds_semantic_receipt_and_rejects_later_conflict(
    tmp_path, catalog, repo, sdk
):
    first = document(tmp_path, catalog, 0)
    other = document(tmp_path, catalog, 1, suffix=" alternative scenario")
    results = batch(tmp_path, catalog, [first, other])
    assert [r["status"] for r in results] == ["PUBLISHED", "QUARANTINED"]
    assert repo.audit().covered == 1
    [decision] = repo.prior_decisions()
    assert decision.reviewer == "system:pdf-layout-semantics"
    assert len(decision.reason.split("readings_sha256=")[1]) == 64
    before = repo.path.read_bytes()
    bad = next(
        p
        for p in (tmp_path / "batch").glob("*/candidate.json")
        if json.loads(p.read_bytes())["versions"][-1]["estimate"]["document_id"]
        != str(repo.load().versions[0].estimate.document_id)
    )
    with pytest.raises(ValueError, match="SEMANTIC"):
        repo.publish_verified(bad.read_bytes(), tmp_path)
    assert repo.path.read_bytes() == before


@pytest.mark.parametrize("change", ["grade", "missing", "duplicate", "page", "class"])
def test_research_reading_must_agree_with_each_live_job(
    tmp_path, catalog, repo, sdk, monkeypatch, change
):
    from dataclasses import replace

    from extraction import publication_readings

    original = publication_readings.interpret

    def changed(*args, **kwargs):
        [d] = original(*args, **kwargs)
        if change == "grade":
            return [replace(d, treo=replace(d.treo, raw_value="1.20"))]
        if change == "page":
            return [replace(d, page=d.page + 1)]
        if change == "class":
            return [replace(d, context=replace(d.context, category="MEASURED"))]
        return [] if change == "missing" else [d, d]

    monkeypatch.setattr(publication_readings, "interpret", changed)
    [result] = batch(tmp_path, catalog, [document(tmp_path, catalog, 0)])
    assert result["status"] == "QUARANTINED" and not repo.path.exists()
    assert result["reason"].startswith("SEMANTIC_")


def test_one_annual_report_two_estimates_reuses_pdf_but_never_rows(tmp_path, catalog, repo, sdk):
    other = f"{catalog.companies[1].company_name} {catalog.projects[1].project_name} {catalog.deposits[1].deposit_name} Mineral Resource 2025-03-01"
    source = document(tmp_path, catalog, 0, other=other)
    other_source = dict(source, company_id=str(catalog.companies[1].company_id))
    results = batch(
        tmp_path, catalog, [source, other_source, source, dict(source, resource_domain_id="B")]
    )
    assert [r["status"] for r in results] == [
        "PUBLISHED",
        "PUBLISHED",
        "DUPLICATE",
        "QUARANTINED",
    ], results
    stored = repo.load()
    assert len(stored.versions) == 2 and len({v.estimate.document_id for v in stored.versions}) == 1
    assert {e.page_number for e in stored.evidence if e.field_name == "treo_ppm"} == {1, 2}
    assert len(sdk) == 4 and repo.audit().covered == 2
    from validation.grouped import six_layers

    expected = [
        f"{d.deposit_id}/{v['estimate_id']}/INDICATED"
        for d, v in zip(catalog.deposits[:2], results[:2], strict=True)
    ]
    actual = [
        f"{v.estimate.deposit_id}/{v.estimate.estimate_set_id}/{r.category}"
        for v in stored.versions
        for r in v.rows
    ]
    level = six_layers({"publication": expected}, {"publication": actual})["publication"]
    assert (level["tp"], level["fp"], level["fn"]) == (2, 0, 0)


def test_misleading_basis_in_pdf_cannot_be_cleared_by_model(tmp_path, catalog, repo, sdk):
    doc = document(tmp_path, catalog, 0, suffix=" TREO does not include CeO2")
    result = batch(tmp_path, catalog, [doc])[0]
    assert result["status"] == "QUARANTINED" and not repo.path.exists()


def test_absent_contained_retains_research_without_llm_or_publication(tmp_path, catalog, repo, sdk):
    doc = document(tmp_path, catalog, 0, omit_contained=True)
    [one, two] = batch(tmp_path, catalog, [doc, doc])
    assert one["status"] == "RESEARCH_ONLY" and two["status"] == "DUPLICATE"
    from pathlib import Path

    [row] = json.loads(Path(one["disclosures"]).read_bytes())["rows"]
    assert row["level"] == "B" and row["mass_status"] == "NOT_REPORTED"
    from decimal import Decimal

    assert row["reported_kt"] is None and Decimal(row["derived_kt"]) == 1200
    assert not repo.path.exists() and not sdk


def test_independent_section_label_with_contiguous_original(tmp_path, catalog, repo, sdk):
    doc = document(tmp_path, catalog, 0, section=True)
    [result] = batch(tmp_path, catalog, [doc])
    assert result["status"] == "PUBLISHED", result
    assert repo.load().versions[0].rows[0].category == "INDICATED"


def test_local_disclosure_without_external_processing_rights(tmp_path, catalog, repo, sdk):
    doc = document(tmp_path, catalog, 0, omit_contained=True, external=False)
    [result] = batch(tmp_path, catalog, [doc])
    assert result["status"] == "RESEARCH_ONLY" and not sdk and not repo.path.exists()


def test_absent_contained_never_overrides_native_adverse_definition(tmp_path, catalog, repo, sdk):
    doc = document(tmp_path, catalog, 0, suffix=" TREO does not include CeO2", omit_contained=True)
    [result] = batch(tmp_path, catalog, [doc])
    assert result["status"] == "QUARANTINED" and not repo.path.exists() and not sdk
