"""Speech-to-text support for SpaceXSI."""

import io
import wave
from collections.abc import AsyncIterable
from time import monotonic
from typing import override

from homeassistant.components import stt
from homeassistant.config_entries import ConfigSubentry
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from ._client import SpaceXAISubscriptionError
from .const import LOGGER
from .entity import SpaceXSISpeechEntity, translate_provider_error
from .models import SpaceXSIConfigEntry

PARALLEL_UPDATES = 0
MAX_STT_SIZE = 25 * 1024 * 1024

# Language tags accepted by the Grok batch transcription endpoint.
SUPPORTED_LANGUAGES = [
    "ar",
    "ar-AE",
    "ar-EG",
    "ar-SA",
    "bg",
    "bs",
    "ca",
    "cs",
    "da",
    "de",
    "el",
    "en",
    "es",
    "es-ES",
    "es-MX",
    "fa",
    "fi",
    "fil",
    "fr",
    "hi",
    "hr",
    "hu",
    "id",
    "it",
    "ja",
    "ko",
    "mk",
    "ms",
    "nb",
    "nl",
    "pl",
    "pt",
    "pt-BR",
    "pt-PT",
    "ro",
    "ru",
    "sk",
    "sv",
    "th",
    "tr",
    "uk",
    "ur",
    "vi",
    "yue",
    "zh",
]


def _add_wav_header(audio: bytes, metadata: stt.SpeechMetadata) -> bytes:
    """Add a WAV header to raw PCM audio."""
    wav_buffer = io.BytesIO()
    with wave.open(wav_buffer, "wb") as wav_file:
        wav_file.setnchannels(metadata.channel.value)
        wav_file.setsampwidth(metadata.bit_rate.value // 8)
        wav_file.setframerate(metadata.sample_rate.value)
        wav_file.writeframes(audio)
    return wav_buffer.getvalue()


async def async_setup_entry(
    hass: HomeAssistant,
    config_entry: SpaceXSIConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Set up SpaceXSI speech-to-text entities."""
    for subentry in config_entry.subentries.values():
        if subentry.subentry_type != "stt":
            continue
        async_add_entities(
            [SpaceXSISttEntity(config_entry, subentry)],
            config_subentry_id=subentry.subentry_id,
        )


class SpaceXSISttEntity(stt.SpeechToTextEntity, SpaceXSISpeechEntity):
    """SpaceXSI speech-to-text entity."""

    _attr_name = None

    def __init__(self, entry: SpaceXSIConfigEntry, subentry: ConfigSubentry) -> None:
        """Initialize the speech-to-text entity."""
        super().__init__(entry, subentry, "Speech to Text")

    @property
    @override
    def supported_languages(self) -> list[str]:
        """Return supported languages."""
        return SUPPORTED_LANGUAGES

    @property
    @override
    def supported_formats(self) -> list[stt.AudioFormats]:
        """Return supported audio formats."""
        return [stt.AudioFormats.WAV, stt.AudioFormats.OGG]

    @property
    @override
    def supported_codecs(self) -> list[stt.AudioCodecs]:
        """Return supported audio codecs."""
        return [stt.AudioCodecs.PCM, stt.AudioCodecs.OPUS]

    @property
    @override
    def supported_bit_rates(self) -> list[stt.AudioBitRates]:
        """Return supported audio bit rates."""
        return [stt.AudioBitRates.BITRATE_16]

    @property
    @override
    def supported_sample_rates(self) -> list[stt.AudioSampleRates]:
        """Return supported audio sample rates."""
        return [
            stt.AudioSampleRates.SAMPLERATE_8000,
            stt.AudioSampleRates.SAMPLERATE_16000,
            stt.AudioSampleRates.SAMPLERATE_44100,
            stt.AudioSampleRates.SAMPLERATE_48000,
        ]

    @property
    @override
    def supported_channels(self) -> list[stt.AudioChannels]:
        """Return supported channel counts."""
        return [stt.AudioChannels.CHANNEL_MONO, stt.AudioChannels.CHANNEL_STEREO]

    @override
    def check_metadata(self, metadata: stt.SpeechMetadata) -> bool:
        """Accept only audio format and codec pairs this provider can upload."""
        return super().check_metadata(metadata) and (
            metadata.format,
            metadata.codec,
        ) in (
            (stt.AudioFormats.WAV, stt.AudioCodecs.PCM),
            (stt.AudioFormats.OGG, stt.AudioCodecs.OPUS),
        )

    @override
    async def async_process_audio_stream(
        self, metadata: stt.SpeechMetadata, stream: AsyncIterable[bytes]
    ) -> stt.SpeechResult:
        """Transcribe an audio stream."""
        audio = bytearray()
        async for chunk in stream:
            if len(audio) + len(chunk) > MAX_STT_SIZE:
                LOGGER.error("Speech-to-text audio exceeds the 25 MiB limit")
                return stt.SpeechResult(None, stt.SpeechResultState.ERROR)
            audio.extend(chunk)

        if not audio:
            LOGGER.error("Speech-to-text audio is empty")
            return stt.SpeechResult(None, stt.SpeechResultState.ERROR)

        audio_data = bytes(audio)
        if metadata.format is stt.AudioFormats.WAV:
            audio_data = await self.hass.async_add_executor_job(
                _add_wav_header, audio_data, metadata
            )

        try:
            start = monotonic()
            text = await self.entry.runtime_data.client.async_transcribe(
                await self._async_access_token(),
                audio=audio_data,
                filename=f"speech.{metadata.format.value}",
                media_type=f"audio/{metadata.format.value}",
                language=metadata.language,
            )
        except SpaceXAISubscriptionError as err:
            error = translate_provider_error(self.hass, self.entry, err)
            LOGGER.error("SpaceXSI speech-to-text failed: %s", error.translation_key)
            return stt.SpeechResult(None, stt.SpeechResultState.ERROR)
        except HomeAssistantError as err:
            LOGGER.error(
                "SpaceXSI speech-to-text failed: %s",
                err.translation_key or type(err).__name__,
            )
            return stt.SpeechResult(None, stt.SpeechResultState.ERROR)

        self.entry.runtime_data.stats.transcription.observe(start)
        return stt.SpeechResult(text, stt.SpeechResultState.SUCCESS)
