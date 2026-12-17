"""Find a single unambiguous resource table group, preserving local row addresses."""

from contracts.snapshot import Snapshot
from ingestion.registry import Receipt

from .extract_resource import Job
from .llm_mapper import Context, from_table
from .native_scope import NativeIndex, check_assignment
from .ocr_router import Word
from .source_rows import ocr_rows
from .table_grid import column_roles, section_cell
from .table_parser import Page, rebuild


def discover(
    receipt: Receipt,
    context: Context,
    pages: tuple[Page, ...],
    words: dict[int, tuple[Word, ...]],
    *,
    native_index: NativeIndex | None = None,
    catalog: Snapshot | None = None,
) -> list[Job]:
    groups: list[list[Job]] = []
    native: set[int] = set()
    rebuilt = rebuild(pages)
    for group in rebuilt:
        jobs = []
        for table in group:
            fields = column_roles(table, context.oxide_basis)
            if not {"tonnage_mt", "treo_ppm"} <= set(fields):
                continue
            native.add(table.page)
            # Never silently drop a body row, even if its category cannot be classified.
            for index in sorted({c.row for c in table.cells if not c.header and c.text.strip()}):
                if section_cell(table, index):
                    continue
                jobs.append(
                    Job(
                        occurrence_id=receipt.occurrence_id,
                        context=context,
                        page_number=table.page,
                        table_id=table.ref,
                        row=index,
                    )
                )
        if jobs:
            groups.append(jobs)
    for number, ocr in sorted(words.items()):
        if number in native or not any("treo" in w.text.casefold() for w in ocr):
            continue
        rows = ocr_rows(ocr)
        if rows:
            groups.append(
                [
                    Job(
                        occurrence_id=receipt.occurrence_id,
                        context=context,
                        page_number=number,
                        table_id="OCR",
                        row=r.index,
                    )
                    for r in rows
                ]
            )
    if native_index and groups:
        chosen = native_index.choose(groups, context, catalog)
    elif len(groups) == 1:
        chosen = groups[0]
    else:
        raise ValueError("AMBIGUOUS_RESOURCE_TABLE" if groups else "NO_RESOURCE_TABLE")
    tables = {(t.page, t.ref): t for group in rebuilt for t in group}
    failures = []
    for job in chosen:
        if job.table_id != "OCR":
            try:
                from_table(
                    tables[job.page_number, job.table_id], job.row, context, receipt.document.sha256
                )
            except ValueError as exc:
                failures.append((job, str(exc)))
    if failures:
        raise RowFailures(failures)
    if catalog:
        check_assignment(catalog, chosen)
    if native_index:
        native_index.check(chosen, tables, receipt.document.sha256)
    return chosen


class RowFailures(ValueError):
    """All failures in the selected estimate. Never return just the passing subset."""

    def __init__(self, failures: list[tuple[Job, str]]):
        self.failures = failures
        super().__init__(failures[0][1])
