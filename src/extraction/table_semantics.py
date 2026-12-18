"""Interpret a recovered physical row. Reading a disclosure never selects an estimate."""

import json
import re
from dataclasses import asdict, dataclass, field, replace
from hashlib import sha256
from typing import Literal

from domain.basis import GradeBasis, resolve_basis, resolve_table_basis
from domain.headers import source_units
from validation.units import Measurement, UnitNormalizer

from .logical_evidence import Anchor, cell_anchor, fingerprint, image_anchor, ocr_fingerprint
from .ocr_router import Word
from .resource_tables import TableRow, assay_notes, locate
from .table_context import Clue, Context, context, ocr_clues
from .table_grid import GRID_ENGINES, Witness, column_roles, primary
from .table_parser import Table
from .table_regions import Candidate, Recovery


@dataclass(frozen=True)
class Decision:
    candidate_id: str
    candidate_index: int
    page: int
    line: int | None
    context: Context
    ore: Measurement | None
    treo: Measurement | None
    status: Literal["READING", "EXCLUDED", "UNRESOLVED"]
    reasons: tuple[str, ...]
    anchor: Anchor | None = None
    publishable: bool = field(default=False, init=False)


def _units(
    w: Witness, t: Table | None, words: tuple[Word, ...], clues: tuple[Clue, ...]
) -> tuple[set[str], set[str]]:
    if (w.ore.col is not None and w.ore.col == w.grade.col) or w.ref == "inline":
        # Both numbers share a cell. Look for the scale immediately after each value.
        if w.ref == "inline":
            text = w.ore.header
        elif w.engine == "OCR" and words and w.ore.col is not None:
            text = words[w.ore.col].text
        elif t is not None:
            text = next(c.text for c in t.cells if c.row == w.row and c.col == w.ore.col)
        else:
            # A compound OCR witness retains only its class header, not the scale.
            return set(), set()
        return source_units(text) & {"t", "kt", "Mt"}, source_units(text) & {
            "ppm",
            "%",
            "wt%",
            "g/t",
        }
    ore = re.sub(r"\btonnes?\s*\(million\)", "Tonnes Mt", w.ore.header, flags=re.I)
    grade = w.grade.header
    # A common table-wide caption may contain a cut-off with a different scale.
    while " | " in ore and " | " in grade and ore.split(" | ")[0] == grade.split(" | ")[0]:
        ore = ore.split(" | ", 1)[1]
        grade = grade.split(" | ", 1)[1]
    mass = source_units(ore)
    concentration = source_units(grade)
    for clue in clues:
        if clue.source == "OCR_UNIT":
            (mass if clue.row == w.ore.col else concentration).update(source_units(clue.text))
    if w.ore.raw_unit:
        mass.add(w.ore.raw_unit)
    if w.grade.raw_unit:
        concentration.add(w.grade.raw_unit)
    if t:
        for cell in t.cells:
            if (
                cell.row == w.row
                and cell.col in (w.ore.col, w.grade.col)
                and cell.text.strip().endswith("%")
            ):
                (mass if cell.col == w.ore.col else concentration).add("%")
    return mass, concentration


def _measure(
    normalizer: UnitNormalizer, quantity: str, value: str, scales: set[str], issues: list[str]
) -> Measurement | None:
    if len(scales) != 1:
        issues.append(("UNIT_CONFLICT_" if scales else "UNIT_MISSING_") + quantity.upper())
        return None
    basis = "TREO" if quantity == "mass_grade" else None
    try:
        return normalizer.convert(
            quantity, value, next(iter(scales)), source_basis=basis, target_basis=basis
        )
    except ValueError:
        issues.append("UNIT_ERROR_" + quantity.upper())
        return None


def grade_basis(w: Witness, t: Table | None, ctx: Context) -> GradeBasis:
    notes = t.notes if t else ()
    # HEADER_BAND is the separate cut-off caption resolved by split_caption.
    headings = tuple(
        c.text
        for c in ctx.evidence
        if not (t and c.source == "CAPTION" and c.text in t.captions)
        and c.source
        in {
            "TEXT_HEADING",
            "CAPTION",
            "PARENT_CAPTION",
            "OCR_TITLE",
            "ASSAY_NOTE",
            "PARENT_NOTE",
            "OCR_ASSAY",
        }
    )
    return resolve_table_basis(
        w.grade.header,
        t.headers if t else (),
        t.captions if t else (),
        notes + tuple(h for h in headings if h not in notes),
    )


