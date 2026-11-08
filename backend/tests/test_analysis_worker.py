from datetime import UTC, datetime
from typing import Any, cast
from uuid import UUID, uuid4

from analysis_job_models import AnalysisJobResponse
from analysis_worker import AnalysisWorker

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
