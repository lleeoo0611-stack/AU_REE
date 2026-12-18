"""Project snapshots must not mistake a document link for row-level attribution."""

import json
from hashlib import sha256
from types import SimpleNamespace

import pytest

from au_ree import document_audit as app
from test_row_evidence import SAMPLE, A, B


def exercise(monkeypatch, tmp_path):
    text = SAMPLE.encode()
    key = sha256(text).hexdigest()
    roster = SimpleNamespace(
        projects=[
            SimpleNamespace(project_id=p, scope="PROJECT", names={n})
            for p, n in ((A, "alpha"), (B, "beta"))
        ],
        reserved=[],
    )
    monkeypatch.setattr(app, "load_roster", lambda: roster)
    monkeypatch.setattr(app, "research_sources", lambda *_: {key: (None, {A})})
    monkeypatch.setattr(app, "read_pdf", lambda *_: text)
    monkeypatch.setattr(app, "poppler", lambda _: [SAMPLE])
    reader = app.PriorityReader(lambda *_: app.ConvertedPage(None, key, None))
    return key, reader


def test_opt_in_snapshot_has_zero_cases_and_source_identity(monkeypatch, tmp_path):
    key, reader = exercise(monkeypatch, tmp_path)
    fn = tmp_path / "audit.json"
    out = app.measure(tmp_path, reader, [], diagnostics=fn)
    assert str(A) not in json.dumps(out) and key not in json.dumps(out)
    raw = fn.read_text()
    result = json.loads(raw)
    assert "Alpha" not in raw and "raw_value" not in raw and "box" not in raw
    assert result["projects"][str(A)]["best_level"] == "A"
    assert result["projects"][str(B)]["stage"] == "NO_DOCUMENT"
    [row] = result["documents"][key]["rows"]
    assert row["page"] == 1 and row["anchor_kind"] == "TEXT_LINE" and len(row["anchor_id"]) == 64
    assert row["project_id"] == str(A)
    assert not result["eligible_for_publication"]
    with pytest.raises(FileExistsError):
        app.measure(tmp_path, reader, [], diagnostics=fn)
    assert fn.read_text() == raw
    second = tmp_path / "second.json"
    app.measure(tmp_path, reader, [], diagnostics=second, compare_to=fn)
    assert json.loads(second.read_text())["change"] == {
        "gained": [],
        "lost": [],
        "retained": [str(A)],
    }
    result["projects"].pop(str(B))
    fn.write_text(json.dumps(result))
    with pytest.raises(ValueError):
        app.measure(tmp_path, reader, [], compare_to=fn)


def test_shared_report_and_new_baseline_are_not_double_counted(monkeypatch, tmp_path):
    key, reader = exercise(monkeypatch, tmp_path)
    fn = tmp_path / "first.json"
    app.measure(tmp_path, reader, [], diagnostics=fn)
    monkeypatch.setattr(app, "research_sources", lambda *_: {key: (None, {A, B})})
    changed = tmp_path / "changed.json"
    app.measure(tmp_path, reader, [], diagnostics=changed)
    item = json.loads(changed.read_text())["projects"][str(B)]
    assert item["stage"] == "NO_ATTRIBUTION" and item["best_level"] is None
    with pytest.raises(ValueError, match="snapshot"):
        app.measure(tmp_path, reader, [], compare_to=fn)


def test_same_pdf_can_keep_multiple_reporting_scopes():
    from test_row_evidence import TITLE, Cached, read
    from test_table_semantics import table

    h = ("Period", "Class", "Tonnes (Mt)", "TREO ppm")
    grid = table(
        h,
        [("Current", "Indicated", "5", "430"), ("Previous", "Indicated", "2", "500")],
        title=TITLE,
    )
    a, b = read("Current Indicated 5 430\nPrevious Indicated 2 500", reader=Cached(grid)).rows
    assert a.scope_id and b.scope_id and a.scope_id != b.scope_id
    assert a.level == "B" and b.level == "C"


def test_snapshot_records_project_replacements_even_with_flat_counts(tmp_path):
    from dataclasses import replace

    from au_ree.audit_diagnostics import report
    from test_row_evidence import read

    old = read(SAMPLE)
    new = replace(old, rows=[replace(old.rows[0], project_id=str(B))])
    src = sha256(SAMPLE.encode()).hexdigest()
    first, second = tmp_path / "first", tmp_path / "second"
    for review, path, previous in ((old, first, None), (new, second, first)):
        changes = report(
            {A, B},
            {src: ({A, B}, review)},
            cached=set(),
            ocr=False,
            diagnostics=path,
            compare_to=previous,
        )
    assert changes == dict(gained=1, lost=1, retained=0)
    assert json.loads(second.read_text())["change"] == dict(
        gained=[str(B)], lost=[str(A)], retained=[]
    )


def test_reporting_interest_separates_scopes_within_a_table():
    from test_row_evidence import TITLE, Cached, read
    from test_table_semantics import table

    grid = table(
        ("Ownership", "Class", "Ore tonnes (Mt)", "TREO ppm"),
        [("Full", "Inferred", "2", "450"), ("Net", "Inferred", "1", "450")],
        title=TITLE,
    )
    a, b = read("Full Inferred 2 450\nNet Inferred 1 450", reader=Cached(grid)).rows
    assert a.scope_id and b.scope_id and a.scope_id != b.scope_id


def test_new_trial_requires_both_freezes_and_disjoint_projects(tmp_path):
    from evaluation import vertify_reader_trial as trial

    cases = [
        dict(
            issuer="ZZSYN" + str(n),
            project=f"Synthetic release {n}",
            jurisdiction="AU-WA",
            aliases=[],
            family=f"Synthetic family {n}",
            cohort=kind,
            url=f"https://example.invalid/{n}",
            project_id=str(pid),
            document_sha256=sha256(f"synthetic {n}".encode()).hexdigest(),
            pages=2,
            layout_sha256="a" * 64,
            target_page=1 if n else None,
            signatures={},
            image_only_rows=n,
            image_signatures={"1" * 64: "2" * 64} if n else {},
        )
        for n, (kind, pid) in enumerate((("CONTROL", A), ("JORC", B)))
    ]
    design = dict(
        use="AUSTRALIAN_TRANSFER", scope="synthetic", projects=cases, reader=trial.frozen_reader()
    )
    selection = dict(
        use=design["use"],
        scope=design["scope"],
        projects=[{k: p[k] for k in trial.SELECTION} for p in cases],
    )
    design["preregistration"] = sha256(json.dumps(selection).encode()).hexdigest()
    path = tmp_path / "trial.json"
    path.write_text(json.dumps(design))
    with pytest.raises(ValueError, match="reference lock"):
        trial.new_design(path)
    design["reference_sha256"] = trial.reference_digest(design)
    path.write_text(json.dumps(design))
    assert trial.new_design(path) == design
    design["reader"] = "1" * 64
    design["reference_sha256"] = trial.reference_digest(design)
    path.write_text(json.dumps(design))
    with pytest.raises(ValueError, match="frozen reader"):
        trial.new_design(path)
