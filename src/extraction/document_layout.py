"""Page-level, source-bound evidence for the optional hybrid research reader."""

import json
import re
from collections.abc import Callable
from dataclasses import asdict, dataclass, field, replace
from hashlib import sha256
from importlib.metadata import PackageNotFoundError, version
from pathlib import Path
from typing import Any, Literal

from pydantic import TypeAdapter

from contracts.snapshot import config
from ingestion.intake import read_json
from validation.units import UnitNormalizer

from .docling_parser import ASSETS, DoclingParser, IncompleteLayout, PaddleReader, include_images
from .layout_quality import focused_ocr, ocr_triggers, priority_pages, route
from .ocr_router import Word
from .pipeline import bind, save
from .resource_tables import TableRow
from .table_evidence import TableInput, document_input
from .table_parser import Box, Page
from .table_regions import Recovery, recover
from .table_semantics import interpret
from .visual_screen import visual_pages


def _hash(payload: object) -> str:
    return sha256(
        json.dumps(payload, sort_keys=True, allow_nan=False, separators=(",", ":")).encode()
    ).hexdigest()


@dataclass(frozen=True)
class ConvertedPage:
    page: Page | None
    checksum: str
    grade: str | None


class LayoutCache:
    """Write once, verify again on replay. A missing input is never a negative page."""

    def __init__(self, root: Path):
        self.root = root
        self.assets = sha256(ASSETS.read_bytes()).hexdigest()

    def _path(self, digest: str, n: int, kind: str) -> Path:
        if not re.fullmatch("[0-9a-f]{64}", digest) or n < 1:
            raise ValueError("Invalid source")
        path = self.root / digest / f"{n}.{kind}.json"
        if not path.resolve().is_relative_to(self.root.resolve()):
            raise ValueError("Cache path escapes root")
        return path

    def _stage(
        self, digest: str, n: int, kind: str, parent: str, payload: object = None
    ) -> tuple[Any, str]:
        path = self._path(digest, n, kind)
        identity = dict(source=digest, number=n, assets=self.assets, kind=kind, parent=parent)
        if payload is not None:
            path.parent.mkdir(parents=True, exist_ok=True)
            record = dict(identity=identity, payload=payload)
            save(path, dict(**record, checksum=_hash(record)))
        result = read_json(path)
        if not isinstance(result, dict) or result.get("identity") != identity:
            raise ValueError("Unexpected layout cache identity")
        checksum = result.pop("checksum", None)
        if not isinstance(checksum, str) or checksum != _hash(result):
            raise ValueError("Corrupt layout cache")
        return result["payload"], checksum

    def save_page(
        self, digest: str, n: int, export: dict[str, Any], images: tuple[Box, ...]
    ) -> None:
        bind(export, digest, 1, first=n)
        self._stage(
            digest, n, "layout", digest, dict(export=export, images=[asdict(b) for b in images])
        )

    def failed_page(self, digest: str, n: int) -> None:
        self._stage(digest, n, "layout", digest, {"failure": "LAYOUT_FAILED"})

    def page(self, digest: str, n: int, *, profile: str | None = None) -> ConvertedPage:
        payload, key = self._stage(digest, n, "layout", digest)
        if payload == {"failure": "LAYOUT_FAILED"}:
            return ConvertedPage(None, key, None)
        if profile is not None and payload.get("parser_profile") != profile:
            raise ValueError("Unverified parser profile")
        export = payload["export"]
        (page,) = bind(export, digest, 1, first=n)
        extra = TypeAdapter(tuple[Box, ...]).validate_json(
            json.dumps(payload["images"]), strict=True
        )
        return ConvertedPage(
            replace(page, pictures=page.pictures + extra), key, export.get("au_ree_grade")
        )

    def save_words(self, digest: str, n: int, layout: str, words: tuple[Word, ...]) -> None:
        self._stage(digest, n, "words", layout, [asdict(w) for w in words])

    def words(self, digest: str, n: int, layout: str) -> tuple[Word, ...]:
        payload, _ = self._stage(digest, n, "words", layout)
        return TypeAdapter(tuple[Word, ...]).validate_json(json.dumps(payload), strict=True)


