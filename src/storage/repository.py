"""The sole writer. POSIX lock, same-filesystem staging and atomic replacement."""

import fcntl
import json
import os
import sqlite3
from collections.abc import Iterator
from contextlib import closing, contextmanager, suppress
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import NAMESPACE_URL, UUID, uuid5

from pydantic import ValidationError

from gis.coverage import verified
from graph.networkx_store import NetworkXStore
from graph.queries import ProjectHit, screen
from validation.review_queue import Review, ReviewQueue

from . import geopackage as gpkg
from .approval import ReviewDecision, approved_copy, decisions, machine_decision, verify_decisions
from .migrations import CURRENT, revision
from .schema import initialize
from .snapshot import Snapshot, validate


@dataclass(frozen=True)
class Audit:
    resources: int
    covered: int
    admitted_failures: int | None

    @property
    def coverage(self) -> Decimal | None:
        return Decimal(self.covered) / self.resources if self.resources else None


def _connect(path: Path, *, create: bool = False) -> sqlite3.Connection:
    db = sqlite3.connect(
        path.resolve().as_uri() + ("?mode=rwc" if create else "?mode=ro"), uri=True
    )
    db.row_factory = sqlite3.Row
    db.execute("PRAGMA foreign_keys=ON")
    return db


def _read(path: Path) -> tuple[Snapshot, gpkg.Tables]:
    with closing(_connect(path)) as db:
        s, spatial = gpkg.read(db)
    validate(s)
    return s, spatial


def _project(s: Snapshot, spatial: gpkg.Tables) -> NetworkXStore:
    store = NetworkXStore()
    store.rebuild(s, spatial)
    # Independent relational selection to check the graph path before publication.
    test_limit = Decimal(1000001)
    expected = []
    sid = s.snapshot_id
    for p, row in zip(s.projects, spatial["project_features"], strict=True):
        if str(p.project_id) != row["project_id"]:
            raise ValueError("Feature mapping mismatch")
        if row["dist_port_km"] is not None:
            deps = {h.deposit_id for h in s.hosts if h.project_id == p.project_id}
            versions = [
                v
                for v in s.versions
                if v.estimate.deposit_id in deps
                and v.estimate.estimate_set_id not in s.historical_only
            ]
            hit = screen(
                p.project_id,
                sid,
                versions,
                s.as_of,
                Decimal(row["dist_port_km"]),
                test_limit,
                test_limit,
            )
            if hit:
                expected.append(hit)
    if (
        store.query_projects(
            states=frozenset(p.state for p in s.projects), u_limit=test_limit, th_limit=test_limit
        )
        != expected
    ):
        raise ValueError("Graph query mismatch")
    return store


