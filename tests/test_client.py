"""Tests for the public Grok subscription client."""

import asyncio
import base64
import json
import time
from collections.abc import AsyncGenerator, AsyncIterator, Generator, Sequence
from typing import Any, Self
from unittest.mock import ANY, AsyncMock, MagicMock, call, patch

import openai
import pytest
from _client import (
    Account,
    Attachment,
    AuthenticationError,
    AuthorizationDeniedError,
    BuiltinTool,
    Completion,
    ConnectionFailureError,
    DeviceAuthorization,
    DeviceAuthorizationExpiredError,
    GeneratedImage,
    GeneratedVideo,
    InvalidResponseError,
    Message,
    PermissionDeniedError,
    RateLimitError,
    RequestTimeoutError,
    ResponseFormat,
    ResponseTool,
    SpaceXAISubscriptionClient,
    SpaceXAISubscriptionError,
    Tool,
    ToolCall,
    ToolResult,
    UpgradeRequiredError,
)
from _client.const import (
    GROK_CLI_OAUTH_CLIENT_ID,
    GROK_CLI_REQUEST_HEADERS,
    GROK_OAUTH_REQUEST_HEADERS,
    IMAGE_TIMEOUT,
    IMAGES_EDIT_URL,
    IMAGES_URL,
    MODEL_CATALOG_TIMEOUT,
    OAUTH_REFERRER,
    OAUTH_SCOPES,
    RESPONSE_TIMEOUT,
    SDK_MAX_RETRIES,
    SPEECH_TIMEOUT,
    STT_URL,
    TTS_URL,
    VIDEO_GENERATIONS_URL,
    VIDEO_REQUEST_TIMEOUT,
    VIDEOS_URL,
)
from aiohttp import ClientError, ClientSession, StreamReader, web
from aiohttp.test_utils import TestServer
from httpx2 import AsyncClient, MockTransport, Request, Response
from openai.types.responses import ResponseFunctionToolCall


class MockResponse:
    """Minimal async response context."""

    def __init__(self, status: int, payload: object | Exception) -> None:
        """Initialize a response."""
        self.status = status
        self._payload = payload
        self.content = self

    async def __aenter__(self) -> Self:
        """Enter the response context."""
        return self

    async def __aexit__(self, *args: object) -> None:
        """Exit the response context."""

    async def json(self, *, content_type: None = None) -> object:
        """Return the configured JSON payload."""
        if isinstance(self._payload, Exception):
            raise self._payload
        return self._payload

    async def iter_chunked(self, size: int) -> AsyncIterator[bytes]:
        """Stream the configured byte payload."""
        if not isinstance(self._payload, bytes):
            raise TypeError
        for offset in range(0, len(self._payload), size):
            yield self._payload[offset : offset + size]


def _authorization(*, expires_in: int = 1800, interval: int = 1) -> DeviceAuthorization:
    """Return device authorization details."""
    return DeviceAuthorization(
        "device-code",
        "ABCD-1234",
        "https://auth.x.ai/device",
        "https://auth.x.ai/device",
        expires_in,
        interval,
        time.monotonic() + expires_in,
    )


_REQUEST = Request("POST", "https://api.example.test")
_RESPONSE = Response(401, request=_REQUEST)
_FORBIDDEN_RESPONSE = Response(403, request=_REQUEST)
SDK_ERRORS = (
    pytest.param(
        openai.APIStatusError(
            "upgrade", response=Response(426, request=_REQUEST), body=None
        ),
        UpgradeRequiredError,
        id="upgrade_required",
    ),
    pytest.param(
        openai.PermissionDeniedError(
            "forbidden", response=_FORBIDDEN_RESPONSE, body=None
        ),
        PermissionDeniedError,
        id="permission_denied",
    ),
    pytest.param(
        openai.AuthenticationError("rejected", response=_RESPONSE, body=None),
        AuthenticationError,
        id="authentication",
    ),
    pytest.param(
        openai.APITimeoutError(_REQUEST),
        RequestTimeoutError,
        id="timeout",
    ),
    pytest.param(
        openai.APIConnectionError(request=_REQUEST),
        ConnectionFailureError,
        id="connection",
    ),
    pytest.param(
        openai.RateLimitError("limited", response=_RESPONSE, body=None),
        RateLimitError,
        id="rate_limit",
    ),
    pytest.param(openai.OpenAIError("failed"), SpaceXAISubscriptionError, id="sdk"),
)


@pytest.fixture
def websession() -> MagicMock:
    """Return a mocked aiohttp session."""
    return MagicMock()


@pytest.fixture
def client(websession: MagicMock) -> SpaceXAISubscriptionClient:
    """Return a Grok subscription client."""
    return SpaceXAISubscriptionClient(websession, MagicMock())


@pytest.fixture
def sdk() -> Generator[MagicMock]:
    """Mock the provider SDK client."""
    sdk = MagicMock()
    sdk.models.list = AsyncMock()
    sdk.responses.create = AsyncMock()
    with patch("_client.client.openai.AsyncOpenAI", return_value=sdk) as constructor:
        sdk.constructor = constructor
        yield sdk


async def test_device_authorization(
    client: SpaceXAISubscriptionClient, websession: MagicMock
) -> None:
    """Parse a successful device authorization response."""
    websession.post.return_value = MockResponse(
        200,
        {
            "device_code": "device-code",
            "user_code": "ABCD-1234",
            "verification_uri": "https://auth.x.ai/device",
            "expires_in": 1800,
        },
    )

    authorization = await client.async_request_device_authorization()

    assert authorization.user_code == "ABCD-1234"
    assert authorization.verification_uri_complete == "https://auth.x.ai/device"
    assert authorization.interval == 5
    websession.post.assert_called_once_with(
        "https://auth.x.ai/oauth2/device/code",
        data={
            "client_id": GROK_CLI_OAUTH_CLIENT_ID,
            "referrer": OAUTH_REFERRER,
            "scope": " ".join(OAUTH_SCOPES),
        },
        headers=GROK_OAUTH_REQUEST_HEADERS,
        allow_redirects=False,
        timeout=ANY,
    )


@pytest.mark.parametrize(
    ("side_effect", "expected_error"),
    [
        pytest.param(TimeoutError(), RequestTimeoutError, id="timeout"),
        pytest.param(ClientError(), ConnectionFailureError, id="connection"),
    ],
)
async def test_device_authorization_transport_error(
    client: SpaceXAISubscriptionClient,
    expected_error: type[SpaceXAISubscriptionError],
    side_effect: Exception,
    websession: MagicMock,
) -> None:
    """Translate transport failures while requesting a device code."""
    websession.post.side_effect = side_effect

    with pytest.raises(expected_error):
        await client.async_request_device_authorization()


@pytest.mark.parametrize(
    "payload",
    [
        pytest.param({}, id="missing_fields"),
        pytest.param(
            {
                "device_code": "device-code",
                "user_code": "ABCD-1234",
                "verification_uri": "https://auth.x.ai/device",
                "verification_uri_complete": 123,
                "expires_in": 1800,
            },
            id="invalid_verification_uri",
        ),
        pytest.param(
            {
                "device_code": "device-code",
                "user_code": "ABCD-1234",
                "verification_uri": "https://auth.x.ai/device",
                "expires_in": 0,
            },
            id="invalid_expiry",
        ),
        pytest.param(
            {
                "device_code": "",
                "user_code": "ABCD-1234",
                "verification_uri": "https://auth.x.ai/device",
                "expires_in": 1800,
            },
            id="empty_device_code",
        ),
        pytest.param(ValueError(), id="invalid_json"),
    ],
)
async def test_device_authorization_invalid_response(
    client: SpaceXAISubscriptionClient,
    payload: object,
    websession: MagicMock,
) -> None:
    """Reject malformed device authorization responses."""
    websession.post.return_value = MockResponse(200, payload)

    with pytest.raises(InvalidResponseError):
        await client.async_request_device_authorization()


async def test_device_authorization_server_error(
    client: SpaceXAISubscriptionClient, websession: MagicMock
) -> None:
    """Translate an authorization endpoint server error."""
    websession.post.return_value = MockResponse(500, {})

    with pytest.raises(ConnectionFailureError):
        await client.async_request_device_authorization()


@pytest.mark.parametrize(
    ("field", "value"),
    [
        pytest.param("expires_in", float("inf"), id="infinite_expiry"),
        pytest.param("interval", float("inf"), id="infinite_interval"),
        pytest.param("expires_in", 10**400, id="overflowing_expiry_timestamp"),
    ],
)
async def test_device_authorization_numeric_overflow(
    client: SpaceXAISubscriptionClient,
    websession: MagicMock,
    field: str,
    value: float,
) -> None:
    """Reject JSON numbers too large to normalize as device timing values."""
    payload = {
        "device_code": "device-code",
        "user_code": "ABCD-1234",
        "verification_uri": "https://auth.x.ai/device",
        "expires_in": 1800,
    }
    payload[field] = value
    websession.post.return_value = MockResponse(200, payload)

    with pytest.raises(InvalidResponseError):
        await client.async_request_device_authorization()


