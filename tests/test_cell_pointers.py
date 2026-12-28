"""Synthetic contract tests. No documents, weights, inference or publication."""

import json
from dataclasses import replace
from unittest.mock import Mock

import pytest

from extraction import local_model
from extraction.cell_candidates import CellText, candidates, normalize_cell
from extraction.cell_pointers import map_table, plan_table
from extraction.table_evidence import Fragment, GridCell, Passage, TableInput
from extraction.table_windows import Window, windows


def cell(row, col, text, *, header=False, section=False, height=1, width=1):
    return GridCell(
        f"id-{row}-{col}",
        f"row-{row}",
        row,
        row + height,
        col,
        col + width,
        text,
        header,
        False,
        section,
    )


def grid(cells):
    context = (Passage("cap", "CAPTION", "Synthetic mineral resources"),)
    part = Fragment("t", 1, "grid", "t", max(c.end_col for c in cells), context, tuple(cells))
    return TableInput("f" * 64, (part,), "synthetic")


def sample(rows, sections=1):
    cells = [
        cell(0, 0, "Classification", header=True, height=2),
        cell(0, 1, "Resource", header=True, width=2),
        cell(1, 1, "Mt", header=True),
        cell(1, 2, "TREO ppm", header=True),
    ]
    i = 2
    for section in range(sections):
        cells.append(cell(i, 0, f"Zone {section}", section=True, width=3))
        i += 1
        for _ in range(rows):
            cells.extend([cell(i, 0, "Inferred¹"), cell(i, 1, "12 Mt"), cell(i, 2, "1,250 ppm*")])
            i += 1
    return grid(cells)


