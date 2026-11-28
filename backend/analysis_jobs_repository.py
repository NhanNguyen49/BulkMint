from __future__ import annotations

import os
from functools import lru_cache
from uuid import UUID

import httpx
from pydantic import ValidationError

from analysis_job_models import AnalysisJobResponse

ANALYSIS_JOB_COLUMNS = ",".join(
    (
        "id",
        "owner_id",
        "card_id",
        "input_image_id",
        "request_sha256",
        "workflow",
        "status",
        "provider",
        "model",
        "prompt_version",
        "result",
        "error_code",
        "error_message",
        "attempt_count",
        "worker_id",
        "lease_expires_at",
        "started_at",
        "completed_at",
        "created_at",
        "updated_at",
    )
)


class AnalysisJobsRepositoryConfigurationError(RuntimeError):
    pass


class AnalysisJobsRepositoryError(RuntimeError):
    pass


class AnalysisJobConflictError(AnalysisJobsRepositoryError):
    pass


class AnalysisJobNotFoundError(AnalysisJobsRepositoryError):
    pass


class SupabaseAnalysisJobsRepository:
    def __init__(
        self,
        *,
        supabase_url: str,
        publishable_key: str,
        transport: httpx.BaseTransport | None = None,
    ) -> None:
        self.supabase_url = supabase_url.rstrip("/")
        self.publishable_key = publishable_key
        self.transport = transport

    @classmethod
    def from_environment(cls) -> SupabaseAnalysisJobsRepository:
        supabase_url = os.getenv("SUPABASE_URL", "").rstrip("/")
        publishable_key = os.getenv("SUPABASE_PUBLISHABLE_KEY") or os.getenv(
            "SUPABASE_ANON_KEY", ""
        )
        if not supabase_url:
            raise AnalysisJobsRepositoryConfigurationError("SUPABASE_URL is required")
        if not publishable_key:
            raise AnalysisJobsRepositoryConfigurationError(
                "SUPABASE_PUBLISHABLE_KEY or SUPABASE_ANON_KEY is required"
            )
        return cls(supabase_url=supabase_url, publishable_key=publishable_key)

    @classmethod
    def from_worker_environment(cls) -> SupabaseAnalysisJobsRepository:
        supabase_url = os.getenv("SUPABASE_URL", "").rstrip("/")
        secret_key = os.getenv("SUPABASE_SECRET_KEY") or os.getenv(
            "SUPABASE_SERVICE_ROLE_KEY", ""
        )
        if not supabase_url or not secret_key:
            raise AnalysisJobsRepositoryConfigurationError(
                "SUPABASE_URL and SUPABASE_SECRET_KEY or SUPABASE_SERVICE_ROLE_KEY are required"
            )
        return cls(supabase_url=supabase_url, publishable_key=secret_key)

    def get_by_idempotency_key(
        self, *, owner_id: UUID, access_token: str, idempotency_key: str
    ) -> AnalysisJobResponse | None:
        response = self._request(
            "GET",
            "/rest/v1/analysis_jobs",
            access_token=access_token,
            params={
                "select": ANALYSIS_JOB_COLUMNS,
                "owner_id": f"eq.{owner_id}",
                "idempotency_key": f"eq.{idempotency_key}",
                "limit": "1",
            },
        )
        rows = self._parse_rows(response)
        return rows[0] if rows else None

    def create_pending(
        self,
        *,
        owner_id: UUID,
        access_token: str,
        idempotency_key: str,
        model: str,
        prompt_version: str,
        workflow: str = "identification",
        request_sha256: str | None = None,
        card_id: UUID | None = None,
        input_image_id: UUID | None = None,
    ) -> AnalysisJobResponse:
        response = self._request(
            "POST",
            "/rest/v1/analysis_jobs",
            access_token=access_token,
            headers={"Prefer": "return=representation"},
            params={"select": ANALYSIS_JOB_COLUMNS},
            json={
                "owner_id": str(owner_id),
                "workflow": workflow,
                "status": "pending",
                "provider": "openai",
                "model": model,
                "prompt_version": prompt_version,
                "idempotency_key": idempotency_key,
                "request_sha256": request_sha256,
                "card_id": str(card_id) if card_id else None,
                "input_image_id": str(input_image_id) if input_image_id else None,
            },
        )
        rows = self._parse_rows(response)
        if len(rows) != 1:
            raise AnalysisJobsRepositoryError("Supabase did not return one created analysis job")
        return rows[0]

    def claim_next(
        self, *, worker_id: str, lease_seconds: int = 300
    ) -> AnalysisJobResponse | None:
        response = self._request(
            "POST",
            "/rest/v1/rpc/claim_analysis_job",
            access_token=self.publishable_key,
            json={"p_worker_id": worker_id, "p_lease_seconds": lease_seconds},
        )
        try:
            body = response.json()
            if body is None or body == []:
                return None
            if isinstance(body, list):
                if not body:
                    return None
                body = body[0]
            return AnalysisJobResponse.from_database_row(body)
        except (ValueError, TypeError, ValidationError) as error:
            raise AnalysisJobsRepositoryError("Supabase returned an invalid claimed job") from error

    def update_claimed(
        self,
        *,
        job_id: UUID,
        worker_id: str,
        values: dict[str, object],
    ) -> AnalysisJobResponse:
        response = self._request(
            "PATCH",
            "/rest/v1/analysis_jobs",
            access_token=self.publishable_key,
            headers={"Prefer": "return=representation"},
            params={
                "select": ANALYSIS_JOB_COLUMNS,
                "id": f"eq.{job_id}",
                "worker_id": f"eq.{worker_id}",
                "status": "eq.running",
            },
            json=values,
        )
        rows = self._parse_rows(response)
        if not rows:
            raise AnalysisJobNotFoundError("Analysis job lease is no longer owned")
        return rows[0]

    def update(
        self,
        *,
        owner_id: UUID,
        access_token: str,
        job_id: UUID,
        values: dict[str, object],
    ) -> AnalysisJobResponse:
        response = self._request(
            "PATCH",
            "/rest/v1/analysis_jobs",
            access_token=access_token,
            headers={"Prefer": "return=representation"},
            params={
                "select": ANALYSIS_JOB_COLUMNS,
                "id": f"eq.{job_id}",
                "owner_id": f"eq.{owner_id}",
            },
            json=values,
        )
        rows = self._parse_rows(response)
        if not rows:
            raise AnalysisJobNotFoundError("Analysis job not found")
        if len(rows) != 1:
            raise AnalysisJobsRepositoryError("Supabase returned multiple analysis jobs")
        return rows[0]

    def get(
        self, *, owner_id: UUID, access_token: str, job_id: UUID
    ) -> AnalysisJobResponse:
        response = self._request(
            "GET",
            "/rest/v1/analysis_jobs",
            access_token=access_token,
            params={
                "select": ANALYSIS_JOB_COLUMNS,
                "id": f"eq.{job_id}",
                "owner_id": f"eq.{owner_id}",
                "limit": "1",
            },
        )
        rows = self._parse_rows(response)
        if not rows:
            raise AnalysisJobNotFoundError("Analysis job not found")
        return rows[0]

    def _request(
        self,
        method: str,
        path: str,
        *,
        access_token: str,
        headers: dict[str, str] | None = None,
        params: dict[str, str] | None = None,
        json: dict[str, object] | None = None,
    ) -> httpx.Response:
        request_headers = {"apikey": self.publishable_key, **(headers or {})}
        if not access_token.startswith("sb_secret_"):
            request_headers["Authorization"] = f"Bearer {access_token}"
        try:
            with httpx.Client(
                base_url=self.supabase_url,
                timeout=10,
                transport=self.transport,
            ) as client:
                response = client.request(
                    method,
                    path,
                    headers=request_headers,
                    params=params,
                    json=json,
                )
            response.raise_for_status()
        except httpx.HTTPStatusError as error:
            if error.response.status_code == 409:
                raise AnalysisJobConflictError(
                    "Analysis job idempotency key already exists"
                ) from error
            raise AnalysisJobsRepositoryError("Supabase analysis job request failed") from error
        except httpx.HTTPError as error:
            raise AnalysisJobsRepositoryError("Supabase analysis job request failed") from error
        return response

    @staticmethod
    def _parse_rows(response: httpx.Response) -> list[AnalysisJobResponse]:
        try:
            body = response.json()
            if not isinstance(body, list):
                raise ValueError("response is not a list")
            return [AnalysisJobResponse.from_database_row(row) for row in body]
        except (ValueError, ValidationError, TypeError) as error:
            raise AnalysisJobsRepositoryError(
                "Supabase returned an invalid analysis job response"
            ) from error


@lru_cache
def get_analysis_jobs_repository() -> SupabaseAnalysisJobsRepository:
    return SupabaseAnalysisJobsRepository.from_environment()
