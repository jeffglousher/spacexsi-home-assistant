"""Exercise sign-in recovery through Home Assistant's config-flow manager."""

import asyncio
import shutil
from pathlib import Path
from time import time
from unittest.mock import AsyncMock, MagicMock, Mock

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
    AuthenticationError,
    AuthorizationDeniedError,
    ConnectionFailureError,
    DeviceAuthorization,
    DeviceAuthorizationExpiredError,
    InvalidResponseError,
    OAuthToken,
    PermissionDeniedError,
    UpgradeRequiredError,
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
        (AuthorizationDeniedError, "device_denied", False),
        (InvalidResponseError, "device_connection_error", False),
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


async def _start(hass, client, token):
    """Let the flow manager process a device authorization."""
    flow = hass.config_entries.flow
    client.async_poll_device_token = AsyncMock(return_value=token)
    result = await flow.async_init("spacexsi", context={"source": "user"})
    if result["type"] not in (
        FlowResultType.SHOW_PROGRESS,
        FlowResultType.SHOW_PROGRESS_DONE,
    ):
        return result
    await hass.async_block_till_done()
    return await flow.async_configure(result["flow_id"])


@pytest.mark.parametrize("stage", ["request", "poll", "profile"])
@pytest.mark.parametrize(
    ("error", "reason"),
    [
        (AuthenticationError, "invalid_auth"),
        (PermissionDeniedError, "not_entitled"),
        (UpgradeRequiredError, "upgrade_required"),
    ],
)
async def test_sign_in_abort_and_recovery(setup_flow, stage, error, reason):
    """An explicit denial ends the attempt without creating an unusable entry."""
    hass, client, token = setup_flow
    manager = hass.config_entries.flow
    if stage == "request":
        client.async_request_device_authorization.side_effect = [
            error(),
            next(client.async_request_device_authorization.side_effect),
        ]
    if stage == "profile":
        client.async_get_account.side_effect = [error(), Account("subject", None, None)]
    if stage == "poll":
        client.async_poll_device_token = AsyncMock(side_effect=error())
        started = await manager.async_init("spacexsi", context={"source": "user"})
        await hass.async_block_till_done()
        result = await manager.async_configure(started["flow_id"])
    else:
        result = await _start(hass, client, token)
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == reason
    assert not hass.config_entries.async_entries("spacexsi")
    form = await _start(hass, client, token)
    created = await manager.async_configure(form["flow_id"], {"model": "fixture-model"})
    assert created["type"] is FlowResultType.CREATE_ENTRY
    assert created["result"].unique_id == "subject"
    assert created["result"].state is ConfigEntryState.LOADED


async def test_retry_first_request_and_reject_duplicate(setup_flow):
    hass, client, token = setup_flow
    manager = hass.config_entries.flow
    client.async_request_device_authorization.side_effect = [
        ConnectionFailureError(),
        *client.async_request_device_authorization.side_effect,
    ]
    retry = await _start(hass, client, token)
    assert retry["step_id"] == "device_connection_error"
    started = await manager.async_configure(retry["flow_id"], {})
    await hass.async_block_till_done()
    form = await manager.async_configure(started["flow_id"])
    created = await manager.async_configure(
        form["flow_id"], {"model": "fixture-model", "llm_hass_api": ["assist"]}
    )
    assert created["type"] is FlowResultType.CREATE_ENTRY
    assert created["result"].unique_id == "subject"
    duplicate = await _start(hass, client, token)
    assert duplicate["reason"] == "already_configured"
    assert len(hass.config_entries.async_entries("spacexsi")) == 1


@pytest.mark.parametrize("kind", ["stt", "tts", "conversation", "ai_task_data"])
async def test_subentry_needs_loaded_account(kind):
    cls = (
        config_flow.SpaceXSISpeechSubentryFlow
        if kind in ("tts", "stt")
        else config_flow.SpaceXSIEntitySubentryFlow
    )
    flow = cls()
    flow.flow_id = "flow"
    flow.hass = MagicMock()
    flow.handler = ("entry", kind)
    flow.context = {"source": "user"}
    flow.hass.config_entries.async_get_known_entry.return_value.state = (
        ConfigEntryState.SETUP_RETRY
    )
    assert (await flow.async_step_user())["reason"] == "entry_not_loaded"


@pytest.mark.parametrize("kind", ["stt", "tts"])
async def test_speech_subentry_round_trip(setup_flow, kind):
    """Changing settings must retain the user-selected speech entity."""
    hass, client, token = setup_flow
    form = await _start(hass, client, token)
    result = await hass.config_entries.flow.async_configure(
        form["flow_id"], {"model": "fixture-model"}
    )
    entry = result["result"]
    flows = hass.config_entries.subentries
    key = (entry.entry_id, kind)
    create = await flows.async_init(key, context={"source": "user"})
    assert create["step_id"] == "init"
    added = await flows.async_configure(create["flow_id"], {"name": "Kitchen"})
    assert added["type"] is FlowResultType.CREATE_ENTRY
    await hass.async_block_till_done()
    sid = next(s for s, v in entry.subentries.items() if v.title == "Kitchen")
    update = await flows.async_init(
        key, context={"source": "reconfigure", "subentry_id": sid}
    )
    settings = {"tts_speed": 1.3} if kind == "tts" else {}
    saved = await flows.async_configure(update["flow_id"], settings)
    assert saved["reason"] == "reconfigure_successful"
    await hass.async_block_till_done()
    assert entry.subentries[sid].title == "Kitchen"
    assert dict(entry.subentries[sid].data) == settings