@dataclass(frozen=True)
class PageTrace:
    reasons: tuple[str, ...]
    grade: str | None
    checksum: str
    ocr_reasons: tuple[str, ...]
    word_count: int
    word_hash: str | None
    body_order: tuple[str, ...]
    furniture: tuple[str, ...]
    suppressed_ocr: tuple[str, ...] = ()


@dataclass(frozen=True)
class LayoutResult:
    pages: dict[int, PageTrace]
    recovery: Recovery


def _rechecks(
    initial: Recovery, pages: list[str], native: list[TableRow], signals: dict[int, tuple[str, ...]]
) -> dict[int, set[str]]:
    """Route structural and semantic gaps once, before any OCR evidence exists."""
    checks: dict[int, set[str]] = {}
    for issue in initial.issues:
        if issue.code in {"VALUE_CONFLICT", "UNIT_CONFLICT"} or (
            issue.code
            in {
                "UNRESOLVED_TABLE",
                "UNRESOLVED_GRID_ROW",
                "MISSING_HEADER_CONTEXT",
                "AMBIGUOUS_LINE",
            }
            and {"RESOURCE", "GRADE_TONNAGE"} & set(signals.get(issue.page, ()))
        ):
            checks.setdefault(issue.page, set()).add(issue.code)
    for decision in interpret(initial, pages, UnitNormalizer(config().domain), native=native):
        if decision.status != "UNRESOLVED":
            continue
        candidate = initial.candidates[decision.candidate_index]
        if not any(w.engine == "DOCLING" for w in candidate.evidence):
            continue
        for reason in decision.reasons:
            if reason.startswith(("UNIT_MISSING_", "UNIT_CONFLICT_", "UNRESOLVED_")) or reason in {
                "UNANCHORED",
                "CLASS_CONFLICT",
                "CONTEXT_CONFLICT",
            }:
                checks.setdefault(decision.page, set()).add(reason)
    return checks


class LayoutReader:
    """A single pair of lazy local engines per batch. No asset download or remote client."""

    def __init__(self, cache: Path, assets: Path | None = None):
        self.cache = LayoutCache(cache)
        self.assets = assets
        self.parser: DoclingParser | None = None
        self.reader: PaddleReader | None = None

    def _page(self, data: bytes, digest: str, n: int) -> ConvertedPage:
        try:
            return self.cache.page(digest, n)
        except FileNotFoundError:
            if self.assets is None:
                raise
        if self.parser is None:
            self.parser = DoclingParser(self.assets)
        try:
            export = self.parser.convert(data, (n, n))
        except IncompleteLayout:
            self.cache.failed_page(digest, n)
            return self.cache.page(digest, n)
        (page,) = bind(export, digest, 1, first=n)
        (with_images,) = include_images(data, (page,))
        self.cache.save_page(digest, n, export, with_images.pictures[len(page.pictures) :])
        return self.cache.page(digest, n)

    def _words(self, data: bytes, digest: str, n: int, checksum: str) -> tuple[Word, ...]:
        try:
            return self.cache.words(digest, n, checksum)
        except FileNotFoundError:
            if self.assets is None:
                raise
        if self.reader is None:
            self.reader = PaddleReader(self.assets)
        self.cache.save_words(digest, n, checksum, tuple(self.reader.read(data, n)))
        return self.cache.words(digest, n, checksum)

    def candidate_words(self, result: LayoutResult) -> dict[int, tuple[Word, ...]]:
        """Reopen only OCR pages used by candidates and bind to the same decision trace."""
        needed = {
            w.page for c in result.recovery.candidates for w in c.evidence if w.engine == "OCR"
        }
        words = {}
        for n in sorted(needed):
            trace = result.pages[n]
            page = self.cache.words(result.recovery.sha256, n, trace.checksum)
            if _hash([asdict(w) for w in page]) != trace.word_hash:
                raise ValueError("OCR evidence changed after recovery")
            words[n] = page
        return words

    def analyze(
        self,
        data: bytes,
        digest: str,
        pages: list[str],
        native: list[TableRow],
        *,
        stage: Literal["layout", "ocr", "all"] = "all",
    ) -> LayoutResult:
        if sha256(data).hexdigest() != digest:
            raise ValueError("Unexpected PDF")
        signals = route(pages)
        items = {
            n: self.cache.page(digest, n) if stage == "ocr" else self._page(data, digest, n)
            for n in signals
        }
        result, _ = _assemble(
            digest,
            pages,
            native,
            signals,
            items,
            None
            if stage == "layout"
            else lambda n, item: self._words(data, digest, n, item.checksum),
        )
        return result


