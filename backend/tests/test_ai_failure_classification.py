"""Provider SDK failure shapes tested with synthetic exceptions and no transport."""
import httpx
import pytest
from google.genai import errors
from openai import APITimeoutError, RateLimitError

from app.ai.codecs.messages import MessagesCodec
from app.ai.codecs.responses import ResponsesCodec
from app.utils.ai_errors import AIProviderResponseError, classify_ai_failure

REQUEST = httpx.Request("POST", "https://upstream.example.test/path?query=not-for-ui",
                        headers={"Authorization": "Bearer private-header"}, content="private-prompt")


def status_error(status, error):
    response = httpx.Response(status, request=REQUEST, json={"error": error})
    return httpx.HTTPStatusError("private traceback", request=REQUEST, response=response)


@pytest.mark.parametrize("error,code,status,retryable", [
    (ValueError("Claude API Key 未配置"), "api_key_missing", None, False),
    (status_error(401, {"type": "authentication_error"}), "invalid_api_key", 401, False),
    (status_error(403, {"type": "permission_error"}), "provider_forbidden", 403, False),
    (status_error(404, {"code": "model_not_found"}), "model_not_found", 404, False),
    (status_error(402, {"message": "Insufficient balance"}), "insufficient_quota", 402, False),
    (RateLimitError("SDK", response=httpx.Response(429, request=REQUEST),
                    body={"code": "insufficient_quota"}), "insufficient_quota", 429, False),
    (status_error(429, {"type": "rate_limit_error"}), "rate_limit", 429, True),
    (errors.ClientError(429, {"error": {"status": "RESOURCE_EXHAUSTED", "message": "RPM"}}),
     "rate_limit", 429, True),
    (errors.ClientError(429, {"error": {"status": "RESOURCE_EXHAUSTED", "details": [
        {"violations": [{"quotaId": "GenerateRequestsPerDayPerProject"}]},
    ]}}), "insufficient_quota", 429, False),
    (errors.ClientError(400, {"error": {"status": "INVALID_ARGUMENT",
                                       "details": [{"reason": "API_KEY_INVALID"}]}}),
     "invalid_api_key", 400, False),
    (status_error(529, {"type": "overloaded_error"}), "provider_unavailable", 529, True),
    (httpx.ConnectError("private URL", request=REQUEST), "provider_network", None, True),
    (httpx.ReadTimeout("private prompt", request=REQUEST), "provider_timeout", None, True),
    (APITimeoutError(request=REQUEST), "provider_timeout", None, True),
])
def test_sdk_failures(error, code, status, retryable):
    failure = classify_ai_failure(error)
    assert (failure.code, failure.upstream_status, failure.retryable) == (code, status, retryable)
    assert failure.message and failure.action


def test_does_not_return_upstream_payload_or_unrecognized_code():
    secret = "credential_without_a_known_prefix"
    response = status_error(429, {
        "code": secret, "type": "rate_limit_error",
        "message": "<html> private-prompt private-header https://upstream.example.test/?key=" + secret,
    })
    failure = classify_ai_failure(response)
    assert failure.upstream_code == "rate_limit_error"
    for part in (secret, "private-prompt", "private-header", "upstream.example.test", "html", "traceback"):
        assert part not in repr(failure)


@pytest.mark.parametrize("codec,event", [
    (ResponsesCodec(), {"type": "response.failed", "response": {
        "error": {"code": "insufficient_quota", "message": "private-prompt"},
    }}),
    (MessagesCodec(), {"type": "error", "error": {
        "type": "insufficient_quota", "message": "private-prompt",
    }}),
])
def test_stream_error_events_are_actionable(codec, event):
    with pytest.raises(AIProviderResponseError) as caught:
        codec.parse_event(event)
    failure = classify_ai_failure(caught.value)
    assert failure.code == failure.upstream_code == "insufficient_quota"
    assert not failure.retryable
    assert "private-prompt" not in str(caught.value)


def test_sqlalchemy_error_is_not_misclassified_as_provider_failure():
    from sqlalchemy.exc import IntegrityError

    error = IntegrityError(
        "INSERT INTO chat_memory_events (message_id) VALUES (0)",
        {"message_id": 0},
        Exception("FOREIGN KEY constraint failed: quota exceeded invalid api key"),
    )
    failure = classify_ai_failure(error)
    assert failure.code == "internal_storage_error"
    assert not failure.retryable
    assert not failure.configuration
    assert failure.upstream_status is None
    assert failure.upstream_code is None
    assert "INSERT" not in repr(failure)
    assert "chat_memory_events" not in repr(failure)

