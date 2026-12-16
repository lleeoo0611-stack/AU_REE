"""Independently check the W3 development run against permissioned PDFs and raw services."""

import argparse
import json
import subprocess
from collections import Counter
from datetime import UTC, datetime
from hashlib import sha256
from pathlib import Path

from pydantic import TypeAdapter

from ingestion.intake import read_json
from ingestion.local_importer import Rights, read_pdf


def verify(root: Path, directory: Path, permissions: dict[str, Rights]) -> None:
    def read(path):
        return json.loads(path.read_bytes())

    report = read(root / "parsed/gis/report.json")
    leases = {t["tenement_id"]: t for t in read(root / "parsed/gis/tenements.json")}
    projects = {p["project_id"]: p for p in read(Path("config/pilot.json"))["candidates"]}
    docs = {
        d["sha256"]: d
        for d in read(Path("tests/fixtures/golden/split.json"))["documents"]
        if d["status"] == "ANNOTATED"
    }
    registry = {}
    versions = {}
    for key, snap in report["snapshots"].items():
        blob = (root / "raw/gis" / (snap["sha256"] + ".geojson")).read_bytes()
        data = json.loads(blob)
        if (
            sha256(blob).hexdigest() != snap["sha256"]
            or not data["crs"]["properties"]["name"].endswith(":" + str(snap["source"]["epsg"]))
            or len(data["features"]) != snap["count"]
        ):
            raise ValueError("Failed snapshot check")
        versions[key] = {field: snap[field] for field in ("sha256", "count", "fetched_at")}
        versions[key]["epsg"] = snap["source"]["epsg"]
        if key not in {"WA", "SA"}:
            continue
        for f in data["features"]:
            p = f["properties"]
            number = p["fmt_tenid"] if key == "WA" else p["tenement_label"]
            index = (key, number.replace(" ", ""))
            if index in registry:
                raise ValueError("Ambiguous government record")
            if key == "WA":
                expiry = datetime.fromtimestamp(p["enddate"] / 1000, UTC).date().isoformat()
                status = p["tenstatus"]
            else:
                expiry = p["tenement_expiry_date"][:10]
                status = p["tenement_status"]
            registry[index] = (status.upper(), expiry, snap["sha256"])
    pages = {}
    queue = read(root / "review/review_queue.json")
    stats = Counter()
    observed = set()
    for d in report["decisions"]:
        c = d["claim"]
        digest = c["document_sha256"]
        doc = docs[digest]
        page = str(c["page"])
        if (digest, page) not in pages:
            permissions[doc["key"]].require_local()
            pdf = read_pdf(directory, doc["key"] + ".pdf", permissions[doc["key"]])
            if sha256(pdf).hexdigest() != digest:
                raise ValueError("Report hash mismatch")
            text = subprocess.check_output(
                ["pdftotext", "-layout", "-f", page, "-l", page, "-", "-"], input=pdf
            ).decode()
            pages[digest, page] = [" ".join(line.split()) for line in text.splitlines()]
        lines = pages[digest, page]
        project = projects[c["project_id"]]
        matches = [
            line
            for line in lines
            if line.startswith(project["project_name"] + " ")
            and {c["number"], c["state"], c["status"]} <= set(line.split())
        ]
        if (
            len(matches) != 1
            or c["project_id"] not in doc["project_ids"]
            or project["state"] != c["state"]
        ):
            raise ValueError("Unverified project or schedule row")
        index = (c["state"], c["number"])
        observed.add(index)
        status, expiry, version = registry[index]
        if status != c["status"].upper() or version not in d["source_versions"]:
            raise ValueError("Status or layer version mismatch")
        if status not in ("ACTIVE", "LIVE") or expiry < report["as_of"]:
            if (
                d["tenement_id"] is not None
                or d["status"] != "REVIEW_REQUIRED"
                or not any(item.get("evidence") == d for item in queue)
            ):
                raise ValueError("Missing review flag")
            stats["review_required"] += 1
        else:
            t = leases[d["tenement_id"]]
            if (t["jurisdiction"], t["official_tenement_number"].replace(" ", "")) != index or t[
                "source_layer_version"
            ] != version:
                raise ValueError("Incorrect title link")
            stats["matched"] += 1
    if observed != set(registry) or len(observed) != len(report["decisions"]):
        raise ValueError("Incomplete pilot comparison")
    print(
        json.dumps(
            dict(
                as_of=report["as_of"],
                development_only=True,
                checked=len(observed),
                counts=stats,
                projects_with_claims=sum(p["claimed"] > 0 for p in report["projects"]),
                windows=versions,
            ),
            indent=2,
        )
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    parser.add_argument("--root", type=Path, required=True)
    parser.add_argument("--rights", type=Path, required=True)
    args = parser.parse_args()
    verify(
        args.root,
        args.directory,
        TypeAdapter(dict[str, Rights]).validate_python(read_json(args.rights)),
    )