@pytest.mark.parametrize(
    ("pending_status", "pending_payload"),
    [
        pytest.param(
            400, {"error": "authorization_pending"}, id="authorization_pending"
        ),
        pytest.param(202, {}, id="accepted_without_token"),
    ],
)
async def test_device_token_polling(
    client: SpaceXAISubscriptionClient,
    websession: MagicMock,
    pending_status: int,
    pending_payload: dict[str, str],
) -> None:
    """Keep the polling interval until approval and return an isolated token copy."""
    websession.post.side_effect = [
        MockResponse(pending_status, pending_payload),
        MockResponse(
            200,
            {
                "access_token": "access-token",
                "refresh_token": "refresh-token",
                "expires_in": 3600,
            },
        ),
    ]
    authorization = _authorization()

    with patch("_client.client.asyncio.sleep", new_callable=AsyncMock) as sleep:
        token = await client.async_poll_device_token(authorization)

    assert token.data["access_token"] == "access-token"
    assert token.data["refresh_token"] == "refresh-token"
    assert token.data["token_type"] == "Bearer"
    assert "expires_at" in token.data
    persisted_token = token.as_dict()
    assert persisted_token == token.data
    persisted_token["access_token"] = "caller-modified-token"
    assert token.data["access_token"] == "access-token"
    assert sleep.await_args_list == [call(authorization.interval)] * 2
    assert all(
        request.kwargs["headers"] == GROK_OAUTH_REQUEST_HEADERS
        for request in websession.post.call_args_list
    )


async def test_device_token_uses_server_expiry(
    client: SpaceXAISubscriptionClient, websession: MagicMock
) -> None:
    """Continue polling for the full lifetime granted by the server."""
    websession.post.side_effect = [
        MockResponse(400, {"error": "authorization_pending"}),
        MockResponse(
            200,
            {
                "access_token": "access-token",
                "refresh_token": "refresh-token",
                "expires_in": 3600,
            },
        ),
    ]

    authorization = _authorization(expires_in=1800)
    with (
        patch(
            "_client.client.monotonic",
            return_value=authorization.expires_at_monotonic - 899,
        ),
        patch("_client.client.asyncio.sleep", new_callable=AsyncMock),
    ):
        token = await client.async_poll_device_token(authorization)

    assert token.data["access_token"] == "access-token"
    assert websession.post.call_count == 2


@pytest.mark.parametrize("interval", [1, 30, 60])
async def test_device_token_slow_down(
    client: SpaceXAISubscriptionClient, websession: MagicMock, interval: int
) -> None:
    """Increase the polling delay when requested by the OAuth server."""
    websession.post.side_effect = [
        MockResponse(400, {"error": "slow_down"}),
        MockResponse(400, {"error": "slow_down"}),
        MockResponse(400, {"error": "authorization_pending"}),
        MockResponse(
            200,
            {
                "access_token": "access-token",
                "refresh_token": "refresh-token",
                "expires_in": 3600,
            },
        ),
    ]

    with patch("_client.client.asyncio.sleep", new_callable=AsyncMock) as sleep:
        await client.async_poll_device_token(_authorization(interval=interval))

    assert sleep.await_args_list == [
        call(interval),
        call(interval + 5),
        call(interval + 10),
        call(interval + 10),
    ]


@pytest.mark.parametrize(
    ("payload", "expected_error"),
    [
        pytest.param({"error": "access_denied"}, AuthorizationDeniedError, id="denied"),
        pytest.param(
            {"error": "expired_token"}, DeviceAuthorizationExpiredError, id="expired"
        ),
        pytest.param({"error": "invalid_token"}, AuthenticationError, id="invalid"),
        pytest.param({"error": "other"}, SpaceXAISubscriptionError, id="other"),
        pytest.param(ValueError(), SpaceXAISubscriptionError, id="invalid_json"),
    ],
)
async def test_device_token_error(
    client: SpaceXAISubscriptionClient,
    expected_error: type[SpaceXAISubscriptionError],
    payload: object,
    websession: MagicMock,
) -> None:
    """Translate unsuccessful token polling responses."""
    websession.post.return_value = MockResponse(400, payload)

    with pytest.raises(expected_error):
        await client.async_poll_device_token(_authorization())


@pytest.mark.parametrize(
    ("side_effect", "expected_error"),
    [
        pytest.param(TimeoutError(), RequestTimeoutError, id="timeout"),
        pytest.param(ClientError(), ConnectionFailureError, id="connection"),
    ],
)
async def test_device_token_transport_error(
    client: SpaceXAISubscriptionClient,
    expected_error: type[SpaceXAISubscriptionError],
    side_effect: Exception,
    websession: MagicMock,
) -> None:
    """Translate token polling transport failures."""
    websession.post.side_effect = side_effect

    with pytest.raises(expected_error):
        await client.async_poll_device_token(_authorization())


@pytest.mark.parametrize(
    ("side_effect", "expected_error", "retry_interval"),
    [
        pytest.param(ClientError(), ConnectionFailureError, 6, id="connection"),
        pytest.param(TimeoutError(), RequestTimeoutError, 12, id="timeout"),
    ],
)
async def test_device_token_retains_backoff_between_poll_attempts(
    client: SpaceXAISubscriptionClient,
    websession: MagicMock,
    side_effect: Exception,
    expected_error: type[SpaceXAISubscriptionError],
    retry_interval: int,
) -> None:
    """Retain server slow-down and timeout backoff when the caller retries."""
    authorization = _authorization()
    websession.post.side_effect = [
        MockResponse(400, {"error": "slow_down"}),
        side_effect,
        MockResponse(
            200,
            {
                "access_token": "access-token",
                "refresh_token": "refresh-token",
                "expires_in": 3600,
            },
        ),
    ]

    with patch("_client.client.asyncio.sleep", new_callable=AsyncMock) as sleep:
        with pytest.raises(expected_error):
            await client.async_poll_device_token(authorization)
        token = await client.async_poll_device_token(authorization)

    assert token.data["access_token"] == "access-token"
    assert sleep.await_args_list == [call(1), call(6), call(retry_interval)]


async def test_device_token_deadline(
    client: SpaceXAISubscriptionClient, websession: MagicMock
) -> None:
    """Stop polling when device authorization has expired."""
    with pytest.raises(DeviceAuthorizationExpiredError):
        await client.async_poll_device_token(_authorization(expires_in=0))

    websession.post.assert_not_called()


async def test_device_token_deadline_bounds_polling_delay(
    client: SpaceXAISubscriptionClient, websession: MagicMock
) -> None:
    """Expire promptly when the remaining lifetime is shorter than the interval."""
    authorization = _authorization(interval=60)
    with (
        patch(
            "_client.client.monotonic",
            side_effect=[
                authorization.expires_at_monotonic - 0.5,
                authorization.expires_at_monotonic,
            ],
        ),
        patch("_client.client.asyncio.sleep", new_callable=AsyncMock) as sleep,
        pytest.raises(DeviceAuthorizationExpiredError),
    ):
        await client.async_poll_device_token(authorization)

    sleep.assert_awaited_once_with(0.5)
    websession.post.assert_not_called()


async def test_device_token_deadline_is_not_reset_between_poll_attempts(
    client: SpaceXAISubscriptionClient, websession: MagicMock
) -> None:
    """Keep the original device-code deadline after a transient poll failure."""
    authorization = _authorization(expires_in=1800)
    websession.post.side_effect = ClientError

    with (
        patch(
            "_client.client.monotonic",
            side_effect=[
                authorization.expires_at_monotonic - 1,
                authorization.expires_at_monotonic - 1,
                authorization.expires_at_monotonic,
            ],
        ),
        patch("_client.client.asyncio.sleep", new_callable=AsyncMock),
    ):
        with pytest.raises(ConnectionFailureError):
            await client.async_poll_device_token(authorization)
        with pytest.raises(DeviceAuthorizationExpiredError):
            await client.async_poll_device_token(authorization)

    assert websession.post.call_count == 1


@pytest.mark.parametrize(
    "payload",
    [
        pytest.param({}, id="missing_token"),
        pytest.param(None, id="null_payload"),
        pytest.param([], id="array_payload"),
        pytest.param(
            {
                "access_token": "access-token",
                "refresh_token": "refresh-token",
                "expires_in": 0,
            },
            id="invalid_expiry",
        ),
        pytest.param(
            {
                "access_token": "access-token",
                "refresh_token": "refresh-token",
                "expires_in": float("inf"),
            },
            id="overflowing_expiry",
        ),
        pytest.param(
            {
                "access_token": "access-token",
                "refresh_token": "refresh-token",
                "expires_in": 10**400,
            },
            id="overflowing_expiry_timestamp",
        ),
    ],
)
async def test_device_token_invalid_success(
    client: SpaceXAISubscriptionClient,
    payload: object,
    websession: MagicMock,
) -> None:
    """Reject malformed successful token responses."""
    websession.post.return_value = MockResponse(200, payload)

    with pytest.raises(InvalidResponseError):
        await client.async_poll_device_token(_authorization())


@pytest.mark.parametrize("token_type", [None, 123, "", "MAC"])
async def test_device_token_rejects_unsupported_type(
    client: SpaceXAISubscriptionClient,
    websession: MagicMock,
    token_type: object,
) -> None:
    """Reject explicitly malformed or unsupported token authentication schemes."""
    websession.post.return_value = MockResponse(
        200,
        {
            "access_token": "access-token",
            "refresh_token": "refresh-token",
            "expires_in": 3600,
            "token_type": token_type,
        },
    )

    with (
        patch("_client.client.asyncio.sleep", new_callable=AsyncMock),
        pytest.raises(InvalidResponseError),
    ):
        await client.async_poll_device_token(_authorization())


