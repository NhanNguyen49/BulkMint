"""Run browser batch E2E with local services and an isolated deterministic worker.

Usage from backend:
  BULKMINT_E2E_MOCK=1 BULKMINT_PLAYWRIGHT_MODULE=/path/to/playwright \
    PLAYWRIGHT_BROWSERS_PATH=/path/to/browsers \
    .venv/bin/python scripts/run_mock_browser_e2e.py

The Playwright module and browser may live outside the repository. No real AI
provider is constructed or called. Test accounts and their data are removed.
"""

from __future__ import annotations

import fcntl
import os
import signal
import subprocess
import sys
import threading
import time
from pathlib import Path

from run_mock_batch_e2e import DeterministicAI, Runner, real_worker_pid

import analysis_worker
from analysis_worker import AnalysisWorker
from card_models import CardAnalysis

ROOT = Path(__file__).resolve().parents[2]


class SlowDeterministicAI(DeterministicAI):
    def analyze(self, image: object) -> CardAnalysis:
        time.sleep(1.3)
        return super().analyze(image)


def run_locked() -> None:
    module = os.getenv("BULKMINT_PLAYWRIGHT_MODULE")
    if not module or not Path(module).is_dir():
        raise RuntimeError("Set BULKMINT_PLAYWRIGHT_MODULE to a local Playwright module")
    runner = Runner()
    baseline = runner.counts()
    if runner.service_get("analysis_jobs", {"select": "id", "status": "in.(pending,running)"}):
        raise RuntimeError("The job queue is not empty; refusing to pause the real worker")
    pid = real_worker_pid()
    previous_term_handler = signal.getsignal(signal.SIGTERM)

    def stop_safely(_signum: int, _frame: object) -> None:
        raise KeyboardInterrupt("Browser E2E interrupted; resuming the real worker")

    signal.signal(signal.SIGTERM, stop_safely)
    stopped = threading.Event()
    failures: list[BaseException] = []
    thread: threading.Thread | None = None
    os.kill(pid, signal.SIGSTOP)
    print(f"real worker paused (PID {pid})", flush=True)
    try:
        runner.create_user("owner")
        runner.create_user("other")
        os.environ["OPENAI_API_KEY"] = "mock-browser-e2e-never-used"
        runner.mock_ai = SlowDeterministicAI()
        setattr(analysis_worker, "get_card_analysis_service", lambda: runner.mock_ai)
        runner.worker = AnalysisWorker(worker_id=f"mock-browser-e2e-{runner.run_id.hex}")

        def work() -> None:
            try:
                while not stopped.is_set():
                    runner.pending_owned_only()
                    if not runner.worker or not runner.worker.run_once():
                        stopped.wait(0.3)
            except BaseException as error:
                failures.append(error)
                stopped.set()

        thread = threading.Thread(target=work, daemon=True)
        thread.start()
        env = dict(os.environ)
        env.update(
            BULKMINT_E2E_OWNER_EMAIL=runner.credentials["owner"][0],
            BULKMINT_E2E_OWNER_PASSWORD=runner.credentials["owner"][1],
            BULKMINT_E2E_OTHER_EMAIL=runner.credentials["other"][0],
            BULKMINT_E2E_OTHER_PASSWORD=runner.credentials["other"][1],
            BULKMINT_E2E_FIXTURES=str(
                ROOT / "backend/tests/card_detection_dataset/regression/images"
            ),
            BULKMINT_E2E_SCREENSHOTS=str(ROOT / "frontend/test-artifacts/browser-batch-e2e"),
        )
        subprocess.run(
            ["node", str(ROOT / "frontend/tests/browser-batch-e2e.mjs")],
            env=env,
            check=True,
            timeout=300,
        )
        if failures:
            raise RuntimeError("Mock worker failed") from failures[0]
        owner_cards = runner.service_get(
            "cards", {"select": "id", "owner_id": f"eq.{runner.user_ids[0]}"}
        )
        other_cards = runner.service_get(
            "cards", {"select": "id", "owner_id": f"eq.{runner.user_ids[1]}"}
        )
        assert len(owner_cards) == 19, f"Expected 19 browser-saved cards, got {len(owner_cards)}"
        assert not other_cards, "Other test user saw saved cards"
        print("browser inventory: 19 owner cards, 0 other cards", flush=True)
    finally:
        stopped.set()
        if thread is not None:
            thread.join(timeout=10)
        try:
            runner.cleanup()
        finally:
            os.kill(pid, signal.SIGCONT)
            time.sleep(0.1)
            worker_state = subprocess.check_output(
                ["ps", "-o", "stat=", "-p", str(pid)], text=True
            ).strip()
            if "T" in worker_state:
                os.kill(pid, signal.SIGCONT)
            signal.signal(signal.SIGTERM, previous_term_handler)
            print("real worker resumed", flush=True)
        after = runner.counts()
        runner.client.close()
        if after != baseline:
            print(f"cleanup mismatch: before={baseline}, after={after}", file=sys.stderr)
            raise AssertionError("Browser E2E data was not fully cleaned")
        print("database baseline restored", flush=True)


def main() -> None:
    lock_path = Path("/tmp/bulkmint-mock-browser-e2e.lock")
    with lock_path.open("w") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as error:
            raise RuntimeError("Another mock browser E2E run is active") from error
        run_locked()


if __name__ == "__main__":
    main()
