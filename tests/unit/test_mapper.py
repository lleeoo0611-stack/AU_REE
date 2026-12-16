import json
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path
from uuid import uuid4

import pytest

from extraction.llm_mapper import Context, Record, SourceCell, from_table, validate_row
from extraction.llm_provider import Candidate, Provider, Route
from extraction.table_parser import Box, Cell, Table
from ingestion.local_importer import Rights
from ingestion.registry import Publication, Receipt, content_id
from schemas import Document, EstimateSet, load_config
from validation.units import UnitNormalizer

CFG = load_config()
FIX = Path(CFG.llm.llm.offline.fixtures_path)
EXAMPLES = json.loads(Path("tests/fixtures/domain/examples.json").read_text())
UNITS = UnitNormalizer(CFG.domain)


@pytest.fixture
def receipt():
    raw = EXAMPLES["Document"]
    doc = Document.model_validate_json(
        json.dumps({**raw, "document_id": str(content_id(raw["sha256"]))})
    )
    rights = Rights(basis="synthetic", acquire=True, retain=True, license_status="RESTRICTED")
    publication = Publication(
        provider="demo",
        event_key="a",
        title=doc.title,
        published_at=doc.published_at,
        source_url="local",
        rights=rights,
    )
    return Receipt(
        occurrence_id=uuid4(),
        revision=1,
        registered_at=datetime.now(UTC),
        publication=publication,
        document=doc,
    )


@pytest.fixture
def record(receipt):
    e = EstimateSet.model_validate_json(
        json.dumps(
            {
                **EXAMPLES["EstimateSet"],
                "document_id": str(receipt.document.document_id),
                "is_primary_scenario": True,
            }
        )
    )
    context = Context(
        project="Example",
        deposit="Example North",
        estimate=e,
        table_type="MINERAL_RESOURCE",
        oxide_basis="TREO",
    )
    return Record(
        sha256=receipt.document.sha256,
        context=context,
        page_number=1,
        table_id="table1",
        row=1,
        label="Indicated",
        cells=[
            SourceCell(header=h, text=v)
            for h, v in [
                ("Tonnes (kt)", "100,000"),
                ("TREO (%)", "1.2"),
                ("Contained TREO (kt)", "1200"),
            ]
        ],
    )


def candidate():
    return Candidate.model_validate_json((FIX / "extract.json").read_bytes())


def test_mock_and_stage1_no_fallback(receipt, tmp_path):
    p = Provider(CFG.llm.llm)
    assert p.route(receipt, "").keep
    assert Route(topic="OTHER", confidence="LOW").keep
    assert not Route(topic="OTHER", confidence="HIGH").keep
    assert Route(topic="METALLURGY", confidence="HIGH").keep
    assert Route(topic="UNKNOWN", confidence="HIGH").keep
    broken = CFG.llm.llm.model_copy(deep=True)
    broken.offline.fixtures_path = str(tmp_path)
    with pytest.raises(FileNotFoundError):
        Provider(broken).route(receipt, "test")


def test_t22_live_restricted_never_creates_client(receipt):
    spy = []
    p = Provider(CFG.llm.llm, mode="live", client_factory=lambda: spy.append(1))
    with pytest.raises(PermissionError, match="LICENSE_RESTRICTED"):
        p.route(receipt, "doc")
    assert not spy


def test_t05_t06_evidence_and_no_auto_approval(record):
    result = validate_row(record, candidate(), UNITS)
    assert result.resource.tonnage_mt == 100
    assert result.resource.treo_ppm == 12000
    assert result.mass_status == "PASS" and result.resource.validation_status == "VALIDATED"
    assert {e.evidence_id for e in result.evidence} == set(result.resource.evidence_ids)
    assert result.evidence[0].raw_value == "100,000" and result.evidence[0].raw_unit == "kt"
    assert result.evidence[1].normalized_value == Decimal("12000")
    assert result.missing["u_ppm"] == "UNKNOWN"
    assert validate_row(record, candidate(), UNITS).resource == result.resource


@pytest.mark.parametrize(
    ("attr", "value", "code"),
    [
        ("value", "2", "INSUFFICIENT_EVIDENCE"),
        ("unit", "ppm", "UNIT_ERROR"),
        ("header", "missing", "INSUFFICIENT_EVIDENCE"),
        ("field", "mreo_ppm", "HEADER_MAPPING_ERROR"),
    ],
)
def test_t11_bogus_field_provenance(record, attr, value, code):
    item = candidate()
    setattr(item.values[1], attr, value)
    with pytest.raises(ValueError, match=code):
        validate_row(record, item, UNITS)


