"""The SpaceXSI integration."""

from copy import deepcopy

from homeassistant.components.application_credentials import (
    ClientCredential,
    async_import_client_credential,
)
from homeassistant.const import Platform
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import (
    ConfigEntryAuthFailed,
    ConfigEntryError,
    ConfigEntryNotReady,
    OAuth2TokenRequestReauthError,
)
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.config_entry_oauth2_flow import (
    OAuth2Session,
    async_get_config_entry_implementation,
)
from homeassistant.helpers.httpx_client import get_async_client
from homeassistant.helpers.typing import ConfigType

from ._client import (
    AuthenticationError,
    PermissionDeniedError,
    SpaceXAISubscriptionClient,
    SpaceXAISubscriptionError,
    UpgradeRequiredError,
)
from ._client.const import GROK_CLI_OAUTH_CLIENT_ID
from .const import AUTH_IMPLEMENTATION, DOMAIN
from .entity import translate_provider_error
from .models import (
    SpaceXSIConfigEntry,
    SpaceXSIData,
    response_models,
    token_update_lock,
)
from .services import async_setup_services

PLATFORMS = (Platform.AI_TASK, Platform.CONVERSATION, Platform.STT, Platform.TTS)
CONFIG_SCHEMA = cv.config_entry_only_config_schema(DOMAIN)


async def async_setup(hass: HomeAssistant, config: ConfigType) -> bool:
    """Set up SpaceXSI actions."""
    async_setup_services(hass)
    return True


def create_client(hass: HomeAssistant) -> SpaceXAISubscriptionClient:
    """Create a SpaceXSI API client using Home Assistant HTTP sessions."""
    return SpaceXAISubscriptionClient(
        async_get_clientsession(hass),
        get_async_client(hass),
    )


async def async_setup_entry(hass: HomeAssistant, entry: SpaceXSIConfigEntry) -> None:
    """Set up SpaceXSI from a config entry."""
    await async_import_client_credential(
        hass,
        DOMAIN,
        ClientCredential(GROK_CLI_OAUTH_CLIENT_ID, "", name="SpaceXSI"),
        auth_domain=AUTH_IMPLEMENTATION,
    )
    # Older custom builds used the integration domain as the implementation ID.
    if entry.data.get("auth_implementation") == DOMAIN:
        hass.config_entries.async_update_entry(
            entry, data={**entry.data, "auth_implementation": AUTH_IMPLEMENTATION}
        )
    implementation = await async_get_config_entry_implementation(hass, entry)
    oauth_session = OAuth2Session(hass, entry, implementation)
    try:
        async with token_update_lock(entry):
            await oauth_session.async_ensure_token_valid()
        client = create_client(hass)
        catalog = await client.async_list_models(oauth_session.token["access_token"])
        models = response_models(catalog)
        if not models:
            raise ConfigEntryNotReady(
                translation_domain=DOMAIN,
                translation_key="no_models_available",
            )
    except (AuthenticationError, OAuth2TokenRequestReauthError, KeyError) as err:
        raise ConfigEntryAuthFailed from err
    except UpgradeRequiredError as err:
        raise ConfigEntryError(
            translation_domain=DOMAIN,
            translation_key="upgrade_required",
        ) from err
    except PermissionDeniedError as err:
        raise ConfigEntryError(
            translation_domain=DOMAIN,
            translation_key="not_entitled",
        ) from err
    except SpaceXAISubscriptionError as err:
        failure = translate_provider_error(hass, entry, err)
        raise ConfigEntryNotReady(
            translation_domain=DOMAIN,
            translation_key=failure.translation_key,
        ) from err
    except TimeoutError as err:
        raise ConfigEntryNotReady(
            translation_domain=DOMAIN,
            translation_key="request_timed_out",
        ) from err

    entry.runtime_data = SpaceXSIData(
        oauth_session,
        client,
        models,
        tuple(model for model in catalog if model.startswith("grok-imagine-image")),
    )
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)

    subentries = deepcopy(
        [subentry.as_dict() for subentry in entry.subentries.values()]
    )

    async def async_update_subentries(
        hass: HomeAssistant, entry: SpaceXSIConfigEntry
    ) -> None:
        """Reload entity configuration without interrupting OAuth token refreshes."""
        nonlocal subentries
        updated_subentries = [
            subentry.as_dict() for subentry in entry.subentries.values()
        ]
        if subentries != updated_subentries:
            subentries = deepcopy(updated_subentries)
            hass.config_entries.async_schedule_reload(entry.entry_id)

    entry.async_on_unload(entry.add_update_listener(async_update_subentries))


async def async_unload_entry(hass: HomeAssistant, entry: SpaceXSIConfigEntry) -> None:
    """Unload a SpaceXSI config entry."""
    await hass.config_entries.async_unload_platforms_or_raise(entry, PLATFORMS)
