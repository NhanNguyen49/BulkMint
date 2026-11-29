"""Run local HTTP/DB/worker batch regression without an OpenAI request.

Usage: BULKMINT_E2E_MOCK=1 .venv/bin/python scripts/run_mock_batch_e2e.py

The script pauses the existing local worker, runs a test worker with an in-process
deterministic AI service, and resumes the original worker in a finally block.
It requires an empty queue and creates and removes only its own test accounts/data.
"""

from __future__ import annotations

import base64
import hashlib
import io
import json
import os
import re
import secrets
import signal
import subprocess
import sys
import uuid
from collections import defaultdict
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

import httpx
from dotenv import load_dotenv
from PIL import Image

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import analysis_worker  # noqa: E402
from analysis_worker import AnalysisWorker  # noqa: E402
from card_analysis import CardAnalysisError  # noqa: E402
from card_models import CardAnalysis, ConditionAssessment  # noqa: E402
from image_storage import SupabaseImageStorage  # noqa: E402

ROOT = Path(__file__).resolve().parents[2]
load_dotenv(ROOT / "backend" / ".env")


def require_local_environment() -> tuple[str, str, str, str]:
    if os.getenv("BULKMINT_E2E_MOCK") != "1":
        raise RuntimeError("Set BULKMINT_E2E_MOCK=1 to run this test-only command")
    if os.getenv("APP_ENV", "development").strip().lower() == "production":
        raise RuntimeError("Mock batch E2E is forbidden in production")
    supabase_url = os.environ["SUPABASE_URL"].rstrip("/")
    api_url = os.getenv("BULKMINT_E2E_API_URL", "http://127.0.0.1:8001").rstrip("/")
    for name, url in (("Supabase", supabase_url), ("API", api_url)):
        parsed = urlparse(url)
        if parsed.scheme != "http" or parsed.hostname not in {"127.0.0.1", "localhost", "::1"}:
            raise RuntimeError(f"{name} must be a local HTTP service")
    return (
        supabase_url,
        api_url,
        os.environ["SUPABASE_PUBLISHABLE_KEY"],
        os.environ["SUPABASE_SECRET_KEY"],
    )


def real_worker_pid() -> int:
    output = subprocess.check_output(["ps", "-axo", "pid=,command="], text=True)
    matches = []
    for line in output.splitlines():
        pid, _, command = line.strip().partition(" ")
        if re.search(r"(?:^|\s)analysis_worker\.py(?:\s|$)", command):
            matches.append(int(pid))
    if len(matches) != 1:
        raise RuntimeError(
            f"Expected exactly one running real analysis worker; found {len(matches)}"
        )
    return matches[0]


def check(response: httpx.Response, expected: int, label: str) -> dict[str, Any]:
    if response.status_code != expected:
        raise AssertionError(
            f"{label}: expected HTTP {expected}, got {response.status_code}: {response.text[:300]}"
        )
    return response.json()


def box_iou(first: dict[str, Any], second: dict[str, Any]) -> float:
    ax, ay, aw, ah = (int(first[key]) for key in ("x", "y", "width", "height"))
    bx, by, bw, bh = (int(second[key]) for key in ("x", "y", "width", "height"))
    overlap = max(0, min(ax + aw, bx + bw) - max(ax, bx)) * max(
        0, min(ay + ah, by + bh) - max(ay, by)
    )
    return overlap / (aw * ah + bw * bh - overlap) if overlap else 0.0


def crop_bytes(data_uri: str) -> bytes:
    prefix, encoded = data_uri.split(",", 1)
    assert prefix == "data:image/jpeg;base64"
    return base64.b64decode(encoded, validate=True)


