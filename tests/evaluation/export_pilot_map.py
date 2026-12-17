"""Offline, disposable research map from the pinned official layers (requires GDAL)."""

import argparse
import json
import subprocess
from pathlib import Path
from tempfile import TemporaryDirectory

from evaluation.vertify_pilot_gis import CONFIG, LOCK, evaluate
from gis.research_layers import layer, title_index


def export(directory: Path, destination: Path):
    if destination.exists():
        raise FileExistsError(destination)
    config = json.loads(CONFIG.read_bytes())
    lock = json.loads(LOCK.read_bytes())
    report = evaluate(directory)
    expected = json.loads(LOCK.with_name("pilot_observations.json").read_bytes())
    if report != expected:
        raise ValueError("Spatial observations differ from reference")
    titles = title_index(directory, lock)
    rows = []
    needed = {kind: set() for kind in report["features"]}
    for case, result in zip(config["projects"], report["projects"], strict=True):
        props = dict(
            project=case["project"],
            project_id=case["project_id"],
            basis=case["claim"]["basis"],
            use=report["use"],
            as_of=config["as_of"],
            exclusion=case["exclusion"],
            pdf_sha256=case["document_sha256"],
            page=case["page"],
        )
        for kind, feature in (result["nearest"] or {}).items():
            needed[kind].add(feature["objectid"])
            props["project_" + kind + "_km"] = float(feature["km"])
            props["project_" + kind + "_id"] = feature["objectid"]
        for key, state in result["titles"].items():
            if key in titles:
                source = "WA DMPE (DMIRS-003)" if case["jurisdiction"] == "WA" else "SA DEM (SARIG)"
                rows.append(
                    (
                        titles[key]["geometry"],
                        dict(
                            props,
                            title_id=key,
                            term=state,
                            in_distance_set=state == "IN_TERM",
                            attribution=source + " CC BY 4.0",
                        ),
                    )
                )
    with TemporaryDirectory(dir=destination.parent) as tmp:
        out = Path(tmp) / "pilot.gpkg"

        def save(name, features):
            collection = dict(
                type="FeatureCollection",
                features=[dict(type="Feature", properties=p, geometry=g) for g, p in features],
            )
            subprocess.run(
                [
                    "ogr2ogr",
                    "-f",
                    "GPKG",
                    "-update" if out.exists() else "-overwrite",
                    "-a_srs",
                    "EPSG:7844",
                    "-nlt",
                    "MULTIPOLYGON" if name == "research_titles" else "PROMOTE_TO_MULTI",
                    "-nln",
                    name,
                    str(out),
                    "/vsistdin/",
                ],
                input=json.dumps(collection).encode(),
                check=True,
            )

        save("research_titles", rows)
        for kind, keys in needed.items():
            facilities = layer(directory, lock, kind)
            save(
                kind,
                [
                    (
                        facilities[k].__geo_interface__,
                        dict(source_id=k, attribution="Geoscience Australia CC BY 4.0"),
                    )
                    for k in sorted(keys)
                ],
            )
        destination.hardlink_to(out)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    parser.add_argument("destination", type=Path)
    args = parser.parse_args()
    export(args.directory, args.destination)
