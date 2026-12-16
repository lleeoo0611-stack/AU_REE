"""Standalone W1.5 manual annotation replay. No automated fetching or text persistence."""

import argparse
import hashlib
import json
import re
import subprocess
from decimal import Decimal
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit
from uuid import NAMESPACE_URL, uuid5

from jsonschema import Draft202012Validator

from schemas import Evidence, MineralResource, load_config
from validation.checks import mass_balance
from validation.units import UnitNormalizer

ROOT = Path(__file__).resolve().parents[2]


def verify(record: dict[str, Any], directory: Path, units: UnitNormalizer) -> None:
    pdf = directory / Path(urlsplit(record["url"]).path).name
    with pdf.open("rb") as source:
        if hashlib.file_digest(source, "sha256").hexdigest() != record["sha256"]:
            raise ValueError(f"{pdf.name}: changed document, review the annotation")
    page = str(record["page"])
    text = subprocess.check_output(
        ["pdftotext", "-layout", "-f", page, "-l", page, str(pdf), "-"], text=True
    )
    # These are manually labelled cells. Verify the row and page, do not infer
    # meanings from ordinal positions or count this as extraction accuracy.
    values = {
        "tonnage_mt": ("ore_mass", record["tonnage_mt"], "Mt", "Tonnes"),
        "treo_ppm": ("mass_grade", record["treo"], record["grade_unit"], "TREO"),
        "treo_no_ce_ppm": ("mass_grade", record["treo_no_ce_ppm"], "ppm", "TREO - CeO2"),
        "contained_treo_kt": ("contained_mass", record["contained_t"], "t", "TREO t"),
    }
    expected = {value for _, value, _, _ in values.values() if value is not None}
    matches = [
        line
        for line in text.splitlines()
        if re.match(r"^\s*Indicated\s+\d", line, re.I) and expected.issubset(line.split())
    ]
    if len(matches) != 1 or "JORC" not in text or "TREO" not in text:
        raise ValueError(f"{pdf.name} p.{page}: manually review evidence for this source revision")
    doc_id = uuid5(NAMESPACE_URL, record["url"])
    annotation = uuid5(doc_id, f"{page}/{record['table']}/Indicated")
    evidence = []
    fields = {}
    for field, (quantity, value, unit, header) in values.items():
        if value is None:
            continue
        measure = units.convert(quantity, value, unit, source_basis=header, target_basis=header)
        proof = Evidence(
            evidence_id=uuid5(annotation, field),
            document_id=doc_id,
            page_number=int(page),
            table_id=record["table"],
            row_label="Indicated",
            column_header=header,
            field_name=field,
            raw_value=value,
            raw_unit=unit,
            normalized_value=measure.normalized_value,
            normalized_unit=measure.normalized_unit,
            extraction_method="MANUAL",
            extraction_version="W1.5",
        )
        evidence.append(proof)
        fields[field] = measure.normalized_value

    resource = MineralResource(
        resource_id=annotation,
        estimate_set_id=uuid5(doc_id, record["table"]),
        category="INDICATED",
        row_type="DETAIL",
        is_total=False,
        oxide_basis="TREO",
        evidence_ids=[e.evidence_id for e in evidence],
        **fields,
    )
    for obj in [resource, *evidence]:
        path = ROOT / "schemas" / f"{type(obj).__name__}.schema.json"
        Draft202012Validator(json.loads(path.read_text())).validate(obj.model_dump(mode="json"))
    result = mass_balance(resource.tonnage_mt, resource.treo_ppm, resource.contained_treo_kt)
    error = (
        "n/a" if result.relative_error is None else f"{result.relative_error * Decimal(100):.4f}%"
    )
    print(
        record["issuer"],
        record["year"],
        page,
        resource.tonnage_mt,
        resource.treo_ppm,
        result.status,
        error,
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path, help="Private directory with approved PDF files")
    args = parser.parse_args()
    normalizer = UnitNormalizer(load_config(ROOT / "config").domain)
    for item in json.loads(Path(__file__).with_name("jorc_sources.json").read_text()):
        verify(item, args.directory.resolve(), normalizer)
