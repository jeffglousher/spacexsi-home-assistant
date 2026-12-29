"""Exercise account recovery, cancellation, speech and media boundaries."""

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, Mock, patch

import pytest
from homeassistant.components import stt
from homeassistant.config_entries import ConfigSubentry
from homeassistant.exceptions import (
    ConfigEntryAuthFailed,
    ConfigEntryError,
    ConfigEntryNotReady,
    HomeAssistantError,
    OAuth2TokenRequestConnectionError,
)
from homeassistant.helpers.network import NoURLAvailableError

from custom_components import spacexsi
from custom_components.spacexsi import entity, media
from custom_components.spacexsi._client import (
    AuthenticationError,
    PermissionDeniedError,
    SpaceXAISubscriptionError,
    UpgradeRequiredError,
)
from custom_components.spacexsi.models import ResponseStats
from custom_components.spacexsi.stt import SpaceXSISttEntity
from custom_components.spacexsi.tts import SpaceXSITtsEntity, _async_checked_text


@pytest.mark.parametrize(
    ("error", "key", "reauth"),
    [
        (TimeoutError, "request_timed_out", False),
        (AuthenticationError, "invalid_auth", True),
        (
            OAuth2TokenRequestConnectionError(domain="spacexsi"),
            "provider_unavailable",
            False,
        ),
        (None, "invalid_auth", True),
    ],
)
async def test_token_recovery(error, key, reauth):
    hass = Mock()
    entry = Mock()
    session = entry.runtime_data.oauth_session
    session.token = {}
    session.async_ensure_token_valid = AsyncMock(side_effect=error)
    with pytest.raises(HomeAssistantError) as caught:
        await entity.async_access_token(hass, entry)
    assert caught.value.translation_key == key
    assert entry.async_start_reauth.called is reauth


@pytest.mark.parametrize(
    ("failure", "exception", "key"),
    [
        (UpgradeRequiredError(), ConfigEntryError, "upgrade_required"),
        (PermissionDeniedError(), ConfigEntryError, "not_entitled"),
        (AuthenticationError(), ConfigEntryAuthFailed, None),
        (TimeoutError(), ConfigEntryNotReady, "request_timed_out"),
        (None, ConfigEntryNotReady, "no_models_available"),
    ],
)
async def test_setup_failure_is_actionable(failure, exception, key):
    entry = Mock(data={"auth_implementation": "test"})
    with (
        patch.object(spacexsi, "async_import_client_credential", AsyncMock()),
        patch.object(spacexsi, "async_get_config_entry_implementation", AsyncMock()),
        patch.object(spacexsi, "OAuth2Session") as session,
        patch.object(spacexsi, "create_client") as create,
    ):
        session.return_value.async_ensure_token_valid = AsyncMock()
        create.return_value.async_list_models = AsyncMock(
            side_effect=failure, return_value=()
        )
        with pytest.raises(exception) as caught:
            await spacexsi.async_setup_entry(Mock(), entry)
        assert caught.value.translation_key == key
        if key == "upgrade_required":
            assert not isinstance(caught.value, ConfigEntryNotReady)


def test_provider_failure_does_not_echo_response():
    for error, key in [
        (SpaceXAISubscriptionError("private"), "api_error"),
        (UpgradeRequiredError(), "upgrade_required"),
        (PermissionDeniedError(), "not_entitled"),
    ]:
        translated = entity.translate_provider_error(Mock(), Mock(), error)
        assert translated.translation_key == key
        assert not translated.translation_placeholders


async def chunks(*values):
    for value in values:
        yield value


def speech_entry():
    entry = Mock()
    entry.runtime_data.stats = ResponseStats()
    entry.runtime_data.oauth_session.token = {"access_token": "fixture"}
    entry.runtime_data.oauth_session.async_ensure_token_valid = AsyncMock()
    return entry


