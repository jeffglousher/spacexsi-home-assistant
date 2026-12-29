"""Exercise Home Assistant's TTS stream against a local WebSocket server."""

import asyncio
from base64 import b64encode
from collections.abc import AsyncGenerator
from contextlib import aclosing
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, Mock, patch

import pytest
from aiohttp import ClientSession, WSCloseCode, WSServerHandshakeError, web
from aiohttp.test_utils import TestServer
from homeassistant.components import tts
from homeassistant.components.tts import TTSAudioRequest
from homeassistant.config_entries import ConfigSubentry
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError

from custom_components.spacexsi._client import speech_stream
from custom_components.spacexsi._client.const import TTS_MAX_TEXT_LENGTH
from custom_components.spacexsi._client.errors import AuthenticationError
from custom_components.spacexsi.const import CONF_TTS_SPEED
from custom_components.spacexsi.models import ResponseStats
from custom_components.spacexsi.tts import SpaceXSITtsEntity


async def _text_chunks(*chunks: str) -> AsyncGenerator[str]:
    for chunk in chunks:
        yield chunk


def _tts_entity(session: ClientSession) -> tuple[SpaceXSITtsEntity, AsyncMock]:
    entry = Mock()
    entry.runtime_data.stats = ResponseStats()
    synthesize = AsyncMock(return_value=b"batch mp3")
    entry.runtime_data.client.async_synthesize_speech = synthesize
    entity = SpaceXSITtsEntity(
        entry,
        ConfigSubentry(
            data={CONF_TTS_SPEED: 1.1},
            subentry_type="tts",
            title="Speech",
            unique_id=None,
        ),
        session,
    )
    return entity, synthesize


@pytest.fixture
def speech_server() -> web.Application:
    return web.Application()


async def test_speech_output_arrives_before_input_completes(
    speech_server: web.Application, tmp_path: Path
) -> None:
    """Deliver the first audio while upstream text is still unavailable."""
    release_second_chunk = asyncio.Event()
    requests: list[tuple[str | None, dict[str, str]]] = []
    messages: list[dict] = []

    async def text() -> AsyncGenerator[str]:
        yield "Hello. "
        await release_second_chunk.wait()
        yield "Welcome."

    async def respond(request: web.Request) -> web.WebSocketResponse:
        requests.append((request.headers.get("Authorization"), dict(request.query)))
        ws = web.WebSocketResponse()
        await ws.prepare(request)
        messages.append(await ws.receive_json())
        await ws.send_json({"type": "audio.delta", "delta": b64encode(b"a").decode()})
        messages.extend([await ws.receive_json(), await ws.receive_json()])
        await ws.send_json({"type": "audio.delta", "delta": b64encode(b"b").decode()})
        await ws.send_json({"type": "audio.done"})
        await ws.close()
        return ws

    speech_server.router.add_get("/tts", respond)
    async with TestServer(speech_server) as server, ClientSession() as session:
        hass = HomeAssistant(str(tmp_path))
        manager = tts.SpeechManager(hass, False, str(tmp_path), 60)
        entity, synthesize = _tts_entity(session)
        entity.hass = hass
        entity.entity_id = "tts.spacexsi_speech"
        try:
            with (
                patch.object(
                    speech_stream, "TTS_STREAM_URL", str(server.make_url("/tts"))
                ),
                patch.object(
                    entity, "_async_access_token", AsyncMock(return_value="test")
                ),
                patch.object(entity, "async_write_ha_state"),
                patch.object(tts, "get_engine_instance", return_value=entity),
            ):
                stream = manager.async_create_result_stream(
                    entity.entity_id, language="pt-PT", options={"voice": "ara"}
                )
                assert stream.supports_streaming_input
                stream.async_set_message_stream(text())
                async with aclosing(stream.async_stream_result()) as audio:
                    assert await asyncio.wait_for(anext(audio), 2) == b"a"
                    assert not release_second_chunk.is_set()
                    release_second_chunk.set()
                    assert [chunk async for chunk in audio] == [b"b"]
        finally:
            await hass.async_stop(force=True)
        synthesize.assert_not_awaited()

    assert requests == [
        (
            "Bearer test",
            {"codec": "mp3", "language": "pt-PT", "speed": "1.1", "voice": "ara"},
        )
    ]
    assert messages == [
        {"type": "text.delta", "delta": "Hello. "},
        {"type": "text.delta", "delta": "Welcome."},
        {"type": "text.done"},
    ]