def test_unreported_requires_confirmation(record):
    item = candidate()
    item.values.pop()
    record.cells.pop()
    with pytest.raises(ValueError, match="INSUFFICIENT_EVIDENCE"):
        validate_row(record, item, UNITS)
    record.context.not_reported = ["contained_treo_kt"]
    validated = validate_row(record, item, UNITS)
    assert validated.mass_status == "NOT_REPORTED"
    assert validated.resource.contained_treo_kt is None


def test_layout_mapped_by_header_with_coordinates(record):
    b = Box(1, 2, 3, 4)
    cells = (
        Cell(1, 2, 0, 1, "1.2", False, b),
        Cell(1, 2, 1, 2, "Indicated", False, b),
        Cell(1, 2, 2, 3, "100,000", False, b),
        Cell(1, 2, 3, 4, "1200", False, b),
    )
    table = Table(
        1,
        "table1",
        b,
        (),
        ("note",),
        cells,
        ("TREO (%)", "Category", "Tonnes (kt)", "Contained TREO (kt)"),
        "table1",
        None,
    )
    row = from_table(table, 1, record.context, record.sha256)
    assert row.label == "Indicated" and row.notes == ["note"]
    validated = validate_row(row, candidate(), UNITS)
    assert validated.evidence[0].bounding_box == [1, 2, 3, 4]


@pytest.mark.parametrize(
    "field", ["project", "deposit", "scenario", "cutoff", "category", "table_type"]
)
def test_metadata_conflict(record, field):
    item = candidate()
    setattr(item, field, {"category": "INFERRED", "table_type": "ORE_RESERVE"}.get(field, "wrong"))
    with pytest.raises(ValueError, match="CONFLICT|CUTOFF|SEMANTIC"):
        validate_row(record, item, UNITS)


def workflow(tmp_path, first, second=None, *, enable=True):
    from extraction.workflow import Workflow
    from validation.review_queue import ReviewQueue

    settings = CFG.llm.llm.model_copy(deep=True)
    settings.offline.fixtures_path = str(tmp_path)
    if enable:
        settings.escalation.model = "test-higher"
    (tmp_path / "extract.json").write_text(first.model_dump_json())
    if second:
        (tmp_path / "escalate.json").write_text(second.model_dump_json())
    return Workflow(Provider(settings), UNITS, ReviewQueue(tmp_path / "review_queue.json"))


def test_t21_restart_keeps_both_failures_and_human_revalidation(tmp_path, record, receipt):
    item = candidate()
    item.category = "INFERRED"
    another = candidate()
    another.values[0].value = "33"
    runner = workflow(tmp_path, item, another)
    assert runner.extract(receipt, record) is None
    events = runner.queue.history(record.record_id)
    assert events[0].error_code == "SEMANTIC_AMBIGUITY"
    assert events[-1].error_code == "INSUFFICIENT_EVIDENCE"
    assert events[-1].escalation_attempts == 1
    runner = workflow(tmp_path, item, candidate())
    assert runner.extract(receipt, record) is None
    assert runner.queue.history(record.record_id) == events
    assert runner.reimport(receipt, record, another, "bad correction") is None
    assert (
        runner.reimport(receipt, record, candidate(), "rechecked grid").resource.validation_status
        == "VALIDATED"
    )
    reviewed = runner.queue.history(record.record_id)
    assert reviewed[-1].reviewed_at and reviewed[-1].corrected_value
    runner.reimport(receipt, record, candidate(), "rechecked grid")
    assert runner.queue.history(record.record_id) == reviewed
    with pytest.raises(ValueError, match="SOURCE_CONFLICT"):
        runner.reimport(
            receipt, record.model_copy(update={"label": "Inferred"}), item, "changed source"
        )


def test_eligible_success_revalidates_and_retains_first(tmp_path, record, receipt):
    bad = candidate()
    bad.scenario = "alternate"
    runner = workflow(tmp_path, bad, candidate())
    assert runner.extract(receipt, record).mass_status == "PASS"
    log = runner.queue.history(record.record_id)
    assert log[0].error_code == "CUTOFF_MAPPING_ERROR"
    assert log[-1].status == "VALIDATED"
    assert runner.extract(receipt, record).resource.validation_status == "VALIDATED"
    assert runner.queue.history(record.record_id) == log


