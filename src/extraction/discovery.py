"""Find a single unambiguous resource table group, preserving local row addresses."""

from domain.headers import header_field
from ingestion.registry import Receipt

from .extract_resource import Job
from .llm_mapper import Context, from_table
from .native_scope import NativeIndex
from .ocr_router import Word
from .source_rows import ocr_rows
from .table_parser import Page, rebuild


def discover(
    receipt: Receipt,
    context: Context,
    pages: tuple[Page, ...],
    words: dict[int, tuple[Word, ...]],
    *,
    native_index: NativeIndex | None = None,
) -> list[Job]:
    groups: list[list[Job]] = []
    native: set[int] = set()
    rebuilt = rebuild(pages)
    for group in rebuilt:
        jobs = []
        for table in group:
            fields = [header_field(h, context.oxide_basis) for h in table.headers]
            if not {"tonnage_mt", "treo_ppm"} <= set(fields):
                continue
            if any(fields.count(k) > 1 for k in fields if k):
                raise ValueError("HEADER_MAPPING_ERROR")
            native.add(table.page)
            # Never silently drop a body row, even if its category cannot be classified.
            for index in sorted({c.row for c in table.cells if not c.header and c.text.strip()}):
                from_table(table, index, context, receipt.document.sha256)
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
        chosen = native_index.choose(groups, context)
        native_index.check(
            chosen,
            {(t.page, t.ref): t for group in rebuilt for t in group},
            receipt.document.sha256,
        )
        return chosen
    if len(groups) != 1:
        raise ValueError("AMBIGUOUS_RESOURCE_TABLE" if groups else "NO_RESOURCE_TABLE")
    return groups[0]
