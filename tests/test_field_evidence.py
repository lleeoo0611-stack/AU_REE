"""Company-independent synthetic field and document controls."""

import json
from dataclasses import replace
from decimal import Decimal

import pytest

from extraction.field_mapping import ROLES, document_request, table_request
from extraction.local_model import LARGE, load_local
from extraction.table_evidence import document_input
from resolution.field_evidence import evaluate
from test_geopackage import sample as sample
from test_semantic_validation import NAMES, PROJECT, UNITS
from test_table_evidence import SOURCE, page
from test_table_semantics import HEAD, table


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
    fields.update(kwargs)
    return tab.parse(pick(tab, **fields))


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
    from ingestion.local_importer import Rights

    rights = Rights(basis="synthetic", license_status="RESTRICTED", acquire=True, retain=True)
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
        ["--weights", "."],
        ["--mode", "local", "--weights", ".", "--fixtures", "."],
    ):
        with pytest.raises(SystemExit):
            main([*base, *flags])


def test_unapproved_weights_cannot_override_model(tmp_path):
    with pytest.raises(ValueError, match="Unexpected model"):
        load_local(tmp_path, {"other.gguf": "0" * 64})


def test_authorized_mock_cli_end_to_end(tmp_path, monkeypatch, capsys, sample):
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
    semantic_audit.main(
        [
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
    assert out["tables"][0]["status"] == "OBSERVED"
    assert set(out["tables"][0]["by_concept"]) == {"ORE_MASS", "TREO"}
    assert out["tables"][0]["source_id"] == src.source_id and len(out["trace"]) == 2
    assert out["model"] == "mock" and not out["publishable"] and not out["comparable"]
    assert before == ledger.read_bytes() and not list(root.rglob("*.gpkg"))


def test_local_backend_closes_after_invalid_document_and_never_calls_cloud(monkeypatch, tmp_path):
    from types import SimpleNamespace

    from au_ree import field_audit
    from ingestion.local_importer import Rights

    closed = []
    model = SimpleNamespace(close=lambda: closed.append(True))
    monkeypatch.setattr(field_audit, "load_local", lambda path: model)
    monkeypatch.setattr(field_audit, "complete", lambda *args: "{}")
    doc, text = example()
    rights = Rights(basis="synthetic", license_status="RESTRICTED", acquire=True, retain=True)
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