@pytest.mark.parametrize("token_type", ["Bearer", "bearer", "bEaReR"])
async def test_device_token_type_is_case_insensitive(
    client: SpaceXAISubscriptionClient, websession: MagicMock, token_type: str
) -> None:
    """Accept the OAuth-defined case-insensitive Bearer token type."""
    websession.post.return_value = MockResponse(
        200,
        {
            "access_token": "access-token",
            "refresh_token": "refresh-token",
            "expires_in": 3600,
            "token_type": token_type,
        },
    )

    with patch("_client.client.asyncio.sleep", new_callable=AsyncMock):
        token = await client.async_poll_device_token(_authorization())

    assert token.data["token_type"] == token_type


async def test_account_authentication_error(
    client: SpaceXAISubscriptionClient, websession: MagicMock
) -> None:
    """Translate a rejected account token."""
    websession.get.return_value = MockResponse(401, {"error": "invalid_token"})

    with pytest.raises(AuthenticationError):
        await client.async_get_account("bad-token")


@pytest.mark.parametrize(
    ("status", "expected_error"),
    [
        pytest.param(401, AuthenticationError, id="authentication"),
        pytest.param(403, PermissionDeniedError, id="permission_denied"),
        pytest.param(408, RequestTimeoutError, id="request_timeout"),
        pytest.param(426, UpgradeRequiredError, id="upgrade"),
        pytest.param(429, RateLimitError, id="rate_limit"),
        pytest.param(500, ConnectionFailureError, id="server"),
    ],
)
async def test_account_non_json_error(
    client: SpaceXAISubscriptionClient,
    expected_error: type[SpaceXAISubscriptionError],
    status: int,
    websession: MagicMock,
) -> None:
    """Classify HTTP errors even when the response body is not JSON."""
    websession.get.return_value = MockResponse(status, ValueError())

    with pytest.raises(expected_error):
        await client.async_get_account("access-token")


async def test_account(
    client: SpaceXAISubscriptionClient, websession: MagicMock
) -> None:
    """Return a normalized account identity."""
    websession.get.return_value = MockResponse(
        200, {"sub": "account-123", "email": "home@example.test"}
    )

    account = await client.async_get_account("access-token")

    assert account == Account("account-123", None, "home@example.test")
    assert account.display_name == "home@example.test"


@pytest.mark.parametrize(
    "payload",
    [
        pytest.param({}, id="missing_subject"),
        pytest.param({"sub": "account-123", "name": 123}, id="invalid_name"),
        pytest.param(ValueError(), id="invalid_json"),
    ],
)
async def test_account_invalid_response(
    client: SpaceXAISubscriptionClient,
    payload: object,
    websession: MagicMock,
) -> None:
    """Reject malformed account responses."""
    websession.get.return_value = MockResponse(200, payload)

    with pytest.raises(InvalidResponseError):
        await client.async_get_account("access-token")


@pytest.mark.parametrize(
    ("side_effect", "expected_error"),
    [
        pytest.param(TimeoutError(), RequestTimeoutError, id="timeout"),
        pytest.param(ClientError(), ConnectionFailureError, id="connection"),
    ],
)
async def test_account_transport_error(
    client: SpaceXAISubscriptionClient,
    expected_error: type[SpaceXAISubscriptionError],
    side_effect: Exception,
    websession: MagicMock,
) -> None:
    """Translate account endpoint transport failures."""
    websession.get.side_effect = side_effect

    with pytest.raises(expected_error):
        await client.async_get_account("access-token")


async def test_models(client: SpaceXAISubscriptionClient, sdk: MagicMock) -> None:
    """Return a sorted model catalog."""
    sdk.models.list.return_value = MagicMock(
        data=[MagicMock(id="grok-4.6"), MagicMock(id="grok-4.5")]
    )

    models = await client.async_list_models("access-token")

    assert models == ("grok-4.5", "grok-4.6")
    sdk.models.list.assert_awaited_once_with(timeout=MODEL_CATALOG_TIMEOUT)
    assert sdk.constructor.call_args.kwargs["max_retries"] == SDK_MAX_RETRIES
    assert sdk.constructor.call_args.kwargs["default_headers"] == {
        **GROK_CLI_REQUEST_HEADERS,
        "User-Agent": "Home-Assistant-SpaceXSI",
        "x-grok-client-version": "1.0.24",
    }


@pytest.mark.parametrize(("sdk_error", "expected_error"), SDK_ERRORS)
async def test_model_error(
    client: SpaceXAISubscriptionClient,
    expected_error: type[SpaceXAISubscriptionError],
    sdk: MagicMock,
    sdk_error: openai.OpenAIError,
) -> None:
    """Translate model catalog SDK failures."""
    sdk.models.list.side_effect = sdk_error

    with pytest.raises(expected_error):
        await client.async_list_models("access-token")


async def test_invalid_model_catalog(
    client: SpaceXAISubscriptionClient, sdk: MagicMock
) -> None:
    """Reject an invalid model catalog."""
    sdk.models.list.return_value = MagicMock(data=[MagicMock(id=None)])

    with pytest.raises(InvalidResponseError):
        await client.async_list_models("access-token")


@pytest.mark.parametrize(
    "wire_data",
    [
        pytest.param(None, id="null_catalog"),
        pytest.param([{}], id="missing_model_id"),
    ],
)
async def test_invalid_model_catalog_wire_response(wire_data: object) -> None:
    """Reject malformed model fields decoded by the real provider SDK."""

    def respond(request: Request) -> Response:
        assert request.method == "GET"
        assert request.url.path == "/v1/models"
        return Response(200, json={"object": "list", "data": wire_data})

    async with (
        ClientSession() as websession,
        AsyncClient(transport=MockTransport(respond)) as http_client,
    ):
        client = SpaceXAISubscriptionClient(websession, http_client)
        with pytest.raises(InvalidResponseError):
            await client.async_list_models("access-token")


async def test_model_catalog_httpx2_wire_response() -> None:
    """Keep the real SDK compatible with Home Assistant's shared HTTP client."""

    def respond(request: Request) -> Response:
        assert request.method == "GET"
        assert request.url.path == "/v1/models"
        assert request.headers["x-grok-client-version"] == "1.0.24"
        return Response(
            200,
            json={"object": "list", "data": [{"id": "grok-test", "object": "model"}]},
        )

    async with (
        ClientSession() as websession,
        AsyncClient(transport=MockTransport(respond)) as http_client,
    ):
        client = SpaceXAISubscriptionClient(websession, http_client)
        models = await client.async_list_models("synthetic-test-token")
        assert "grok-test" in models
        assert not http_client.is_closed


async def test_completion(client: SpaceXAISubscriptionClient, sdk: MagicMock) -> None:
    """Normalize text and client-side tool calls."""
    response = MagicMock(status="completed")
    response.output_text = "Calling a tool"
    response.output = [
        ResponseFunctionToolCall(
            arguments='{"area":"kitchen"}',
            call_id="call-1",
            name="HassTurnOn",
            type="function_call",
        )
    ]
    sdk.responses.create.return_value = response

    completion = await client.async_create_response(
        "access-token",
        model="grok-4.6",
        input_data=[Message("user", "Turn on the kitchen")],
        tools=[
            Tool(
                "HassTurnOn",
                "Turn on a device",
                {"type": "object", "properties": {}},
            )
        ],
    )

    assert completion.text == "Calling a tool"
    assert completion.tool_calls[0].name == "HassTurnOn"
    assert completion.tool_calls[0].arguments == {"area": "kitchen"}
    request: dict[str, Any] = sdk.responses.create.call_args.kwargs
    assert request["model"] == "grok-4.6"
    assert request["parallel_tool_calls"] is False
    assert request["store"] is False
    assert request["extra_headers"] == {"x-grok-model-override": "grok-4.6"}
    assert request["timeout"] == RESPONSE_TIMEOUT
    assert sdk.constructor.call_args.kwargs["max_retries"] == SDK_MAX_RETRIES


async def test_completion_formats_tool_history(
    client: SpaceXAISubscriptionClient, sdk: MagicMock
) -> None:
    """Format prior tool calls and results for the SDK request."""
    response = MagicMock(status="completed", output=[], output_text="Done")
    sdk.responses.create.return_value = response

    await client.async_create_response(
        "old-access-token",
        model="grok-4.6",
        input_data=[],
        tools=[],
    )
    await client.async_create_response(
        "new-access-token",
        model="grok-4.6",
        input_data=[
            ToolCall("call-1", "HassTurnOn", {"area": "kitchen"}),
            ToolResult("call-1", '"done"'),
        ],
        tools=[],
    )

    request: dict[str, Any] = sdk.responses.create.call_args.kwargs
    assert request["input"] == [
        {
            "type": "function_call",
            "name": "HassTurnOn",
            "arguments": '{"area": "kitchen"}',
            "call_id": "call-1",
        },
        {
            "type": "function_call_output",
            "call_id": "call-1",
            "output": '"done"',
        },
    ]
    assert sdk.constructor.call_args_list[-1].kwargs["api_key"] == "new-access-token"


