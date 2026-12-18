"""Common rules for literal disclosure, checked research and ineligible comparisons."""

from dataclasses import replace
from uuid import UUID

import pytest

from extraction.semantic import TablePlan, readback
from extraction.table_evidence import table_inputs
from resolution.semantic_validation import assess
from schemas import load_config
from test_geopackage import sample as sample
from test_grade_scope import TITLE
from test_semantic_mapping import plan
from test_table_evidence import SOURCE, page
from test_table_semantics import HEAD, table
from validation.units import UnitNormalizer

PROJECT, NEIGHBOUR = UUID(int=21), UUID(int=22)
NAMES = {PROJECT: {"example ridge"}, NEIGHBOUR: {"example bay"}}
UNITS = UnitNormalizer(load_config().domain)
HEADERS = (*HEAD, "Sc2O3 (ppm)", "Contained TREO (kt)")
BODY = ("Indicated", "1", "1020", "770", "1")


def example(headers=HEADERS, row=BODY, *, title=TITLE, notes=()):
    t = replace(table(headers, [row], title=title), notes=notes)
    [item] = table_inputs(SOURCE, (page(t),))
    raw = plan(item)
    unknown = dict(status="UNRESOLVED", quote=None, evidence_ids=[])
    raw.update(
        cutoff=unknown,
        effective_date=unknown,
        deposit=unknown,
        rows=[dict(row_id="T1:R1", role="DETAIL", category="INDICATED", evidence_ids=["T1:R1:C0"])],
        columns=[],
        contained_status="NOT_REPORTED",
    )
    raw["grade"]["evidence_ids"] = ["T1:R0:C2"]
    for quantity, i in [("ORE_MASS", 1), ("TREO", 2)] + (
        [("CONTAINED_TREO", 4)] if len(headers) > 4 else []
    ):
        h = f"T1:R0:C{i}"
        raw["columns"].append(
            dict(field=quantity, header_ids=[h], unit_id=h, value_ids=[f"T1:R1:C{i}"])
        )
        if quantity == "CONTAINED_TREO":
            raw["contained_status"] = "SUPPORTED"
    native = "\n".join(["Example Ridge Project", title, " ".join(headers), " ".join(row), *notes])
    return item, TablePlan.model_validate(raw), native


def assess_one(item, proposal, text, *, linked=None, units=UNITS):
    [check] = assess(
        item, proposal, {1: text}, NAMES, {PROJECT} if linked is None else linked, units=units
    )
    assert not check.publishable and not check.comparable
    return check


@pytest.mark.parametrize(
    "grade,expected", [("980", "PASS"), ("1020", "PASS"), ("1020.01", "MASS_BALANCE_ERROR")]
)
def test_inclusive_mass_boundary(grade, expected):
    check = assess_one(*example(row=("Indicated", "1", grade, "770", "1")))
    assert check.mass_status == expected and check.checked == (expected == "PASS")


def test_observation_never_calls_normalization_or_mass(monkeypatch):
    import resolution.semantic_validation as module

    monkeypatch.setattr(module, "mass_balance", lambda *a: pytest.fail("arithmetic"))
    check = assess_one(*example(), units=None)
    assert not check.issues and check.mass_status == "NOT_CHECKED" and not check.checked


def test_complete_header_required_for_missing_amount():
    mapping = example(headers=HEADERS[:-1], row=BODY[:-1])
    check = assess_one(*mapping)
    assert check.mass_status == "NOT_REPORTED" and check.checked
    item, proposal, text = example()
    proposal.contained_status = "NOT_REPORTED"
    proposal.columns.pop()
    assert "CONTAINED_STATUS_CONFLICT" in assess_one(item, proposal, text).issues
    for label in ["", "kt", "Contained REO"]:
        check = assess_one(
            *example(headers=(*HEAD, label), row=BODY[:-1], title="Mineral Resource Estimate")
        )
        assert not check.checked


def test_same_unit_different_analyte_is_readable_but_rejected():
    item, proposal, text = example()
    grade = proposal.columns[1]
    grade.unit_id = "T1:R0:C3"
    grade.header_ids = [grade.unit_id]
    grade.value_ids = ["T1:R1:C3"]
    proposal.grade.evidence_ids = grade.header_ids
    assert any(r.raw == "770" for r in readback(item, proposal))
    assert "FIELD_EVIDENCE_CONFLICT" in assess_one(item, proposal, text).issues


@pytest.mark.parametrize(
    "title",
    ["Ore Reserve and Mineral Resource", "Mineral Resources previous period", "MRE sensitivity"],
)
def test_table_scope_rejects_incompatible_titles(title):
    assert "TABLE_SCOPE_CONFLICT" in assess_one(*example(title=title)).issues


