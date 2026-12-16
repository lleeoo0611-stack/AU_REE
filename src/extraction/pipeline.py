"""Bind model output to registered PDF bytes before using layout or OCR evidence."""

import json
import re
from dataclasses import asdict
from hashlib import sha256
from pathlib import Path
from typing import Any

from pydantic import TypeAdapter

from ingestion.intake import read_json
from ingestion.local_importer import Rights, read_pdf

from .docling_parser import ASSETS
from .ocr_router import Word
from .table_parser import Page, parse_layout, rebuild


def approved_pdf(folder: Path, key: str, rights: Rights, expected: str) -> bytes:
    data = read_pdf(folder, key + ".pdf", rights)
    if sha256(data).hexdigest() != expected:
        raise ValueError(f"Wrong PDF version for {key}")
    return data


def bind(export: dict[str, Any], digest: str, count: int, *, first: int = 1) -> tuple[Page, ...]:
    # Docling stores only the low 64 bits. Independently require the full file SHA upstream.
    if export["origin"]["binary_hash"] != int(digest[-16:], 16):
        raise ValueError("Unexpected Docling source")
    pages = parse_layout(export)
    if [p.number for p in pages] != list(range(first, first + count)):
        raise ValueError("Incomplete page coverage")
    return pages


def _identity(folder: Path, digest: str) -> dict[str, str]:
    return dict(
        source=digest,
        layout=sha256((folder / "layout.json").read_bytes()).hexdigest(),
        assets=sha256(ASSETS.read_bytes()).hexdigest(),
    )


def save(path: Path, data: object) -> None:
    """Never replace earlier evidence or salvage incomplete runs as successful."""
    with path.open("x", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, allow_nan=False, indent=2)
        f.write("\n")


def store_layout(folder: Path, export: dict[str, Any], digest: str, count: int) -> None:
    pages = bind(export, digest, count)
    links = [
        [dict(page=t.page, ref=t.ref, header_source=t.header_source) for t in group]
        for group in rebuild(pages)
        if len(group) > 1
    ]
    folder.mkdir(parents=True, exist_ok=True)
    save(folder / "layout.json", export)
    save(folder / "links.json", links)
    save(folder / "source.json", _identity(folder, digest))


def load_layout(folder: Path, digest: str, count: int) -> tuple[Page, ...]:
    if read_json(folder / "source.json") != _identity(folder, digest):
        raise ValueError("Stale layout evidence")
    export = read_json(folder / "layout.json")
    if not isinstance(export, dict):
        raise ValueError("Invalid layout")
    return bind(export, digest, count)


def store_ocr(folder: Path, digest: str, results: dict[int, tuple[Word, ...]]) -> None:
    identity = _identity(folder, digest)
    if read_json(folder / "source.json") != identity:
        raise ValueError("Stale layout evidence")
    save(
        folder / "ocr.json",
        dict(
            identity=identity,
            pages={str(n): [asdict(w) for w in items] for n, items in results.items()},
        ),
    )


def load_ocr(folder: Path, digest: str) -> dict[int, tuple[Word, ...]]:
    payload = read_json(folder / "ocr.json")
    if not isinstance(payload, dict) or payload.get("identity") != _identity(folder, digest):
        raise ValueError("Stale OCR evidence")
    adapter = TypeAdapter(tuple[Word, ...])
    result = {}
    for key, items in payload["pages"].items():
        if not re.fullmatch("[1-9][0-9]*", key):
            raise ValueError("Invalid OCR page")
        result[int(key)] = adapter.validate_json(json.dumps(items), strict=True)
    return result
