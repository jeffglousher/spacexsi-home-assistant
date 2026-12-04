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
