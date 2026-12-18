"""Blinded page signals, synthetic reader outputs and coordinate-free evidence."""

import json
from dataclasses import asdict, replace
from hashlib import sha256

import numpy as np
import pytest

from extraction.disclosures import evaluate_rows
from extraction.document_layout import ConvertedPage, PriorityReader
from extraction.ocr_router import Word
from extraction.table_parser import Box
from test_layout_recovery import layout
from test_table_semantics import HEAD, UNITS, table

DATA = b"synthetic-document"
KEY = sha256(DATA).hexdigest()
TEXT = "Operations and development update. " * 18
TITLE = "Table C Alpha Mineral Resource Estimate"
VALUES = ("Measured", "12", "450")


def image_grid():
    return table(HEAD, [VALUES], title=TITLE)


def image_words(row=VALUES, confidence=0.98):
    return tuple(
        Word(word, confidence, Box(40 * c + 2, 20 * r + 1, 40 * c + 32, 20 * r + 16))
        for r, values in enumerate((HEAD, row))
        for c, word in enumerate(values)
    )


def analyze(monkeypatch, grid, words, text=TEXT):
    from extraction import document_layout

    monkeypatch.setattr(document_layout, "visual_pages", lambda data, pages: {1})
    calls = []
    reader = PriorityReader(
        lambda data, n: ConvertedPage(layout(grid), KEY, "good"),
        lambda data, n: calls.append(n) or words,
    )
    out = reader.analyze(DATA, KEY, [text], [])
    assert calls == [1]
    assert "RASTER_TABLE" in out.pages[1].reasons
    d, g = evaluate_rows(out.recovery, [text], UNITS, [], reader.candidate_words(out))
    return d, g


def test_thumbnail_rule_requires_table_structure():
    from extraction.visual_screen import tabular

    a = np.full((160, 310), 255, np.uint8)
    assert not tabular(a)
    assert not tabular(np.random.default_rng(9).integers(0, 256, size=a.shape))
    a[::35, :] = 0
    assert not tabular(a)
    a[:, ::74] = 0
    assert tabular(a)


def test_text_rich_page_image_is_reproducible_without_a_fake_line(monkeypatch):
    [d], [g] = analyze(monkeypatch, image_grid(), image_words())
    assert d.line is None and d.status == "READING"
    assert d.anchor.kind == "IMAGE_TABLE" and d.anchor.page == 1 and d.anchor.sha256 == KEY
    assert g.level == "B" and not g.publishable and not d.publishable
    assert not any(
        k in json.dumps(asdict(d.anchor)) for k in ("box", "left", "right", '"450"', "Measured")
    )
    [other], _ = analyze(monkeypatch, replace(image_grid(), notes=("note",)), image_words())
    assert d.anchor.fingerprint != other.anchor.fingerprint
    moved = replace(
        image_grid(),
        cells=tuple(
            replace(c, box=replace(c.box, right=c.box.right + 1)) for c in image_grid().cells
        ),
    )
    [again], _ = analyze(monkeypatch, moved, image_words())
    assert again.anchor == d.anchor


@pytest.mark.parametrize(
    "words",
    [
        (),
        image_words(confidence=0.65),
        image_words(("Measured", "12", "451")),
        image_words(("Indicated", "12", "450")),
        image_words()[:-1],
    ],
)
def test_lone_weak_missing_or_conflicting_image_evidence_stays_out(monkeypatch, words):
    ds, gs = analyze(monkeypatch, image_grid(), words)
    assert ds and all(r.level not in "AB" for r in gs)
    assert all(d.status != "READING" for d in ds)


def test_ambiguous_native_pair_cannot_be_rescued_by_image(monkeypatch):
    ds, gs = analyze(monkeypatch, image_grid(), image_words(), "Measured 12 450\nMeasured 12 450")
    assert all(r.level not in "AB" for r in gs)
    assert "UNANCHORED" in ds[0].reasons


def test_image_anchor_rejects_negative_context_and_mixed_basis(monkeypatch):
    for update in ({"captions": ("Exploration target",)}, {"notes": ("TREO is leachable TREO",)}):
        ds, gs = analyze(monkeypatch, replace(image_grid(), **update), image_words())
        assert all(d.status != "READING" for d in ds)
        assert all(g.level not in "AB" for g in gs)


def test_text_line_has_separate_evidence_type():
    from test_table_semantics import read

    [d] = read(image_grid())
    assert d.line and d.anchor.kind == "TEXT_LINE"


def test_ocr_only_retains_image_evidence_without_proving_absence(monkeypatch):
    grid = replace(image_grid(), cells=(), headers=(), captions=())
    shifted = tuple(
        Word(w.text, w.confidence, replace(w.box, top=w.box.top + 20, bottom=w.box.bottom + 20))
        for w in image_words()
    )
    [d], [g] = analyze(monkeypatch, grid, (Word(TITLE, 0.99, Box(0, 0, 170, 15)), *shifted))
    assert d.anchor.kind == "IMAGE_TABLE" and d.status == "READING"
    assert g.level == "C" and "INCOMPLETE_COLUMN_INVENTORY" in g.reasons


