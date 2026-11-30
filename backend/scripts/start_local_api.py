"""Start the local API with the same Supabase configuration as the real worker."""

from __future__ import annotations

import os
import sys
from pathlib import Path

from start_local_analysis_worker import local_worker_environment

BACKEND = Path(__file__).resolve().parents[1]


def main() -> None:
    env = local_worker_environment()
    if sys.argv[1:] == ["--check"]:
        print("Local API configuration ready; no request made")
        return
    os.chdir(BACKEND)
    os.execve(
        sys.executable,
        [sys.executable, "-m", "uvicorn", "main:app", "--host", "127.0.0.1", "--port", "8001"],
        env,
    )


if __name__ == "__main__":
    main()
