from __future__ import annotations

from typing import Annotated
from uuid import UUID

from fastapi import (
    APIRouter,
    Depends,
    File,
    Header,
    HTTPException,
    Response,
    UploadFile,
    status,
)
from fastapi.concurrency import run_in_threadpool

from analysis_job_models import (
    AnalysisJobResponse,
)
from analysis_jobs_repository import (
    AnalysisJobConflictError,
    AnalysisJobNotFoundError,
    AnalysisJobsRepositoryConfigurationError,
    AnalysisJobsRepositoryError,
    get_analysis_jobs_repository,
)
from auth import AuthenticatedUser, get_current_user
from card_analysis import ANALYSIS_PROMPT_VERSION
from card_detector_factory import get_card_detector
from idempotency import identification_request_hash, listing_request_hash
from image_storage import get_image_storage
from image_validation import read_validated_image
from listing_generation import DEFAULT_LISTING_MODEL, LISTING_PROMPT_VERSION
from multi_card_preflight import MultiCardPreflightError, validate_single_card_image

router = APIRouter(prefix="/analysis-jobs", tags=["analysis-jobs"])


def require_matching_request(
    existing: AnalysisJobResponse, *, workflow: str, request_sha256: str
) -> None:
    if existing.workflow != workflow or existing.request_sha256 != request_sha256:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Idempotency key belongs to a different request",
        )


def job_error(error: Exception) -> HTTPException:
    if isinstance(error, AnalysisJobNotFoundError):
        return HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Analysis job not found")
    if isinstance(error, AnalysisJobsRepositoryConfigurationError):
        return HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Analysis job storage is not configured",
        )
    return HTTPException(
        status_code=status.HTTP_502_BAD_GATEWAY,
        detail="Analysis job storage request failed",
    )


@router.post("", response_model=AnalysisJobResponse)
async def create_analysis_job(
    response: Response,
    user: Annotated[AuthenticatedUser, Depends(get_current_user)],
    idempotency_key: Annotated[
        str,
        Header(min_length=1, max_length=200, pattern=r"^[A-Za-z0-9._:-]+$"),
    ],
    file: UploadFile = File(...),
) -> AnalysisJobResponse:
    image = await read_validated_image(file)
    request_sha256 = identification_request_hash(image)
    try:
        repository = get_analysis_jobs_repository()
        existing = repository.get_by_idempotency_key(
            owner_id=user.user_id,
            access_token=user.access_token,
            idempotency_key=idempotency_key,
        )
        if existing is not None:
            require_matching_request(
                existing, workflow="identification", request_sha256=request_sha256
            )
            response.status_code = (
                status.HTTP_202_ACCEPTED
                if existing.status in {"pending", "running"}
                else status.HTTP_200_OK
            )
            return existing

        try:
            await run_in_threadpool(
                validate_single_card_image,
                image,
                detector=get_card_detector(),
            )
        except MultiCardPreflightError as error:
            raise HTTPException(status_code=error.status_code, detail=str(error)) from error

        try:
            job = repository.create_pending(
                owner_id=user.user_id,
                access_token=user.access_token,
                idempotency_key=idempotency_key,
                model="gpt-4.1-mini",
                prompt_version=ANALYSIS_PROMPT_VERSION,
                workflow="identification",
                request_sha256=request_sha256,
            )
        except AnalysisJobConflictError:
            existing = repository.get_by_idempotency_key(
                owner_id=user.user_id,
                access_token=user.access_token,
                idempotency_key=idempotency_key,
            )
            if existing is None:
                raise
            require_matching_request(
                existing, workflow="identification", request_sha256=request_sha256
            )
            response.status_code = (
                status.HTTP_202_ACCEPTED
                if existing.status in {"pending", "running"}
                else status.HTTP_200_OK
            )
            return existing

        response.status_code = status.HTTP_201_CREATED
        try:
            stored = await run_in_threadpool(
                get_image_storage().persist_analysis_input,
                owner_id=user.user_id,
                access_token=user.access_token,
                image=image,
            )
            return repository.update(
                owner_id=user.user_id,
                access_token=user.access_token,
                job_id=job.id,
                values={"input_image_id": str(stored.image_id)},
            )
        except Exception as error:
            try:
                return repository.update(
                    owner_id=user.user_id,
                    access_token=user.access_token,
                    job_id=job.id,
                    values={
                        "status": "failed",
                        "error_code": "input_persistence_failed",
                        "error_message": "Analysis input image persistence failed",
                    },
                )
            except AnalysisJobsRepositoryError:
                raise error
    except (
        AnalysisJobConflictError,
        AnalysisJobNotFoundError,
        AnalysisJobsRepositoryConfigurationError,
        AnalysisJobsRepositoryError,
    ) as error:
        raise job_error(error) from error


@router.get("/{job_id}", response_model=AnalysisJobResponse)
def get_analysis_job(
    job_id: UUID,
    user: Annotated[AuthenticatedUser, Depends(get_current_user)],
) -> AnalysisJobResponse:
    try:
        return get_analysis_jobs_repository().get(
            owner_id=user.user_id,
            access_token=user.access_token,
            job_id=job_id,
        )
    except (
        AnalysisJobNotFoundError,
        AnalysisJobsRepositoryConfigurationError,
        AnalysisJobsRepositoryError,
    ) as error:
        raise job_error(error) from error


@router.post(
    "/listing-drafts/{card_id}",
    response_model=AnalysisJobResponse,
)
async def create_listing_analysis_job(
    card_id: UUID,
    response: Response,
    user: Annotated[AuthenticatedUser, Depends(get_current_user)],
    idempotency_key: Annotated[
        str,
        Header(min_length=1, max_length=200, pattern=r"^[A-Za-z0-9._:-]+$"),
    ],
) -> AnalysisJobResponse:
    request_sha256 = listing_request_hash(card_id)
    try:
        repository = get_analysis_jobs_repository()
        existing = repository.get_by_idempotency_key(
            owner_id=user.user_id,
            access_token=user.access_token,
            idempotency_key=idempotency_key,
        )
        if existing is not None:
            require_matching_request(
                existing, workflow="listing_draft", request_sha256=request_sha256
            )
            response.status_code = (
                status.HTTP_202_ACCEPTED
                if existing.status in {"pending", "running"}
                else status.HTTP_200_OK
            )
            return existing

        try:
            job = repository.create_pending(
                owner_id=user.user_id,
                access_token=user.access_token,
                idempotency_key=idempotency_key,
                model=DEFAULT_LISTING_MODEL,
                prompt_version=LISTING_PROMPT_VERSION,
                workflow="listing_draft",
                request_sha256=request_sha256,
            )
        except AnalysisJobConflictError:
            existing = repository.get_by_idempotency_key(
                owner_id=user.user_id,
                access_token=user.access_token,
                idempotency_key=idempotency_key,
            )
            if existing is None:
                raise
            require_matching_request(
                existing, workflow="listing_draft", request_sha256=request_sha256
            )
            response.status_code = (
                status.HTTP_202_ACCEPTED
                if existing.status in {"pending", "running"}
                else status.HTTP_200_OK
            )
            return existing

        job = repository.update(
            owner_id=user.user_id,
            access_token=user.access_token,
            job_id=job.id,
            values={"card_id": str(card_id)},
        )
        response.status_code = status.HTTP_201_CREATED
        return job
    except (
        AnalysisJobConflictError,
        AnalysisJobNotFoundError,
        AnalysisJobsRepositoryConfigurationError,
        AnalysisJobsRepositoryError,
    ) as error:
        raise job_error(error) from error
