"""Exercise speech metadata and audio caching through Home Assistant."""

import io
import wave
from collections.abc import AsyncIterator
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, Mock, patch

import pytest
from aiohttp import WSServerHandshakeError
from homeassistant.components import stt, tts
from homeassistant.config_entries import ConfigSubentry
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError

from custom_components.spacexsi._client.const import TTS_MAX_TEXT_LENGTH
from custom_components.spacexsi.const import CONF_TTS_SPEED
from custom_components.spacexsi.models import ResponseStats
from custom_components.spacexsi.stt import SpaceXSISttEntity
from custom_components.spacexsi.tts import SpaceXSITtsEntity


async def _audio_chunks(*chunks: bytes) -> AsyncIterator[bytes]:
    for chunk in chunks:
        yield chunk


@pytest.mark.parametrize("language", ["zh", "es-ES", "pt-PT", "ar-SA"])
async def test_stt_passes_selected_language_to_grok(
    tmp_path: Path, language: str
) -> None:
    """Preserve the selected transcription locale and wrap PCM in a WAV file."""
    hass = HomeAssistant(str(tmp_path))
    entry = Mock()
    entry.runtime_data.stats = ResponseStats()
    transcribe = AsyncMock(return_value="ok")
    entry.runtime_data.client.async_transcribe = transcribe
    entity = SpaceXSISttEntity(
        entry,
        ConfigSubentry(data={}, subentry_type="stt", title="Speech", unique_id=None),
    )
    entity.hass = hass
    metadata = stt.SpeechMetadata(
        language=language,
        format=stt.AudioFormats.WAV,
        codec=stt.AudioCodecs.PCM,
        bit_rate=stt.AudioBitRates.BITRATE_16,
        sample_rate=stt.AudioSampleRates.SAMPLERATE_16000,
        channel=stt.AudioChannels.CHANNEL_MONO,
    )
    try:
        assert entity.check_metadata(metadata)
        with patch.object(
            entity, "_async_access_token", AsyncMock(return_value="test")
        ):
            result = await entity.async_process_audio_stream(
                metadata, _audio_chunks(b"\x01", b"\x00\x02\x00")
            )
        assert entry.runtime_data.stats.transcription.samples == 1
        assert result == stt.SpeechResult("ok", stt.SpeechResultState.SUCCESS)
        transcribe.assert_awaited_once()
        parameters = transcribe.await_args.kwargs
        assert parameters["language"] == language
        assert parameters["media_type"] == "audio/wav"
        with wave.open(io.BytesIO(parameters["audio"]), "rb") as audio:
            assert audio.getnchannels() == 1
            assert audio.getsampwidth() == 2
            assert audio.getframerate() == 16_000
            assert audio.readframes(2) == b"\x01\x00\x02\x00"
    finally:
        await hass.async_stop(force=True)


async def test_tts_regenerates_cached_phrase_after_speed_change(tmp_path: Path) -> None:
    """Use native TTS caching even when the entity keeps its ID after reconfigure."""
    hass = HomeAssistant(str(tmp_path))
    manager = tts.SpeechManager(hass, False, str(tmp_path), 60)
    entry = Mock()
    entry.runtime_data.stats = ResponseStats()

    async def synthesize_speech(*_, speed: float, **__) -> bytes:
        return f"audio at {speed}".encode()

    synthesize = AsyncMock(side_effect=synthesize_speech)
    entry.runtime_data.client.async_synthesize_speech = synthesize
    session = MagicMock()
    session.ws_connect.return_value.__aenter__ = AsyncMock(
        side_effect=WSServerHandshakeError(Mock(), (), status=403)
    )

    def entity_at_speed(speed: float) -> SpaceXSITtsEntity:
        entity = SpaceXSITtsEntity(
            entry,
            ConfigSubentry(
                data={CONF_TTS_SPEED: speed},
                subentry_type="tts",
                title="Speech",
                unique_id=None,
                subentry_id="speech-entry",
            ),
            session,
        )
        entity.hass = hass
        entity.entity_id = "tts.spacexsi_speech"
        return entity

    async def get_audio(entity: SpaceXSITtsEntity) -> bytes:
        with patch.object(tts, "get_engine_instance", return_value=entity):
            stream = manager.async_create_result_stream(entity.entity_id)
            stream.async_set_message("Repeat this phrase")
            await hass.async_block_till_done(wait_background_tasks=True)
            return b"".join([chunk async for chunk in stream.async_stream_result()])

    try:
        with (
            patch.object(
                SpaceXSITtsEntity, "_async_access_token", AsyncMock(return_value="test")
            ),
            patch.object(SpaceXSITtsEntity, "async_write_ha_state"),
        ):
            assert await get_audio(entity_at_speed(1.0)) == b"audio at 1.0"
            assert await get_audio(entity_at_speed(1.2)) == b"audio at 1.2"
            assert await get_audio(entity_at_speed(1.2)) == b"audio at 1.2"
        assert synthesize.await_count == 2
    finally:
        await hass.async_stop(force=True)


@pytest.mark.parametrize("message", ["   ", "x" * (TTS_MAX_TEXT_LENGTH + 1)])
async def test_tts_reports_invalid_text_before_requesting_audio(message: str) -> None:
    """Reject invalid messages with a localized Home Assistant error."""
    entry = Mock()
    entry.runtime_data.stats = ResponseStats()
    entity = SpaceXSITtsEntity(
        entry,
        ConfigSubentry(data={}, subentry_type="tts", title="Speech", unique_id=None),
        Mock(),
    )
    with pytest.raises(HomeAssistantError) as error:
        await entity.async_get_tts_audio(message, "en", {})
    assert error.value.translation_key == "invalid_speech_text"
    entry.runtime_data.client.async_synthesize_speech.assert_not_called()
