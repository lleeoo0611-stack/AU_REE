"""Replay the research snapshot only. No rights, ownership or publication decisions."""

import argparse
import json
from datetime import date
from pathlib import Path

from shapely.geometry import shape

from gis.research import nearest, resolve
from gis.research_layers import layer, read, title_index

ROOT = Path(__file__).resolve().parents[2]
CONFIG = ROOT / "config/pilot_evidence.json"
LOCK = ROOT / "tests/evaluation/pilot_layers.json"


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
