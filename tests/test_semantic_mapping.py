"""One synthetic table request, no domain answers in its input and no publication."""

import json
from dataclasses import replace
from types import SimpleNamespace

import pytest

from extraction.llm_provider import Provider
from extraction.semantic import TablePlan, readback
from extraction.table_evidence import table_inputs
from schemas import load_config
from test_table_evidence import SOURCE, grid, packet, page
from unit.test_mapper import receipt as receipt


def plan(item):
    def claim(text, key):
        return dict(status="SUPPORTED", quote=text, evidence_ids=[key])

    return dict(
        source_id=item.source_id,
        status="SUPPORTED",
        table_type="MINERAL_RESOURCE",
        table_evidence=["T1:CAPTION0"],
        project=claim("Example Ridge", "T1:B0"),
        deposit=claim("South Body", "T1:B1"),
        effective_date=claim("2031-04-02", "T1:B1"),
        cutoff=claim("TREO + Sc2O3", "T1:FOOTNOTE0"),
        scenario=dict(status="UNRESOLVED", quote=None, evidence_ids=[]),
        grade=dict(
            material="WHOLE_ORE",
            measurement="TOTAL",
            method="UNSPECIFIED",
            scandium="UNSPECIFIED",
            cerium="UNSPECIFIED",
            yttrium="UNSPECIFIED",
            evidence_ids=["T1:R1:C1", "T1:FOOTNOTE0"],
        ),
        contained_status="NOT_REPORTED",
        rows=[
            dict(row_id=f"T1:R{i}", role="DETAIL", category=category, evidence_ids=[f"T1:R{i}:C0"])
            for i, category in ((2, "INDICATED"), (3, "INFERRED"))
        ],
        columns=[
            dict(
                field="ORE_MASS",
                header_ids=["T1:R0:C3", "T1:R1:C3"],
                unit_id="T1:R1:C3",
                value_ids=["T1:R2:C3", "T1:R3:C3"],
            ),
            dict(
                field="TREO",
                header_ids=["T1:R0:C1", "T1:R1:C1"],
                unit_id="T1:R1:C1",
                value_ids=["T1:R2:C1", "T1:R3:C1"],
            ),
        ],
    )


def replay(receipt, tmp_path, factory=None, mode="mock"):
    settings = load_config().llm.llm.model_copy(deep=True)
    settings.offline.fixtures_path = str(tmp_path)
    provider = Provider(
        settings, mode=mode, client_factory=factory or (lambda: pytest.fail("network"))
    )
    [item] = table_inputs(receipt.document.sha256, (page(grid()),))
    return provider, item


def test_table_mock_reads_literal_cells_once_and_never_approves(receipt, tmp_path):
    provider, item = replay(receipt, tmp_path)
    with pytest.raises(FileNotFoundError):
        provider.table(receipt, item)
    (tmp_path / "tables").mkdir()
    path = tmp_path / "tables" / (item.source_id + ".json")
    path.write_text(json.dumps(plan(item)))
    run = provider.table(receipt, item)
    assert run == provider.table(receipt, item)
    assert [(v.cell_id, v.raw, v.unit) for v in run.values] == [
        ("T1:R2:C3", "2,001", "kt"),
        ("T1:R3:C3", "3,001", "kt"),
        ("T1:R2:C1", "810.00", "ppm"),
        ("T1:R3:C1", "930", "ppm"),
    ]
    assert run.plan.grade.scandium == "UNSPECIFIED"
    assert run.plan.cutoff.quote == "TREO + Sc2O3"
    assert run.plan.contained_status == "NOT_REPORTED" and not run.publishable
    assert run.trace["mode"] == "mock" and run.trace["source_id"] == item.source_id
    assert "810.00" not in json.dumps(run.trace)
    path.write_text(json.dumps({**plan(item), "source_id": "0" * 64}))
    with pytest.raises(ValueError, match="SOURCE"):
        provider.table(receipt, item)


@pytest.mark.parametrize(
    "change",
    [
        lambda p: p["columns"][0].update(value="123"),
        lambda p: p["columns"][0].update(value_ids=["missing", "T1:R3:C3"]),
        lambda p: p["columns"][0].update(value_ids=["T1:R2:C2", "T1:R3:C3"]),
        lambda p: p["columns"][1].update(header_ids=["T1:R1:C1"]),
        lambda p: p["columns"][1].update(unit_id="T1:R1:C2"),
        lambda p: p["columns"][0].update(value_ids=["T1:R2:C3", "T1:R2:C3"]),
        lambda p: p["columns"].append(p["columns"][0]),
        lambda p: p["columns"].pop(),
        lambda p: p["rows"].pop(),
        lambda p: p["rows"][0].update(evidence_ids=["T1:R3:C0"]),
        lambda p: p["grade"].update(evidence_ids=["invented"]),
        lambda p: p["project"].update(quote="Other Ridge"),
        lambda p: p["deposit"].update(status="UNRESOLVED"),
        lambda p: p.update(contained_status="SUPPORTED"),
        lambda p: p.update(status="AMBIGUOUS"),
    ],
)
def test_unbound_incomplete_or_contradictory_responses_fail_closed(change):
    source = packet()
    response = plan(source)
    change(response)
    with pytest.raises(ValueError):
        readback(source, TablePlan.model_validate(response))


def test_model_cannot_apply_a_previous_mapping_after_a_source_change():
    old = packet()
    [new] = table_inputs(SOURCE, (page(replace(grid(), notes=("Different estimate",))),))
    with pytest.raises(ValueError, match="SOURCE"):
        readback(new, TablePlan.model_validate(plan(old)))


