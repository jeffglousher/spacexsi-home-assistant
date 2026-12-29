"""Shared entity helpers for SpaceXSI."""

from homeassistant.config_entries import ConfigSubentry
from homeassistant.const import CONF_MODEL
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import (
    HomeAssistantError,
    OAuth2TokenRequestBaseError,
    OAuth2TokenRequestReauthError,
)
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers.entity import Entity

from ._client import (
    AuthenticationError,
    ConnectionFailureError,
    InvalidResponseError,
    PermissionDeniedError,
    RateLimitError,
    RequestTimeoutError,
    SpaceXAISubscriptionError,
    UpgradeRequiredError,
)
from .const import DOMAIN, LOGGER
from .models import SpaceXSIConfigEntry, token_update_lock


def configured_model(entry: SpaceXSIConfigEntry, subentry: ConfigSubentry) -> str:
    """Return the selected model or report that this agent needs reconfiguration."""
    model = subentry.data[CONF_MODEL]
    if not isinstance(model, str) or model not in entry.runtime_data.models:
        raise HomeAssistantError(
            translation_domain=DOMAIN,
            translation_key="model_unavailable",
            translation_placeholders={"model": model},
        )
    return model


def translate_provider_error(
    hass: HomeAssistant, entry: SpaceXSIConfigEntry, error: SpaceXAISubscriptionError
) -> HomeAssistantError:
    """Turn a provider failure into an actionable Home Assistant message."""
    match error:
        case UpgradeRequiredError():
            key = "upgrade_required"
        case AuthenticationError():
            entry.async_start_reauth(hass)
            key = "invalid_auth"
        case PermissionDeniedError():
            key = "not_entitled"
        case RateLimitError():
            key = "rate_limited"
        case RequestTimeoutError():
            key = "request_timed_out"
        case ConnectionFailureError():
            key = "provider_unavailable"
        case InvalidResponseError():
            key = "invalid_response"
        case _:
            LOGGER.error("Error communicating with SpaceXSI: %s", type(error).__name__)
            key = "api_error"
    return HomeAssistantError(translation_domain=DOMAIN, translation_key=key)


async def async_access_token(hass: HomeAssistant, entry: SpaceXSIConfigEntry) -> str:
    """Return a valid OAuth access token."""
    try:
        async with token_update_lock(entry):
            await entry.runtime_data.oauth_session.async_ensure_token_valid()
    except (AuthenticationError, OAuth2TokenRequestReauthError) as err:
        entry.async_start_reauth(hass)
        raise HomeAssistantError(
            translation_domain=DOMAIN,
            translation_key="invalid_auth",
        ) from err
    except OAuth2TokenRequestBaseError as err:
        raise translate_provider_error(hass, entry, ConnectionFailureError()) from err
    except TimeoutError as err:
        raise translate_provider_error(hass, entry, RequestTimeoutError()) from err
    access_token = entry.runtime_data.oauth_session.token.get("access_token")
    if not isinstance(access_token, str) or not access_token:
        entry.async_start_reauth(hass)
        raise HomeAssistantError(
            translation_domain=DOMAIN,
            translation_key="invalid_auth",
        )
    return access_token


class SpaceXSISpeechEntity(Entity):
    """Base entity for a SpaceXSI speech service."""

    _attr_has_entity_name = True

    def __init__(
        self, entry: SpaceXSIConfigEntry, subentry: ConfigSubentry, model: str
    ) -> None:
        """Initialize a SpaceXSI speech entity."""
        self.entry = entry
        self.subentry = subentry
        self._attr_unique_id = subentry.subentry_id
        self._attr_device_info = dr.DeviceInfo(
            identifiers={(DOMAIN, subentry.subentry_id)},
            name=subentry.title,
            manufacturer="SpaceXSI",
            model=model,
            entry_type=dr.DeviceEntryType.SERVICE,
        )

    async def _async_access_token(self) -> str:
        """Return a valid OAuth access token."""
        return await async_access_token(self.hass, self.entry)
