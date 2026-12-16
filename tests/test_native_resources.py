"""Full-document diagnostics use synthetic disclosures without page or table hints."""

import pytest

from extraction.native_resources import scan, select


def test_discover_multiple_tables_and_exclude_reserves():
    pdf = """Ore Reserve
Category   M Tonnes   % TREO    TREO t
Proved     50         2.0       1,000,000
Total      50         2.0       1,000,000
Mineral Resource
Category   TREO t   M Tonnes   % TREO
Indicated  20,000   2          1.0
Total      50,000   5          1.0"""
    rows = scan("Cover\f" + pdf)
    assert len(rows) == 2
    row = select(rows, "Indicated", ["tonnage_mt", "treo_pct", "contained_t"])
    assert row.page == 2 and row.line == 7
    assert row.fields == {"tonnage_mt": "2", "treo_pct": "1.0", "contained_t": "20,000"}
    assert row.status() == "MASS_PASS"
    assert scan(pdf.replace("20,000", "200,000"))[0].status() == "MASS_CONFLICT"


def test_no_conflation_of_phosphate_and_mixed_oxides():
    rows = scan("""Mineral Resource
Zone A    P2O5   TREO +        Tonnes
Class     (%)    Y2O3 (ppm)    (Mt)
Indicated  4.4   5,230         150""")
    assert rows[0].fields == {"tonnage_mt": "150", "treo_y_ppm": "5,230"}
    with pytest.raises(ValueError):
        select(rows, "Indicated", ["treo_ppm"])


def test_no_first_match_across_years():
    rows = scan("""Classification   Tonnage Mt   TREO %   TREO t
FY23 Mineral Resource
Indicated        100          1.2      1,200,000
FY24 Mineral Resource
Indicated        25           1.0      250,000""")
    with pytest.raises(ValueError, match="AMBIGUOUS"):
        select(rows, "Indicated", ["tonnage_mt"])
    assert select(rows, "FY24 Indicated", ["tonnage_mt"]).fields["tonnage_mt"] == "25"


def test_cerium_and_non_resource_disclosures():
    text = "Indicated Mineral Resource of 37 Mt @ 645 ppm TREO and 700 ppm TREO-CeO2"
    assert scan(text)[0].status() == "TREO_CONFLICT"
    assert not scan("Exploration target 18 Mt @ 1000 ppm TREO")
    assert not scan("Inferred Resource of 4 Mt @ 760 ppm TREO-CeO2")
    assert not scan(
        "Mineral Resource\nCategory   Tonnes Mt   TREO ppm   TREO ppm\nMeasured   55          88         77"
    )


def test_partial_blank_does_not_shift_columns():
    assert not scan(
        "Mineral Resource\nCategory    Tonnage Mt   Other   TREO ppm\nInferred    500                  1,200"
    )


def test_semantic_disambiguation_by_table_and_deposit():
    doc = """Table 1. Alpha Mineral Resource
Category   Tonnes Mt   TREO %
Indicated   22         2.0
Table 2. Alpha South Mineral Resource
Category   Tonnes Mt   TREO %
Indicated   20         3.0"""
    assert select(scan(doc), "Alpha Table 2 Indicated", ["treo_pct"]).fields["treo_pct"] == "3.0"
    with pytest.raises(ValueError):
        select(scan(doc), "Table 9 Indicated", ["treo_pct"])
    with pytest.raises(ValueError):
        select(scan(doc), "Unrelated Indicated", ["treo_pct"])


def test_split_classification_header_and_distinct_reo_basis():
    rows = scan("""Mineral Resources
                       MILLION    TREO     CONTAINED REO
JORC CLASSIFICATION    TONNES      %        ‘000 TONNES
Total                  1          2.0       20""")
    assert rows[0].fields["contained_kt"] == "20"
    assert rows[0].status() == "BASIS_UNCONFIRMED"


def test_parallel_classification_units_are_not_inferred_from_mass_balance():
    doc = """Table 7. Summary of Resources at 1% TREO
                Indicated                     Total
Type        Tonnes   TREO   TREO       Tonnes   TREO   TREO    NdPr:TREO
            (Mt)     (%)    (kt)       (Mt)     (%)    (t)     Ratio (%)
Total       5.0      1.0    50         10       1.0    100     30"""
    rows = scan(doc)
    assert len(rows) == 2
    assert select(rows, "Total row Total group", ["treo_pct"]).status() == "MASS_CONFLICT"
    assert select(rows, "Total row Indicated group", ["treo_pct"]).status() == "MASS_PASS"


def test_comparison_selects_by_month_not_order():
    doc = """Metric                       May 2025    June 2024
Global MRE tonnage           33 Mt       100 Mt
Global average TREO grade    716 ppm     350 ppm"""
    assert select(scan(doc), "Global MRE June 2024", ["treo_ppm"]).fields["treo_ppm"] == "350"


