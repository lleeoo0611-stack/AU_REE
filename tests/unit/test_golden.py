import json
from pathlib import Path

import pytest

from ingestion.golden import Corpus, check_gold
from ingestion.pilot import Pilot
from schemas import load_config
from validation.units import UnitNormalizer

FOLDER = Path("tests/fixtures/golden")
PILOT = Pilot.model_validate_json(Path("config/pilot.json").read_bytes())


def test_dev():
    corpus = Corpus.model_validate_json((FOLDER / "split.json").read_bytes())
    corpus.check_split(PILOT)
    rows = list(check_gold(corpus, FOLDER, UnitNormalizer(load_config().domain)))
    assert len(rows) == 24
    assert sum(len(evidence) for _, evidence in rows) == 66
    assert sum(row.is_total for row, _ in rows) == 7
    assert sum(row.row_type == "SUBTOTAL" for row, _ in rows) == 2
    assert sum(row.contained_treo_kt is not None for row, _ in rows) == 10
    assert all(row.validation_status == "PENDING" for row, _ in rows)
    assert len({e.evidence_id for _, proof in rows for e in proof}) == 66
    ratios = [e for _, proof in rows for e in proof if e.raw_unit == "%TREO"]
    assert len(ratios) == 4
    assert all(e.normalized_unit == "fraction" and e.normalized_value < 1 for e in ratios)
    assert all(row.mreo_ppm is None for row, _ in rows)
    assert len({row.resource_id for row, _ in rows}) == 24


@pytest.mark.parametrize("problem", ["hash", "url", "split", "issuer", "project", "count"])
def test_no_leaks(problem):
    data = json.loads((FOLDER / "split.json").read_text())
    rows = data["documents"]
    match problem:
        case "hash":
            rows[0]["sha256"] = rows[1]["sha256"]
        case "url":
            rows[-1]["url"] = rows[0]["url"]
        case "split":
            rows[-1]["split"] = "validation"
        case "issuer":
            rows[1]["issuer"] = "X"
        case "project":
            rows[-1]["project_ids"] = rows[0]["project_ids"]
        case "count":
            rows.pop(0)
    with pytest.raises(ValueError):
        Corpus.model_validate_json(json.dumps(data)).check_split(PILOT)


def test_corrupt_annotation(tmp_path):
    corpus = Corpus.model_validate_json((FOLDER / "split.json").read_bytes())
    for path in FOLDER.glob("*.gold.json"):
        data = json.loads(path.read_text())
        data["tables"][0]["rows"][0]["treo_ppm"] = "1"
        (tmp_path / path.name).write_text(json.dumps(data))
    with pytest.raises(ValueError, match="normalized"):
        list(check_gold(corpus, tmp_path, UnitNormalizer(load_config().domain)))
