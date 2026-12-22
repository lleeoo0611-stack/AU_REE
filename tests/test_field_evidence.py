"""Company-independent synthetic field and document controls."""

import json
from dataclasses import replace
from decimal import Decimal

import pytest

from au_ree.field_audit import audit
from extraction.field_mapping import ROLES, compact_answer, document_request, table_request
from extraction.local_model import LARGE, load_local
from extraction.table_evidence import document_input
from ingestion.local_importer import Rights
from resolution.field_evidence import evaluate
from test_compact_evidence import pick as compact_pick
from test_geopackage import sample as sample
from test_semantic_validation import NAMES, PROJECT, UNITS
from test_table_evidence import SOURCE, page
from test_table_semantics import HEAD, table

RIGHTS = Rights(basis="synthetic", license_status="RESTRICTED", acquire=True, retain=True)


def example(headers=HEAD, row=("Indicated", "3", "1000"), title="Mineral Resource Estimate"):
    t = table(headers, [row], title=title)
    doc = document_input(SOURCE, (page(t),))
    text = "\n".join(("Example Ridge Project", title, " ".join(headers), " ".join(row)))
    return doc, {1: text}


def pick(req, **kwargs):
    if "amount" in req.options:
        kwargs["amount"] = {"?": "?", "absent": "absent"}.get(
            kwargs.get("contained", "?"), "present"
        )
        for k, v in list(kwargs.items()):
            if v.startswith("H"):
                kwargs[v] = ROLES[k]
    return json.dumps(
        {
            k: kwargs.get(k, "?" if "?" in v["enum"] else v["enum"][0])
            for k, v in req.schema["properties"].items()
        }
    )


def proposal(doc, **kwargs):
    req = document_request(doc)
    ctx = req.parse(pick(req, project="D1"))
    tab = table_request(doc, doc.tables[0], ctx)
    return tab.parse(field_response(tab, **kwargs))


def field_response(req, **kwargs):
    fields = dict(
        kind="resource",
        title="P3",
        project="P1",
        ore="H2",
        treo="H3",
        contained="absent",
        material="WHOLE_ORE",
        measurement="TOTAL",
    )
    if "T1:R1" in req.options:
        fields["T1:R1"] = "INDICATED"
    fields.update(kwargs)
    return pick(req, **fields)


def review(data, *, units=UNITS, linked=None, **kwargs):
    doc, pages = data
    return evaluate(
        doc.tables[0],
        proposal(doc, **kwargs),
        pages,
        NAMES,
        {PROJECT} if linked is None else linked,
        units=units,
    )


def test_unfamiliar_headers_visible_without_trusting_the_model():
    doc, pages = example(("Classification", "Dry inventory (Mt)", "Unfamiliar basket"))
    req = document_request(doc)
    tab = table_request(doc, doc.tables[0], req.parse(pick(req)))
    assert "Unfamiliar basket" in tab.payload
    assert "1000" not in json.dumps(json.loads(tab.payload)["columns"])
    assert {"ORE_MASS", "TREO", "CONTAINED_TREO"} <= set(tab.schema["properties"]["H3"]["enum"])
    fields = review((doc, pages))
    assert fields[0].raw_value == "3" and fields[1].raw_value == "1000"
    assert all(f.level == "L1" for f in fields)
    assert not any(f.normalized_value for f in fields)


def test_field_conflicts_do_not_erase_verified_siblings():
    ore, grade = review(example(("Class", "Tonnes (Mt)", "TREO (ppm) %")))
    assert ore.level == "L2" and not ore.issues and ore.normalized_value is None
    assert grade.level == "L1" and grade.issues
    assert ore.row_issues
    assert ore.evidence_ids and not ore.publishable and not ore.comparable


def test_units_are_opt_in_and_never_grant_comparability():
    unscaled = review(example(), units=None)
    assert {f.level for f in unscaled} == {"L2"}
    assert all(f.normalized_value is None for f in unscaled)
    ore, grade = review(example())
    assert grade.level == ore.level == "L3" and grade.normalized_value == Decimal("1000")
    assert grade.mass_status == "NOT_REPORTED"
    assert not grade.comparable and not grade.publishable


