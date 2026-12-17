"""Independently bind a proposed primary scenario to the registered PDF."""

import re
from collections import Counter
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal
from io import BytesIO

from pypdf import PdfReader

from contracts.snapshot import Snapshot
from ingestion.registry import Receipt, Registry

from .extract_resource import Job
from .llm_mapper import Context, from_table
from .native_resources import Observation, _key, scan
from .pipeline import approved_pdf
from .source_rows import literal_values
from .table_grid import SECTION_TITLE
from .table_parser import Table


def compact(text: str) -> str:
    return " ".join(text.casefold().split())


def contains(text: str, term: str) -> bool:
    return bool(re.search(r"(?<!\w)" + re.escape(compact(term)) + r"(?!\w)", text))


_MARKER = r"\bcut[ -]?off\b(?: grade)?"
_QUANTITY = (
    r"(?<![\w.,+-])(\d+(?:\.\d+)?)\s*(%|ppm)\s*(treo(?:\s*[-−+]\s*(?:ceo2|y2o3))?)\b(?!\s*[-−+/])"
)
_DATE = re.compile(r"\b(?:\d{4}-\d\d-\d\d|\d{1,2}/\d{1,2}/\d{4}|\d{1,2} [a-z]{3,9} \d{4})\b")
_RESOURCE = re.compile(r"\bmineral resources?\b")
_ROW = re.compile(
    r"^(?:measured(?:\s*(?:and|&|\+)\s*indicated)?|m\+i|indicated|inferred|total|sub[ -]?total)\s+[-+\d(]"
)


def _dates(text: str) -> set[date]:
    out = set()
    for raw in _DATE.findall(text):
        for fmt in ("%Y-%m-%d", "%d/%m/%Y", "%d %B %Y", "%d %b %Y"):
            try:
                out.add(datetime.strptime(raw, fmt).date())
                break
            except ValueError:
                continue
    return out


def _cutoff(text: str) -> tuple[Decimal, str, str] | None:
    markers = re.findall(_MARKER, text)
    if not markers:
        return None
    matches = re.findall(_MARKER + r"\s*[:=]?\s*" + _QUANTITY, text) + re.findall(
        _QUANTITY + r"\s*" + _MARKER, text
    )
    if len(markers) != 1 or len(matches) != 1 or len(re.findall(_QUANTITY, text)) != 1:
        raise ValueError("PDF_SCOPE_UNCONFIRMED")
    value, unit, basis = matches[0]
    return Decimal(value), unit, basis.replace(" ", "").replace("−", "-")


