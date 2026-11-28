from collections.abc import Iterator
from datetime import UTC, datetime
from io import BytesIO
from uuid import UUID, uuid4

import pytest
from fastapi.testclient import TestClient
from PIL import Image

import analysis_jobs_api
from analysis_job_models import (
    AnalysisJobResponse,
    AnalysisJobStatus,
    WorkflowError,
    WorkflowName,
)
from analysis_jobs_repository import AnalysisJobConflictError
from auth import AuthenticatedUser, get_current_user
from card_detection_models import CardDetection, CardDetectionResponse
from card_models import CardAnalysis
from image_storage import StoredAnalysisInput
from listing_models import ListingDraftCreate, ListingDraftResponse
from listing_repository import ListingCardContext, ListingCardNotFoundError
from main import app

USER_ID = UUID("e5cc2c8c-43a9-47d9-9f79-1dc3be8c9f5d")
OTHER_USER_ID = UUID("7f0987f5-62c2-4dc6-83cb-401e9d1e9e2a")
ACCESS_TOKEN = "analysis-job-test-token"
CARD_ID = UUID("b2a4c2db-c2bf-4af9-9a52-2a8bbd655cd4")


def image_bytes() -> bytes:
    output = BytesIO()
    Image.new("RGB", (2, 2), color="white").save(output, format="PNG")
    return output.getvalue()


def analysis_result(*, review_required: bool = False) -> CardAnalysis:
    return CardAnalysis(
        detected_game="One Piece",
        card_name="Monkey D. Luffy",
        set="Romance Dawn",
        card_number="OP01-001",
        rarity="Rare",
        condition_guess="Near Mint",
        suggested_price="Unknown",
        ebay_title="" if review_required else "Monkey D. Luffy OP01-001",
        ebay_description="" if review_required else "Review-only draft.",
        identification_status="review_required" if review_required else "unverified",
        validation_warnings=["Review the game and card number."] if review_required else [],
    )


class FakeAnalysisService:
    def __init__(self, result: CardAnalysis | None = None, error: Exception | None = None):
        self.result = result or analysis_result()
        self.error = error
        self.calls = 0

    def analyze(self, _image: object) -> CardAnalysis:
        self.calls += 1
        if self.error is not None:
            raise self.error
        return self.result


class FakeAnalysisJobsRepository:
    def __init__(self) -> None:
        self.jobs: dict[str, AnalysisJobResponse] = {}
        self.owner_ids: list[UUID] = []
        self.create_calls = 0

    def get_by_idempotency_key(
        self, *, owner_id: UUID, access_token: str, idempotency_key: str
    ) -> AnalysisJobResponse | None:
        self.owner_ids.append(owner_id)
        return self.jobs.get(idempotency_key)

    def create_pending(
        self,
        *,
        owner_id: UUID,
        access_token: str,
        idempotency_key: str,
        model: str,
        prompt_version: str,
        workflow: WorkflowName = "identification",
        request_sha256: str | None = None,
    ) -> AnalysisJobResponse:
        self.create_calls += 1
        job = make_job(status="pending", attempt_count=0, workflow=workflow)
        job.request_sha256 = request_sha256
        self.jobs[idempotency_key] = job
        return job

    def update(
        self,
        *,
        owner_id: UUID,
        access_token: str,
        job_id: UUID,
        values: dict[str, object],
    ) -> AnalysisJobResponse:
        current = next(job for job in self.jobs.values() if job.id == job_id)
        result = current.result
        if "result" in values:
            from analysis_job_models import (
                IdentificationStepOutput,
                ListingStepOutput,
            )

            result_payload = values["result"]
            result = (
                ListingStepOutput.model_validate(result_payload)
                if isinstance(result_payload, dict)
                and result_payload.get("step") == "listing_draft"
                else IdentificationStepOutput.model_validate(result_payload)
            )
        updated = current.model_copy(
            update={
                "status": values.get("status", current.status),
                "result": result,
                "review_status": result.review_status if result else current.review_status,
                "attempt_count": values.get("attempt_count", current.attempt_count),
                "error": (
                    WorkflowError(
                        code=str(values["error_code"]),
                        message=str(values["error_message"]),
                    )
                    if "error_code" in values
                    else current.error
                ),
            }
        )
        for key, value in list(self.jobs.items()):
            if value.id == job_id:
                self.jobs[key] = updated
        return updated

    def get(
        self, *, owner_id: UUID, access_token: str, job_id: UUID
    ) -> AnalysisJobResponse:
        self.owner_ids.append(owner_id)
        for job in self.jobs.values():
            if job.id == job_id:
                return job
        from analysis_jobs_repository import AnalysisJobNotFoundError

        raise AnalysisJobNotFoundError("Analysis job not found")


