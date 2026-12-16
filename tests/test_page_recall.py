import pytest

from extraction.evaluation import Labels, Probe, compare, key_page, metrics, probe_hits
from extraction.ocr_router import Word
from extraction.table_parser import Block, Box, Page

box = Box(0, 0, 10, 10)


def page(n, text):
    return Page(n, 600, 800, (Block("b", "text", text, box),), (), (), None)


def test_kpi01_same_pages_and_ocr_confidence():
    pages = (
        page(1, ""),
        page(2, "2025 financial reserves and accounting estimates"),
        page(3, "Mineral Resource Estimate of 24 Mt at 700 ppm"),
    )
    labels = Labels(sha256="a" * 64, page_count=3, key_pages=[1, 3])
    word = Word("Indicated 40 Mt at 550 ppm TREO", 0.99, box)
    d = compare(labels, pages, {1: (word,)})
    assert d["baseline"]["fn"] == [1] and d["hybrid"]["tp"] == [1, 3]
    assert not key_page(pages[0], (Word(word.text, 0.1, box),))
    assert metrics([d["hybrid"]])["passed"] is True
    assert not metrics([d["baseline"]])["passed"]
    with pytest.raises(ValueError, match="incomplete"):
        compare(labels, pages, {})
    with pytest.raises(ValueError, match="incomplete"):
        compare(labels, pages[:2], {1: ()})


def test_negative_control_counts_false_positives_without_perfect_recall():
    d = compare(
        Labels(sha256="b" * 64, page_count=1, key_pages=[]),
        (page(1, "Other project Mineral Resource of 10 Mt"),),
        {},
    )
    assert d["baseline"]["fp"] == [1]
    assert metrics([d["baseline"]])["recall"] is None
    assert not metrics([d["hybrid"]])["passed"]


@pytest.mark.parametrize("numbers", [[0], [2], [1, 1]])
def test_invalid_labels(numbers):
    with pytest.raises(ValueError):
        Labels(sha256="c" * 64, page_count=1, key_pages=numbers)


def test_probe_must_match_value_and_location():
    p = page(1, "")
    target = Probe(x=5, y=5, raw="1,338")
    assert probe_hits(p, (Word("1,338", 0.99, box),), [target]) == 1
    assert probe_hits(p, (Word("1,338", 0.99, Box(60, 50, 70, 60)),), [target]) == 0
    assert probe_hits(p, (Word("1,330", 0.99, box),), [target]) == 0


def test_validation_manifest_matches_split_without_development_or_holdout():
    from pathlib import Path

    from pydantic import TypeAdapter

    from ingestion.golden import Corpus
    from ingestion.intake import read_json

    root = Path(__file__).parent / "fixtures"
    corpus = Corpus.model_validate_json((root / "golden/split.json").read_bytes())
    labels = TypeAdapter(dict[str, Labels]).validate_python(
        read_json(root / "layout/validation.json")
    )
    assert set(labels) == {d.key for d in corpus.documents if d.split == "validation"}
    assert len({item.sha256 for item in labels.values()}) == len(labels)
    assert not {item.sha256 for item in labels.values()} & {
        d.sha256 for d in corpus.documents if d.split != "validation"
    }


def test_kpi01_exact_boundary_and_pooled_denominator():
    small = {"tp": [], "fp": [], "fn": [1]}
    large = {"tp": list(range(1, 100)), "fp": [100], "fn": []}
    assert metrics([small, large]) == dict(
        tp=99, fp=1, fn=1, precision=0.99, recall=0.99, passed=True
    )
    assert metrics([small, large, small])["passed"] is False


def test_published_summary_uses_all_locked_pages_and_recomputes_offline():
    from hashlib import sha256
    from pathlib import Path

    from extraction.docling_parser import ASSETS
    from ingestion.intake import read_json

    tests = Path(__file__).parent
    report = read_json(tests / "fixtures/layout/page_recall_metrics.json")
    refs = read_json(tests / "fixtures/layout/validation.json")
    assert report["asset_manifest_sha256"] == sha256(ASSETS.read_bytes()).hexdigest()
    assert set(report["documents"]) == set(refs)
    for key, d in report["documents"].items():
        assert (d["sha256"], d["pages"]) == (refs[key]["sha256"], refs[key]["page_count"])
        universe = set(range(1, d["pages"] + 1))
        assert {int(n) for n in d["routes"]} <= universe
        for group in ("baseline", "hybrid"):
            cells = d[group]
            assert sorted(cells["tp"] + cells["fn"]) == refs[key]["key_pages"]
            assert set(cells["fp"]) <= universe - set(refs[key]["key_pages"])
            assert len(cells["fp"]) == len(set(cells["fp"]))
    for group in ("baseline", "hybrid"):
        assert report[group] == metrics(d[group] for d in report["documents"].values())