def test_unknown_duplicate_and_stale_ids_are_rejected():
    doc, _ = example()
    req = document_request(doc)
    for data in (
        pick(req, project="D999"),
        pick(req, project="Example Ridge"),
        pick(req, tag="old"),
        pick(req)[:-1] + ',"project":"?"}',
    ):
        with pytest.raises(ValueError):
            req.parse(data)
    with pytest.raises(ValueError):
        proposal(doc, H1="TREO")
    with pytest.raises(ValueError):
        proposal(doc, title="P777")
    other = replace(doc, document_sha256="0" * 64)
    with pytest.raises(ValueError):
        table_request(other, doc.tables[0], req.parse(pick(req)))


def test_ownership_and_arithmetic_are_independent_gates():
    bad = review(example(), linked=set())
    assert all("PROJECT_CONFLICT" in f.row_issues and f.level == "L2" for f in bad)
    bad = review(
        example((*HEAD, "Contained TREO (kt)"), ("Indicated", "3", "1000", "9")), contained="H4"
    )
    assert all(f.level == "L2" and "MASS_BALANCE_ERROR" in f.row_issues for f in bad)


def test_merged_or_blank_does_not_become_zero():
    ore, grade = review(example(row=("Indicated", "3", "")))
    assert grade.raw_value is None and grade.missing_reason and grade.level == "L1"
    assert ore.raw_value == "3"


def test_untrusted_weight_rejected_before_inference(tmp_path):
    (tmp_path / next(iter(LARGE))).write_bytes(b"other weights")
    with pytest.raises(ValueError, match="checksum"):
        load_local(tmp_path)


def test_two_tables_share_one_document_but_not_an_answer(tmp_path, monkeypatch):
    from au_ree import field_audit
    from extraction.semantic_comparison import from_grid
    from extraction.table_evidence import table_inputs
    from extraction.table_parser import rebuild

    rights = RIGHTS
    t = table(HEAD, [("Indicated", "3", "1000")])
    other = replace(t, ref="more", header_source="more")
    pages = (page(t, other),)
    doc = document_input(SOURCE, pages)
    assert doc.tables == tuple(table_inputs(SOURCE, pages))
    for src, grid in zip(doc.tables, rebuild(pages), strict=True):
        assert from_grid(src, tuple(grid)).source_id == src.source_id
    options = dict(source_id=None, fixtures=tmp_path, weights=None)

    def run(rights):
        return field_audit.audit(doc, rights, {}, NAMES, {PROJECT}, **options)

    def blocked(*a, **kw):
        pytest.fail("unexpected backend")

    monkeypatch.setattr(field_audit, "load_local", blocked)
    with pytest.raises(PermissionError):
        run(rights.model_copy(update={"retain": False}))
    with pytest.raises(FileNotFoundError):
        run(rights)
    folder = tmp_path / "fields"
    folder.mkdir()
    req = document_request(doc)
    raw = pick(req, project="D1")
    (folder / (req.source_id + ".json")).write_text(raw)
    ctx = req.parse(raw)
    first, second = [table_request(doc, t, ctx) for t in doc.tables]
    assert first.source_id != second.source_id
    for r in (first, second):
        (folder / (r.source_id + ".json")).write_text(pick(first))
    output = run(rights)
    assert len(output["trace"]) == 3 and output["model"] == "mock"
    assert [t["status"] for t in output["tables"]] == ["ABSTAIN", "REJECTED"]
    assert output["tables"][1]["reason"] == "UNKNOWN_EVIDENCE"
    assert not output["publishable"] and "Example Ridge" not in json.dumps(output)
    with pytest.raises(ValueError, match="SOURCE_CONFLICT"):
        evaluate(doc.tables[1], first.parse(pick(first)), {}, NAMES, {PROJECT})


