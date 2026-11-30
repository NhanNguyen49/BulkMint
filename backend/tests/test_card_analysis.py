import asyncio
import json
import threading
from io import BytesIO
from typing import Any, cast
from unittest.mock import Mock
from uuid import UUID

import httpx
import pytest
from fastapi import HTTPException, UploadFile
from fastapi.testclient import TestClient
from openai import OpenAI
from PIL import Image
from pydantic import ValidationError

import card_analysis
import main
from auth import AuthenticatedUser, get_current_user
from card_analysis import (
    AnalysisClient,
    CardAnalysisConfigurationError,
    CardAnalysisError,
    CardAnalysisService,
)
from card_models import CardAnalysis, CardCreate, CardIdentification, CardUpdate
from image_validation import read_validated_image

IDENTIFICATION = {
    "detected_game": "Pokemon",
    "card_name": "Test Card",
    "set": "Unknown",
    "card_number": "Unknown",
    "rarity": "Unknown",
    "condition_guess": "Unknown",
    "condition_confidence": "unscored",
    "condition_explanation": "Image does not show enough detail to assess condition.",
    "ebay_title": "Test Card",
    "ebay_description": "Review the image for condition.",
}
USER = AuthenticatedUser(user_id=UUID(int=1), claims={}, access_token="test")