@pytest.mark.parametrize("mode", ["empty", "size", "provider", "token", "ogg"])
async def test_recognize_audio(mode, monkeypatch):
    entry = speech_entry()
    transcribe = entry.runtime_data.client.async_transcribe = AsyncMock(
        return_value="ok"
    )
    if mode == "token":
        entry.runtime_data.oauth_session.token = {}
    if mode == "provider":
        transcribe.side_effect = UpgradeRequiredError()
    if mode == "size":
        monkeypatch.setattr("custom_components.spacexsi.stt.MAX_STT_SIZE", 1)
    sub = ConfigSubentry(data={}, subentry_type="stt", title="Speech", unique_id=None)
    engine = SpaceXSISttEntity(entry, sub)
    engine.hass = Mock()
    result = await engine.async_process_audio_stream(
        SimpleNamespace(format=stt.AudioFormats.OGG, language="en"),
        chunks(b"" if mode == "empty" else b"data"),
    )
    assert result.result == (
        stt.SpeechResultState.SUCCESS if mode == "ogg" else stt.SpeechResultState.ERROR
    )
    assert transcribe.called == (mode in ("ogg", "provider"))


async def test_buffered_tts_and_whitespace():
    entry = speech_entry()
    entry.runtime_data.client.async_synthesize_speech = AsyncMock(return_value=b"data")
    entity = SpaceXSITtsEntity(
        entry,
        ConfigSubentry(data={}, subentry_type="tts", title="Speech", unique_id=None),
        Mock(),
    )
    entity.hass = Mock()
    assert entity.async_get_supported_voices("en")
    assert await entity.async_get_tts_audio("Hi", "en", {}) == ("mp3", b"data")
    assert entry.runtime_data.stats.first_audio.samples == 1
    assert [s async for s in _async_checked_text(chunks("", " ", "hi"))] == [" hi"]


def test_turn_metrics_are_isolated_and_cancel_safe():
    stats = ResponseStats()
    with pytest.raises(asyncio.CancelledError), stats.turn() as first:
        first()
        first()
        raise asyncio.CancelledError
    assert stats.cancelled == 1 and stats.first_text.samples == 1
    assert stats.completed == stats.failed == 0


@pytest.mark.parametrize(
    ("url", "dirs", "key"),
    [
        ("https://example.org/test", True, "video_download_failed"),
        ("https://vidgen.x.ai/test", False, "no_media_directory"),
    ],
)
async def test_unsupported_destination(url, dirs, key):
    hass = Mock()
    hass.config.media_dirs = {"local": "dir"} if dirs else {}
    with pytest.raises(HomeAssistantError) as caught:
        await media.async_persist_video(hass, url)
    assert caught.value.translation_key == key


@pytest.mark.parametrize(
    ("mode", "key"),
    [
        ("unavailable", "video_download_failed"),
        ("large", "media_too_large"),
        ("grows", "media_too_large"),
        ("partial", "unsupported_video"),
        ("interrupted", "video_download_failed"),
        ("valid", None),
    ],
)
async def test_video_download_is_atomic(tmp_path, monkeypatch, mode, key):
    async def execute(fn, *args):
        return fn(*args)

    hass = Mock(async_add_executor_job=execute)
    hass.config.media_dirs = {"local": str(tmp_path)}
    response = Mock(status=503 if mode == "unavailable" else 200)
    response.headers = {"Content-Length": "100"} if mode == "large" else {}
    monkeypatch.setattr(media, "MAX_VIDEO_SIZE", 24)

    async def read(size):
        yield b"0000"
        if mode == "interrupted":
            raise OSError
        if mode != "partial":
            yield b"ftypTEST"
            yield b"x" * (20 if mode == "grows" else 6)

    response.content.iter_chunked = read
    session = MagicMock()
    session.get.return_value.__aenter__.return_value = response
    monkeypatch.setattr(media, "async_get_clientsession", lambda _: session)
    publish = AsyncMock(return_value={"done": True})
    monkeypatch.setattr(media, "async_publish_media", publish)
    run = media.async_persist_video(hass, "https://vidgen.x.ai/test.mp4")
    if key:
        with pytest.raises(HomeAssistantError) as caught:
            await run
        assert caught.value.translation_key == key
        publish.assert_not_called()
    else:
        assert await run == {"done": True}
        publish.assert_awaited_once()
    assert len(list(tmp_path.rglob("*.mp4"))) == int(key is None)
    assert not list(tmp_path.rglob("*.part"))