class DeterministicAI:
    def __init__(self) -> None:
        self.calls = 0
        self.fail_on_call = 3

    def analyze(self, _image: object) -> CardAnalysis:
        self.calls += 1
        if self.calls == self.fail_on_call:
            raise CardAnalysisError("Deterministic test failure", status_code=422)
        index = self.calls
        review_required = index == 1
        return CardAnalysis(
            detected_game="Unknown" if review_required else "One Piece",
            card_name=f"Mock Card {index:02d}",
            set="Romance Dawn",
            card_number="Unknown" if review_required else f"OP01-{index:03d}",
            rarity="Rare",
            condition_guess="Near Mint",
            condition_confidence="low",
            condition_explanation="Mock front-only corner and edge evidence; verify the back.",
            condition_assessment=ConditionAssessment(
                category="Near Mint",
                confidence="low",
                evidence="Mock front-only corner and edge evidence; verify the back.",
                model_version="mock-local/identification-condition-v2",
                assessed_at=datetime.now(UTC),
            ),
            ebay_title="" if review_required else f"Mock Card {index:02d} OP01-{index:03d}",
            ebay_description="" if review_required else "Mocked review-only identification.",
            identification_status="review_required" if review_required else "unverified",
            validation_warnings=["Review game and number."] if review_required else [],
        )


