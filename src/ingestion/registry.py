"""Private, append-only intake ledger. No formal GeoPackage writes."""

import json
import sqlite3
from collections.abc import Callable, Iterator
from contextlib import closing, contextmanager
from datetime import UTC, datetime
from hashlib import file_digest, sha256
from pathlib import Path
from tempfile import NamedTemporaryFile
from typing import Literal, Self, TypeVar
from uuid import NAMESPACE_URL, UUID, uuid5

from pydantic import AwareDatetime, model_validator

from schemas import Document
from schemas._base import StrictModel, Text

from .local_importer import Rights, read_pdf

T = TypeVar("T")


class Publication(StrictModel):
    provider: Text
    event_key: Text
    title: Text
    published_at: AwareDatetime
    source_url: Text
    source_type: Literal["LOCAL_PDF", "LICENSED_PDF", "GOVERNMENT_REPORT"] = "LOCAL_PDF"
    rights: Rights
    revision_of: UUID | None = None
    revision_reason: Text | None = None

    @model_validator(mode="after")
    def revision_pair(self) -> Self:
        if (self.revision_of is None) != (self.revision_reason is None):
            raise ValueError("Specify previous occurrence and reason together")
        return self


class Receipt(StrictModel):
    occurrence_id: UUID
    revision: int
    registered_at: AwareDatetime
    publication: Publication
    document: Document


def content_id(digest: str) -> UUID:
    return uuid5(NAMESPACE_URL, "urn:sha256:" + digest)


