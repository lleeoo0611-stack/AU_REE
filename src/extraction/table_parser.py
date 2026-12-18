"""Page-local Docling evidence. Spans are zero-based, end-exclusive, boxes top-left PDF points."""

import re
from dataclasses import dataclass, replace
from typing import Any
from unicodedata import normalize

from domain.headers import PERIOD_PARENT
from validation.checks import treo_columns


@dataclass(frozen=True)
class Box:
    left: float
    top: float
    right: float
    bottom: float

    def __post_init__(self) -> None:
        if not (self.left <= self.right and self.top <= self.bottom):
            raise ValueError("Inverted box")


@dataclass(frozen=True)
class Block:
    ref: str
    label: str
    text: str
    box: Box


@dataclass(frozen=True)
class Cell:
    row: int
    end_row: int
    col: int
    end_col: int
    text: str
    header: bool
    box: Box | None
    row_header: bool = False
    row_section: bool = False


@dataclass(frozen=True)
class Table:
    page: int
    ref: str
    box: Box
    captions: tuple[str, ...]
    notes: tuple[str, ...]
    cells: tuple[Cell, ...]
    headers: tuple[str, ...]
    header_source: str
    section: int | None
    header_page: int | None = None

    def grades(self) -> dict[str, tuple[Cell, ...]]:
        """Resolve each fragment independently. Never allocate merged body cells by guess."""
        mapping = treo_columns(self.headers)
        # A second oxide panel can be merged into this grid without header flags.
        # Bound the mapping at the first new set of chemical headings.
        oxide_rows: dict[int, int] = {}
        for cell in self.cells:
            compact = re.sub(r"\s+", "", normalize("NFKC", cell.text))
            if not cell.header and re.fullmatch(r"[A-Za-z]{1,2}\d*O\d+", compact):
                oxide_rows[cell.row] = oxide_rows.get(cell.row, 0) + 1
        stop = min((r for r, count in oxide_rows.items() if count >= 2), default=None)
        return {
            key: tuple(
                sorted(
                    (
                        c
                        for c in self.cells
                        if (stop is None or c.row < stop)
                        and not c.header
                        and c.end_col == c.col + 1
                        and self.headers[c.col] == label
                    ),
                    key=lambda c: c.row,
                )
            )
            for key, label in mapping.items()
        }


@dataclass(frozen=True)
class Page:
    number: int
    width: float
    height: float
    blocks: tuple[Block, ...]
    pictures: tuple[Box, ...]
    tables: tuple[Table, ...]
    section: int | None
    body_order: tuple[str, ...] = ()
    furniture: tuple[str, ...] = ()

    @property
    def text(self) -> str:
        return "\n".join(
            [*(b.text for b in self.blocks), *(c.text for t in self.tables for c in t.cells)]
        )


def _box(raw: dict[str, Any], height: float) -> Box:
    top, bottom = raw["t"], raw["b"]
    if raw["coord_origin"] == "BOTTOMLEFT":
        top, bottom = height - top, height - bottom
    elif raw["coord_origin"] != "TOPLEFT":
        raise ValueError("Unknown coordinates")
    return Box(raw["l"], top, raw["r"], bottom)


def _parent_headers(cells: list[Cell]) -> list[Cell]:
    """Reattach unflagged period bands only if each span owns distinct labelled children."""
    parents = [
        c
        for c in cells
        if c.row == 0
        and c.end_row == 1
        and c.end_col - c.col >= 2
        and PERIOD_PARENT.fullmatch(c.text.strip())
    ]
    if len({p.text.strip().casefold() for p in parents}) < 2:
        return cells
    for parent in parents:
        if any(
            c != parent and not c.row and c.col < parent.end_col and c.end_col > parent.col
            for c in cells
        ):
            return cells
        for col in range(parent.col, parent.end_col):
            children = [c for c in cells if c.header and c.row == 1 and c.col <= col < c.end_col]
            if (
                len(children) != 1
                or children[0].col < parent.col
                or children[0].end_col > parent.end_col
            ):
                return cells
    return [replace(c, header=True) if c in parents else c for c in cells]