@pytest.mark.parametrize("action", ["share", "image"])
@pytest.mark.parametrize("missing", [True, False])
async def test_media_resolution_requires_local_source(action, missing, monkeypatch):
    monkeypatch.setattr(
        media.media_source,
        "async_resolve_media",
        AsyncMock(
            side_effect=HomeAssistantError() if missing else None,
            return_value=Mock(path=None),
        ),
    )
    with pytest.raises(HomeAssistantError) as caught:
        if action == "share":
            await media.async_publish_media(Mock(), "source")
        else:
            await media.async_provider_image_url(Mock(), {"media_content_id": "source"})
    assert caught.value.translation_key == (
        "invalid_media_reference" if missing else "media_not_local"
    )


async def test_relative_share_link(monkeypatch):
    monkeypatch.setattr(
        media.media_source,
        "async_resolve_media",
        AsyncMock(
            return_value=Mock(path="local", url="/fixture", mime_type="image/png")
        ),
    )
    monkeypatch.setattr(media, "async_sign_path", Mock(return_value="/signed"))
    monkeypatch.setattr(media, "get_url", Mock(side_effect=NoURLAvailableError))
    assert (await media.async_publish_media(Mock(), "source"))["url"] == "/signed"


def test_image_file_io(tmp_path):
    path = tmp_path / "blank.jpg"
    path.touch()
    with pytest.raises(HomeAssistantError) as empty:
        media._image_data_url(path, "image/jpeg")
    assert empty.value.translation_key == "attachment_empty"
    with (
        patch.object(type(path), "open", side_effect=OSError),
        pytest.raises(HomeAssistantError) as unavailable,
    ):
        media._image_data_url(path, "image/jpeg")
    assert unavailable.value.translation_key == "attachment_unavailable"


def test_attachment_validation_and_eviction(tmp_path, monkeypatch):
    from custom_components.spacexsi import conversation
    from custom_components.spacexsi._client import Attachment, ResponseItem

    history = conversation._ReplayHistory(("entry", "agent", "model"))
    monkeypatch.setattr(conversation, "_MAX_RESPONSE_HISTORY_BYTES", 15)
    item = ResponseItem({"id": "x"})
    first = history.save_response((item,))
    second = history.save_response((item,))
    assert first not in history.responses and second in history.responses
    monkeypatch.setattr(conversation, "MAX_ATTACHMENT_SIZE", 4)
    for size in (3, 4, 5):
        history.save_attachments(Mock(), (Attachment("x", "image/jpeg", b"a" * size),))
    assert history.attachment_bytes == 4 and len(history.attachments) == 1
    path = tmp_path / "frame.jpg"
    for data, key in [
        (None, "attachment_unavailable"),
        (b"", "attachment_empty"),
        (b"12345", "attachment_too_large"),
    ]:
        if data is not None:
            path.write_bytes(data)
        with pytest.raises(HomeAssistantError) as caught:
            conversation._prepare_attachments([(path, "image/jpg")])
        assert caught.value.translation_key == key
    path.write_bytes(b"123")
    with pytest.raises(HomeAssistantError) as caught:
        conversation._prepare_attachments([(path, "image/jpeg")] * 2)
    assert caught.value.translation_key == "attachment_too_large"


async def test_speech_stream_format_errors():
    from aiohttp import WSMsgType

    from custom_components.spacexsi._client import InvalidResponseError, speech_stream

    for event, error in [
        (None, InvalidResponseError),
        ({"type": "audio.done"}, InvalidResponseError),
        ({"type": "error"}, SpaceXAISubscriptionError),
        ({"type": "audio.delta", "delta": 123}, InvalidResponseError),
        (ValueError(), InvalidResponseError),
    ]:
        msg = Mock(type=WSMsgType.TEXT)
        msg.json = Mock(
            return_value=event,
            side_effect=event if isinstance(event, Exception) else None,
        )
        ws = AsyncMock()
        ws.receive.return_value = msg
        with pytest.raises(error):
            await anext(speech_stream._async_audio_chunks(ws, chunks("text")))


