from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Protocol
from uuid import UUID

from analysis_job_models import IdentificationStepOutput
from card_analysis import CardAnalysisError
from card_models import CardAnalysis
from identification_validation import (
    IdentificationReviewRequired,
    require_consistent_identification,
)
from image_storage import CardImageForGeneration
from image_validation import ValidatedImage
from listing_generation import (
    ListingGenerationConfigurationError,
    ListingGenerationError,
)
from listing_models import ListingDraftCreate
from listing_repository import (
    ListingCardContext,
    ListingCardNotFoundError,
    ListingRepositoryConfigurationError,
    ListingRepositoryError,
)
from multi_card_preflight import validate_single_card_image


class IdentificationAnalysis(Protocol):
    def analyze(self, image: ValidatedImage) -> CardAnalysis: ...


class ListingGeneration(Protocol):
    def generate(
        self,
        *,
        card: ListingCardContext,
        image: CardImageForGeneration | None,
    ) -> ListingDraftCreate: ...


class ListingContextRepository(Protocol):
    def get_card_context(
        self,
        *,
        owner_id: UUID,
        access_token: str,
        card_id: UUID,
    ) -> ListingCardContext: ...


class ListingImageProvider(Protocol):
    def get_card_image_for_generation(
        self,
        *,
        owner_id: UUID,
        card_id: UUID,
        access_token: str,
    ) -> CardImageForGeneration | None: ...


@dataclass(frozen=True)
class IdentificationWorkflowRequest:
    image: ValidatedImage


@dataclass(frozen=True)
class ListingWorkflowRequest:
    owner_id: UUID
    access_token: str
    card_id: UUID


@dataclass(frozen=True)
class ListingGenerationOutput:
    card_id: UUID
    draft: ListingDraftCreate


class IdentificationOrchestrator:
    """Small workflow boundary that delegates analysis to the existing service."""

    def __init__(
        self,
        *,
        analysis_service: IdentificationAnalysis,
        preflight: Callable[[ValidatedImage], object] = validate_single_card_image,
    ) -> None:
        self.analysis_service = analysis_service
        self.preflight = preflight

    def identify(self, request: IdentificationWorkflowRequest) -> IdentificationStepOutput:
        self.preflight(request.image)
        analysis = self.analysis_service.analyze(request.image)
        return IdentificationStepOutput(
            analysis=analysis,
            review_status=(
                "review_required"
                if analysis.identification_status == "review_required"
                or analysis.validation_warnings
                else "not_required"
            ),
        )


class OrchestrationError(RuntimeError):
    """Controlled workflow failure safe to expose through the job contract."""

    def __init__(self, code: str, message: str, *, retryable: bool) -> None:
        super().__init__(message)
        self.code = code
        self.retryable = retryable


def run_identification(
    request: IdentificationWorkflowRequest,
    *,
    orchestrator: IdentificationOrchestrator,
) -> IdentificationStepOutput:
    try:
        return orchestrator.identify(request)
    except CardAnalysisError as error:
        raise OrchestrationError(
            _analysis_error_code(error.status_code),
            str(error),
            retryable=error.status_code in {502, 503, 504},
        ) from error
    except (ValueError, TypeError, AttributeError) as error:
        raise OrchestrationError(
            "invalid_workflow_output",
            "The identification workflow returned an invalid result.",
            retryable=False,
        ) from error


def _analysis_error_code(status_code: int) -> str:
    return {
        422: "provider_refused",
        409: "multiple_cards_detected",
        503: "provider_unavailable",
        504: "provider_timeout",
    }.get(status_code, "provider_failed")


class ListingOrchestrator:
    def __init__(
        self,
        *,
        generation_service: ListingGeneration,
        listing_repository: ListingContextRepository,
        image_provider: ListingImageProvider,
    ) -> None:
        self.generation_service = generation_service
        self.listing_repository = listing_repository
        self.image_provider = image_provider

    def generate(self, request: ListingWorkflowRequest) -> ListingGenerationOutput:
        card = self.listing_repository.get_card_context(
            owner_id=request.owner_id,
            access_token=request.access_token,
            card_id=request.card_id,
        )
        require_consistent_identification(card.detected_game, card.card_number)
        image = self.image_provider.get_card_image_for_generation(
            owner_id=request.owner_id,
            card_id=request.card_id,
            access_token=request.access_token,
        )
        draft = self.generation_service.generate(card=card, image=image)
        return ListingGenerationOutput(
            card_id=request.card_id,
            draft=draft.model_copy(
                update={"price_amount": None, "currency": card.currency}
            ),
        )


def run_listing_generation(
    request: ListingWorkflowRequest,
    *,
    orchestrator: ListingOrchestrator,
) -> ListingGenerationOutput:
    try:
        return orchestrator.generate(request)
    except IdentificationReviewRequired as error:
        raise OrchestrationError(
            "review_required", str(error), retryable=False
        ) from error
    except ListingCardNotFoundError as error:
        raise OrchestrationError("card_not_found", "Card not found", retryable=False) from error
    except (
        ListingGenerationConfigurationError,
        ListingRepositoryConfigurationError,
    ) as error:
        raise OrchestrationError(
            "workflow_not_configured", str(error), retryable=False
        ) from error
    except ListingGenerationError as error:
        raise OrchestrationError("provider_failed", str(error), retryable=True) from error
    except ListingRepositoryError as error:
        raise OrchestrationError("listing_storage_failed", str(error), retryable=True) from error
    except ValueError as error:
        raise OrchestrationError(
            "invalid_workflow_output",
            "The listing workflow returned an invalid result.",
            retryable=False,
        ) from error