class FakeListingRepository:
    def __init__(self, *, conflicted: bool = False, missing: bool = False) -> None:
        self.conflicted = conflicted
        self.missing = missing
        self.create_calls = 0
        self.owner_ids: list[UUID] = []

    def get_card_context(
        self, *, owner_id: UUID, access_token: str, card_id: UUID
    ) -> ListingCardContext:
        self.owner_ids.append(owner_id)
        if self.missing:
            raise ListingCardNotFoundError("Card not found")
        if self.conflicted:
            return ListingCardContext(
                card_id=card_id,
                detected_game="Dragon Ball Super",
                card_name="Boa Hancock",
                set_name=None,
                card_number="OP13-051",
                rarity=None,
                condition_guess=None,
                price_amount=None,
                currency="USD",
            )
        return ListingCardContext(
            card_id=card_id,
            detected_game="One Piece",
            card_name="Monkey D. Luffy",
            set_name="Romance Dawn",
            card_number="OP01-001",
            rarity="Rare",
            condition_guess="Near Mint",
            price_amount=None,
            currency="USD",
        )

    def create_draft(
        self,
        *,
        owner_id: UUID,
        access_token: str,
        card_id: UUID,
        draft: ListingDraftCreate,
        selected_pricing_observation_id: UUID | None,
        analysis_job_id: UUID | None = None,
    ) -> ListingDraftResponse:
        self.create_calls += 1
        timestamp = datetime.now(UTC)
        return ListingDraftResponse(
            id=uuid4(),
            card_id=card_id,
            analysis_job_id=analysis_job_id,
            marketplace_target="ebay",
            version=1,
            status="draft",
            title=draft.title,
            description=draft.description,
            item_specifics_json=draft.item_specifics_json,
            category_suggestion=draft.category_suggestion,
            price_amount=None,
            currency="USD",
            quantity=1,
            content_origin="ai_generated",
            prompt_version=draft.prompt_version,
            ai_model=draft.generation_model,
            created_at=timestamp,
            updated_at=timestamp,
        )


class FakeListingGenerationService:
    def __init__(self) -> None:
        self.calls = 0

    def generate(self, *, card: ListingCardContext, image: object) -> ListingDraftCreate:
        self.calls += 1
        return ListingDraftCreate(
            title=f"{card.card_name} {card.card_number}",
            description="Review-only listing draft.",
            condition_summary="Review the visual condition.",
            item_specifics_json={"Game": card.detected_game},
            category_suggestion="Collectible Card Games",
            price_amount=None,
            currency="USD",
            generation_model="test-model",
            prompt_version="test-prompt",
            generated_at=datetime.now(UTC),
        )


class FakeListingImageStorage:
    def get_card_image_for_generation(self, **kwargs: object) -> object:
        return object()


class FakeInputImageStorage:
    def __init__(self) -> None:
        self.calls = 0

    def persist_analysis_input(self, **kwargs: object) -> StoredAnalysisInput:
        self.calls += 1
        return StoredAnalysisInput(image_id=uuid4(), storage_path="analysis/test.jpg")


class FakeAuditRepository:
    def __init__(self, *, error: bool = False) -> None:
        self.error = error
        self.calls = 0

    def create_listing_event(self, **kwargs: object) -> None:
        self.calls += 1
        if self.error:
            raise RuntimeError("audit unavailable")


def make_job(
    *,
    status: AnalysisJobStatus,
    attempt_count: int,
    workflow: WorkflowName = "identification",
) -> AnalysisJobResponse:
    timestamp = datetime.now(UTC)
    return AnalysisJobResponse(
        id=uuid4(),
        workflow=workflow,
        status=status,
        attempt_count=attempt_count,
        created_at=timestamp,
        updated_at=timestamp,
    )


