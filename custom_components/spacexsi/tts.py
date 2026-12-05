"""Text-to-speech support for SpaceXSI."""

from collections.abc import Mapping
from typing import Any, override

from homeassistant.components.tts import (
    ATTR_VOICE,
    TextToSpeechEntity,
    TtsAudioType,
    Voice,
)
from homeassistant.config_entries import ConfigSubentry
from homeassistant.core import HomeAssistant, callback
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from propcache.api import cached_property

from ._client import (
    AuthenticationError,
    InvalidResponseError,
    PermissionDeniedError,
    SpaceXAISubscriptionError,
)
from ._client.const import TTS_MAX_TEXT_LENGTH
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
    for subentry in config_entry.subentries.values():
        if subentry.subentry_type != "tts":
            continue
        async_add_entities(
            [SpaceXSITtsEntity(config_entry, subentry)],
            config_subentry_id=subentry.subentry_id,
        )


class SpaceXSITtsEntity(TextToSpeechEntity, SpaceXSISpeechEntity):
    """SpaceXSI text-to-speech entity."""

    _attr_default_language = "en"
    _attr_has_entity_name = False
    _attr_supported_languages = SUPPORTED_LANGUAGES

    def __init__(self, entry: SpaceXSIConfigEntry, subentry: ConfigSubentry) -> None:
        """Initialize the text-to-speech entity."""
        super().__init__(entry, subentry, "Text to Speech")
        self._attr_name = subentry.title
        self._attr_supported_options = [ATTR_VOICE]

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
            raise HomeAssistantError(
                translation_domain=DOMAIN,
                translation_key="invalid_speech_text",
                translation_placeholders={"limit": str(TTS_MAX_TEXT_LENGTH)},
            )
        try:
            audio = await self.entry.runtime_data.client.async_synthesize_speech(
                await self._async_access_token(),
                text=message,
                voice_id=options.get(ATTR_VOICE, "eve"),
                language=language,
                speed=options.get(CONF_TTS_SPEED, self.default_options[CONF_TTS_SPEED]),
            )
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

        return "mp3", audio
