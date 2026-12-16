"""W5 orchestration. Neither models nor manual corrections can approve a row."""

import json
from dataclasses import dataclass
from datetime import UTC, datetime
from hashlib import sha256
from typing import Literal

from pydantic import ValidationError

from ingestion.registry import Receipt
from schemas._base import StrictModel
from validation.review_queue import Review, ReviewQueue
from validation.units import UnitNormalizer

from .llm_mapper import MappingError, Record, Validated, validate_row
from .llm_provider import Candidate, Provider
from .mock_provider import Stage


def _failure(exc: ValueError) -> MappingError:
    if isinstance(exc, MappingError):
        return exc
    if isinstance(exc, ValidationError):
        for error in exc.errors(include_input=False):
            for code in ("MREO_EXCEEDS_TREO", "TREO_SEMANTIC_CONFLICT"):
                if code in error["msg"]:
                    return MappingError(code)
        return MappingError("INVALID_STRUCTURE")
    return MappingError(
        "CUTOFF_MAPPING_ERROR" if str(exc) == "CUTOFF_MAPPING_ERROR" else "INVALID_STRUCTURE"
    )


class Outcome(StrictModel):
    status: Literal["VALIDATED", "REVIEW_REQUIRED", "SKIPPED"]
    result: Validated | None = None


