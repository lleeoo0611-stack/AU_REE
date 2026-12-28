"""Seeded renderings of one synthetic disclosure. No parser or prompt builds the truth."""

from dataclasses import dataclass
from random import Random

from extraction.cell_pointers import Detail
from extraction.table_evidence import Fragment, GridCell, TableInput

CLASSES = ("Measured", "Indicated", "Inferred")
UNITS = {"Tonnes": "Mt", "TREO": "ppm", "NdPr": "ppm"}


@dataclass(frozen=True)
class Variant:
    layout: str = "down"
    depth: int = 1
    units: str = "header"
    domains: int = 2
    merged: bool = False
    totals: bool = False
    notes: bool = False
    distractor: bool = False
    seed: int = 0


@dataclass(frozen=True)
class Case:
    table: TableInput
    truth: tuple[Detail, ...]
    facts: tuple[tuple[str, ...], ...]


def render(v: Variant) -> Case:
    rng = Random(v.seed)
    fields = list(UNITS) if v.distractor else ["Tonnes", "TREO"]
    rng.shuffle(fields)
    classes = list(CLASSES)
    rng.shuffle(classes)
    cells: list[GridCell] = []
    truth = []
    facts = []
    row = 0

    def put(col, text, *, width=1, height=1, h=False, label=False, section=False):
        item = GridCell(
            f"cell-{len(cells)}",
            f"line-{row}",
            row,
            row + height,
            col,
            col + width,
            text,
            h,
            label,
            section,
        )
        cells.append(item)
        return item

    def heading(name):
        return name + (" " + UNITS[name] if v.units == "header" else "")

    def category(name):
        return name + ("¹" if v.notes else "")

    def value(col, name, k):
        raw = str({"Tonnes": 10, "TREO": 1200, "NdPr": 235}[name] + k)
        suffix = " " + UNITS[name] if v.units == "suffix" else ""
        return put(col, raw + suffix + ("*" if v.notes else ""))

    def save(domain, cl, by_field):
        truth.append(Detail(cl, domain, by_field["Tonnes"], by_field["TREO"]))

    zones = [f"Zone {j + 1}" for j in range(v.domains)]
    for j, z in enumerate(zones):
        for i, cl in enumerate(CLASSES):
            k = j * len(CLASSES) + i
            facts.append((z, cl, str(10 + k), "Mt", str(1200 + k), "ppm"))
    if v.totals:
        zones.append("Total Mineral Resources")
    wide = v.layout == "across"
    transposed = v.layout == "transpose"
    if transposed:
        offset = 1 + int(v.units == "band")
        width = offset + len(classes)
    else:
        offset = int(wide or v.merged) + int(not wide)
        width = offset + len(fields) * (len(classes) if wide else 1)
    for level in range(1, v.depth):
        put(0, f"Scenario {level}", width=width, h=True)
        row += 1
    if transposed:
        put(0, "Metric", h=True, width=offset)
        refs = {cl: put(i, category(cl), h=True) for i, cl in enumerate(classes, offset)}
        row += 1
    else:
        if wide:
            refs = {
                cl: put(offset + i * len(fields), category(cl), h=True, width=len(fields))
                for i, cl in enumerate(classes)
            }
            row += 1
        if wide or v.merged:
            put(0, "Domain", h=True)
        if not wide:
            put(offset - 1, "Classification", h=True)
        columns = [(cl, name) for cl in (classes if wide else [""]) for name in fields]
        for col, (_, name) in enumerate(columns, offset):
            put(col, heading(name), h=True)
        row += 1
        if v.units == "band":
            for col, (_, name) in enumerate(columns, offset):
                put(col, UNITS[name], h=True)
            row += 1
    for j, z in enumerate(zones):
        real = j < v.domains
        if wide:
            domain = put(0, z, label=True)
            for i, cl in enumerate(classes):
                k = j * len(classes) + CLASSES.index(cl)
                by_field = {
                    name: value(offset + i * len(fields) + col, name, k)
                    for col, name in enumerate(fields)
                }
                if real:
                    save(domain, refs[cl], by_field)
            row += 1
        elif transposed:
            domain = put(0, z, section=True, width=width)
            row += 1
            by_class = {cl: {} for cl in classes}
            for name in fields:
                put(0, heading(name), label=True)
                if offset > 1:
                    put(1, UNITS[name], label=True)
                for col, cl in enumerate(classes, offset):
                    by_class[cl][name] = value(col, name, j * len(classes) + CLASSES.index(cl))
                row += 1
            if real:
                for cl in classes:
                    save(domain, refs[cl], by_class[cl])
        else:
            if v.merged:
                domain = put(0, z, label=True, height=len(classes))
            else:
                domain = put(0, z, section=True, width=width)
                row += 1
            for cl in classes:
                label = put(offset - 1, category(cl), label=True)
                k = j * len(classes) + CLASSES.index(cl)
                by_field = {name: value(col, name, k) for col, name in enumerate(fields, offset)}
                if real:
                    save(domain, label, by_field)
                row += 1
        if v.totals and real:
            put(0, "Subtotal", label=True)
            for col in range(1, width):
                put(col, "999")
            row += 1
    fragment = Fragment("table", 1, "grid", "table", width, (), tuple(cells))
    return Case(TableInput("f" * 64, (fragment,), "synthetic"), tuple(truth), tuple(facts))


def representatives():
    return {
        "vertical": Variant(domains=1),
        "transposed": Variant(layout="transpose", domains=1, units="band", distractor=True, seed=1),
        "grouped": Variant(
            layout="across", domains=2, depth=2, notes=True, distractor=True, seed=2
        ),
        "long": Variant(domains=6, merged=True, totals=True, seed=3),
    }
