"""Compare two private replays and export factual research indexes without model or PDF text."""

import argparse
import csv
import json
from collections import Counter
from hashlib import sha256
from pathlib import Path
from urllib.parse import urlsplit

from pydantic import TypeAdapter

from au_ree.coverage import summarize
from ingestion.coverage_planner import baseline, plan
from ingestion.documents import Event
from ingestion.reference_resolver import Citation


def compare(first, second):
    for name in ("report.json", "coverage.csv", "reference_search.csv"):
        if (first / name).read_bytes() != (second / name).read_bytes():
            raise ValueError("Replay mismatch: " + name)
    data = json.loads((first / "report.json").read_bytes())
    events = TypeAdapter(list[Event]).validate_json(json.dumps(data["events"]))
    refs = TypeAdapter(list[Citation]).validate_json(json.dumps(data["references"]))
    roster, prior = baseline()
    if data["summary"] != summarize(events, refs) or data["projects"] != plan(
        roster, prior, events
    ):
        raise ValueError("Inconsistent coverage report")
    index = {e.uid: e for e in events}
    for ref in refs:
        source = index[ref.source]
        if not (source.status == "REGISTERED" and 1 <= ref.page <= source.pages):
            raise ValueError("Invalid citation source")
        for uid in ref.candidates:
            if (
                uid not in data["sources"]
                or uid.split("/")[1] != ref.source.split("/")[1]
                or uid == ref.source
            ):
                raise ValueError("Unbound reference")
    return data


def write_index(report, folder):
    folder.mkdir(mode=0o700)
    data = report["sources"]
    with (folder / "document_sources.csv").open("w", newline="") as stream:
        writer = csv.writer(stream, lineterminator="\n")
        writer.writerow(
            [
                "source",
                "status",
                "depth",
                "published_at",
                "observed_on",
                "sha256",
                "pages",
                "projects",
                "url",
            ]
        )
        for event in report["events"]:
            uid = event["uid"]
            url = data[uid]["url"]
            parsed = urlsplit(url)
            if (
                parsed.scheme != "https"
                or parsed.query
                or parsed.fragment
                or parsed.username
                or parsed.password
            ):
                raise ValueError("Review source URL before exporting")
            writer.writerow(
                [
                    uid,
                    event["status"],
                    event["depth"],
                    data[uid]["published_at"],
                    data[uid]["observed_on"],
                    event["sha256"],
                    event["pages"],
                    " ".join(sorted(event["mentions"])),
                    url,
                ]
            )
    with (folder / "citation_candidates.csv").open("w", newline="") as stream:
        writer = csv.writer(stream, lineterminator="\n")
        writer.writerow(["source", "page", "cited_on", "status", "candidates", "context_sha256"])
        for ref in report["references"]:
            if ref["candidates"]:
                writer.writerow(
                    [
                        ref["source"],
                        ref["page"],
                        ref["cited_on"],
                        ref["status"],
                        " ".join(ref["candidates"]),
                        ref["context_sha256"],
                    ]
                )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("first", "second", "output"):
        parser.add_argument(name, type=Path)
    args = parser.parse_args()
    report = compare(args.first, args.second)
    write_index(report, args.output)
    for name in ("coverage.csv", "reference_search.csv"):
        (args.output / name).write_bytes((args.first / name).read_bytes())
    metrics = {
        k: report[k] for k in ("use", "as_of", "parser", "limit", "depth", "inputs", "summary")
    }
    metrics["fields"] = dict(
        Counter(status for row in report["projects"].values() for status in row["fields"].values())
    )
    metrics["files"] = {
        p.name: sha256(p.read_bytes()).hexdigest() for p in sorted(args.output.glob("*.csv"))
    }
    (args.output / "document_metrics.json").write_text(json.dumps(metrics, indent=2) + "\n")
