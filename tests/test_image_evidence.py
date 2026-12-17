"""Synthetic independent raster witnesses. No external executable or model in CI."""

from dataclasses import replace
from hashlib import sha256
from subprocess import CompletedProcess

import pytest

from au_ree.tables import main
from extraction import image_evidence as image
from extraction.ocr_router import Word
from extraction.table_parser import Box
from extraction.table_regions import recover

PDF = b"synthetic"
DIGEST = sha256(PDF).hexdigest()
WORDS = tuple(
    Word(t, 0.97, Box(30 * x, 20 * y, 30 * x + 20, 20 * y + 10))
    for y, band in enumerate((("Category", "Tonnes (Mt)", "TREO ppm"), ("Inferred", "7", "1,230")))
    for x, t in enumerate(band)
)


def check(monkeypatch, observed=WORDS[-2:], *, conflict=False):
    result = recover(DIGEST, [""], [], {}, {1: WORDS}, {})
    assert len(result.candidates) == 1
    if conflict:
        result = replace(result, candidates=(replace(result.candidates[0], conflict=True),))

    def render(data, n):
        assert data == PDF and n == 1
        return image.Raster("a" * 64, "b" * 64, "tesseract test", observed)

    monkeypatch.setattr(image, "read_page", render)
    [item] = image.check_images(PDF, result, {1: WORDS})
    assert item.pdf_sha256 == DIGEST and item.page == 1 and not item.publishable
    return item


def test_both_literals_need_two_independent_spatial_matches(monkeypatch):
    item = check(monkeypatch)
    assert item.status == "LITERALS_MATCH" and item.image_sha256 == "a" * 64
    assert item.ore.secondary.text == "7" and item.treo.primary == WORDS[-1]
    assert check(monkeypatch, conflict=True).status == "WITNESS_CONFLICT"


@pytest.mark.parametrize(
    ("observed", "code"),
    [
        ((), "MISSING"),
        ((replace(WORDS[-1], text="1230"),), "DISAGREE"),
        ((replace(WORDS[-1], confidence=0.5),), "LOW_CONFIDENCE"),
        ((replace(WORDS[-1], box=Box(60, 50, 80, 60)),), "MISSING"),
        ((WORDS[-1], WORDS[-1]), "AMBIGUOUS"),
    ],
)
def test_refuse_unreliable_digits(monkeypatch, observed, code):
    item = check(monkeypatch, (WORDS[-2], *observed))
    assert item.status == "IMAGE_UNRESOLVED" and item.treo.status == code


def test_modified_pdf_or_word_cache_is_rejected():
    result = recover(DIGEST, [""], [], {}, {1: WORDS}, {})
    with pytest.raises(ValueError, match="digest"):
        image.check_images(b"modified", result, {1: WORDS})
    with pytest.raises(ValueError, match="word"):
        image.check_images(PDF, result, {1: WORDS[:-1]})
    assert not image.check_images(PDF, recover(DIGEST, [""], [], {}, {}, {}), {})


def test_render_original_page_and_scale(monkeypatch):
    def run(cmd, **kwargs):
        if cmd[0] == "pdftoppm":
            assert (
                kwargs["input"] == PDF
                and cmd[cmd.index("-f") + 1] == cmd[cmd.index("-l") + 1] == "3"
            )
            out = b"P5\n100 200\n255\n" + b"a" * 20000
        elif "--version" in cmd:
            out = b"tesseract test\n"
        else:
            assert kwargs["input"].startswith(b"P5")
            out = b"level\tpage_num\tblock_num\tpar_num\tline_num\tword_num\tleft\ttop\twidth\theight\tconf\ttext\n5\t1\t1\t1\t1\t1\t25\t50\t25\t25\t95\t23\n"
        return CompletedProcess(cmd, 0, out)

    monkeypatch.setattr(image.subprocess, "run", run)
    raster = image.read_page(PDF, 3)
    assert raster.words == (Word("23", 0.95, Box(6, 12, 12, 18)),)
    assert raster.engine == "tesseract test"


def test_require_layout_cache_for_image_check():
    with pytest.raises(SystemExit):
        main(
            [
                "--image-check",
                "--root",
                "r",
                "--rights",
                "p",
                "--report",
                "r",
                "--catalog",
                "c",
                "--output",
                "o",
            ]
        )


def test_tight_glyph_bounds_inside_padded_detection(monkeypatch):
    small = replace(WORDS[-1], box=Box(64, 23, 76, 27))
    assert check(monkeypatch, (WORDS[-2], small)).treo.status == "MATCH"
    edge = replace(small, box=Box(60, 20, 63, 24))
    assert check(monkeypatch, (WORDS[-2], edge)).treo.status == "MISSING"


def test_image_audit_replay_cli_is_private_and_quarantine_is_idempotent(tmp_path, monkeypatch):
    import json

    from au_ree.cli import main as cli
    from extraction.document_layout import LayoutCache
    from test_table_workflow import setup

    args = setup(tmp_path, monkeypatch)
    digest = sha256((tmp_path / "event.pdf").read_bytes()).hexdigest()
    cache = LayoutCache(tmp_path / "cache")
    cache.save_page(
        digest,
        1,
        dict(
            origin=dict(binary_hash=int(digest[-16:], 16)),
            pages={"1": dict(page_no=1, size=dict(width=400, height=400))},
            texts=[],
            pictures=[],
            tables=[],
            au_ree_grade="poor",
        ),
        (),
    )
    cache.save_words(digest, 1, cache.page(digest, 1).checksum, WORDS)
    monkeypatch.setattr(
        image, "read_page", lambda *_: image.Raster("a" * 64, "b" * 64, "engine", WORDS[-2:-1])
    )
    for name in ("first", "replay"):
        folder = tmp_path / name
        cli([*args, str(folder), "--layout-cache", str(cache.root), "--image-check"])
        artifact = folder / "image_evidence.json"
        [item] = json.loads(artifact.read_bytes())[digest]
        assert not item["publishable"] and item["status"] == "IMAGE_UNRESOLVED"
        summary = json.loads((folder / "table_metrics.json").read_bytes())
        assert summary["files"][artifact.name] == sha256(artifact.read_bytes()).hexdigest()
        assert summary["images"] == dict(status=dict(IMAGE_UNRESOLVED=1), published=0)
    reviews = json.loads((tmp_path / "root/review/review_queue.json").read_bytes())
    assert len([r for r in reviews if r["field_name"] == "image_evidence"]) == 1
    assert not list(tmp_path.rglob("*.gpkg"))


def test_five_document_image_regression_is_sanitized_and_reconciles():
    import json
    from pathlib import Path

    output = json.loads(
        (Path(__file__).parent / "evaluation/image_evidence_metrics.json").read_text()
    )
    assert output["use"] == "RESEARCH_ONLY" and output["published"] == 0
    docs = list(output["documents"].values())
    assert len(docs) == 5 and sum(d["pages"] for d in docs) == 372
    assert sum(d["cells"].get("MATCH", 0) for d in docs) == 13
    assert sum(d["rows"].get("LITERALS_MATCH", 0) for d in docs) == 6
    assert all(
        sum(d["rows"].values()) * 2 == sum(d["cells"].values()) >= d["literal_agreement"]
        for d in docs
    )
