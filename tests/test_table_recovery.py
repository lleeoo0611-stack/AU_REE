"""Independent, synthetic controls for evidence recovery and rejection."""

from dataclasses import replace

import pytest

from extraction.compact import contract, expand
from extraction.semantic import readback
from test_compact_evidence import pick
from test_semantic_validation import HEADERS, assess_one, example
from test_table_evidence import packet


@pytest.mark.parametrize(
    "label,qty", [("MREO", "MREO"), ("NdPr", "NDPR"), ("U", "U"), ("Th", "TH")]
)
def test_compact_binds_unique_secondary_cells(label, qty):
    src, _, text = example(
        headers=(*HEADERS[:3], label + " ppm", HEADERS[4]), title="Mineral Resource Estimate"
    )
    proposal = expand(src, pick(src), {"example ridge"})
    assert any(v.cell_id == "T1:R1:C3" and v.quantity == qty for v in readback(src, proposal))
    assert assess_one(src, proposal, text).checked
    assert not assess_one(src, proposal, text.replace("770", "777")).checked


def test_repeated_unit_and_conflicting_parent():
    source = packet()
    [part] = source.parts

    def modified(unit):
        cells = tuple(
            replace(c, text="Assay " + unit) if c.text == "Assay" else c for c in part.cells
        )
        return replace(source, parts=(replace(part, cells=cells),))

    src = modified("(ppm)")
    plan = expand(src, pick(src, ore="H4", treo="H2", contained="absent"))
    assert plan.columns[1].unit_id == "T1:R1:C1"
    assert len(readback(src, plan)) == 4
    assert "H2" not in contract(modified("%"))["properties"]["treo"]["enum"]


def test_introduction_requires_a_bound_single_owner():
    src, _, text = example(title="Mineral Resources")
    [part] = src.parts
    lead = "The following table presents mineral resources for Example Ridge."
    intro = replace(part.context[0], kind="TEXT", text=lead)
    src = replace(src, parts=(replace(part, context=(intro, *part.context[1:])),))
    native = text.replace("Example Ridge Project", lead)
    proposal = expand(src, pick(src, title="P1", project="P2"), {"example ridge"})
    assert assess_one(src, proposal, native).checked
    assert not assess_one(src, proposal, native.replace(lead, "")).checked
    assert not assess_one(
        src, proposal, native.replace(lead, lead + "\nExample Bay Ore Reserve")
    ).checked


def test_row_and_panel_have_separate_diagnostics():
    src, plan, text = example()
    interrupted = text.replace("Indicated", "Other table\nIndicated")
    issues = assess_one(src, plan, interrupted).issues
    assert "NATIVE_PANEL_CONFLICT" in issues
    assert "NATIVE_ROW_MISSING" not in issues
    assert "NATIVE_ROW_MISSING" in assess_one(src, plan, text.replace("1020", "1021")).issues
    assert assess_one(src, plan, text.replace("Example Ridge", "Example\nRidge")).checked
    assert assess_one(src, plan, text.replace("Sc2O3 (ppm)", "Sc2O3\n(ppm)")).checked
    assert not assess_one(src, plan, text.replace("Sc2O3 (ppm)", "Sc2O3\n(%)")).checked


def test_layout_retry_only_on_invalid_structure():
    from extraction.layout_comparison import compare_layout
    from test_table_evidence import SOURCE, grid, page

    t = grid()
    original = page(t)

    def fail():
        pytest.fail("valid layout should not trigger FAST")

    assert compare_layout(SOURCE, original, fail)["status"] == "NOT_NEEDED"
    overlapping = replace(t, cells=(*t.cells, t.cells[-1]))
    result = compare_layout(SOURCE, page(overlapping), lambda: original)
    assert result["status"] == "COMPARED"
    assert result["accurate"]["invalid"] == 1 and not result["fast"]["invalid"]
    with pytest.raises(ValueError, match="SOURCE_CONFLICT"):
        compare_layout(SOURCE, page(overlapping), lambda: replace(original, number=2))


