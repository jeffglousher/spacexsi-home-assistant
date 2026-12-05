"""Data models for the SpaceXSI integration."""

from asyncio import Lock
from dataclasses import dataclass
from weakref import WeakKeyDictionary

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

_TOKEN_LOCKS: WeakKeyDictionary[SpaceXSIConfigEntry, Lock] = WeakKeyDictionary()


def token_update_lock(entry: SpaceXSIConfigEntry) -> Lock:
    """Serialize token persistence across reauthentication and entry reloads."""
    if (lock := _TOKEN_LOCKS.get(entry)) is None:
        lock = _TOKEN_LOCKS[entry] = Lock()
    return lock


def response_models(models: tuple[str, ...]) -> tuple[str, ...]:
    """Exclude known media-only families from the Responses API model list."""
    return tuple(
        model
        for model in models
        if not model.startswith(("grok-imagine-", "grok-voice-"))
    )
