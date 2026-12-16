"""Explicit local replay of five approved development files. Never open holdout PDFs."""

import argparse
import re
import subprocess
from collections import Counter
from pathlib import Path

from pydantic import TypeAdapter

from ingestion.golden import Corpus, check_gold, read_gold
from ingestion.intake import read_json
from ingestion.local_importer import Rights
from ingestion.pilot import Pilot
from ingestion.registry import Publication, Registry
from schemas import load_config
from validation.units import UnitNormalizer

ROOT = Path(__file__).resolve().parents[2]
FOLDER = ROOT / "tests/fixtures/golden"


def verify(directory: Path, root: Path, permissions: dict[str, Rights]) -> None:
    corpus = Corpus.model_validate_json((FOLDER / "split.json").read_bytes())
    corpus.check_split(Pilot.model_validate_json((ROOT / "config/pilot.json").read_bytes()))
    rows = list(check_gold(corpus, FOLDER, UnitNormalizer(load_config(ROOT / "config").domain)))
    registry = Registry(root)
    matched = 0
    for item in corpus.documents:
        if item.status != "ANNOTATED":
            continue
        gold = read_gold(item, FOLDER)
        pub = Publication(
            provider=item.issuer,
            event_key=item.key,
            title=item.title,
            published_at=item.published_at,
            source_url=item.url,
            rights=permissions[item.key],
        )
        receipt = registry.register(directory, item.key + ".pdf", pub, expected_sha256=gold.sha256)
        for table in gold.tables:
            page = str(table.page)
            text = subprocess.check_output(
                [
                    "pdftotext",
                    "-layout",
                    "-f",
                    page,
                    "-l",
                    page,
                    str(registry.root / receipt.document.local_path),
                    "-",
                ],
                text=True,
            )
            if "JORC" not in text or "TREO" not in text:
                raise ValueError(f"{item.key}: unexpected page")
            for row in table.rows:
                fields = [
                    row.tonnes,
                    row.treo,
                    row.contained,
                    row.treo_no_ce_ppm,
                    row.mreo_pct_of_treo,
                ]
                tokens = Counter(str(v) for v in fields if v is not None)
                hits = [
                    line
                    for line in text.splitlines()
                    if re.match(r"^\s*" + re.escape(row.label) + r"\s+\d", line)
                    and tokens <= Counter(line.split())
                ]
                if len(hits) != 1:
                    raise ValueError(
                        f"{item.key} page {page} {table.table} {row.label}: check original"
                    )
                matched += 1
        print(item.key, receipt.occurrence_id, len(gold.tables), "tables")
    if matched != len(rows):
        raise ValueError("Row count mismatch")
    print(matched, "rows,", sum(len(proof) for _, proof in rows), "evidence cells")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    parser.add_argument("--root", type=Path, required=True)
    parser.add_argument("--rights", type=Path, required=True)
    args = parser.parse_args()
    verify(
        args.directory,
        args.root,
        TypeAdapter(dict[str, Rights]).validate_python(read_json(args.rights)),
    )