async def test_completion_formats_attachments(
    client: SpaceXAISubscriptionClient, sdk: MagicMock
) -> None:
    """Format image and PDF attachments on a user message."""
    sdk.responses.create.return_value = MagicMock(
        status="completed", output=[], output_text="Done"
    )

    await client.async_create_response(
        "access-token",
        model="grok-4.6",
        input_data=[
            Message(
                "user",
                "Compare these files",
                (
                    Attachment("image.png", "image/png", b"image"),
                    Attachment("document.pdf", "application/pdf", b"pdf"),
                ),
            )
        ],
        tools=[],
    )

    request: dict[str, Any] = sdk.responses.create.call_args.kwargs
    assert request["input"] == [
        {
            "type": "message",
            "role": "user",
            "content": [
                {"type": "input_text", "text": "Compare these files"},
                {
                    "type": "input_image",
                    "image_url": "data:image/png;base64,aW1hZ2U=",
                    "detail": "auto",
                },
                {
                    "type": "input_file",
                    "filename": "document.pdf",
                    "file_data": "data:application/pdf;base64,cGRm",
                },
            ],
        }
    ]


@pytest.mark.parametrize(
    "message",
    [
        pytest.param(
            Message("user", "", (Attachment("", "image/png", b"image"),)),
            id="missing_filename",
        ),
        pytest.param(
            Message("user", "", (Attachment("image.png", "image/png", b""),)),
            id="empty_data",
        ),
        pytest.param(
            Message("user", "", (Attachment("data.txt", "text/plain", b"data"),)),
            id="unsupported_type",
        ),
    ],
)
async def test_completion_rejects_invalid_attachment(
    client: SpaceXAISubscriptionClient, message: Message, sdk: MagicMock
) -> None:
    """Reject invalid attachment input before requesting a response."""
    with pytest.raises(
        ValueError, match=r"Attachments require|Unsupported attachment type"
    ):
        await client.async_create_response(
            "access-token",
            model="grok-4.6",
            input_data=[message],
            tools=[],
        )
    sdk.responses.create.assert_not_awaited()


def test_message_rejects_assistant_attachment() -> None:
    """Reject attachments on non-user messages."""
    with pytest.raises(ValueError, match="only valid on user messages"):
        Message(
            "assistant",
            "Attached",
            (Attachment("image.png", "image/png", b"image"),),
        )


async def test_completion_formats_builtin_tools(
    client: SpaceXAISubscriptionClient, sdk: MagicMock
) -> None:
    """Format provider-hosted tools for the SDK request."""
    sdk.responses.create.return_value = MagicMock(
        status="completed", output=[], output_text="Done"
    )

    await client.async_create_response(
        "access-token",
        model="grok-4.6",
        input_data=[Message("user", "Search for this")],
        tools=[
            BuiltinTool("web_search"),
            BuiltinTool("x_search"),
            BuiltinTool("code_interpreter"),
        ],
    )

    request: dict[str, Any] = sdk.responses.create.call_args.kwargs
    assert request["tools"] == [
        {"type": "web_search"},
        {"type": "x_search"},
        {"type": "code_interpreter"},
    ]


async def test_completion_formats_structured_response(
    client: SpaceXAISubscriptionClient, sdk: MagicMock
) -> None:
    """Request strict structured output using a named JSON schema."""
    sdk.responses.create.return_value = MagicMock(
        status="completed", output=[], output_text="{}"
    )

    await client.async_create_response(
        "access-token",
        model="grok-4.6",
        input_data=[Message("user", "Return data")],
        tools=[],
        response_format=ResponseFormat("test_task", {}),
    )

    assert sdk.responses.create.call_args.kwargs["text"] == {
        "format": {
            "type": "json_schema",
            "name": "test_task",
            "schema": {},
            "strict": True,
        }
    }


async def test_completion_rejects_unnamed_structured_response(
    client: SpaceXAISubscriptionClient, sdk: MagicMock
) -> None:
    """Reject a structured response without a schema name."""
    with pytest.raises(ValueError, match="require a name"):
        await client.async_create_response(
            "access-token",
            model="grok-4.6",
            input_data=[Message("user", "Return data")],
            tools=[],
            response_format=ResponseFormat("", {}),
        )
    sdk.responses.create.assert_not_awaited()


async def test_generate_image(
    client: SpaceXAISubscriptionClient, websession: MagicMock
) -> None:
    """Generate and normalize a base64 image."""
    image = b"\xff\xd8\xffimage"
    websession.post.return_value = MockResponse(
        200,
        {
            "data": [
                {
                    "b64_json": base64.b64encode(image).decode(),
                    "revised_prompt": "A detailed rocket",
                }
            ]
        },
    )

    result = await client.async_generate_image(
        "access-token",
        model="grok-imagine-image-2.0",
        prompt="A rocket",
        aspect_ratio="16:9",
        resolution="1k",
    )

    assert result == GeneratedImage(
        image,
        "image/jpeg",
        "grok-imagine-image-2.0",
        "A detailed rocket",
    )
    request = websession.post.call_args
    assert request.args == (IMAGES_URL,)
    assert request.kwargs["headers"] == {"Authorization": "Bearer access-token"}
    assert request.kwargs["json"] == {
        "model": "grok-imagine-image-2.0",
        "prompt": "A rocket",
        "n": 1,
        "response_format": "b64_json",
        "aspect_ratio": "16:9",
        "resolution": "1k",
    }
    assert request.kwargs["timeout"].total == IMAGE_TIMEOUT


@pytest.mark.parametrize("image_count", [1, 2, 3, 5])
async def test_edit_image(
    client: SpaceXAISubscriptionClient, image_count: int, websession: MagicMock
) -> None:
    """Format one or more edit references as JSON data URLs."""
    output = b"\x89PNG\r\n\x1a\nimage"
    websession.post.return_value = MockResponse(
        200,
        {
            "data": [
                {
                    "b64_json": base64.b64encode(output).decode(),
                    "mime_type": "image/png",
                }
            ]
        },
    )
    images = [
        Attachment(f"{index}.png", "image/png", b"input")
        for index in range(image_count)
    ]

    result = await client.async_edit_image(
        "access-token",
        model="grok-imagine-image-2.0",
        prompt="Make it blue",
        images=images,
        aspect_ratio="1:1",
    )

    assert result.data == output
    request = websession.post.call_args
    assert request.args == (IMAGES_EDIT_URL,)
    body = request.kwargs["json"]
    key = "image" if image_count == 1 else "images"
    expected_images = [
        {"type": "image_url", "url": "data:image/png;base64,aW5wdXQ="}
        for _index in range(image_count)
    ]
    assert body[key] == (expected_images[0] if image_count == 1 else expected_images)
    assert body["aspect_ratio"] == "1:1"


@pytest.mark.parametrize("image_count", [0, 6])
async def test_edit_image_rejects_invalid_count(
    client: SpaceXAISubscriptionClient, image_count: int, websession: MagicMock
) -> None:
    """Reject image edits outside the provider reference limit."""
    with pytest.raises(ValueError, match="between one and five"):
        await client.async_edit_image(
            "access-token",
            model="grok-imagine-image-2.0",
            prompt="Edit",
            images=[Attachment("a.png", "image/png", b"data")] * image_count,
        )
    websession.post.assert_not_called()


@pytest.mark.parametrize(
    "attachment",
    [
        pytest.param(Attachment("a.gif", "image/gif", b"data"), id="type"),
        pytest.param(Attachment("a.png", "image/png", b""), id="empty"),
    ],
)
async def test_edit_image_rejects_invalid_attachment(
    attachment: Attachment, client: SpaceXAISubscriptionClient, websession: MagicMock
) -> None:
    """Reject edit references the endpoint cannot consume."""
    with pytest.raises(ValueError, match=r"Unsupported|require data"):
        await client.async_edit_image(
            "access-token",
            model="grok-imagine-image-2.0",
            prompt="Edit",
            images=[attachment],
        )
    websession.post.assert_not_called()


@pytest.mark.parametrize(
    ("side_effect", "expected_error"),
    [
        pytest.param(TimeoutError(), RequestTimeoutError, id="timeout"),
        pytest.param(ClientError(), ConnectionFailureError, id="connection"),
    ],
)
async def test_generate_image_transport_error(
    client: SpaceXAISubscriptionClient,
    expected_error: type[SpaceXAISubscriptionError],
    side_effect: Exception,
    websession: MagicMock,
) -> None:
    """Translate image endpoint transport failures."""
    websession.post.side_effect = side_effect

    with pytest.raises(expected_error):
        await client.async_generate_image(
            "access-token", model="grok-imagine-image-2.0", prompt="Image"
        )


@pytest.mark.parametrize(
    ("status", "expected_error"),
    [
        pytest.param(401, AuthenticationError, id="authentication"),
        pytest.param(403, PermissionDeniedError, id="permission_denied"),
        pytest.param(426, UpgradeRequiredError, id="upgrade"),
        pytest.param(429, RateLimitError, id="rate_limit"),
        pytest.param(500, ConnectionFailureError, id="server"),
    ],
)
async def test_generate_image_http_error(
    client: SpaceXAISubscriptionClient,
    expected_error: type[SpaceXAISubscriptionError],
    status: int,
    websession: MagicMock,
) -> None:
    """Translate image endpoint HTTP failures."""
    websession.post.return_value = MockResponse(status, {"error": "failed"})

    with pytest.raises(expected_error):
        await client.async_generate_image(
            "access-token", model="grok-imagine-image-2.0", prompt="Image"
        )


