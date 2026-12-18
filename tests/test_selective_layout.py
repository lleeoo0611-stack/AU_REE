"""Synthetic document screens and selective OCR regression tests."""

from extraction.layout_quality import priority_pages

TABLE = "Class     Tonnes (Mt)   TREO (ppm)\nIndicated   2     500\nInferred   1     300"


def test_prioritize_table_rows_and_separate_them_from_prose():
    pages = [
        "Inferred resources of 2 Mt at 500 ppm TREO. See annual report.",
        TABLE,
        "Annual report " * 10,
        "Table 3. Mineral Resource Estimate\nTREO (ppm)  Tonnes (Mt)\nMeasured\n1   300",
        "Mineral resources and reserves are defined by JORC.",
    ]
    assert set(priority_pages(pages)) == {2, 4}


def test_screen_keeps_multilevel_headers_and_marked_continuations():
    pages = [
        "Resource estimate\nTREO\nClassification    (Mt)\nMeasured   3    600",
        "Table 4 (continued)\nInferred   2   300",
        "Unrelated",
    ]
    assert set(priority_pages(pages)) == {1, 2}


def test_image_routing_requires_evidence_beyond_an_empty_page():
    assert not priority_pages(["", "\n  ", "Annual report"])
    assert 2 in priority_pages(["Table 2. Mineral Resource Estimate continued on next page", ""])


def test_horizontal_categories_need_measurements_not_just_names():
    high = "Measured    Indicated     Inferred\n3 Mt 500 ppm TREO   2 Mt 600 ppm TREO"
    assert set(priority_pages([high, "Measured and indicated tonnes of TREO are not given"])) == {1}


def test_ignore_isolated_decoration_and_keep_safety_checks():
    from extraction.layout_quality import focused_ocr

    assert not focused_ocr(("LOW_GRADE",), ("ADJACENT",), False)
    assert not focused_ocr(("IMAGE_TABLE",), ("ADJACENT",), False)
    assert not focused_ocr(("MISSING_GRID",), ("GRADE_TONNAGE",), False)
    assert focused_ocr(("IMAGE_TABLE",), ("RESOURCE",), True)
    assert focused_ocr(("MISSING_GRID",), ("GRADE_TONNAGE",), True)
    for reason in ("SCAN", "GARBLED", "LAYOUT_FAILED", "UNIT_CONFLICT", "UNRESOLVED_CATEGORY"):
        assert focused_ocr((reason,), (), False) == (reason,)


def test_volatile_reader_uses_selected_pages_only_and_binds_inputs():
    from hashlib import sha256

    import pytest

    from extraction.document_layout import ConvertedPage, PriorityReader
    from test_layout_recovery import layout

    calls = []
    digest = sha256(b"test").hexdigest()

    def convert(data, n):
        calls.append(n)
        return ConvertedPage(layout(), sha256(data).hexdigest(), "poor")

    with pytest.raises(ValueError):
        PriorityReader(convert).analyze(b"changed", digest, [TABLE], [])
    with pytest.raises(ValueError, match="layout source"):
        PriorityReader(lambda *args: ConvertedPage(layout(), "f" * 64, "poor")).analyze(
            b"test", digest, [TABLE], []
        )
    assert calls == []
    reader = PriorityReader(convert)
    result = reader.analyze(b"test", digest, [TABLE, "Other narrative"], [])
    assert calls == [1]
    assert set(result.pages) == {1}
    assert result.pages[1].ocr_reasons and not reader.candidate_words(result)
    assert result.pages[1].word_hash is None
    with pytest.raises(ValueError):
        reader.analyze(b"test", digest, ["Other", TABLE], [])


def test_volatile_ocr_called_once_only_for_required_pages():
    from hashlib import sha256

    from extraction.document_layout import ConvertedPage, PriorityReader

    calls = []
    reader = PriorityReader(
        lambda data, n: ConvertedPage(None, sha256(data).hexdigest(), None),
        lambda data, n: calls.append(n) or (),
    )
    r = reader.analyze(b"x", sha256(b"x").hexdigest(), [TABLE, "unrelated"], [])
    assert calls == [1] and r.pages[1].word_hash
    assert r.pages[1].ocr_reasons == ("LAYOUT_FAILED",)
    assert any(i.code == "LAYOUT_FAILED" for i in r.recovery.issues)


