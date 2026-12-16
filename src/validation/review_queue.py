"""Append-only local review history. Reserve a retry durably before attempting inference."""

import fcntl
import os
from datetime import UTC, datetime
from pathlib import Path
from tempfile import NamedTemporaryFile
from typing import Literal
from uuid import UUID

from pydantic import AwareDatetime, Field, TypeAdapter

from schemas._base import StrictModel, Text
from schemas.scalars import Nonnegative


class Review(StrictModel):
    review_id: UUID
    document_id: UUID
    occurrence_id: UUID | None = None
    source_hash: Text
    page_number: int | None = Field(ge=1)
    field_name: Text
    original_value: str | None
    corrected_value: str | None = None
    error_code: Text | None
    validation_error_pct: Nonnegative | None = None
    escalation_attempts: Literal[0, 1] = 0
    status: Literal["REVIEW_REQUIRED", "ESCALATING", "VALIDATED"] = "REVIEW_REQUIRED"
    review_reason: Text
    reviewed_at: AwareDatetime | None = None
    recorded_at: AwareDatetime = Field(default_factory=lambda: datetime.now(UTC))
    model_id: str | None = None


class ReviewQueue:
    def __init__(self, path: Path = Path("data/review/review_queue.json")) -> None:
        self.path = path

    def _read(self) -> list[Review]:
        if not self.path.exists():
            return []
        return TypeAdapter(list[Review]).validate_json(self.path.read_bytes(), strict=True)

    def history(self, review_id: UUID) -> list[Review]:
        return [event for event in self._read() if event.review_id == review_id]

    def append(self, event: Review, *, expected: int) -> bool:
        """Compare and append under a process lock. An interrupted retry stays consumed."""
        root = self.path.parent
        root.mkdir(parents=True, exist_ok=True, mode=0o700)
        with self.path.with_suffix(".lock").open("a") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            events = self._read()
            prior = [r for r in events if r.review_id == event.review_id]
            if len(prior) != expected:
                return False
            if prior:
                if prior[0].source_hash != event.source_hash:
                    raise ValueError("SOURCE_CONFLICT")
                if event.escalation_attempts < prior[-1].escalation_attempts or (
                    event.status == "ESCALATING" and any(r.escalation_attempts for r in prior)
                ):
                    raise ValueError("Retry exhausted")
            events.append(event)
            payload = TypeAdapter(list[Review]).dump_json(events, indent=2)
            with NamedTemporaryFile(dir=root, delete=False) as tmp:
                name = Path(tmp.name)
                try:
                    tmp.write(payload)
                    tmp.flush()
                    os.fsync(tmp.fileno())
                    os.replace(name, self.path)
                finally:
                    name.unlink(missing_ok=True)
        return True