@pytest.mark.parametrize(
    "payload",
    [
        pytest.param([], id="not_object"),
        pytest.param({}, id="missing_data"),
        pytest.param({"data": ["image"]}, id="invalid_entry"),
        pytest.param({"data": [{}]}, id="missing_image"),
        pytest.param({"data": [{"b64_json": "%%%"}]}, id="invalid_base64"),
        pytest.param({"data": [{"b64_json": ""}]}, id="empty_image"),
        pytest.param(
            {"data": [{"b64_json": base64.b64encode(b"unknown").decode()}]},
            id="unknown_type",
        ),
        pytest.param(
            {
                "data": [
                    {
                        "b64_json": base64.b64encode(b"\xff\xd8\xffimage").decode(),
                        "revised_prompt": 42,
                    }
                ]
            },
            id="invalid_revised_prompt",
        ),
    ],
)
async def test_generate_image_rejects_invalid_response(
    client: SpaceXAISubscriptionClient, payload: object, websession: MagicMock
) -> None:
    """Reject malformed image responses."""
    websession.post.return_value = MockResponse(200, payload)

    with pytest.raises(InvalidResponseError):
        await client.async_generate_image(
            "access-token", model="grok-imagine-image-2.0", prompt="Image"
        )


@pytest.mark.parametrize(
    ("data", "provider_type", "expected_type"),
    [
        pytest.param(b"RIFF0000WEBPdata", None, "image/webp", id="webp"),
        pytest.param(b"image", "image/avif", "image/avif", id="provider"),
    ],
)
async def test_generate_image_media_type(
    client: SpaceXAISubscriptionClient,
    data: bytes,
    expected_type: str,
    provider_type: str | None,
    websession: MagicMock,
) -> None:
    """Detect supported image output types."""
    websession.post.return_value = MockResponse(
        200,
        {
            "data": [
                {
                    "b64_json": base64.b64encode(data).decode(),
                    "mime_type": provider_type,
                }
            ]
        },
    )

    result = await client.async_generate_image(
        "access-token", model="grok-imagine-image-2.0", prompt="Image"
    )

    assert result.media_type == expected_type


async def test_generate_image_rejects_oversized_output(
    client: SpaceXAISubscriptionClient, websession: MagicMock
) -> None:
    """Bound decoded image output size."""
    websession.post.return_value = MockResponse(
        200,
        {"data": [{"b64_json": base64.b64encode(b"\xff\xd8\xffdata").decode()}]},
    )

    with (
        patch("_client.client.MAX_IMAGE_SIZE", 4),
        pytest.raises(InvalidResponseError),
    ):
        await client.async_generate_image(
            "access-token", model="grok-imagine-image-2.0", prompt="Image"
        )


@pytest.mark.parametrize(("sdk_error", "expected_error"), SDK_ERRORS)
async def test_completion_error(
    client: SpaceXAISubscriptionClient,
    expected_error: type[SpaceXAISubscriptionError],
    sdk: MagicMock,
    sdk_error: openai.OpenAIError,
) -> None:
    """Translate completion SDK failures."""
    sdk.responses.create.side_effect = sdk_error

    with pytest.raises(expected_error):
        await client.async_create_response(
            "access-token",
            model="grok-4.6",
            input_data=[],
            tools=[],
        )


async def test_completion_logs_rejection_status_only(
    client: SpaceXAISubscriptionClient, sdk: MagicMock, caplog: pytest.LogCaptureFixture
) -> None:
    """Record the HTTP status without logging provider or device details."""
    sdk.responses.create.side_effect = openai.BadRequestError(
        "private provider details",
        response=Response(400, request=_REQUEST),
        body={"test": "private payload"},
    )

    with pytest.raises(SpaceXAISubscriptionError):
        await client.async_create_response(
            "synthetic-token", model="grok-4.7", input_data=[], tools=[]
        )

    assert "Grok Responses request failed with HTTP 400" in caplog.text
    assert "private provider details" not in caplog.text
    assert "private payload" not in caplog.text


@pytest.mark.parametrize(
    ("status", "expected"),
    [(408, RequestTimeoutError), (503, ConnectionFailureError)],
)
async def test_completion_transient_http_failure(
    client: SpaceXAISubscriptionClient,
    sdk: MagicMock,
    status: int,
    expected: type[SpaceXAISubscriptionError],
) -> None:
    """Keep transient Responses HTTP failures distinct from rejected requests."""
    response = Response(status, request=_REQUEST)
    sdk.responses.create.side_effect = openai.APIStatusError(
        "failed", response=response, body=None
    )
    with pytest.raises(expected):
        await client.async_create_response(
            "synthetic-token", model="grok-4.7", input_data=[], tools=[]
        )


@pytest.mark.parametrize(
    "response",
    [
        pytest.param(
            MagicMock(status="completed", output=[], output_text=""), id="empty"
        ),
        pytest.param(
            MagicMock(
                status="completed",
                output=[
                    ResponseFunctionToolCall(
                        arguments="not-json",
                        call_id="call-1",
                        name="HassTurnOn",
                        type="function_call",
                    )
                ],
                output_text="",
            ),
            id="invalid_json",
        ),
        pytest.param(
            MagicMock(
                status="completed",
                output=[
                    ResponseFunctionToolCall(
                        arguments="[]",
                        call_id="call-1",
                        name="HassTurnOn",
                        type="function_call",
                    )
                ],
                output_text="",
            ),
            id="invalid_arguments",
        ),
        pytest.param(
            MagicMock(
                status="completed",
                output=[
                    ResponseFunctionToolCall(
                        arguments="{}",
                        call_id="",
                        name="HassTurnOn",
                        type="function_call",
                    )
                ],
                output_text="",
            ),
            id="missing_call_id",
        ),
        pytest.param(
            MagicMock(
                status="completed",
                output=[
                    ResponseFunctionToolCall(
                        arguments="{}",
                        call_id="call-1",
                        name="",
                        type="function_call",
                    )
                ],
                output_text="",
            ),
            id="missing_tool_name",
        ),
    ],
)
async def test_completion_invalid_response(
    client: SpaceXAISubscriptionClient,
    response: MagicMock,
    sdk: MagicMock,
) -> None:
    """Reject malformed completion responses."""
    sdk.responses.create.return_value = response

    with pytest.raises(InvalidResponseError):
        await client.async_create_response(
            "access-token",
            model="grok-4.6",
            input_data=[],
            tools=[],
        )


@pytest.mark.parametrize(
    "transcript", ["Turn on the lamp", ""], ids=["spoken", "silence"]
)
async def test_transcribe(
    client: SpaceXAISubscriptionClient, websession: MagicMock, transcript: str
) -> None:
    """Preserve provider transcripts, including a successful empty result."""
    websession.post.return_value = MockResponse(200, {"text": transcript})

    text = await client.async_transcribe(
        "access-token",
        audio=b"audio",
        filename="speech.wav",
        media_type="audio/wav",
        language="en",
    )

    assert text == transcript
    request = websession.post.call_args
    assert request.args == (STT_URL,)
    assert request.kwargs["headers"] == {"Authorization": "Bearer access-token"}
    assert request.kwargs["timeout"].total == SPEECH_TIMEOUT
    fields = request.kwargs["data"]._fields
    assert [field[0]["name"] for field in fields] == ["format", "language", "file"]
    assert fields[-1][0]["filename"] == "speech.wav"
    assert fields[-1][2] == b"audio"


async def test_transcribe_without_language(
    client: SpaceXAISubscriptionClient, websession: MagicMock
) -> None:
    """Let the service detect language without requesting formatting."""
    websession.post.return_value = MockResponse(200, {"text": "Turn on the lamp"})

    await client.async_transcribe(
        "access-token",
        audio=b"audio",
        filename="speech.wav",
        media_type="audio/wav",
    )

    fields = websession.post.call_args.kwargs["data"]._fields
    assert [field[0]["name"] for field in fields] == ["file"]


@pytest.mark.parametrize(
    ("payload", "status", "expected_error"),
    [
        pytest.param({}, 200, InvalidResponseError, id="missing_text"),
        pytest.param({"text": None}, 200, InvalidResponseError, id="null_text"),
        pytest.param(ValueError(), 200, InvalidResponseError, id="invalid_json"),
        pytest.param(
            {"error": "invalid_token"}, 401, AuthenticationError, id="authentication"
        ),
        pytest.param(
            {"error": "forbidden"},
            403,
            PermissionDeniedError,
            id="permission_denied",
        ),
    ],
)
async def test_transcribe_error(
    client: SpaceXAISubscriptionClient,
    expected_error: type[SpaceXAISubscriptionError],
    payload: object,
    status: int,
    websession: MagicMock,
) -> None:
    """Reject malformed and failed transcription responses."""
    websession.post.return_value = MockResponse(status, payload)

    with pytest.raises(expected_error):
        await client.async_transcribe(
            "access-token",
            audio=b"audio",
            filename="speech.wav",
            media_type="audio/wav",
        )


@pytest.mark.parametrize(
    ("kwargs", "match"),
    [
        pytest.param({"audio": b""}, "1-", id="empty_audio"),
        pytest.param({"filename": ""}, "filename", id="empty_filename"),
        pytest.param({"media_type": ""}, "media type", id="empty_media_type"),
        pytest.param({"language": ""}, "language", id="empty_language"),
    ],
)
async def test_transcribe_validation(
    client: SpaceXAISubscriptionClient,
    kwargs: dict[str, Any],
    match: str,
    websession: MagicMock,
) -> None:
    """Validate transcription inputs before making a request."""
    arguments: dict[str, Any] = {
        "audio": b"audio",
        "filename": "speech.wav",
        "media_type": "audio/wav",
        **kwargs,
    }

    with pytest.raises(ValueError, match=match):
        await client.async_transcribe("access-token", **arguments)

    websession.post.assert_not_called()


