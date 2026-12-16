"""Run outside pytest, in each provisioned engine environment. Synthetic input only."""

import argparse
import sys
from io import BytesIO
from pathlib import Path

from pypdf import PdfWriter
from pypdf.generic import DecodedStreamObject, DictionaryObject, NameObject, NumberObject

from extraction.docling_parser import DoclingParser, PaddleReader
from extraction.evaluation import key_page
from extraction.ocr_router import reasons
from extraction.table_parser import parse_layout


def deny_network(event, args):
    if event in {"socket.connect", "socket.getaddrinfo", "socket.sendto"}:
        raise PermissionError("Network disabled for model integration")


def document(raster=None):
    writer = PdfWriter()
    page = writer.add_blank_page(width=420, height=300)
    stream = DecodedStreamObject()
    if raster is None:
        font = DictionaryObject(
            {
                NameObject("/Type"): NameObject("/Font"),
                NameObject("/Subtype"): NameObject("/Type1"),
                NameObject("/BaseFont"): NameObject("/Helvetica"),
            }
        )
        page["/Resources"][NameObject("/Font")] = DictionaryObject({NameObject("/F1"): font})
        stream.set_data(
            b"BT /F1 21 Tf 30 230 Td (Mineral Resource Estimate) Tj 0 -48 Td (Indicated 50 Mt at 870 ppm) Tj ET"
        )
    else:
        image = DecodedStreamObject()
        image.update(
            {
                NameObject("/Type"): NameObject("/XObject"),
                NameObject("/Subtype"): NameObject("/Image"),
                NameObject("/Width"): NumberObject(840),
                NameObject("/Height"): NumberObject(600),
                NameObject("/ColorSpace"): NameObject("/DeviceGray"),
                NameObject("/BitsPerComponent"): NumberObject(8),
            }
        )
        image.set_data(raster)
        page["/Resources"][NameObject("/XObject")] = DictionaryObject(
            {NameObject("/Scan"): writer._add_object(image)}
        )
        stream.set_data(b"q 420 0 0 300 0 0 cm /Scan Do Q")
    page[NameObject("/Contents")] = writer._add_object(stream)
    data = BytesIO()
    writer.write(data)
    return data.getvalue()


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--assets", required=True, type=Path)
    parser.add_argument("--stage", required=True, choices=["layout", "ocr"])
    parser.add_argument("--run", required=True, type=Path)
    args = parser.parse_args()
    sys.addaudithook(deny_network)
    import pypdfium2

    from extraction.ocr_router import apply_ocr
    from ingestion.intake import read_json

    args.run.mkdir(exist_ok=True, parents=True)
    out = args.run / "synthetic.json"
    with pypdfium2.PdfDocument(document()) as source:
        bitmap = source[0].render(scale=2, grayscale=True)
        scan = document(bitmap.to_numpy().tobytes())
    if args.stage == "layout":
        import json

        converter = DoclingParser(args.assets)
        (page,) = parse_layout(converter.convert(document()))
        if not key_page(page):
            raise ValueError("Native page lost")
        with out.open("x") as f:
            json.dump(converter.convert(scan), f)
    pages = parse_layout(read_json(out))
    if "SCAN" not in reasons(pages[0]) or key_page(pages[0]):
        raise ValueError("Raster page did not enter fallback")
    if args.stage == "ocr":
        engine = PaddleReader(args.assets)
        result = apply_ocr(pages, lambda n: engine.read(scan, n))
        if not key_page(pages[0], result[1]) or not any("870" in w.text for w in result[1]):
            raise ValueError("OCR did not recover resource and grade")
    print(args.stage, "PASS")


if __name__ == "__main__":
    main()
