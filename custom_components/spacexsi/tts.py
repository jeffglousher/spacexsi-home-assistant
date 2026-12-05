"""Text-to-speech support for SpaceXSI."""

from collections.abc import AsyncGenerator, Iterator, Mapping
from contextlib import aclosing, contextmanager
from typing import Any, override

from aiohttp import ClientSession, ClientTimeout
from homeassistant.components.tts import (
    ATTR_VOICE,
    TextToSpeechEntity,
    TTSAudioRequest,
    TTSAudioResponse,
    TtsAudioType,
    Voice,
)
from homeassistant.config_entries import ConfigSubentry
from homeassistant.core import HomeAssistant, callback
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.aiohttp_client import async_create_clientsession
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from propcache.api import cached_property

from ._client import (
    AuthenticationError,
    InvalidResponseError,
    PermissionDeniedError,
    SpaceXAISubscriptionError,
    StreamingUnavailableError,
)
from ._client.const import HTTP_TIMEOUT, TTS_MAX_TEXT_LENGTH
from ._client.speech_stream import async_reject_speech_redirect, async_stream_speech
from .const import CONF_TTS_SPEED, DOMAIN, RECOMMENDED_TTS_SPEED
from .entity import SpaceXSISpeechEntity
from .models import SpaceXSIConfigEntry

PARALLEL_UPDATES = 0

SUPPORTED_LANGUAGES = [
    "auto",
    "en",
    "ar-EG",
    "ar-SA",
    "ar-AE",
    "bn",
    "zh",
    "fr",
    "de",
    "hi",
    "id",
    "it",
    "ja",
    "ko",
    "pt-BR",
    "pt-PT",
    "ru",
    "es-MX",
    "es-ES",
    "tr",
    "vi",
]
SUPPORTED_VOICES = [
    Voice(voice, voice.title())
    for voice in (
        "altair",
        "ara",
        "atlas",
        "aurora",
        "carina",
        "castor",
        "celeste",
        "cosmo",
        "eve",
        "helix",
        "helios",
        "iris",
        "kepler",
        "leo",
        "liora",
        "lumen",
        "luna",
        "lux",
        "naksh",
        "orion",
        "perseus",
        "rex",
        "rigel",
        "sal",
        "sirius",
        "ursa",
        "zagan",
        "zenith",
    )
]


