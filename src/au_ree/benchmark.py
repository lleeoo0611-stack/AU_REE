"""Reproducible synthetic GIS workload. All outputs are confined to temporary roots."""

import argparse
import json
from datetime import UTC, datetime
from pathlib import Path
from statistics import median
from tempfile import TemporaryDirectory
from time import perf_counter
from uuid import NAMESPACE_URL, uuid5

from contracts.snapshot import Covers, Snapshot
from schemas import Infrastructure, Project, Tenement
from schemas.spatial import Point, Polygon
from storage.repository import Repository


def workload(n: int) -> Snapshot:
    s = Snapshot(as_of=datetime(2026, 1, 1, tzinfo=UTC))
    for i in range(n):
        key = uuid5(NAMESPACE_URL, f"synthetic/{i}")
        tid = uuid5(key, "lease")
        x, y = 115.0 + i % 30 * 0.2, -30.0 + (i // 30) * 0.1
        s.projects.append(
            Project(project_id=key, project_name=f"P{i}", state="WA", development_stage="UNKNOWN")
        )
        ring = [(x, y), (x + 0.02, y), (x + 0.02, y + 0.02), (x, y + 0.02), (x, y)]
        s.tenements.append(
            Tenement(
                tenement_id=tid,
                jurisdiction="WA",
                official_tenement_number=str(i),
                tenement_type="E",
                tenement_status="LIVE",
                geometry=Polygon(type="Polygon", coordinates=[ring]),
                source_layer_version="synthetic",
            )
        )
        s.covers.append(
            Covers(project_id=key, tenement_id=tid, match_method="fixture", match_status="VERIFIED")
        )
        s.infrastructure.append(
            Infrastructure(
                infrastructure_id=uuid5(key, "site"),
                infrastructure_name=f"S{i}",
                infrastructure_type="PORT",
                geometry=Point(type="Point", coordinates=(x + 0.04, y)),
                source_layer="fixture",
                source_version="1",
            )
        )
    return s


def benchmark(n: int, repeats: int) -> dict[str, int | float]:
    if not 1 <= n <= 1000 or repeats < 1:
        raise ValueError("Expected 1..1000 projects and positive repeats")
    s = workload(n)
    publish = []
    rebuild = []
    for _ in range(repeats):
        with TemporaryDirectory() as folder:
            repo = Repository(Path(folder))
            start = perf_counter()
            graph = repo.publish(s)
            middle = perf_counter()
            replay = repo.rebuild()
            end = perf_counter()
            if graph.counts != replay.counts or replay.counts != (3 * n, 2 * n):
                raise ValueError("Projection mismatch")
            publish.append(middle - start)
            rebuild.append(end - middle)
            size = repo.path.stat().st_size
    return dict(
        projects=n,
        nodes=3 * n,
        edges=2 * n,
        bytes=size,
        repeats=repeats,
        publish_s=round(median(publish), 4),
        rebuild_s=round(median(rebuild), 4),
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--sizes", nargs="+", type=int, default=[17, 100])
    parser.add_argument("--repeats", type=int, default=3)
    a = parser.parse_args()
    for n in a.sizes:
        print(json.dumps(benchmark(n, a.repeats)))
