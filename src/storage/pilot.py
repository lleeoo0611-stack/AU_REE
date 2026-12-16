"""Replay W3 offline and publish only matched links, without inventing approved estimates."""

import argparse
import json
from datetime import datetime, time
from hashlib import sha256
from pathlib import Path
from zoneinfo import ZoneInfo

from pydantic import TypeAdapter

from gis.pilot import inputs, run
from ingestion.pilot import Pilot
from resolution.entity_matcher import Decision
from schemas import Infrastructure, Project, Tenement

from .repository import Repository
from .snapshot import Covers, Snapshot


def replay(root: Path, schedules: Path) -> Snapshot:
    register = Path("config/pilot.json")
    pilot = Pilot.model_validate_json(register.read_bytes())
    report = run(pilot, inputs(schedules), root, live=False)
    folder = root / "parsed" / "gis"
    decisions = TypeAdapter(list[Decision]).validate_json(json.dumps(report["decisions"]))
    links = [
        Covers(
            project_id=d.claim.project_id,
            tenement_id=d.tenement_id,
            match_method="W3 schedule " + d.claim.document_sha256 + " p." + str(d.claim.page),
            match_status="AUTO_MATCHED",
            valid_from=d.valid_from,
            valid_to=d.valid_to,
        )
        for d in decisions
        if d.status == "MATCHED" and d.tenement_id
    ]
    sources = {name: source["sha256"] for name, source in report["snapshots"].items()}
    for path in (register, schedules, root / "snapshots" / "gis.json"):
        sources[path.name] = sha256(path.read_bytes()).hexdigest()
    return Snapshot(
        as_of=datetime.combine(
            datetime.fromisoformat(report["as_of"]).date(),
            time.max,
            tzinfo=ZoneInfo(report["timezone"]),
        ),
        sources=sources,
        projects=[
            Project.model_validate(p.model_dump(include=set(Project.model_fields)))
            for p in pilot.candidates
        ],
        covers=links,
        tenements=TypeAdapter(list[Tenement]).validate_json(
            (folder / "tenements.json").read_bytes()
        ),
        infrastructure=TypeAdapter(list[Infrastructure]).validate_json(
            (folder / "infrastructure.json").read_bytes()
        ),
    )


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--gis-root", type=Path, required=True)
    parser.add_argument("--root", type=Path, default=Path("data"))
    parser.add_argument("--schedules", type=Path, default=Path("tests/fixtures/gis/schedules.json"))
    args = parser.parse_args()
    candidate = replay(args.gis_root, args.schedules)
    repo = Repository(args.root)
    graph = repo.publish(candidate)
    print(candidate.snapshot_id, graph.counts, repo.audit())


if __name__ == "__main__":
    main()