class Repository:
    def __init__(self, root: Path = Path("data")) -> None:
        self.root = root
        self.path = root / "database" / "ree_master.gpkg"
        self.archive = self.path.parent / "snapshots"
        self.queue = ReviewQueue(root / "review" / "review_queue.json")

    def load(self, snapshot_id: UUID | None = None) -> Snapshot:
        path = self.path
        if snapshot_id is not None:
            archived = self.archive / f"{UUID(str(snapshot_id))}.gpkg"
            if archived.exists():
                path = archived
        s, _ = _read(path)
        if (
            snapshot_id
            and s.snapshot_id != snapshot_id
            and snapshot_id != uuid5(NAMESPACE_URL, "ree:v3.1:" + s.legacy_digest)
        ):
            raise ValueError("Snapshot ID mismatch")
        return s

    def rebuild(self, as_of: datetime | None = None) -> NetworkXStore:
        if as_of is not None and as_of.utcoffset() is None:
            raise ValueError("Timezone required")
        s, spatial = _read(self.path)
        if as_of is not None and s.as_of > as_of:
            candidates = []
            for path in self.archive.glob("*.gpkg"):
                with closing(_connect(path)) as db:
                    at = datetime.fromisoformat(
                        db.execute("SELECT as_of FROM snapshot_metadata").fetchone()[0]
                    )
                    if at <= as_of:
                        candidates.append((at, path))
            if not candidates:
                raise ValueError("No visible spatial snapshot")
            s, spatial = _read(max(candidates)[1])
        return _project(s, spatial)

    def query_projects(
        self,
        *,
        states: frozenset[str] = frozenset({"WA"}),
        u_limit: Decimal,
        th_limit: Decimal,
        as_of: datetime | None = None,
    ) -> list[ProjectHit]:
        return self.rebuild(as_of).query_projects(states=states, u_limit=u_limit, th_limit=th_limit)

    def audit(self, known_failures: frozenset[UUID] = frozenset()) -> Audit:
        with closing(_connect(self.path)) as db:
            s, _ = gpkg.read(db)
            validate(s, self.root)
            records = {UUID(r[0]) for r in db.execute("SELECT resource_id FROM mineral_resources")}
            linked = {
                UUID(r[0])
                for r in db.execute("""SELECT DISTINCT r.resource_id
              FROM mineral_resources r JOIN estimate_sets s USING(estimate_set_id)
              JOIN resource_evidence l USING(resource_id) JOIN evidence e USING(evidence_id)
              JOIN documents d ON e.document_id=d.document_id AND d.document_id=s.document_id""")
            }
            return Audit(
                len(records), len(linked), len(records & known_failures) if known_failures else None
            )

    @contextmanager
    def _lock(self) -> Iterator[None]:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.path.with_suffix(".lock").open("a") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            yield

    def migrate(self) -> bool:
        """Rebuild a legacy edition using the same checked publication path."""
        with self._lock():
            with closing(_connect(self.path)) as db:
                old_version = revision(db)
            s = self.load()
            if old_version == CURRENT:
                return False
            validate(s, self.root)
            self._publish(s, migrating=True)
            return True

    def prior_decisions(self) -> list[ReviewDecision]:
        if not self.path.exists():
            return []
        with closing(_connect(self.path)) as db:
            if revision(db) == 1:
                old_ids = {v.estimate.estimate_set_id for v in self.load().versions}
                return [item for item in decisions(self.root) if item.estimate_set_id in old_ids]
            return [
                ReviewDecision.model_validate_json(r[0])
                for r in db.execute("SELECT payload FROM review_decisions")
            ]

    def publish_verified(self, candidate: Snapshot | bytes, run: Path) -> NetworkXStore:
        return self._accept(candidate, run=run)

    def publish(self, candidate: Snapshot | str | bytes) -> NetworkXStore:
        return self._accept(candidate, run=None)

    def _accept(self, candidate: Snapshot | str | bytes, *, run: Path | None) -> NetworkXStore:
        raw = (
            candidate.model_dump_json().encode()
            if isinstance(candidate, Snapshot)
            else candidate.encode()
            if isinstance(candidate, str)
            else candidate
        )
        digest = sha256(raw).hexdigest()
        self.path.parent.mkdir(parents=True, exist_ok=True)
        s = None
        try:
            s = Snapshot.model_validate_json(raw)
            candidate_hash = s.digest
            if run is not None:
                s = approved_copy(s)
            validate(s, self.root)
            verified(s)
            with self._lock():
                return self._publish(s, run=run, candidate_hash=candidate_hash)
        except (
            ValueError,
            sqlite3.IntegrityError,
            KeyError,
            PermissionError,
            FileNotFoundError,
        ) as exc:
            code = (
                "INVALID_INPUT"
                if isinstance(exc, ValidationError)
                else str(exc).split(":")[0][:100]
            )
            docs = {e.document.document_id for e in s.events} if s else set()
            if isinstance(exc, ValidationError):
                errors = exc.errors(include_input=False)
                if any("evidence_ids" in err["loc"] for err in errors):
                    code = "INSUFFICIENT_EVIDENCE"
                with suppress(ValueError, KeyError, TypeError, AttributeError):
                    for item in json.loads(raw).get("events", []):
                        docs.add(UUID(item["document"]["document_id"]))
            for doc in docs or {uuid5(NAMESPACE_URL, digest)}:
                self.queue.append(
                    Review(
                        review_id=uuid5(doc, digest + code),
                        document_id=doc,
                        source_hash=digest,
                        page_number=None,
                        field_name="snapshot",
                        original_value=None,
                        error_code=code,
                        review_reason="Rejected snapshot before promotion",
                    ),
                    expected=0,
                )
            raise

    def _publish(
        self,
        s: Snapshot,
        *,
        migrating: bool = False,
        run: Path | None = None,
        candidate_hash: str | None = None,
    ) -> NetworkXStore:
        old = self.load() if self.path.exists() else None
        if old:
            s.preserves(old)
        prior = self.prior_decisions()
        known = {d.estimate_set_id for d in prior}
        if run is not None:
            blocked = {d.estimate_set_id for d in decisions(self.root) if d.decision == "REJECTED"}
            for v in s.versions:
                key = v.estimate.estimate_set_id
                if key not in known:
                    if key in blocked:
                        raise ValueError("PREVIOUSLY_REJECTED")
                    log = self.root / "review" / "pipeline.jsonl"
                    if not log.exists():
                        raise ValueError("UNVERIFIED_EXTRACTION")
                    with log.open() as receipts:
                        if not any(
                            row.get("mode") == "live"
                            and row.get("candidate") == candidate_hash
                            and row.get("status") == "VALIDATED"
                            for row in map(json.loads, receipts)
                        ):
                            raise ValueError("UNVERIFIED_EXTRACTION")
                    prior.append(machine_decision(s, v, self.root, run))
        reviews = verify_decisions(s, prior, current=True)
        if old and s.digest == old.digest and not migrating:
            with closing(_connect(self.path)) as db:
                if revision(db) == CURRENT:
                    return self.rebuild()
        with TemporaryDirectory(dir=self.path.parent) as folder:
            path = Path(folder) / self.path.name
            with closing(_connect(path, create=True)) as db, db:
                db.execute("BEGIN IMMEDIATE")
                db.execute("PRAGMA defer_foreign_keys=ON")
                initialize(db, s)
                expected = gpkg.write(db, s, reviews)
                if db.execute("PRAGMA foreign_key_check").fetchone():
                    raise sqlite3.IntegrityError("Unresolved reference")
            stored, spatial = _read(path)
            if s != stored or expected != spatial:
                raise ValueError("Snapshot round-trip mismatch")
            store = _project(stored, spatial)
            if old:
                self.archive.mkdir(exist_ok=True)
                with closing(_connect(self.path)) as previous:
                    old_id = UUID(
                        previous.execute("SELECT snapshot_id FROM snapshot_metadata").fetchone()[0]
                    )
                history = self.archive / f"{old_id}.gpkg"
                if not history.exists():
                    os.link(self.path, history)
                elif _read(history)[0] != old:
                    raise ValueError("Archive conflict")
            os.replace(path, self.path)
            return store
