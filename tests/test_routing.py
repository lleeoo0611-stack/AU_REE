from dataclasses import replace

import pytest

from extraction.docling_parser import verify_assets
from extraction.ocr_router import Word, apply_ocr, reasons
from extraction.table_parser import Block, Box, Cell, Page, Table

box = Box(0, 0, 300, 200)


def page(text):
    return Page(1, 600, 800, (Block("t", "text", text, box),), (), (), None)


@pytest.mark.parametrize(
    ("raw", "cause"),
    [
        (page(""), "SCAN"),
        (page("Unexpected (cid:73) replacement �"), "GARBLED"),
        (page("Table 2: Resource estimate at 300 ppm"), "MISSING_TABLE"),
        (replace(page("Mineral Resource Estimate as at 2026"), pictures=(box,)), "IMAGE_TABLE"),
        (
            replace(
                page("Estimate with missing grades"),
                tables=(
                    Table(
                        1,
                        "tbl",
                        box,
                        (),
                        (),
                        (Cell(1, 2, 0, 1, "", False, None),),
                        ("TREO (ppm)",),
                        "tbl",
                        None,
                    ),
                ),
            ),
            "MISSING_NUMBERS",
        ),
    ],
)
def test_route(raw, cause):
    assert cause in reasons(raw)


def test_ocr_does_not_overwrite_source_or_invent_empty_text():
    good = page("The company announced results of its exploration drilling.")
    scan = page("")
    calls = []

    def read(n):
        calls.append(n)
        return [Word(text="TREO", confidence=0.95, box=box)]

    result = apply_ocr((scan, replace(good, number=2)), read)
    assert calls == [1] and result[1][0].text == "TREO" and scan.text == ""
    with pytest.raises(ValueError, match="confidence"):
        Word(text="bad", confidence=1.1, box=box)
    assert apply_ocr((scan,), lambda n: []) == {1: ()}


def test_missing_assets_never_trigger_import_or_download(tmp_path):
    with pytest.raises(FileNotFoundError):
        verify_assets(tmp_path, "paddle")
    with pytest.raises(FileNotFoundError):
        verify_assets(tmp_path, "docling")


def test_scan_with_header_and_broken_table_not_classed_as_body():
    p = replace(
        page("Corporate Annual Report 2026 — financial information"),
        pictures=(Box(0, 0, 600, 750),),
    )
    assert "SCAN" in reasons(p)
    t = Table(1, "ref", box, (), (), (), (), "ref", None)
    p = replace(page("Mineral resource estimate for the year"), tables=(t,), pictures=(box,))
    assert {"IMAGE_TABLE", "MISSING_TABLE"} <= set(reasons(p))


def test_corrupt_model_fails_before_import(tmp_path):
    from extraction.docling_parser import DET, PaddleReader

    model = tmp_path / f"PaddlePaddle--{DET}"
    model.mkdir()
    (model / "config.json").write_text("{}")
    with pytest.raises(ValueError, match="checksum"):
        PaddleReader(tmp_path)


def test_low_quality_does_not_mask_model_failure():
    def failed(number):
        raise RuntimeError("failed recognition")

    with pytest.raises(RuntimeError, match="failed recognition"):
        apply_ocr((page(""),), failed)