def mixed_pdf():
    """Synthetic office pages with a ruled raster, small logo and unstructured photo."""
    from io import BytesIO

    from pypdf import PdfWriter
    from pypdf.generic import DecodedStreamObject, DictionaryObject, NumberObject
    from pypdf.generic import NameObject as N

    writer = PdfWriter()
    font = DictionaryObject(
        {N("/Type"): N("/Font"), N("/Subtype"): N("/Type1"), N("/BaseFont"): N("/Helvetica")}
    )
    rng = np.random.default_rng(35)
    for typ in ("grid", "logo", "noise", "solid", "text"):
        pixel = np.full((150, 300), 255, dtype=np.uint8)
        if typ in ("grid", "logo"):
            pixel[5::26, :] = 0
            pixel[:, 4::55] = 0
        if typ == "noise":
            pixel = rng.integers(0, 256, size=pixel.shape, dtype=np.uint8)
        image = DecodedStreamObject()
        image.set_data(pixel.tobytes())
        image.update(
            {
                N("/Type"): N("/XObject"),
                N("/Subtype"): N("/Image"),
                N("/Width"): NumberObject(300),
                N("/Height"): NumberObject(150),
                N("/ColorSpace"): N("/DeviceGray"),
                N("/BitsPerComponent"): NumberObject(8),
            }
        )
        page = writer.add_blank_page(500, 700)
        page[N("/Resources")] = DictionaryObject(
            {
                N("/Font"): DictionaryObject({N("/F"): font}),
                N("/XObject"): DictionaryObject({N("/P"): writer._add_object(image)}),
            }
        )
        stream = DecodedStreamObject()
        op = (
            "BT /F 11 Tf 35 660 Td 14 TL "
            + " ".join("(General operations and investments overview.) Tj T*" for _ in range(6))
            + " ET\n"
        )
        if typ != "text":
            size = "45 0 0 22" if typ == "logo" else "405 0 0 202"
            op += f"q {size} 55 240 cm /P Do Q"
        stream.set_data(op.encode())
        page[N("/Contents")] = writer._add_object(stream)
    buf = BytesIO()
    writer.write(buf)
    return buf.getvalue()


def test_pdf_screen_without_optional_runtime_uses_same_route(monkeypatch):
    from io import BytesIO

    from pypdf import PdfReader

    from extraction import document_layout

    payload = mixed_pdf()
    pages = [p.extract_text() for p in PdfReader(BytesIO(payload)).pages]
    assert len(pages) == 5 and all(len(t) > 80 for t in pages)
    monkeypatch.setattr(document_layout, "visual_pages", lambda b, p: {1})
    digest = sha256(payload).hexdigest()
    out = PriorityReader(
        lambda b, n: ConvertedPage(layout(image_grid()), digest, None), lambda b, n: image_words()
    ).analyze(payload, digest, pages, [])
    assert list(out.pages) == [1]
    assert out.pages[1].word_count == 6


def test_ocr_stacked_headers_cannot_discard_adverse_parent(monkeypatch):
    grid = image_grid()
    words = tuple(
        Word(s, 0.97, Box(c * 40, y, c * 40 + 36, y + 6))
        for s, c, y in [
            ("Category", 0, 1),
            ("Ore", 1, 1),
            ("Leachable", 2, 1),
            ("Tonnes Mt", 1, 10),
            ("TREO ppm", 2, 10),
            ("Measured", 0, 22),
            ("12", 1, 22),
            ("450", 2, 22),
        ]
    )
    ds, gs = analyze(monkeypatch, grid, words)
    assert ds and all(g.level not in "AB" for g in gs)


def test_image_measurement_assessment_counts_only_sealed_signatures(monkeypatch):
    from evaluation.vertify_reader_trial import image_proposals, image_scores

    ds, gs = analyze(monkeypatch, image_grid(), image_words())
    reference = dict(image_proposals(KEY, ds))
    assert len(reference) == 1
    assert image_scores(KEY, ds, reference, 1) == dict(expected=1, exact=1, extra=0, missed=0)
    assert image_scores(KEY, ds * 2, reference, 1)["extra"] == 1
    assert image_scores(KEY, ds, {}, 1)["expected"] == 0
    assert image_scores(KEY, ds, reference, 2)["missed"] == 1
    changed = replace(ds[0], treo=replace(ds[0].treo, raw_value="400"))
    assert image_scores(KEY, [changed], reference, 1)["missed"] == 1
    with pytest.raises(ValueError):
        image_scores("c" * 64, ds, reference, 1)


