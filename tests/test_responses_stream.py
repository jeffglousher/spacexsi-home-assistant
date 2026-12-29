"""Verify streamed Responses and their native Assist lifecycle."""

import asyncio
import json
from collections.abc import AsyncGenerator
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from aiohttp import ClientSession
from homeassistant.components import conversation
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import llm
from httpx2 import AsyncClient, MockTransport, Request, Response

from custom_components.spacexsi._client import (
    Completion,
    InvalidResponseError,
    Message,
    ResponseItem,
    SpaceXAISubscriptionClient,
    SpaceXAISubscriptionError,
    StreamingUnavailableError,
    Tool,
    ToolCall,
)
from custom_components.spacexsi.conversation import (
    _add_streamed_response,
    _async_handle_chat_log,
    _ReplayHistory,
)
from custom_components.spacexsi.models import ResponseStats


def _event(kind: str, **data: object) -> str:
    """Encode a Responses server-sent event."""
    return f"event: {kind}\ndata: {json.dumps({'type': kind, **data})}\n\n"


@pytest.mark.parametrize(
    ("param", "expected"),
    [("stream", StreamingUnavailableError), ("tools", SpaceXAISubscriptionError)],
)
async def test_stream_rejection_only_falls_back_for_unsupported_stream(
    param: str, expected: type[SpaceXAISubscriptionError]
) -> None:
    """A provider validation failure must identify streaming itself."""

    def wire(_request: Request) -> Response:
        return Response(400, json={"error": {"param": param, "message": "Unsupported"}})

    async with (
        ClientSession() as web,
        AsyncClient(transport=MockTransport(wire)) as http,
    ):
        client = SpaceXAISubscriptionClient(web, http)
        with pytest.raises(expected) as error:
            await anext(
                client.async_stream_response(
                    "fixture-token",
                    model="grok-fixture",
                    input_data=[Message("user", "Hi")],
                    tools=[],
                )
            )
        assert type(error.value) is expected


@pytest.mark.parametrize(
    "termination", ["closed", "malformed", "scalar", "invalid-status", "completed"]
)
async def test_stream_only_yields_validated_terminal_output(
    termination: str,
) -> None:
    """Use SDK event parsing and require the final response before dispatch."""
    raw_output = [
        {
            "type": "reasoning",
            "id": "reasoning-fixture",
            "encrypted_content": "opaque",
            "summary": [],
        },
        {
            "type": "function_call",
            "id": "tool-fixture",
            "call_id": "call-fixture",
            "name": "read_fixture",
            "status": "completed",
            "arguments": "{}",
        },
        {
            "type": "message",
            "id": "message-fixture",
            "role": "assistant",
            "status": "completed",
            "content": [{"type": "output_text", "text": "Hello"}],
        },
    ]
    events = _event("response.output_text.delta", delta="Hello")
    events += _event("response.function_call_arguments.delta", delta="{")
    if termination == "malformed":
        events += "event: response.completed\ndata: {\n\n"
    elif termination == "scalar":
        events += "event: response.completed\ndata: null\n\n"
    elif termination in ("invalid-status", "completed"):
        events += _event(
            "response.completed",
            response={
                "id": "response-fixture",
                "object": "response",
                "created_at": 0,
                "status": "completed" if termination == "completed" else 200,
                "model": "grok-fixture",
                "output": raw_output,
                "usage": {"input_tokens": 7, "output_tokens": 5, "total_tokens": 12},
            },
        )

    def wire(request: Request) -> Response:
        payload = json.loads(request.content)
        assert payload["stream"] is True
        assert payload["store"] is False
        assert payload["include"] == ["reasoning.encrypted_content"]
        assert payload["prompt_cache_key"] == "fixture-chat"
        return Response(200, headers={"Content-Type": "text/event-stream"}, text=events)

    async with (
        ClientSession() as web,
        AsyncClient(transport=MockTransport(wire)) as http,
    ):
        client = SpaceXAISubscriptionClient(web, http)
        stream = client.async_stream_response(
            "fixture-token",
            model="grok-fixture",
            input_data=[Message("user", "Hi")],
            tools=[Tool("read_fixture", None, {})],
            prompt_cache_key="fixture-chat",
        )
        assert await anext(stream) == "Hello"
        if termination != "completed":
            with pytest.raises(InvalidResponseError):
                await anext(stream)
            return
        result = await anext(stream)
        assert isinstance(result, Completion)
        assert result.total_tokens == 12
        assert result.text == "Hello"
        assert result.tool_calls == (ToolCall("call-fixture", "read_fixture", {}),)
        assert [item.data for item in result.output] == raw_output
        with pytest.raises(StopAsyncIteration):
            await anext(stream)


