"""Synthetic reports only. No document archive, coordinates or database are needed."""

import json
from dataclasses import asdict
from hashlib import sha256
from uuid import UUID

import pytest

from au_ree.row_audit import audit_rows
from extraction.document_layout import LayoutResult
from extraction.table_regions import recover
from test_layout_recovery import layout
from test_resource_tables import band
from test_table_semantics import table

A, B, HELD = UUID(int=1), UUID(int=2), UUID(int=3)
NAMES = {A: {"alpha"}, B: {"beta"}, HELD: {"gamma"}}
HEAD = band("Class", "Tonnes (Mt)", "TREO (ppm)", "Contained TREO (kt)")
GOOD = band("Indicated", "2", "500", "1")
BAD = band("Inferred", "4", "500", "8")
TITLE = "Table 1. Alpha Mineral Resource Estimate"
SAMPLE = "\n".join((TITLE, HEAD, GOOD))


def read(*pages, linked=None, reader=None):
    data = "\f".join(pages).encode()
    return audit_rows(
        list(pages),
        sha256(data).hexdigest(),
        NAMES,
        {A, B} if linked is None else linked,
        data=data,
        layout=reader,
    )


def test_keep_mixed_rows_separate_and_do_not_double_count_agreeing_readers():
    out = read(SAMPLE + "\n" + BAD)
    assert len(out.rows) == 2
    a, b = out.rows
    assert a.project_id == str(A) and a.level == "A" and a.mass_status == "PASS"
    assert set(a.readers) == {"SCAN", "POPPLER"}
    assert b.level == "D" and "MASS_BALANCE_ERROR" in b.reasons
    assert out.pages[0]["status"] == "MIXED"
    assert out.pages[0]["levels"] == {"A": 1, "D": 1}
    assert not any(row.publishable for row in out.rows)
    assert "Alpha" not in json.dumps(asdict(out))
    assert "bbox" not in json.dumps(asdict(out))
    assert out == read(SAMPLE + "\n" + BAD)


def test_standalone_mt_header_is_read_without_the_legacy_keyword_gate():
    text = "\n".join(
        (TITLE, band("Class", "Mt", "TREO (%)", "TREO (kt)"), band("Measured", "1", "1", "10"))
    )
    result = read(text)
    assert result.rows[0].level == "A"
    assert read("Mt Example is a mine. Measured TREO and nothing else").rows == []
    assert not read(
        "Alpha Mineral Resource Estimate\nClass  TREO ppm  TREO t\nMeasured  200  7"
    ).rows


def test_missing_contained_is_not_proof_of_absence():
    no_mass = "\n".join(
        (TITLE, band("Class", "Tonnes (Mt)", "TREO (ppm)"), band("Measured", "2", "500"))
    )
    (r,) = read(no_mass).rows
    assert (r.level, r.mass_status) == ("C", "REVIEW_REQUIRED")
    assert "INCOMPLETE_COLUMN_INVENTORY" in r.reasons
    assert (
        read("Alpha Mineral Resource Measured TREO ppm tonnage").pages[0]["status"]
        == "MENTION_ONLY"
    )


def test_same_page_separate_projects_and_identical_rows():
    out = read("\n".join((SAMPLE, "Table 2. Beta Mineral Resource Estimate", HEAD, GOOD)))
    assert [r.project_id for r in out.rows] == [str(A), str(B)]
    assert len({r.candidate_id for r in out.rows}) == 2
    assert all(r.assignment == "TABLE" for r in out.rows)


@pytest.mark.parametrize("caption", ["Alpha and Beta", "Gamma", "Unknown"])
def test_unresolved_tables_never_acquire_the_only_link_by_default(caption):
    result = read(SAMPLE.replace("Alpha", caption), linked={A})
    (r,) = result.rows
    assert r.project_id is None and r.level not in ("A", "B")
    assert r.reasons


def test_conflicting_section_and_caption_abstain():
    r = read("Beta Project\n" + SAMPLE).rows[0]
    assert r.project_id is None and "PROJECT_CONFLICT" in r.reasons


def test_heading_and_explicit_continuation_are_bounded():
    p = "Alpha Project\n" + SAMPLE.replace("Alpha ", "")
    q = "Table 1 (continued)\n" + band("Measured", "2", "500", "1")
    out = read(p, q)
    assert [(r.project_id, r.assignment) for r in out.rows] == [
        (str(A), "SECTION"),
        (str(A), "CONTINUATION"),
    ]
    assert not any(r.page == 2 and r.project_id for r in read(p, q.replace("1 (", "2 (")).rows)
    wrong = read(SAMPLE, q.replace("Table 1", "Beta Project\nTable 1"))
    assert all(r.project_id is None for r in wrong.rows if r.page == 2)


def test_fast_only_aggregate_and_alternative_basis_are_not_promoted():
    r = read("Alpha\nTotal Mineral Resource of 3 Mt at 600 ppm TREO").rows[0]
    assert r.level == "C"
    page = "\n".join(
        (TITLE, band("Class", "Tonnes (Mt)", "TREO + Y2O3 (ppm)"), band("Inferred", "8", "900"))
    )
    rows = read(page).rows
    assert rows and all(r.level not in ("A", "B") for r in rows)
    assert "BASIS_UNCONFIRMED" in rows[0].reasons


