"""GDA2020 spatial features. Distances are straight-line, within the supplied coverage."""

from collections.abc import Sequence
from decimal import Decimal
from functools import lru_cache
from typing import Any

import numpy as np
from numpy.typing import NDArray
from pyproj import Proj
from shapely import segmentize, transform, union_all
from shapely.geometry import Point
from shapely.geometry.base import BaseGeometry
from shapely.ops import nearest_points

from contracts.snapshot import Snapshot

from .coverage import verified
from .crs import STORAGE, albers, distance_km, normalize


@lru_cache(maxsize=32)
def _local(lon: float, lat: float) -> Proj:
    return Proj(proj="aeqd", ellps="GRS80", lon_0=lon, lat_0=lat)


def nearest_km(a: BaseGeometry, b: BaseGeometry) -> Decimal:
    """Refine nearest points on densified 7844 segments, then measure on GRS80."""
    if a.intersects(b):
        return Decimal(0)
    if isinstance(a, Point) and isinstance(b, Point):
        return Decimal(str(distance_km(a, b))).quantize(Decimal(".000000001"))
    x, y = nearest_points(a, b)
    left, right = segmentize(a, 0.005), segmentize(b, 0.005)
    for _ in range(4):
        proj = _local(x.x, x.y)

        def forward(xy: NDArray[np.float64], projection: Proj = proj) -> NDArray[np.float64]:
            return np.column_stack(projection(xy[:, 0].tolist(), xy[:, 1].tolist()))

        start, end = nearest_points(transform(left, forward), transform(right, forward))
        new = Point(proj(start.x, start.y, inverse=True))
        y = Point(proj(end.x, end.y, inverse=True))
        delta = x.distance(new)
        x = new
        if delta < 1e-10:
            break
    return Decimal(str(distance_km(x, y))).quantize(Decimal(".000000001"))


def overlap_pct(
    study: Sequence[BaseGeometry], layer: Sequence[BaseGeometry] | None
) -> Decimal | None:
    if not study or layer is None:
        return None
    if any(g.area == 0 for g in study):
        return None
    area = union_all([albers(segmentize(g, 0.005)) for g in study])
    if area.is_empty or area.area == 0:
        return None
    total = area.area
    if not total:
        return None
    coverage = union_all([albers(segmentize(g, 0.005)) for g in layer])
    if coverage.covers(area):
        return Decimal(100)
    part = area.intersection(coverage)
    if part.area == 0:
        return Decimal(0)
    return Decimal(str(min(100.0, 100 * part.area / total)))


DISTANCES = {
    "PORT": "dist_port_km",
    "RAILWAY": "dist_railway_km",
    "TRANSMISSION_GRID": "dist_grid_km",
    "WATER_SOURCE": "dist_water_km",
}
OVERLAYS = ("protected", "native_title", "application", "determination", "agreement")


def _bound(a: BaseGeometry, b: BaseGeometry) -> float:
    # Conservative bounding-box lower bound over the supported Australian extent.
    w, s, e, n = a.bounds
    x, y, u, v = b.bounds
    return max(0.0, 70 * max(x - e, w - u), 109 * max(y - n, s - v))


def features(s: Snapshot) -> dict[str, list[dict[str, Any]]]:
    def geom(obj: Any) -> BaseGeometry:
        return normalize(obj.model_dump(mode="json"), STORAGE)

    trusted = verified(s)
    at = s.as_of.date()
    leases = {
        t.tenement_id: geom(t.geometry)
        for t in s.tenements
        if (not t.valid_from or t.valid_from <= at) and (not t.valid_to or t.valid_to >= at)
    }
    deposits = {d.deposit_id: geom(d.geometry) for d in s.deposits if d.geometry}
    sites = [(f, geom(f.geometry)) for f in s.infrastructure]
    layers: dict[str, list[BaseGeometry]] = {
        k: [geom(a) for a in v.areas] for k, v in s.overlays.items()
    }
    distances: list[dict[str, Any]] = []
    within: list[dict[str, Any]] = []
    metrics: list[dict[str, Any]] = []
    sid = str(s.snapshot_id)
    for p in s.projects:
        pid = p.project_id
        study = {
            c.tenement_id: leases[c.tenement_id]
            for c in s.covers
            if c.project_id == pid and c.active(at) and c.tenement_id in leases
        }
        origins = {
            h.deposit_id: deposits[h.deposit_id]
            for h in s.hosts
            if h.project_id == pid and h.deposit_id in deposits
        }
        for did, location in origins.items():
            for tid, lease in study.items():
                if lease.covers(location):
                    within.append(
                        dict(
                            deposit_id=str(did),
                            tenement_id=str(tid),
                            predicate="COVERED_BY",
                            snapshot_id=sid,
                        )
                    )
        origin = "DEPOSIT_LOCATION"
        if not origins:
            origins = {tid: g.boundary for tid, g in study.items()}
            origin = "TENEMENT_BOUNDARY"
        polygons = list(study.values())
        record: dict[str, Any] = dict(
            project_id=str(pid),
            tenement_area_km2=str(union_all([albers(g) for g in polygons]).area / 1_000_000)
            if polygons
            else None,
        )
        for kind, field in DISTANCES.items():
            choices = [
                (_bound(g, target), key, facility, target)
                for facility, target in sites
                if facility.infrastructure_type == kind
                for key, g in origins.items()
            ]
            best = None
            for bound, key, facility, target in sorted(choices, key=lambda c: c[0]):
                if best and bound > float(best[0]):
                    break
                candidate = (
                    nearest_km(origins[key], target),
                    facility.infrastructure_id,
                    key,
                    facility.source_version,
                )
                if best is None or candidate < best:
                    best = candidate
            record[field] = None
            if best:
                dist, fid, oid, version = best
                eligible = (pid, kind) in trusted
                if eligible:
                    record[field] = str(dist)
                distances.append(
                    dict(
                        project_id=str(pid),
                        infrastructure_id=str(fid),
                        coverage_status="VERIFIED" if eligible else "PARTIAL",
                        eligible_for_mcda=int(eligible),
                        origin=origin,
                        origin_id=str(oid),
                        method="GEODESIC",
                        layer_version=version,
                        snapshot_id=sid,
                        distance_km=str(dist),
                    )
                )
        for name in OVERLAYS:
            pct = overlap_pct(polygons, layers.get(name))
            record[name + "_overlap_pct"] = str(pct) if pct is not None else None
        metrics.append(record)
    return dict(
        infrastructure_distances=distances, spatial_features=within, project_features=metrics
    )