def test_promote_only_complete_unit_band_without_changing_evidence():
    from extraction.table_evidence import table_inputs
    from test_table_evidence import SOURCE, cell, grid, page

    t = replace(
        grid(),
        headers=("JORC", "Grade", "Ore"),
        cells=(
            cell(0, 0, "JORC", header=True),
            cell(0, 1, "TREO", header=True),
            cell(0, 2, "Ore", header=True),
            cell(1, 0, "Category"),
            cell(1, 1, "ppm"),
            cell(1, 2, "Mt"),
            cell(2, 0, "Measured"),
            cell(2, 1, "500"),
            cell(2, 2, "2"),
        ),
    )
    [src] = table_inputs(SOURCE, (page(t),))
    plan = expand(src, pick(src, ore="H3", treo="H2", contained="absent"))
    assert {v.unit for v in readback(src, plan)} == {"Mt", "ppm"}
    assert src.index()["T1:R1:C1"].header is False
    assert plan.columns[1].header_ids == ["T1:R0:C1", "T1:R1:C1"]
    bad = replace(
        t, cells=tuple(replace(c, text="5 ppm") if c.text == "ppm" else c for c in t.cells)
    )
    [other] = table_inputs(SOURCE, (page(bad),))
    assert contract(other)["properties"]["treo"]["enum"] == ["?"]


def test_native_replay_has_no_numeric_path_and_locks_the_original_line(monkeypatch):
    from evaluation.vertify_compact import source_replay
    from extraction import resource_tables
    from extraction.logical_evidence import fingerprint, text_fingerprints
    from test_resource_tables import CAPTION, DATA, HEAD, extract
    from test_table_evidence import SOURCE, page

    text = "\n".join((CAPTION, HEAD, DATA))
    [record] = extract(text).rows
    key = fingerprint(
        SOURCE, 1, 3, DATA, record.cells["tonnage"].header, record.cells["treo"].header
    )
    monkeypatch.setattr(resource_tables, "_record", lambda *a: pytest.fail("arithmetic"))
    monkeypatch.setattr(
        resource_tables.UnitNormalizer, "convert", lambda *a, **k: pytest.fail("conversion")
    )
    assert key in text_fingerprints(SOURCE, [text])
    for other in (text.replace("1,000", "1,001"), "\n" + text, text.replace("ppm", "%")):
        assert key not in text_fingerprints(SOURCE, [other])
    assert key not in text_fingerprints("c" * 64, [text])
    row = dict(project_id="example", page=1, anchor_id=key, anchor_kind="TEXT_LINE", level="A")
    reference = {"documents": {SOURCE: {"rows": [row, row]}}}
    match = source_replay(SOURCE, [text], page(), reference, ["example"])
    assert match == dict(historical_lines=1, reproduced_lines=1, regraded=False)
    assert not source_replay(SOURCE, [text], page(), reference, ["other"])["reproduced_lines"]
    row["level"] = "C"
    assert not source_replay(SOURCE, [text], page(), reference, ["example"])["historical_lines"]


def test_project_cell_must_be_witnessed_and_cannot_supply_a_title():
    from test_semantic_validation import BODY, NEIGHBOUR

    src, _, text = example((*HEADERS, "Project"), (*BODY, "Example Ridge"))
    props = contract(src)["properties"]
    assert "P3" in props["project"]["enum"] and "P3" not in props["title"]["enum"]
    proposal = expand(src, pick(src, project="P3"), {"example ridge"})
    assert proposal.project.evidence_ids == ["T1:R1:C5"]
    assert assess_one(src, proposal, text).checked
    missing = text.replace("1 Example Ridge", "1 Example Bay")
    for check in (
        assess_one(src, proposal, missing),
        assess_one(src, proposal, text, linked={NEIGHBOUR}),
    ):
        assert "PROJECT_CONFLICT" in check.issues


def test_duplicate_secondary_is_never_guessed():
    from test_semantic_validation import BODY

    src, _, _ = example((*HEADERS, "Th ppm", "Th ppm"), (*BODY, "10", "20"))
    with pytest.raises(ValueError, match="AMBIGUOUS_COLUMN"):
        expand(src, pick(src))


def test_target_counts_exclude_neighbours_and_do_not_regrade():
    from evaluation.vertify_compact import detail_counts
    from resolution.semantic_validation import assess
    from test_semantic_validation import NAMES, NEIGHBOUR, PROJECT

    src, plan, text = example()
    checks = assess(src, plan, {1: text}, NAMES, {PROJECT, NEIGHBOUR})
    assert detail_counts(plan, checks, NAMES[PROJECT]) == dict(
        target_details=1, target_without_conflicts=1, regraded=False
    )
    assert not detail_counts(plan, checks, NAMES[NEIGHBOUR])["target_details"]
    checks = assess(src, plan, {1: text}, NAMES, {NEIGHBOUR})
    assert not detail_counts(plan, checks, NAMES[PROJECT])["target_details"]
