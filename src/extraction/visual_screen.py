"""Bounded page thumbnails for mixed PDFs. Keep only the one-based page numbers."""

from __future__ import annotations

import math
import re
from importlib import import_module
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    import numpy as np
    from numpy.typing import NDArray

_CAPTION = re.compile(
    r"\btable\s+(?:\d+[a-z]?|[a-z])\b.{0,100}\b(?:mineral resources?|MRE|TREO|resource estimates?)\b",
    re.I,
)


def tabular(image: NDArray[np.uint8]) -> bool:
    """Require spaced rules on both axes or multiple aligned runs of small glyphs."""
    import numpy as np

    if image.ndim != 2 or min(image.shape) < 32:
        return False
    ink = image < 158
    if not 0.003 < ink.mean() < 0.38:
        return False

    def runs(mask: NDArray[np.bool_]) -> list[int]:
        return [int(x) for x in np.flatnonzero(mask & ~np.r_[False, mask[:-1]])]

    if len(runs(ink.mean(axis=1) > 0.6)) >= 3 and len(runs(ink.mean(axis=0) > 0.6)) >= 3:
        return True
    lines = ink.mean(axis=1) > 0.015
    starts = runs(lines)
    ends = np.flatnonzero(lines & ~np.r_[lines[1:], False]) + 1
    # A caption, a chart axis or a paragraph without gutters is insufficient.
    cells = []
    for top, bottom in zip(starts, ends, strict=True):
        if not 2 <= bottom - top <= image.shape[0] / 5:
            continue
        columns = ink[top:bottom].any(axis=0)
        occupied = np.flatnonzero(columns)
        gaps = np.diff(occupied) > max(4, image.shape[1] * 0.045)
        if gaps.sum() >= 2:
            cells.append(columns)
    if len(cells) < 3:
        return False
    common = np.flatnonzero(np.mean(cells, axis=0) >= 0.66)
    return bool((np.diff(common) > image.shape[1] * 0.045).sum() >= 2)


def visual_pages(data: bytes, pages: list[str]) -> set[int]:
    """Use the existing Docling PDF backend. Render only pages with a substantial raster."""
    if b"%PDF-" not in data[:1024]:
        return set()
    pdfium = import_module("pypdfium2")
    hits: set[int] = set()
    with pdfium.PdfDocument(data) as pdf:
        if len(pdf) != len(pages):
            raise ValueError("Unexpected visual page count")
        for n, text in enumerate(pages, 1):
            page = pdf[n - 1]
            try:
                width, height = page.get_size()
                if not math.isfinite(width * height) or min(width, height) <= 0:
                    continue
                boxes = []
                for obj in page.get_objects(filter=[pdfium.raw.FPDF_PAGEOBJ_IMAGE]):
                    x, y, right, top = obj.get_bounds()
                    x, y, right, top = max(0, x), max(0, y), min(width, right), min(height, top)
                    if (
                        right - x >= width * 0.32
                        and top - y >= height * 0.09
                        and (right - x) * (top - y) >= width * height * 0.06
                        and top > height * 0.15
                        and y < height * 0.82
                    ):
                        boxes.append((x, y, right, top))
                if not boxes:
                    continue
                scale = min(1.5, 960 / max(width, height))
                bitmap = page.render(scale=scale, grayscale=True)
                try:
                    gray = bitmap.to_numpy().reshape(bitmap.height, bitmap.width)
                    for x, y, right, top in boxes:
                        area = gray[
                            int((height - top) * scale) : math.ceil((height - y) * scale),
                            int(x * scale) : math.ceil(right * scale),
                        ]
                        if tabular(area) or (
                            _CAPTION.search(text)
                            and area.size
                            and 0.005 < (area < 158).mean() < 0.21
                        ):
                            hits.add(n)
                            break
                finally:
                    bitmap.close()
            finally:
                page.close()
    return hits
