"""Reconcile cited titles with public state grants. These are spatial observations only."""

import json
import re
from collections import defaultdict
from datetime import date
from hashlib import sha256
from pathlib import Path
from typing import Any
from uuid import UUID

from pydantic import Field
from shapely import union_all
from shapely.geometry import Point, shape
from shapely.geometry.base import BaseGeometry

from domain.titles import research_title
from ingestion.intake import read_json
from ingestion.national_roster import CONFIG, Digest, NationalRoster, words
from ingestion.regional_layers import Asset, nt_rows, read_asset
from schemas._base import StrictModel, Text

from .crs import InvalidProjectedGeometry, area_km2, normalize
from .regional import Parcel, combine, features, party, regional_row
from .research import FacilityIndex, resolve
from .research_layers import layer, read, title_index

PLAN = CONFIG / "regional_sources.json"
PILOT = CONFIG / "pilot_evidence.json"
PINS = CONFIG.parent / "tests" / "evaluation" / "pilot_layers.json"
Index = dict[tuple[str, str], list[Parcel]]


class Claim(StrictModel):
    project_id: UUID
    state: Text
    titles: list[Text] = Field(min_length=1)
    holder: Text
    source_sha256: Digest
    page: int = Field(gt=0)
    holder_page: int = Field(gt=0)
    anchor: Text
    same_row: bool = False


class Plan(StrictModel):
    as_of: date
    assets: dict[str, Asset]
    claims: list[Claim]


def load_plan() -> Plan:
    return Plan.model_validate_json(json.dumps(read_json(PLAN)))


def validate_claims(plan: Plan, roster: NationalRoster) -> None:
    if plan.as_of != roster.as_of or any(v.captured > plan.as_of for v in plan.assets.values()):
        raise ValueError("Spatial cutoff mismatch")
    seen: set[UUID] = set()
    pages = [(r.source_sha256, r.page) for r in plan.claims]
    for c in plan.claims:
        p = roster.index.get(c.project_id)
        if (
            not p
            or p.state != c.state
            or c.project_id in roster.reserved
            or c.project_id in seen
            or words(c.anchor) not in p.names
            or c.state not in {a.state for a in plan.assets.values()}
        ):
            raise ValueError("Ineligible project or jurisdiction")
        if pages.count((c.source_sha256, c.page)) > 1 and not c.same_row:
            raise ValueError("Multiple projects on one page require row anchors")
        seen.add(c.project_id)
        if len(set(c.titles)) != len(c.titles) or any(
            research_title(c.state, k) != k for k in c.titles
        ):
            raise ValueError("Expected canonical unique title labels")


def parcel_index(plan: Plan, cache: Path) -> Index:
    output: Index = defaultdict(list)
    for name, asset in plan.assets.items():
        if name.endswith("-ids"):
            continue
        raw = read_asset(cache, asset)
        if asset.state == "NT":
            labels = {k for c in plan.claims if c.state == "NT" for k in c.titles}
            rows = [(props, normalize(geom, 4283)) for props, geom in nt_rows(raw, labels)]
        else:
            ids = None
            if asset.state in {"WA", "QLD"}:
                control = plan.assets[name + "-ids"]
                if control.state != asset.state:
                    raise ValueError("Wrong object ID layer")
                ids = json.loads(read_asset(cache, control))
            rows = features(json.loads(raw), ids)
        for props, geom in rows:
            item = regional_row(asset.state, props, geom)
            output[item.state, item.label].append(item)
    return output


def _contains(text: str, value: str) -> bool:
    return f" {value} " in f" {text} "