def test_reordering_and_competing_evidence_do_not_change_identity():
    data = example(("TREO ppm", "Class", "Tonnes (Mt)"), ("1000", "Indicated", "3"))
    ore, grade = review(data, ore="H3", treo="H1")
    assert ore.raw_value == "3" and grade.raw_value == "1000"
    assert {ore.level, grade.level} == {"L3"}
    fields = review(data, ore="H1", treo="H3")
    assert all(f.issues and f.level == "L1" for f in fields)
    fields = review(data, ore="H3", treo="H1", project="?")
    assert all("PROJECT_CONFLICT" in f.row_issues for f in fields)


@pytest.mark.parametrize(
    "material,measurement",
    [("CONCENTRATE", "TOTAL"), ("WHOLE_ORE", "SOLUBLE"), ("UNKNOWN", "UNKNOWN")],
)
def test_grade_basis_conflicts_do_not_promote_ore(material, measurement):
    ore, grade = review(example(), material=material, measurement=measurement)
    assert ore.level == "L2" and grade.level == "L1"
    assert "GRADE_BASIS_CONFLICT" in grade.issues


def test_no_live_or_implicit_model_fallback():
    from au_ree.semantic_audit import main

    base = [
        "--root",
        ".",
        "--run",
        ".",
        "--occurrence-id",
        str(PROJECT),
        "--fields",
        "--all-tables",
    ]
    for flags in (
        ["--mode", "live"],
        ["--mode", "local"],
        ["--compact"],
        ["--compact", "--legacy-fields", "--fixtures", "."],
        ["--weights", "."],
        ["--mode", "local", "--weights", ".", "--fixtures", "."],
    ):
        with pytest.raises(SystemExit):
            main([*base, *flags])


def test_unapproved_weights_cannot_override_model(tmp_path):
    with pytest.raises(ValueError, match="Unexpected model"):
        load_local(tmp_path, {"other.gguf": "0" * 64})


@pytest.mark.parametrize("compact", [False, True])
def test_authorized_mock_cli_end_to_end(tmp_path, monkeypatch, capsys, sample, compact):
    from datetime import date
    from types import SimpleNamespace

    from au_ree import semantic_audit
    from ingestion.registry import Publication, Registry
    from test_batch_pipeline import document

    root = tmp_path / "index"
    entry = document(tmp_path, sample, 0, external=False)["entry"]
    reg = Registry(root)
    receipt = reg.register(
        tmp_path,
        entry["filename"],
        Publication.model_validate_json(json.dumps(entry["publication"])),
    )
    pid = sample.projects[0].project_id
    reg.link_research(receipt.occurrence_id, [pid], json.dumps({"fixture": "synthetic"}))
    roster = SimpleNamespace(
        index={pid: None},
        projects=[SimpleNamespace(project_id=pid, names={"example ridge"})],
        reserved=[],
        as_of=date.max,
        protected_sources=(set(), set()),
    )
    monkeypatch.setattr(semantic_audit, "load_roster", lambda: roster)
    ledger = root / "intake.sqlite"
    before = ledger.read_bytes()
    _, _, doc = semantic_audit.snapshot(
        root, tmp_path, receipt.document.sha256, receipt.publication.rights
    )
    folder = tmp_path / "fields"
    folder.mkdir()
    req = document_request(doc)
    raw = pick(req)
    (folder / (req.source_id + ".json")).write_text(raw)
    [src] = doc.tables
    tab = table_request(doc, src, req.parse(raw))
    (folder / (tab.source_id + ".json")).write_text(pick(tab, ore="H2", treo="H3"))
    if compact:
        dst = tmp_path / "compact"
        dst.mkdir()
        (dst / (src.source_id + ".json")).write_text(
            compact_pick(src, title="?", project="?", contained="?")
        )
    if not compact:
        from au_ree import field_audit

        events = []
        original, baseline = field_audit.evaluate, semantic_audit.from_grid

        def validate(*args, **kwargs):
            events.append("validate")
            assert args[1].row_roles is not None
            return original(*args, **kwargs)

        def compare(*args):
            events.append("baseline")
            return baseline(*args)

        monkeypatch.setattr(field_audit, "evaluate", validate)
        monkeypatch.setattr(semantic_audit, "from_grid", compare)
    semantic_audit.main(
        [
            *(["--compact"] if compact else []),
            "--root",
            str(root),
            "--run",
            str(tmp_path),
            "--fields",
            "--all-tables",
            "--occurrence-id",
            str(receipt.occurrence_id),
            "--fixtures",
            str(tmp_path),
        ]
    )
    out = json.loads(capsys.readouterr().out)
    if not compact:
        assert events == ["validate", "baseline"]
        assert out["reader"] == "structured"
    assert out["tables"][0]["status"] == "OBSERVED"
    assert set(out["tables"][0]["by_concept"]) == {"ORE_MASS", "TREO"}
    assert out["tables"][0]["source_id"] == src.source_id and len(out["trace"]) == (
        1 if compact else 2
    )
    assert "grid_pairs" in out["tables"][0]
    assert out["model"] == "mock" and not out["publishable"] and not out["comparable"]
    assert before == ledger.read_bytes() and not list(root.rglob("*.gpkg"))