async def test_transcribe_oversized_input(
    client: SpaceXAISubscriptionClient, websession: MagicMock
) -> None:
    """Bound transcription audio held in memory."""
    with (
        patch("_client.client.MAX_STT_SIZE", 1),
        pytest.raises(ValueError, match="1-1"),
    ):
        await client.async_transcribe(
            "access-token",
            audio=b"too-large",
            filename="speech.wav",
            media_type="audio/wav",
        )

    websession.post.assert_not_called()


@pytest.mark.parametrize(
    ("side_effect", "expected_error"),
    [
        pytest.param(TimeoutError(), RequestTimeoutError, id="timeout"),
        pytest.param(ClientError(), ConnectionFailureError, id="connection"),
    ],
)
async def test_transcribe_transport_error(
    client: SpaceXAISubscriptionClient,
    expected_error: type[SpaceXAISubscriptionError],
    side_effect: Exception,
    websession: MagicMock,
) -> None:
    """Translate transcription transport failures."""
    websession.post.side_effect = side_effect

    with pytest.raises(expected_error):
        await client.async_transcribe(
            "access-token",
            audio=b"audio",
            filename="speech.ogg",
            media_type="audio/ogg",
        )


async def test_synthesize_speech(
    client: SpaceXAISubscriptionClient, websession: MagicMock
) -> None:
    """Return synthesized speech bytes."""
    websession.post.return_value = MockResponse(200, b"speech")

    audio = await client.async_synthesize_speech(
        "access-token",
        text="Welcome home",
        voice_id="eve",
        language="en",
        speed=1.1,
        codec="wav",
    )

    assert audio == b"speech"
    request = websession.post.call_args
    assert request.args == (TTS_URL,)
    assert request.kwargs["headers"] == {"Authorization": "Bearer access-token"}
    assert request.kwargs["timeout"].total == SPEECH_TIMEOUT
    assert request.kwargs["json"] == {
        "text": "Welcome home",
        "voice_id": "eve",
        "language": "en",
        "speed": 1.1,
        "output_format": {"codec": "wav"},
    }


async def test_synthesize_speech_waits_for_complete_stream(
    client: SpaceXAISubscriptionClient, websession: MagicMock
) -> None:
    """Do not return the first audio chunk before the response ends."""
    response = MockResponse(200, b"")
    response.content = StreamReader(MagicMock(_reading_paused=False), limit=65536)
    response.content.feed_data(b"first")
    loop = asyncio.get_running_loop()
    loop.call_soon(response.content.feed_data, b"second")
    loop.call_soon(response.content.feed_eof)
    websession.post.return_value = response

    audio = await client.async_synthesize_speech(
        "access-token", text="Welcome home", voice_id="eve", language="en"
    )

    assert audio == b"firstsecond"


@pytest.mark.parametrize(
    ("error", "expected_error"),
    [
        pytest.param(TimeoutError(), RequestTimeoutError, id="timeout"),
        pytest.param(ClientError(), ConnectionFailureError, id="connection"),
    ],
)
async def test_synthesize_speech_rejects_interrupted_stream(
    client: SpaceXAISubscriptionClient,
    error: Exception,
    expected_error: type[SpaceXAISubscriptionError],
    websession: MagicMock,
) -> None:
    """Do not return partial audio when a later network read fails."""
    response = MockResponse(200, b"")
    response.content = StreamReader(MagicMock(_reading_paused=False), limit=65536)
    response.content.feed_data(b"first")
    asyncio.get_running_loop().call_soon(response.content.set_exception, error)
    websession.post.return_value = response

    with pytest.raises(expected_error):
        await client.async_synthesize_speech(
            "access-token", text="Welcome home", voice_id="eve", language="en"
        )


async def test_synthesize_speech_bounds_complete_stream(
    client: SpaceXAISubscriptionClient, websession: MagicMock
) -> None:
    """Enforce the size limit across all audio chunks."""
    response = MockResponse(200, b"")
    response.content = StreamReader(MagicMock(_reading_paused=False), limit=65536)
    response.content.feed_data(b"first")
    loop = asyncio.get_running_loop()
    loop.call_soon(response.content.feed_data, b"second")
    loop.call_soon(response.content.feed_eof)
    websession.post.return_value = response

    with (
        patch("_client.client.MAX_TTS_SIZE", 8),
        pytest.raises(InvalidResponseError),
    ):
        await client.async_synthesize_speech(
            "access-token", text="Welcome home", voice_id="eve", language="en"
        )


@pytest.mark.parametrize(
    ("kwargs", "match"),
    [
        pytest.param({"text": ""}, "1-15000", id="empty_text"),
        pytest.param({"text": "x" * 15001}, "1-15000", id="long_text"),
        pytest.param({"speed": 0.6}, "between 0.7", id="slow"),
        pytest.param({"speed": 1.6}, "between 0.7", id="fast"),
        pytest.param({"voice_id": ""}, "voice", id="empty_voice"),
        pytest.param({"language": ""}, "language", id="empty_language"),
        pytest.param({"codec": "flac"}, "Unsupported", id="codec"),
    ],
)
async def test_synthesize_speech_validation(
    client: SpaceXAISubscriptionClient,
    kwargs: dict[str, Any],
    match: str,
    websession: MagicMock,
) -> None:
    """Validate synthesis inputs before making a request."""
    arguments: dict[str, Any] = {
        "text": "Hello",
        "voice_id": "eve",
        "language": "en",
        **kwargs,
    }

    with pytest.raises(ValueError, match=match):
        await client.async_synthesize_speech("access-token", **arguments)

    websession.post.assert_not_called()


@pytest.mark.parametrize(
    ("side_effect", "expected_error"),
    [
        pytest.param(TimeoutError(), RequestTimeoutError, id="timeout"),
        pytest.param(ClientError(), ConnectionFailureError, id="connection"),
    ],
)
async def test_synthesize_speech_transport_error(
    client: SpaceXAISubscriptionClient,
    expected_error: type[SpaceXAISubscriptionError],
    side_effect: Exception,
    websession: MagicMock,
) -> None:
    """Translate synthesis transport failures."""
    websession.post.side_effect = side_effect

    with pytest.raises(expected_error):
        await client.async_synthesize_speech(
            "access-token", text="Hello", voice_id="eve", language="en"
        )


@pytest.mark.parametrize(
    ("payload", "status", "expected_error"),
    [
        pytest.param(b"", 200, InvalidResponseError, id="empty_audio"),
        pytest.param(
            {"error": "invalid_token"}, 401, AuthenticationError, id="authentication"
        ),
        pytest.param(
            {"error": "forbidden"},
            403,
            PermissionDeniedError,
            id="permission_denied",
        ),
    ],
)
async def test_synthesize_speech_error(
    client: SpaceXAISubscriptionClient,
    expected_error: type[SpaceXAISubscriptionError],
    payload: object,
    status: int,
    websession: MagicMock,
) -> None:
    """Reject empty audio and failed synthesis responses."""
    websession.post.return_value = MockResponse(status, payload)

    with pytest.raises(expected_error):
        await client.async_synthesize_speech(
            "access-token", text="Hello", voice_id="eve", language="en"
        )


async def test_synthesize_speech_oversized_response(
    client: SpaceXAISubscriptionClient, websession: MagicMock
) -> None:
    """Bound synthesized speech held in memory."""
    websession.post.return_value = MockResponse(200, b"too-large")

    with (
        patch("_client.client.MAX_TTS_SIZE", 1),
        pytest.raises(InvalidResponseError),
    ):
        await client.async_synthesize_speech(
            "access-token", text="Hello", voice_id="eve", language="en"
        )


async def test_generate_video(
    client: SpaceXAISubscriptionClient, websession: MagicMock
) -> None:
    """Start, poll, and normalize a deferred video generation."""
    websession.post.return_value = MockResponse(200, {"request_id": "request-1"})
    websession.get.side_effect = [
        MockResponse(200, {"status": "pending"}),
        MockResponse(
            200,
            {
                "status": "done",
                "video": {
                    "url": "https://vidgen.x.ai/video.mp4",
                    "duration": 8,
                    "respect_moderation": True,
                },
                "model": "grok-imagine-video-1.5",
            },
        ),
    ]

    with patch("_client.client.asyncio.sleep", new=AsyncMock()) as sleep:
        result = await client.async_generate_video(
            "access-token",
            model="grok-imagine-video-1.5",
            prompt="A calm lake at sunrise",
            image_url="data:image/jpeg;base64,aW1hZ2U=",
            duration=8,
            aspect_ratio="16:9",
            resolution="1080p",
        )

    assert result == GeneratedVideo(
        url="https://vidgen.x.ai/video.mp4",
        model="grok-imagine-video-1.5",
        duration=8,
        respect_moderation=True,
    )
    request = websession.post.call_args
    assert request.args == (VIDEO_GENERATIONS_URL,)
    assert request.kwargs["headers"] == {"Authorization": "Bearer access-token"}
    assert request.kwargs["timeout"].total == VIDEO_REQUEST_TIMEOUT
    assert request.kwargs["json"] == {
        "model": "grok-imagine-video-1.5",
        "prompt": "A calm lake at sunrise",
        "image": {"url": "data:image/jpeg;base64,aW1hZ2U="},
        "duration": 8,
        "aspect_ratio": "16:9",
        "resolution": "1080p",
    }
    assert [call.args for call in websession.get.call_args_list] == [
        (f"{VIDEOS_URL}/request-1",),
        (f"{VIDEOS_URL}/request-1",),
    ]
    sleep.assert_awaited_once()