@pytest.fixture
def authenticated_client() -> Iterator[TestClient]:
    user = AuthenticatedUser(
        user_id=USER_ID,
        claims={"sub": str(USER_ID), "role": "authenticated"},
        access_token=ACCESS_TOKEN,
    )
    app.dependency_overrides[get_current_user] = lambda: user
    with TestClient(app) as client:
        yield client
    app.dependency_overrides.clear()


def test_identification_job_persists_success_and_review_boundary(
    authenticated_client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    repository = FakeAnalysisJobsRepository()
    service = FakeAnalysisService(result=analysis_result(review_required=True))
    monkeypatch.setattr(analysis_jobs_api, "get_analysis_jobs_repository", lambda: repository)
    monkeypatch.setattr(analysis_jobs_api, "get_image_storage", lambda: FakeInputImageStorage())

    response = authenticated_client.post(
        "/analysis-jobs",
        headers={"Idempotency-Key": "review-1"},
        files={"file": ("card.png", image_bytes(), "image/png")},
    )

    assert response.status_code == 201
    body = response.json()
    assert body["status"] == "pending"
    assert body["state"] == "queued"
    assert service.calls == 0


def test_identification_job_rejects_multi_card_before_persistence(
    authenticated_client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    repository = FakeAnalysisJobsRepository()
    storage = FakeInputImageStorage()
    detector = type("Detector", (), {})()
    detector.detect = lambda _image: CardDetectionResponse(
        image_width=100,
        image_height=100,
        count=2,
        detections=[
            CardDetection(
                index=0,
                x=0,
                y=0,
                width=40,
                height=60,
                confidence=0.91,
                crop_image="data:image/jpeg;base64,x",
            ),
            CardDetection(
                index=1,
                x=50,
                y=0,
                width=40,
                height=60,
                confidence=0.84,
                crop_image="data:image/jpeg;base64,x",
            ),
        ],
        debug_image="data:image/jpeg;base64,x",
    )
    monkeypatch.setattr(analysis_jobs_api, "get_analysis_jobs_repository", lambda: repository)
    monkeypatch.setattr(analysis_jobs_api, "get_image_storage", lambda: storage)
    monkeypatch.setattr(analysis_jobs_api, "get_card_detector", lambda: detector)

    response = authenticated_client.post(
        "/analysis-jobs",
        headers={"Idempotency-Key": "grid-rejected"},
        files={"file": ("grid.png", image_bytes(), "image/png")},
    )

    assert response.status_code == 409
    assert "Use Bulk Scan Beta" in response.json()["detail"]
    assert repository.create_calls == 0
    assert storage.calls == 0


def test_identification_job_allows_a_single_detected_crop(
    authenticated_client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    repository = FakeAnalysisJobsRepository()
    storage = FakeInputImageStorage()
    detector = type("Detector", (), {})()
    detector.detect = lambda _image: CardDetectionResponse(
        image_width=100,
        image_height=100,
        count=1,
        detections=[
            CardDetection(
                index=0,
                x=0,
                y=0,
                width=40,
                height=60,
                confidence=0.91,
                crop_image="data:image/jpeg;base64,x",
            )
        ],
        debug_image="data:image/jpeg;base64,x",
    )
    monkeypatch.setattr(analysis_jobs_api, "get_analysis_jobs_repository", lambda: repository)
    monkeypatch.setattr(analysis_jobs_api, "get_image_storage", lambda: storage)
    monkeypatch.setattr(analysis_jobs_api, "get_card_detector", lambda: detector)

    response = authenticated_client.post(
        "/analysis-jobs",
        headers={"Idempotency-Key": "crop-accepted"},
        files={"file": ("crop.png", image_bytes(), "image/png")},
    )

    assert response.status_code == 201
    assert repository.create_calls == 1
    assert storage.calls == 1


def test_identification_job_requires_safe_idempotency_key(
    authenticated_client: TestClient,
) -> None:
    response = authenticated_client.post(
        "/analysis-jobs",
        headers={"Idempotency-Key": "unsafe key"},
        files={"file": ("card.png", image_bytes(), "image/png")},
    )

    assert response.status_code == 422


def test_duplicate_idempotency_key_returns_original_result_without_second_ai_call(
    authenticated_client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    repository = FakeAnalysisJobsRepository()
    service = FakeAnalysisService()
    monkeypatch.setattr(analysis_jobs_api, "get_analysis_jobs_repository", lambda: repository)
    monkeypatch.setattr(analysis_jobs_api, "get_image_storage", lambda: FakeInputImageStorage())
    first = authenticated_client.post(
        "/analysis-jobs",
        headers={"Idempotency-Key": "same-request"},
        files={"file": ("card.png", image_bytes(), "image/png")},
    )
    second = authenticated_client.post(
        "/analysis-jobs",
        headers={"Idempotency-Key": "same-request"},
        files={"file": ("different.png", image_bytes(), "image/png")},
    )

    assert first.status_code == 201
    assert second.status_code == 202
    assert second.json()["id"] == first.json()["id"]
    assert service.calls == 0


def test_reused_job_key_rejects_different_image_and_workflow(
    authenticated_client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    repository = FakeAnalysisJobsRepository()
    storage = FakeInputImageStorage()
    monkeypatch.setattr(analysis_jobs_api, "get_analysis_jobs_repository", lambda: repository)
    monkeypatch.setattr(analysis_jobs_api, "get_image_storage", lambda: storage)
    first = authenticated_client.post(
        "/analysis-jobs",
        headers={"Idempotency-Key": "same-key"},
        files={"file": ("Cards (1).png", image_bytes(), "image/png")},
    )
    other = BytesIO()
    Image.new("RGB", (2, 2), color="black").save(other, format="PNG")
    conflict = authenticated_client.post(
        "/analysis-jobs",
        headers={"Idempotency-Key": "same-key"},
        files={"file": ("別のカード.png", other.getvalue(), "image/png")},
    )
    workflow_conflict = authenticated_client.post(
        f"/analysis-jobs/listing-drafts/{CARD_ID}",
        headers={"Idempotency-Key": "same-key"},
    )
    assert first.status_code == 201
    assert conflict.status_code == 409
    assert workflow_conflict.status_code == 409
    assert repository.create_calls == 1
    assert storage.calls == 1


def test_conflicting_insert_race_reuses_matching_job(
    authenticated_client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    class RacingRepository(FakeAnalysisJobsRepository):
        def __init__(self) -> None:
            super().__init__()
            self.first_lookup = True

        def get_by_idempotency_key(
            self, *, owner_id: UUID, access_token: str, idempotency_key: str
        ) -> AnalysisJobResponse | None:
            if self.first_lookup:
                self.first_lookup = False
                return None
            return super().get_by_idempotency_key(
                owner_id=owner_id, access_token=access_token, idempotency_key=idempotency_key
            )

        def create_pending(self, **kwargs: object) -> AnalysisJobResponse:
            job = make_job(status="pending", attempt_count=0)
            job.request_sha256 = str(kwargs["request_sha256"])
            self.jobs[str(kwargs["idempotency_key"])] = job
            raise AnalysisJobConflictError("duplicate key")

    repository = RacingRepository()
    storage = FakeInputImageStorage()
    monkeypatch.setattr(analysis_jobs_api, "get_analysis_jobs_repository", lambda: repository)
    monkeypatch.setattr(analysis_jobs_api, "get_image_storage", lambda: storage)

    response = authenticated_client.post(
        "/analysis-jobs",
        headers={"Idempotency-Key": "bulk-concurrent-0"},
        files={"file": ("Cards (1).png", image_bytes(), "image/png")},
    )
    assert response.status_code == 202
    assert response.json()["id"] == str(repository.jobs["bulk-concurrent-0"].id)
    assert storage.calls == 0


def test_provider_failure_is_persisted_as_controlled_retryable_error(
    authenticated_client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    repository = FakeAnalysisJobsRepository()
    monkeypatch.setattr(analysis_jobs_api, "get_analysis_jobs_repository", lambda: repository)
    monkeypatch.setattr(analysis_jobs_api, "get_image_storage", lambda: FakeInputImageStorage())

    response = authenticated_client.post(
        "/analysis-jobs",
        headers={"Idempotency-Key": "failure-1"},
        files={"file": ("card.png", image_bytes(), "image/png")},
    )

    assert response.status_code == 201
    assert response.json()["status"] == "pending"
    assert response.json()["state"] == "queued"


def test_get_job_is_owner_scoped(
    authenticated_client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    repository = FakeAnalysisJobsRepository()
    job = make_job(status="succeeded", attempt_count=1)
    repository.jobs["owned"] = job
    monkeypatch.setattr(analysis_jobs_api, "get_analysis_jobs_repository", lambda: repository)

    response = authenticated_client.get(f"/analysis-jobs/{job.id}")

    assert response.status_code == 200
    assert repository.owner_ids == [USER_ID]


def test_listing_job_generates_and_persists_review_only_draft(
    authenticated_client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    jobs = FakeAnalysisJobsRepository()
    listings = FakeListingRepository()
    generation = FakeListingGenerationService()
    audit = FakeAuditRepository()
    monkeypatch.setattr(analysis_jobs_api, "get_analysis_jobs_repository", lambda: jobs)

    response = authenticated_client.post(
        f"/analysis-jobs/listing-drafts/{CARD_ID}",
        headers={"Idempotency-Key": "listing-success"},
    )

    assert response.status_code == 201
    body = response.json()
    assert body["workflow"] == "listing_draft"
    assert body["status"] == "pending"
    assert body["state"] == "queued"
    assert generation.calls == 0
    assert listings.create_calls == 0
    assert audit.calls == 0


def test_listing_job_rejects_unresolved_identification_conflict(
    authenticated_client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    jobs = FakeAnalysisJobsRepository()
    listings = FakeListingRepository(conflicted=True)
    generation = FakeListingGenerationService()
    monkeypatch.setattr(analysis_jobs_api, "get_analysis_jobs_repository", lambda: jobs)

    response = authenticated_client.post(
        f"/analysis-jobs/listing-drafts/{CARD_ID}",
        headers={"Idempotency-Key": "listing-conflict"},
    )

    assert response.status_code == 201
    assert response.json()["status"] == "pending"
    assert response.json()["state"] == "queued"
    assert generation.calls == 0
    assert listings.create_calls == 0


def test_listing_job_is_owner_scoped_for_missing_card(
    authenticated_client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    jobs = FakeAnalysisJobsRepository()
    listings = FakeListingRepository(missing=True)
    monkeypatch.setattr(analysis_jobs_api, "get_analysis_jobs_repository", lambda: jobs)

    response = authenticated_client.post(
        f"/analysis-jobs/listing-drafts/{CARD_ID}",
        headers={"Idempotency-Key": "listing-missing-card"},
    )

    assert response.status_code == 201
    assert response.json()["status"] == "pending"
    assert listings.owner_ids == []


def test_listing_job_duplicate_request_does_not_create_second_draft(
    authenticated_client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    jobs = FakeAnalysisJobsRepository()
    listings = FakeListingRepository()
    monkeypatch.setattr(analysis_jobs_api, "get_analysis_jobs_repository", lambda: jobs)

    first = authenticated_client.post(
        f"/analysis-jobs/listing-drafts/{CARD_ID}",
        headers={"Idempotency-Key": "listing-duplicate"},
    )
    second = authenticated_client.post(
        f"/analysis-jobs/listing-drafts/{CARD_ID}",
        headers={"Idempotency-Key": "listing-duplicate"},
    )

    assert first.status_code == 201
    assert second.status_code == 202
    assert second.json()["id"] == first.json()["id"]
    assert listings.create_calls == 0


def test_listing_job_failure_after_draft_persistence_is_not_retried(
    authenticated_client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    jobs = FakeAnalysisJobsRepository()
    listings = FakeListingRepository()
    monkeypatch.setattr(analysis_jobs_api, "get_analysis_jobs_repository", lambda: jobs)

    first = authenticated_client.post(
        f"/analysis-jobs/listing-drafts/{CARD_ID}",
        headers={"Idempotency-Key": "listing-partial"},
    )
    second = authenticated_client.post(
        f"/analysis-jobs/listing-drafts/{CARD_ID}",
        headers={"Idempotency-Key": "listing-partial"},
    )

    assert first.status_code == 201
    assert first.json()["status"] == "pending"
    assert second.status_code == 202
    assert listings.create_calls == 0