def test_two_units_on_same_column_do_not_become_a_mass_pass():
    rows = read(SAMPLE.replace("TREO (kt)", "TREO (t / kt)")).rows
    assert not any(r.level in ("A", "B") for r in rows)


class Cached:
    def __init__(self, *tables):
        self.tables = tables

    def analyze(self, data, digest, pages, native):
        assert sha256(data).hexdigest() == digest
        return LayoutResult({}, recover(digest, pages, native, {1: layout(*self.tables)}, {}, {}))

    def candidate_words(self, result):
        return {}


def test_structural_evidence_distinguishes_absence_from_missing_data():
    page = "\n".join(
        (TITLE, band("Class", "Tonnes (Mt)", "TREO (ppm)"), band("Measured", "2", "500"))
    )
    grid = table(("Class", "Tonnes (Mt)", "TREO (ppm)"), [("Measured", "2", "500")], title=TITLE)
    (r,) = read(page, reader=Cached(grid)).rows
    assert r.level == "B" and r.mass_status == "NOT_REPORTED"
    assert "DOCLING" in r.readers
    altered = table(("Class", "Tonnes (Mt)", "TREO (ppm)"), [("Measured", "2", "501")], title=TITLE)
    bad = read(page, reader=Cached(altered)).rows
    assert any(r.level == "D" for r in bad)
    assert all(r.level not in ("A", "B") for r in bad)


def test_disagreement_in_project_scope_is_not_fixed_by_document_name():
    grid = table(("Class", "Tonnes (Mt)", "TREO (ppm)"), [("Measured", "2", "500")], title=TITLE)
    page = "Beta Project\n" + band("Measured", "2", "500")
    r = read(page, reader=Cached(grid)).rows[0]
    assert r.project_id is None and "PROJECT_CONFLICT" in r.reasons


@pytest.mark.parametrize(
    "label,field,unit",
    [
        ("Mt", "tonnage", "Mt"),
        ("Million | Tonnes", "tonnage", "Mt"),
        ("Tonnes (M)", "tonnage", "Mt"),
        ("TREO grade (%)", "treo", "%"),
        ("TREO - CeO₂ (ppm)", "treo_no_ce", "ppm"),
        ("TREO (kt)", "contained_treo", "kt"),
        ("Contained TREO t", "contained_treo", "t"),
        ("MREO % of TREO", "mreo_share_pct", "% TREO"),
        ("Nd2O3 (ppm)", "nd2o3", "ppm"),
    ],
)
def test_common_column_rules(label, field, unit):
    from domain.headers import research_column

    assert research_column(label) == (field, unit)


@pytest.mark.parametrize(
    "header",
    [
        "TREO + Y2O3 (ppm)",
        "Mt Example",
        "Contained REO (kt)",
        "TREO(t/kt)",
        "TREO ppm %",
        "TREO (% of HM)",
        "Leachable TREO (ppm)",
        "TREO/MREO (%)",
    ],
)
def test_ambiguous_columns_are_not_ordinary_ore_grade(header):
    from domain.headers import research_column

    assert research_column(header) is None


def test_reo_is_not_treo_and_unknown_scale_is_not_silently_repaired():
    for label in ["Contained REO (kt)", "Contained REO ('000 Tonnes)"]:
        text = "\n".join((TITLE, band("Class", "Tonnes (Mt)", "TREO (ppm)", label), GOOD))
        (r,) = read(text).rows
        assert r.level == "C" and "BASIS_UNCONFIRMED" in r.reasons
    page = SAMPLE.replace("TREO (kt)", "TREO (t)")
    assert read(page).rows[0].level == "D"


def test_fast_and_aligned_readers_do_not_override_a_conflicting_value(monkeypatch):
    from dataclasses import replace

    from au_ree import row_audit

    original = row_audit.scan

    def mutated(text):
        return [replace(row, fields={**row.fields, "treo_ppm": "999"}) for row in original(text)]

    monkeypatch.setattr(row_audit, "scan", mutated)
    (r,) = read(SAMPLE).rows
    assert r.level == "D" and "VALUE_CONFLICT" in r.reasons
    assert not r.publishable


