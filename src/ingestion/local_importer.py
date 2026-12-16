"""W2.1. Accept a single file from a trusted local dropzone, never a URL."""

from io import BytesIO
from pathlib import Path
from typing import Literal, Self

from pydantic import model_validator
from pypdf import PdfReader

from schemas._base import StrictModel, Text

MAX_BYTES = 100 * 1024 * 1024


class Rights(StrictModel):
    basis: Text
    license_status: Literal["VERIFIED", "RESTRICTED", "UNKNOWN"]
    acquire: bool
    retain: bool
    external_llm_allowed: bool = False
    redistribute: bool = False

    @model_validator(mode="after")
    def verify_grants(self) -> Self:
        if (self.external_llm_allowed or self.redistribute) and self.license_status != "VERIFIED":
            raise ValueError("External use requires verified rights")
        return self

    def require_local(self) -> None:
        if not (self.acquire and self.retain) or self.license_status == "UNKNOWN":
            raise PermissionError("Confirm acquisition and retention rights before reading")


def read_pdf(directory: Path, filename: str, rights: Rights) -> bytes:
    """Validate the very bytes used for hashing and archiving, including scanned pages."""
    rights.require_local()
    path = directory / filename
    if (
        Path(filename).name != filename
        or path.suffix.lower() != ".pdf"
        or path.is_symlink()
        or not path.is_file()
    ):
        raise ValueError("Expected a regular PDF in the dropzone")
    with path.open("rb") as stream:
        data = stream.read(MAX_BYTES + 1)
    if len(data) > MAX_BYTES or not data.startswith(b"%PDF-") or b"%%EOF" not in data[-2048:]:
        raise ValueError("Invalid or oversized PDF")
    try:
        pdf = PdfReader(BytesIO(data), strict=True)
        if pdf.is_encrypted or not pdf.pages:
            raise ValueError("Encrypted or empty PDF")
        for page in pdf.pages:
            if page.mediabox.width <= 0 or page.mediabox.height <= 0:
                raise ValueError("Invalid PDF page")
    except Exception as exc:
        # Malformed cross-reference tables can raise different parser exceptions.
        raise ValueError("Unreadable PDF") from exc
    return data
