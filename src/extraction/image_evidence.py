"""Independently reread original PDF pixels. Literal agreement is research evidence only."""

import csv
import subprocess
from dataclasses import dataclass, field
from hashlib import sha256
from io import StringIO

from .ocr_router import Word
from .table_grid import Token
from .table_parser import Box
from .table_regions import Recovery

_DPI = 300
_MIN_CONFIDENCE = 0.90


@dataclass(frozen=True)
class Raster:
    image_sha256: str
    tsv_sha256: str
    engine: str
    words: tuple[Word, ...]


@dataclass(frozen=True)
class Match:
    primary: Word
    secondary: Word | None
    status: str


@dataclass(frozen=True)
class ImageCheck:
    pdf_sha256: str
    page: int
    candidate_index: int
    witness_index: int
    engine: str
    image_sha256: str
    tsv_sha256: str
    ore: Match
    treo: Match
    status: str
    dpi: int = field(default=_DPI, init=False)
    publishable: bool = field(default=False, init=False)


def _run(args: list[str], data: bytes = b"") -> bytes:
    return subprocess.run(args, input=data, capture_output=True, check=True, timeout=90).stdout


def read_page(data: bytes, page: int) -> Raster:
    """Poppler renders the visible crop. Tesseract receives no text or numeric hints."""
    if page < 1:
        raise ValueError("Invalid page")
    n = str(page)
    image = _run(
        ["pdftoppm", "-cropbox", "-gray", "-singlefile", "-r", str(_DPI), "-f", n, "-l", n, "-"],
        data,
    )
    if not image.startswith(b"P5"):
        raise ValueError("Missing grayscale page")
    version = _run(["tesseract", "--version"]).decode().splitlines()[0]
    tsv = _run(["tesseract", "stdin", "stdout", "-l", "eng", "--psm", "6", "tsv"], image)
    words = []
    for row in csv.DictReader(StringIO(tsv.decode()), delimiter="\t", quoting=csv.QUOTE_NONE):
        if row["level"] != "5":
            continue
        x, y, w, h = (int(row[k]) * 72 / _DPI for k in ("left", "top", "width", "height"))
        if min(x, y) < 0 or min(w, h) <= 0:
            raise ValueError("Invalid raster coordinates")
        words.append(Word(row["text"], float(row["conf"]) / 100, Box(x, y, x + w, y + h)))
    return Raster(sha256(image).hexdigest(), sha256(tsv).hexdigest(), version, tuple(words))


def _overlap(a: Box, b: Box) -> bool:
    # Word detectors pad the box, Tesseract reports tight glyph bounds.
    # Require reciprocal centre containment and substantial smaller-box overlap.
    w = min(a.right, b.right) - max(a.left, b.left)
    h = min(a.bottom, b.bottom) - max(a.top, b.top)
    return (
        w > 0
        and h > 0
        and all(
            r.left <= (q.left + q.right) / 2 <= r.right
            and r.top <= (q.top + q.bottom) / 2 <= r.bottom
            for r, q in ((a, b), (b, a))
        )
        and w * h >= 0.80 * min((r.right - r.left) * (r.bottom - r.top) for r in (a, b))
    )


def _bound(words: tuple[Word, ...], t: Token) -> Word:
    if t.col is None or not 0 <= t.col < len(words):
        raise ValueError("Missing OCR word")
    word = words[t.col]
    if word.box != t.box or word.text[t.start : t.end] != t.raw:
        raise ValueError("Unbound OCR word")
    return word


def _compare(word: Word, raster: Raster, primary: tuple[Word, ...]) -> Match:
    matches = [w for w in raster.words if _overlap(word.box, w.box)]
    if len(matches) != 1:
        return Match(word, None, "AMBIGUOUS" if matches else "MISSING")
    other = matches[0]
    if sum(_overlap(w.box, other.box) for w in primary) != 1:
        return Match(word, None, "AMBIGUOUS")
    if other.text.strip() != word.text.strip():
        return Match(word, other, "DISAGREE")
    if min(word.confidence, other.confidence) < _MIN_CONFIDENCE:
        return Match(word, other, "LOW_CONFIDENCE")
    return Match(word, other, "MATCH")


def check_images(
    data: bytes, recovery: Recovery, ocr: dict[int, tuple[Word, ...]]
) -> list[ImageCheck]:
    """Cross-check separate ore and grade cells once per page, never invent a text line."""
    if sha256(data).hexdigest() != recovery.sha256:
        raise ValueError("Incorrect PDF digest")
    rasters: dict[int, Raster] = {}
    checks = []
    for i, c in enumerate(recovery.candidates):
        for j, v in enumerate(c.evidence):
            if v.engine != "OCR":
                continue
            if v.page != c.page:
                raise ValueError("Unbound OCR page")
            words = ocr.get(c.page, ())
            a, b = _bound(words, v.ore), _bound(words, v.grade)
            if c.page not in rasters:
                rasters[c.page] = read_page(data, c.page)
            r = rasters[c.page]
            ore, treo = _compare(a, r, words), _compare(b, r, words)
            status = "IMAGE_UNRESOLVED"
            if c.conflict:
                status = "WITNESS_CONFLICT"
            elif v.ore.col == v.grade.col:
                status = "COMPOUND_CELL"
            elif ore.status == treo.status == "MATCH":
                status = "LITERALS_MATCH"
            checks.append(
                ImageCheck(
                    recovery.sha256,
                    c.page,
                    i,
                    j,
                    r.engine,
                    r.image_sha256,
                    r.tsv_sha256,
                    ore,
                    treo,
                    status,
                )
            )
    return checks