@pytest.mark.parametrize(
    "note", ["TREO excludes yttrium", "TREO + Sc2O3", "TREO in heavy minerals", "Leachable TREO"]
)
def test_independent_grade_and_assay_conflict(note):
    assert "GRADE_BASIS_CONFLICT" in assess_one(*example(notes=(note,))).issues


def test_project_requires_local_unique_name_and_authorized_link():
    item, proposal, text = example()
    assert "PROJECT_CONFLICT" in assess_one(item, proposal, text, linked={NEIGHBOUR}).issues
    assert "PROJECT_CONFLICT" in assess_one(*example(title="Example Bay Mineral Resources")).issues
    assert (
        "PROJECT_CONFLICT"
        in assess_one(item, proposal, text.replace("Example Ridge Project", "")).issues
    )
    proposal.project.quote = "Example"
    assert "PROJECT_CONFLICT" in assess_one(item, proposal, text).issues


@pytest.mark.parametrize("change", ["split", "twice", "digit", "unit", "sign"])
def test_independent_native_text_must_have_unique_same_line_and_header(change):
    item, proposal, text = example()
    altered = {
        "split": text.replace("1 1020", "1\n1020"),
        "twice": text + "\n" + " ".join(BODY),
        "digit": text.replace("1020", "11020"),
        "unit": text.replace("TREO ppm", "TREO %"),
        "sign": text.replace("1020", "-1020"),
    }[change]
    assert not assess_one(item, proposal, altered).checked


def test_model_cannot_assert_assay_category_or_grade_definition():
    item, proposal, text = example()
    proposal.grade.method = "TOTAL_DIGESTION"
    proposal.grade.scandium = "INCLUDED"
    proposal.rows[0].category = "INFERRED"
    result = assess_one(item, proposal, text)
    assert {"ROW_SCOPE_CONFLICT", "GRADE_BASIS_CONFLICT"} <= set(result.issues)


def test_aggregates_do_not_become_details():
    item, proposal, text = example(row=("Total", *BODY[1:]))
    assert "ROW_SCOPE_CONFLICT" in assess_one(item, proposal, text).issues
    proposal.rows[0].category = "TOTAL"
    proposal.rows[0].role = "TOTAL"
    assert "OUTSIDE_DETAIL_SCOPE" in assess_one(item, proposal, text).issues


def test_cli_read_only_checked_count_and_opt_in(tmp_path, monkeypatch, capsys, sample):
    import json
    from datetime import date
    from types import SimpleNamespace

    from au_ree import semantic_audit
    from ingestion.national_roster import words
    from ingestion.registry import Publication, Registry
    from test_batch_pipeline import document

    root = tmp_path / "index"
    entry = document(tmp_path, sample, 0, external=False)["entry"]
    registry = Registry(root)
    publication = Publication.model_validate_json(json.dumps(entry["publication"]))
    receipt = registry.register(tmp_path, entry["filename"], publication)
    project = sample.projects[0]
    registry.link_research(
        receipt.occurrence_id, [project.project_id], json.dumps({"fixture": "synthetic"})
    )
    roster = SimpleNamespace(
        index={project.project_id: None},
        reserved=[],
        as_of=date.max,
        protected_sources=(set(), set()),
        projects=[
            SimpleNamespace(project_id=project.project_id, names={words(project.project_name)})
        ],
    )
    monkeypatch.setattr(semantic_audit, "load_roster", lambda: roster)
    load = semantic_audit.load_layout

    def with_caption(*args):
        [p] = load(*args)
        [t] = p.tables
        return (replace(p, tables=(replace(t, captions=(publication.title,)),)),)

    monkeypatch.setattr(semantic_audit, "load_layout", with_caption)
    args = [
        "--root",
        str(root),
        "--run",
        str(tmp_path),
        "--occurrence-id",
        str(receipt.occurrence_id),
    ]
    original = (root / "intake.sqlite").read_bytes()
    semantic_audit.main(args)
    key = json.loads(capsys.readouterr().out)["tables"][0]["source_id"]
    _, proposal, _ = example()
    proposal.source_id = key
    proposal.project.quote = project.project_name
    proposal.project.evidence_ids = proposal.table_evidence
    amount = proposal.columns[-1]
    amount.unit_id = "T1:R0:C3"
    amount.header_ids = [amount.unit_id]
    amount.value_ids = ["T1:R1:C3"]
    (tmp_path / "tables").mkdir()
    (tmp_path / "tables" / (key + ".json")).write_text(proposal.model_dump_json())
    for flags, expected in [([], 0), (["--check-mass"], 1)]:
        semantic_audit.main(args + ["--fixtures", str(tmp_path), "--source-id", key] + flags)
        report = json.loads(capsys.readouterr().out)
        assert report["validation"]["checked_rows"] == expected, report
        assert report["comparison"]["same"] == 1
        assert not report["publishable"]
        assert "raw" not in report["validation"]
    for invalid, expected_code in [
        ('{"invalid": "PRIVATE_MARKER"}', "INVALID_TABLE_PLAN"),
        (
            proposal.model_dump_json().replace("T1:R1:C1", "PRIVATE_MARKER"),
            "COLUMN_MAPPING_CONFLICT",
        ),
    ]:
        (tmp_path / "tables" / (key + ".json")).write_text(invalid)
        semantic_audit.main(args + ["--fixtures", str(tmp_path), "--source-id", key])
        answer = capsys.readouterr().out
        assert "PRIVATE_MARKER" not in answer
        rejection = json.loads(answer)
        assert rejection["status"] == "REJECTED" and rejection["reason"] == expected_code
        assert rejection["grid_pairs"] == 1 and not rejection["publishable"]
    assert (root / "intake.sqlite").read_bytes() == original


