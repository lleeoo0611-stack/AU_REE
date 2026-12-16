"""Authorized, local-only diagnostic. No LLM requests or formal resource writes."""

import argparse
import json
from decimal import Decimal
from pathlib import Path

from pydantic import TypeAdapter

from extraction.evaluation import Labels
from extraction.llm_mapper import SourceCell
from extraction.pipeline import approved_pdf, load_layout, load_ocr, save
from extraction.source_rows import literal_values, ocr_rows
from ingestion.golden import Corpus
from ingestion.intake import read_json
from ingestion.local_importer import Rights
from ingestion.pilot import Pilot
from schemas import load_config
from validation.field_scores import Fact, score
from validation.units import UnitNormalizer

ROOT = Path(__file__).resolve().parents[2]
FIX = ROOT / "tests/fixtures"
FIELDS = {
    "tonnage_mt": ("ore_mass", "Mt"),
    "treo_ppm": ("mass_grade", "ppm"),
    "mreo_ppm": ("mass_grade", "ppm"),
}


def native_rows(page, refs):
    for table in page.tables:
        if table.ref not in refs:
            continue
        categories = [c for c in table.cells if c.header and "classification" in c.text.casefold()]
        if len(categories) != 1:
            continue
        header = categories[0]
        domain = header.text.casefold().split("classification")[0].strip().upper()
        for label in table.cells:
            if (
                label.header
                or label.col != header.col
                or label.text.casefold() in ("total", "subtotal")
            ):
                continue
            cells = [
                SourceCell(header=table.headers[c.col], text=c.text, box=c.box)
                for c in table.cells
                if c.row == label.row
                and c.col != label.col
                and c.end_col == c.col + 1
                and table.headers[c.col]
            ]
            yield table.ref, domain, label.text, cells


def image_rows(words):
    (prospect,) = [w for w in words if w.text.casefold() == "prospect"]
    for row in ocr_rows(words):
        label = words[row.index]
        hits = [
            w
            for w in words
            if w.confidence >= 0.6
            and w.box.left <= (prospect.box.left + prospect.box.right) / 2 <= w.box.right
            and w.box.top <= (label.box.top + label.box.bottom) / 2 <= w.box.bottom
        ]
        if len(hits) == 1:
            yield "OCR", hits[0].text, row.label, row.cells


def diagnose(key, project, digest, spec, pages, words, normalizer):
    n = spec["page"]
    refs = spec["tables"]
    # Only locator metadata is supplied to the detector. Score after predictions are frozen.
    detected = image_rows(words.get(n, ())) if refs == ["OCR"] else native_rows(pages[n - 1], refs)
    actual = []
    errors = 0
    checked = 0
    try:
        for ref, domain, label, cells in detected:
            values = literal_values(cells, spec["basis"])
            for v in values:
                if v.field not in FIELDS:
                    continue
                quantity, _ = FIELDS[v.field]
                checked += 1
                result = normalizer.convert(
                    quantity, v.value, v.unit, source_basis=v.field, target_basis=v.field
                )
                actual.append(
                    Fact(
                        project,
                        digest,
                        domain,
                        spec["basis"],
                        n,
                        ref,
                        label,
                        v.field,
                        result.normalized_value,
                        result.normalized_unit,
                    )
                )
    except ValueError:
        errors += 1
    expected = []
    for ref, domain, label, mt, treo, mreo in spec["rows"]:
        for field, value in {"tonnage_mt": mt, "treo_ppm": treo, "mreo_ppm": mreo}.items():
            if value is not None:
                expected.append(
                    Fact(
                        project,
                        digest,
                        domain,
                        spec["basis"],
                        n,
                        ref,
                        label,
                        field,
                        Decimal(value),
                        FIELDS[field][1],
                    )
                )
    return (
        dict(
            document=key,
            automatic=score(expected, actual),
            after_manual_review=None,
            fields={
                f: score([v for v in expected if v.field == f], [v for v in actual if v.field == f])
                for f in FIELDS
            },
            normalized_fields_checked=checked,
            parse_or_unit_errors=errors,
        ),
        expected,
        actual,
    )


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--mode", choices=["live"], required=True, help="Real local files only")
    for arg in ("directory", "rights", "run", "output"):
        parser.add_argument("--" + arg, type=Path, required=True)
    args = parser.parse_args()
    configs = load_config(ROOT / "config")
    permissions = TypeAdapter(dict[str, Rights]).validate_python(read_json(args.rights))
    corpus = Corpus.model_validate_json((FIX / "golden/split.json").read_bytes())
    corpus.check_split(Pilot.model_validate_json((ROOT / "config/pilot.json").read_bytes()))
    refs = TypeAdapter(dict[str, Labels]).validate_python(read_json(FIX / "layout/validation.json"))
    docs = {d.key: d for d in corpus.documents if d.split == "validation"}
    if set(refs) != set(docs):
        raise ValueError("Validation split mismatch")
    reference = read_json(FIX / "extraction/reference.json")
    normalizer = UnitNormalizer(configs.domain)
    results = {}
    gold = []
    predictions = []
    for key, ref in refs.items():
        approved_pdf(args.directory, key, permissions[key], ref.sha256)
        folder = args.run / ref.sha256
        pages = load_layout(folder, ref.sha256, ref.page_count)
        words = load_ocr(folder, ref.sha256)
        if key not in reference:
            results[key] = dict(status="NO_FIELD_REFERENCE")
            continue
        (project,) = docs[key].project_ids
        result, expected, actual = diagnose(
            key, str(project), ref.sha256, reference[key], pages, words, normalizer
        )
        gold.extend(expected)
        predictions.extend(actual)
        results[key] = result
    summary = dict(
        mode="local_diagnostic",
        external_requests=0,
        source_pages=sum(r.page_count for r in refs.values()),
        documents=results,
        automatic=score(gold, predictions),
        after_manual_review=None,
    )
    save(args.output, summary)
    print(json.dumps(summary["automatic"]))


if __name__ == "__main__":
    main()