async def async_setup_entry(
    hass: HomeAssistant,
    config_entry: SpaceXSIConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Set up SpaceXSI text-to-speech entities."""
    speech_entries = [
        subentry
        for subentry in config_entry.subentries.values()
        if subentry.subentry_type == "tts"
    ]
    if not speech_entries:
        return

    session = async_create_clientsession(
        hass,
        middlewares=(async_reject_speech_redirect,),
        timeout=ClientTimeout(total=HTTP_TIMEOUT),
    )
    for subentry in speech_entries:
        async_add_entities(
            [SpaceXSITtsEntity(config_entry, subentry, session)],
            config_subentry_id=subentry.subentry_id,
        )


class SpaceXSITtsEntity(TextToSpeechEntity, SpaceXSISpeechEntity):
    """SpaceXSI text-to-speech entity."""

    _attr_default_language = "en"
    _attr_has_entity_name = False
    _attr_supported_languages = SUPPORTED_LANGUAGES

    def __init__(
        self,
        entry: SpaceXSIConfigEntry,
        subentry: ConfigSubentry,
        session: ClientSession,
    ) -> None:
        """Initialize the text-to-speech entity."""
        super().__init__(entry, subentry, "Text to Speech")
        self._attr_name = subentry.title
        self._attr_supported_options = [ATTR_VOICE]
        self._session = session

    @callback
    @override
    def async_get_supported_voices(self, language: str) -> list[Voice]:
        """Return supported voices."""
        return SUPPORTED_VOICES

    @cached_property
    @override
    def default_options(self) -> Mapping[str, Any]:
        """Return default text-to-speech options."""
        # Home Assistant hashes these options when it caches rendered speech.
        return {
            ATTR_VOICE: "eve",
            CONF_TTS_SPEED: self.subentry.data.get(
                CONF_TTS_SPEED, RECOMMENDED_TTS_SPEED
            ),
        }

    @override
    async def async_get_tts_audio(
        self, message: str, language: str, options: dict[str, Any]
    ) -> TtsAudioType:
        """Generate speech audio."""
        if not message.strip() or len(message) > TTS_MAX_TEXT_LENGTH:
            raise _invalid_speech_text()
        with self._translate_speech_errors():
            audio = await self.entry.runtime_data.client.async_synthesize_speech(
                await self._async_access_token(),
                text=message,
                voice_id=options.get(ATTR_VOICE, "eve"),
                language=language,
                speed=options.get(CONF_TTS_SPEED, self.default_options[CONF_TTS_SPEED]),
            )
        return "mp3", audio

    @override
    async def async_stream_tts_audio(
        self, request: TTSAudioRequest
    ) -> TTSAudioResponse:
        """Speak as Home Assistant produces text."""
        return TTSAudioResponse("mp3", self._async_stream_audio(request))

    async def _async_stream_audio(
        self, request: TTSAudioRequest
    ) -> AsyncGenerator[bytes]:
        """Stream one utterance, using batch TTS if the handshake is rejected."""
        async with (
            aclosing(request.message_gen) as source,
            aclosing(_async_checked_text(source)) as text,
        ):
            first_chunk = await anext(text)

            async def message() -> AsyncGenerator[str]:
                yield first_chunk
                async for chunk in text:
                    yield chunk

            voice = request.options.get(ATTR_VOICE, "eve")
            speed = request.options.get(
                CONF_TTS_SPEED, self.default_options[CONF_TTS_SPEED]
            )
            with self._translate_speech_errors():
                token = await self._async_access_token()
                async with aclosing(message()) as full_text:
                    try:
                        async with aclosing(
                            async_stream_speech(
                                self._session,
                                token,
                                full_text,
                                {
                                    "voice": voice,
                                    "language": request.language,
                                    "speed": str(speed),
                                    "codec": "mp3",
                                },
                            )
                        ) as audio:
                            async for chunk in audio:
                                yield chunk
                    except StreamingUnavailableError:
                        utterance = "".join([chunk async for chunk in full_text])
                        audio_data = await self.entry.runtime_data.client.async_synthesize_speech(
                            token,
                            text=utterance,
                            voice_id=voice,
                            language=request.language,
                            speed=speed,
                        )
                        yield audio_data

    @contextmanager
    def _translate_speech_errors(self) -> Iterator[None]:
        """Report failures using Home Assistant's speech error messages."""
        try:
            yield
        except AuthenticationError as err:
            self.entry.async_start_reauth(self.hass)
            raise HomeAssistantError(
                translation_domain=DOMAIN,
                translation_key="invalid_auth",
            ) from err
        except InvalidResponseError as err:
            raise HomeAssistantError(
                translation_domain=DOMAIN,
                translation_key="invalid_response",
            ) from err
        except PermissionDeniedError as err:
            raise HomeAssistantError(
                translation_domain=DOMAIN,
                translation_key="not_entitled",
            ) from err
        except SpaceXAISubscriptionError as err:
            raise HomeAssistantError(
                translation_domain=DOMAIN,
                translation_key="api_error",
            ) from err


def _invalid_speech_text() -> HomeAssistantError:
    return HomeAssistantError(
        translation_domain=DOMAIN,
        translation_key="invalid_speech_text",
        translation_placeholders={"limit": str(TTS_MAX_TEXT_LENGTH)},
    )


async def _async_checked_text(text: AsyncGenerator[str]) -> AsyncGenerator[str]:
    """Reject blank or overlong speech while retaining whitespace in valid text."""
    size = 0
    prefix: list[str] = []
    has_text = False
    async for chunk in text:
        if not chunk:
            continue
        size += len(chunk)
        if size > TTS_MAX_TEXT_LENGTH:
            raise _invalid_speech_text()
        if not has_text:
            if not chunk.strip():
                prefix.append(chunk)
                continue
            has_text = True
            if prefix:
                prefix.append(chunk)
                chunk = "".join(prefix)
                prefix.clear()
        yield chunk
    if not has_text:
        raise _invalid_speech_text()