@pytest.mark.parametrize(
    "change,reason",
    [
        ("hidden", "CONTAINED_STATUS_CONFLICT"),
        ("repeated_header", "NATIVE_HEADER_CONFLICT"),
        ("different_table", "NATIVE_ROW_CONFLICT"),
        ("wrong_order", "NATIVE_ROW_CONFLICT"),
        ("claimed_date", "CONTEXT_EVIDENCE_CONFLICT"),
    ],
)
def test_do_not_borrow_a_different_panel_or_invent_context(change, reason):
    item, proposal, text = example(HEADERS[:-1], BODY[:-1])
    lines = text.splitlines()
    match change:
        case "hidden":
            lines.append("Contained TREO (kt)")
        case "repeated_header":
            lines.append(lines[-2])
        case "different_table":
            lines.insert(-1, "Example Bay Ore Reserves")
        case "wrong_order":
            lines[-2:] = lines[-2:][::-1]
        case "claimed_date":
            proposal.effective_date.status = "SUPPORTED"
            proposal.effective_date.quote = "2031-04-02"
            proposal.effective_date.evidence_ids = ["T1:B1"]
    assert reason in assess_one(item, proposal, "\n".join(lines)).issues


@pytest.mark.parametrize(
    "component,expected",
    [("TREO - CeO2 (ppm)", "TREO_SEMANTIC_CONFLICT"), ("MREO ppm", "MREO_EXCEEDS_TREO")],
)
def test_missing_model_column_cannot_hide_conflicting_component(component, expected):
    item, proposal, text = example(
        headers=(*HEAD, component),
        row=("Indicated", "1", "200", "201"),
        title="Mineral Resource Estimate",
    )
    assert expected in assess_one(item, proposal, text).issues


def test_percent_kt_and_reported_zero():
    headers = ("Category", "Tonnes (kt)", "TREO (%)", "Sc2O3 (ppm)", "Contained TREO (t)")
    assert assess_one(
        *example(headers, ("Indicated", "1,000", "0.1", "75", "1000"), title="MRE")
    ).checked
    zero = assess_one(*example(headers, ("Indicated", "1,000", "0.1", "75", "0"), title="MRE"))
    assert zero.mass_status == "ZERO_DENOMINATOR_REVIEW" and not zero.checked


def test_cutoff_panels_are_not_interchangeable():
    headers = (*HEAD, "Cut-off (ppm)")
    body = [("Indicated", "1", "200", "50"), ("Inferred", "2", "300", "100")]
    t = table(headers, body)
    [item] = table_inputs(SOURCE, (page(t),))
    _, proposal, _ = example(headers=headers, row=body[0], title=t.captions[0])
    proposal.source_id = item.source_id
    proposal.rows.append(
        proposal.rows[0].model_copy(
            update=dict(row_id="T1:R2", category="INFERRED", evidence_ids=["T1:R2:C0"])
        )
    )
    for col in proposal.columns:
        col.value_ids.append(col.value_ids[0].replace(":R1:", ":R2:"))
    text = "\n".join(
        ["Example Ridge Project", *t.captions, " ".join(headers), *(" ".join(row) for row in body)]
    )
    checks = assess(item, proposal, {1: text}, NAMES, {PROJECT}, units=UNITS)
    assert len(checks) == 2 and all("TABLE_SCOPE_CONFLICT" in c.issues for c in checks)


def test_ambiguous_row_scope_blocks_omitted_data_without_promoting_totals():
    item, proposal, text = example()
    proposal.rows[0].role = "COMBINED_CATEGORY"
    assert not assess_one(item, proposal, text).checked


def test_project_column_cannot_borrow_from_scope_or_another_table():
    item, proposal, text = example(
        headers=(*HEAD, "Project"), row=(*BODY[:3], "Unlisted Ridge"), title="MRE"
    )
    assert "PROJECT_CONFLICT" in assess_one(item, proposal, text).issues


def test_current_period_cannot_absorb_historical_source():
    assert "TABLE_SCOPE_CONFLICT" in assess_one(*example(title="MRE 2024 and 2025")).issues