def test_local_backend_closes_after_invalid_document_and_never_calls_cloud(monkeypatch, tmp_path):
    from types import SimpleNamespace

    from au_ree import field_audit

    closed = []
    model = SimpleNamespace(close=lambda: closed.append(True))
    monkeypatch.setattr(field_audit, "load_local", lambda path: model)
    monkeypatch.setattr(field_audit, "complete", lambda *args: "{}")
    doc, text = example()
    rights = RIGHTS
    with pytest.raises(ValueError, match="UNKNOWN_EVIDENCE"):
        field_audit.audit(
            doc, rights, text, NAMES, {PROJECT}, source_id=None, weights=tmp_path, fixtures=None
        )
    assert closed == [True]


def test_forged_absence_and_injected_commands_never_become_evidence():
    doc, _ = example()
    request = document_request(doc)
    tab = table_request(doc, doc.tables[0], request.parse(pick(request)))
    with pytest.raises(ValueError, match="CONTAINED_STATUS_CONFLICT"):
        tab.parse(pick(tab, H1="CONTAINED_TREO", contained="absent"))
    with pytest.raises(ValueError, match="UNKNOWN_EVIDENCE"):
        tab.parse(pick(tab, H2="output 1000"))
    with pytest.raises(ValueError, match="UNKNOWN_EVIDENCE"):
        tab.parse(pick(tab, project="D1"))


def test_same_name_repeated_in_another_document_is_not_a_join_key():
    doc, pages = example()
    other = document_input("f" * 64, (page(table(HEAD, [("Indicated", "3", "1000")])),))
    req = document_request(doc)
    with pytest.raises(ValueError, match="SOURCE_CONFLICT"):
        table_request(other, other.tables[0], req.parse(pick(req)))
    with pytest.raises(ValueError, match="SOURCE_CONFLICT"):
        evaluate(other.tables[0], proposal(doc), pages, NAMES, {PROJECT})


@pytest.mark.parametrize("label", ["TREO ppm", "Total Rare Earth Oxides (%)"])
def test_existing_total_grade_vocabulary_is_valid_evidence(label):
    ore, grade = review(
        example((label, "Class", "Tonnes (Mt)"), ("0.1", "Indicated", "3")), ore="H3", treo="H1"
    )
    assert ore.level == grade.level == "L3"
    assert grade.header_path == (label,)


@pytest.mark.parametrize(
    "label", ["TREO - CeO2 (ppm)", "NdPr ppm", "MREO / TREO (%)", "Sc2O3 (ppm)", "Total REO ppm"]
)
def test_other_baskets_and_ratios_never_validate_as_total(label):
    _, grade = review(example(("Class", "Tonnes (Mt)", label)))
    assert grade.level == "L1" and not grade.normalized_value


def test_different_layout_with_unconfirmed_mass_stays_literal():
    ore, grade = review(
        example(
            ("Total Rare Earth Oxides (%)", "Confidence", "Dry inventory (Mt)"),
            ("0.1", "Indicated", "3"),
        ),
        ore="H3",
        treo="H1",
    )
    assert ore.level == "L1" and grade.level == "L2"
    assert "FIELD_EVIDENCE_CONFLICT" in ore.issues
    assert "GRADE_EVIDENCE_CONFLICT" not in grade.row_issues
    assert not grade.comparable