def test_default_no_escalation_and_mass_error(tmp_path, receipt, record):
    item = candidate()
    item.values[-1].value = record.cells[-1].text = "1000"
    runner = workflow(tmp_path, item, enable=False)
    assert runner.extract(receipt, record) is None
    (event,) = runner.queue.history(record.record_id)
    assert event.error_code == "MASS_BALANCE_ERROR"
    assert event.validation_error_pct == Decimal("20")
    assert event.escalation_attempts == 0


def test_missing_evidence_never_escalates(tmp_path, receipt, record):
    item = candidate()
    item.values = []
    runner = workflow(tmp_path, item)
    assert runner.extract(receipt, record) is None
    (event,) = runner.queue.history(record.record_id)
    assert event.error_code == "INSUFFICIENT_EVIDENCE"
    assert event.escalation_attempts == 0


def test_t22_restricted_workflow_is_queued_without_client(tmp_path, receipt, record):
    runner = workflow(tmp_path, candidate())
    runner.provider = Provider(
        CFG.llm.llm, mode="live", client_factory=lambda: pytest.fail("no call")
    )
    assert runner.extract(receipt, record) is None
    (event,) = runner.queue.history(record.record_id)
    assert event.error_code == "LICENSE_RESTRICTED" and event.original_value is None


def test_review_atomicity_on_interruption(tmp_path, receipt, record, monkeypatch):
    import os

    item = candidate()
    item.values = []
    runner = workflow(tmp_path, item)
    runner.extract(receipt, record)
    before = runner.queue.path.read_bytes()

    def interrupt(*args):
        raise OSError("simulated interruption")

    monkeypatch.setattr(os, "replace", interrupt)
    with pytest.raises(OSError):
        runner.reimport(receipt, record, candidate(), "fixed")
    assert runner.queue.path.read_bytes() == before


def test_page_keeps_uncertain_and_respects_high_confidence_other(record, receipt, tmp_path):
    runner = workflow(tmp_path, candidate())
    route = tmp_path / "route.json"
    route.write_text('{"topic":"OTHER","confidence":"HIGH"}')
    assert runner.process(receipt, record, "notes").status == "SKIPPED"
    route.write_text('{"topic":"OTHER","confidence":"LOW"}')
    assert runner.process(receipt, record, "notes").status == "VALIDATED"
    route.write_text('{"topic":"bogus"}')
    assert runner.process(receipt, record, "notes").status == "VALIDATED"


def test_ocr_word_locations_and_literal_mapping(record):
    from extraction.ocr_router import Word
    from extraction.source_rows import literal_values, ocr_rows

    def word(s, x, y):
        return Word(s, 0.99, Box(x, y, x + 14, y + 8))

    words = tuple(
        word(s, x, y)
        for s, x, y in [
            ("TREO", 5, 10),
            ("Tonnes", 140, 10),
            ("Category", 80, 10),
            ("(Mt)", 140, 21),
            ("(ppm)", 5, 21),
            ("Indicated", 80, 36),
            ("1,200", 5, 36),
            ("100", 140, 36),
        ]
    )
    (row,) = ocr_rows(words)
    record.cells = row.cells
    record.context.not_reported = ["contained_treo_kt"]
    item = candidate()
    item.values = literal_values(record.cells, "TREO")
    result = validate_row(record, item, UNITS)
    assert result.resource.treo_ppm == 1200
    assert all(e.extraction_method == "OCR" and e.bounding_box for e in result.evidence)


def test_false_ratio_and_incomplete_evidence(record):
    from extraction.llm_mapper import header_field

    assert header_field("MREO / TREO (%)", "TREO") is None
    assert header_field("MREO (% TREO)", "TREO") is None
    assert header_field("TREO + Y2O3 (ppm)", "TREO") is None
    assert header_field("TREO + Y2O3 (ppm)", "TREO + Y2O3") == "treo_ppm"
    assert header_field("U3O8 (ppm)", "TREO") is None
    record.cells.append(SourceCell(header="U (ppm)", text="123"))
    with pytest.raises(ValueError, match="INSUFFICIENT_EVIDENCE"):
        validate_row(record, candidate(), UNITS)


def test_manual_absence_cannot_hide_present_value(record):
    item = candidate()
    item.values.pop()
    record.context.not_reported = ["contained_treo_kt"]
    with pytest.raises(ValueError, match="MISSING_VALUE_CONFLICT"):
        validate_row(record, item, UNITS)