def test_stacked_ocr_and_shuffled_words_must_recover_the_same_columns(monkeypatch):
    g = image_grid()

    def stacked(label):
        return tuple(
            Word(s, 0.99, Box(c * 40, y, c * 40 + 36, y + 7))
            for s, c, y in [
                ("Classification", 0, 0),
                ("Ore tonnes", 1, 0),
                (label, 2, 0),
                ("Mt", 1, 9),
                ("TREO ppm", 2, 9),
                ("Measured", 0, 22),
                ("12", 1, 22),
                ("450", 2, 22),
            ]
        )

    good = stacked("Grade")
    anchors = set()
    for w in [good, good[::-1]]:
        [d], [m] = analyze(monkeypatch, g, w)
        assert d.anchor.kind == "IMAGE_TABLE" and m.level == "B"
        anchors.add(d.anchor)
    assert len(anchors) == 1
    _, gs = analyze(monkeypatch, g, stacked("HM grade"))
    assert not any(r.level in "AB" for r in gs)


def test_visual_evidence_is_invalidated_by_ocr_header_change(monkeypatch):
    from extraction import document_layout

    monkeypatch.setattr(document_layout, "visual_pages", lambda data, pages: {1})
    words = image_words()
    reader = PriorityReader(
        lambda *_: ConvertedPage(layout(image_grid()), KEY, "good"), lambda *_: words
    )
    result = reader.analyze(DATA, KEY, [TEXT], [])
    forged = (*words[:2], replace(words[2], text="TREO (%)"), *words[3:])
    with pytest.raises(ValueError):
        evaluate_rows(result.recovery, [TEXT], UNITS, [], {1: forged})


def test_missing_grid_value_cannot_disappear_into_a_grade_b_absence(monkeypatch):
    source = image_grid()
    t = replace(
        source,
        cells=tuple(replace(c, text="") if c.row == 1 and c.col == 2 else c for c in source.cells),
    )
    [d], [g] = analyze(monkeypatch, t, image_words())
    assert d.anchor.kind == "IMAGE_TABLE" and d.context.kind == "MINERAL_RESOURCE"
    assert g.level == "C" and not g.publishable
    assert "INCOMPLETE_COLUMN_INVENTORY" in g.reasons


def test_header_roles_ambiguity_or_multiple_units_cannot_earn_b(monkeypatch):
    words = image_words()
    for alternative in ("TREO (ppm) (%)", "TREO/HM ppm", "TREO + Sc2O3 ppm", "TREO"):
        w = (*words[:2], replace(words[2], text=alternative), *words[3:])
        _, gs = analyze(monkeypatch, image_grid(), w)
        assert not any(r.level in "AB" for r in gs)


def test_reference_lock_rejects_a_late_image_signature():
    from evaluation.vertify_reader_trial import AU_TRIAL, reference_digest, validate
    from ingestion.intake import read_json

    design = read_json(AU_TRIAL)
    case = next(c for c in design["projects"] if c["image_only_rows"])
    case["image_signatures"] = {
        f"{n:064x}": f"{n + 20:064x}" for n in range(case["image_only_rows"])
    }
    with pytest.raises(ValueError, match="reference"):
        validate(design, replay=False)
    design["reference_sha256"] = reference_digest(design)
    validate(design, replay=False)
    case["image_signatures"]["0" * 64] = "b" * 64
    with pytest.raises(ValueError, match="reference"):
        validate(design, replay=False)


def test_columns_of_aligned_glyphs_need_no_ruled_grid():
    from extraction.visual_screen import tabular

    page = np.full((100, 340), 255, np.uint8)
    for top in (8, 33, 58, 83):
        for left in (25, 135, 255):
            page[top : top + 6, left : left + 25] = 16
    assert tabular(page)
    page[:, 120:200] = 255
    assert not tabular(page)


def test_table_without_a_verified_amount_column_cannot_ignore_ocr_contained(monkeypatch):
    words = (
        *image_words(),
        Word("Contained TREO kt", 0.98, Box(120, 1, 152, 16)),
        Word("5", 0.98, Box(120, 21, 152, 36)),
    )
    _, gs = analyze(monkeypatch, image_grid(), words)
    assert gs and all(g.level not in "AB" for g in gs)


@pytest.mark.parametrize(("amount", "level"), [("5.4", "A"), ("9", "C"), (None, "C")])
def test_image_contained_requires_its_own_corroboration(monkeypatch, amount, level):
    label = "Contained TREO (kt)"
    grid = table((*HEAD, label), [(*VALUES, "5.4")], title=TITLE)
    words = (*image_words(), Word(label, 0.98, Box(120, 1, 152, 16)))
    if amount:
        words += (Word(amount, 0.98, Box(120, 21, 152, 36)),)
    _, [g] = analyze(monkeypatch, grid, words)
    assert g.level == level and not g.publishable


if __name__ == "__main__":
    # Optional local integration check with the existing documents extra and Poppler.
    from extraction.layout_quality import priority_pages
    from extraction.visual_screen import visual_pages
    from ingestion.documents import poppler

    data = mixed_pdf()
    pages = poppler(data)
    assert len(pages) == 5 and not priority_pages(pages)
    assert visual_pages(data, pages) == {1}
    print("Synthetic PDF screen passed (one raster grid, four controls).")