async def test_streamed_assist_dispatches_only_completed_tools(tmp_path: Path) -> None:
    """Display text early while preserving the completed response and tool result."""
    hass = HomeAssistant(str(tmp_path))
    deltas: list[dict] = []
    chat_log = conversation.ChatLog(hass, "fixture-chat")
    chat_log.delta_listener = lambda _, delta: deltas.append(delta)
    call_tool = AsyncMock(return_value=llm.ToolResult(data={"ok": True}))
    chat_log.llm_api = SimpleNamespace(async_call_tool=call_tool)
    marker = ResponseItem({"type": "reasoning", "encrypted_content": "opaque"})
    text_delivered = asyncio.Event()
    finish = asyncio.Event()

    async def stream() -> AsyncGenerator[str | Completion]:
        yield "Early"
        text_delivered.set()
        await finish.wait()
        yield Completion(
            "Early text", (ToolCall("fixture", "read_fixture", {}),), (marker,)
        )

    history = _ReplayHistory(("entry", "conversation.fixture", "fixture-model"))
    task = asyncio.create_task(
        _add_streamed_response(
            chat_log, "conversation.fixture", history, stream(), ResponseStats()
        )
    )
    try:
        await asyncio.wait_for(text_delivered.wait(), timeout=3)
        assert deltas == [{"role": "assistant"}, {"content": "Early"}]
        assert len(chat_log.content) == 1
        call_tool.assert_not_awaited()
        finish.set()
        result = await task
        assert result.text == "Early text"
        entry, tool_result = chat_log.content[1:]
        assert isinstance(entry, conversation.AssistantContent)
        assert isinstance(tool_result, conversation.ToolResultContent)
        assert entry.content == "Early text"
        assert tool_result.tool_call_id == "fixture"
        assert history.responses[entry.native][0] == (marker,)
        call_tool.assert_awaited_once()
    finally:
        finish.set()
        await asyncio.gather(task, return_exceptions=True)
        await hass.async_stop(force=True)


async def test_assist_cancellation_closes_stream(tmp_path: Path) -> None:
    """Cancel a pending reply without retaining its partial text."""
    hass = HomeAssistant(str(tmp_path))
    chat_log = conversation.ChatLog(hass, "fixture-chat")
    waiting = asyncio.Event()
    closed = asyncio.Event()

    async def stream() -> AsyncGenerator[str | Completion]:
        try:
            yield "Incomplete"
            waiting.set()
            await asyncio.Future()
        finally:
            closed.set()

    history = _ReplayHistory(("entry", "conversation.fixture", "fixture-model"))
    task = asyncio.create_task(
        _add_streamed_response(
            chat_log, "conversation.fixture", history, stream(), ResponseStats()
        )
    )
    try:
        await asyncio.wait_for(waiting.wait(), timeout=3)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        assert closed.is_set()
        assert len(chat_log.content) == 1
        assert not history.responses
    finally:
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)
        await hass.async_stop(force=True)


