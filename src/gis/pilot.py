"""Pilot GIS intake, normalization and review. Writes private artifacts only."""

import argparse
import json
from datetime import date
from pathlib import Path
from typing import Any
from uuid import UUID
from zoneinfo import ZoneInfo

import httpx
from pydantic import Field, TypeAdapter
from shapely.geometry import Point

from ingestion.gis_client import Layer, Snapshot, catalog, fetch, query, replay
from ingestion.intake import read_json
from ingestion.pilot import Pilot
from resolution.entity_matcher import Claim, queue_reviews, resolve
from schemas import Infrastructure, Tenement
from schemas._base import Versioned
from schemas.entities import State
from schemas.loader import _load

from .crs import distance_km
from .layers import facility, title
from .providers import provider


class Controls(Versioned):
    windows: dict[State, str] = Field(min_length=2)
    port_tolerance_m: int = Field(gt=0)


def inputs(path: Path) -> list[Claim]:
    groups = TypeAdapter(list[dict[str, Any]]).validate_python(read_json(path))
    claims = []
    seen: set[tuple[UUID, State, str, str, int]] = set()
    for group in groups:
        numbers = group.pop("numbers", None)
        if not isinstance(numbers, list) or not numbers:
            raise ValueError("Missing scheduled numbers")
        for n in numbers:
            c = Claim.model_validate_json(json.dumps(group | dict(number=n)))
            key = (c.project_id, c.state, title(c.state, c.number), c.document_sha256, c.page)
            if key in seen:
                raise ValueError("Duplicate schedule entry")
            seen.add(key)
            claims.append(c)
    return claims


def scopes(claims: list[Claim], controls: Controls) -> dict[str, tuple[Layer, dict[str, str]]]:
    jobs: dict[str, tuple[Layer, dict[str, str]]] = {}
    for state, window in controls.windows.items():
        adapter = provider(state)
        numbers = [title(c.state, c.number) for c in claims if c.state == state]
        if numbers:
            jobs[state] = (adapter.layer, adapter.request(numbers))
        infra: list[Layer] = ["port", "rail", "grid"]
        for layer in infra:
            jobs[state + "_" + layer] = (layer, query(layer, bbox=window))
    return jobs


def run(
    pilot: Pilot,
    claims: list[Claim],
    root: Path,
    *,
    live: bool = False,
    transport: httpx.BaseTransport | None = None,
    as_of: date | None = None,
) -> dict[str, Any]:
    controls = _load(Path("config/gis.yaml"), Controls)
    jobs = scopes(claims, controls)
    sources = catalog().layers
    raw = root / "raw" / "gis"
    manifest = root / "snapshots" / "gis.json"
    snaps: dict[str, Snapshot] = {}
    if live:
        if manifest.exists():
            raise FileExistsError("Choose a new private root for each live acquisition")
        with httpx.Client(transport=transport, timeout=60) as client:
            for key, (layer, params) in jobs.items():
                snaps[key] = fetch(client, sources[layer], params, raw, live=True)
        manifest.parent.mkdir(exist_ok=True, parents=True)
        with manifest.open("x") as f:
            json.dump({k: s.model_dump(mode="json") for k, s in snaps.items()}, f, indent=2)
    else:
        snaps = TypeAdapter(dict[str, Snapshot]).validate_json(manifest.read_bytes())
    if set(snaps) != set(jobs):
        raise ValueError("Snapshot scope mismatch")
    leases: list[Tenement] = []
    facilities: list[Infrastructure] = []
    errors: dict[str, float] = {}
    for key, (layer, params) in jobs.items():
        snap = snaps[key]
        if snap.source != sources[layer] or snap.params != params:
            raise ValueError("Snapshot scope or source mismatch")
        for row in replay(snap, raw):
            if layer in ("wa", "sa"):
                leases.append(provider(key).normalize(row, snap.sha256))
            else:
                item = facility(layer, snap.source, row, snap.sha256)
                if item.geometry.type == "Point":
                    props = row["properties"]
                    err = 1000 * distance_km(
                        Point(item.geometry.coordinates),
                        Point(props["longitude"], props["latitude"]),
                    )
                    if err > controls.port_tolerance_m:
                        raise ValueError("Port control exceeds tolerance")
                    errors[str(item.infrastructure_id)] = err
                facilities.append(item)
    captured = {s.fetched_at.astimezone(ZoneInfo("Australia/Perth")).date() for s in snaps.values()}
    if len(captured) != 1 or (as_of is not None and as_of not in captured):
        raise ValueError("Current layers require one consistent snapshot date (Australia/Perth)")
    at = captured.pop()
    decisions = resolve(list(pilot.candidates), claims, leases, at)
    queue_reviews(root / "review" / "review_queue.json", decisions)
    coverage = []
    for project in pilot.candidates:
        matches = [d for d in decisions if d.claim.project_id == project.project_id]
        coverage.append(
            dict(
                project_id=str(project.project_id),
                name=project.project_name,
                claimed=len(matches),
                matched=sum(d.status == "MATCHED" for d in matches),
                missing_reason=None if matches else "SOURCE_UNAVAILABLE",
                missing_detail=None if matches else "NO_SCHEDULE",
            )
        )
    report = dict(
        as_of=at.isoformat(),
        timezone="Australia/Perth",
        storage_crs="EPSG:7844",
        area_crs="EPSG:9473",
        snapshots={k: s.model_dump(mode="json") for k, s in snaps.items()},
        matched=sum(d.status == "MATCHED" for d in decisions),
        uncovered=sum(not p["claimed"] for p in coverage),
        projects=coverage,
        port_errors_m=errors,
        decisions=[d.model_dump(mode="json") for d in decisions],
    )
    folder = root / "parsed" / "gis"
    folder.mkdir(parents=True, exist_ok=True)
    for name, rows in (("tenements", leases), ("infrastructure", facilities)):
        (folder / f"{name}.json").write_text(json.dumps([r.model_dump(mode="json") for r in rows]))
    (folder / "report.json").write_text(json.dumps(report, indent=2))
    return report


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, required=True)
    parser.add_argument("--live", action="store_true")
    parser.add_argument("--as-of", type=date.fromisoformat)
    parser.add_argument("--schedules", type=Path, default=Path("tests/fixtures/gis/schedules.json"))
    args = parser.parse_args(argv)
    pilot = Pilot.model_validate_json(Path("config/pilot.json").read_bytes())
    claims = inputs(args.schedules)
    report = run(pilot, claims, args.root, live=args.live, as_of=args.as_of)
    print(
        f"{report['matched']}/{len(claims)} matched, {report['uncovered']} projects without a schedule"
    )


if __name__ == "__main__":
    main()
