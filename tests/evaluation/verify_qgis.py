"""Independent QGIS/OGR readback using a system Python with PyQGIS installed."""

import argparse
import sqlite3
from contextlib import closing
from pathlib import Path

from qgis.core import Qgis, QgsApplication, QgsVectorLayer


def check(path: Path) -> None:
    with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)) as db:
        for name in ("projects", "deposits", "tenements", "infrastructure"):
            layer = QgsVectorLayer(f"{path.resolve()}|layername={name}", name, "ogr")
            if not layer.isValid() or layer.crs().authid() != "EPSG:7844":
                raise ValueError(f"Invalid layer or CRS: {name}")
            expected = db.execute(f'SELECT count(*),count(geometry) FROM "{name}"').fetchone()
            count = located = 0
            for item in layer.getFeatures():
                count += 1
                if item.hasGeometry():
                    if item.geometry().isEmpty() or not item.geometry().isGeosValid():
                        raise ValueError(f"Invalid geometry: {name} {item.id()}")
                    located += 1
            if (count, located) != expected:
                raise ValueError(f"QGIS count mismatch: {name}")
            print(Qgis.QGIS_VERSION, name, count, located, layer.crs().authid())
            del layer


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("path", type=Path)
    args = parser.parse_args()
    QgsApplication.setPrefixPath("/usr", True)
    app = QgsApplication([], False)
    app.initQgis()
    try:
        check(args.path)
    finally:
        app.exitQgis()
