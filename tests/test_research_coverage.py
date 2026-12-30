"""Synthetic registered documents. The read-only audit never needs a publication store."""

import json
from dataclasses import replace
from hashlib import sha256

import pytest

from au_ree import document_audit
from au_ree.cli import main
from extraction.document_layout import GridCache
from extraction.table_evidence import Passage
from ingestion.national_roster import load_roster
from ingestion.registry import Publication, Registry
from test_national_documents import pdf
from test_table_relations import panel


def source(root, reg, ids, event, size=10, day="2025-03-10"):
    data = pdf(size)
    (root / "case.pdf").write_bytes(data)
    pub = Publication.model_validate_json(
        json.dumps(
            dict(
                provider="Local",
                event_key=event,
                title="Synthetic annual report",
                published_at=day + "T00:00:00Z",
                source_url="https://example.org/" + event,
                rights=dict(
                    basis="temporary", license_status="RESTRICTED", acquire=True, retain=True
                ),
            )
        )
    )
    receipt = reg.register(root, "case.pdf", pub)
    reg.link_research(receipt.occurrence_id, ids, json.dumps({"event": event}))
    return receipt.document.sha256


def table(digest, name, *, value="9891", day="2024-01-10", cut="200", ref="a"):
    t = panel(("Deposit", "Class", "Tonnes Mt", "TREO ppm"), ("South", "Indicated", "871", value))
    caption = f"{name} Mineral resources as at {day} cut-off {cut} ppm TREO"
    part = replace(t.parts[0], context=(Passage("title", "CAPTION", caption),), ref=ref)
    return replace(t, parts=(part,), document_sha256=digest)


@pytest.fixture
def linked(tmp_path, monkeypatch):
    roster = load_roster()
    a, b = next(
        (a, b)
        for a in roster.projects[:17]
        for b in roster.projects[:17]
        if a != b and a.issuer == b.issuer and a.issuer
    )
    reg = Registry(tmp_path)
    ids = [a.project_id, b.project_id]
    d = source(tmp_path, reg, ids, "entry")
    assert source(tmp_path, reg, ids, "copy") == d
    monkeypatch.setattr(document_audit, "poppler", lambda data: ["synthetic"])
    monkeypatch.setattr(document_audit, "priority_pages", lambda pages: {1: ()})
    return reg, a, b, d


def run(root, reader):
    return document_audit.python_coverage(root, reader)


def test_readonly_cli_and_scoped_versions(tmp_path, linked, monkeypatch, capsys):
    reg, a, b, d = linked
    ids = [a.project_id, b.project_id]
    e = source(tmp_path, reg, ids, "reprint", 20, day="2026-01-01")
    f = source(tmp_path, reg, ids, "revision", 30, day="2026-02-01")
    bad = source(tmp_path, reg, ids, "broken", 40)
    tables = {
        d: (table(d, a.name), table(d, a.name, cut="300", ref="b"), table(d, b.name, ref="c")),
        e: (table(e, a.name),),
        f: (table(f, a.name, day="2025-01-10"),),
    }
    calls = []

    def convert(self, data, n):
        digest = sha256(data).hexdigest()
        calls.append(digest)
        if digest == bad:
            raise RuntimeError("private document")
        return tables[digest]

    monkeypatch.setattr(GridCache, "convert", convert)

    def fail(*args, **kwargs):
        pytest.fail("attempted to open a writable registry")

    monkeypatch.setattr(Registry, "__init__", fail)
    before = {p: sha256(p.read_bytes()).hexdigest() for p in tmp_path.rglob("*") if p.is_file()}
    main(
        [
            "national",
            "audit-tables",
            "--index",
            str(tmp_path),
            "--assets",
            str(tmp_path),
            "--local-rights-confirmed",
            "--mode",
            "live",
            "--python-coverage",
            "--runs",
            "3",
        ]
    )
    raw = capsys.readouterr().out
    assert all(s not in raw for s in ("private document", "South", '"9891"', "2024-01-10"))
    result = json.loads(raw)
    assert len(set(result["signatures"])) == 1
    assert calls.count(d) == calls.count(e) == calls.count(f) == 1
    assert len(result["projects"]) == 17
    assert result["documents"][bad]["errors"]
    assert result["documents"][d]["occurrences"] == 2
    x, y = [result["projects"][str(p.project_id)] for p in (a, b)]
    assert (x["direct"], y["direct"]) == (4, 1)
    assert (x["versions"], y["versions"]) == (3, 1)
    assert x["reprints"] == 1 and x["duplicates"] == 1
    assert x["fields"]["MREO"] == "NOT_IMPLEMENTED"
    assert x["complete_core"] and x["fields"]["Cut-off grade"] == "DIRECT_EVIDENCE"
    rows = result["documents"][d]["rows"]
    assert len({r["scope_id"] for r in rows}) == 3
    assert all(r["level"] == "C" and not r["publishable"] for r in rows)
    assert all(r["anchor_id"] and r["cells"] and r["headers"] for r in rows)
    assert {
        p: sha256(p.read_bytes()).hexdigest() for p in tmp_path.rglob("*") if p.is_file()
    } == before


