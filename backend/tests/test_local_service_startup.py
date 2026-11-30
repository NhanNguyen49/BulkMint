from __future__ import annotations

import json

import pytest

from scripts import start_local_analysis_worker


def test_local_worker_launcher_replaces_empty_vision_override_and_hosted_supabase(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("OPENAI_API_KEY", "")
    monkeypatch.setenv("SUPABASE_URL", "https://hosted.example.test")
    monkeypatch.setattr(
        start_local_analysis_worker,
        "dotenv_values",
        lambda _path: {
            "APP_ENV": "development",
            "OPENAI_API_KEY": "test-vision-key",
            "JUSTTCG_API_KEY": "test-pricing-key",
            "JUSTTCG_LIVE_ENABLED": "1",
        },
    )
    monkeypatch.setattr(
        start_local_analysis_worker.subprocess,
        "check_output",
        lambda *_args, **_kwargs: json.dumps(
            {
                "API_URL": "http://127.0.0.1:54321",
                "PUBLISHABLE_KEY": "test-publishable",
                "SECRET_KEY": "test-secret",
            }
        ),
    )

    env = start_local_analysis_worker.local_worker_environment()

    assert env["OPENAI_API_KEY"] == "test-vision-key"
    assert env["SUPABASE_URL"] == "http://127.0.0.1:54321"
    assert env["SUPABASE_SECRET_KEY"] == "test-secret"
    assert env["JUSTTCG_API_KEY"] == "test-pricing-key"
    assert env["JUSTTCG_LIVE_ENABLED"] == "1"


def test_local_worker_launcher_refuses_missing_vision_key(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        start_local_analysis_worker,
        "dotenv_values",
        lambda _path: {"APP_ENV": "development", "OPENAI_API_KEY": ""},
    )
    with pytest.raises(RuntimeError, match="OPENAI_API_KEY"):
        start_local_analysis_worker.local_worker_environment()