def test_grouped_oxide_ratios_are_not_total_grade():
    text = """Table 1. Alpha Mineral Resource
JORC    Tonnes    TREO    Terbium    Dysprosium

Category   Mt     ppm     ppm    % TREO    ppm    % TREO
Indicated  45     530     5.4    1.0       10     2.0"""
    (row,) = scan(text)
    assert row.fields == {"tonnage_mt": "45", "treo_ppm": "530"}


def test_parallel_prose_is_not_a_column():
    rows = scan("""Table 2: Alpha Mineral Resource
Category     M Tonnes   %TREO     TREO t     a separate right hand column with prose
Measured     3          1.0       30,000     This is a note
Inferred     7          2.0       140,000""")
    assert [r.status() for r in rows] == ["MASS_PASS", "MASS_PASS"]


def test_distinct_units_are_never_rescued_by_reference_or_model():
    from evaluation.summarize_retrieval import grade

    case = {"page": 5, "lines": [2, 3], "fields": ["treo_pct"]}
    record = {
        "status": "LITERAL_ONLY",
        "line": 2,
        "page": 5,
        "fields": {"treo_pct": "0.99"},
        "attempts": [{"treo_pct": "0.99"}],
    }
    ref = {"treo_pct": "0.99"}
    assert grade(case, record, ref)["matched"] == 1
    assert grade(case, dict(record, page=6), ref)["matched"] == 0
    assert grade(case, dict(record, line=4), ref)["matched"] == 0
    assert grade(case, dict(record, status="BASIS_UNCONFIRMED"), ref)["checks_clear"] is False
    assert grade(case, dict(record, attempts=[{}, {}]), ref)["matched"] == 0
    with pytest.raises(ValueError):
        grade(case, dict(record, attempts=[{}, {}, ref]), ref)


def test_adjacent_reserve_is_excluded():
    text = """Mineral Resource
Category    Tonnes Mt    TREO ppm
Indicated   30           650
Ore Reserve
Category    Tonnes Mt    TREO ppm
Total       44           570"""
    assert len(scan(text)) == 1
    assert not scan(text.replace("Mineral Resource", "Exploration Target"))


def test_panel_conflict_does_not_become_model_retry():
    from evaluation.vertify_jorc_retrieval import predict

    text = """Mineral Resource
Category   Tonnes Mt   TREO %   TREO t
Indicated  50          1.00     500"""
    task = {"target": "Indicated", "fields": ["tonnage_mt", "treo_pct", "contained_t"]}
    prediction = predict(task, text, scan(text), None)
    assert prediction["status"] == "MASS_CONFLICT" and "attempts" not in prediction


def test_stored_diagnostic_cannot_lose_rejections_or_include_holdouts():
    import json
    from hashlib import sha256

    from evaluation.summarize_retrieval import HISTORY, PILOT, totals

    report = json.loads(HISTORY.with_name("jorc_metrics.json").read_bytes())
    assert report["use"] == "RESEARCH_ONLY"
    assert not report["independent_holdout"] and report["published"] == 0
    sets = []
    for name, path in [("pilot", PILOT), ("historical", HISTORY)]:
        projects = json.loads(path.read_bytes())["projects"]
        section = report[name]
        assert section["run"]["manifest"] == sha256(path.read_bytes()).hexdigest()
        ids = {
            (c["document_sha256"], c["project_id"])
            for c in projects
            if c["scope"] == "RESOURCE_WINDOW"
        }
        actual = section["results"]
        assert ids == {(r["document_sha256"], r["project_id"]) for r in actual}
        assert len(actual) == len(ids)
        assert totals(actual) == section["summary"]
        assert all(0 <= r["attempts"] <= 2 and "fields" not in r for r in actual)
        sets.append({c["document_sha256"] for c in projects})
    assert sets[0].isdisjoint(sets[1])


def test_multiple_interleaved_columns_do_not_carry_right_hand_prose():
    doc = """Table 8: Alpha Mineral Resource                            Text on reserves in a different newspaper column
Category    Tonnes Mt    TREO %   TREO t                  Additional information on regional exploration near the site
                                                          The ore reserves for a different lease are discussed here
Indicated   4            2.0      80,000                  A guide to the geology of the region"""
    (row,) = scan(doc)
    assert row.fields["tonnage_mt"] == "4" and row.status() == "MASS_PASS"


def test_model_does_not_receive_reference_or_page_hint():
    from evaluation.vertify_jorc_retrieval import predict

    class Local:
        def create_chat_completion(self, **kw):
            assert "blind-marker" not in str(kw)
            prompt = kw["messages"][0]["content"]
            assert "Tonnage Mt = 20" in prompt and "TREO % = 1.5" in prompt
            return {"choices": [{"finish_reason": "length"}]}

    text = "Mineral Resources\nCategory    Tonnage Mt   TREO %\nInferred    20           1.5"
    task = dict(
        target="Inferred", fields=["tonnage_mt", "treo_pct"], reference="blind-marker", page=999
    )
    result = predict(task, text, scan(text), Local())
    assert result["page"] == 1 and result["attempts"] == [{}]