class Runner:
    def __init__(self) -> None:
        self.supabase_url, self.api_url, self.publishable_key, self.secret_key = (
            require_local_environment()
        )
        self.client = httpx.Client(timeout=30)
        self.admin = {"apikey": self.secret_key, "Authorization": f"Bearer {self.secret_key}"}
        self.user_ids: list[str] = []
        self.tokens: list[str] = []
        self.credentials: dict[str, tuple[str, str]] = {}
        self.card_ids: list[str] = []
        self.job_ids: list[str] = []
        self.run_id = uuid.uuid4()
        self.mock_ai = DeterministicAI()
        self.worker: AnalysisWorker | None = None
        self.results: dict[str, object] = {}
        self.sample_crop: bytes | None = None

    def service_get(self, table: str, params: dict[str, str]) -> list[dict[str, Any]]:
        response = self.client.get(
            f"{self.supabase_url}/rest/v1/{table}", headers=self.admin, params=params
        )
        check(response, 200, f"service read {table}")
        body = response.json()
        assert isinstance(body, list)
        return body

    def counts(self) -> tuple[int, int, int]:
        return (
            len(self.service_get("analysis_jobs", {"select": "id"})),
            len(self.service_get("cards", {"select": "id"})),
            len(self.service_get("card_images", {"select": "id"})),
        )

    def create_user(self, suffix: str) -> str:
        email = f"bulk-mock-e2e-{self.run_id.hex}-{suffix}@example.test"
        password = secrets.token_urlsafe(24)
        self.credentials[suffix] = (email, password)
        body = check(
            self.client.post(
                f"{self.supabase_url}/auth/v1/admin/users",
                headers=self.admin,
                json={"email": email, "password": password, "email_confirm": True},
            ),
            200,
            "create test user",
        )
        self.user_ids.append(str(body["id"]))
        signed_in = check(
            self.client.post(
                f"{self.supabase_url}/auth/v1/token?grant_type=password",
                headers={"apikey": self.publishable_key},
                json={"email": email, "password": password},
            ),
            200,
            "test sign-in",
        )
        token = str(signed_in["access_token"])
        self.tokens.append(token)
        check(self.client.get(f"{self.api_url}/me", headers=self.auth(token)), 200, "backend auth")
        return token

    @staticmethod
    def auth(token: str, key: str | None = None) -> dict[str, str]:
        headers = {"Authorization": f"Bearer {token}"}
        if key is not None:
            headers["Idempotency-Key"] = key
        return headers

    def pending_owned_only(self) -> None:
        active = self.service_get(
            "analysis_jobs",
            {"select": "id,owner_id", "status": "in.(pending,running)"},
        )
        if any(row["owner_id"] != self.user_ids[0] for row in active):
            raise RuntimeError("Another user's job entered the queue; refusing to claim it")

    def claim_one(self) -> None:
        assert self.worker is not None
        self.pending_owned_only()
        if not self.worker.run_once():
            raise AssertionError("Mock worker did not claim a pending job")

    def job(self, token: str, job_id: str) -> dict[str, Any]:
        return check(
            self.client.get(f"{self.api_url}/analysis-jobs/{job_id}", headers=self.auth(token)),
            200,
            "get job",
        )

    def analyze_fixture(self, filename: str, token: str, other_token: str) -> None:
        fixture = ROOT / "backend" / "tests" / "card_detection_dataset" / "regression"
        image = (fixture / "images" / filename).read_bytes()
        annotation = json.loads(
            (fixture / "annotations" / f"{Path(filename).stem}.json").read_text()
        )
        mime = "image/webp" if filename.endswith(".webp") else "image/png"
        uploaded_name = f"Cards (1) カード {filename}"
        detection = check(
            self.client.post(
                f"{self.api_url}/detect-cards",
                headers=self.auth(token),
                files={"file": (uploaded_name, image, mime)},
            ),
            200,
            "detect cards",
        )
        detections = detection["detections"]
        expected = int(annotation["expected_count"])
        actual = int(detection["count"])
        print(f"{filename}: expected={expected}, detected={actual}", flush=True)
        assert actual == expected
        for truth in annotation["cards"]:
            assert max(box_iou(found, truth) for found in detections) >= 0.65
        crops = [crop_bytes(str(item["crop_image"])) for item in detections]
        if self.sample_crop is None:
            self.sample_crop = crops[0]
        for crop in crops:
            with Image.open(io.BytesIO(crop)) as preview:
                assert preview.width >= 100 and preview.height >= 100
                assert 0.45 <= preview.width / preview.height <= 0.95

        upload_id = uuid.uuid4()
        jobs: list[dict[str, Any]] = []
        for index, crop in enumerate(crops):
            key = f"bulk-{upload_id}-{index}"
            job = check(
                self.client.post(
                    f"{self.api_url}/analysis-jobs",
                    headers=self.auth(token, key),
                    files={"file": (f"detected-card-{index}.jpg", crop, "image/jpeg")},
                ),
                201,
                "create crop job",
            )
            self.job_ids.append(str(job["id"]))
            jobs.append(job)
            if index == 0:
                repeated = check(
                    self.client.post(
                        f"{self.api_url}/analysis-jobs",
                        headers=self.auth(token, key),
                        files={"file": ("renamed (1) カード.jpg", crop, "image/jpeg")},
                    ),
                    202,
                    "repeat pending job",
                )
                assert repeated["id"] == job["id"]
                with httpx.Client(timeout=10) as refreshed_client:
                    refreshed = check(
                        refreshed_client.get(
                            f"{self.api_url}/analysis-jobs/{job['id']}",
                            headers=self.auth(token),
                        ),
                        200,
                        "poll after client recreation",
                    )
                    assert refreshed["state"] == "queued"
                assert (
                    self.client.get(
                        f"{self.api_url}/analysis-jobs/{job['id']}",
                        headers=self.auth(other_token),
                    ).status_code
                    == 404
                )

        for _ in jobs:
            self.claim_one()
        final_jobs = [self.job(token, str(job["id"])) for job in jobs]
        failed = [index for index, job in enumerate(final_jobs) if job["status"] == "failed"]
        if self.mock_ai.fail_on_call > 0 and failed:
            assert len(failed) == 1
            index = failed[0]
            old_key = f"bulk-{upload_id}-{index}"
            same_failed = check(
                self.client.post(
                    f"{self.api_url}/analysis-jobs",
                    headers=self.auth(token, old_key),
                    files={"file": (f"detected-card-{index}.jpg", crops[index], "image/jpeg")},
                ),
                200,
                "repeat failed job",
            )
            assert same_failed["id"] == final_jobs[index]["id"]
            retry = check(
                self.client.post(
                    f"{self.api_url}/analysis-jobs",
                    headers=self.auth(token, f"{old_key}-r-{uuid.uuid4()}"),
                    files={"file": (f"detected-card-{index}.jpg", crops[index], "image/jpeg")},
                ),
                201,
                "retry failed crop",
            )
            self.job_ids.append(str(retry["id"]))
            self.claim_one()
            final_jobs[index] = self.job(token, str(retry["id"]))
        assert all(job["status"] == "succeeded" for job in final_jobs)
        assert all(int(job["attempt_count"]) == 1 for job in final_jobs)
        repeated_complete = check(
            self.client.post(
                f"{self.api_url}/analysis-jobs",
                headers=self.auth(token, f"bulk-{upload_id}-0"),
                files={"file": ("renamed (2) カード.jpg", crops[0], "image/jpeg")},
            ),
            200,
            "repeat completed job",
        )
        assert repeated_complete["id"] == final_jobs[0]["id"]

        cards: list[dict[str, Any]] = []
        for index, (job, crop) in enumerate(zip(final_jobs, crops, strict=True)):
            analysis = dict(job["result"]["analysis"])
            if analysis["identification_status"] == "review_required":
                analysis.update(
                    detected_game="One Piece",
                    card_number=f"OP01-{index + 201:03d}",
                    identification_status="unverified",
                    validation_warnings=[],
                    ebay_title="",
                    ebay_description="",
                )
            save_key = f"bulk-save-{upload_id}-{index}"
            saved = check(
                self.client.post(
                    f"{self.api_url}/cards",
                    headers=self.auth(token, save_key),
                    data={"card": json.dumps(analysis)},
                    files={"image": (f"detected-card-{index}.jpg", crop, "image/jpeg")},
                ),
                201,
                "save crop",
            )
            self.card_ids.append(str(saved["id"]))
            cards.append(saved)
            repeated = check(
                self.client.post(
                    f"{self.api_url}/cards",
                    headers=self.auth(token, save_key),
                    data={"card": json.dumps(analysis)},
                    files={"image": (f"detected-card-{index}.jpg", crop, "image/jpeg")},
                ),
                201,
                "repeat save all item",
            )
            assert repeated["id"] == saved["id"]
        assert len({card["id"] for card in cards}) == expected
        assert len(
            self.service_get("cards", {"select": "id", "owner_id": f"eq.{self.user_ids[0]}"})
        ) == len(self.card_ids)
        assert self.client.get(f"{self.api_url}/cards", headers=self.auth(other_token)).json() == []
        images = self.service_get(
            "card_images",
            {"select": "card_id,image_kind,sha256,status", "owner_id": f"eq.{self.user_ids[0]}"},
        )
        by_card: dict[str, list[dict[str, Any]]] = defaultdict(list)
        for row in images:
            if row["card_id"] is not None:
                by_card[str(row["card_id"])].append(row)
        for card, crop in zip(cards, crops, strict=True):
            associated = by_card[str(card["id"])]
            assert len(associated) == 2
            assert any(
                row["image_kind"] == "other" and row["sha256"] == hashlib.sha256(crop).hexdigest()
                for row in associated
            )
            assert all(row["status"] == "active" for row in associated)
        self.results[filename] = {
            "expected": expected,
            "detected": actual,
            "succeeded_jobs": len(final_jobs),
            "saved_cards": len(cards),
            "duplicate_cards": 0,
            "failed_then_retried": len(failed),
        }

    def verify_separate_identical_uploads(self, token: str) -> None:
        assert self.sample_crop is not None
        submitted: list[str] = []
        for _ in range(2):
            upload_id = uuid.uuid4()
            job = check(
                self.client.post(
                    f"{self.api_url}/analysis-jobs",
                    headers=self.auth(token, f"bulk-{upload_id}-0"),
                    files={"file": ("Cards (1) カード.jpg", self.sample_crop, "image/jpeg")},
                ),
                201,
                "separate upload with identical metadata",
            )
            submitted.append(str(job["id"]))
            self.job_ids.append(str(job["id"]))
        assert len(set(submitted)) == 2
        for _ in submitted:
            self.claim_one()
        assert all(self.job(token, job_id)["status"] == "succeeded" for job_id in submitted)
        self.results["identical_metadata"] = {"separate_jobs": len(set(submitted))}

    def cleanup(self) -> None:
        if self.tokens:
            token = self.tokens[0]
            owned_cards = self.service_get(
                "cards", {"select": "id", "owner_id": f"eq.{self.user_ids[0]}"}
            )
            for card_id in [str(row["id"]) for row in owned_cards]:
                response = self.client.delete(
                    f"{self.api_url}/cards/{card_id}", headers=self.auth(token)
                )
                if response.status_code not in {204, 404}:
                    print(f"cleanup warning: card {response.status_code}", file=sys.stderr)
        if self.user_ids:
            owner_id = self.user_ids[0]
            storage = SupabaseImageStorage(
                supabase_url=self.supabase_url, publishable_key=self.secret_key
            )
            try:
                remaining = self.service_get(
                    "card_images",
                    {"select": "id,card_id", "owner_id": f"eq.{owner_id}"},
                )
                for row in remaining:
                    if row["card_id"] is None:
                        storage.delete_analysis_input(
                            owner_id=uuid.UUID(owner_id),
                            image_id=uuid.UUID(str(row["id"])),
                            access_token=self.secret_key,
                        )
            except Exception as error:
                print(f"cleanup warning: input images: {error}", file=sys.stderr)
            response = self.client.delete(
                f"{self.supabase_url}/rest/v1/analysis_jobs",
                headers=self.admin,
                params={"owner_id": f"eq.{owner_id}"},
            )
            if response.status_code != 204:
                print(f"cleanup warning: jobs {response.status_code}", file=sys.stderr)
        for user_id in reversed(self.user_ids):
            response = self.client.delete(
                f"{self.supabase_url}/auth/v1/admin/users/{user_id}", headers=self.admin
            )
            if response.status_code != 200:
                print(f"cleanup warning: user {response.status_code}", file=sys.stderr)

    def run(self) -> None:
        baseline = self.counts()
        if self.service_get("analysis_jobs", {"select": "id", "status": "in.(pending,running)"}):
            raise RuntimeError("The job queue is not empty; refusing to pause the real worker")
        pid = real_worker_pid()
        previous_term_handler = signal.getsignal(signal.SIGTERM)

        def stop_safely(_signum: int, _frame: object) -> None:
            raise KeyboardInterrupt("Mock E2E interrupted; resuming the real worker")

        signal.signal(signal.SIGTERM, stop_safely)
        os.kill(pid, signal.SIGSTOP)
        print(f"real worker paused (PID {pid})", flush=True)
        try:
            owner_token = self.create_user("owner")
            other_token = self.create_user("other")
            os.environ["OPENAI_API_KEY"] = "mock-e2e-never-used"
            setattr(analysis_worker, "get_card_analysis_service", lambda: self.mock_ai)
            self.worker = AnalysisWorker(worker_id=f"mock-e2e-{self.run_id.hex}")
            self.analyze_fixture("real-nine-card.png", owner_token, other_token)
            self.mock_ai.fail_on_call = -1
            self.analyze_fixture("tight-ten-card.webp", owner_token, other_token)
            self.verify_separate_identical_uploads(owner_token)
        finally:
            try:
                self.cleanup()
            finally:
                os.kill(pid, signal.SIGCONT)
                signal.signal(signal.SIGTERM, previous_term_handler)
                print("real worker resumed", flush=True)
        after = self.counts()
        self.client.close()
        assert after == baseline, (
            f"Test data was not fully cleaned: before={baseline}, after={after}"
        )
        print(
            json.dumps(
                {"status": "PASS", "fixtures": self.results, "baseline_restored": True},
                sort_keys=True,
            )
        )


if __name__ == "__main__":
    Runner().run()