async def test_reconfigure_retired_model(monkeypatch):
    from homeassistant.config_entries import ConfigEntryState

    from custom_components.spacexsi.config_flow import SpaceXSIEntitySubentryFlow

    flow = SpaceXSIEntitySubentryFlow()
    flow.handler = ("entry", "ai_task_data")
    flow.flow_id = "test"
    flow.hass = MagicMock()
    flow.context = {"source": "reconfigure", "subentry_id": "old"}
    saved = {"model": "retired"}
    flow.hass.config_entries.async_get_known_entry.return_value = SimpleNamespace(
        state=ConfigEntryState.LOADED,
        subentries={"old": SimpleNamespace(data=saved)},
        runtime_data=SimpleNamespace(models=("current",), image_models=()),
    )
    schema = (await flow.async_step_reconfigure())["data_schema"]
    model = next(k for k in schema.schema if k == "model")
    assert not (model.description or {}).get("suggested_value")
    assert saved["model"] == "retired"


def test_release_contract():
    """Keep title, domain and translated placeholders consistent."""
    import json
    from pathlib import Path
    from string import Formatter

    root = Path(__file__).resolve().parents[1]
    component = root / "custom_components" / "spacexsi"
    manifest = json.loads((component / "manifest.json").read_text(encoding="utf-8"))
    marketplace = json.loads((root / "hacs.json").read_text(encoding="utf-8"))
    assert manifest["name"] == marketplace["name"]
    assert manifest["domain"] == "spacexsi"

    def fields(doc):
        if isinstance(doc, dict):
            return {k: fields(v) for k, v in doc.items()}
        assert doc.strip()
        return sorted(k for _, k, _, _ in Formatter().parse(doc) if k)

    def messages(locale):
        return json.loads(
            (component / "translations" / locale).read_text(encoding="utf-8")
        )

    assert fields(messages("es.json")) == fields(messages("en.json"))


async def test_attachment_format_and_image_limits(tmp_path):
    from custom_components.spacexsi import ai_task

    task = Mock()
    task.attachments = [Mock()] * 6
    with pytest.raises(HomeAssistantError) as caught:
        await ai_task.SpaceXSIAITaskEntity._async_prepare_image_attachments(
            Mock(), task
        )
    assert caught.value.translation_key == "too_many_image_attachments"
    task.attachments = [Mock()]
    fake = Mock()
    fake.hass.async_add_executor_job = AsyncMock(
        return_value=(Mock(media_type="application/pdf"),)
    )
    with pytest.raises(HomeAssistantError) as caught:
        await ai_task.SpaceXSIAITaskEntity._async_prepare_image_attachments(fake, task)
    assert caught.value.translation_key == "unsupported_image_attachment"


def test_nested_output():
    import probatio as vol

    from custom_components.spacexsi.ai_task import (
        _adjust_schema,
        _parse_structured_data,
    )

    structure = vol.Schema(
        {
            vol.Required("rooms"): [
                {vol.Required("name"): str, vol.Optional("humidity"): int}
            ]
        }
    )
    from custom_components.spacexsi.ai_task import _validation_input

    assert _validation_input({"x": None}, vol.Schema({"x": str})) == {"x": None}
    assert _validation_input({}, vol.Schema({vol.Optional("x"): str})) == {}
    schema = vol.to_openapi(structure)
    _adjust_schema(schema)
    assert "humidity" in schema["properties"]["rooms"]["items"]["required"]
    data = _parse_structured_data(
        structure, '{"rooms":[{"name":"Hall","humidity":null}]}'
    )
    assert data["rooms"][0]["humidity"] is None
    for bad in (
        '{"rooms":[{"name":null}]}',
        '{"rooms":[{"humidity":null}]}',
        '{"rooms":[{"name":"Hall","humidity":"unknown"}]}',
    ):
        with pytest.raises(HomeAssistantError):
            _parse_structured_data(structure, bad)