@dataclass(frozen=True)
class NativeIndex:
    pages: dict[int, str]
    rows: list[Observation]

    @classmethod
    def read(cls, registry: Registry, event: Receipt) -> "NativeIndex":
        digest = event.document.sha256
        data = approved_pdf(registry.raw, digest, event.publication.rights, digest)
        return cls.from_pdf(data)

    @classmethod
    def from_pdf(cls, data: bytes) -> "NativeIndex":
        pdf = PdfReader(BytesIO(data), strict=True)
        pages = {i: p.extract_text() for i, p in enumerate(pdf.pages, 1)}
        layout = "\f".join(
            p.extract_text(extraction_mode="layout").replace("\f", " ") if "/Contents" in p else ""
            for p in pdf.pages
        )
        return cls(pages, scan(layout))

    def choose(
        self, groups: list[list[Job]], ctx: Context, catalog: Snapshot | None = None
    ) -> list[Job]:
        estimate = ctx.estimate
        expected = None
        if ctx.cutoff is not None:
            assert (
                estimate.cutoff_value is not None and estimate.cutoff_unit and estimate.cutoff_basis
            )
            expected = (
                estimate.cutoff_value,
                compact(estimate.cutoff_unit),
                compact(estimate.cutoff_basis).replace(" ", "").replace("−", "-"),
            )
        matches = []
        for jobs in groups:
            pages = list(dict.fromkeys(j.page_number for j in jobs))
            title = compact(self.pages[pages[0]])
            # Ignore an unrelated group only when it belongs to another unique
            # catalogue pair. Omissions and ambiguous titles remain blocking.
            if catalog:
                scopes = {
                    (p.project_id, d.deposit_id)
                    for p in catalog.projects
                    for h in catalog.hosts
                    if h.project_id == p.project_id
                    for d in catalog.deposits
                    if d.deposit_id == h.deposit_id
                    and contains(title, p.project_name)
                    and contains(title, d.deposit_name)
                }
                if len(scopes) > 1:
                    raise ValueError("AMBIGUOUS_RESOURCE_TABLE")
                if len(scopes) == 1 and next(iter(scopes))[1] != estimate.deposit_id:
                    continue
            dates = _dates(title)
            cutoff = _cutoff(title)
            if (
                len(dates) != 1
                or (expected is None) != (cutoff is None)
                or not _RESOURCE.search(title)
            ):
                raise ValueError("PDF_SCOPE_UNCONFIRMED")
            if dates != {estimate.effective_date} or cutoff != expected:
                continue
            if (
                not contains(title, ctx.project)
                or not contains(title, ctx.deposit)
                or any(
                    re.search(
                        r"\b(?:ore reserves?|exploration targets?|proved|probable)\b",
                        compact(self.pages[n]),
                    )
                    for n in pages
                )
            ):
                raise ValueError("PDF_SCOPE_UNCONFIRMED")
            for page in pages[1:]:
                body = compact(self.pages[page])
                if _dates(body) - dates or _cutoff(body) not in (None, expected):
                    raise ValueError("PDF_SCOPE_UNCONFIRMED")
            matches.append(jobs)
        if not matches:
            raise ValueError("PDF_SCOPE_UNCONFIRMED")
        if len(matches) != 1:
            raise ValueError("AMBIGUOUS_RESOURCE_TABLE")
        chosen = matches[0]
        # A native table omitted from the layout must not become an invisible alternative.
        known = {j.page_number for group in groups for j in group}
        if any(row.page not in known for row in self.rows) or any(
            number not in known
            and _RESOURCE.search(compact(body))
            and "treo" in body.casefold()
            and any(_ROW.match(compact(line)) for line in body.splitlines())
            for number, body in self.pages.items()
        ):
            raise ValueError("AMBIGUOUS_RESOURCE_TABLE")
        return chosen

    def check(self, jobs: list[Job], tables: dict[tuple[int, str], Table], digest: str) -> None:
        for number in {j.page_number for j in jobs}:
            body = self.pages[number]
            lines = [compact(raw) for raw in body.splitlines()]
            observed = Counter(line for line in lines if _ROW.match(line))
            for prior, current in zip(lines, lines[1:], strict=False):
                if SECTION_TITLE.fullmatch(prior) and re.match(r"^\d", current):
                    observed[prior + " " + current] += 1
            expected: Counter[str] = Counter()
            mapped = []
            for job in jobs:
                if job.page_number != number:
                    continue
                if job.table_id == "OCR":
                    raise ValueError("INDEPENDENT_CHECK_UNAVAILABLE")
                record = from_table(tables[number, job.table_id], job.row, job.context, digest)
                fields = literal_values(record.cells, job.context.oxide_basis)
                mapped.append(
                    (
                        compact(record.label),
                        sorted(
                            (key, field.value) for field in fields if (key := _key(field.header))
                        ),
                    )
                )
                expected[compact(" ".join([record.label, *(f.value for f in fields)]))] += 1
            if observed != expected:
                raise ValueError("PDF_ROW_MISMATCH")
            candidates = [row for row in self.rows if row.page == number]
            if candidates and (
                sorted((compact(row.label), sorted(row.fields.items())) for row in candidates)
                != sorted(mapped)
                or any(row.status() not in {"MASS_PASS", "LITERAL_ONLY"} for row in candidates)
            ):
                raise ValueError("NATIVE_TABLE_CONFLICT")


def check_assignment(snapshot: Snapshot, jobs: list[Job]) -> None:
    """Enforce a disjoint source at both planning and transactional replay."""
    estimate = jobs[0].context.estimate
    pages = {j.page_number for j in jobs}
    proofs = {e.evidence_id: e for e in snapshot.evidence}
    for prior in snapshot.versions:
        other = prior.estimate
        if (
            other.document_id != estimate.document_id
            or other.estimate_set_id == estimate.estimate_set_id
        ):
            continue
        occupied = {proofs[i].page_number for r in prior.rows for i in r.evidence_ids}
        if not occupied or pages & occupied or other.deposit_id == estimate.deposit_id:
            raise ValueError("SOURCE_ALREADY_ASSIGNED")
