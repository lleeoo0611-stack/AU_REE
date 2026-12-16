"""Import local manifests or the JSON listing from ingestion.markit without network access."""

import argparse
import json
from hashlib import sha256
from pathlib import Path
from typing import Literal

from pydantic import Field, TypeAdapter

from schemas._base import StrictModel, Text

from .local_importer import Rights
from .registry import Publication, Receipt, Registry


class LocalEntry(StrictModel):
    filename: Text
    sha256: str | None = Field(default=None, pattern=r"^[a-f0-9]{64}$")
    publication: Publication


class Download(StrictModel):
    status: Literal["DOWNLOADED"]
    symbol: str = Field(pattern=r"^[A-Z0-9]{2,6}$")
    documentKey: str = Field(pattern=r"^[A-Za-z0-9][A-Za-z0-9_-]{0,127}$")
    headline: Text
    date: Text
    sha256: str = Field(pattern=r"^[a-f0-9]{64}$")


def import_markit(
    registry: Registry, directory: Path, row: object, permissions: dict[str, Rights]
) -> Receipt:
    from .markit import API, Announcement

    item = Download.model_validate(row)
    announcement = Announcement.model_validate(row)
    key = f"{item.symbol}/{item.documentKey}"
    if key not in permissions:
        raise PermissionError("Missing source grant")
    pub = Publication(
        provider="MarkitDigital",
        event_key=key,
        title=item.headline,
        published_at=announcement.date,
        source_url=f"{API}/file/{item.documentKey}",
        rights=permissions[key],
    )
    return registry.register(directory, item.documentKey + ".pdf", pub, expected_sha256=item.sha256)


def read_json(path: Path) -> object:
    def unique(pairs: list[tuple[str, object]]) -> dict[str, object]:
        result = dict(pairs)
        if len(result) != len(pairs):
            raise ValueError("Duplicate key in intake manifest")
        return result

    return json.loads(path.read_bytes(), object_pairs_hook=unique)


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("manifest", type=Path)
    parser.add_argument("--root", type=Path, default=Path("data"))
    parser.add_argument("--directory", type=Path)
    parser.add_argument(
        "--markit-rights", type=Path, help="Enable MarkitDigital format with per-key rights JSON"
    )
    args = parser.parse_args(argv)
    registry = Registry(args.root)
    directory = args.directory or args.root / "dropzone"
    rights = (
        TypeAdapter(dict[str, Rights]).validate_python(read_json(args.markit_rights))
        if args.markit_rights
        else None
    )
    rows = TypeAdapter(list[dict[str, object]]).validate_python(read_json(args.manifest))
    failed = False
    for index, row in enumerate(rows):
        try:
            if rights is not None:
                if row.get("status") in ("LISTED", "EMPTY_LIST"):
                    continue
                receipt = import_markit(registry, directory, row, rights)
            else:
                local = LocalEntry.model_validate_json(json.dumps(row))
                receipt = registry.register(
                    directory, local.filename, local.publication, expected_sha256=local.sha256
                )
            print(receipt.model_dump_json())
        except (OSError, ValueError) as exc:
            failed = True
            fingerprint = sha256(json.dumps(row, sort_keys=True).encode()).hexdigest()
            source_key = str(row.get("documentKey") or row.get("filename") or index)
            registry.record_failure(fingerprint, source_key, str(exc))
            print(
                json.dumps(
                    {
                        "status": "REVIEW_REQUIRED",
                        "index": index,
                        "documentKey": row.get("documentKey"),
                        "reason": str(exc),
                    }
                )
            )
    if failed:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