def _ocr_matches_grid(ctx: Context, label: str) -> bool:
    """OCR can split a literal grid label into words. Never infer a new class."""
    classes = [c for c in ctx.evidence if c.source == "CLASS_CELL"]
    if len(classes) != 1 or ctx.row_type not in {"DETAIL", "COMBINED_CATEGORY"}:
        return False
    cell = classes[0]
    printed = " ".join(label.replace(" | ", " ").casefold().split())
    literal = " ".join(cell.text.casefold().split())
    if printed == literal:
        return True
    return (
        ctx.aggregate
        and printed == "total " + literal
        and any(
            c.source == "SCOPE"
            and c.text.strip().casefold() == "total"
            and c.col is not None
            and cell.col is not None
            and c.col < cell.col
            for c in ctx.evidence
        )
    )


def _preferred(c: Candidate) -> Witness:
    return next((w for w in c.evidence if w.engine in GRID_ENGINES), c.evidence[0])


def _source_header(row: TableRow, pages: list[str]) -> Clue:
    lines = pages[row.header_page - 1].splitlines()
    text = "\n".join(lines[row.header_start - 1 : row.header_end])
    raw = pages[row.page - 1].splitlines()[row.line - 1]
    if (
        sha256(text.encode()).hexdigest() != row.header_sha256
        or sha256(raw.encode()).hexdigest() != row.row_sha256
    ):
        raise ValueError("Changed native header or data row")
    return Clue("NATIVE_HEADER", text, row.header_start)


def _context(
    w: Witness,
    tables: dict[tuple[int, str], Table],
    lines: list[str],
    first: int | None,
    native: dict[Witness, TableRow],
    pages: list[str],
    clues: tuple[Clue, ...],
) -> Context:
    t = tables[w.page, w.ref] if w.engine in GRID_ENGINES else None
    header_page = w.page
    if t and t.header_page and t.header_page != w.page:
        header_page = t.header_page
        parent = tables.get((t.header_page, t.header_source))
        if not parent or parent.headers != t.headers or parent.page >= t.page:
            raise ValueError("Missing source of continued header")
        clues += tuple(Clue("PARENT_CAPTION", x) for x in parent.captions)
        clues += tuple(Clue("PARENT_NOTE", x) for x in parent.notes)
    if w in native:
        header_page = native[w].header_page
        clues += (_source_header(native[w], pages),)
    if first:
        clues += tuple(Clue("ASSAY_NOTE", text) for text in assay_notes(lines, first))
    return context(t, w, lines, first, clues, header_page)


def _incomplete_grid(w: Witness, tables: dict[tuple[int, str], Table]) -> tuple[Clue, ...]:
    """Borrow context only from a uniquely aligned row with one blank and one literal."""
    matches = []
    for (page, _), t in tables.items():
        if page != w.page or not t.captions:
            continue
        roles = column_roles(t)
        support = []
        for token, role in ((w.ore, "tonnage_mt"), (w.grade, "treo_ppm")):
            if roles.count(role) != 1 or token.box is None:
                break
            x = (token.box.left + token.box.right) / 2
            y = (token.box.top + token.box.bottom) / 2
            hits = [
                c
                for c in t.cells
                if not c.header
                and c.box
                and c.col == roles.index(role)
                and c.end_col == c.col + 1
                and c.end_row == c.row + 1
                and c.box.left <= x <= c.box.right
                and c.box.top <= y <= c.box.bottom
                and c.text.strip() in ("", token.raw)
            ]
            if len(hits) != 1 or source_units(t.headers[hits[0].col]) != source_units(token.header):
                break
            support.append(hits[0])
        if (
            len(support) == 2
            and support[0].row == support[1].row
            and sum(bool(c.text.strip()) for c in support) == 1
            and any(
                not c.header and c.row == support[0].row and c.text.strip() == w.label
                for c in t.cells
            )
        ):
            matches.append(t)
    if len(matches) != 1:
        return ()
    return tuple(Clue("CAPTION", s) for s in matches[0].captions) + tuple(
        Clue("ASSAY_NOTE", s) for s in (*matches[0].notes, *matches[0].headers)
    )