def test_structured_request_no_external_io(receipt, record, tmp_path):
    from types import SimpleNamespace

    requests = []

    def capture(**kwargs):
        requests.append(kwargs)
        return SimpleNamespace(status="completed", output_text=candidate().model_dump_json())

    receipt.document.license_status = "VERIFIED"
    receipt.document.external_llm_allowed = True
    receipt.publication.rights.license_status = "VERIFIED"
    receipt.publication.rights.external_llm_allowed = True
    p = Provider(
        CFG.llm.llm,
        mode="live",
        client_factory=lambda: SimpleNamespace(responses=SimpleNamespace(create=capture)),
    )
    runner = workflow(tmp_path, candidate())
    runner.provider = p
    assert runner.extract(receipt, record)
    (req,) = requests
    assert req["text"]["format"]["strict"] and not req["store"]
    assert req["text"]["format"]["schema"]["additionalProperties"] is False


def test_end_to_end_layout_job_uses_registered_publication_only(tmp_path, receipt, record):
    from hashlib import sha256

    from pypdf import PdfWriter

    from extraction.extract_resource import Job, run_job
    from extraction.pipeline import store_layout, store_ocr
    from extraction.workflow import Workflow
    from ingestion.registry import Registry
    from validation.review_queue import ReviewQueue

    writer = PdfWriter()
    writer.add_blank_page(width=100, height=200)
    writer.write(tmp_path / "doc.pdf")
    digest = sha256((tmp_path / "doc.pdf").read_bytes()).hexdigest()
    registry = Registry(tmp_path / "registry")
    r = registry.register(tmp_path, "doc.pdf", receipt.publication)
    record.context.estimate.document_id = r.document.document_id
    job = Job(
        occurrence_id=r.occurrence_id,
        context=record.context,
        page_number=1,
        table_id="table1",
        row=1,
    )
    grid = []
    for col, (header, value) in enumerate(
        [("Category", "Indicated")] + [(v.header, v.text) for v in record.cells]
    ):
        for row, text in enumerate((header, value)):
            grid.append(
                dict(
                    text=text,
                    column_header=row == 0,
                    start_row_offset_idx=row,
                    end_row_offset_idx=row + 1,
                    start_col_offset_idx=col,
                    end_col_offset_idx=col + 1,
                )
            )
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
    runner = Workflow(Provider(CFG.llm.llm), UNITS, ReviewQueue(tmp_path / "queue.json"))
    result = run_job(job, registry, tmp_path, runner)
    assert result.status == "VALIDATED"
    assert result.result.resource.treo_ppm == 12000
    assert all(v.document_id == r.document.document_id for v in result.result.evidence)
    job.table_id = "bogus"
    assert run_job(job, registry, tmp_path, runner).status == "REVIEW_REQUIRED"
    assert "REPARSE_OR_OCR" in runner.queue.path.read_text()


@pytest.mark.parametrize("raw,status", [("12000", "VALIDATED"), ("12001", "MREO_EXCEEDS_TREO")])
def test_mreo_compatible_and_out_of_bounds(record, receipt, tmp_path, raw, status):
    from extraction.llm_provider import RawValue

    item = candidate()
    item.values.append(RawValue(field="mreo_ppm", value=raw, unit="ppm", header="MREO (ppm)"))
    record.cells.append(SourceCell(header="MREO (ppm)", text=raw))
    with pytest.raises(ValueError, match="NOT_COMPARABLE"):
        validate_row(record, item, UNITS)
    record.context.same_sample_basis = True
    record.context.mreo_definition = ["Nd2O3", "Pr6O11"]
    runner = workflow(tmp_path, item, enable=False)
    result = runner.extract(receipt, record)
    if status == "VALIDATED":
        assert result.resource.mreo_ppm == 12000
    else:
        assert result is None and runner.queue.history(record.record_id)[0].error_code == status


def test_units_cannot_concatenate_numbers(record):
    record.cells[1].text = "1%.2"
    with pytest.raises(ValueError, match="INSUFFICIENT_EVIDENCE"):
        validate_row(record, candidate(), UNITS)


def test_retry_reservation_survives_crash(record, receipt, tmp_path):
    bad = candidate()
    bad.category = "INFERRED"
    runner = workflow(tmp_path, bad)
    with pytest.raises(FileNotFoundError):
        runner.extract(receipt, record)
    runner = workflow(tmp_path, bad, candidate())
    assert runner.extract(receipt, record) is None
    assert runner.queue.history(record.record_id)[-1].escalation_attempts == 1