@pytest.mark.parametrize("explicit_unavailable", [True, False])
async def test_assist_fallback_only_on_explicit_stream_rejection(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, explicit_unavailable: bool
) -> None:
    """Keep buffered compatibility without replaying a failed partial response."""

    hass = HomeAssistant(str(tmp_path))
    chat_log = conversation.ChatLog(hass, "fixture-chat")

    async def stream(*args, **kwargs) -> AsyncGenerator[str | Completion]:
        if explicit_unavailable:
            raise StreamingUnavailableError
        yield "Incomplete"
        raise InvalidResponseError

    buffered = AsyncMock(return_value=Completion("Buffered reply", ()))
    client = SimpleNamespace(
        async_stream_response=stream, async_create_response=buffered
    )
    entry = SimpleNamespace(
        entry_id="fixture-entry",
        runtime_data=SimpleNamespace(
            client=client, models=("fixture-model",), stats=ResponseStats()
        ),
    )
    subentry = SimpleNamespace(data={"model": "fixture-model"})
    monkeypatch.setattr(
        "custom_components.spacexsi.conversation.async_access_token",
        AsyncMock(return_value="fixture-token"),
    )
    try:
        if explicit_unavailable:
            with entry.runtime_data.stats.turn() as mark_text:
                result = await _async_handle_chat_log(
                    entry,
                    subentry,
                    chat_log,
                    "conversation.fixture",
                    stream_reply=True,
                    mark_text=mark_text,
                )
            assert entry.runtime_data.stats.first_text.samples == 1
            assert result.text == "Buffered reply"
            buffered.assert_awaited_once()
            assert entry.runtime_data.stats.stream_fallbacks == 1
            assert entry.runtime_data.stats.completed == 1
            assert entry.runtime_data.stats.responses == 1
        else:
            with (
                pytest.raises(HomeAssistantError) as error,
                entry.runtime_data.stats.turn() as mark_text,
            ):
                await _async_handle_chat_log(
                    entry,
                    subentry,
                    chat_log,
                    "conversation.fixture",
                    stream_reply=True,
                    mark_text=mark_text,
                )
            assert error.value.translation_key == "invalid_response"
            assert len(chat_log.content) == 1
            buffered.assert_not_awaited()
            assert entry.runtime_data.stats.failed == 1
    finally:
        await hass.async_stop(force=True)


@pytest.mark.parametrize("ending", ["complete", "inconsistent", "truncated"])
async def test_stream_completion_integrity(tmp_path: Path, ending: str) -> None:
    """Handle a single final response and never execute tools on a broken stream."""
    hass = HomeAssistant(str(tmp_path))
    log = conversation.ChatLog(hass, "fixture-chat")
    api = AsyncMock()
    log.llm_api = api
    history = _ReplayHistory(("entry", "conversation.fixture", "fixture-model"))

    async def stream() -> AsyncGenerator[str | Completion]:
        if ending == "complete":
            yield Completion("Complete reply", (), ())
            return
        yield "Partial"
        if ending == "inconsistent":
            yield Completion("Other", (ToolCall("id", "fixture", {}),), ())

    try:
        pending = _add_streamed_response(
            log, "conversation.fixture", history, stream(), ResponseStats()
        )
        if ending == "complete":
            assert (await pending).text == "Complete reply"
            assert log.content[-1].content == "Complete reply"
        else:
            with pytest.raises(InvalidResponseError):
                await pending
            assert not history.responses
        api.async_call_tool.assert_not_awaited()
    finally:
        await hass.async_stop(force=True)


@pytest.mark.parametrize("streaming", [True, False])
async def test_usage_survives_rejected_tool_dispatch(tmp_path, monkeypatch, streaming):
    """Provider usage is separate from the outcome of a Home Assistant turn."""
    hass = HomeAssistant(str(tmp_path))
    chat = conversation.ChatLog(hass, "fixture-chat")
    result = Completion("", (ToolCall("fixture", "fixture", {}),), total_tokens=31)

    async def stream(*args, **kwargs):
        yield result

    async def reject(self, agent, deltas):
        async for delta in deltas:
            if delta.get("tool_calls"):
                raise HomeAssistantError("Fixture tool rejected")
            yield delta

    client = SimpleNamespace(
        async_stream_response=stream,
        async_create_response=AsyncMock(return_value=result),
    )
    stats = ResponseStats()
    entry = SimpleNamespace(
        entry_id="entry",
        runtime_data=SimpleNamespace(client=client, models=("model",), stats=stats),
    )
    monkeypatch.setattr(conversation.ChatLog, "async_add_delta_content_stream", reject)
    monkeypatch.setattr(
        "custom_components.spacexsi.conversation.async_access_token",
        AsyncMock(return_value="fixture"),
    )
    try:
        with (
            pytest.raises(HomeAssistantError, match="Fixture tool rejected"),
            stats.turn() as mark_text,
        ):
            await _async_handle_chat_log(
                entry,
                SimpleNamespace(data={"model": "model"}),
                chat,
                "conversation.fixture",
                stream_reply=streaming,
                mark_text=mark_text,
            )
        assert (stats.completed, stats.failed) == (0, 1)
        assert (stats.responses, stats.tool_calls, stats.reported_tokens) == (1, 1, 31)
        assert stats.first_text.samples == 0
    finally:
        await hass.async_stop(force=True)