def test_missing_or_unit_only_header_blocks_absence_and_ore_label_works():
    from test_disclosures import inspect
    from test_table_semantics import table

    for label in ("", "kt", " (ppm) ", "t"):
        rows = inspect(
            table(
                ("Class", "Ore tonnes (t)", "TREO ppm", label), [("Indicated", "2000", "500", "3")]
            )
        )
        assert not any(r.level in {"A", "B"} for r in rows)
    (good,) = inspect(
        table(("Class", "Ore tonnes (t)", "TREO ppm"), [("Indicated", "2000", "500")])
    )
    assert good.level == "B"
    (missing,) = inspect(
        table(("Class", "Tonnes (Mt)", "TREO ppm", ""), [("Indicated", "2", "500", "3")])
    )
    assert "INCOMPLETE_COLUMN_INVENTORY" in missing.reasons and missing.level == "C"


def test_bound_project_column_is_local_and_cannot_defeat_conflict():
    from test_row_evidence import A, Cached, read
    from test_table_semantics import table

    def target(name, caption):
        grid = table(
            ("Project", "Class", "Tonnes (Mt)", "TREO ppm"),
            [(name, "Measured", "2", "500")],
            title=caption,
        )
        return read("Measured 2 500", reader=Cached(grid)).rows[0]

    row = target("Alpha", "Mineral Resource Estimate")
    assert row.project_id == str(A) and row.assignment == "ROW"
    conflict = target("Alpha", "Beta Mineral Resource Estimate")
    assert conflict.project_id is None and "PROJECT_CONFLICT" in conflict.reasons
    blank = target("", "Alpha Mineral Resource Estimate")
    assert blank.project_id is None and "UNKNOWN_PROJECT_CELL" in blank.reasons
    unknown = target("Outside", "Alpha Mineral Resource Estimate")
    assert unknown.project_id is None and unknown.level not in ("A", "B")


def test_section_does_not_leak_past_another_table_or_comparison():
    from test_row_evidence import GOOD, HEAD, SAMPLE, read

    text = (
        "Alpha Project\n"
        + SAMPLE.replace("Alpha ", "")
        + "\nTable 2 Mineral Resources\n"
        + HEAD
        + "\n"
        + GOOD
    )
    assert read(text).rows[-1].level == "C"
    assert read("Peer comparison\n" + SAMPLE).rows[0].project_id is None


def test_read_only_snapshot_does_not_initialize_or_write(tmp_path):
    import pytest

    from ingestion.registry import Registry

    with pytest.raises(FileNotFoundError):
        Registry.research_snapshot(tmp_path)
    assert not list(tmp_path.iterdir())
    db = Registry(tmp_path)
    path = tmp_path / "intake.sqlite"
    before = path.read_bytes()
    assert Registry.research_snapshot(tmp_path) == db.current_research() == []
    assert before == path.read_bytes()
    (tmp_path / "intake.sqlite-wal").touch()
    with pytest.raises(ValueError):
        Registry.research_snapshot(tmp_path)


def test_read_only_benchmark_requires_rights_and_explicit_mode(tmp_path):
    import pytest

    from au_ree.national import main

    for options in ([], ["--mode", "live"], ["--local-rights-confirmed"]):
        with pytest.raises(SystemExit):
            main(["audit-tables", "--index", str(tmp_path), "--assets", str(tmp_path), *options])
    assert not list(tmp_path.iterdir())


def test_shortlist_distinguishes_missing_visuals_from_semantic_gaps():
    from extraction.layout_quality import focused_ocr

    def shortlist(*codes):
        return focused_ocr(codes, ("RESOURCE",), True, selective=True)

    assert not shortlist("UNRESOLVED_TABLE", "UNRESOLVED_GRID_ROW")
    assert not shortlist("IMAGE_TABLE", "LOW_GRADE")
    assert shortlist("IMAGE_TABLE", "MISSING_HEADER_CONTEXT")
    assert shortlist("UNRESOLVED_TABLE", "MISSING_GRID")
    assert shortlist("GARBLED")
    assert shortlist("VALUE_CONFLICT", "UNRESOLVED_TABLE")
    assert shortlist("MISSING_NUMBERS")
    assert shortlist("UNIT_MISSING_ORE_MASS")