@pytest.mark.parametrize(
    "failure", ["redirect", "early_close", "bad_base64", "oversized_audio"]
)
async def test_failed_speech_stream_does_not_retry(
    speech_server: web.Application, failure: str
) -> None:
    """Stop on a redirected or invalid stream without replaying its text."""
    redirect_targets: list[None] = []

    async def target(_: web.Request) -> web.Response:
        redirect_targets.append(None)
        return web.Response()

    async def respond(request: web.Request) -> web.WebSocketResponse:
        if failure == "redirect":
            raise web.HTTPTemporaryRedirect("/unsafe")
        ws = web.WebSocketResponse()
        await ws.prepare(request)
        await ws.receive_json()
        await ws.receive_json()
        if failure != "early_close":
            delta = (
                "invalid!"
                if failure == "bad_base64"
                else b64encode(b"too big").decode()
            )
            await ws.send_json({"type": "audio.delta", "delta": delta})
        await ws.close()
        return ws

    speech_server.router.add_get("/tts", respond)
    speech_server.router.add_get("/unsafe", target)
    async with (
        TestServer(speech_server) as server,
        ClientSession(
            middlewares=(speech_stream.async_reject_speech_redirect,)
        ) as session,
    ):
        entity, synthesize = _tts_entity(session)
        request = TTSAudioRequest("en", {}, _text_chunks("Hello"))
        with (
            patch.object(speech_stream, "TTS_STREAM_URL", str(server.make_url("/tts"))),
            patch.object(speech_stream, "MAX_TTS_SIZE", 3),
            patch.object(entity, "_async_access_token", AsyncMock(return_value="test")),
        ):
            response = await entity.async_stream_tts_audio(request)
            with pytest.raises(HomeAssistantError) as error:
                _ = [chunk async for chunk in response.data_gen]
            assert error.value.translation_key == "invalid_response"
        synthesize.assert_not_awaited()
    assert not redirect_targets


async def test_closing_stream_stops_text_upload(speech_server: web.Application) -> None:
    """Close the socket and release the producer if Home Assistant stops playback."""
    producer_closed = asyncio.Event()
    socket_closed = asyncio.Event()

    async def text() -> AsyncGenerator[str]:
        try:
            yield "Hello"
            await asyncio.Event().wait()
        finally:
            producer_closed.set()

    async def respond(request: web.Request) -> web.WebSocketResponse:
        ws = web.WebSocketResponse()
        await ws.prepare(request)
        await ws.receive_json()
        await ws.send_json({"type": "audio.delta", "delta": "YQ=="})
        async for _ in ws:
            pass
        assert ws.close_code == WSCloseCode.OK
        socket_closed.set()
        return ws

    speech_server.router.add_get("/tts", respond)
    async with TestServer(speech_server) as server, ClientSession() as session:
        entity, synthesize = _tts_entity(session)
        with (
            patch.object(speech_stream, "TTS_STREAM_URL", str(server.make_url("/tts"))),
            patch.object(entity, "_async_access_token", AsyncMock(return_value="test")),
        ):
            response = await entity.async_stream_tts_audio(
                TTSAudioRequest("en", {}, text())
            )
            async with aclosing(response.data_gen) as audio:
                assert await asyncio.wait_for(anext(audio), 2) == b"a"
            assert producer_closed.is_set()
            await asyncio.wait_for(socket_closed.wait(), 2)
        synthesize.assert_not_awaited()