def test_page_only_is_not_assignment_and_context_is_not_direct(tmp_path, linked, monkeypatch):
    _, a, b, d = linked
    t = panel(
        ("Category", "Licence", "Tonnes Mt", "TREO ppm"),
        ("", "East", "6", "420"),
        ("Measured", "Central", "6", "420"),
        ("", "West", "9", "460"),
        ("Measured Sub-Total", "", "21", "430"),
    )
    part = replace(t.parts[0], context=(Passage("cap", "CAPTION", a.name + " Mineral Resources"),))
    t = replace(t, document_sha256=d, parts=(part,))
    cache = GridCache(tmp_path, [])
    monkeypatch.setattr(cache, "convert", lambda data, n: (t, table(d, "Unknown", ref="x")))
    monkeypatch.setattr(document_audit, "poppler", lambda data: [b.name])
    report = run(tmp_path, cache)
    x, y = [report["projects"][str(p.project_id)] for p in (a, b)]
    assert x["contextual"] == 2 and x["direct"] == 1
    assert y["direct"] == 0 and y["ambiguous"] == 1
    assert not x["complete_core"] and not y["complete_core"]
    assert all(z["level"] != "A" and z["level"] != "B" for z in report["documents"][d]["rows"])
    assert any(p["fields"]["TREO"] == "SOURCE_MISSING" for p in report["projects"].values())


def test_native_corroboration_and_unresolved_versions(tmp_path, linked, monkeypatch):
    reg, a, b, d = linked
    e = source(tmp_path, reg, [a.project_id], "new", 20)
    t = panel(
        ("Category", "Tonnes Mt", "TREO ppm"), ("Measured Indicated", "8", "500"), ("", "7", "600")
    )
    part = replace(t.parts[0], context=(Passage("cap", "CAPTION", a.name + " Mineral resources"),))
    t = replace(t, document_sha256=d, parts=(part,))
    native = "Category  Tonnes Mt  TREO ppm\nMeasured 8 500\nIndicated 7 600"
    monkeypatch.setattr(document_audit, "poppler", lambda data: [native])
    cache = GridCache(tmp_path, [])
    page = table(e, a.name)
    only_deposit = replace(page, parts=(replace(page.parts[0], context=part.context),))
    monkeypatch.setattr(
        cache, "convert", lambda data, n: (t,) if sha256(data).hexdigest() == d else (only_deposit,)
    )
    report = run(tmp_path, cache)
    x = report["projects"][str(a.project_id)]
    assert x["direct"] == 3 and x["native"] == 2 and x["partial_documents"]
    assert not x["complete_core"] and not x["versions"]
    first, second = report["documents"][d]["rows"]
    assert first["classification_cell"] == second["classification_cell"]
    assert first["native"] != second["native"] and first["values"] != second["values"]
    assert first["category"] != second["category"] and first["effective"] is None
    assert report["projects"][str(b.project_id)]["assigned"] == 0


def test_version_collision_and_separate_deposits(tmp_path, linked, monkeypatch):
    reg, a, b, d = linked
    e = source(tmp_path, reg, [a.project_id], "changed", 20)
    south = table(d, a.name)
    p = south.parts[0]
    east = replace(
        south,
        parts=(
            replace(
                p,
                ref="other",
                cells=tuple(replace(c, text="East") if c.text == "South" else c for c in p.cells),
            ),
        ),
    )
    tables = {
        d: (south, east),
        e: (table(e, a.name, value="691"), table(e, a.name, day="2030-01-01", ref="future")),
    }
    cache = GridCache(tmp_path, [])
    monkeypatch.setattr(cache, "convert", lambda data, n: tables[sha256(data).hexdigest()])
    report = run(tmp_path, cache)
    x = report["projects"][str(a.project_id)]
    assert len(x["version_conflicts"]) == 1 and x["versions"] == 1
    assert not x["reprint_links"]
    assert len({r["deposit_candidate"] for r in report["documents"][d]["rows"]}) == 2
    late = report["documents"][e]["rows"][1]
    assert late["effective"] is None and late["level"] == "D" and not late["direct"]