def test_audit_counts_unique_projects_across_documents_and_protects_denominator(
    monkeypatch, tmp_path
):
    from hashlib import sha256
    from types import SimpleNamespace

    import pytest

    from au_ree import document_audit as app
    from test_row_evidence import HELD, NAMES, SAMPLE, A, B

    roster = SimpleNamespace(
        projects=[
            SimpleNamespace(project_id=k, names=v, scope="PROJECT") for k, v in NAMES.items()
        ],
        reserved=[HELD],
    )
    texts = [SAMPLE, SAMPLE + "\nSecond occurrence"]
    docs = {sha256(t.encode()).hexdigest(): t.encode() for t in texts}
    monkeypatch.setattr(app, "load_roster", lambda: roster)
    monkeypatch.setattr(app, "research_sources", lambda *_: {d: (None, {A, B}) for d in docs})
    monkeypatch.setattr(app, "read_pdf", lambda _, key, rights: docs[key.removesuffix(".pdf")])
    monkeypatch.setattr(app, "poppler", lambda data: [data.decode()])
    reader = app.PriorityReader(
        lambda data, n: app.ConvertedPage(None, sha256(data).hexdigest(), None)
    )
    out = app.measure(tmp_path, reader, [])
    assert out["combined"]["eligible_projects"] == 2
    assert out["combined"]["projects_ab"] == 1
    assert out["selected"] == out["combined"]
    assert out["gained"] == out["lost"] == 0 and out["baseline"]["projects_ab"] == 1
    assert out["converted"] == out["screened"] == 2
    assert out["combined"]["routing"]["ocr_processed"] == 0
    assert out["combined"]["routing"]["ocr_requests"] == 2
    assert not any(x in str(out) for x in ("Alpha", str(A), *docs))
    assert not list(tmp_path.iterdir())
    (tmp_path / next(iter(docs))).mkdir()
    with pytest.raises(ValueError, match="Ambiguous"):
        app.measure(tmp_path, reader, [tmp_path, tmp_path])


def test_unseen_scoring_does_not_use_unlabelled_lines_as_negatives_or_reward_duplicates():
    from evaluation.vertify_reader_trial import compare, stamp

    d = "1" * 64
    row = [2, 4, "INDICATED", "a" * 64, "b" * 64]
    gold = {stamp([d, 2, 4]): stamp(row)}
    other = [3, *row[1:]]
    wrong = [*row[:-1], "c" * 64]
    counts = compare(d, gold, [row, row, other, wrong])
    assert counts == dict(expected=1, exact=1, extra=2, missed=0, unscored=1)
    assert compare(d, gold, [])["missed"] == 1
    assert compare(d, {}, [other])["extra"] == 1
    assert compare(d, gold, [wrong])["exact"] == 0


def test_trial_checks_immutable_identities_and_separates_history():
    import pytest

    from evaluation.vertify_reader_trial import TRIAL, validate
    from ingestion.intake import read_json

    design = read_json(TRIAL)
    validate(design, replay=False)
    with pytest.raises(ValueError, match="reader"):
        validate(dict(design, reader="x" * 64))
    design["projects"][0]["family"] = "changed"
    with pytest.raises(ValueError, match="selection"):
        validate(design, replay=False)


def test_a_and_b_are_a_union_and_never_include_other_scopes():
    from dataclasses import replace

    from au_ree.document_audit import summarize
    from test_row_evidence import HELD, SAMPLE, A, B, read

    first = read(SAMPLE)
    (row,) = first.rows
    extra = replace(
        first,
        rows=[
            replace(row, level="B"),
            replace(row, project_id=str(HELD)),
            replace(row, project_id=str(B), level="C"),
        ],
    )
    totals = summarize([first, extra], {A, B})
    assert totals["projects_ab"] == 1
    assert totals["levels"] == {"A": 2, "B": 1, "C": 1}
    assert totals["projects_by_level"] == dict(A=1, B=1, C=1, D=0)
    assert totals["eligible_projects"] == 2


def test_trial_refuses_changed_pdf_and_text_before_layout(monkeypatch):
    from hashlib import sha256

    import pytest

    from evaluation import vertify_reader_trial as trial

    case = dict(document_sha256=sha256(b"input").hexdigest(), pages=1, layout_sha256="0" * 64)
    with pytest.raises(ValueError, match="PDF"):
        trial.evaluate(case, b"modified", None)
    monkeypatch.setattr(trial, "poppler", lambda data: ["changed"])
    with pytest.raises(ValueError, match="layout"):
        trial.evaluate(case, b"input", None)


def test_australian_selection_is_sealed_and_has_no_duplicate_trial_or_development_identity():
    from hashlib import sha256

    import pytest

    from evaluation.vertify_reader_trial import AU_TRIAL, validate
    from ingestion.intake import read_json

    assert sha256(AU_TRIAL.read_bytes().rstrip()).hexdigest() == (
        "324d5cdf26d7c71e33a9ca454ebd77cb1934ea20429e17ccf6dcfe9fa1050692"
    )
    design = read_json(AU_TRIAL)
    validate(design, replay=False)
    case = next(p for p in design["projects"] if p["image_only_rows"])
    case["image_only_rows"] = -1
    with pytest.raises(ValueError, match="reference"):
        validate(design, replay=False)
    case["issuer"] = design["projects"][0]["issuer"]
    with pytest.raises(ValueError, match="selection"):
        validate(design, replay=False)