class Backend:
    """Deterministic token stand-in to exercise planning at fixed capacities."""

    def __init__(self, limit=4096):
        self.limit = limit
        self.calls = 0

    def tokenize(self, text, *, add_bos, special):
        assert not add_bos and special
        return range((len(text) + 2) // 3)

    def n_ctx(self):
        return self.limit

    def reset(self):
        self.calls += 1


@pytest.mark.parametrize(
    "label,ore,grade",
    [
        ("Inferred", "12", "1,250"),
        ("Inferred", "12 Mt", "1,250"),
        ("Inferred", "12", "1,250 ppm"),
        ("Inferred", "12", "1,250*"),
        ("Inferred¹", "12", "1,250"),
        ("Inferred¹", "12 Mt", "1,250 ppm*"),
    ],
)
def test_candidate_coverage(label, ore, grade):
    pool = candidates((cell(0, 0, label), cell(0, 1, ore), cell(0, 2, grade)))
    assert pool.categories == ("R1C1",)
    assert pool.numbers == ("R1C2", "R1C3")
    assert not pool.domains


def test_original_unit_and_precision_are_lossless():
    raw = "  1,250.00\u00a0ppm*† "
    assert normalize_cell(raw) == CellText(raw, "1,250.00", "ppm", "*†", "numeric")
    assert normalize_cell("Inferred¹").value_text == "Inferred"
    assert normalize_cell("−.50E+2 wt%‡").value_text == "−.50E+2"
    assert normalize_cell("1.2%").unit == "%"
    assert not candidates((cell(0, 0, "Measured + Indicated¹"), cell(1, 0, "Total*"))).categories


@pytest.mark.parametrize(
    "bad", ["1,25", "1 2", "Nd2O3", "12 ppm Mt", "1–2", "<5", "2 Mt?", "ppm", "*", ""]
)
def test_ambiguous_text_is_not_numeric(bad):
    assert not candidates((cell(0, 0, bad),)).numbers


def pointer(row):
    return dict(
        classification_cell=f"R{row}C1",
        domain_cell=None,
        tonnage_cell=f"R{row}C2",
        treo_cell=f"R{row}C3",
    )


def test_one_call_and_unmodified_grid(monkeypatch):
    table = sample(1)
    model = Backend()
    answer = Mock(return_value=json.dumps(dict(details=[pointer(4)] * 2)))
    monkeypatch.setattr(local_model, "complete", answer)
    (detail,) = map_table(table, model, native_lines=("native heading",))
    assert detail.classification.text == "Inferred¹"
    assert detail.tonnage.text == "12 Mt"
    assert detail.treo is table.parts[0].cells[-1]
    assert model.calls == answer.call_count == 1
    _, _, payload, schema = answer.call_args.args
    assert 'R4 | C1="Inferred¹" | C2="12 Mt" | C3="1,250 ppm*"' in payload
    assert "native heading" in payload
    fields = schema["properties"]["details"]["items"]["properties"]
    assert fields["tonnage_cell"]["enum"] == ["R4C2", "R4C3"]
    assert fields["classification_cell"]["enum"] == ["R4C1"]
    assert answer.call_args.kwargs["max_tokens"] == 640


def test_dynamic_budget_and_lossless_reassembly(monkeypatch):
    table = sample(24, 2)
    (large,) = plan_table(table, Backend(16384))
    assert large.max_tokens > 640
    model = Backend(1450)
    plan = plan_table(table, model)
    assert len(plan) > 2
    for w in plan:
        assert w.input_tokens + w.max_tokens <= model.n_ctx()
        assert "C2-C3[H]" in w.payload and "Resource > TREO ppm" in w.payload
        assert w.payload.count("[S]") == 1
        assert "Synthetic mineral resources" in w.payload

    def fake(model, instructions, payload, schema, *, max_tokens):
        categories = schema["properties"]["details"]["items"]["properties"]["classification_cell"][
            "enum"
        ]
        return json.dumps(dict(details=[pointer(int(k[1:].split("C")[0])) for k in categories]))

    monkeypatch.setattr(local_model, "complete", fake)
    actual = map_table(table, model)
    assert model.calls == len(plan)
    assert [d.treo for d in actual] == [c for c in table.parts[0].cells if c.text == "1,250 ppm*"]
    assert len(actual) == 48


def test_natural_boundaries_preferred():
    table = sample(3, 3)

    def fit(cells):
        if len(cells) <= 4 + 2 * (1 + 3 * 3) + 3:
            return Window(cells, "", 1, 1)
        return None

    first, second = windows(table.parts[0].cells, fit)
    assert [c.text for c in first.cells if c.row_section] == ["Zone 0", "Zone 1"]
    assert [c.text for c in second.cells if c.row_section] == ["Zone 2"]


def test_spans_and_horizontal_parent_repeated():
    cells = [
        cell(0, 0, "Measured¹", header=True, width=2),
        cell(0, 2, "Indicated", header=True, width=2),
    ]
    for row in range(1, 9):
        if row % 2:
            cells.append(cell(row, 4, "Material", height=2))
        cells.extend(cell(row, col, "2") for col in range(4))
    plan = plan_table(grid(cells), Backend(1200))
    assert len(plan) > 1
    for w in plan:
        assert candidates(w.cells).categories == ("R1C1", "R1C3")
        rows = {c.row for c in w.cells if not c.header}
        assert all((r + 1 if r % 2 else r - 1) in rows for r in rows)


def test_preflight_fails_without_partial_inference(monkeypatch):
    backend = Backend(1200)
    answer = Mock()
    monkeypatch.setattr(local_model, "complete", answer)
    cells = sample(4, 2).parts[0].cells
    with pytest.raises(ValueError, match="ROW_EXCEEDS_CONTEXT"):
        map_table(grid([*cells[:-1], replace(cells[-1], text="9" * 8000)]), backend)
    with pytest.raises(ValueError, match="AMBIGUOUS_CELL"):
        map_table(grid([*cells, replace(cells[-1], id="other")]), backend)
    answer.assert_not_called()


@pytest.mark.parametrize(
    "entries",
    [
        [dict(pointer(4), classification_cell="R4C2")],
        [dict(pointer(4), treo_cell="R4C2")],
        [dict(pointer(4), domain_cell="R4C1")],
        [dict(pointer(4), amount="12")],
        [pointer(4), dict(pointer(4), classification_cell="R5C1")],
    ],
)
def test_reject_invalid_or_conflicting_ids(monkeypatch, entries):
    monkeypatch.setattr(
        local_model, "complete", Mock(return_value=json.dumps(dict(details=entries)))
    )
    with pytest.raises(ValueError, match="INVALID|CONFLICTING"):
        map_table(sample(2), Backend())


def test_cross_window_reference_rejected(monkeypatch):
    first = json.dumps(dict(details=[pointer(4)]))
    monkeypatch.setattr(local_model, "complete", Mock(return_value=first))
    backend = Backend(1300)
    with pytest.raises(ValueError, match="INVALID_POINTER"):
        map_table(sample(30), backend)
    assert backend.calls == 2


def test_optional_native_summary_cannot_force_splitting():
    (one,) = plan_table(sample(2), Backend(), native_lines=("oversized " * 5000,))
    assert "Native reconstruction" not in one.payload
    assert "R5 |" in one.payload


def test_no_guessing_when_no_candidates_or_multiple_grids(monkeypatch):
    answer = Mock()
    monkeypatch.setattr(local_model, "complete", answer)
    with pytest.raises(ValueError, match="NO_CANDIDATES"):
        map_table(grid([cell(0, 0, "Inferred"), cell(0, 1, "1"), cell(0, 2, "<5")]), Backend())
    t = sample(2)
    with pytest.raises(ValueError, match="EXPECTED_ONE_GRID"):
        map_table(replace(t, parts=t.parts * 2), Backend())
    answer.assert_not_called()


def test_truncated_second_chunk_aborts(monkeypatch):
    answer = Mock(
        side_effect=[json.dumps(dict(details=[pointer(4)])), ValueError("INCOMPLETE_RESPONSE")]
    )
    monkeypatch.setattr(local_model, "complete", answer)
    with pytest.raises(ValueError, match="INCOMPLETE_RESPONSE"):
        map_table(sample(30), Backend(1300))
    assert answer.call_count == 2
