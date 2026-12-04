"""Data models for the SpaceXSI integration."""

from dataclasses import dataclass

from homeassistant.config_entries import ConfigEntry
from homeassistant.helpers.config_entry_oauth2_flow import OAuth2Session

from ._client import SpaceXAISubscriptionClient


@dataclass(slots=True)
class SpaceXSIData:
    """Runtime data for a SpaceXSI account."""

    oauth_session: OAuth2Session
    client: SpaceXAISubscriptionClient
    models: tuple[str, ...]


type SpaceXSIConfigEntry = ConfigEntry[SpaceXSIData]


def response_models(models: tuple[str, ...]) -> tuple[str, ...]:
    """Exclude known media-only families from the Responses API model list."""
    return tuple(
        model
        for model in models
        if not model.startswith(("grok-imagine-", "grok-voice-"))
    )