def field_request(doc):
    req = document_request(doc)
    return table_request(doc, doc.tables[0], req.parse(pick(req)))


@pytest.mark.parametrize("duplicate,kept", [("TREO", "ORE_MASS"), ("ORE_MASS", "TREO")])
def test_isolate_repeated_role_without_selecting_a_winner(duplicate, kept):
    doc, pages = example()
    req = field_request(doc)
    raw = field_response(req, H1=duplicate)
    with pytest.raises(ValueError, match="COLUMN_MAPPING_CONFLICT"):
        req.parse(raw)
    answer = req.parse_fields(raw)
    assert answer == req.parse_fields(raw)
    assert len(answer.conflicts) == 1
    (conflict,) = answer.conflicts
    assert conflict.concept == duplicate and len(conflict.headers) == 2
    (field,) = evaluate(doc.tables[0], answer, pages, NAMES, {PROJECT}, units=UNITS)
    assert field.concept == kept and field.level == "L2"
    assert "COLUMN_MAPPING_CONFLICT" in field.row_issues
    assert field.mass_status == "NOT_CHECKED" and field.normalized_value is None
    assert not field.publishable and not field.comparable


def test_contained_conflict_blocks_math_but_keeps_unrelated_fields():
    doc, pages = example(HEAD + ("Contained TREO (kt)",), ("Indicated", "3", "1000", "3"))
    req = field_request(doc)
    raw = field_response(req, H4="CONTAINED_TREO")
    with pytest.raises(ValueError, match="CONTAINED_STATUS_CONFLICT"):
        req.parse(raw)
    answer = req.parse_fields(raw)
    assert dict(answer.entries)["contained"] == "?"
    fields = evaluate(doc.tables[0], answer, pages, NAMES, {PROJECT}, units=UNITS)
    assert [f.concept for f in fields] == ["ORE_MASS", "TREO"]
    assert all(f.level == "L2" and "CONTAINED_STATUS_CONFLICT" in f.row_issues for f in fields)
    assert all(f.mass_status == "NOT_CHECKED" for f in fields)


def test_collect_multiple_conflicts_and_reject_invalid_envelopes():
    doc, _ = example(HEAD + ("Other",), ("Indicated", "3", "1000", "4"))
    req = field_request(doc)
    raw = field_response(req, H1="TREO", H4="CONTAINED_TREO")
    assert {x.code for x in req.parse_fields(raw).conflicts} == {
        "COLUMN_MAPPING_CONFLICT",
        "CONTAINED_STATUS_CONFLICT",
    }
    for invalid in (
        raw[:-1] + ',"H1":"TREO"}',
        raw[:-1] + ',"H999":"OTHER"}',
        field_response(req, tag="stale"),
        field_response(req, project="D1"),
        field_response(req, H1="invented"),
        "[]",
    ):
        with pytest.raises(ValueError):
            req.parse_fields(invalid)


def test_compact_reuses_heading_namespace_and_strict_source_binding():
    from test_semantic_validation import example as compact_example

    src, _, native = compact_example()
    raw = compact_pick(src)
    answer = compact_answer(src, raw)
    fields = evaluate(src, answer, {1: native}, NAMES, {PROJECT}, units=UNITS)
    assert all(f.level == "L3" for f in fields)
    assert fields[0].evidence_ids[:2] == ("T1:CAPTION0", "T1:B0")
    with pytest.raises(ValueError, match="SOURCE_CONFLICT"):
        compact_answer(replace(src, parser="changed"), raw)
    with pytest.raises(ValueError, match="UNKNOWN_EVIDENCE"):
        compact_answer(src, compact_pick(src, ore="H999"))


