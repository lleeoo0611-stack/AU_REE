from datetime import UTC, datetime
from hashlib import sha256
from pathlib import Path

import pytest
from pypdf import PdfWriter

from ingestion.registry import Publication, Registry


def sample(**changes):
    return Publication(
        **{
            "provider": "issuer",
            "event_key": "a",
            "source_url": "https://example.org/a.pdf",
            "title": "Report",
            "published_at": datetime(2025, 1, 1, tzinfo=UTC),
            "rights": {
                "basis": "test",
                "license_status": "RESTRICTED",
                "acquire": True,
                "retain": True,
            },
            **changes,
        }
    )


def create_pdf(path: Path, width=10):
    writer = PdfWriter()
    writer.add_blank_page(width=width, height=15)
    writer.write(path)
    return sha256(path.read_bytes()).hexdigest()


def test_t01_t22_same_content_different_rights(tmp_path):
    digest = create_pdf(tmp_path / "a.pdf")
    reg = Registry(tmp_path)
    first = reg.register(tmp_path, "a.pdf", sample())
    assert first == Registry(tmp_path).register(tmp_path, "a.pdf", sample())
    assert first.document.sha256 == digest
    grant = sample().rights.model_dump() | dict(
        license_status="VERIFIED", external_llm_allowed=True
    )
    other = reg.register(tmp_path, "a.pdf", sample(event_key="b", rights=grant))
    assert first.document.document_id == other.document.document_id
    assert first.occurrence_id != other.occurrence_id
    assert len(list((tmp_path / "raw").rglob("*.pdf"))) == 1
    called = []
    with pytest.raises(PermissionError):
        reg.process_external(first.occurrence_id, called.append)
    assert not called
    reg.process_external(other.occurrence_id, called.append)
    assert called == [(tmp_path / "a.pdf").read_bytes()]
    assert len(reg.history("issuer", "a")) == 1
    assert reg.get(first.occurrence_id) == first


def test_tamper(tmp_path):
    digest = create_pdf(tmp_path / "a.pdf")
    reg = Registry(tmp_path)
    with pytest.raises(ValueError, match="checksum"):
        reg.register(tmp_path, "a.pdf", sample(), expected_sha256="0" * 64)
    assert not reg.history("issuer", "a")
    entry = reg.register(tmp_path, "a.pdf", sample(), expected_sha256=digest)
    archived = tmp_path / entry.document.local_path
    archived.write_bytes(b"broken")
    with pytest.raises(ValueError, match="checksum"):
        reg.register(tmp_path, "a.pdf", sample())
    assert archived.read_bytes() == b"broken"


def test_cannot_change_fact_by_replay(tmp_path):
    create_pdf(tmp_path / "a.pdf")
    reg = Registry(tmp_path)
    first = reg.register(tmp_path, "a.pdf", sample())
    with pytest.raises(ValueError):
        reg.register(tmp_path, "a.pdf", sample(title="other"))
    assert reg.history("issuer", "a") == [first]


def test_revision_chain(tmp_path):
    reg = Registry(tmp_path)
    create_pdf(tmp_path / "old.pdf")
    create_pdf(tmp_path / "new.pdf", 11)
    old = sample(
        rights=sample().rights.model_dump()
        | dict(license_status="VERIFIED", external_llm_allowed=True)
    )
    first = reg.register(tmp_path, "old.pdf", old)
    new = sample(revision_of=first.occurrence_id, revision_reason="publisher correction")
    second = reg.register(tmp_path, "new.pdf", new)
    assert second.revision == 2
    assert reg.register(tmp_path, "old.pdf", old) == first
    assert reg.register(tmp_path, "new.pdf", new) == second
    assert reg.history("issuer", "a") == [first, second]
    assert reg.as_of("issuer", "a", first.registered_at) == first
    assert reg.as_of("issuer", "a", second.registered_at) == second
    assert reg.as_of("issuer", "a", datetime(2000, 1, 1, tzinfo=UTC)) is None
    with pytest.raises(ValueError):
        reg.register(tmp_path, "old.pdf", new)
    with pytest.raises(ValueError):
        reg.register(
            tmp_path,
            "old.pdf",
            sample(event_key="b", revision_of=first.occurrence_id, revision_reason="wrong key"),
        )
    with pytest.raises(PermissionError):
        reg.process_external(first.occurrence_id, lambda _: pytest.fail())
    with pytest.raises(ValueError):
        sample(revision_of=first.occurrence_id)


def test_markit_pipeline(tmp_path):
    import httpx

    from ingestion.intake import import_markit
    from ingestion.markit import collect

    key = "001-abc"
    source = tmp_path / "fixture.pdf"
    digest = create_pdf(source)

    def handle(req):
        if "/file/" in req.url.path:
            return httpx.Response(
                200, headers={"Content-Type": "application/pdf"}, content=source.read_bytes()
            )
        return httpx.Response(
            200,
            json={
                "data": {
                    "symbol": "AB",
                    "items": [
                        {"documentKey": key, "headline": "JORC", "date": "2025-02-03T00:00:00Z"}
                    ],
                }
            },
        )

    rows = collect(
        ["AB"],
        tmp_path,
        authorized=True,
        transport=httpx.MockTransport(handle),
        pause=lambda _: None,
    )
    reg = Registry(tmp_path)
    row = rows[0]
    permissions = {"AB/" + key: sample().rights}
    with pytest.raises(PermissionError):
        import_markit(reg, tmp_path, row, {})
    with pytest.raises(ValueError):
        import_markit(reg, tmp_path, row | {"sha256": "0" * 64}, permissions)
    receipt = import_markit(reg, tmp_path, row, permissions)
    assert receipt.document.sha256 == digest
    assert receipt.publication.event_key == "AB/" + key
    assert receipt.document.source_url.endswith("/file/" + key)
    with pytest.raises(ValueError):
        import_markit(reg, tmp_path, row | {"status": "REVIEW_REQUIRED"}, permissions)


def test_cli_partial_batch(tmp_path, monkeypatch, capsys):
    import json
    import sqlite3
    import sys

    from ingestion.intake import main

    directory = tmp_path / "dropzone"
    directory.mkdir()
    create_pdf(directory / "good.pdf")
    manifest = tmp_path / "local.json"
    manifest.write_text(
        json.dumps(
            [
                {"filename": name, "publication": sample().model_dump(mode="json")}
                for name in ("missing.pdf", "good.pdf")
            ]
        )
    )
    monkeypatch.setattr(sys, "argv", ["intake", str(manifest), "--root", str(tmp_path)])
    for _ in range(2):
        with pytest.raises(SystemExit) as exc:
            main()
        assert exc.value.code == 1
        error, receipt = map(json.loads, capsys.readouterr().out.splitlines())
        assert error["status"] == "REVIEW_REQUIRED"
        assert receipt["revision"] == 1
    db = sqlite3.connect(tmp_path / "intake.sqlite")
    try:
        assert db.execute("SELECT count(*) FROM intake_failures").fetchone() == (1,)
        assert db.execute("SELECT count(*) FROM document_occurrences").fetchone() == (1,)
    finally:
        db.close()


def test_grant_duplicate_keys(tmp_path):
    from ingestion.intake import read_json

    f = tmp_path / "rights.json"
    f.write_text('{"issuer":{"retain":false,"retain":true}}')
    with pytest.raises(ValueError, match="Duplicate"):
        read_json(f)