async def test_generate_video_uses_only_required_fields(
    client: SpaceXAISubscriptionClient, websession: MagicMock
) -> None:
    """Omit unset optional video generation fields."""
    websession.post.return_value = MockResponse(200, {"request_id": "request-1"})
    websession.get.return_value = MockResponse(
        200,
        {
            "status": "done",
            "video": {
                "url": "https://vidgen.x.ai/video.mp4",
                "duration": 5,
                "respect_moderation": True,
            },
        },
    )

    result = await client.async_generate_video(
        "access-token", model="video-model", prompt="A red ball"
    )

    assert result.model == "video-model"
    assert websession.post.call_args.kwargs["json"] == {
        "model": "video-model",
        "prompt": "A red ball",
    }


@pytest.mark.parametrize(
    ("kwargs", "match"),
    [
        pytest.param({"model": ""}, "model", id="model"),
        pytest.param({"prompt": ""}, "prompt", id="prompt"),
        pytest.param({"image_url": ""}, "image URL", id="image_url"),
        pytest.param({"duration": 0}, "between 1 and 15", id="short"),
        pytest.param({"duration": 16}, "between 1 and 15", id="long"),
        pytest.param({"aspect_ratio": "2:1"}, "aspect ratio", id="ratio"),
        pytest.param({"resolution": "4k"}, "resolution", id="resolution"),
    ],
)
async def test_generate_video_validation(
    client: SpaceXAISubscriptionClient,
    kwargs: dict[str, Any],
    match: str,
    websession: MagicMock,
) -> None:
    """Validate video generation inputs before making a request."""
    arguments: dict[str, Any] = {
        "model": "video-model",
        "prompt": "A red ball",
        **kwargs,
    }

    with pytest.raises(ValueError, match=match):
        await client.async_generate_video("access-token", **arguments)

    websession.post.assert_not_called()


@pytest.mark.parametrize(
    ("payload", "expected_error"),
    [
        pytest.param({}, InvalidResponseError, id="missing_request_id"),
        pytest.param({"request_id": ""}, InvalidResponseError, id="empty_request_id"),
    ],
)
async def test_generate_video_rejects_invalid_start(
    client: SpaceXAISubscriptionClient,
    expected_error: type[SpaceXAISubscriptionError],
    payload: object,
    websession: MagicMock,
) -> None:
    """Reject malformed video generation start responses."""
    websession.post.return_value = MockResponse(200, payload)

    with pytest.raises(expected_error):
        await client.async_generate_video(
            "access-token", model="video-model", prompt="A red ball"
        )


@pytest.mark.parametrize(
    ("payload", "expected_error"),
    [
        pytest.param({"status": "failed"}, SpaceXAISubscriptionError, id="failed"),
        pytest.param({"status": "expired"}, SpaceXAISubscriptionError, id="expired"),
        pytest.param({"status": "queued"}, InvalidResponseError, id="unknown_status"),
        pytest.param({}, InvalidResponseError, id="missing_status"),
        pytest.param(
            {
                "status": "done",
                "video": {
                    "url": "http://vidgen.x.ai/video.mp4",
                    "duration": 5,
                    "respect_moderation": True,
                },
            },
            InvalidResponseError,
            id="insecure_url",
        ),
        pytest.param(
            {
                "status": "done",
                "video": {
                    "url": "https://vidgen.x.ai/video.mp4",
                    "duration": True,
                    "respect_moderation": True,
                },
            },
            InvalidResponseError,
            id="boolean_duration",
        ),
    ],
)
async def test_generate_video_rejects_failed_or_invalid_result(
    client: SpaceXAISubscriptionClient,
    expected_error: type[SpaceXAISubscriptionError],
    payload: object,
    websession: MagicMock,
) -> None:
    """Reject failed and malformed deferred video results."""
    websession.post.return_value = MockResponse(200, {"request_id": "request-1"})
    websession.get.return_value = MockResponse(200, payload)

    with pytest.raises(expected_error):
        await client.async_generate_video(
            "access-token", model="video-model", prompt="A red ball"
        )


@pytest.mark.parametrize(
    ("method", "side_effect", "expected_error"),
    [
        pytest.param("post", TimeoutError(), RequestTimeoutError, id="start_timeout"),
        pytest.param(
            "post", ClientError(), ConnectionFailureError, id="start_connection"
        ),
        pytest.param("get", TimeoutError(), RequestTimeoutError, id="poll_timeout"),
        pytest.param(
            "get", ClientError(), ConnectionFailureError, id="poll_connection"
        ),
    ],
)
async def test_generate_video_transport_error(
    client: SpaceXAISubscriptionClient,
    expected_error: type[SpaceXAISubscriptionError],
    method: str,
    side_effect: Exception,
    websession: MagicMock,
) -> None:
    """Translate video generation transport failures."""
    if method == "post":
        websession.post.side_effect = side_effect
    else:
        websession.post.return_value = MockResponse(200, {"request_id": "request-1"})
        websession.get.side_effect = side_effect

    with pytest.raises(expected_error):
        await client.async_generate_video(
            "access-token", model="video-model", prompt="A red ball"
        )


@pytest.mark.parametrize(
    ("status", "expected_error"),
    [
        pytest.param(401, AuthenticationError, id="authentication"),
        pytest.param(403, PermissionDeniedError, id="permission_denied"),
        pytest.param(426, UpgradeRequiredError, id="upgrade"),
        pytest.param(429, RateLimitError, id="rate_limit"),
        pytest.param(500, ConnectionFailureError, id="server"),
    ],
)
async def test_generate_video_start_http_error(
    client: SpaceXAISubscriptionClient,
    expected_error: type[SpaceXAISubscriptionError],
    status: int,
    websession: MagicMock,
) -> None:
    """Translate video-generation start HTTP failures."""
    websession.post.return_value = MockResponse(status, {"error": "failed"})

    with pytest.raises(expected_error):
        await client.async_generate_video(
            "access-token", model="video-model", prompt="A red ball"
        )


@pytest.mark.parametrize(
    ("status", "expected_error"),
    [
        pytest.param(401, AuthenticationError, id="authentication"),
        pytest.param(403, PermissionDeniedError, id="permission_denied"),
        pytest.param(426, UpgradeRequiredError, id="upgrade"),
        pytest.param(429, RateLimitError, id="rate_limit"),
        pytest.param(500, ConnectionFailureError, id="server"),
    ],
)
async def test_generate_video_poll_http_error(
    client: SpaceXAISubscriptionClient,
    expected_error: type[SpaceXAISubscriptionError],
    status: int,
    websession: MagicMock,
) -> None:
    """Translate deferred video polling HTTP failures."""
    websession.post.return_value = MockResponse(200, {"request_id": "request-1"})
    websession.get.return_value = MockResponse(status, {"error": "failed"})

    with pytest.raises(expected_error):
        await client.async_generate_video(
            "access-token", model="video-model", prompt="A red ball"
        )


@pytest.fixture
def wire_requests() -> list[dict[str, Any]]:
    """Capture requests sent by the real SDK."""
    return []


@pytest.fixture
def wire_status() -> str:
    return "completed"


@pytest.fixture
async def wire_client(
    wire_output: object, wire_requests: list[dict[str, Any]], wire_status: str
) -> AsyncGenerator[SpaceXAISubscriptionClient]:
    """Use the real SDK to decode synthetic HTTP responses."""

    def respond(request: Request) -> Response:
        assert request.method == "POST"
        assert request.url.path == "/v1/responses"
        wire_requests.append(json.loads(request.content))
        return Response(
            200,
            json={
                "id": "response-1",
                "object": "response",
                "created_at": 0,
                "status": wire_status,
                "model": "grok-4.6",
                "output": wire_output,
            },
        )

    async with (
        ClientSession() as websession,
        AsyncClient(transport=MockTransport(respond)) as http_client,
    ):
        yield SpaceXAISubscriptionClient(websession, http_client)