def evaluate_claim(
    c: Claim, parcels: Index, text: str, holder_text: str, at: date
) -> tuple[dict[str, str], BaseGeometry | None]:
    states = {}
    polygons = []
    labels = set()
    for line in text.splitlines() if c.same_row else [text]:
        if c.same_row and not _contains(words(line), words(c.anchor)):
            continue
        for m in re.finditer(
            r"(?<!\w)(EPM|MIN|EL|ML|RL|MDL|[EMGPL])\s*([0-9]+(?:/[0-9]+)?)(?![\w/]|-[A-Z])",
            line.upper(),
        ):
            try:
                labels.add(research_title(c.state, m[0]))
            except ValueError:
                continue
    for label in c.titles:
        if not _contains(words(text), words(c.anchor)):
            states[label] = "PROJECT_NOT_IN_EVIDENCE"
        elif label not in labels:
            states[label] = "TITLE_NOT_IN_EVIDENCE"
        elif not _contains(party(holder_text), party(c.holder)):
            states[label] = "HOLDER_NOT_IN_EVIDENCE"
        else:
            states[label], geom = combine(parcels.get((c.state, label), []), at, c.holder)
            if geom is not None:
                polygons.append(geom)
    return states, union_all(polygons) if polygons else None


def observed_area(origin: BaseGeometry) -> tuple[float | None, str | None]:
    if isinstance(origin, Point):
        return None, "SITE_POINT"
    try:
        return round(area_km2(origin), 6), None
    except InvalidProjectedGeometry:
        return None, "INVALID_PROJECTED_GEOMETRY"


def compare(
    plan: Plan,
    roster: NationalRoster,
    cache: Path,
    layers: Path,
    evidence: dict[UUID, tuple[str, str]],
) -> dict[str, Any]:
    validate_claims(plan, roster)
    index = parcel_index(plan, cache)
    pins = json.loads(PINS.read_bytes())
    titles = title_index(layers, pins)
    sites = {}
    for f in read(layers, pins, "sites")["features"]:
        point = shape(f["geometry"])
        if not isinstance(point, Point):
            raise ValueError("Invalid site")
        sites[f["properties"]["site_code"]] = point
    facilities = {k: FacilityIndex(layer(layers, pins, k)) for k in ("port", "rail", "grid")}
    pilot = json.loads(PILOT.read_bytes())
    existing = {UUID(i["project_id"]): i["claim"] for i in pilot["projects"]}
    claims = {c.project_id: c for c in plan.claims}
    if claims.keys() & existing.keys():
        raise ValueError("Ambiguous source for existing project")
    rows = []
    for pid, p in roster.index.items():
        statuses: dict[str, str] = {}
        origin = None
        reason = None
        source = None
        if pid in roster.reserved:
            reason = "RESERVED"
        elif pid in existing:
            statuses, origin = resolve(existing[pid], titles, sites, plan.as_of)
            source = "PILOT"
        elif pid in claims:
            c = claims[pid]
            source = c.source_sha256
            if pid not in evidence:
                reason = "MISSING_DOCUMENT"
            else:
                statuses, origin = evaluate_claim(c, index, *evidence[pid], plan.as_of)
        else:
            reason = "NO_VERIFIED_TITLE_SOURCE"
        if origin is None and not reason:
            reason = "NO_IN_TERM_GEOMETRY"
        area, area_reason = observed_area(origin) if origin is not None else (None, reason)
        rows.append(
            dict(
                project_id=str(pid),
                state=p.state,
                name=p.name,
                source=source,
                titles=statuses,
                origin=origin.geom_type if origin is not None else None,
                observed_area_km2=area,
                area_missing_reason=area_reason,
                nearest={k: tree.nearest(origin) for k, tree in facilities.items()}
                if origin is not None
                else None,
                missing_reason=reason,
                eligible_for_mcda=False,
            )
        )
    return dict(
        use="OBSERVATION_ONLY",
        as_of=plan.as_of.isoformat(),
        layers={k: len(v.items) for k, v in facilities.items()},
        controls={
            p.name: sha256(p.read_bytes()).hexdigest()
            for p in [PLAN, PINS, PILOT, CONFIG / "national_roster.json"]
        },
        projects=rows,
    )
