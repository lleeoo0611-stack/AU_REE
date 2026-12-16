"""Replay the research snapshot only. No rights, ownership or publication decisions."""

import argparse
import json
import re
from datetime import date
from hashlib import sha256
from pathlib import Path

from shapely.geometry import shape

from gis.research import nearest, resolve

ROOT = Path(__file__).resolve().parents[2]
CONFIG = ROOT / "config/pilot_evidence.json"
LOCK = ROOT / "tests/evaluation/pilot_layers.json"


def read(directory, lock, key):
    data = (directory / (key + ".json")).read_bytes()
    if sha256(data).hexdigest() != lock[key]["sha256"]:
        raise ValueError("Changed source: " + key)
    obj = json.loads(data)
    if "features" in obj:
        crs = obj["crs"]["properties"]["name"]
        if crs not in {"EPSG:7844", "urn:ogc:def:crs:EPSG::7844"} or obj.get(
            "exceededTransferLimit"
        ):
            raise ValueError("Invalid or truncated layer")
        if int(obj.get("totalFeatures", len(obj["features"]))) != len(obj["features"]):
            raise ValueError("Incomplete WFS")
    return obj


def title_id(props):
    return re.sub(
        r"(\d\d)/0+(\d+)",
        r"\1/\2",
        props.get("fmt_tenid", props.get("tenement_label")).replace(" ", ""),
    )


def layer(directory, lock, kind):
    ids = read(directory, lock, kind + "-ids")["objectIds"]
    items = {}
    for start in range(0, len(ids), 900):
        for row in read(directory, lock, kind + str(start))["features"]:
            key = row["properties"]["objectid"]
            geo = shape(row["geometry"])
            if key in items or not geo.is_valid or geo.is_empty:
                raise ValueError("Duplicate or invalid facility")
            items[key] = geo
    if not ids or len(ids) != len(items) or set(items) != set(ids):
        raise ValueError("Incomplete service IDs")
    return items


def title_index(directory, lock):
    result = {}
    for k in lock:
        if k not in {"sa", "saML"} and not re.fullmatch("leases[0-9]+", k):
            continue
        for f in read(directory, lock, k)["features"]:
            props = f["properties"]
            key = title_id(props)
            if key in result:
                raise ValueError("Ambiguous title: " + key)
            result[key] = f
    return result


def evaluate(directory):
    lock = json.loads(LOCK.read_bytes())
    titles = title_index(directory, lock)
    sites = {
        f["properties"]["site_code"]: shape(f["geometry"])
        for f in read(directory, lock, "sites")["features"]
    }
    layers = {k: layer(directory, lock, k) for k in ("port", "rail", "grid")}
    rows = []
    at = date.fromisoformat(json.loads(CONFIG.read_bytes())["as_of"])
    for project in json.loads(CONFIG.read_bytes())["projects"]:
        states, origin = resolve(project["claim"], titles, sites, at)
        rows.append(
            dict(
                project_id=project["project_id"],
                titles=states,
                nearest={k: nearest(origin, v) for k, v in layers.items()}
                if origin is not None
                else None,
                missing_reason=None if origin is not None else "NO_IN_TERM_GEOMETRY",
            )
        )
        print(project["project"], rows[-1]["nearest"], flush=True)
    return dict(
        use="OBSERVATION_ONLY", features={k: len(v) for k, v in layers.items()}, projects=rows
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    observations = evaluate(args.directory)
    with args.output.open("x") as stream:
        print(json.dumps(observations, indent=2), file=stream)