@pytest.mark.parametrize(
    ("wire_output", "tools"),
    [
        pytest.param(None, [], id="null-output"),
        pytest.param({}, [], id="object-output"),
        pytest.param([None], [], id="null-item"),
        pytest.param(
            [{"type": "message", "role": "assistant", "content": None}],
            [],
            id="null-message-content",
        ),
        pytest.param(
            [
                {
                    "type": "message",
                    "role": "assistant",
                    "content": [{"type": "output_text", "text": 123}],
                }
            ],
            [],
            id="non-string-text",
        ),
        pytest.param(
            [{"type": "function_call", "name": "HassTurnOn", "arguments": "{}"}],
            [Tool("HassTurnOn", None, {})],
            id="missing-call-id",
        ),
        pytest.param(
            [
                {
                    "type": "function_call",
                    "call_id": 123,
                    "name": "HassTurnOn",
                    "arguments": "{}",
                }
            ],
            [Tool("HassTurnOn", None, {})],
            id="non-string-call-id",
        ),
        pytest.param(
            [
                {
                    "type": "function_call",
                    "call_id": "call-1",
                    "name": {"invalid": "name"},
                    "arguments": "{}",
                }
            ],
            [Tool("HassTurnOn", None, {})],
            id="non-string-tool-name",
        ),
        pytest.param(
            [
                {
                    "type": "function_call",
                    "call_id": "call-1",
                    "name": "HassTurnOn",
                    "arguments": None,
                }
            ],
            [Tool("HassTurnOn", None, {})],
            id="null-arguments",
        ),
        pytest.param(
            [
                {
                    "type": "function_call",
                    "call_id": "call-1",
                    "name": "HassTurnOn",
                    "arguments": "{}",
                }
            ],
            [],
            id="no-tools-offered",
        ),
        pytest.param(
            [
                {
                    "type": "function_call",
                    "call_id": "call-1",
                    "name": "NotOffered",
                    "arguments": "{}",
                }
            ],
            [Tool("HassTurnOn", None, {})],
            id="different-tool-offered",
        ),
        pytest.param(
            [
                {
                    "type": "function_call",
                    "call_id": "call-1",
                    "name": "web_search",
                    "arguments": "{}",
                }
            ],
            [BuiltinTool("web_search")],
            id="hosted-tool-is-not-local-function",
        ),
    ],
)
async def test_completion_rejects_invalid_wire_response(
    wire_client: SpaceXAISubscriptionClient, tools: Sequence[ResponseTool]
) -> None:
    """Reject malformed SDK fields and tools absent from the actual request."""
    with pytest.raises(InvalidResponseError):
        await wire_client.async_create_response(
            "access-token",
            model="grok-4.6",
            input_data=[Message("user", "Hello")],
            tools=tools,
        )


@pytest.mark.parametrize(
    ("wire_status", "wire_output"),
    [
        (
            "incomplete",
            [
                {
                    "type": "function_call",
                    "call_id": "tool-1",
                    "name": "read",
                    "arguments": "{}",
                }
            ],
        ),
        (
            "completed",
            [
                {
                    "type": "function_call",
                    "status": "incomplete",
                    "call_id": "tool-1",
                    "name": "read",
                    "arguments": "{}",
                }
            ],
        ),
        (
            "completed",
            [
                {
                    "type": "function_call",
                    "call_id": "tool-1",
                    "name": "read",
                    "arguments": "{}",
                }
            ]
            * 2,
        ),
    ],
    ids=["incomplete-response", "incomplete-function", "duplicate-call-id"],
)
async def test_incomplete_or_ambiguous_calls_are_never_dispatched(
    wire_client: SpaceXAISubscriptionClient,
) -> None:
    """Reject unusable calls even if their names and arguments are valid."""
    with pytest.raises(InvalidResponseError):
        await wire_client.async_create_response(
            "access-token",
            model="grok-4.6",
            input_data=[Message("user", "Read state")],
            tools=[Tool("read", None, {})],
        )


@pytest.mark.parametrize(
    ("wire_output", "tools", "expected"),
    [
        pytest.param(
            [
                {
                    "type": "message",
                    "role": "assistant",
                    "content": [{"type": "output_text", "text": "Hello"}],
                }
            ],
            [],
            Completion("Hello", ()),
            id="text-without-tools",
        ),
        pytest.param(
            [
                {
                    "type": "function_call",
                    "call_id": "call-1",
                    "name": "HassTurnOn",
                    "arguments": '{"area":"kitchen"}',
                }
            ],
            [Tool("HassTurnOn", None, {})],
            Completion("", (ToolCall("call-1", "HassTurnOn", {"area": "kitchen"}),)),
            id="offered-tool",
        ),
        pytest.param(
            [
                {
                    "type": "reasoning",
                    "id": "reasoning-1",
                    "summary": [],
                    "encrypted_content": "opaque-content",
                },
                {
                    "type": "web_search_call",
                    "id": "search-1",
                    "status": "completed",
                    "action": {"type": "search", "query": "example"},
                },
                {
                    "type": "code_interpreter_call",
                    "id": "code-1",
                    "status": "completed",
                    "container_id": "container-1",
                    "code": "print(1)",
                    "outputs": [{"type": "logs", "logs": "1"}],
                },
                {
                    "type": "message",
                    "role": "assistant",
                    "content": [{"type": "output_text", "text": "Found"}],
                },
            ],
            [
                BuiltinTool("web_search"),
                BuiltinTool("x_search"),
                BuiltinTool("code_interpreter"),
            ],
            Completion("Found", ()),
            id="hosted-tools-only",
        ),
        pytest.param(
            [
                {
                    "type": "web_search_call",
                    "id": "search-1",
                    "status": "completed",
                    "action": {"type": "search", "query": "example"},
                },
                {
                    "type": "function_call",
                    "call_id": "call-1",
                    "name": "HassTurnOn",
                    "arguments": "{}",
                },
            ],
            [BuiltinTool("web_search"), Tool("HassTurnOn", None, {})],
            Completion("", (ToolCall("call-1", "HassTurnOn", {}),)),
            id="hosted-and-local-tools",
        ),
    ],
)
async def test_completion_accepts_valid_wire_response(
    wire_client: SpaceXAISubscriptionClient,
    wire_output: list[dict[str, Any]],
    wire_requests: list[dict[str, Any]],
    tools: Sequence[ResponseTool],
    expected: Completion,
) -> None:
    """Replay provider items unchanged and answer only local tool calls."""
    input_data = [Message("user", "Hello")]
    completion = await wire_client.async_create_response(
        "access-token",
        model="grok-4.6",
        input_data=input_data,
        tools=tools,
        prompt_cache_key="fixture-session",
    )
    assert completion.text == expected.text
    assert completion.tool_calls == expected.tool_calls
    assert [item.data for item in completion.output] == wire_output

    tool_results = [
        ToolResult(call.id, '{"ok":true}') for call in completion.tool_calls
    ]
    await wire_client.async_create_response(
        "access-token",
        model="grok-4.6",
        input_data=[
            *input_data,
            *completion.output,
            *tool_results,
            Message("user", "Continue"),
        ],
        tools=tools,
        prompt_cache_key="fixture-session",
    )
    first, follow_up = wire_requests
    for request in (first, follow_up):
        assert request["include"] == ["reasoning.encrypted_content"]
        assert request["prompt_cache_key"] == "fixture-session"
        assert request["store"] is False
        assert "previous_response_id" not in request
    assert follow_up["input"] == [
        *first["input"],
        *wire_output,
        *[
            {
                "type": "function_call_output",
                "call_id": result.call_id,
                "output": result.output,
            }
            for result in tool_results
        ],
        {"type": "message", "role": "user", "content": "Continue"},
    ]


@pytest.mark.parametrize("status", [307, 308])
@pytest.mark.parametrize(
    "operation",
    ["device", "token", "userinfo", "image", "video", "transcription", "speech"],
)
async def test_fixed_endpoint_redirect_is_rejected(
    status: int,
    operation: str,
) -> None:
    """Exercise real aiohttp transport with loopback-only fake credentials."""
    received: list[str] = []
    origins: list[str] = []

    async def target(request: web.Request) -> web.Response:
        received.append(request.method)
        return web.json_response({})

    target_app = web.Application()
    target_app.router.add_route("*", "/target", target)
    async with TestServer(target_app) as target_server:

        async def redirect(request: web.Request) -> web.Response:
            origins.append(request.method)
            return web.Response(
                status=status,
                headers={"Location": str(target_server.make_url("/target"))},
            )

        origin_app = web.Application()
        origin_app.router.add_route("*", "/auth", redirect)
        async with TestServer(origin_app) as origin_server, ClientSession() as session:
            url = str(origin_server.make_url("/auth"))
            constant = {
                "device": "DEVICE_CODE_URL",
                "token": "TOKEN_URL",
                "userinfo": "USERINFO_URL",
                "image": "IMAGES_URL",
                "video": "VIDEO_GENERATIONS_URL",
                "transcription": "STT_URL",
                "speech": "TTS_URL",
            }[operation]
            client = SpaceXAISubscriptionClient(session, MagicMock())
            with patch(f"_client.client.{constant}", url):
                if operation == "device":
                    call = client.async_request_device_authorization()
                elif operation == "token":
                    call = client.async_poll_device_token(_authorization())
                elif operation == "userinfo":
                    call = client.async_get_account("loopback-fake-token")
                elif operation == "image":
                    call = client.async_generate_image(
                        "loopback-fake-token", model="fixture", prompt="Fixture"
                    )
                elif operation == "video":
                    call = client.async_generate_video(
                        "loopback-fake-token", model="fixture", prompt="Fixture"
                    )
                elif operation == "transcription":
                    call = client.async_transcribe(
                        "loopback-fake-token",
                        audio=b"fixture audio",
                        filename="fixture.wav",
                        media_type="audio/wav",
                    )
                else:
                    call = client.async_synthesize_speech(
                        "loopback-fake-token",
                        text="Fixture",
                        voice_id="fixture",
                        language="en",
                    )
                with pytest.raises(SpaceXAISubscriptionError):
                    await call
            assert origins == ["GET" if operation == "userinfo" else "POST"]
            assert received == []
            # Positive control proves the target is live and counting requests.
            async with session.get(target_server.make_url("/target")) as response:
                assert response.status == 200
            assert received == ["GET"]
