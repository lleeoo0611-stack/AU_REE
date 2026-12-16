"""Local development-only T04. Replay an annotated pair in natural and reversed grid order."""

import argparse
import copy
import json
import re
from pathlib import Path

from pydantic import TypeAdapter

from extraction.docling_parser import DoclingParser
from extraction.pipeline import approved_pdf, bind
from ingestion.golden import Gold
from ingestion.intake import read_json
from ingestion.local_importer import Rights

ROOT = Path(__file__).resolve().parents[2]


def check(export, gold, table):
    (page,) = bind(export, gold.sha256, 1, first=table.page)
    candidates = [t for t in page.tables if any("TREO" in h for h in t.headers)]
    (grid,) = candidates
    grades = grid.grades()
    matched = 0
    for kind in ("treo_ppm", "treo_no_ce_ppm"):
        cells = grades[kind]
        if len(cells) != len(table.rows):
            raise ValueError("Unexpected row count")
        for cell, row in zip(cells, table.rows, strict=True):
            if not cell.box or not any(
                c.row == cell.row and c.text == row.label for c in grid.cells
            ):
                raise ValueError("Missing source position or row label")
            if re.sub(r"^ppm\s+", "", cell.text.strip()) != str(getattr(row, kind)):
                raise ValueError("Source value mismatch")
            matched += 1
    return matched, grid.ref, {k: v[0].col for k, v in grades.items()}


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--mode", choices=["live"], required=True)
    parser.add_argument("--directory", type=Path, required=True)
    parser.add_argument("--rights", type=Path, required=True)
    parser.add_argument("--assets", type=Path, required=True)
    parser.add_argument("--gold", type=Path, required=True)
    args = parser.parse_args()
    key = args.gold.name.removesuffix(".gold.json")
    if args.gold.resolve().parent != ROOT / "tests/fixtures/golden":
        raise ValueError("Use a registered development reference")
    gold = Gold.model_validate_json(args.gold.read_bytes())
    rights = TypeAdapter(dict[str, Rights]).validate_python(read_json(args.rights))
    data = approved_pdf(args.directory, key, rights[key], gold.sha256)
    (table,) = [t for t in gold.tables if all(r.treo_no_ce_ppm is not None for r in t.rows)]
    export = DoclingParser(args.assets).convert(data, (table.page, table.page))
    matched, ref, cols = check(export, gold, table)
    a, b = cols["treo_ppm"], cols["treo_no_ce_ppm"]
    if abs(a - b) != 1:
        raise ValueError("Expected adjacent columns")
    variant = copy.deepcopy(export)
    (grid,) = [t for t in variant["tables"] if t["self_ref"] == ref]
    for cell in grid["data"]["table_cells"]:
        col = cell["start_col_offset_idx"]
        if col in (a, b):
            if cell["end_col_offset_idx"] != col + 1:
                raise ValueError("Cannot swap spanning cells")
            new = b if col == a else a
            cell.update(start_col_offset_idx=new, end_col_offset_idx=new + 1)
    swapped, _, new_cols = check(variant, gold, table)
    if new_cols != {"treo_ppm": b, "treo_no_ce_ppm": a}:
        raise ValueError("T04 failed")
    print(
        json.dumps(
            dict(development=key, page=table.page, original_cells=matched, permuted_cells=swapped)
        )
    )


if __name__ == "__main__":
    main()
