"""Opt-in spoken turns for Core builds with the conversation audio API."""

import asyncio
import io
import wave
from collections.abc import AsyncGenerator, AsyncIterable
from typing import Protocol

from homeassistant.components import conversation, stt, tts
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError

from ._client import InvalidResponseError, SpaceXAISubscriptionError
from ._client.const import TTS_MAX_TEXT_LENGTH
from .const import DOMAIN
from .entity import async_access_token, translate_provider_error
from .models import SpaceXSIConfigEntry
from .stt import SUPPORTED_LANGUAGES, _add_wav_header
from .tts import SUPPORTED_LANGUAGES as TTS_LANGUAGES


class AudioInput(Protocol):
    """Subset of the optional Assist audio interface used here."""

    pcm_format: tts.PcmFormat
    stream: AsyncIterable[bytes]

    def async_end_input(self) -> None: ...


class AudioOutput(Protocol):
    """Output stream provided by compatible Assist pipelines."""

    def async_set_response_audio_stream(
        self, fmt: tts.PcmFormat, stream: AsyncGenerator[bytes], /
    ) -> None: ...


# The December release has separate STT and TTS platforms only. The agent
# pipeline also needs the voice detector installed by Assist Pipeline.
AUDIO_FEATURES = conversation.ConversationEntityFeature(0)
if hasattr(conversation, "ConversationAudioInput") and hasattr(
    conversation, "ConversationAudioOutput"
):
    try:
        from homeassistant.components.assist_pipeline.vad import VoiceCommandSegmenter
        from pymicro_vad import MicroVad
    except ImportError:
        pass
    else:
        AUDIO_FEATURES = (
            conversation.ConversationEntityFeature["AUDIO_INPUT"]
            | conversation.ConversationEntityFeature["AUDIO_OUTPUT"]
        )


async def _read_command(audio: AudioInput) -> bytes:
    """Find one utterance in the open-ended 16 kHz mono Assist stream."""
    fmt = audio.pcm_format
    if (fmt.sample_rate, fmt.sample_width, fmt.channels) != (16000, 2, 1):
        raise HomeAssistantError(
            translation_domain=DOMAIN, translation_key="invalid_audio"
        )
    detector = MicroVad()
    segmenter = VoiceCommandSegmenter()
    frame_bytes = 320  # MicroVad consumes 10 ms at a time.
    samples = bytearray()
    offset = 0
    async for chunk in audio.stream:
        if len(samples) + len(chunk) > 16 * 32000:
            return b""
        samples.extend(chunk)
        while offset + frame_bytes <= len(samples):
            frame = bytes(samples[offset : offset + frame_bytes])
            offset += frame_bytes
            if not segmenter.process(0.01, detector.Process10ms(frame)):
                return b"" if segmenter.timed_out else bytes(samples[:offset])
    return bytes(samples[:offset]) if segmenter.in_command else b""


async def async_transcribe_turn(
    hass: HomeAssistant,
    entry: SpaceXSIConfigEntry,
    audio: AudioInput,
    language: str,
) -> str:
    """Stop the microphone before sending a complete command to Grok."""
    try:
        async with asyncio.timeout(20):
            samples = await _read_command(audio)
    except TimeoutError:
        return ""
    finally:
        audio.async_end_input()
    if not samples:
        return ""
    if language not in SUPPORTED_LANGUAGES:
        language = language.partition("-")[0]
    metadata = stt.SpeechMetadata(
        language=language,
        format=stt.AudioFormats.WAV,
        codec=stt.AudioCodecs.PCM,
        bit_rate=stt.AudioBitRates.BITRATE_16,
        sample_rate=stt.AudioSampleRates.SAMPLERATE_16000,
        channel=stt.AudioChannels.CHANNEL_MONO,
    )
    wav = await hass.async_add_executor_job(_add_wav_header, samples, metadata)
    try:
        transcript = await entry.runtime_data.client.async_transcribe(
            await async_access_token(hass, entry),
            audio=wav,
            filename="speech.wav",
            media_type="audio/wav",
            language=language if language in SUPPORTED_LANGUAGES else None,
        )
    except SpaceXAISubscriptionError as err:
        raise translate_provider_error(hass, entry, err) from err
    return transcript.strip()


def _decode_speech(data: bytes) -> tuple[tts.PcmFormat, bytes]:
    """Read the actual sample rate and strip the provider's WAV header."""
    try:
        with wave.open(io.BytesIO(data), "rb") as wav:
            fmt = tts.PcmFormat(
                sample_rate=wav.getframerate(),
                sample_width=wav.getsampwidth(),
                channels=wav.getnchannels(),
            )
            samples = wav.readframes(wav.getnframes())
            if (
                not samples
                or len(samples) != wav.getnframes() * fmt.channels * fmt.sample_width
            ):
                raise InvalidResponseError
    except (EOFError, ValueError, wave.Error) as err:
        raise InvalidResponseError from err
    return fmt, samples


async def async_speak_turn(
    hass: HomeAssistant,
    entry: SpaceXSIConfigEntry,
    output: AudioOutput,
    voice: str,
    text: str,
    language: str = "auto",
) -> None:
    """Send only the final answer, once, after all tool calls finish."""
    if not text.strip() or len(text) > TTS_MAX_TEXT_LENGTH:
        return
    if language not in TTS_LANGUAGES:
        language = language.partition("-")[0]
    try:
        wav = await entry.runtime_data.client.async_synthesize_speech(
            await async_access_token(hass, entry),
            text=text,
            voice_id=voice,
            language=language if language in TTS_LANGUAGES else "auto",
            codec="wav",
        )
        fmt, samples = await hass.async_add_executor_job(_decode_speech, wav)
    except SpaceXAISubscriptionError as err:
        raise translate_provider_error(hass, entry, err) from err

    async def stream() -> AsyncGenerator[bytes]:
        yield samples

    output.async_set_response_audio_stream(fmt, stream())