def test_provider_uses_structured_table_request_and_honors_rights(receipt, tmp_path):
    calls = []

    def send(**kwargs):
        calls.append(kwargs)
        return SimpleNamespace(status="completed", output_text=json.dumps(plan(item)))

    provider, item = replay(
        receipt, tmp_path, lambda: SimpleNamespace(responses=SimpleNamespace(create=send)), "live"
    )
    with pytest.raises(PermissionError):
        provider.table(receipt, item)
    assert not calls
    receipt.publication.rights.license_status = receipt.document.license_status = "VERIFIED"
    receipt.publication.rights.external_llm_allowed = receipt.document.external_llm_allowed = True
    with pytest.raises(ValueError, match="SOURCE"):
        provider.table(receipt, replace(item, document_sha256="0" * 64))
    assert not calls
    run = provider.table(receipt, item)
    [request] = calls
    assert not request["store"] and not run.publishable
    assert request["text"]["format"]["schema"] == TablePlan.model_json_schema()
    assert request["text"]["format"]["strict"] is True
    assert request["input"] == item.prompt()
    assert "Echo project" not in request["instructions"]
    assert "project" not in json.loads(request["input"])
    assert len(run.values) == 4


@pytest.mark.parametrize("reason", ["AMBIGUOUS", "UNRESOLVED", "NOT_REPORTED"])
def test_abstention_has_no_values(reason):
    item = packet()
    response = dict(plan(item), status=reason, rows=[], columns=[])
    assert readback(item, TablePlan.model_validate(response)) == ()


def test_one_quantity_cannot_jump_to_another_column_for_a_later_row():
    item = packet()
    data = plan(item)
    data["columns"][1]["value_ids"].pop()
    data["columns"].append(
        dict(
            field="TREO",
            header_ids=["T1:R0:C1", "T1:R1:C2"],
            unit_id="T1:R1:C2",
            value_ids=["T1:R3:C2"],
        )
    )
    with pytest.raises(ValueError, match="COLUMN"):
        readback(item, TablePlan.model_validate(data))


def test_merged_header_does_not_identify_one_of_two_unlabelled_siblings():
    t = grid()
    t = replace(
        t,
        cells=tuple(
            replace(c, text="Grade ppm") if c.row == 0 and c.col == 1 else c
            for c in t.cells
            if not (c.row == 1 and c.col in (1, 2))
        ),
    )
    [item] = table_inputs(SOURCE, (page(t),))
    data = plan(item)
    data["grade"]["evidence_ids"] = ["T1:R0:C1"]
    data["columns"][1].update(header_ids=["T1:R0:C1"], unit_id="T1:R0:C1")
    with pytest.raises(ValueError, match="HEADER"):
        readback(item, TablePlan.model_validate(data))


def test_synthetic_split_reordered_continuation_and_negative_control():
    from pathlib import Path

    from evaluation.vertify_semantic_baseline import independent
    from test_table_evidence import cell

    split = json.loads(Path("tests/fixtures/extraction/semantic_split.json").read_text())
    independent(**split)
    assert split["history"][0]["document_sha256"] == SOURCE
    trial, control = split["trial"]
    t = replace(
        grid(),
        headers=("TREO %", "Category", "Mass Mt"),
        captions=("Mineral resources at Synthetic Plateau",),
        notes=(),
        cells=(
            cell(0, 0, "TREO %", header=True),
            cell(0, 1, "Category", header=True),
            cell(0, 2, "Mass Mt", header=True),
            cell(1, 0, "0.0450"),
            cell(1, 1, "Measured"),
            cell(1, 2, "8"),
        ),
    )
    next_page = replace(
        t,
        page=2,
        ref="continuation",
        header_page=2,
        header_source="continuation",
        captions=("continued",),
        headers=("",) * 3,
        cells=(cell(0, 0, "0.070"), cell(0, 1, "Inferred"), cell(0, 2, "4")),
    )
    [item] = table_inputs(
        trial["document_sha256"],
        (replace(page(t), blocks=()), replace(page(next_page, n=2), blocks=())),
    )
    response = plan(item)
    absent = dict(status="UNRESOLVED", quote=None, evidence_ids=[])
    response.update(
        project=dict(status="SUPPORTED", quote=trial["project"], evidence_ids=["T1:CAPTION0"]),
        deposit=absent,
        cutoff=absent,
        effective_date=absent,
        rows=[
            dict(row_id=r, role="DETAIL", category=c, evidence_ids=[r + ":C1"])
            for r, c in [("T1:R1", "MEASURED"), ("T2:R0", "INFERRED")]
        ],
        columns=[
            dict(
                field=f,
                header_ids=[f"T1:R0:C{i}"],
                unit_id=f"T1:R0:C{i}",
                value_ids=[f"T1:R1:C{i}", f"T2:R0:C{i}"],
            )
            for f, i in [("TREO", 0), ("ORE_MASS", 2)]
        ],
    )
    response["grade"].update(material="UNKNOWN", evidence_ids=["T1:R0:C0"])
    readings = readback(item, TablePlan.model_validate(response))
    assert [(r.raw, r.unit) for r in readings] == [
        ("0.0450", "%"),
        ("0.070", "%"),
        ("8", "Mt"),
        ("4", "Mt"),
    ]
    [unrelated] = table_inputs(
        control["document_sha256"],
        (
            replace(
                page(replace(t, captions=("Exploration target at Synthetic Hollow",))), blocks=()
            ),
        ),
    )
    response["source_id"] = unrelated.source_id
    with pytest.raises(ValueError, match="CLAIM"):
        readback(unrelated, TablePlan.model_validate(response))