def test_compact_same_header_two_roles_quarantines_both_only():
    from test_table_evidence import packet

    src = packet()
    raw = compact_pick(src, ore="H4", treo="H2", contained="H4")
    ans = compact_answer(src, raw)
    assert {f.concept for f in ans.conflicts} == {"ORE_MASS", "CONTAINED_TREO"}
    assert dict(ans.entries)["treo"] == "H2"
    assert all(dict(ans.entries)[s] == "?" for s in ("ore", "contained"))
    fields = evaluate(src, ans, {}, NAMES, {PROJECT}, units=UNITS)
    assert fields and all(f.concept == "TREO" and f.level == "L1" for f in fields)


def test_partial_grade_never_bypasses_basis():
    doc, pages = example()
    req = field_request(doc)
    ans = req.parse_fields(field_response(req, H1="ORE_MASS", material="CONCENTRATE"))
    (grade,) = evaluate(doc.tables[0], ans, pages, NAMES, {PROJECT}, units=UNITS)
    assert grade.level == "L1" and "GRADE_BASIS_CONFLICT" in grade.issues


def test_partial_audit_reports_conflicts_without_disclosure(tmp_path):

    doc, pages = example()
    d = document_request(doc)
    t = table_request(doc, doc.tables[0], d.parse(pick(d)))
    folder = tmp_path / "fields"
    folder.mkdir()
    for req, raw in [(d, pick(d)), (t, field_response(t, H1="TREO"))]:
        (folder / (req.source_id + ".json")).write_text(raw)
    rights = RIGHTS
    result = audit(
        doc,
        rights,
        pages,
        NAMES,
        {PROJECT},
        source_id=None,
        fixtures=tmp_path,
        weights=None,
        units=UNITS,
    )
    (entry,) = result["tables"]
    assert entry["status"] == "PARTIAL" and entry["levels"] == {"L2": 1}
    assert entry["conflicts"] == [
        {"concept": "TREO", "headers": ("H1", "H3"), "code": "COLUMN_MAPPING_CONFLICT"}
    ]
    assert entry["mass"] == {"NOT_CHECKED": 1} and "TREO" not in entry["by_concept"]
    assert "Indicated" not in json.dumps(result)


def test_compact_fields_share_grid_without_extra_document_pass(tmp_path):
    from au_ree.semantic_audit import bind_grid

    doc, pages = example()
    (src,) = doc.tables
    _, grid = bind_grid(
        (page(table(HEAD, [("Indicated", "3", "1000")], title="Mineral Resource Estimate")),),
        doc.tables,
        src.source_id,
    )
    rights = RIGHTS
    opts = dict(
        source_id=None, fixtures=tmp_path, weights=None, compact=True, grids={src.source_id: grid}
    )

    def run():
        return audit(doc, rights, pages, NAMES, {PROJECT}, **opts)

    with pytest.raises(FileNotFoundError):
        run()
    folder = tmp_path / "compact"
    folder.mkdir()
    fp = folder / (src.source_id + ".json")
    fp.write_text(compact_pick(src, contained="absent"))
    result = run()
    assert len(result["trace"]) == 1 and result["reader"] == "compact"
    (row,) = result["tables"]
    assert row["levels"] == {"L2": 2}
    assert row["grid_pairs"] == row["supported_pairs"] == row["shared_pairs"] == 1
    assert "Example Ridge" not in json.dumps(result)
    fp.write_text(compact_pick(src, treo="H888"))
    (row,) = run()["tables"]
    assert row["status"] == "REJECTED" and row["reason"] == "UNKNOWN_EVIDENCE"
    assert row["grid_pairs"] == 1 and "levels" not in row


def test_all_roles_contested_leave_no_fields_or_math():
    doc, pages = example(HEAD + ("Other",), ("Indicated", "3", "1000", "4"))
    req = field_request(doc)
    answer = req.parse_fields(field_response(req, H1="TREO", H4="ORE_MASS"))
    assert {x.concept for x in answer.conflicts} == {"ORE_MASS", "TREO"}
    assert not evaluate(doc.tables[0], answer, pages, NAMES, {PROJECT}, units=UNITS)


