"""Recheck local release crosswalks against archived ASX/RNS metadata, never fetch a PDF."""

import argparse
import csv
import re
import subprocess
from datetime import datetime
from hashlib import sha256
from pathlib import Path
from zoneinfo import ZoneInfo

from pydantic import TypeAdapter

from au_ree.coverage import read_catalog
from extraction.pipeline import approved_pdf
from ingestion.announcement_archive import Release, check_cover, check_rns, index_url, parse_index
from ingestion.intake import read_json
from ingestion.local_importer import Rights

FOLDER = Path(__file__).parent


def snapshot(cache, digest):
    if not re.fullmatch("[a-f0-9]{64}", digest):
        raise ValueError("Invalid metadata digest")
    file = cache / (digest + ".html")
    if file.is_symlink():
        raise ValueError("Link in archive")
    data = file.read_bytes()
    if sha256(data).hexdigest() != digest:
        raise ValueError("Metadata changed")
    return data


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for key in ("catalog", "rights", "directory", "cache"):
        parser.add_argument("--" + key, type=Path, required=True)
    args = parser.parse_args()
    inputs = read_json(FOLDER / "document_metrics.json")["inputs"]
    if (
        sha256(args.rights.read_bytes()).hexdigest() != inputs["grants"]
        or sha256(args.catalog.read_bytes()).hexdigest() != inputs["catalog"]
    ):
        raise ValueError("Changed catalog or permissions")
    local = {p.uid: p for p in read_catalog(args.catalog) if p.provider == "Local" and p.date}
    grants = TypeAdapter(dict[str, Rights]).validate_python(read_json(args.rights))
    with (FOLDER / "release_sources.csv").open() as stream:
        records = list(csv.DictReader(stream))
    for row in records:
        uid = row["source"]
        item = local.pop(uid)
        stamp = datetime.fromisoformat(row["published_at"])
        if not item.sha256 or (item.sha256, item.exchange, item.date) != (
            row["sha256"],
            row["exchange"],
            stamp,
        ):
            raise ValueError("Mismatched publication")
        payload = approved_pdf(args.directory, item.sha256, grants[uid], item.sha256)
        pdf = subprocess.run(
            ["pdftotext", "-", "-"], input=payload, timeout=120, check=True, capture_output=True
        ).stdout.decode()
        if pdf.count("\f") != int(row["pages"]):
            raise ValueError("Page mismatch")
        check_cover(pdf, item.symbol, item.headline, item.day.year, item.source)
        src = snapshot(args.cache, row["metadata_sha256"])
        release = Release(row["release_id"], item.headline, stamp, int(row["pages"]))
        if item.london:
            idx = snapshot(args.cache, row["index_sha256"])
            if not re.fullmatch(
                rf"https://www\.investegate\.co\.uk/company/{item.symbol}(?:\?page=[1-9][0-9]*)?",
                row["index_url"],
            ):
                raise ValueError("Invalid RNS index")
            overlap = check_rns(
                idx.decode(), src.decode(), pdf, row["metadata_url"], item.symbol, release
            )
            print(uid, f"{overlap:.3%}")
        else:
            year = stamp.astimezone(ZoneInfo("Australia/Sydney")).year
            if (
                not row["metadata_url"] == row["index_url"] == index_url(item.symbol, year)
                or row["metadata_sha256"] != row["index_sha256"]
                or release not in parse_index(src, item.symbol, year)
            ):
                raise ValueError("ASX event mismatch")
    if local or not records:
        raise ValueError("Incomplete local coverage")
    print("Confirmed release metadata", len(records))


if __name__ == "__main__":
    main()
