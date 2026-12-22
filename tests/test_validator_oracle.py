"""Known input controls for the diagnostic reader. No model calls."""

import json
from dataclasses import replace

import pytest

from au_ree.validator_oracle import Reference, compare
from extraction.semantic_comparison import Projection
from test_compact_evidence import pick
from test_field_evidence import NAMES, PROJECT, example


def reference(table, **kwargs):
    return Reference(
        **(
            dict(
                source_id=table.source_id,
                target=PROJECT,
                material="WHOLE_ORE",
                measurement="TOTAL",
                title="P3",
                project="P1",
                ore="H2",
                treo="H3",
                contained="absent",
                details={"T1:R1": "INDICATED"},
            )
            | kwargs
        )
    )


def replay(data, *, edit=lambda text: text, model=None, **kwargs):
    doc, native = data
    ref = reference(doc.tables[0], **kwargs)
    return compare(doc, ref, {1: edit(native[1])}, NAMES, {PROJECT}, compact_raw=model)


def test_three_arms_do_not_leak_the_answer_or_invoke_arithmetic(monkeypatch):
    from resolution import semantic_validation

    monkeypatch.setattr(semantic_validation, "mass_balance", lambda *a: pytest.fail("arithmetic"))
    data = example()
    src = data[0].tables[0]
    grid = Projection(src.source_id, frozenset({("T1:R1:C1", "T1:R1:C2")}))
    ref = reference(src)
    out = compare(
        data[0],
        ref,
        data[1],
        NAMES,
        {PROJECT},
        grid=grid,
        compact_raw=pick(src, contained="absent"),
    )
    for key in ("oracle", "grid", "compact"):
        assert out[key]["accepted"] == out[key]["supported_pairs"] == 1
    assert "Example Ridge" not in json.dumps(out) and "1000" not in json.dumps(out)
    assert not out["publishable"] and not out["regraded"]
    empty = replay(data)
    assert empty["compact"] is None and empty["grid"] is None


@pytest.mark.parametrize(
    "edit,issue",
    [
        (lambda t: t + "\nOther table\nContained metal inventory", "CONTAINED_STATUS_CONFLICT"),
        (lambda t: t.replace("Indicated", "intervening note\nIndicated"), "NATIVE_PANEL_CONFLICT"),
        (lambda t: t.replace("Indicated 3 1000", "Indicated 1000 3"), "NATIVE_ROW_CONFLICT"),
        (lambda t: t + "\nIndicated 3 1000", "NATIVE_ROW_DUPLICATE"),
    ],
)
def test_one_change_at_a_time(edit, issue):
    result = replay(example(), edit=edit)["oracle"]
    assert result["accepted"] == 0 and result["issues"][issue] == 1


def test_unknown_role_differs_from_a_contradiction():
    unknown = replay(example(("Class", "Dry inventory (Mt)", "TREO ppm")))["oracle"]
    opposite = replay(example(("Class", "Tonnes (Mt)", "NdPr ppm")))["oracle"]
    assert unknown["roles"]["ore"] == "UNKNOWN"
    assert opposite["roles"]["treo"] == "CONTRADICTION"
    assert not unknown["accepted"] and not opposite["accepted"]


def test_stale_sources_unknown_evidence_and_missing_rows_are_not_rejections():
    for override in [
        dict(source_id="0" * 64),
        dict(ore="H999"),
        dict(ore="H3"),
        dict(project="P999"),
        dict(details={"T1:R99": "MEASURED"}),
    ]:
        with pytest.raises(ValueError):
            replay(example(), **override)


def test_aggregate_and_wrong_class_are_not_details():
    result = replay(example(row=("Total", "3", "1000")))["oracle"]
    assert result["accepted"] == 0
    assert not replay(example(), details={"T1:R1": "INFERRED"})["oracle"]["accepted"]


def test_negative_replay_cannot_change_the_oracle():
    data = example()
    src = data[0].tables[0]
    out = replay(data, model=pick(src, contained="absent", project="?"))
    assert not out["compact"]["accepted"] and out["oracle"]["accepted"] == 1
    with pytest.raises(ValueError):
        replay(data, model=pick(replace(src, parser="other"), contained="absent"))


