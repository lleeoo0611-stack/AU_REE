"""Compare one alternative engine per run on the same bound Docling table regions."""

import argparse
import json
from collections import Counter
from dataclasses import asdict
from hashlib import sha256
from importlib.metadata import version
from pathlib import Path
from typing import Any

from pydantic import TypeAdapter

from contracts.snapshot import config
from extraction.docling_parser import ASSETS, DoclingParser
from extraction.document_layout import LayoutCache
from extraction.pipeline import approved_pdf, bind, save
from extraction.table_engines import (
    ASSET_PATH,
    TableMagic,
    compare_evidence,
    from_html,
    plumber,
    proposals,
    variant_key,
)
from extraction.table_grid import GridEngine, Issue, grid_rows
from extraction.table_parser import Box, Table
from ingestion.documents import poppler
from ingestion.intake import read_json
from ingestion.local_importer import Rights
from validation.units import UnitNormalizer


def _hash(v: object) -> str:
    return sha256(
        json.dumps(v, allow_nan=False, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()


def _read(path: Path, key: str) -> dict[str, Any]:
    raw = read_json(path)
    if (
        not isinstance(raw, dict)
        or raw.get("key") != key
        or raw.get("checksum") != _hash([key, raw.get("payload")])
        or not isinstance(raw.get("payload"), dict)
    ):
        raise ValueError("Corrupt comparison cache")
    return dict(raw["payload"])


def compare(
    data: bytes,
    pages: list[str],
    layout: LayoutCache,
    cache: Path,
    engine: GridEngine,
    assets: Path | None,
    selected: list[int],
) -> dict[str, Any]:
    if (
        not selected
        or len(set(selected)) != len(selected)
        or any(n < 1 or n > len(pages) for n in selected)
    ):
        raise ValueError("Expected distinct in-range pages")
    digest = sha256(data).hexdigest()
    units = UnitNormalizer(config().domain)
    fingerprint = sha256(ASSETS.read_bytes() + ASSET_PATH.read_bytes()).hexdigest()
    package = {
        "PP_TABLEMAGIC": "paddleocr",
        "DOCLING_UNMATCHED": "docling",
        "PDFPLUMBER": "pdfplumber",
        "DOCLING": "docling",
    }[engine]
    release = version(package)
    if engine == "PP_TABLEMAGIC":
        release += "/" + version("paddlex") + "/" + version("paddlepaddle")
    renderer = (
        "pdfminer.six/" + version("pdfminer.six")
        if engine == "PDFPLUMBER"
        else "pdfium/" + version("pypdfium2")
    )
    cache.mkdir(parents=True, exist_ok=True, mode=0o700)
    magic = None
    docling = None
    results: list[dict[str, Any]] = []
    for n in selected:
        page = layout.page(digest, n).page
        if not page or not page.tables:
            results.append(dict(page=n, status="NO_SOURCE_REGION"))
            continue
        refreshed = None
        for grid in page.tables:
            issues: list[Issue] = []
            original = grid_rows(grid, issues)
            if not original and not issues:
                continue
            box = grid.box
            key = variant_key(
                digest=digest,
                page=n,
                box=box,
                engine=engine,
                version=release,
                renderer=renderer,
                scale=2 if engine == "PP_TABLEMAGIC" else 1,
                assets=fingerprint,
            )
            row: dict[str, Any] = dict(
                page=n,
                ref=grid.ref,
                key=key,
                original=len(original),
                matched=0,
                missing=len(original),
                additional=0,
                triggers=[v.code for v in issues],
            )
            results.append(row)
            path = cache / (key + ".json")
            if not path.exists():
                payload: dict[str, Any]
                if engine == "PP_TABLEMAGIC":
                    if not assets:
                        raise ValueError("Missing staged PP-TableMagic assets")
                    magic = magic or TableMagic(assets)
                    try:
                        html, boxes = magic.read(data, n, box)
                    except ValueError:
                        row.update(status="INVALID_OR_AMBIGUOUS_GRID")
                        continue
                    payload = dict(html=html, boxes=[asdict(b) for b in boxes])
                elif engine == "DOCLING_UNMATCHED":
                    if not assets:
                        raise ValueError("Missing staged Docling assets")
                    docling = docling or DoclingParser(assets, match_cells=False)
                    if refreshed is None:
                        refreshed = docling.convert(data, (n, n))
                    (new_page,) = bind(refreshed, digest, 1, first=n)
                    payload = dict(grids=[asdict(t) for t in new_page.tables if t.box == box])
                elif engine == "PDFPLUMBER":
                    try:
                        payload = dict(grids=[asdict(t) for t in plumber(data, n, box)])
                    except ValueError:
                        payload = dict(grids=[], failure="UNRESOLVED_HEADER")
                else:
                    payload = dict(grids=[asdict(grid)])
                save(path, dict(key=key, payload=payload, checksum=_hash([key, payload])))
            cached = _read(path, key)
            try:
                if engine == "PP_TABLEMAGIC":
                    grids = [
                        from_html(
                            cached["html"],
                            n,
                            box,
                            "tablemagic/" + grid.ref,
                            [Box(**b) for b in cached["boxes"]],
                        )
                    ]
                else:
                    grids = TypeAdapter(list[Table]).validate_json(
                        json.dumps(cached["grids"]), strict=True
                    )
                if not grids:
                    row.update(status=cached.get("failure", "NO_MATCHING_GRID"))
                    continue
                candidates = [
                    d for t in grids for d in proposals(t, pages, digest, units, engine=engine)
                ]
                baseline = proposals(grid, pages, digest, units, engine="DOCLING")
                candidates = compare_evidence(baseline, candidates)
                before = Counter((w.ore.raw, w.grade.raw) for w in original)
                after = Counter(
                    (w.ore.raw, w.grade.raw)
                    for x in candidates
                    for w in x.cells
                    if w.engine == engine
                )
                row.update(
                    status="COMPARED",
                    matched=(before & after).total(),
                    conflicts=sum("ENGINE_READING_CONFLICT" in d.reasons for d in candidates),
                    missing=(before - after).total(),
                    additional=(after - before).total(),
                    candidates=[asdict(x) for x in candidates],
                )
            except ValueError:
                row.update(status="INVALID_OR_AMBIGUOUS_GRID")
    return dict(
        source=digest,
        engine=engine,
        version=release,
        renderer=renderer,
        asset_hash=fingerprint,
        pages=selected,
        regions=results,
        published=0,
    )


def main(argv: list[str]) -> None:
    p = argparse.ArgumentParser(prog="au-ree table-compare", description=__doc__)
    p.add_argument("--mode", choices=["live"], required=True)
    p.add_argument("--local-rights-confirmed", action="store_true", required=True)
    p.add_argument(
        "--engine", choices=["PP_TABLEMAGIC", "DOCLING_UNMATCHED", "PDFPLUMBER"], required=True
    )
    p.add_argument("--sha256", required=True)
    p.add_argument("--pages", type=int, nargs="+", required=True)
    for name in ("directory", "layout-cache", "cache", "output", "assets"):
        p.add_argument("--" + name, type=Path, required=name != "assets")
    args = p.parse_args(argv)
    if args.output.exists():
        raise FileExistsError(args.output)
    data = approved_pdf(
        args.directory,
        args.sha256,
        Rights(
            license_status="RESTRICTED", basis="Local comparison only", acquire=True, retain=True
        ),
        args.sha256,
    )
    report = compare(
        data,
        poppler(data),
        LayoutCache(args.layout_cache),
        args.cache,
        args.engine,
        args.assets,
        args.pages,
    )
    save(args.output, json.loads(json.dumps(report, default=str, allow_nan=False)))
    print(
        json.dumps(
            dict(
                engine=args.engine,
                status=Counter(x["status"] for x in report["regions"]),
                published=0,
            )
        )
    )