async def test_stream_cannot_exceed_total_text_limit(
    speech_server: web.Application,
) -> None:
    """Never forward a chunk that would take an utterance over its text limit."""
    release_second_chunk = asyncio.Event()
    received = []

    async def text() -> AsyncGenerator[str]:
        yield "x" * TTS_MAX_TEXT_LENGTH
        await release_second_chunk.wait()
        yield "y"

    async def respond(request: web.Request) -> web.WebSocketResponse:
        ws = web.WebSocketResponse()
        await ws.prepare(request)
        received.append(await ws.receive_json())
        await ws.send_json({"type": "audio.delta", "delta": "YQ=="})
        async for event in ws:
            received.append(event.json())
        return ws

    speech_server.router.add_get("/tts", respond)
    async with TestServer(speech_server) as server, ClientSession() as session:
        entity, synthesize = _tts_entity(session)
        with (
            patch.object(speech_stream, "TTS_STREAM_URL", str(server.make_url("/tts"))),
            patch.object(entity, "_async_access_token", AsyncMock(return_value="test")),
        ):
            response = await entity.async_stream_tts_audio(
                TTSAudioRequest("en", {}, text())
            )
            async with aclosing(response.data_gen) as audio:
                assert await asyncio.wait_for(anext(audio), 2) == b"a"
                release_second_chunk.set()
                with pytest.raises(HomeAssistantError) as error:
                    await asyncio.wait_for(anext(audio), 2)
                assert error.value.translation_key == "invalid_speech_text"
        synthesize.assert_not_awaited()
    assert received == [{"type": "text.delta", "delta": "x" * TTS_MAX_TEXT_LENGTH}]


@pytest.mark.parametrize("chunks", [(" ", "\n"), ("x" * (TTS_MAX_TEXT_LENGTH + 1),)])
async def test_invalid_initial_text_never_connects(chunks: tuple[str, ...]) -> None:
    """Reject blank and oversized utterances before contacting the provider."""
    session = Mock()
    entity, synthesize = _tts_entity(session)
    token = AsyncMock()
    with patch.object(entity, "_async_access_token", token):
        response = await entity.async_stream_tts_audio(
            TTSAudioRequest("en", {}, _text_chunks(*chunks))
        )
        with pytest.raises(HomeAssistantError) as error:
            _ = [chunk async for chunk in response.data_gen]
        assert error.value.translation_key == "invalid_speech_text"
    token.assert_not_awaited()
    session.ws_connect.assert_not_called()
    synthesize.assert_not_awaited()


async def test_reauth_after_both_speech_routes_reject_token() -> None:
    """Use the existing reauth path when buffered speech also rejects the token."""
    session = MagicMock()
    session.ws_connect.return_value.__aenter__.side_effect = WSServerHandshakeError(
        Mock(), (), status=401
    )
    entity, synthesize = _tts_entity(session)
    entity.hass = Mock()
    synthesize.side_effect = AuthenticationError
    request = TTSAudioRequest("en", {"voice": "ara"}, _text_chunks("Hello", "."))
    with patch.object(entity, "_async_access_token", AsyncMock(return_value="test")):
        response = await entity.async_stream_tts_audio(request)
        with pytest.raises(HomeAssistantError) as error:
            _ = [chunk async for chunk in response.data_gen]
    assert error.value.translation_key == "invalid_auth"
    synthesize.assert_awaited_once_with(
        "test", text="Hello.", voice_id="ara", language="en", speed=1.1
    )
    entity.entry.async_start_reauth.assert_called_once_with(entity.hass)


@pytest.mark.parametrize(
    ("status", "message_key"),
    [
        (426, "upgrade_required"),
        (408, "request_timed_out"),
        (429, "rate_limited"),
        (503, "provider_unavailable"),
    ],
)
async def test_transient_speech_failure_does_not_retry_with_batch(
    status: int, message_key: str
) -> None:
    """Give the user a specific error without replaying the synthesis request."""
    session = MagicMock()
    session.ws_connect.return_value.__aenter__.side_effect = WSServerHandshakeError(
        Mock(), (), status=status
    )
    entity, synthesize = _tts_entity(session)
    entity.hass = Mock()
    request = TTSAudioRequest("en", {}, _text_chunks("Hello."))
    with patch.object(entity, "_async_access_token", AsyncMock(return_value="test")):
        response = await entity.async_stream_tts_audio(request)
        with pytest.raises(HomeAssistantError) as error:
            _ = [chunk async for chunk in response.data_gen]
    assert error.value.translation_key == message_key
    synthesize.assert_not_awaited()
    entity.entry.async_start_reauth.assert_not_called()


def test_engine_keeps_subentry_name():
    """Home Assistant needs a named TTS engine even without a device name."""
    entity, _ = _tts_entity(Mock())
    assert entity.name == "Speech"
    assert not entity.has_entity_name