def test_missing_vision_key_is_a_configuration_error(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("OPENAI_API_KEY", "")
    card_analysis.get_card_analysis_service.cache_clear()
    try:
        with pytest.raises(CardAnalysisConfigurationError, match="not configured"):
            card_analysis.get_card_analysis_service()
    finally:
        card_analysis.get_card_analysis_service.cache_clear()


def upload() -> UploadFile:
    buffer = BytesIO()
    Image.new("RGB", (8, 8), "white").save(buffer, format="PNG")
    buffer.seek(0)
    return UploadFile(buffer, filename="card.png")


def provider_response(
    *,
    text: str | None = None,
    status: str = "completed",
    refusal: bool = False,
) -> dict[str, Any]:
    content = (
        {"type": "refusal", "refusal": "Private provider refusal detail"}
        if refusal
        else {
            "type": "output_text",
            "text": text if text is not None else json.dumps(IDENTIFICATION),
            "annotations": [],
        }
    )
    return {
        "id": "resp_test",
        "object": "response",
        "created_at": 0,
        "model": "gpt-4.1-mini",
        "status": status,
        "output": [
            {
                "id": "msg_test",
                "type": "message",
                "role": "assistant",
                "status": "completed",
                "content": [content],
            }
        ],
    }


def test_real_sdk_sends_strict_schema_without_price() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        output_format = body["text"]["format"]
        assert output_format["strict"] is True
        assert output_format["type"] == "json_schema"
        schema = output_format["schema"]
        assert schema["additionalProperties"] is False
        assert "suggested_price" not in schema["properties"]
        assert set(schema["required"]) == set(IDENTIFICATION)
        assert body["store"] is False
        assert body["model"] == "gpt-4.1-mini"
        assert body["input"][0]["content"][0]["detail"] == "high"
        return httpx.Response(200, json=provider_response())

    with OpenAI(
        api_key="test", http_client=httpx.Client(transport=httpx.MockTransport(handler))
    ) as client:
        result = CardAnalysisService(client=cast(AnalysisClient, client)).analyze(
            asyncio.run(read_validated_image(upload()))
        )
    assert result.model_dump(exclude={"condition_assessment"}) == {
        **IDENTIFICATION,
        "suggested_price": "Unknown",
        "identification_status": "unverified",
        "validation_warnings": [],
    }
    assert result.condition_assessment is not None
    assert result.condition_assessment.category == IDENTIFICATION["condition_guess"]
    assert result.condition_assessment.confidence == IDENTIFICATION["condition_confidence"]
    assert result.condition_assessment.evidence == IDENTIFICATION["condition_explanation"]
    assert result.condition_assessment.model_version == "gpt-4.1-mini/identification-condition-v2"


@pytest.mark.parametrize(
    ("body", "http_status", "expected_status"),
    [
        (provider_response(text="not json"), 200, 502),
        (provider_response(text='{"card_name": "missing fields"}'), 200, 502),
        (
            provider_response(text=json.dumps({**IDENTIFICATION, "suggested_price": "$50"})),
            200,
            502,
        ),
        (provider_response(refusal=True), 200, 422),
        (provider_response(status="incomplete"), 200, 502),
        (provider_response(status="failed"), 200, 502),
        ({**provider_response(), "output": []}, 200, 502),
        ({"error": {"message": "private detail", "type": "server_error"}}, 500, 502),
        ({"error": {"message": "private detail", "type": "rate_limit_error"}}, 429, 503),
    ],
)
def test_provider_failures_are_controlled_api_errors(
    monkeypatch: pytest.MonkeyPatch,
    body: dict[str, Any],
    http_status: int,
    expected_status: int,
) -> None:
    with OpenAI(
        api_key="test",
        max_retries=0,
        http_client=httpx.Client(
            transport=httpx.MockTransport(lambda request: httpx.Response(http_status, json=body))
        ),
    ) as client:
        service = CardAnalysisService(client=cast(AnalysisClient, client))
        monkeypatch.setattr(main, "get_card_analysis_service", lambda: service)
        main.app.dependency_overrides[get_current_user] = lambda: USER
        try:
            with TestClient(main.app) as api:
                response = api.post(
                    "/analyze-card", files={"file": ("card.png", upload().file.read(), "image/png")}
                )
            assert response.status_code == expected_status
            assert "private" not in response.text.lower()
            assert isinstance(response.json()["detail"], str)
        finally:
            main.app.dependency_overrides.clear()


@pytest.mark.parametrize("failure", [httpx.ReadTimeout, httpx.ConnectError])
def test_transport_failures_are_controlled(failure: type[httpx.RequestError]) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        raise failure("private transport detail", request=request)

    with OpenAI(
        api_key="test",
        max_retries=0,
        http_client=httpx.Client(transport=httpx.MockTransport(handler)),
    ) as client:
        with pytest.raises(CardAnalysisError) as caught:
            CardAnalysisService(client=cast(AnalysisClient, client)).analyze(
                asyncio.run(read_validated_image(upload()))
            )
    assert caught.value.status_code == (504 if failure is httpx.ReadTimeout else 502)
    assert "private" not in str(caught.value)


def test_missing_configuration_returns_503(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    card_analysis.get_card_analysis_service.cache_clear()
    try:
        with pytest.raises(HTTPException) as caught:
            asyncio.run(main.analyze_card(USER, upload()))
        assert caught.value.status_code == 503
    finally:
        card_analysis.get_card_analysis_service.cache_clear()


@pytest.mark.parametrize("price", ["$50.00", "10-20 EUR", "Unknown"])
def test_create_never_persists_legacy_analysis_price(price: str) -> None:
    card = CardCreate.model_validate({**IDENTIFICATION, "suggested_price": price})
    assert card.to_database_payload(USER.user_id)["price_amount"] is None
    update = CardUpdate.model_validate({"price_amount": "12.50"})
    assert update.to_database_payload()["price_amount"] == 12.5


def test_analysis_response_cannot_contain_a_price() -> None:
    with pytest.raises(ValidationError):
        CardAnalysis.model_validate({**IDENTIFICATION, "suggested_price": "$50"})
    with pytest.raises(ValidationError):
        CardIdentification.model_validate({**IDENTIFICATION, "suggested_price": "$50"})


def test_analysis_call_runs_off_event_loop(monkeypatch: pytest.MonkeyPatch) -> None:
    event_loop_thread = threading.get_ident()

    def analyze(image: object) -> CardAnalysis:
        assert threading.get_ident() != event_loop_thread
        return CardAnalysis.model_validate(IDENTIFICATION)

    monkeypatch.setattr(main, "get_card_analysis_service", lambda: Mock(analyze=analyze))
    result = asyncio.run(main.analyze_card(USER, upload()))
    assert result.suggested_price == "Unknown"


@pytest.mark.parametrize(
    ("game", "number", "title", "expected_status"),
    [
        ("Dragon Ball Super", "OP13-051", "Dragon Ball Super Boa Hancock", "review_required"),
        ("One Piece", "OP13-051", "One Piece Boa Hancock", "unverified"),
        ("One Piece", "OP13-051", "Dragon Ball Super Boa Hancock", "review_required"),
        ("Unknown", "051", "Trading card", "review_required"),
    ],
)
def test_boa_hancock_identification_regression(
    monkeypatch: pytest.MonkeyPatch,
    game: str,
    number: str,
    title: str,
    expected_status: str,
) -> None:
    payload = {
        **IDENTIFICATION,
        "card_name": "Boa Hancock",
        "card_number": number,
        "detected_game": game,
        "ebay_title": title,
        "ebay_description": title,
    }
    with OpenAI(
        api_key="test",
        http_client=httpx.Client(
            transport=httpx.MockTransport(
                lambda request: httpx.Response(
                    200, json=provider_response(text=json.dumps(payload))
                )
            )
        ),
    ) as client:
        service = CardAnalysisService(client=cast(AnalysisClient, client))
        monkeypatch.setattr(main, "get_card_analysis_service", lambda: service)
        main.app.dependency_overrides[get_current_user] = lambda: USER
        try:
            with TestClient(main.app) as api:
                response = api.post(
                    "/analyze-card", files={"file": ("card.png", upload().file.read(), "image/png")}
                )
            assert response.status_code == 200
            result = response.json()
            assert result["identification_status"] == expected_status
            assert result["detected_game"] == game
            assert result["card_number"] == number
            assert result["suggested_price"] == "Unknown"
            assert result["set"] == result["rarity"] == result["condition_guess"] == "Unknown"
            if expected_status == "review_required":
                assert result["validation_warnings"]
                assert result["ebay_title"] == result["ebay_description"] == ""
            else:
                assert result["validation_warnings"] == []
                assert result["ebay_title"] == title
        finally:
            main.app.dependency_overrides.clear()