def _assemble(
    digest: str,
    pages: list[str],
    native: list[TableRow],
    signals: dict[int, tuple[str, ...]],
    items: dict[int, ConvertedPage],
    recognize: Callable[[int, ConvertedPage], tuple[Word, ...]] | None,
    *,
    selective: bool = False,
) -> tuple[LayoutResult, dict[int, tuple[Word, ...]]]:
    selected = signals if selective else priority_pages(pages)
    if any(item.page is not None and item.page.number != n for n, item in items.items()):
        raise ValueError("Layout page mismatch")
    layouts = {n: item.page for n, item in items.items() if item.page is not None}
    failures = {n: "LAYOUT_FAILED" for n in items if n not in layouts}
    image_pages = tuple(n for n, flags in signals.items() if "RASTER_TABLE" in flags)
    initial = recover(digest, pages, native, layouts, {}, failures, image_pages=image_pages)
    checks = _rechecks(initial, pages, native, signals)
    words: dict[int, tuple[Word, ...]] = {}
    trace = {}
    for n, item in items.items():
        reasons = (
            ocr_triggers(item.page, signals[n], item.grade) if item.page else ("LAYOUT_FAILED",)
        )
        if n in checks:
            reasons += tuple(sorted(checks[n]))
        if n in image_pages and item.page is not None:
            reasons += ("RASTER_TABLE",)
        original = reasons
        reasons = focused_ocr(reasons, signals[n], n in selected, selective=selective)
        if reasons and recognize is not None:
            words[n] = recognize(n, item)
            if selective:
                # Word indices refer to logical reading order, independent of backend batching.
                words[n] = tuple(
                    sorted(
                        words[n],
                        key=lambda w: (
                            w.box.top,
                            w.box.left,
                            w.box.bottom,
                            w.box.right,
                            w.text,
                            w.confidence,
                        ),
                    )
                )
        trace[n] = PageTrace(
            signals[n],
            item.grade,
            item.checksum,
            reasons,
            len(words.get(n, ())),
            _hash([asdict(w) for w in words[n]]) if n in words else None,
            item.page.body_order if item.page else (),
            item.page.furniture if item.page else (),
            original if not reasons else (),
        )
    result = (
        recover(
            digest,
            pages,
            native,
            layouts,
            words,
            failures,
            image_pages=image_pages,
            bind_ocr=selective,
        )
        if words
        else initial
    )
    return LayoutResult(trace, result), words


@dataclass(frozen=True)
class _TransientResult(LayoutResult):
    words: dict[int, tuple[Word, ...]] = field(repr=False)


class PriorityReader:
    """Read only candidate pages. Model output stays with one in-memory result."""

    def __init__(
        self,
        convert: Callable[[bytes, int], ConvertedPage],
        recognize: Callable[[bytes, int], tuple[Word, ...]] | None = None,
    ):
        self.convert = convert
        self.recognize = recognize

    def analyze(
        self, data: bytes, digest: str, pages: list[str], native: list[TableRow]
    ) -> _TransientResult:
        if not pages or sha256(data).hexdigest() != digest:
            raise ValueError("Unexpected PDF")
        selected = priority_pages(pages)
        for n in sorted(visual_pages(data, pages)):
            selected[n] = (*selected.get(n, ()), "RASTER_TABLE")
        selected = dict(sorted(selected.items()))
        signals = route(pages)
        items = {n: self.convert(data, n) for n in selected}
        if any(item.checksum != digest for item in items.values()):
            raise ValueError("Wrong in-memory layout source")
        ocr = self.recognize
        result, words = _assemble(
            digest,
            pages,
            native,
            {n: signals.get(n, ()) + selected[n] for n in selected},
            items,
            (lambda n, item: ocr(data, n)) if ocr is not None else None,
            selective=True,
        )
        return _TransientResult(result.pages, result.recovery, words)

    def candidate_words(self, result: LayoutResult) -> dict[int, tuple[Word, ...]]:
        if not isinstance(result, _TransientResult):
            raise ValueError("Missing in-memory OCR evidence")
        for n, words in result.words.items():
            if result.pages[n].word_hash != _hash([asdict(w) for w in words]):
                raise ValueError("OCR evidence changed after recovery")
        return result.words


