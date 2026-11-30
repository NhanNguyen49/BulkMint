from __future__ import annotations

import argparse
import hashlib
import logging
import os
import socket
import time
from datetime import UTC, datetime
from uuid import UUID

from dotenv import load_dotenv

from analysis_job_models import AnalysisJobResponse, ListingStepOutput
from analysis_jobs_repository import (
    AnalysisJobNotFoundError,
    SupabaseAnalysisJobsRepository,
)
from audit_repository import get_audit_repository
from card_analysis import CardAnalysisConfigurationError, get_card_analysis_service
from image_storage import SupabaseImageStorage
from image_validation import ImageObject, ValidatedImage
from listing_generation import get_listing_generation_service
from listing_models import ListingDraftResponse
from listing_repository import SupabaseListingRepository
from orchestration import (
    IdentificationOrchestrator,
    IdentificationWorkflowRequest,
    ListingOrchestrator,
    ListingWorkflowRequest,
    OrchestrationError,
    run_identification,
    run_listing_generation,
)

LOGGER = logging.getLogger(__name__)
LEASE_SECONDS = 300

load_dotenv()


class AnalysisWorker:
    def __init__(self, *, worker_id: str | None = None) -> None:
        self.worker_id = worker_id or f"{socket.gethostname()}-{os.getpid()}"
        self.jobs = SupabaseAnalysisJobsRepository.from_worker_environment()
        secret = self.jobs.publishable_key
        url = self.jobs.supabase_url
        self.storage = SupabaseImageStorage(supabase_url=url, publishable_key=secret)
        self.listings = SupabaseListingRepository(supabase_url=url, publishable_key=secret)
        self.access_token = secret

    def run_once(self) -> bool:
        job = self.jobs.claim_next(worker_id=self.worker_id, lease_seconds=LEASE_SECONDS)
        if job is None:
            return False
        try:
            if job.workflow == "identification":
                self._run_identification(job)
            else:
                self._run_listing(job)
        except Exception:
            LOGGER.exception("Unhandled analysis job failure: %s", job.id)
            self._persist_failure(
                job.id, "worker_failed", "Worker failed unexpectedly", retryable=True
            )
        return True

    def _run_identification(self, job: AnalysisJobResponse) -> None:
        job_id = job.id
        owner_id = job.owner_id
        image_id = job.input_image_id
        if owner_id is None or image_id is None:
            self._persist_failure(
                job_id, "input_missing", "Analysis input image is unavailable", retryable=False
            )
            return
        image = self.storage.get_image_by_id(
            owner_id=owner_id, image_id=image_id, access_token=self.access_token
        )
        if image is None:
            self._persist_failure(
                job_id, "input_missing", "Analysis input image is unavailable", retryable=False
            )
            return
        image_object = ImageObject(
            content=image.content,
            content_type=image.content_type,
            extension="jpg",
            byte_size=len(image.content),
            sha256=hashlib.sha256(image.content).hexdigest(),
        )
        try:
            analysis_service = get_card_analysis_service()
        except CardAnalysisConfigurationError as error:
            self._persist_failure(
                job_id, "provider_unconfigured", str(error), retryable=False
            )
            self._cleanup_input(owner_id, image_id)
            return
        try:
            step = run_identification(
                IdentificationWorkflowRequest(
                    image=ValidatedImage(original=image_object, normalized=image_object)
                ),
                orchestrator=IdentificationOrchestrator(
                    analysis_service=analysis_service
                ),
            )
        except OrchestrationError as error:
            self._persist_failure(job_id, error.code, str(error), retryable=error.retryable)
            if not error.retryable:
                self._cleanup_input(owner_id, image_id)
            return
        self._complete(job_id, {"status": "succeeded", "result": step.model_dump(mode="json")})
        self._cleanup_input(owner_id, image_id)

    def _run_listing(self, job: AnalysisJobResponse) -> None:
        if job.owner_id is None or job.card_id is None:
            self._persist_failure(job.id, "card_not_found", "Card not found", retryable=False)
            return
        existing = self.listings.get_draft_by_analysis_job(
            owner_id=job.owner_id,
            access_token=self.access_token,
            analysis_job_id=job.id,
        )
        if existing is not None:
            self._ensure_listing_audit(existing, job.owner_id)
            self._complete(
                job.id,
                {
                    "status": "succeeded",
                    "result": ListingStepOutput(
                        card_id=job.card_id, draft=existing
                    ).model_dump(mode="json"),
                },
            )
            return
        try:
            generated = run_listing_generation(
                ListingWorkflowRequest(
                    owner_id=job.owner_id,
                    access_token=self.access_token,
                    card_id=job.card_id,
                ),
                orchestrator=ListingOrchestrator(
                    generation_service=get_listing_generation_service(),
                    listing_repository=self.listings,
                    image_provider=self.storage,
                ),
            )
            draft = self.listings.create_draft(
                owner_id=job.owner_id,
                access_token=self.access_token,
                card_id=job.card_id,
                draft=generated.draft,
                analysis_job_id=job.id,
            )
            self._ensure_listing_audit(draft, job.owner_id)
        except OrchestrationError as error:
            self._persist_failure(job.id, error.code, str(error), retryable=error.retryable)
            return
        except Exception:
            self._persist_failure(
                job.id,
                "listing_persistence_failed",
                "Listing draft persistence failed",
                retryable=True,
            )
            return
        self._complete(
            job.id,
            {
                "status": "succeeded",
                "result": ListingStepOutput(
                    card_id=job.card_id, draft=draft
                ).model_dump(mode="json"),
            },
        )

    def _ensure_listing_audit(self, draft: ListingDraftResponse, owner_id: UUID) -> None:
        audit = get_audit_repository()
        if audit.listing_event_exists(owner_id=owner_id, draft_id=draft.id):
            return
        audit.create_listing_event(
            owner_id=owner_id,
            actor_id=owner_id,
            action="listing_draft.created",
            draft_id=draft.id,
            old_data=None,
            new_data=draft.model_dump(mode="json"),
        )

    def _persist_failure(self, job_id: UUID, code: str, message: str, *, retryable: bool) -> None:
        values: dict[str, object] = {
            "error_code": code,
            "error_message": message,
            "lease_expires_at": None,
        }
        if retryable:
            values["status"] = "pending"
        else:
            values.update({"status": "failed", "completed_at": datetime.now(UTC).isoformat()})
        try:
            self.jobs.update_claimed(job_id=job_id, worker_id=self.worker_id, values=values)
        except AnalysisJobNotFoundError:
            LOGGER.warning("Lost lease before persisting failure for %s", job_id)

    def _cleanup_input(self, owner_id: UUID, image_id: UUID) -> None:
        try:
            self.storage.delete_analysis_input(
                owner_id=owner_id, image_id=image_id, access_token=self.access_token
            )
        except Exception:
            LOGGER.warning("Unable to clean up analysis input %s", image_id, exc_info=True)

    def _complete(self, job_id: UUID, values: dict[str, object]) -> None:
        values.update({"completed_at": datetime.now(UTC).isoformat(), "lease_expires_at": None})
        try:
            self.jobs.update_claimed(job_id=job_id, worker_id=self.worker_id, values=values)
        except AnalysisJobNotFoundError:
            LOGGER.warning("Lost lease before completing %s", job_id)


def main() -> None:
    parser = argparse.ArgumentParser(description="Run the BulkMint durable analysis worker")
    parser.add_argument("--once", action="store_true", help="Claim and execute one job")
    parser.add_argument("--poll-interval", type=float, default=2.0)
    parser.add_argument("--worker-id", default=None)
    args = parser.parse_args()
    logging.basicConfig(level=os.getenv("LOG_LEVEL", "INFO"))
    worker = AnalysisWorker(worker_id=args.worker_id)
    while True:
        claimed = worker.run_once()
        if args.once:
            return
        if not claimed:
            time.sleep(args.poll_interval)


if __name__ == "__main__":
    main()
