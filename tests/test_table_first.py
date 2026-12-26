"""Synthetic controls for isolated header, label and context inference."""

import json
from dataclasses import replace
from unittest.mock import Mock

import pytest

from au_ree.field_audit import audit
from extraction.table_evidence import document_input
from extraction.table_first import header_request, row_request, select, supplement
from resolution.field_evidence import evaluate, supported_pairs
from test_field_evidence import NAMES, PROJECT, RIGHTS, example, field_response, pick
from test_table_evidence import SOURCE, grid, page
from test_table_semantics import HEAD, table


def respond(req):
    if "amount" in req.options:
        return field_response(req, project="?")
    if "R1" in req.options:
        return pick(req, R1="I")
    return pick(req, project="P1")


def test_separate_inputs_no_body_values_or_prose():
    doc, _ = example(row=("Indicated", "1234.56", "98,765"))
    source = doc.tables[0]
    header = header_request(source)
    rows = row_request(source)
    assert "Tonnes (Mt)" in header.payload and "Indicated" not in header.payload
    assert "Indicated" in rows.payload and "Tonnes (Mt)" not in rows.payload
    for req in (header, rows):
        assert all(s not in req.payload for s in ("1234.56", "98,765", "Example Ridge"))
        assert "P1" not in req.options.get("project", [])
    assert header.source_id != rows.source_id
    assert "P3" in header.options["title"]
    assert "P1" not in header.options["project"]


def test_unknown_ids_numbers_and_stale_answers_fail_closed():
    doc, _ = example()
    t = doc.tables[0]
    h = header_request(t)
    r = row_request(t)
    for raw in [
        pick(r, R1="1000"),
        pick(r, tag="stale"),
        pick(r)[:-1] + ',"R9":"I"}',
        pick(r)[:-1] + ',"R1":"M"}',
    ]:
        with pytest.raises(ValueError):
            select(t, Mock(side_effect=[respond(h), raw]))
    with pytest.raises(ValueError, match="UNKNOWN_EVIDENCE"):
        select(t, Mock(return_value=field_response(h, project="P1")))


def test_context_only_after_missing_evidence_and_cannot_rewrite():
    doc, native = example()
    t = doc.tables[0]
    ask = Mock(side_effect=respond)
    answer = select(t, ask)
    assert ask.call_count == 2
    fields = evaluate(t, answer, native, NAMES, {PROJECT})
    assert all("PROJECT_CONFLICT" in f.row_issues for f in fields)
    req = supplement(t, answer)
    assert set(req.options) == {"tag", "project"} and "Example Ridge" in req.payload
    assert "1000" not in req.payload
    with pytest.raises(ValueError):
        req.parse(respond(req)[:-1] + ',"ore":"H3"}')
    complete = replace(answer, entries=tuple((dict(answer.entries) | {"project": "P1"}).items()))
    assert supplement(t, complete) is None
    assert supported_pairs(fields) == {("T1:R1:C1", "T1:R1:C2")}


@pytest.mark.parametrize("arm, calls, clear", [("C", 2, 0), ("D", 3, 1)])
def test_audit_and_replay(tmp_path, arm, calls, clear):
    doc, native = example()
    src = doc.tables[0]
    folder = tmp_path / "fields"
    folder.mkdir()
    answer = select(src, respond)
    for req in (header_request(src), row_request(src), supplement(src, answer)):
        (folder / (req.source_id + ".json")).write_text(respond(req))
    report = audit(
        doc,
        RIGHTS,
        native,
        NAMES,
        {PROJECT},
        source_id=None,
        weights=None,
        fixtures=tmp_path,
        table_first=arm,
    )
    (row,) = report["tables"]
    assert len(report["trace"]) == calls
    assert row["clear_detail_pairs"] == clear
    assert row["supported_pairs"] == 1
    assert not report["publishable"] and not report["comparable"]
    assert row["mass"] == {"NOT_CHECKED": 1}
    assert "Example Ridge" not in json.dumps(report)


def test_merged_header_path_and_neighbour_scope():
    first = grid()
    second = replace(first, ref="other", header_source="other", captions=("Other project",))
    doc = document_input(SOURCE, (page(first, second),))
    req = header_request(doc.tables[0])
    paths = json.loads(req.payload)["headers"]
    assert paths["H2"] == ["Assay", "TREO (ppm)"] and paths["H3"] == ["Assay", "Sc2O3 (ppm)"]
    assert "Other project" not in req.payload
    assert "810.00" not in row_request(doc.tables[0]).payload


def test_scenario_parents_stay_distinct_and_never_form_a_cross_pair():
    from extraction.table_first import grouped_columns
    from test_table_evidence import cell

    t = table(
        ("Class", "Ore Mt", "TREO ppm", "Ore Mt", "TREO ppm"),
        [("Measured", "2", "400", "3", "500")],
    )
    t = replace(
        t,
        cells=(
            cell(0, 1, "Case A", span=2, header=True),
            cell(0, 3, "Case B", span=2, header=True),
            *(replace(c, row=c.row + 1, end_row=c.end_row + 1) for c in t.cells),
        ),
    )
    src = document_input(SOURCE, (page(t),)).tables[0]
    h = header_request(src)
    ans = h.parse_fields(field_response(h, project="?", H4="ORE_MASS", H5="TREO"))
    assert [(g["ore"], g["treo"]) for g in grouped_columns(src, ans)] == [
        ("H2", "H3"),
        ("H4", "H5"),
    ]
    assert dict(ans.entries)["ore"] == dict(ans.entries)["treo"] == "?"


