"""Validate the packaged integration with a standalone Home Assistant instance."""

import asyncio
import json
import shutil
from pathlib import Path
from time import time
from types import MappingProxyType
from unittest.mock import AsyncMock, patch

import pytest
from homeassistant import loader
from homeassistant.bootstrap import async_from_config_dict
from homeassistant.components import ai_task, conversation
from homeassistant.components.conversation.chat_log import Attachment
from homeassistant.config_entries import ConfigEntry, ConfigEntryState
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import entity_registry, llm


async def test_install_and_upgrade(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    """Load all platforms while retaining a legacy account and its agent IDs."""
    source = Path(__file__).resolve().parents[1] / "custom_components" / "spacexsi"
    shutil.copytree(source, tmp_path / "custom_components" / "spacexsi")
    monkeypatch.syspath_prepend(str(tmp_path))

    from custom_components import spacexsi
    from custom_components.spacexsi import config_flow
    from custom_components.spacexsi._client import (
        Account,
        DeviceAuthorization,
        GeneratedImage,
        OAuthToken,
    )
    from custom_components.spacexsi.entity import configured_model

    hass = HomeAssistant(str(tmp_path))
    loader.async_setup(hass)
    hass.config.skip_pip = True
    token = {
        "access_token": "synthetic-access",
        "refresh_token": "synthetic-refresh",
        "expires_at": time() + 3600,
        "expires_in": 3600,
        "token_type": "Bearer",
    }
    subentries = [
        {
            "subentry_type": "conversation",
            "title": "Grok",
            "data": {"model": "grok-fixture"},
        },
        {
            "subentry_type": "conversation",
            "title": "Old agent",
            "data": {"model": "retired-model"},
        },
        {
            "subentry_type": "ai_task_data",
            "title": "AI Task",
            "data": {"model": "grok-fixture"},
        },
        {"subentry_type": "stt", "title": "Speech recognition", "data": {}},
        {
            "subentry_type": "tts",
            "title": "Speech synthesis",
            "data": {"tts_speed": 1.0},
        },
    ]
    for index, subentry in enumerate(subentries):
        subentry.update(subentry_id=f"test-{index}", unique_id=None)
    entry = ConfigEntry(
        data={"auth_implementation": "spacexsi", "token": token},
        discovery_keys=MappingProxyType({}),
        domain="spacexsi",
        minor_version=1,
        options={},
        pref_disable_new_entities=False,
        pref_disable_polling=False,
        source="user",
        subentries_data=subentries,
        title="Isolated account",
        unique_id="synthetic-account",
        version=1,
    )

    try:
        assert await async_from_config_dict({"spacexsi": {}}, hass) is hass
        integration = await loader.async_get_integration(hass, "spacexsi")
        assert not integration.is_built_in
        manifest = json.loads((source / "manifest.json").read_text(encoding="utf-8"))
        assert str(integration.version) == manifest["version"]
        for action in ("generate_video", "publish_media"):
            assert hass.services.has_service("spacexsi", action)

        with patch.object(spacexsi, "create_client") as create_client:
            create_client.return_value.async_list_models = AsyncMock(
                return_value=(
                    "grok-fixture",
                    "grok-imagine-image-2.0",
                    "grok-imagine-video-1.5",
                    "grok-voice-3.0",
                )
            )
            await hass.config_entries.async_add(entry)
            await hass.async_block_till_done()
            assert entry.state == ConfigEntryState.LOADED
            assert entry.data["auth_implementation"] == spacexsi.AUTH_IMPLEMENTATION
            assert dict(entry.data["token"]) == token
            assert set(entry.subentries) == {row["subentry_id"] for row in subentries}
            assert entry.runtime_data.models == ("grok-fixture",)
            assert configured_model(entry, entry.subentries["test-0"]) == "grok-fixture"
            with pytest.raises(HomeAssistantError) as error:
                configured_model(entry, entry.subentries["test-1"])
            assert error.value.translation_key == "model_unavailable"
            registry = entity_registry.async_get(hass)
            assert (
                len(
                    entity_registry.async_entries_for_config_entry(
                        registry, entry.entry_id
                    )
                )
                == 5
            )

            new_token = {**token, "access_token": "synthetic-new-access"}
            client = create_client.return_value
            client.async_request_device_authorization = AsyncMock(
                return_value=DeviceAuthorization(
                    "fixture-device",
                    "ABCD-1234",
                    "https://accounts.x.ai/device",
                    "https://accounts.x.ai/device",
                    120,
                    5,
                    0,
                )
            )
            approved = asyncio.Event()

            async def poll_device_token(device: DeviceAuthorization) -> OAuthToken:
                await approved.wait()
                return OAuthToken(new_token)

            client.async_poll_device_token = AsyncMock(side_effect=poll_device_token)
            client.async_get_account = AsyncMock(
                return_value=Account(entry.unique_id, None, None)
            )

            original_runtime = entry.runtime_data
            result = await hass.config_entries.flow.async_init(
                "spacexsi",
                context={"source": "reauth", "entry_id": entry.entry_id},
                data=dict(entry.data),
            )
            assert result["step_id"] == "reauth_confirm"
            with patch.object(config_flow, "create_client", return_value=client):
                result = await hass.config_entries.flow.async_configure(
                    result["flow_id"], {}
                )
                assert result["type"] is FlowResultType.SHOW_PROGRESS
                approved.set()
                await hass.async_block_till_done()
                result = await hass.config_entries.flow.async_configure(
                    result["flow_id"]
                )
            await hass.async_block_till_done()
            client.async_poll_device_token.assert_awaited_once()
            assert result["type"] is FlowResultType.ABORT
            assert result["reason"] == "reauth_successful"
            assert entry.state == ConfigEntryState.LOADED
            assert entry.runtime_data is not original_runtime
            assert dict(entry.data["token"]) == new_token
            assert set(entry.subentries) == {row["subentry_id"] for row in subentries}
            assert "has an update listener and should use it" not in caplog.text

            image_model = "grok-imagine-image-fixture"
            result = await hass.config_entries.subentries.async_init(
                (entry.entry_id, "ai_task_data"),
                context={"source": "reconfigure", "subentry_id": "test-2"},
            )
            assert result["type"] is FlowResultType.FORM
            result = await hass.config_entries.subentries.async_configure(
                result["flow_id"], {"model": "grok-fixture", "image_model": image_model}
            )
            assert result["reason"] == "reconfigure_successful"
            await hass.async_block_till_done()
            client.async_generate_image = AsyncMock(
                return_value=GeneratedImage(b"fixture image", "image/png", image_model)
            )
            (task_entry,) = [
                row
                for row in entity_registry.async_entries_for_config_entry(
                    registry, entry.entry_id
                )
                if row.domain == "ai_task"
            ]
            await ai_task.async_generate_image(
                hass,
                task_name="Fixture",
                entity_id=task_entry.entity_id,
                instructions="Draw a square",
            )
            client.async_generate_image.assert_awaited_once_with(
                "synthetic-new-access", model=image_model, prompt="Draw a square"
            )

            client.async_get_account.return_value = Account("new-fixture", None, None)
            original_catalog = client.async_list_models.return_value
            client.async_list_models.return_value = ("grok-imagine-image-2.0",)
            with patch.object(config_flow, "create_client", return_value=client):
                result = await hass.config_entries.flow.async_init(
                    "spacexsi", context={"source": "user"}
                )
                assert result["type"] is FlowResultType.SHOW_PROGRESS_DONE
                result = await hass.config_entries.flow.async_configure(
                    result["flow_id"]
                )
                assert result["step_id"] == "no_models_available"
                client.async_list_models.return_value = original_catalog
                result = await hass.config_entries.flow.async_configure(
                    result["flow_id"], {}
                )
            assert result["step_id"] == "conversation"
            assert (
                result["data_schema"]({"model": "grok-fixture"})["model"]
                == "grok-fixture"
            )
            hass.config_entries.flow.async_abort(result["flow_id"])

            assert await hass.config_entries.async_unload(entry.entry_id)
            assert entry.state == ConfigEntryState.NOT_LOADED
    finally:
        await hass.async_stop(force=True)


async def test_assist_tool_schemas(tmp_path: Path) -> None:
    """Keep the native Assist tool definitions compatible with Grok."""
    from custom_components.spacexsi.conversation import _format_tool

    hass = HomeAssistant(str(tmp_path))
    loader.async_setup(hass)
    hass.config.skip_pip = True
    try:
        assert await async_from_config_dict({"conversation": {}}, hass) is hass
        api = await llm.async_get_api(
            hass,
            llm.LLM_API_ASSIST,
            llm.LLMContext(
                platform="spacexsi",
                context=None,
                language="en",
                assistant="conversation",
                device_id=None,
                agent_id="conversation.test_agent",
            ),
        )
        schemas = {
            tool.name: _format_tool(tool, api.custom_serializer).parameters
            for tool in api.tools
        }
        for name, schema in schemas.items():
            assert schema.get("type") == "object", name
            for keyword in ("anyOf", "oneOf"):
                for branch in schema.get(keyword, ()):
                    assert branch.get("type") == "object", (name, keyword, branch)

        schedule = schemas["intent__schedule_command"]
        assert schedule["required"] == ["command"]
        assert schedule["additionalProperties"] is False
        assert {tuple(branch["required"]) for branch in schedule["anyOf"]} == {
            ("hours",),
            ("minutes",),
            ("seconds",),
        }
    finally:
        await hass.async_stop(force=True)


async def test_attachment_survives_a_tool_round(tmp_path: Path) -> None:
    """Reuse current attachment bytes across requests and omit older attachments."""
    from custom_components.spacexsi._client import Message, ToolResult
    from custom_components.spacexsi.conversation import (
        _async_prepare_attached_turn,
        _convert_content,
    )

    path = tmp_path / "fixture.pdf"
    payload = b"%PDF-fixture"
    path.write_bytes(payload)
    attachment = Attachment("fixture", "application/pdf", path)
    older = conversation.UserContent("", attachments=[attachment])
    current = conversation.UserContent("Read this file", attachments=[attachment])
    tool_result = conversation.ToolResultContent(
        agent_id="conversation.grok",
        tool_call_id="fixture-call",
        tool_name="FixtureTool",
        result=llm.ToolResult(data={}, error=True),
    )
    hass = HomeAssistant(str(tmp_path))
    try:
        attached_turn = await _async_prepare_attached_turn(hass, [older, current])
        path.unlink()
        messages = _convert_content([older, current, tool_result], attached_turn)
        assert len(messages) == 2
        assert isinstance(messages[0], Message)
        assert messages[0].attachments[0].data == payload
        assert isinstance(messages[1], ToolResult)
        assert json.loads(messages[1].output) == {"data": {}, "error": True}

        next_turn = [older, current, conversation.UserContent("New question")]
        assert await _async_prepare_attached_turn(hass, next_turn) is None
        assert _convert_content(next_turn) == [
            Message("user", "Read this file"),
            Message("user", "New question"),
        ]
    finally:
        await hass.async_stop(force=True)