def test_ambiguous_ancillary_role_preserves_only_literal_pair():
    from resolution.field_evidence import supported_pairs

    doc, pages = example(HEAD + ("MREO ppm", "Other ppm"), ("Indicated", "3", "1000", "200", "40"))
    req = field_request(doc)
    answer = req.parse_fields(field_response(req, H4="MREO", H5="MREO"))
    fields = evaluate(doc.tables[0], answer, pages, NAMES, {PROJECT}, units=UNITS)
    assert {f.concept for f in fields} == {"ORE_MASS", "TREO"}
    assert {f.level for f in fields} == {"L2"}
    assert supported_pairs(fields) == {("T1:R1:C1", "T1:R1:C2")}
    assert all(
        f.mass_status == "NOT_CHECKED" and "COLUMN_MAPPING_CONFLICT" in f.row_issues for f in fields
    )
    assert not supported_pairs((fields[0], replace(fields[1], row_id="another")))
    assert not supported_pairs((fields[0], replace(fields[1], source_id="another")))


def test_compact_local_uses_one_bounded_request_and_checks_grid_first(monkeypatch, tmp_path):
    from unittest.mock import Mock

    from au_ree import field_audit
    from extraction.semantic_comparison import Projection

    doc, pages = example()
    (src,) = doc.tables
    rights = RIGHTS
    backend = Mock()
    generate = Mock(return_value=compact_pick(src, contained="absent"))
    monkeypatch.setattr(field_audit, "load_local", backend)
    monkeypatch.setattr(field_audit, "complete", generate)

    def run(grid):
        return field_audit.audit(
            doc,
            rights,
            pages,
            NAMES,
            {PROJECT},
            source_id=None,
            fixtures=None,
            weights=tmp_path,
            compact=True,
            grids={src.source_id: grid},
        )

    with pytest.raises(ValueError, match="SOURCE_CONFLICT"):
        run(Projection("stale", frozenset()))
    backend.assert_not_called()
    (row,) = run(Projection(src.source_id, frozenset()))["tables"]
    assert row["supported_pairs"] == 1 and row["shared_pairs"] == 0
    assert generate.call_count == 1 and generate.call_args.kwargs["max_tokens"] == 160
    backend.return_value.close.assert_called_once()


def test_structured_input_preserves_merged_headers_and_literals_before_inference(monkeypatch):
    from extraction.table_evidence import Fragment
    from test_table_evidence import grid

    doc = document_input(SOURCE, (page(grid()),))
    monkeypatch.setattr(Fragment, "semantic_cells", lambda *_: pytest.fail("premature rules"))
    req = field_request(doc)
    payload = json.loads(req.payload)
    (part,) = payload["parts"]
    assert part["page"] == 1 and part["header_origin"] == "T1"
    assert part["rows"]["T1:R0"][1] == ["H2", "Assay", 1, 2, "header"]
    assert part["rows"]["T1:R2"][1][:2] == ["H2", "810.00"]
    assert part["rows"]["T1:R2"][3][:2] == ["H4", "2,001"]
    assert "Cut-off uses" in req.payload and "box" not in req.payload
    assert "T1:R2" in req.options and "T1:R3" in req.options
    assert "T1:R0" not in req.options
    assert "tonnage_mt" not in req.payload


def test_model_row_decision_is_verified_without_rule_fallback(monkeypatch):
    from extraction import compact

    monkeypatch.setattr(compact, "_rows", lambda *_: pytest.fail("legacy reclassification"))
    data = example()
    assert all(f.level == "L3" for f in review(data))
    wrong = review(data, **{"T1:R1": "INFERRED"})
    assert all("ROW_SCOPE_CONFLICT" in f.row_issues for f in wrong)
    for label in ("?", "OTHER"):
        skipped = review(data, **{"T1:R1": label})
        assert skipped and all(f.normalized_value is None for f in skipped)
    assert all(f.normalized_value is None for f in wrong)