def test_section_reference_is_adjacent_local_and_corroborated():
    from extraction.field_mapping import mapped_rows
    from test_table_evidence import cell

    t = table(HEAD, [("", "", ""), ("Zone", "2", "400"), ("Total", "2", "400")])
    src = document_input(
        SOURCE, (page(replace(t, cells=(*t.cells, cell(1, 0, "Indicated", span=3, section=True)))),)
    ).tables[0]
    req = row_request(src)
    assert "I@R1" in req.options["R2"] and "I@R1" not in req.options["R3"]

    def read(choice):
        return select(
            src,
            Mock(side_effect=[respond(header_request(src)), pick(req, R1="O", R2=choice, R3="T")]),
        )

    assert "T1:R1:C0" in mapped_rows(src, read("I@R1"))[1].evidence_ids
    with pytest.raises(ValueError, match="ROW_SCOPE_CONFLICT"):
        read("F@R1")


@pytest.mark.parametrize(
    "flags",
    [
        ["--check-mass"],
        ["--compact"],
        ["--legacy-fields"],
        ["--mode", "live"],
        ["--weights", "."],
    ],
)
def test_cli_rejects_incompatible_modes(flags):
    from au_ree.semantic_audit import main

    with pytest.raises(SystemExit):
        main(
            [
                "--root",
                ".",
                "--run",
                ".",
                "--occurrence-id",
                str(PROJECT),
                "--fields",
                "--source-id",
                "table",
                "--table-first",
                "D",
                *flags,
            ]
        )


def test_no_context_fallback_for_reserves_missing_passages_or_stale_sources():
    doc, _ = example()
    src = doc.tables[0]
    answer = select(src, respond)
    reserve = replace(answer, entries=tuple((dict(answer.entries) | {"kind": "reserve"}).items()))
    assert supplement(src, reserve) is None
    with pytest.raises(ValueError, match="SOURCE_CONFLICT"):
        supplement(replace(src, parser="other"), answer)
    bare = replace(src, parts=(replace(src.parts[0], context=()),))
    assert supplement(bare, replace(answer, binding=bare.source_id)) is None


@pytest.mark.parametrize("arm", ["C", "D"])
def test_no_implicit_live_and_missing_grid_cannot_trigger_inference(tmp_path, arm):
    doc, native = example()
    source = doc.tables[0]
    options = dict(source_id=None, fixtures=tmp_path, weights=None, table_first=arm)
    with pytest.raises(FileNotFoundError):
        audit(doc, RIGHTS, native, NAMES, {PROJECT}, **options)
    for headers, reason in [(True, "NO_DATA_CELLS"), (False, "NO_HEADER_EVIDENCE")]:
        part = source.parts[0]
        blank = replace(part, cells=tuple(c for c in part.cells if c.header == headers))
        changed = replace(doc, tables=(replace(source, parts=(blank,)),))
        report = audit(changed, RIGHTS, native, NAMES, {PROJECT}, **options)
        assert not report["trace"] and report["tables"][0]["reason"] == reason


@pytest.mark.parametrize("arm", ["C", "D"])
def test_native_displacement_remains_blocked(tmp_path, arm):
    doc, native = example()
    source = doc.tables[0]
    folder = tmp_path / "fields"
    folder.mkdir()
    for req in (
        header_request(source),
        row_request(source),
        supplement(source, select(source, respond)),
    ):
        (folder / (req.source_id + ".json")).write_text(respond(req))
    for text in (native[1].replace("3 1000", "1000 3"), native[1] + "\nIndicated 3 1000"):
        r = audit(
            doc,
            RIGHTS,
            {1: text},
            NAMES,
            {PROJECT},
            source_id=None,
            weights=None,
            fixtures=tmp_path,
            table_first=arm,
        )
        (row,) = r["tables"]
        assert row["supported_pairs"] == row["clear_detail_pairs"] == 0
        assert row["field_issues"]["NATIVE_ROW_CONFLICT"]


def test_named_competing_project_is_not_reassigned(tmp_path):
    from uuid import UUID

    doc, native = example(title="Remote Hills Mineral Resource Estimate")
    src = doc.tables[0]
    folder = tmp_path / "fields"
    folder.mkdir()
    h = header_request(src)
    r = row_request(src)
    for req, raw in [(h, field_response(h, project="P3")), (r, respond(r))]:
        (folder / (req.source_id + ".json")).write_text(raw)
    others = NAMES | {UUID(int=912): {"remote hills"}}
    out = audit(
        doc,
        RIGHTS,
        native,
        others,
        {PROJECT},
        source_id=src.source_id,
        weights=None,
        fixtures=tmp_path,
        table_first="D",
    )
    (row,) = out["tables"]
    assert not row["context_requested"] and len(out["trace"]) == 2
    assert "PROJECT_CONFLICT" in row["row_issues"] and not row["clear_detail_pairs"]


def test_missing_context_response_must_not_fall_back(tmp_path):
    doc, native = example()
    src = doc.tables[0]
    folder = tmp_path / "fields"
    folder.mkdir()
    for req in [header_request(src), row_request(src)]:
        (folder / (req.source_id + ".json")).write_text(respond(req))
    with pytest.raises(FileNotFoundError):
        audit(
            doc,
            RIGHTS,
            native,
            NAMES,
            {PROJECT},
            source_id=None,
            weights=None,
            fixtures=tmp_path,
            table_first="D",
        )