def test_literal_unit_preserves_spacing_no_digit_merges():
    from extraction.source_rows import literal_values

    assert literal_values([SourceCell(header="TREO", text="ppm 120")], "TREO")[0].value == "120"
    with pytest.raises(ValueError):
        literal_values([SourceCell(header="TREO", text="1%20")], "TREO")


def test_routing_whole_document_with_ocr_and_no_external_access(receipt, tmp_path, monkeypatch):
    from extraction.extract_resource import route_pages
    from extraction.ocr_router import Word
    from extraction.table_parser import Page

    pages = (Page(1, 600, 700, (), (), (), None), Page(2, 600, 700, (), (), (), None))
    words = {1: (Word("Mineral Resource Estimate", 0.9, Box(0, 0, 30, 40)),)}
    runner = workflow(tmp_path, candidate())
    calls = []

    def classify(receipt, text):
        calls.append(text)
        return Route(topic="RESOURCE", confidence="HIGH")

    monkeypatch.setattr(runner.provider, "route", classify)
    statuses = route_pages(runner, receipt, pages, words)
    assert statuses == {1: "KEEP", 2: "REPARSE_OR_OCR"} and len(calls) == 1
    assert "Mineral Resource Estimate" in calls[0]
    runner.provider = Provider(
        CFG.llm.llm, mode="live", client_factory=lambda: pytest.fail("unlicensed")
    )
    assert route_pages(runner, receipt, pages, words) == {
        1: "LICENSE_RESTRICTED",
        2: "LICENSE_RESTRICTED",
    }


def test_same_analyte_distinct_measures_reordered(record):
    from domain.checks import treo_columns
    from domain.headers import header_field
    from extraction.source_rows import literal_values

    cells = [
        SourceCell(header=h, text=x)
        for h, x in [
            ("TREO | t", "18,000"),
            ("M Tonnes", "1.5"),
            ("TREO | - CeO₂ | ppm", "900"),
            ("% TREO", "1.2"),
        ]
    ]
    record.cells = cells
    item = candidate()
    item.values = literal_values(cells, "TREO")
    checked = validate_row(record, item, UNITS)
    assert checked.mass_status == "PASS"
    assert checked.resource.contained_treo_kt == 18
    assert checked.resource.treo_no_ce_ppm == 900
    assert checked.evidence[1].column_header == "M Tonnes"
    assert header_field("MREO (kt)", "TREO") == "contained_mreo_kt"
    assert header_field("TREO + | Y2O3 (ppm)", "TREO") is None
    assert header_field("TREO + | Y2O3 (ppm)", "TREO+Y2O3") == "treo_ppm"
    assert treo_columns([c.header for c in cells])["treo_ppm"] == "% TREO"


@pytest.mark.parametrize("width,height", [(2, 1), (1, 2)])
def test_never_infer_or_omit_merged_measure(record, width, height):
    b = Box(0, 0, 10, 10)
    table = Table(
        1,
        "t",
        b,
        (),
        (),
        (
            Cell(1, 2, 0, 1, "Indicated", False, b),
            Cell(1, 2, 1, 2, "1", False, b),
            Cell(1, 2, 2, 3, "100", False, b),
            Cell(1, 1 + height, 3, 3 + width, "77", False, b),
        ),
        ("Class", "Tonnes Mt", "TREO ppm", "MREO ppm", "NdPr ppm"),
        "t",
        None,
    )
    with pytest.raises(ValueError, match="INSUFFICIENT_EVIDENCE"):
        from_table(table, 1, record.context, record.sha256)


def test_structural_resource_evidence_survives_bad_routing(record, receipt, tmp_path):
    runner = workflow(tmp_path, candidate())
    (tmp_path / "route.json").write_text('{"topic":"OTHER","confidence":"HIGH"}')
    assert (
        runner.process(receipt, record, "Table 4 Mineral Resources\nTonnes (kt) TREO (%)").status
        == "VALIDATED"
    )
    assert runner.process(receipt, record, "Ore Reserve\nTonnes (kt) TREO (%)").status == "SKIPPED"


def test_semantic_hints_do_not_replace_source_validation(record):
    fields = record.prompt()["cells"]
    assert fields[0]["field_hint"] == "tonnage_mt"
    assert fields[0]["unit_hint"] == "kt"
    conflict = SourceCell(header="TREO (%)", text="2 ppm")
    record.cells[1] = conflict
    assert record.prompt()["cells"][1]["unit_hint"] is None
    with pytest.raises(ValueError, match="UNIT_ERROR"):
        validate_row(record, candidate(), UNITS)