def test_cache_rejects_wrong_profile_digest_page_and_modified_grid(tmp_path, monkeypatch):
    from extraction.document_layout import LayoutCache

    data = b"synthetic"
    d = sha256(data).hexdigest()
    store = LayoutCache(tmp_path)
    export = {
        "origin": {"binary_hash": int(d[-16:], 16)},
        "pages": {"1": {"page_no": 1, "size": {"width": 400, "height": 400}}},
        "texts": [],
        "tables": [],
        "pictures": [],
    }
    store.save_page(d, 1, export, ())
    grid = GridCache(tmp_path, [tmp_path])
    grid.profile = "pinned"
    t = table(d, "fixture")
    monkeypatch.setattr(grid, "convert", lambda data, n: (t,))
    with pytest.raises(ValueError, match="source"):
        grid.read(b"changed", d, 1)
    with pytest.raises(ValueError, match="provenance"):
        grid.remember(d, 2, (t,))
    assert grid.read(data, d, 1) == (t,)
    assert grid.counts == {"rejected": 1, "converted": 1}
    assert grid.read(data, d, 1) == (t,)
    grid.profile = "different"
    assert grid.read(data, d, 1) == (t,)
    assert grid.counts == {"memory": 1, "rejected": 3, "converted": 2}
    seal, _ = grid._items[d, 1]
    grid._items[d, 1] = (seal, ())
    assert grid.read(data, d, 1) == (t,)
    assert grid.counts["converted"] == 3


def test_verified_archive_replayed_only_while_intact(tmp_path, monkeypatch):
    from extraction.document_layout import LayoutCache

    data = b"archive"
    d = sha256(data).hexdigest()
    doc = {
        "origin": {"binary_hash": int(d[-16:], 16)},
        "pages": {"1": {"page_no": 1, "size": {"width": 400, "height": 400}}},
        "texts": [],
        "tables": [],
        "pictures": [],
    }
    store = LayoutCache(tmp_path)
    store._stage(d, 1, "layout", d, dict(export=doc, images=[], parser_profile="trusted"))
    grid = GridCache(tmp_path, [tmp_path])
    grid.profile = "trusted"
    assert grid.read(data, d, 1) == ()
    assert grid.counts == {"archive": 1}
    record = tmp_path / d / "1.layout.json"
    record.write_text(record.read_text().replace("trusted", "changed"))
    again = GridCache(tmp_path, [tmp_path])
    again.profile = "trusted"
    monkeypatch.setattr(again, "convert", lambda data, n: ())
    assert again.read(data, d, 1) == ()
    assert again.counts == {"rejected": 1, "converted": 1}


def test_empty_index_keeps_pilot_denominator_and_has_no_output(tmp_path):
    Registry(tmp_path)
    result = run(tmp_path, GridCache(tmp_path, []))
    assert len(result["projects"]) == 17 and not result["documents"]
    for x in result["projects"].values():
        assert x["fields"]["Project"] == "SOURCE_MISSING" and x["latest"] is None
        assert not x["complete_core"] and not x["version_ids"]


def test_resource_table_discovery_does_not_require_a_pair(tmp_path, linked, monkeypatch):
    _, a, b, d = linked
    t = table(d, a.name, value="—")
    cache = GridCache(tmp_path, [])
    monkeypatch.setattr(cache, "convert", lambda data, n: (t,))
    report = run(tmp_path, cache)
    x, y = [report["projects"][str(p.project_id)] for p in (a, b)]
    assert x["resource_tables"] == 1 and y["resource_tables"] == 0
    assert x["direct"] == 0 and x["unresolved"] == 1
    assert report["documents"][d]["rows"] == []
    rejected = report["documents"][d]["unresolved"][0]
    assert rejected["reason"] and rejected["table_id"] == t.source_id
    assert rejected["project_id"] == str(a.project_id) and rejected["assignment"] == "TABLE"


def test_native_note_is_a_text_witness_not_a_grid_pointer(linked):
    from datetime import date

    from au_ree.relation_audit import EvidenceMismatch, relation_rows
    from extraction.logical_evidence import fingerprint
    from extraction.table_relations import extract_python

    _, a, b, d = linked
    t = panel(("Category", "Ore Mt", "REO (%)"), ("Measured", "7", "2"), ("Total", "7", "2"))
    t = replace(t, document_sha256=d)
    note = "*REO (%) includes all lanthanide elements plus yttrium oxide."
    page = f"Category Ore Mt REO (%)\nMeasured 7 2\nTotal 7 2\n    {note}"
    result = extract_python(t, native_text=page)

    def adapt(text):
        return list(
            relation_rows(
                result,
                [text],
                {a.project_id: a.names},
                {a.project_id},
                date(2025, 1, 1),
                unresolved=[],
            )
        )

    ((row, proof),) = adapt(page)
    assert proof["native_notes"] == [fingerprint(note)]
    assert set(proof["cells"]) <= t.index().keys()
    assert "NATIVE" in row.readers and fingerprint(note) not in proof["cells"]
    with pytest.raises(EvidenceMismatch, match="NATIVE_CONFLICT"):
        adapt(page.replace("includes", "excludes"))
