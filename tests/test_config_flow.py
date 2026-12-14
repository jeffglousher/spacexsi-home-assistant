"""Exercise sign-in recovery through Home Assistant's config-flow manager."""

import asyncio
import shutil
from pathlib import Path
from time import time
from unittest.mock import AsyncMock, Mock

import pytest
from homeassistant import loader
from homeassistant.bootstrap import async_from_config_dict
from homeassistant.config_entries import ConfigEntryState
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType

from custom_components import spacexsi
from custom_components.spacexsi import config_flow
from custom_components.spacexsi._client import (
    Account,
    ConnectionFailureError,
    DeviceAuthorization,
    DeviceAuthorizationExpiredError,
    OAuthToken,
)


@pytest.fixture
async def setup_flow(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, unused_tcp_port: int
):
    """Load the real flow with a controlled provider client."""
    source = Path(config_flow.__file__).parent
    shutil.copytree(source, tmp_path / "custom_components" / "spacexsi")
    monkeypatch.syspath_prepend(str(tmp_path))
    hass = HomeAssistant(str(tmp_path))
    loader.async_setup(hass)
    hass.config.skip_pip = True
    requests = AsyncMock(
        side_effect=[
            DeviceAuthorization(
                f"device-{index}",
                f"code-{index}",
                "https://accounts.x.ai/device",
                f"https://accounts.x.ai/device?user_code=code-{index}",
                120,
                5,
                0,
            )
            for index in (1, 2)
        ]
    )
    token = OAuthToken(
        {
            "access_token": "synthetic",
            "expires_at": time() + 3600,
            "token_type": "Bearer",
        }
    )
    client = Mock(
        async_request_device_authorization=requests,
        async_get_account=AsyncMock(return_value=Account("subject", None, None)),
        async_list_models=AsyncMock(return_value=("fixture-model",)),
    )
    monkeypatch.setattr(config_flow, "create_client", Mock(return_value=client))
    monkeypatch.setattr(spacexsi, "create_client", Mock(return_value=client))
    try:
        config = {
            "spacexsi": {},
            "http": {"server_host": "127.0.0.1", "server_port": unused_tcp_port},
        }
        assert await async_from_config_dict(config, hass) is hass
        yield hass, client, token
    finally:
        await hass.async_stop(force=True)


@pytest.mark.parametrize(
    ("failure", "step", "reuses_code"),
    [
        (DeviceAuthorizationExpiredError, "device_timeout", False),
        (ConnectionFailureError, "device_connection_error", True),
    ],
)
async def test_polling_retry_uses_correct_device_code(
    setup_flow, failure, step: str, reuses_code: bool
) -> None:
    """Reuse a valid code during a temporary failure and replace an expired one."""
    hass, client, token = setup_flow
    first_poll = asyncio.Event()
    second_poll = asyncio.Event()

    async def fail_poll(device: DeviceAuthorization) -> OAuthToken:
        await first_poll.wait()
        raise failure

    async def succeed_poll(device: DeviceAuthorization) -> OAuthToken:
        await second_poll.wait()
        return token

    client.async_poll_device_token = AsyncMock()
    client.async_poll_device_token.side_effect = fail_poll
    manager = hass.config_entries.flow
    first = await manager.async_init("spacexsi", context={"source": "user"})
    assert first["type"] is FlowResultType.SHOW_PROGRESS
    first_poll.set()
    await hass.async_block_till_done()
    retry = await manager.async_configure(first["flow_id"])
    assert retry["type"] is FlowResultType.FORM
    assert retry["step_id"] == step

    client.async_poll_device_token.side_effect = succeed_poll
    second = await manager.async_configure(first["flow_id"], {})
    assert second["type"] is FlowResultType.SHOW_PROGRESS
    assert (
        second["description_placeholders"] == first["description_placeholders"]
    ) is reuses_code
    second_poll.set()
    await hass.async_block_till_done()
    assert (await manager.async_configure(first["flow_id"]))[
        "step_id"
    ] == "conversation"
    client.async_get_account.assert_awaited_once_with("synthetic")
    assert client.async_request_device_authorization.await_count == (
        1 if reuses_code else 2
    )


@pytest.mark.parametrize("empty_catalog", [True, False])
async def test_catalog_retry_retains_approved_sign_in(
    setup_flow, empty_catalog: bool
) -> None:
    """Retry an empty or temporarily unavailable catalog with the approved token."""
    hass, client, token = setup_flow
    approved = asyncio.Event()

    async def poll(device: DeviceAuthorization) -> OAuthToken:
        await approved.wait()
        return token

    client.async_poll_device_token = AsyncMock(side_effect=poll)
    client.async_list_models.side_effect = [
        ("grok-imagine-image-2.0",) if empty_catalog else ConnectionFailureError(),
        ("fixture-model",),
    ]
    manager = hass.config_entries.flow
    progress = await manager.async_init("spacexsi", context={"source": "user"})
    assert progress["type"] is FlowResultType.SHOW_PROGRESS
    approved.set()
    await hass.async_block_till_done()
    retry = await manager.async_configure(progress["flow_id"])
    assert retry["type"] is FlowResultType.FORM
    assert retry["step_id"] == (
        "no_models_available" if empty_catalog else "device_validation_error"
    )
    assert (await manager.async_configure(progress["flow_id"], {}))["step_id"] == (
        "conversation"
    )
    client.async_request_device_authorization.assert_awaited_once()
    client.async_poll_device_token.assert_awaited_once()
    assert client.async_list_models.await_count == 2


async def test_entry_setup_recovers_from_provider_outage(setup_flow) -> None:
    """Keep the approved account and agents while setup waits to retry."""
    hass, client, token = setup_flow
    client.async_poll_device_token = AsyncMock(return_value=token)
    client.async_list_models.side_effect = [
        ("fixture-model",),
        ConnectionFailureError(),
        ("fixture-model",),
    ]
    manager = hass.config_entries.flow
    sign_in = await manager.async_init("spacexsi", context={"source": "user"})
    await hass.async_block_till_done()
    form = await manager.async_configure(sign_in["flow_id"])
    assert form["step_id"] == "conversation"
    result = await manager.async_configure(
        sign_in["flow_id"], {"model": "fixture-model"}
    )
    entry = result["result"]
    agents = set(entry.subentries)
    assert entry.state is ConfigEntryState.SETUP_RETRY
    assert entry.error_reason_translation_key == "provider_unavailable"

    assert await hass.config_entries.async_reload(entry.entry_id)
    assert entry.state is ConfigEntryState.LOADED
    assert set(entry.subentries) == agents
    client.async_request_device_authorization.assert_awaited_once()