def _locator(
    recovery: Recovery,
    c: Candidate,
    w: Witness,
    t: Table | None,
    lines: list[str],
    words: tuple[Word, ...],
    ocr_hash: str | None,
) -> Anchor | None:
    if c.line is not None:
        return Anchor(
            "TEXT_LINE",
            recovery.sha256,
            c.page,
            w.ref,
            c.line,
            (),
            fingerprint(
                recovery.sha256, c.page, c.line, lines[c.line - 1], w.ore.header, w.grade.header
            ),
        )
    cell = None
    if t is not None and w.ore.col is not None and w.grade.col is not None:
        cell = cell_anchor(recovery.sha256, t, w.row, (w.ore.col, w.grade.col))
    if ocr_hash is None or c.conflict:
        return cell
    if any(
        i.page == c.page
        and i.code
        in {"AMBIGUOUS_LINE", "AMBIGUOUS_REGION", "DUPLICATE_REGION", "AMBIGUOUS_OCR_CLASS"}
        and any(i.ref == v.ref and i.row == v.row for v in c.evidence)
        for i in recovery.issues
    ):
        return cell
    ocr = [v for v in c.evidence if v.engine == "OCR"]
    if len(ocr) != 1 or len(c.evidence) != (2 if t else 1):
        return cell
    if t and (
        w.engine != "DOCLING" or w.ore.col == w.grade.col or not t.captions or not all(t.headers)
    ):
        return cell
    if cell is None and c.page not in recovery.image_pages:
        return None
    confirmed = image_anchor(recovery.sha256, ocr[0], cell, words, ocr_hash, t)
    if confirmed and c.page not in recovery.image_pages:
        return replace(confirmed, kind="TABLE_CELL")
    return confirmed or cell