def _table(
    t: dict[str, Any], number: int, height: float, texts: dict[str, str], section: int | None
) -> Table:
    data = t["data"]
    cols = data["num_cols"]
    cells = []
    for item in data["table_cells"]:
        c = Cell(
            item["start_row_offset_idx"],
            item["end_row_offset_idx"],
            item["start_col_offset_idx"],
            item["end_col_offset_idx"],
            item["text"],
            item["column_header"],
            _box(item["bbox"], height) if item.get("bbox") else None,
            item.get("row_header", False),
            item.get("row_section", False),
        )
        if not (0 <= c.row < c.end_row <= data["num_rows"] and 0 <= c.col < c.end_col <= cols):
            raise ValueError("Bad cell span")
        cells.append(c)
    cells = _parent_headers(cells)
    paths = [[] for _ in range(cols)]  # type: list[list[str]]
    for c in sorted(cells, key=lambda cell: cell.row):
        if c.header and c.text.strip():
            for col in range(c.col, c.end_col):
                paths[col].append(c.text.strip())

    def links(field: str) -> tuple[str, ...]:
        try:
            return tuple(texts[v["$ref"]] for v in t.get(field, []))
        except KeyError as exc:
            raise ValueError("Missing table text reference") from exc

    return Table(
        number,
        t["self_ref"],
        _box(t["prov"][0]["bbox"], height),
        links("captions"),
        links("footnotes"),
        tuple(cells),
        tuple(" | ".join(path) for path in paths),
        t["self_ref"],
        section,
        number,
    )


_SECTION = re.compile(
    r"\bsection\s*([1-4])\b[\s.:–-]*(?:sampling|reporting of exploration|estimation|reporting of ore)",
    re.I,
)


def _order(doc: dict[str, Any], layer: str) -> dict[str, int]:
    """Follow nested Docling reading-order links without recursively trusting a graph."""
    nodes = {
        v["self_ref"]: v
        for kind in ("groups", "texts", "tables", "pictures")
        for v in doc.get(kind, [])
    }
    stack = list(reversed(doc.get(layer, {}).get("children", [])))
    order: dict[str, int] = {}
    while stack:
        ref = stack.pop()["$ref"]
        if ref not in order and ref in nodes:
            order[ref] = len(order)
            stack.extend(reversed(nodes[ref].get("children", [])))
    return order


def parse_layout(doc: dict[str, Any]) -> tuple[Page, ...]:
    """Parse one contiguous document or page range. Keep source refs into the private export."""
    sizes = {int(k): v["size"] for k, v in doc["pages"].items() if int(k) == v["page_no"]}
    if (
        not sizes
        or len(sizes) != len(doc["pages"])
        or min(sizes) < 1
        or max(sizes) - min(sizes) + 1 != len(sizes)
    ):
        raise ValueError("Invalid page range")
    body = _order(doc, "body")
    furniture = _order(doc, "furniture")
    refs: dict[int, set[str]] = {n: set() for n in sizes}
    blocks: dict[int, list[Block]] = {n: [] for n in sizes}
    pictures: dict[int, list[Box]] = {n: [] for n in sizes}
    tables: dict[int, list[dict[str, Any]]] = {n: [] for n in sizes}
    texts = {v["self_ref"]: v["text"] for v in doc["texts"]}
    for kind in ("texts", "pictures", "tables"):
        for item in doc[kind]:
            if kind == "tables" and len(item["prov"]) != 1:
                raise ValueError("Ambiguous page for table cells")
            for p in item["prov"]:
                n = p["page_no"]
                if n not in sizes:
                    raise ValueError("Orphan page")
                if item.get("self_ref"):
                    refs[n].add(item["self_ref"])
                box = _box(p["bbox"], sizes[n]["height"])
                if kind == "texts":
                    text = item["text"]
                    if len(item["prov"]) > 1:
                        start, end = p["charspan"]
                        text = text[start:end]
                    blocks[n].append(Block(item["self_ref"], item["label"], text, box))
                elif kind == "pictures":
                    pictures[n].append(box)
                else:
                    tables[n].append(item)
    pages = []
    section = None
    for n in sorted(sizes):
        h = sizes[n]["height"]
        ordered = sorted(blocks[n], key=lambda b: b.box.top)
        markers = [(b.box.top, int(m[1])) for b in ordered if (m := _SECTION.search(b.text))]
        fragments = []
        for t in sorted(tables[n], key=lambda t: _box(t["prov"][0]["bbox"], h).top):
            y = _box(t["prov"][0]["bbox"], h).top
            active = next((s for top, s in reversed(markers) if top <= y), section)
            fragments.append(_table(t, n, h, texts, active))
        if markers:
            section = markers[-1][1]
        elif not fragments and not re.search(
            r"jorc|criteria|commentary", " ".join(b.text for b in ordered), re.I
        ):
            section = None
        pages.append(
            Page(
                n,
                sizes[n]["width"],
                h,
                tuple(ordered),
                tuple(pictures[n]),
                tuple(fragments),
                section,
                tuple(sorted(refs[n] & body.keys(), key=body.__getitem__)),
                tuple(sorted(refs[n] & furniture.keys(), key=furniture.__getitem__)),
            )
        )
    return tuple(pages)


