"""Optional CPU engines. Only explicitly provisioned local models are admitted."""

import os
from dataclasses import replace
from hashlib import file_digest
from importlib import import_module
from io import BytesIO
from pathlib import Path
from typing import Any, Literal

from pydantic import TypeAdapter

from ingestion.intake import read_json
from schemas._base import StrictModel

from .ocr_router import Word
from .table_parser import Box, Page

ASSETS = Path(__file__).resolve().parents[2] / "config/extraction_assets.json"
DET = "PP-OCRv5_mobile_det"
REC = "en_PP-OCRv5_mobile_rec"


class Asset(StrictModel):
    revision: str
    files: dict[str, str]


def verify_assets(root: Path, engine: Literal["docling", "paddle"]) -> None:
    manifest = TypeAdapter(dict[str, Asset]).validate_python(read_json(ASSETS))
    names = (
        ("docling-project/docling-layout-heron", "docling-project/docling-models")
        if engine == "docling"
        else (f"PaddlePaddle/{DET}", f"PaddlePaddle/{REC}")
    )
    for name in names:
        directory = root / name.replace("/", "--")
        entry = manifest[name]
        if not entry.files:
            raise ValueError("Empty asset manifest")
        for relative, expected in entry.files.items():
            path = directory / relative
            if not path.resolve().is_relative_to(directory.resolve()):
                raise ValueError("Invalid asset path")
            with path.open("rb") as f:
                if file_digest(f, "sha256").hexdigest() != expected:
                    raise ValueError(f"Model checksum mismatch: {relative}")


class IncompleteLayout(RuntimeError):
    """The engine ran but returned only part of the requested document."""


class DoclingParser:
    def __init__(
        self, root: Path, threads: int = 1, *, match_cells: bool = True, fast: bool = False
    ) -> None:
        verify_assets(root, "docling")
        if fast:
            # Optional files from the same pinned docling-models revision. The
            # ACCURATE manifest and existing layout cache identities stay intact.
            folder = root / "docling-project--docling-models/model_artifacts/tableformer/fast"
            for name, digest in {
                "tm_config.json": "dca6762508dddfae6d57d6cb4ef822c6000119dff0f3b6489db7413118c2622a",
                "tableformer_fast.safetensors": "3119563aab5a7c96fda4d621119b63fd8806272b86c30936d15507616422f718",
            }.items():
                asset = folder / name
                if not asset.resolve().is_relative_to(root.resolve()):
                    raise ValueError("Invalid asset path")
                with asset.open("rb") as f:
                    if file_digest(f, "sha256").hexdigest() != digest:
                        raise ValueError("Model checksum mismatch")
        os.environ["HF_HUB_OFFLINE"] = "1"
        dc = import_module("docling.document_converter")
        opts = import_module("docling.datamodel.pipeline_options")
        pdf = import_module("docling.datamodel.base_models").InputFormat.PDF
        accelerator = import_module("docling.datamodel.accelerator_options")
        options = opts.PdfPipelineOptions(
            artifacts_path=root.resolve(),
            do_ocr=False,
            do_table_structure=True,
            table_structure_options=opts.TableStructureOptions(
                mode=opts.TableFormerMode.FAST if fast else opts.TableFormerMode.ACCURATE,
                do_cell_matching=match_cells,
            ),
            accelerator_options=accelerator.AcceleratorOptions(num_threads=threads, device="cpu"),
        )
        self.converter = dc.DocumentConverter(
            format_options={pdf: dc.PdfFormatOption(pipeline_options=options)}
        )

    def convert(self, data: bytes, page_range: tuple[int, int] | None = None) -> dict[str, Any]:
        source = import_module("docling.datamodel.base_models").DocumentStream(
            name="source.pdf", stream=BytesIO(data)
        )
        kwargs = {"page_range": page_range} if page_range else {}
        result = self.converter.convert(source, raises_on_error=False, **kwargs)
        if result.status.value != "success" or result.errors:
            raise IncompleteLayout(f"Docling conversion incomplete: {result.status}")
        export = dict(result.document.export_to_dict())
        if page_range is not None and page_range[0] == page_range[1]:
            export["au_ree_grade"] = result.confidence.low_grade.value
        return export


class PaddleReader:
    def __init__(self, root: Path) -> None:
        verify_assets(root, "paddle")
        os.environ["PADDLE_PDX_DISABLE_MODEL_SOURCE_CHECK"] = "True"
        self.pdfium = import_module("pypdfium2")
        self.model = import_module("paddleocr").PaddleOCR(
            text_detection_model_name=DET,
            text_detection_model_dir=str(root.resolve() / f"PaddlePaddle--{DET}"),
            text_recognition_model_name=REC,
            text_recognition_model_dir=str(root.resolve() / f"PaddlePaddle--{REC}"),
            use_doc_orientation_classify=False,
            use_doc_unwarping=False,
            use_textline_orientation=False,
            device="cpu",
            cpu_threads=1,
            enable_mkldnn=True,
        )

    def read(self, data: bytes, number: int) -> list[Word]:
        if number < 1:
            raise ValueError("One-based PDF page expected")
        scale = 2
        with self.pdfium.PdfDocument(data) as pdf:
            page = pdf[number - 1]
            image = page.render(scale=scale).to_numpy().copy()
        (result,) = self.model.predict(image)
        return [
            Word(text=text, confidence=float(score), box=Box(*(float(x) / scale for x in coords)))
            for text, score, coords in zip(
                result["rec_texts"], result["rec_scores"], result["rec_boxes"], strict=True
            )
        ]


def include_images(data: bytes, pages: tuple[Page, ...]) -> tuple[Page, ...]:
    """Also inspect PDF raster objects: Docling may label an image as an empty table."""
    pdfium = import_module("pypdfium2")
    result = []
    with pdfium.PdfDocument(data) as source:
        for page in pages:
            pdf_page = source[page.number - 1]
            boxes = list(page.pictures)
            for obj in pdf_page.get_objects(filter=[pdfium.raw.FPDF_PAGEOBJ_IMAGE]):
                left, bottom, right, top = obj.get_bounds()
                # Ignore headers and footers such as repeated corporate banners.
                if (
                    left < right
                    and bottom < top
                    and right > 0
                    and top > page.height * 0.15
                    and left < page.width
                    and bottom < page.height * 0.8
                ):
                    boxes.append(Box(left, page.height - top, right, page.height - bottom))
            result.append(replace(page, pictures=tuple(boxes)))
            pdf_page.close()
    return tuple(result)
