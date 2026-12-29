"""Bidirectional text-to-speech transport."""

import asyncio
from base64 import b64decode
from collections.abc import AsyncGenerator
from contextlib import aclosing
from http import HTTPStatus
from typing import Any

from aiohttp import (
    ClientError,
    ClientHandlerType,
    ClientRequest,
    ClientResponse,
    ClientSession,
    ClientWebSocketResponse,
    ClientWSTimeout,
    WSMsgType,
    WSServerHandshakeError,
)

from .const import MAX_TTS_SIZE, SPEECH_TIMEOUT, TTS_URL
from .errors import (
    ConnectionFailureError,
    InvalidResponseError,
    RateLimitError,
    RequestTimeoutError,
    SpaceXAISubscriptionError,
    StreamingUnavailableError,
    UpgradeRequiredError,
)

TTS_STREAM_URL = TTS_URL.replace("https://", "wss://", 1)


async def async_reject_speech_redirect(
    request: ClientRequest, handler: ClientHandlerType
) -> ClientResponse:
    """Stop the WebSocket handshake from following redirects."""
    response = await handler(request)
    if 300 <= response.status < 400:
        response.close()
        raise InvalidResponseError
    return response


async def async_stream_speech(
    session: ClientSession,
    access_token: str,
    text: AsyncGenerator[str],
    options: dict[str, str],
) -> AsyncGenerator[bytes]:
    """Send text and receive MP3 audio concurrently over one WebSocket."""
    try:
        async with (
            session.ws_connect(
                TTS_STREAM_URL,
                params=options,
                headers={"Authorization": f"Bearer {access_token}"},
                timeout=ClientWSTimeout(ws_close=5),
            ) as websocket,
            aclosing(_async_audio_chunks(websocket, text)) as audio,
        ):
            async for chunk in audio:
                yield chunk
    except WSServerHandshakeError as err:
        if err.status == HTTPStatus.UPGRADE_REQUIRED:
            raise UpgradeRequiredError from err
        if err.status in (
            HTTPStatus.UNAUTHORIZED,
            HTTPStatus.FORBIDDEN,
            HTTPStatus.NOT_FOUND,
            HTTPStatus.METHOD_NOT_ALLOWED,
        ):
            raise StreamingUnavailableError from err
        if err.status == HTTPStatus.TOO_MANY_REQUESTS:
            raise RateLimitError from err
        if err.status == HTTPStatus.REQUEST_TIMEOUT:
            raise RequestTimeoutError from err
        raise ConnectionFailureError from err
    except TimeoutError as err:
        raise RequestTimeoutError from err
    except ClientError as err:
        raise ConnectionFailureError from err


async def _async_send_text(
    websocket: ClientWebSocketResponse[bool], text: AsyncGenerator[str]
) -> None:
    """Forward text chunks, then mark the end of the utterance."""
    async for chunk in text:
        await websocket.send_json({"type": "text.delta", "delta": chunk})
    await websocket.send_json({"type": "text.done"})


async def _async_audio_chunks(
    websocket: ClientWebSocketResponse[bool], text: AsyncGenerator[str]
) -> AsyncGenerator[bytes]:
    """Read audio while watching the text task for early failures."""
    send_task = asyncio.create_task(_async_send_text(websocket, text))
    receive_task: asyncio.Task[Any] | None = None
    deadline = asyncio.get_running_loop().time() + SPEECH_TIMEOUT
    size = 0
    try:
        while True:
            receive_task = asyncio.create_task(websocket.receive())
            async with asyncio.timeout_at(deadline):
                if not send_task.done():
                    await asyncio.wait(
                        (send_task, receive_task),
                        return_when=asyncio.FIRST_COMPLETED,
                    )
                if send_task.done():
                    send_task.result()
                message = await receive_task

            if message.type is not WSMsgType.TEXT:
                raise InvalidResponseError
            try:
                event = message.json()
            except ValueError as err:
                raise InvalidResponseError from err
            if not isinstance(event, dict):
                raise InvalidResponseError

            if event.get("type") == "audio.done":
                async with asyncio.timeout_at(deadline):
                    await send_task
                if not size:
                    raise InvalidResponseError
                return
            if event.get("type") == "error":
                raise SpaceXAISubscriptionError
            if event.get("type") == "audio.delta":
                chunk = _decode_audio(event)
                size += len(chunk)
                if size > MAX_TTS_SIZE:
                    raise InvalidResponseError
                if chunk:
                    yield chunk
    finally:
        tasks = (send_task,) if receive_task is None else (send_task, receive_task)
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)


def _decode_audio(event: dict[str, Any]) -> bytes:
    """Validate and decode one provider audio event."""
    data = event.get("delta")
    if not isinstance(data, str):
        raise InvalidResponseError
    try:
        return b64decode(data, validate=True)
    except ValueError as err:
        raise InvalidResponseError from err