def _signature(labels: tuple[str, ...]) -> list[str]:
    return sorted(re.sub(r"\s+", "", normalize("NFKC", h).casefold()) for h in labels)


def _aligned_jorc(previous: Table, current: Table) -> bool:
    """Headerless Table 1: require the same section and observed anchors in every column."""
    if previous.section is None or _signature(previous.headers) != [
        "commentary",
        "criteria",
        "jorccodeexplanation",
    ]:
        return False
    tolerance = (previous.box.right - previous.box.left) * 0.03
    for col in range(len(previous.headers)):
        anchors = []
        for table in (previous, current):
            xs = [
                c.box.left for c in table.cells if c.box and c.col == col and c.end_col == col + 1
            ]
            if not xs:
                return False
            anchors.append(min(xs))
        if max(anchors) - min(anchors) > tolerance:
            return False
    return True


def _continuation(previous: Table, current: Table, height: float) -> Table | None:
    if current.page != previous.page + 1 or previous.section != current.section:
        return None
    if not all(previous.headers) or len(current.headers) != len(previous.headers):
        return None
    old, new = (" ".join(t.captions).casefold() for t in (previous, current))
    continued = bool(re.search(r"\b(?:continued|cont[’']?d)\b", new))
    ids = [re.search(r"\btable\s+(\w+)", caption) for caption in (old, new)]
    if ids[1] and (not ids[0] or ids[0][1] != ids[1][1]):
        return None
    if continued:

        def subject(title: str) -> str:
            return re.sub(r"\b(?:table\s+\w+|continued|cont[’']?d)\b|[\s().:-]", "", title)

        if subject(new) and subject(new) != subject(old):
            return None
    if new and not continued and old != new:
        return None
    if not continued and (previous.box.bottom < height * 0.7 or len(set(previous.headers)) < 2):
        return None
    if not any(current.headers) and (continued or _aligned_jorc(previous, current)):
        return replace(
            current,
            headers=previous.headers,
            header_source=previous.header_source,
            header_page=previous.header_page or previous.page,
        )
    if _signature(previous.headers) == _signature(current.headers):
        return current
    return None


def rebuild(pages: tuple[Page, ...]) -> list[list[Table]]:
    """Link boundary fragments only. A group retains local rows, coordinates and notes."""
    groups: list[list[Table]] = []
    previous: Page | None = None
    for page in pages:
        for i, table in enumerate(page.tables):
            if i == 0 and previous and previous.tables and table.box.top <= page.height * 0.30:
                linked = _continuation(groups[-1][-1], table, previous.height)
                if linked:
                    groups[-1].append(linked)
                    continue
            groups.append([table])
        previous = page
    return groups