def interpret(
    recovery: Recovery,
    pages: list[str],
    units: UnitNormalizer,
    *,
    ocr: dict[int, tuple[Word, ...]] | None = None,
    native: list[TableRow] | None = None,
) -> list[Decision]:
    """Retain each input once, including ineligible and unresolvable candidates."""
    tables = {(t.page, t.ref): t for t in recovery.regions}
    if len(tables) != len(recovery.regions):
        raise ValueError("Duplicate table reference")
    native_rows = locate(pages, units).rows if native is None else native
    by_witness = {primary(row): row for row in native_rows}
    text = {
        n: pages[n - 1].splitlines()
        for n in {c.page for c in recovery.candidates}
        if 1 <= n <= len(pages)
    }
    first: dict[tuple[int, str], int] = {}
    for c in recovery.candidates:
        if not c.evidence or (c.tonnage, c.treo) != (
            c.evidence[0].ore.raw,
            c.evidence[0].grade.raw,
        ):
            raise ValueError("Unbound candidate values")
        w = _preferred(c)
        if not 1 <= c.page <= len(pages) or any(v.page != c.page for v in c.evidence):
            raise ValueError("Invalid candidate page")
        if c.line is not None:
            if not 1 <= c.line <= len(text[c.page]):
                raise ValueError("Invalid candidate line")
            key = (c.page, w.ref)
            first[key] = min(first.get(key, c.line), c.line)
    ocr_hashes = dict(recovery.ocr_hashes)
    for n, bound in ocr_hashes.items():
        if ocr is None or n not in ocr or ocr_fingerprint(ocr[n]) != bound:
            raise ValueError("Image witness changed after recovery")
    results = []
    for index, c in enumerate(recovery.candidates):
        w = _preferred(c)
        key = (c.page, w.ref)
        t = tables[key] if w.engine in GRID_ENGINES else None
        words = (ocr or {}).get(c.page, ())
        extra = {
            v: tuple(ocr_clues(v, words))
            for v in c.evidence
            if v.engine == "OCR" and ocr is not None
        }
        clues = extra.get(w, ())
        if (
            w.engine == "OCR"
            and c.line is None
            and c.page in recovery.image_pages
            and c.page in ocr_hashes
        ):
            clues += _incomplete_grid(w, tables)
        ctx = _context(w, tables, text[c.page], first.get(key), by_witness, pages, clues)
        problems = []
        if any(
            not (
                resolve_basis(clue.text + " | TREO")
                if clue.source == "OCR_PARENT"
                else resolve_basis("TREO", (clue.text,))
            ).usable
            for items in extra.values()
            for clue in items
            if clue.source in {"OCR_ASSAY", "OCR_PARENT"}
        ):
            problems.append("UNRESOLVED_GRADE_NOTE")
        if c.conflict:
            problems.append("WITNESS_CONFLICT")
        anchor = _locator(recovery, c, w, t, text[c.page], words, ocr_hashes.get(c.page))
        if c.line is None and not (
            anchor and (anchor.kind == "IMAGE_TABLE" or anchor.corroborated)
        ):
            problems.append("UNANCHORED")
        if ctx.kind == "UNKNOWN":
            problems.append("UNRESOLVED_CONTEXT")
        if ctx.kind in ("MULTIPLE_CUTOFFS", "AMBIGUOUS_COMPARISON"):
            problems.append(ctx.kind)
        if ctx.category is None:
            problems.append("UNRESOLVED_CATEGORY")
        if not grade_basis(w, t, ctx).usable:
            problems.append("UNRESOLVED_GRADE_NOTE")
        mass: set[str] = set()
        grade: set[str] = set()
        for v in c.evidence:
            if v.engine == "POPPLER" and v.ref != "inline":
                row = by_witness.get(v)
                if not row:
                    raise ValueError("Missing native evidence")
                problems.extend(row.issues)
                if t is not None:
                    secondary = _context(v, tables, text[c.page], None, by_witness, pages, ())
                    if secondary.kind not in ("UNKNOWN", ctx.kind):
                        problems.append("CONTEXT_CONFLICT")
                else:
                    prefix = text[c.page][v.row - 1][: min(v.ore.start, v.grade.start)]
                    if re.search(r"\b(?:total|subtotal)\b", prefix, re.I) and re.search(
                        r"\b(?:measured|indicated|inferred)\b", prefix, re.I
                    ):
                        problems.append("AMBIGUOUS_CATEGORY")
            region = tables[v.page, v.ref] if v.engine in GRID_ENGINES else None
            a, b = _units(v, region, words, extra.get(v, ()))
            if anchor and anchor.corroborated:
                if len(a) != 1 or len(b) != 1:
                    problems.append("INCOMPLETE_WITNESS_UNITS")
                if v.engine == "OCR" and not resolve_basis(v.grade.header).usable:
                    problems.append("UNRESOLVED_GRADE_NOTE")
            mass.update(a)
            grade.update(b)
            if v == w or v.ref == "inline":
                continue
            other = v.label.upper()
            if other and other not in (ctx.category, ctx.row_type):
                if v.engine == "OCR" and t is not None and _ocr_matches_grid(ctx, v.label):
                    continue
                if other == "TOTAL" and ctx.aggregate and t is not None:
                    # A Total domain preceding a distinct class cell is not the class.
                    continue
                problems.append("CLASS_CONFLICT")
        ore = _measure(units, "ore_mass", c.tonnage, mass, problems)
        if ore and re.fullmatch(r"million\s+tonnes", w.ore.header.strip(), re.I):
            ore = replace(ore, raw_unit=w.ore.header.strip())
        treo = (
            None
            if "UNRESOLVED_GRADE_NOTE" in problems
            else _measure(units, "mass_grade", c.treo, grade, problems)
        )
        if ctx.kind not in (
            "UNKNOWN",
            "MINERAL_RESOURCE",
            "MULTIPLE_CUTOFFS",
            "AMBIGUOUS_COMPARISON",
        ):
            status: Literal["READING", "EXCLUDED", "UNRESOLVED"] = "EXCLUDED"
            problems.insert(0, ctx.kind)
        else:
            status = "UNRESOLVED" if problems else "READING"
        key_data = json.dumps([recovery.sha256, asdict(c)], sort_keys=True, allow_nan=False)
        results.append(
            Decision(
                anchor.fingerprint
                if anchor and (anchor.kind == "IMAGE_TABLE" or anchor.corroborated)
                else sha256(key_data.encode()).hexdigest(),
                index,
                c.page,
                c.line,
                ctx,
                ore,
                treo,
                status,
                tuple(dict.fromkeys(problems)),
                anchor,
            )
        )
    return results
