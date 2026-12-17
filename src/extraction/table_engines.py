"""Offline table-region challengers. No candidate can replace the original evidence."""

import json
import math
import os
import re
from collections import Counter
from dataclasses import asdict, replace
from hashlib import file_digest, sha256
from html.parser import HTMLParser
from importlib import import_module
from io import BytesIO
from pathlib import Path

from pydantic import TypeAdapter

from ingestion.intake import read_json
from validation.units import UnitNormalizer

from .disclosures import Disclosure, disclosures
from .docling_parser import ASSETS, DET, REC, Asset, verify_assets
from .table_grid import GridEngine
from .table_parser import Box, Cell, Page, Table
from .table_regions import recover
from .table_semantics import interpret

ASSET_PATH = ASSETS.with_name("table_assets.json")


def variant_key(
    *,
    digest: str,
    page: int,
    box: Box,
    engine: str,
    version: str,
    renderer: str,
    scale: int,
    assets: str,
) -> str:
    record = [digest, page, asdict(box), engine, version, renderer, scale, assets]
    return sha256(json.dumps(record, sort_keys=True, allow_nan=False).encode()).hexdigest()


class _Grid(HTMLParser):
    """Rectangular spans only. Do not repair malformed HTML or follow linked resources."""

    def __init__(self) -> None:
        super().__init__()
        self.stack: list[str] = []
        self.started = False
        self.row = -1
        self.col = 0
        self.open_cell: Cell | None = None
        self.cells: list[Cell] = []
        self.taken: set[tuple[int, int]] = set()

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        parent = self.stack[-1] if self.stack else ""
        if tag == "table":
            if self.started:
                raise ValueError("Duplicate table")
            self.started = True
        elif tag == "tr":
            if "table" not in self.stack or parent not in {"table", "tbody", "thead", "tfoot"}:
                raise ValueError("Unexpected row")
            self.row += 1
            self.col = 0
        elif tag in {"td", "th"}:
            if parent != "tr":
                raise ValueError("Unexpected cell")
            spec = dict(attrs)
            if len(spec) != len(attrs):
                raise ValueError("Duplicate attribute")
            rows, cols = (int(spec.get(k, "1") or "0") for k in ("rowspan", "colspan"))
            while (self.row, self.col) in self.taken:
                self.col += 1
            if not (
                1 <= cols <= 128
                and 1 <= rows <= 512
                and self.col + cols <= 256
                and self.row + rows <= 4096
            ):
                raise ValueError("Invalid span")
            for r in range(self.row, self.row + rows):
                for c in range(self.col, self.col + cols):
                    if (r, c) in self.taken:
                        raise ValueError("Overlapping span")
                    self.taken.add((r, c))
            self.open_cell = Cell(
                self.row, self.row + rows, self.col, self.col + cols, "", tag == "th", None
            )
            self.col += cols
        elif tag == "br":
            self.handle_data(" ")
            return
        elif tag not in {
            "html",
            "body",
            "thead",
            "tbody",
            "tfoot",
            "b",
            "i",
            "sub",
            "sup",
            "strong",
            "span",
        }:
            raise ValueError("Unsupported markup")
        self.stack.append(tag)

    def handle_data(self, data: str) -> None:
        if self.open_cell:
            self.open_cell = replace(self.open_cell, text=self.open_cell.text + data)
        elif data.strip():
            raise ValueError("Unbound text")

    def handle_endtag(self, tag: str) -> None:
        if not self.stack or self.stack.pop() != tag:
            raise ValueError("Malformed table")
        if tag in {"td", "th"}:
            if not self.open_cell:
                raise ValueError("Missing cell")
            self.cells.append(self.open_cell)
            self.open_cell = None


def _table(cells: list[Cell], page: int, box: Box, ref: str) -> Table:
    if not cells:
        raise ValueError("Empty table")
    width = max(c.end_col for c in cells)
    # Require a data band with multiple printed numbers. Never infer a category
    # from a row number. Lower bands remain data even when difficult to read.
    data = [c.row for c in cells if re.fullmatch(r"\s*\d[\d,.]*\s*%?\s*", c.text)]
    first = next((n for n, count in Counter(data).items() if count >= 2), None)
    if first is None or first < 1 or any(c.row < first < c.end_row for c in cells):
        raise ValueError("Unresolved header")
    headers = tuple(
        " | ".join(
            c.text.strip()
            for c in cells
            if c.row < first and c.col <= i < c.end_col and c.text.strip()
        )
        for i in range(width)
    )
    return Table(
        page,
        ref,
        box,
        (),
        (),
        tuple(replace(c, header=c.row < first) for c in cells),
        headers,
        ref,
        None,
        page,
    )


def from_html(html: str, page: int, box: Box, ref: str, boxes: list[Box]) -> Table:
    parser = _Grid()
    parser.feed(html)
    parser.close()
    if (
        parser.stack
        or not parser.cells
        or max(c.end_row for c in parser.cells) != parser.row + 1
        or len(parser.taken) != (parser.row + 1) * max(c.end_col for c in parser.cells)
    ):
        raise ValueError("Incomplete table")
    if boxes and len(boxes) != len(parser.cells):
        raise ValueError("Unmatched region inventory")
    cells = [replace(c, box=boxes[i]) if boxes else c for i, c in enumerate(parser.cells)]
    return _table(cells, page, box, ref)