def test_structured_cannot_replay_legacy_or_accept_missing_or_invented_rows():
    doc, _ = example()
    req = document_request(doc)
    old = table_request(doc, doc.tables[0], req.parse(pick(req)), legacy=True)
    new = field_request(doc)
    assert old.source_id != new.source_id
    assert "parts" not in json.loads(old.payload)
    assert old.parse(field_response(old)).row_roles is None
    good = json.loads(field_response(new))
    for invalid in (
        json.loads(field_response(old)),
        {k: v for k, v in good.items() if k != "T1:R1"},
        good | {"T2:R1": "MEASURED"},
        good | {"T1:R1": "1000"},
        good | {"value": "1000"},
    ):
        with pytest.raises(ValueError, match="UNKNOWN_EVIDENCE"):
            new.parse_fields(json.dumps(invalid))


def test_model_marks_empty_total_heading_without_binding_it_as_a_value():
    t = table(HEAD, [("Total", "", ""), ("Indicated", "3", "1000")])
    doc = document_input(SOURCE, (page(t),))
    native = example()[1][1].replace("Indicated", "Total\nIndicated")
    answer = proposal(doc, **{"T1:R1": "OTHER", "T1:R2": "INDICATED"})
    fields = evaluate(doc.tables[0], answer, {1: native}, NAMES, {PROJECT}, units=UNITS)
    assert [(f.row_id, f.raw_value) for f in fields if f.level == "L3"] == [
        ("T1:R2", "3"),
        ("T1:R2", "1000"),
    ]
    wrong = proposal(doc, **{"T1:R1": "TOTAL", "T1:R2": "INDICATED"})
    assert not any(
        f.level == "L3"
        for f in evaluate(doc.tables[0], wrong, {1: native}, NAMES, {PROJECT}, units=UNITS)
    )


def test_missing_component_is_not_filled_by_legacy_mapping():
    data = example(HEAD + ("MREO ppm",), ("Indicated", "3", "1000", "200"))
    fields = review(data)
    assert len(fields) == 2 and all("INCOMPLETE_MAPPING" in f.row_issues for f in fields)
    assert all(f.normalized_value is None for f in fields)
    assert [f.level for f in review(data, H4="MREO")] == ["L3"] * 3


def test_structured_replay_preserves_continuation_identity_and_explicit_blank():
    from test_table_evidence import grid

    first = grid()
    more = replace(
        first,
        page=2,
        ref="more",
        header_source="more",
        header_page=2,
        captions=("Table A. continued",),
        headers=("",) * 4,
        notes=(),
        cells=tuple(replace(c, text="") if c.col == 2 else c for c in first.cells if not c.header),
    )
    doc = document_input(SOURCE, (page(first), page(more, n=2)))
    req = field_request(doc)
    start, end = json.loads(req.payload)["parts"]
    assert end["header_origin"] == start["id"] and end["page"] == 2
    assert end["rows"]["T2:R2"][2][:2] == ["H3", ""]
    assert {"T1:R2", "T2:R2"} <= req.options.keys()


@pytest.mark.parametrize("decision, clear", [("INDICATED", 1), ("MEASURED", 0), ("?", 0)])
def test_ordered_local_contract_and_separate_row_metric(monkeypatch, tmp_path, decision, clear):
    from unittest.mock import Mock

    from au_ree import field_audit

    doc, native = example()
    events = []
    model = Mock()
    monkeypatch.setattr(field_audit, "load_local", lambda _: model)

    def generate(model, instructions, payload, schema, **options):
        if "parts" not in json.loads(payload):
            events.append("document")
            return pick(document_request(doc))
        assert "1000" in payload and "T1:R1" in schema["required"]
        events.append("table")
        return field_response(field_request(doc), **{"T1:R1": decision})

    monkeypatch.setattr(field_audit, "complete", generate)

    def read():
        events.append("readback")
        return native

    report = audit(
        doc, RIGHTS, read, NAMES, {PROJECT}, source_id=None, fixtures=None, weights=tmp_path
    )
    assert events == ["document", "table", "readback"]
    model.close.assert_called_once()
    (item,) = report["tables"]
    assert item["supported_pairs"] == 1 and item["clear_detail_pairs"] == clear
    assert item["row_decisions"] == {decision: 1}
    assert "1000" not in json.dumps(report) and not report["publishable"]
