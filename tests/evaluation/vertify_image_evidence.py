"""Local independent pixel replay on the existing Australian validation split."""

import argparse
import json
from collections import Counter
from dataclasses import asdict
from hashlib import sha256
from pathlib import Path

from contracts.snapshot import config
from evaluation.verify_layout import references
from extraction.image_evidence import check_images
from extraction.pipeline import approved_pdf, load_layout, load_ocr, save
from extraction.resource_tables import locate
from extraction.table_regions import recover
from ingestion.documents import poppler
from ingestion.intake import read_json
from ingestion.local_importer import Rights
from validation.units import UnitNormalizer


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--mode", choices=["live"], required=True)
    for name in ("directory", "run", "rights", "output"):
        parser.add_argument("--" + name, type=Path, required=True)
    args = parser.parse_args()
    grants = read_json(args.rights)
    units = UnitNormalizer(config().domain)
    results = {}
    for key, label in references().items():
        digest = label.sha256
        data = approved_pdf(args.directory, key, Rights.model_validate(grants[key]), digest)
        pages = poppler(data)
        if len(pages) != label.page_count:
            raise ValueError("Page count changed")
        folder = args.run / digest
        layouts = load_layout(folder, digest, len(pages))
        words = load_ocr(folder, digest)
        native = locate(pages, units).rows
        recovery = recover(digest, pages, native, {p.number: p for p in layouts}, words, {})
        checks = check_images(data, recovery, words)
        cells = [m for c in checks for m in (c.ore, c.treo)]
        results[key] = dict(
            pdf_sha256=digest,
            pages=len(pages),
            engines=sorted({c.engine for c in checks}),
            checks_sha256=sha256(
                json.dumps([asdict(c) for c in checks], sort_keys=True, allow_nan=False).encode()
            ).hexdigest(),
            image_pages=sorted({c.page for c in checks}),
            rows=Counter(c.status for c in checks),
            cells=Counter(m.status for m in cells),
            literal_agreement=sum(
                m.secondary is not None and m.secondary.text.strip() == m.primary.text.strip()
                for m in cells
            ),
        )
    save(args.output, dict(use="RESEARCH_ONLY", documents=results, published=0))


if __name__ == "__main__":
    main()