def transient_page(parser: DoclingParser, data: bytes, n: int) -> ConvertedPage:
    """Validate the source and page number before handing a grid to the row reader."""
    digest = sha256(data).hexdigest()
    try:
        export = parser.convert(data, (n, n))
    except IncompleteLayout:
        return ConvertedPage(None, digest, None)
    (page,) = bind(export, digest, 1, first=n)
    (enriched,) = include_images(data, (page,))
    return ConvertedPage(enriched, digest, export.get("au_ree_grade"))


def grid_profile() -> str | None:
    """The frozen one-page CPU conversion. Unknown installations cannot certify archives."""
    packages = ("docling", "docling-core", "docling-parse", "docling-ibm-models")
    try:
        versions = [(name, version(name)) for name in packages]
    except PackageNotFoundError:
        return None
    parser = Path(__file__).with_name("docling_parser.py")
    return _hash(
        [
            versions,
            sha256(ASSETS.read_bytes()).hexdigest(),
            sha256(parser.read_bytes()).hexdigest(),
            "ACCURATE",
            True,
            1,
        ]
    )


class GridCache:
    """Keep logical grids for one audit session. Never write or restore raw PDF text."""

    def __init__(self, assets: Path, archives: list[Path]):
        self.assets = assets
        self.archives = [LayoutCache(p) for p in archives]
        self.profile = grid_profile()
        self.parser: DoclingParser | None = None
        self._items: dict[tuple[str, int], tuple[str, tuple[TableInput, ...]]] = {}
        self.counts: dict[str, int] = {}

    def _count(self, name: str) -> None:
        self.counts[name] = self.counts.get(name, 0) + 1

    def _seal(self, digest: str, n: int, grids: tuple[TableInput, ...]) -> str:
        if any(
            t.document_sha256 != digest or len(t.parts) != 1 or t.parts[0].page != n for t in grids
        ):
            raise ValueError("Grid provenance mismatch")
        return _hash([self.profile, digest, n, [t.source_id for t in grids]])

    def remember(self, digest: str, n: int, grids: tuple[TableInput, ...]) -> None:
        self._items[digest, n] = self._seal(digest, n, grids), grids

    def convert(self, data: bytes, n: int) -> tuple[TableInput, ...]:
        if self.parser is None:
            self.parser = DoclingParser(self.assets)
        digest = sha256(data).hexdigest()
        pages = bind(self.parser.convert(data, (n, n)), digest, 1, first=n)
        return document_input(digest, pages).tables

    def read(self, data: bytes, digest: str, n: int) -> tuple[TableInput, ...]:
        if n < 1 or sha256(data).hexdigest() != digest:
            raise ValueError("Invalid page source")
        cached = self._items.get((digest, n))
        if cached:
            seal, grids = cached
            if self._seal(digest, n, grids) == seal:
                self._count("memory")
                return grids
            self._count("rejected")
        for archive in self.archives:
            if not self.profile:
                break
            try:
                item = archive.page(digest, n, profile=self.profile)
                if item.page is None:
                    raise ValueError("Incomplete cache")
                grids = document_input(digest, (item.page,)).tables
                self.remember(digest, n, grids)
            except FileNotFoundError:
                continue
            except (OSError, ValueError, KeyError, AttributeError, TypeError):
                self._count("rejected")
                continue
            self._count("archive")
            return grids
        self._count("converted")
        grids = self.convert(data, n)
        self.remember(digest, n, grids)
        return grids