def proposals(
    t: Table,
    pages: list[str],
    digest: str,
    units: UnitNormalizer,
    *,
    engine: GridEngine = "PP_TABLEMAGIC",
) -> list[Disclosure]:
    page = Page(t.page, t.box.right, t.box.bottom, (), (), (t,), None)
    recovered = recover(digest, pages, [], {t.page: page}, {}, {}, grid_engine=engine)
    decisions = interpret(recovered, pages, units, native=[])
    return [
        d
        for d in disclosures(recovered, decisions, units)
        if any(w.engine == engine and w.ref == t.ref for w in d.cells)
    ]


def compare_evidence(original: list[Disclosure], proposed: list[Disclosure]) -> list[Disclosure]:
    """Only compare inside one crop. A shifted header may anchor to a real but wrong number."""
    checked = []
    for d in proposed:
        same = [v for v in original if (v.category, v.ore) == (d.category, d.ore)]
        unique = sum((v.category, v.ore) == (d.category, d.ore) for v in proposed) == 1
        if d.category and d.ore and unique and len(same) == 1:
            prior = same[0]
            if (prior.treo, prior.reported_kt, prior.basis) != (d.treo, d.reported_kt, d.basis):
                checked.append(
                    replace(d, level="D", reasons=(*d.reasons, "ENGINE_READING_CONFLICT"))
                )
                continue
            if prior.level in {"A", "B"}:
                checked.append(d)
                continue
        checked.append(
            replace(
                d,
                level="D" if d.level == "D" else "C",
                reasons=(*d.reasons, "UNCONFIRMED_ENGINE_READING"),
            )
        )
    return checked


def plumber(data: bytes, page: int, box: Box) -> list[Table]:
    """Read native vector rules in the same PDF crop, without a raster OCR pass."""
    tables = []
    with import_module("pdfplumber").open(BytesIO(data)) as pdf:
        region = pdf.pages[page - 1].crop((box.left, box.top, box.right, box.bottom), strict=False)
        for idx, grid in enumerate(region.find_tables()):
            cells = []
            for r, (row, values) in enumerate(zip(grid.rows, grid.extract(), strict=True)):
                for c, (bounds, text) in enumerate(zip(row.cells, values, strict=True)):
                    if bounds is not None:
                        cells.append(Cell(r, r + 1, c, c + 1, text or "", False, Box(*bounds)))
            tables.append(_table(cells, page, box, f"pdfplumber/{idx}"))
    return tables


class TableMagic:
    """PP-TableMagic / TableRecognitionPipelineV2 on an upright, bounded PDF crop."""

    scale = 2

    def __init__(self, root: Path) -> None:
        verify_assets(root, "paddle")
        manifest = TypeAdapter(dict[str, Asset]).validate_python(read_json(ASSET_PATH))
        for name, entry in manifest.items():
            folder = root / name.replace("/", "--")
            if set(entry.files) != {"inference.json", "inference.pdiparams", "inference.yml"}:
                raise ValueError("Incomplete table model")
            for filename, digest in entry.files.items():
                with (folder / filename).open("rb") as stream:
                    if file_digest(stream, "sha256").hexdigest() != digest:
                        raise ValueError("Table model checksum mismatch")
        os.environ["PADDLE_PDX_DISABLE_MODEL_SOURCE_CHECK"] = "True"
        opts = import_module("paddlex.inference").load_pipeline_config("table_recognition_v2")
        for key, item in opts["SubModules"].items():
            if key == "LayoutDetection":
                continue
            name = "PaddlePaddle/" + item["model_name"]
            if name not in manifest:
                raise ValueError("Unverified model")
            item["model_dir"] = str(root.resolve() / name.replace("/", "--"))
        self.model = import_module("paddleocr").TableRecognitionPipelineV2(
            paddlex_config=opts,
            use_layout_detection=False,
            use_doc_orientation_classify=False,
            use_doc_unwarping=False,
            text_detection_model_name=DET,
            text_detection_model_dir=str(root.resolve() / f"PaddlePaddle--{DET}"),
            text_recognition_model_name=REC,
            text_recognition_model_dir=str(root.resolve() / f"PaddlePaddle--{REC}"),
            device="cpu",
            cpu_threads=1,
            enable_mkldnn=True,
        )

    def read(self, data: bytes, page: int, box: Box) -> tuple[str, list[Box]]:
        scale = self.scale
        if page < 1 or min(box.left, box.top) < 0 or box.left >= box.right or box.top >= box.bottom:
            raise ValueError("Invalid crop")
        with import_module("pypdfium2").PdfDocument(data) as pdf:
            sheet = pdf[page - 1]
            if sheet.get_width() * sheet.get_height() * scale**2 > 40_000_000:
                raise ValueError("Page too large")
            raster = sheet.render(scale=scale)
            left, top = int(box.left * scale), int(box.top * scale)
            image = raster.to_numpy()[
                top : math.ceil(box.bottom * scale), left : math.ceil(box.right * scale)
            ].copy()
        (result,) = self.model.predict(image, use_table_orientation_classify=False)
        (found,) = result["table_res_list"]
        boxes = [
            Box(
                (float(x) + left) / scale,
                (float(t) + top) / scale,
                (float(r) + left) / scale,
                (float(b) + top) / scale,
            )
            for x, t, r, b in found["cell_box_list"]
        ]
        return str(found["pred_html"]), boxes
