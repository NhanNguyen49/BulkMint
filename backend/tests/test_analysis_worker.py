from datetime import UTC, datetime
from io import BytesIO
from typing import Any, cast
from uuid import UUID, uuid4

import pytest
from PIL import Image

import analysis_worker
from analysis_job_models import AnalysisJobResponse
from analysis_worker import AnalysisWorker
from card_analysis import CardAnalysisConfigurationError
from card_models import CardAnalysis
from image_storage import CardImageForGeneration

OWNER_ID = UUID("e5cc2c8c-43a9-47d9-9f79-1dc3be8c9f5d")


def make_job() -> AnalysisJobResponse:
    now = datetime.now(UTC)
    return AnalysisJobResponse(
        id=uuid4(),
        owner_id=OWNER_ID,
        workflow="identification",
        status="running",
        attempt_count=1,
        created_at=now,
        updated_at=now,
    )


class FakeJobs:
    def __init__(self, job: AnalysisJobResponse) -> None:
        self.job = job
        self.updates: list[dict[str, object]] = []

    def update_claimed(
        self, *, job_id: UUID, worker_id: str, values: dict[str, object]
    ) -> AnalysisJobResponse:
        self.updates.append(values)
        return self.job

    def claim_next(self, *, worker_id: str, lease_seconds: int) -> AnalysisJobResponse:
        return self.job


class CrashingWorker(AnalysisWorker):
    def _run_identification(self, job: AnalysisJobResponse) -> None:
        raise RuntimeError("simulated process failure")


def test_retryable_failure_requeues_job_and_clears_lease() -> None:
    worker = AnalysisWorker.__new__(AnalysisWorker)
    worker.worker_id = "test-worker"
    jobs = FakeJobs(make_job())
    worker.jobs = cast(Any, jobs)

    worker._persist_failure(
        jobs.job.id, "provider_timeout", "Provider timed out", retryable=True
    )

    assert jobs.updates == [
        {
            "error_code": "provider_timeout",
            "error_message": "Provider timed out",
            "lease_expires_at": None,
            "status": "pending",
        }
    ]


def test_terminal_failure_is_failed_with_completion_time() -> None:
    worker = AnalysisWorker.__new__(AnalysisWorker)
    worker.worker_id = "test-worker"
    jobs = FakeJobs(make_job())
    worker.jobs = cast(Any, jobs)

    worker._persist_failure(
        jobs.job.id, "input_missing", "Input image is unavailable", retryable=False
    )

    assert jobs.updates[0]["status"] == "failed"
    assert isinstance(jobs.updates[0]["completed_at"], str)


def test_worker_crash_records_retryable_failure_for_lease_recovery() -> None:
    worker = CrashingWorker.__new__(CrashingWorker)
    worker.worker_id = "test-worker"
    jobs = FakeJobs(make_job())
    worker.jobs = cast(Any, jobs)

    assert worker.run_once() is True
    assert jobs.updates[0]["status"] == "pending"
    assert jobs.updates[0]["error_code"] == "worker_failed"


def test_missing_vision_key_fails_once_with_actionable_error(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    job = make_job().model_copy(update={"input_image_id": uuid4()})
    jobs = FakeJobs(job)

    class FakeStorage:
        cleaned = False

        def get_image_by_id(self, **_kwargs: object) -> CardImageForGeneration:
            return CardImageForGeneration(content=b"test-image", content_type="image/jpeg")

        def delete_analysis_input(self, **_kwargs: object) -> None:
            self.cleaned = True

    def unconfigured_service() -> None:
        raise CardAnalysisConfigurationError(
            "Card analysis is not configured.", status_code=503
        )

    storage = FakeStorage()
    monkeypatch.setattr(analysis_worker, "get_card_analysis_service", unconfigured_service)
    worker = AnalysisWorker.__new__(AnalysisWorker)
    worker.worker_id = "test-worker"
    worker.jobs = cast(Any, jobs)
    worker.storage = cast(Any, storage)
    worker.access_token = "test-key"

    assert worker.run_once() is True
    assert jobs.updates[0]["status"] == "failed"
    assert jobs.updates[0]["error_code"] == "provider_unconfigured"
    assert jobs.updates[0]["lease_expires_at"] is None
    assert storage.cleaned is True


def test_worker_completes_identification_with_mocked_ai_and_cleans_input(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    image_output = BytesIO()
    Image.new("RGB", (100, 150), color="white").save(image_output, format="JPEG")
    job = make_job().model_copy(update={"input_image_id": uuid4()})
    jobs = FakeJobs(job)

    class FakeStorage:
        cleaned = False

        def get_image_by_id(self, **_kwargs: object) -> CardImageForGeneration:
            return CardImageForGeneration(
                content=image_output.getvalue(), content_type="image/jpeg"
            )

        def delete_analysis_input(self, **_kwargs: object) -> None:
            self.cleaned = True

    class FakeAI:
        calls = 0

        def analyze(self, _image: object) -> CardAnalysis:
            self.calls += 1
            return CardAnalysis(
                detected_game="One Piece",
                card_name="Monkey D. Luffy",
                set="Romance Dawn",
                card_number="OP01-001",
                rarity="Rare",
                condition_guess="Near Mint",
                ebay_title="Monkey D. Luffy OP01-001",
                ebay_description="Review-only draft.",
            )

    ai = FakeAI()
    storage = FakeStorage()
    monkeypatch.setattr(analysis_worker, "get_card_analysis_service", lambda: ai)
    worker = AnalysisWorker.__new__(AnalysisWorker)
    worker.worker_id = "test-worker"
    worker.jobs = cast(Any, jobs)
    worker.storage = cast(Any, storage)
    worker.access_token = "test-key"

    assert worker.run_once() is True
    assert ai.calls == 1
    assert jobs.updates[0]["status"] == "succeeded"
    assert storage.cleaned is True