def test_repeated_role_is_not_an_oracle_success():
    from extraction.field_mapping import document_request, table_request
    from test_field_evidence import field_response
    from test_field_evidence import pick as field_pick

    doc, native = example()
    src = doc.tables[0]
    req = document_request(doc)
    doc_raw = field_pick(req)
    tab = table_request(doc, src, req.parse(doc_raw), legacy=True)

    def test_response(raw):
        return compare(doc, reference(src), native, NAMES, {PROJECT}, two_stage_raw=(doc_raw, raw))

    assert test_response(field_response(tab))["two_stage"]["accepted"] == 1
    out = test_response(field_response(tab, H1="TREO"))
    assert out["two_stage"]["accepted"] == 0 and out["oracle"]["accepted"] == 1
    with pytest.raises(ValueError, match="UNKNOWN_EVIDENCE"):
        test_response(field_response(tab, tag="stale"))


def test_incompatible_fraction_is_excluded_before_validation():
    out = replay(example(), material="HEAVY_MINERAL_FRACTION")
    assert out["scope"] == "OUTSIDE_BASIS" and out["oracle"] is None


def test_source_grid_and_target_guards():
    from uuid import UUID

    doc, native = example()
    src = doc.tables[0]

    def run(grid):
        return compare(doc, reference(src), native, NAMES, {PROJECT}, grid=grid)

    with pytest.raises(ValueError, match="SOURCE_CONFLICT"):
        replay(example(), target=UUID(int=99))
    with pytest.raises(ValueError, match="SOURCE_CONFLICT"):
        run(Projection("stale", frozenset()))
    with pytest.raises(ValueError, match="INVALID_GRID_PAIR"):
        run(Projection(src.source_id, frozenset({("T1:R0:C1", "T1:R1:C2")})))
    assert run(Projection(src.source_id, frozenset()))["grid"]["stage"] == "NO_GRID_PAIR"
    wrong = run(Projection(src.source_id, frozenset({("T1:R1:C2", "T1:R1:C1")})))
    assert wrong["grid"]["accepted"] == 0 and wrong["oracle"]["accepted"] == 1


def test_private_cli_requires_explicit_source_and_emits_counts_only(monkeypatch, tmp_path, capsys):
    from io import StringIO
    from types import SimpleNamespace

    from evaluation import vertify_validator_oracle as cli
    from test_field_evidence import RIGHTS
    from test_table_evidence import page
    from test_table_semantics import HEAD, table

    doc, native = example()
    ref = reference(doc.tables[0])
    pages = (page(table(HEAD, [("Indicated", "3", "1000")])),)
    roster = SimpleNamespace(projects=[SimpleNamespace(project_id=PROJECT, names=NAMES[PROJECT])])
    monkeypatch.setattr(cli, "load_roster", lambda: roster)
    monkeypatch.setattr(cli, "research_sources", lambda *_: {"digest": (RIGHTS, {PROJECT})})
    monkeypatch.setattr(cli, "snapshot", lambda *_: (b"", pages, doc))
    monkeypatch.setattr(cli, "native_pages", lambda *_: native)
    args = ["--root", str(tmp_path), "--digest", "digest", "--run", str(tmp_path)]
    with pytest.raises(SystemExit):
        cli.main(args)
    monkeypatch.setattr(cli.sys, "stdin", StringIO(ref.model_dump_json()))
    cli.main(["--live", *args])
    text = capsys.readouterr().out
    assert json.loads(text)["oracle"]["accepted"] == 1
    assert "Example Ridge" not in text and not list(tmp_path.iterdir())
    monkeypatch.setattr(cli.sys, "stdin", StringIO('{"title":"P2",' + ref.model_dump_json()[1:]))
    with pytest.raises(ValueError, match="DUPLICATE_KEY"):
        cli.main(["--live", *args])


def test_isolated_row_can_be_blocked_by_a_separate_empty_summary():
    from extraction.table_evidence import document_input
    from test_table_evidence import SOURCE, page
    from test_table_semantics import HEAD, table

    original = example()
    doc = document_input(
        SOURCE, (page(table(HEAD, [("Indicated", "3", "1000"), ("Total", "", "")])),)
    )
    result = replay((doc, {1: original[1][1] + "\nTotal"}))["oracle"]
    assert result["intact"] == 1 and result["accepted"] == 0
    assert result["stage"] == "READBACK" and result["issues"]["INCOMPLETE_MAPPING"] == 1


def test_class_in_caption_is_not_a_row_label():
    data = example(
        ("Cut-off", "Tonnes (Mt)", "TREO ppm"),
        ("100", "3", "1000"),
        title="Indicated Mineral Resource Estimate",
    )
    result = replay(data)["oracle"]
    assert result["intact"] == 1 and result["accepted"] == 0
    assert result["stage"] == "ASSEMBLY" and result["issues"]["EMPTY_MAPPING"] == 1
