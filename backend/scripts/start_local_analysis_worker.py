"""Start the real analysis worker with local Supabase and the backend vision key.

Run from any directory: backend/.venv/bin/python backend/scripts/start_local_analysis_worker.py
The script prints no credentials and never writes environment files.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path
from urllib.parse import urlparse

from dotenv import dotenv_values

ROOT = Path(__file__).resolve().parents[2]
BACKEND = ROOT / "backend"


def local_worker_environment() -> dict[str, str]:
    values = dotenv_values(BACKEND / ".env")
    vision_key = values.get("OPENAI_API_KEY")
    if not vision_key or not vision_key.strip():
        raise RuntimeError("backend/.env has no usable OPENAI_API_KEY")
    if values.get("APP_ENV", "development") != "development":
        raise RuntimeError("This launcher is for local development only")

    status = json.loads(
        subprocess.check_output(
            ["supabase", "status", "--output", "json"],
            cwd=ROOT,
            stderr=subprocess.DEVNULL,
            text=True,
        )
    )
    url = str(status["API_URL"]).rstrip("/")
    parsed = urlparse(url)
    if parsed.scheme != "http" or parsed.hostname not in {"127.0.0.1", "localhost", "::1"}:
        raise RuntimeError("Supabase CLI did not report a local API URL")
    env = os.environ.copy()
    for key, value in values.items():
        if value is not None:
            env[key] = value
    env.update(
        APP_ENV="development",
        OPENAI_API_KEY=vision_key,
        SUPABASE_URL=url,
        SUPABASE_PUBLISHABLE_KEY=str(status["PUBLISHABLE_KEY"]),
        SUPABASE_SECRET_KEY=str(status["SECRET_KEY"]),
        SUPABASE_JWT_ISSUER=f"{url}/auth/v1",
        SUPABASE_JWKS_URL=f"{url}/auth/v1/.well-known/jwks.json",
        SUPABASE_JWT_AUDIENCE="authenticated",
    )
    env.pop("BULKMINT_E2E_MOCK", None)
    return env


def main() -> None:
    env = local_worker_environment()
    if sys.argv[1:] == ["--check"]:
        print("Local worker configuration ready; vision key present; no request made")
        return
    os.chdir(BACKEND)
    os.execve(
        sys.executable,
        [sys.executable, str(BACKEND / "analysis_worker.py"), *sys.argv[1:]],
        env,
    )


if __name__ == "__main__":
    main()
