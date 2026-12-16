from io import BytesIO

import pytest
from pypdf import PdfWriter

from ingestion.local_importer import Rights, read_pdf


def make_pdf(*, encrypted=False, empty=False):
    writer = PdfWriter()
    if not empty:
        writer.add_blank_page(width=100, height=100)
    if encrypted:
        writer.encrypt("test")
    buf = BytesIO()
    writer.write(buf)
    return buf.getvalue()


LOCAL = Rights(basis="test", license_status="RESTRICTED", acquire=True, retain=True)


def test_read(tmp_path):
    content = make_pdf()
    (tmp_path / "sample.PDF").write_bytes(content)
    assert read_pdf(tmp_path, "sample.PDF", LOCAL) == content


@pytest.mark.parametrize(
    "change", [{"acquire": False}, {"retain": False}, {"license_status": "UNKNOWN"}]
)
def test_deny_before_io(tmp_path, change):
    with pytest.raises(PermissionError):
        read_pdf(tmp_path, "missing.pdf", Rights(**{**LOCAL.model_dump(), **change}))


@pytest.mark.parametrize("flag", ["external_llm_allowed", "redistribute"])
def test_no_implicit_grant(flag):
    with pytest.raises(ValueError):
        Rights(**{**LOCAL.model_dump(), flag: True})


@pytest.mark.parametrize("name", ["../a.pdf", "a.txt", "/a.pdf", "link.pdf", "sub/a.pdf"])
def test_no_escape(tmp_path, name):
    (tmp_path / "a.pdf").write_bytes(make_pdf())
    (tmp_path / "link.pdf").symlink_to("a.pdf")
    with pytest.raises(ValueError):
        read_pdf(tmp_path, name, LOCAL)


@pytest.mark.parametrize(
    "content",
    [
        b"<html>",
        b"%PDF-1.7\n%%EOF",
        make_pdf()[:-10],
        make_pdf(encrypted=True),
        make_pdf(empty=True),
    ],
)
def test_invalid(tmp_path, content):
    (tmp_path / "a.pdf").write_bytes(content)
    with pytest.raises(ValueError):
        read_pdf(tmp_path, "a.pdf", LOCAL)
