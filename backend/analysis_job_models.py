from __future__ import annotations

from datetime import datetime
from typing import Any, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

from card_models import CardAnalysis
from listing_models import ListingDraftResponse

AnalysisJobStatus = Literal["pending", "running", "succeeded", "failed", "cancelled"]
AnalysisJobState = Literal["queued", "running", "completed", "review_required", "failed"]
ReviewStatus = Literal["not_required", "review_required"]
WorkflowName = Literal["identification", "listing_draft"]


class WorkflowError(BaseModel):
    model_config = ConfigDict(extra="forbid")

    code: str = Field(min_length=1, max_length=80)
    message: str = Field(min_length=1, max_length=500)
    retryable: bool = False


class IdentificationWorkflowInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    workflow: Literal["identification"] = "identification"
    source: Literal["upload"] = "upload"


class ListingWorkflowInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    workflow: Literal["listing_draft"] = "listing_draft"
    card_id: UUID


class IdentificationStepOutput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    step: Literal["identification"] = "identification"
    analysis: CardAnalysis
    review_status: ReviewStatus


class ListingStepOutput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    step: Literal["listing_draft"] = "listing_draft"
    card_id: UUID
    draft: ListingDraftResponse
    review_status: ReviewStatus = "not_required"


class AnalysisJobResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: UUID
    owner_id: UUID | None = None
    card_id: UUID | None = None
    input_image_id: UUID | None = None
    request_sha256: str | None = None
    workflow: WorkflowName = "identification"
    status: AnalysisJobStatus
    state: AnalysisJobState = "queued"
    result: IdentificationStepOutput | ListingStepOutput | None = None
    review_status: ReviewStatus = "not_required"
    error: WorkflowError | None = None
    attempt_count: int = Field(ge=0)
    started_at: datetime | None = None
    completed_at: datetime | None = None
    created_at: datetime
    updated_at: datetime

    @classmethod
    def from_database_row(cls, row: object) -> AnalysisJobResponse:
        if not isinstance(row, dict):
            raise ValueError("analysis job row is not an object")
        raw_result = row.get("result")
        result = _parse_result(raw_result)
        error = None
        if row.get("error_code") is not None and row.get("error_message") is not None:
            error_code = str(row["error_code"])
            error = WorkflowError(
                code=error_code,
                message=str(row["error_message"]),
                retryable=error_code
                in {
                    "listing_storage_failed",
                    "provider_failed",
                    "provider_unavailable",
                    "provider_timeout",
                    "worker_failed",
                    "listing_persistence_failed",
                },
            )
        status = row.get("status")
        if status not in {"pending", "running", "succeeded", "failed", "cancelled"}:
            raise ValueError("invalid analysis job status")
        return cls(
            id=UUID(str(row["id"])),
            owner_id=_optional_uuid(row.get("owner_id")),
            card_id=_optional_uuid(row.get("card_id")),
            input_image_id=_optional_uuid(row.get("input_image_id")),
            request_sha256=row.get("request_sha256"),
            workflow=_workflow_from_row(row, result),
            status=status,
            state=_state_from_result(status, result, error),
            result=result,
            review_status=result.review_status if result else "not_required",
            error=error,
            attempt_count=int(row.get("attempt_count") or 0),
            started_at=_database_datetime(row.get("started_at")),
            completed_at=_database_datetime(row.get("completed_at")),
            created_at=_required_database_datetime(row.get("created_at")),
            updated_at=_required_database_datetime(row.get("updated_at")),
        )


def _state_from_result(
    status: AnalysisJobStatus,
    result: IdentificationStepOutput | ListingStepOutput | None,
    error: WorkflowError | None,
) -> AnalysisJobState:
    if status == "pending":
        return "queued"
    if status == "running":
        return "running"
    if status == "failed":
        if error is not None and error.code == "review_required":
            return "review_required"
        return "failed"
    if result is not None and result.review_status == "review_required":
        return "review_required"
    return "completed"


def _database_datetime(value: Any) -> datetime | None:
    if value is None:
        return None
    if isinstance(value, datetime):
        return value
    if isinstance(value, str):
        return datetime.fromisoformat(value.replace("Z", "+00:00"))
    raise ValueError("invalid analysis job timestamp")


def _optional_uuid(value: Any) -> UUID | None:
    if value is None:
        return None
    return UUID(str(value))


def _parse_result(value: object) -> IdentificationStepOutput | ListingStepOutput | None:
    if value is None:
        return None
    if not isinstance(value, dict):
        raise ValueError("invalid analysis job result")
    if value.get("step") == "listing_draft":
        return ListingStepOutput.model_validate(value)
    return IdentificationStepOutput.model_validate(value)


def _workflow_from_row(
    row: dict[str, Any],
    result: IdentificationStepOutput | ListingStepOutput | None,
) -> WorkflowName:
    workflow = row.get("workflow")
    if workflow in {"identification", "listing_draft"}:
        return workflow
    if isinstance(result, ListingStepOutput):
        return "listing_draft"
    return "identification"


def _required_database_datetime(value: Any) -> datetime:
    parsed = _database_datetime(value)
    if parsed is None:
        raise ValueError("missing analysis job timestamp")
    return parsed