def test_national_audit_keeps_legacy_counts_distinct_from_row_report(tmp_path, monkeypatch):
    from types import SimpleNamespace as Object
    from uuid import uuid4

    from au_ree import research_audit as audit
    from ingestion.national_documents import Gap

    pid = uuid4()
    project = Object(project_id=pid, names={"alpha"})
    roster = Object(projects=[project], reserved=[])
    registry = Object(raw=tmp_path)
    data = b"synthetic bytes"
    digest = sha256(data).hexdigest()
    monkeypatch.setattr(audit, "research_sources", lambda *_: {digest: (None, {pid})})
    monkeypatch.setattr(audit, "read_pdf", lambda *_: data)
    monkeypatch.setattr(audit, "poppler", lambda _: [SAMPLE + "\n" + BAD])
    gap = Gap(
        project_id=pid,
        name="Alpha",
        state="WA",
        scope="PROJECT",
        reserved=False,
        documents=1,
        occurrences=1,
        unlinked_evidence=0,
        counts={"L1": 1},
        missing=[],
        reason=None,
    )
    monkeypatch.setattr(audit, "gaps", lambda *_: [gap])
    report = dict(
        controls={},
        projects=[
            dict(
                project_id=str(pid),
                origin=None,
                nearest=None,
                titles={},
                source=None,
                missing_reason="NO_SOURCE",
                area_missing_reason="NO_SOURCE",
            )
        ],
    )
    baseline = tmp_path / "synthetic.json"
    baseline.write_text('{"projects":[]}')
    monkeypatch.setattr(audit, "GIS", baseline)
    monkeypatch.setattr(audit, "RESERVE", baseline)
    audit.audit(registry, roster, report, tmp_path)
    rows = json.loads((tmp_path / "row_evidence.json").read_text())
    assert rows["levels"] == {"A": 1, "D": 1}
    assert rows["by_project"][str(pid)] == {"A": 1, "D": 1}
    assert rows["documents"][0]["sha256"] == digest
    assert rows["documents"][0]["pages"][0]["status"] == "MIXED"
    assert not rows["eligible_for_mcda"]
    assert json.loads((tmp_path / "research_controls.json").read_text())["signals"] == {
        "CONFLICT": 1
    }
    assert not any(tmp_path.glob("*.sqlite"))


def test_missing_layout_cache_never_starts_an_engine(tmp_path):
    from extraction.document_layout import LayoutReader

    reader = LayoutReader(tmp_path)
    with pytest.raises(FileNotFoundError):
        read(SAMPLE, reader=reader)
    assert reader.parser is reader.reader is None
    assert not list(tmp_path.iterdir())


def test_same_header_two_tables_never_collapse_and_totals_cannot_be_grade_a():
    text = "\n".join(
        (
            SAMPLE,
            band("Total", "2", "500", "1"),
            "Table 2. Alpha Mineral Resource Estimate",
            HEAD,
            GOOD,
        )
    )
    result = read(text)
    assert len(result.tables) == 2
    assert len({r.table_id for r in result.rows}) == 2
    assert sorted(r.level for r in result.rows) == ["A", "A", "C"]
    assert all(r.level == "C" for r in result.rows if r.row_type == "TOTAL")
    assert result.rows[0].table_id == result.rows[1].table_id


def test_cache_evidence_cannot_be_moved_between_documents():
    from dataclasses import replace

    class OtherDigest(Cached):
        def analyze(self, *args):
            result = super().analyze(*args)
            return replace(result, recovery=replace(result.recovery, sha256="a" * 64))

    with pytest.raises(ValueError, match="Different layout source"):
        read(SAMPLE, reader=OtherDigest())
    with pytest.raises(ValueError, match="Invalid research input"):
        audit_rows([SAMPLE], "a" * 64, NAMES, {A}, data=b"wrong")


def test_cached_ocr_and_layout_are_compared_on_identical_rows():
    from extraction.ocr_router import Word
    from test_layout_recovery import TEXT

    grid = table(("Class", "Tonnes (Mt)", "TREO (ppm)"), [("Measured", "2", "1000")], title=TITLE)

    class WithOCR(Cached):
        def candidate_words(self, result):
            return {1: tuple(Word(c.text, 0.96, c.box) for c in grid.cells)}

        def analyze(self, data, digest, pages, native):
            return LayoutResult(
                {},
                recover(digest, pages, native, {1: layout(grid)}, self.candidate_words(None), {}),
            )

    (r,) = read(TEXT, reader=WithOCR()).rows
    assert set(r.readers) == {"SCAN", "POPPLER", "DOCLING", "OCR"}
    assert r.level == "B"


def test_unrelated_page_mention_and_peer_comparison_do_not_earn_a():
    weak = read("Alpha featured in the introduction.\n" + SAMPLE.replace("Alpha ", ""))
    assert weak.rows[0].assignment == "PAGE_ONLY"
    assert weak.rows[0].level == "C"
    peer = read(SAMPLE.replace("Alpha", "Peer comparison Alpha"))
    assert peer.rows[0].project_id is None and peer.rows[0].level not in {"A", "B"}


def test_uncertain_scale_does_not_turn_into_tonnes_in_fast_scan():
    from extraction.native_resources import scan

    sample = SAMPLE.replace("Contained TREO (kt)", "Contained REO (KT)")
    assert not any("contained_t" in obs.fields for obs in scan(sample))
    assert not any(r.level in {"A", "B"} for r in read(sample).rows)


def test_scattered_words_do_not_form_project_evidence():
    from resolution.row_projects import assign_project

    result = assign_project(
        ["Mountain Mineral Resource Estimate\nIndicated"],
        {A: {"red mountain"}},
        {A},
        1,
        2,
        None,
        scope="Red",
    )
    assert result.project_id is None