class Registry:
    def __init__(self, root: Path):
        self.root = root.resolve()
        self.raw = self.root / "raw" / "pdf"
        self.raw.mkdir(parents=True, exist_ok=True, mode=0o700)
        with self._transaction() as db:
            db.executescript("""
            CREATE TABLE IF NOT EXISTS intake_failures (
                record_hash TEXT NOT NULL,
                first_seen TEXT NOT NULL,
                source_key TEXT NOT NULL,
                reason TEXT NOT NULL,
                PRIMARY KEY(record_hash, reason)
            );
            CREATE TABLE IF NOT EXISTS documents (
                sha256 TEXT PRIMARY KEY NOT NULL,
                document_id TEXT NOT NULL UNIQUE,
                local_path TEXT NOT NULL UNIQUE
            );
            CREATE TABLE IF NOT EXISTS document_occurrences (
                occurrence_id TEXT PRIMARY KEY NOT NULL,
                provider TEXT NOT NULL,
                event_key TEXT NOT NULL,
                sha256 TEXT NOT NULL REFERENCES documents(sha256),
                revision INTEGER NOT NULL CHECK(revision>0),
                receipt TEXT NOT NULL CHECK(json_valid(receipt)),
                UNIQUE(provider,event_key,revision)
            );
            CREATE TABLE IF NOT EXISTS research_sources (
                occurrence_id TEXT NOT NULL REFERENCES document_occurrences(occurrence_id),
                trace_sha256 TEXT NOT NULL,
                trace TEXT NOT NULL CHECK(json_valid(trace)),
                PRIMARY KEY(occurrence_id,trace_sha256)
            );
            CREATE TABLE IF NOT EXISTS research_links (
                occurrence_id TEXT NOT NULL,
                trace_sha256 TEXT NOT NULL,
                project_id TEXT NOT NULL,
                PRIMARY KEY(occurrence_id,trace_sha256,project_id),
                FOREIGN KEY(occurrence_id,trace_sha256)
                    REFERENCES research_sources(occurrence_id,trace_sha256)
            );
            """)

    @contextmanager
    def _transaction(self) -> Iterator[sqlite3.Connection]:
        db = sqlite3.connect(self.root / "intake.sqlite")
        try:
            db.execute("PRAGMA foreign_keys=ON")
            with db:
                yield db
        finally:
            db.close()

    def record_failure(self, record_hash: str, source_key: str, reason: str) -> None:
        """Keep the first rejected manifest entry without copying its payload."""
        with self._transaction() as db:
            db.execute(
                """INSERT INTO intake_failures VALUES (?,?,?,?)
                    ON CONFLICT(record_hash,reason) DO NOTHING""",
                (record_hash, datetime.now(UTC).isoformat(), source_key, reason),
            )

    def _archive(self, data: bytes, digest: str) -> str:
        path = self.raw / f"{digest}.pdf"
        if not path.exists():
            with NamedTemporaryFile(dir=self.raw) as temp:
                temp.write(data)
                temp.flush()
                path.hardlink_to(temp.name)
        if path.is_symlink():
            raise ValueError("Unexpected archive link")
        with path.open("rb") as source:
            if file_digest(source, "sha256").hexdigest() != digest:
                raise ValueError("Archive checksum mismatch")
        return str(path.relative_to(self.root))

    @staticmethod
    def _history(db: sqlite3.Connection, provider: str, event_key: str) -> list[Receipt]:
        rows = db.execute(
            """SELECT receipt FROM document_occurrences
            WHERE provider=? AND event_key=? ORDER BY revision""",
            (provider, event_key),
        )
        return [Receipt.model_validate_json(row[0]) for row in rows]

    def history(self, provider: str, event_key: str) -> list[Receipt]:
        with self._transaction() as db:
            return self._history(db, provider, event_key)

    def get(self, occurrence_id: UUID) -> Receipt:
        with self._transaction() as db:
            row = db.execute(
                "SELECT receipt FROM document_occurrences WHERE occurrence_id=?",
                (str(occurrence_id),),
            ).fetchone()
            if not row:
                raise KeyError(occurrence_id)
            return Receipt.model_validate_json(row[0])

    def register(
        self,
        directory: Path,
        filename: str,
        publication: Publication,
        *,
        expected_sha256: str | None = None,
    ) -> Receipt:
        data = read_pdf(directory, filename, publication.rights)
        digest = sha256(data).hexdigest()
        if expected_sha256 is not None and digest != expected_sha256:
            raise ValueError("Source checksum mismatch")
        provider, key = publication.provider, publication.event_key
        with self._transaction() as db:
            db.execute("BEGIN IMMEDIATE")
            history = self._history(db, provider, key)
            for prior in history:
                if prior.publication == publication and prior.document.sha256 == digest:
                    self._archive(data, digest)
                    return prior
            head = history[-1].occurrence_id if history else None
            if head != publication.revision_of:
                raise ValueError("Explicit revision must reference the current occurrence")
            path = self._archive(data, digest)
            document = Document(
                document_id=content_id(digest),
                sha256=digest,
                local_path=path,
                title=publication.title,
                source_type=publication.source_type,
                source_url=publication.source_url,
                published_at=publication.published_at,
                license_status=publication.rights.license_status,
                external_llm_allowed=publication.rights.external_llm_allowed,
            )
            receipt = Receipt(
                occurrence_id=uuid5(NAMESPACE_URL, publication.model_dump_json() + digest),
                revision=len(history) + 1,
                registered_at=datetime.now(UTC),
                publication=publication,
                document=document,
            )
            db.execute(
                """INSERT INTO documents VALUES (?,?,?)
                          ON CONFLICT(sha256) DO NOTHING""",
                (digest, str(document.document_id), path),
            )
            db.execute(
                "INSERT INTO document_occurrences VALUES (?,?,?,?,?,?)",
                (
                    str(receipt.occurrence_id),
                    provider,
                    key,
                    digest,
                    receipt.revision,
                    receipt.model_dump_json(),
                ),
            )
            return receipt

    def link_research(self, occurrence_id: UUID, project_ids: list[UUID], trace: str) -> None:
        """Keep each provenance snapshot, including sources with no resolved project."""
        key = (str(occurrence_id), sha256(trace.encode()).hexdigest())
        with self._transaction() as db:
            db.execute(
                "INSERT INTO research_sources VALUES (?,?,?) ON CONFLICT DO NOTHING", (*key, trace)
            )
            db.executemany(
                "INSERT INTO research_links VALUES (?,?,?) ON CONFLICT DO NOTHING",
                [(*key, str(pid)) for pid in project_ids],
            )

    def current_research(self) -> list[tuple[Receipt, str, list[UUID]]]:
        with self._transaction() as db:
            return self._research_rows(db)

    @staticmethod
    def research_snapshot(root: Path) -> list[tuple[Receipt, str, list[UUID]]]:
        """Read a closed research index. Never create a ledger or sidecar files."""
        path = (root / "intake.sqlite").resolve(strict=True)
        if not path.is_file() or any(
            path.with_name(path.name + suffix).exists() for suffix in ("-wal", "-shm", "-journal")
        ):
            raise ValueError("A closed research snapshot is required")
        with closing(sqlite3.connect(path.as_uri() + "?mode=ro&immutable=1", uri=True)) as db:
            db.execute("PRAGMA query_only=ON")
            db.execute("PRAGMA temp_store=MEMORY")
            return Registry._research_rows(db)

    @staticmethod
    def _research_rows(db: sqlite3.Connection) -> list[tuple[Receipt, str, list[UUID]]]:
        rows = db.execute("""
            SELECT o.receipt, s.trace,
                json_group_array(l.project_id) FILTER (WHERE l.project_id IS NOT NULL)
            FROM document_occurrences o
            JOIN research_sources s USING(occurrence_id)
            LEFT JOIN research_links l USING(occurrence_id,trace_sha256)
            WHERE NOT EXISTS (
              SELECT 1 FROM document_occurrences v
              WHERE v.provider=o.provider AND v.event_key=o.event_key AND v.revision>o.revision
            )
            GROUP BY o.occurrence_id,s.trace_sha256 ORDER BY o.occurrence_id,s.trace_sha256
        """)
        return [
            (Receipt.model_validate_json(r), t, sorted(UUID(k) for k in json.loads(ids)))
            for r, t, ids in rows
        ]

    def as_of(self, provider: str, event_key: str, at: datetime) -> Receipt | None:
        """Local knowledge time only. Resource selection uses separate effective dates."""
        if at.utcoffset() is None:
            raise ValueError("Timezone required")
        return next(
            (
                item
                for item in reversed(self.history(provider, event_key))
                if item.registered_at <= at and item.publication.published_at <= at
            ),
            None,
        )

    def process_external(self, occurrence_id: UUID, processor: Callable[[bytes], T]) -> T:
        receipt = self.get(occurrence_id)
        pub = receipt.publication
        if (
            not pub.rights.external_llm_allowed
            or self.history(pub.provider, pub.event_key)[-1] != receipt
        ):
            raise PermissionError("External processing denied for this publication")
        data = (self.root / receipt.document.local_path).read_bytes()
        if sha256(data).hexdigest() != receipt.document.sha256:
            raise ValueError("Archive checksum mismatch")
        return processor(data)