def test_basis_is_part_of_the_independent_signature_even_with_identical_numbers():
    from evaluation.vertify_reader_trial import compare, stamp

    doc = "d" * 64
    row = [1, 3, "MEASURED", "1" * 64, "2" * 64]
    key = stamp([doc, 1, 3])
    for spec, hits in [("TREO", 1), ("TREO+Y", 0), ("EXTRACTABLE", 0)]:
        result = compare(doc, {key: stamp([spec, *row])}, [row], basis_aware=True)
        assert result["exact"] == hits
        assert result["extra"] == result["missed"] == 1 - hits


def test_image_counts_do_not_turn_into_true_negatives_or_perfect_precision():
    from evaluation.vertify_reader_trial import compare, summarize_trial

    text = dict(target_hit=True, image_only_rows=0, **compare("d", {"a": "b"}, []))
    image = dict(target_hit=False, image_only_rows=3, **compare("d", {}, [], image_only=True))
    control = dict(target_hit=None, image_only_rows=0, **compare("d", {}, []))
    scores = summarize_trial([text, image, control])
    assert scores["target_pages"] == 2 and scores["target_hits"] == 1
    assert scores["image_only_rows"] == 3
    assert scores["missed"] == 1 and scores["recall"] == 0
    assert scores["precision"] is None
    assert scores["controls"] == 1 and scores["control_alert_rate"] == 0
    proposal = [1, 2, "TOTAL", "a", "b"]
    assert compare("d", {}, [proposal], image_only=True)["unscored"] == 1
    assert compare("d", {}, [proposal], image_only=True)["extra"] == 0
    negative = dict(control, extra=2)
    assert summarize_trial([negative, control])["control_alert_rate"] == 0.5
    assert summarize_trial([text])["control_alert_rate"] is None


def test_prior_trial_is_replayable_as_regression_only_with_a_bound_reader(monkeypatch):
    import pytest

    from evaluation import vertify_reader_trial as trial

    previous = trial.read_json(trial.TRIAL)
    current = trial.read_json(trial.AU_TRIAL)
    monkeypatch.setattr(trial, "frozen_reader", lambda: current["reader"])
    assert trial.load_design("australian") == current
    assert trial.load_design("regression") == previous
    with pytest.raises(ValueError, match="reader"):
        trial.load_design("original")
    monkeypatch.setattr(trial, "frozen_reader", lambda: "0" * 64)
    with pytest.raises(ValueError, match="reader"):
        trial.load_design("regression")


def test_prospective_exception_cannot_open_a_training_project_or_a_renamed_holdout():
    from types import SimpleNamespace
    from uuid import UUID

    import pytest

    from evaluation.vertify_reader_trial import _check_roster

    project = SimpleNamespace(
        project_id=UUID(int=1), issuer=None, state="SA", name="Sample", family="Sample", aliases=[]
    )
    roster = SimpleNamespace(projects=[project], reserved=[project.project_id], sources={})
    case = dict(
        project_id=str(project.project_id),
        issuer="XYZ",
        jurisdiction="AU-SA",
        project="Sample",
        family="Sample",
        aliases=[],
    )
    _check_roster(case, roster, australian=True)
    for change in [{"project": "Another"}, {"jurisdiction": "AU-VIC"}, {"aliases": ["Unrelated"]}]:
        with pytest.raises(ValueError, match="roster"):
            _check_roster(case | change, roster, australian=True)
    with pytest.raises(ValueError, match="roster"):
        _check_roster(case, roster, australian=False)
    roster.reserved.clear()
    with pytest.raises(ValueError, match="roster"):
        _check_roster(case, roster, australian=True)


def test_scoped_metrics_count_wrong_values_as_an_extra_and_a_miss():
    from evaluation.vertify_reader_trial import compare, stamp, summarize_trial

    key = "f" * 64
    a = [1, 1, "TOTAL", "mass", "grade"]
    b = [1, 2, "MEASURED", "mass", "grade"]
    anchors = {stamp([key, *r[:2]]): stamp(r) for r in (a, b)}
    proposals = [a, [*b[:-1], "wrong"], [3, *a[1:]]]
    scored = dict(target_hit=True, image_only_rows=0, **compare(key, anchors, proposals))
    totals = summarize_trial([scored])
    assert (totals["exact"], totals["extra"], totals["missed"], totals["unscored"]) == (1, 1, 1, 1)
    assert totals["precision"] == totals["recall"] == 0.5