@dataclass
class Workflow:
    provider: Provider
    units: UnitNormalizer
    queue: ReviewQueue

    def process(self, receipt: Receipt, record: Record, page_text: str) -> Outcome:
        """Stage 1 never drops a low-confidence, malformed or unclassified page."""
        self._source(receipt, record)
        if not self.queue.history(record.record_id) and record.cells:
            try:
                route = self.provider.route(receipt, page_text)
            except PermissionError:
                # extract() records the denial without constructing an external client.
                pass
            except ValidationError:
                pass
            except FileNotFoundError:
                raise
            except Exception:
                if self.provider.mode == "mock":
                    raise
                self.hold(receipt, record, "PROVIDER_ERROR")
                return Outcome(status="REVIEW_REQUIRED")
            else:
                if not route.keep and not record.has_resource_signal(page_text):
                    return Outcome(status="SKIPPED")
        result = self.extract(receipt, record)
        return Outcome(status="VALIDATED" if result else "REVIEW_REQUIRED", result=result)

    def hold(self, receipt: Receipt, record: Record, code: str) -> None:
        self.queue.append(
            Review(
                review_id=record.record_id,
                document_id=receipt.document.document_id,
                occurrence_id=receipt.occurrence_id,
                source_hash=self._source(receipt, record),
                page_number=record.page_number,
                field_name="record",
                original_value=None,
                error_code=code,
                review_reason="Routing failure",
            ),
            expected=0,
        )

    def _source(self, receipt: Receipt, record: Record) -> str:
        if (
            record.sha256 != receipt.document.sha256
            or record.context.estimate.document_id != receipt.document.document_id
            or record.context.estimate.published_at != receipt.publication.published_at
        ):
            raise ValueError("SOURCE_CONFLICT")
        return sha256(record.model_dump_json().encode()).hexdigest()

    def _attempt(
        self, receipt: Receipt, record: Record, stage: Stage, *, previous: str | None = None
    ) -> tuple[str | None, Validated | None, MappingError | None]:
        raw = None
        try:
            self.provider.authorize(receipt)
        except PermissionError:
            return None, None, MappingError("LICENSE_RESTRICTED")
        if not record.cells:
            return None, None, MappingError("REPARSE_OR_OCR")
        try:
            prompt = record.prompt()
            if previous:
                prompt["previous_error"] = previous
            try:
                raw = self.provider.request(receipt, stage, json.dumps(prompt, ensure_ascii=False))
            except FileNotFoundError:
                raise
            except Exception:
                if self.provider.mode == "mock":
                    raise
                return None, None, MappingError("PROVIDER_ERROR")
            item = Candidate.model_validate_json(raw)
            model = self.provider.model(stage) if self.provider.mode == "live" else "mock"
            return raw, validate_row(record, item, self.units, model=model), None
        except ValueError as exc:
            return raw, None, _failure(exc)

    def extract(self, receipt: Receipt, record: Record) -> Validated | None:
        source = self._source(receipt, record)
        key = record.record_id
        prior = self.queue.history(key)
        if prior:
            try:
                self.provider.authorize(receipt)
            except PermissionError:
                return None
            if prior[0].source_hash != source or prior[0].occurrence_id != receipt.occurrence_id:
                raise ValueError("SOURCE_CONFLICT")
            last = prior[-1]
            if last.status == "VALIDATED" and last.corrected_value:
                return validate_row(
                    record,
                    Candidate.model_validate_json(last.corrected_value),
                    self.units,
                    model=last.model_id,
                )
            return None

        raw, result, error = self._attempt(receipt, record, "extract")
        if error is None:
            return result
        settings = self.provider.settings
        event = Review(
            review_id=key,
            document_id=receipt.document.document_id,
            occurrence_id=receipt.occurrence_id,
            source_hash=source,
            page_number=record.page_number,
            field_name=error.field,
            original_value=raw,
            error_code=str(error),
            validation_error_pct=error.pct,
            review_reason="Initial validation failed",
            model_id=settings.extraction.model if self.provider.mode == "live" else "mock",
        )
        if (
            not self.queue.append(event, expected=0)
            or str(error) not in settings.escalation.triggers
            or str(error)
            not in {
                "SEMANTIC_AMBIGUITY",
                "MASS_BALANCE_ERROR",
                "HEADER_MAPPING_ERROR",
                "CUTOFF_MAPPING_ERROR",
                "MREO_EXCEEDS_TREO",
                "TREO_SEMANTIC_CONFLICT",
            }
        ):
            return None
        try:
            model = self.provider.model("escalate")
        except ValueError:
            return None
        reservation = event.model_copy(
            update=dict(
                status="ESCALATING",
                escalation_attempts=1,
                review_reason="Retry reserved",
                model_id=model if self.provider.mode == "live" else "mock",
                recorded_at=datetime.now(UTC),
            )
        )
        if not self.queue.append(reservation, expected=1):
            return None
        response, result, error = self._attempt(receipt, record, "escalate", previous=str(error))
        completed = reservation.model_copy(
            update=dict(
                corrected_value=response,
                recorded_at=datetime.now(UTC),
                status="VALIDATED" if result else "REVIEW_REQUIRED",
                error_code=str(error) if error else None,
                field_name=error.field if error else "record",
                validation_error_pct=error.pct if error else None,
                review_reason="Retry revalidated",
            )
        )
        if not self.queue.append(completed, expected=2):
            raise ValueError("Concurrent review")
        return result

    def reimport(
        self, receipt: Receipt, record: Record, correction: Candidate, reason: str
    ) -> Validated | None:
        """Manual edits are local. Never invoke a model or grant approval on reimport."""
        receipt.publication.rights.require_local()
        history = self.queue.history(record.record_id)
        source = self._source(receipt, record)
        if (
            not history
            or history[0].source_hash != source
            or history[0].occurrence_id != receipt.occurrence_id
        ):
            raise ValueError("SOURCE_CONFLICT")
        if not reason.strip():
            raise ValueError("Review reason required")
        result = None
        error = None
        try:
            result = validate_row(record, correction, self.units)
        except ValueError as exc:
            error = _failure(exc)
        raw = correction.model_dump_json()
        last = history[-1]
        if last.reviewed_at and last.corrected_value == raw and last.review_reason == reason:
            return result
        event = Review(
            review_id=record.record_id,
            document_id=receipt.document.document_id,
            occurrence_id=receipt.occurrence_id,
            source_hash=source,
            page_number=record.page_number,
            field_name=error.field if error else history[0].field_name,
            original_value=history[0].original_value,
            corrected_value=raw,
            error_code=str(error) if error else None,
            validation_error_pct=error.pct if error else None,
            status="VALIDATED" if result else "REVIEW_REQUIRED",
            review_reason=reason,
            reviewed_at=datetime.now(UTC),
            escalation_attempts=last.escalation_attempts,
        )
        if not self.queue.append(event, expected=len(history)):
            raise ValueError("Concurrent review")
        return result
