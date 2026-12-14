"""Validate the packaged integration with a standalone Home Assistant instance."""

import asyncio
import json
import shutil
from pathlib import Path
from time import time
from types import MappingProxyType
from unittest.mock import AsyncMock, MagicMock, patch

import probatio
import pytest
from aiohttp import ClientSession
from homeassistant import loader
from homeassistant.auth.const import GROUP_ID_ADMIN, GROUP_ID_USER
from homeassistant.bootstrap import async_from_config_dict
from homeassistant.components import ai_task, conversation, stt
from homeassistant.components.conversation.chat_log import Attachment
from homeassistant.config_entries import ConfigEntry, ConfigEntryState
from homeassistant.core import Context, HomeAssistant
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.exceptions import (
    HomeAssistantError,
    ServiceValidationError,
    Unauthorized,
)
from homeassistant.helpers import entity_registry, llm, selector
from httpx2 import AsyncClient, MockTransport, Request, Response


async def test_install_and_upgrade(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    unused_tcp_port: int,
) -> None:
    """Load all platforms while retaining a legacy account and its agent IDs."""
    source = Path(__file__).resolve().parents[1] / "custom_components" / "spacexsi"
    shutil.copytree(source, tmp_path / "custom_components" / "spacexsi")
    monkeypatch.syspath_prepend(str(tmp_path))

    from custom_components import spacexsi
    from custom_components.spacexsi import config_flow
    from custom_components.spacexsi._client import (
        Account,
        Completion,
        DeviceAuthorization,
        GeneratedImage,
        Message,
        OAuthToken,
        ResponseItem,
        SpaceXAISubscriptionClient,
        ToolCall,
        ToolResult,
    )
    from custom_components.spacexsi.conversation import _REPLAY_HISTORY
    from custom_components.spacexsi.entity import async_access_token, configured_model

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
        config = {
            "spacexsi": {},
            "http": {"server_host": "127.0.0.1", "server_port": unused_tcp_port},
        }
        assert await async_from_config_dict(config, hass) is hass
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
            assert entry.runtime_data.image_models == ("grok-imagine-image-2.0",)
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
            refresh_started = asyncio.Event()
            finish_refresh = asyncio.Event()
            account_checked = asyncio.Event()

            async def poll_device_token(device: DeviceAuthorization) -> OAuthToken:
                await approved.wait()
                return OAuthToken(new_token)

            async def old_refresh(current_token: dict) -> dict:
                assert current_token["access_token"] == token["access_token"]
                refresh_started.set()
                await finish_refresh.wait()
                return {**token, "access_token": "stale-refresh-result"}

            async def get_account(access_token: str) -> Account:
                assert access_token == new_token["access_token"]
                account_checked.set()
                return Account(entry.unique_id, None, None)

            client.async_poll_device_token = AsyncMock(side_effect=poll_device_token)
            client.async_get_account = AsyncMock(side_effect=get_account)

            original_runtime = entry.runtime_data
            hass.config_entries.async_update_entry(
                entry, data={**entry.data, "token": {**token, "expires_at": 0}}
            )
            with (
                patch.object(config_flow, "create_client", return_value=client),
                patch.object(
                    original_runtime.oauth_session.implementation,
                    "async_refresh_token",
                    side_effect=old_refresh,
                ),
            ):
                async with asyncio.timeout(10), asyncio.TaskGroup() as tasks:
                    tasks.create_task(async_access_token(hass, entry))
                    await refresh_started.wait()
                    manager = hass.config_entries.flow
                    result = await manager.async_init(
                        "spacexsi",
                        context={"source": "reauth", "entry_id": entry.entry_id},
                        data=dict(entry.data),
                    )
                    assert result["step_id"] == "reauth_confirm"
                    result = await manager.async_configure(result["flow_id"], {})
                    assert result["type"] is FlowResultType.SHOW_PROGRESS
                    approved.set()
                    await hass.async_block_till_done()
                    reauth = tasks.create_task(
                        manager.async_configure(result["flow_id"])
                    )
                    await account_checked.wait()
                    finish_refresh.set()
                result = reauth.result()
            await hass.async_block_till_done()
            client.async_poll_device_token.assert_awaited_once()
            assert result["type"] is FlowResultType.ABORT
            assert result["reason"] == "reauth_successful"
            assert entry.state == ConfigEntryState.LOADED
            assert entry.runtime_data is not original_runtime
            assert dict(entry.data["token"]) == new_token
            assert set(entry.subentries) == {row["subentry_id"] for row in subentries}
            assert "has an update listener and should use it" not in caplog.text

            agent_entry = next(
                row
                for row in entity_registry.async_entries_for_config_entry(
                    registry, entry.entry_id
                )
                if row.config_subentry_id == "test-0"
            )
            reasoning = ResponseItem(
                {
                    "type": "reasoning",
                    "id": "reasoning-fixture",
                    "summary": [],
                    "encrypted_content": "opaque-state",
                }
            )
            client.async_create_response = AsyncMock(
                side_effect=[
                    Completion("Got it", (), (reasoning,)),
                    Completion("Blue", ()),
                    Completion("New chat", ()),
                ]
            )
            first_turn = await conversation.async_converse(
                hass,
                "Remember blue.",
                None,
                Context(),
                language="en",
                agent_id=agent_entry.entity_id,
            )
            assert first_turn.conversation_id
            await conversation.async_converse(
                hass,
                "What color?",
                first_turn.conversation_id,
                Context(),
                language="en",
                agent_id=agent_entry.entity_id,
            )
            await conversation.async_converse(
                hass,
                "What color?",
                None,
                Context(),
                language="en",
                agent_id=agent_entry.entity_id,
            )
            first, next_turn, new_chat = (
                call.kwargs for call in client.async_create_response.await_args_list
            )
            assert first["prompt_cache_key"] == next_turn["prompt_cache_key"]
            assert first["prompt_cache_key"] != new_chat["prompt_cache_key"]
            assert next_turn["input_data"][1:] == [
                Message("user", "Remember blue."),
                reasoning,
                Message("user", "What color?"),
            ]
            assert new_chat["input_data"][1:] == [Message("user", "What color?")]
            assert first_turn.conversation_id in hass.data[_REPLAY_HISTORY]

            from homeassistant.helpers import chat_session

            deltas = []
            streamed_requests = []

            async def stream_reply(*args, **kwargs):
                streamed_requests.append(kwargs)
                yield "Streamed "
                yield "reply"
                yield Completion("Streamed reply", ())

            client.async_stream_response = stream_reply
            with (
                chat_session.async_get_chat_session(
                    hass, first_turn.conversation_id, context=Context()
                ) as session,
                conversation.async_get_chat_log(
                    hass,
                    session,
                    chat_log_delta_listener=lambda _, delta: deltas.append(delta),
                ),
            ):
                streamed = await conversation.async_converse(
                    hass,
                    "Continue.",
                    session.conversation_id,
                    Context(),
                    language="en",
                    agent_id=agent_entry.entity_id,
                )
            assert streamed.response.as_dict()["speech"]["plain"]["speech"] == (
                "Streamed reply"
            )
            # Audio-capable Core also sends the user's transcript to listeners.
            assert [
                delta["content"]
                for delta in deltas
                if delta.get("role") != "user" and delta.get("content")
            ] == [
                "Streamed ",
                "reply",
            ]
            (stream_request,) = streamed_requests
            assert stream_request["prompt_cache_key"] == first["prompt_cache_key"]
            assert reasoning in stream_request["input_data"]

            (task_entry,) = [
                row
                for row in entity_registry.async_entries_for_config_entry(
                    registry, entry.entry_id
                )
                if row.domain == "ai_task"
            ]
            decisions = ai_task.AITaskEntityFeature.EVALUATE
            assert (
                not hass.states.get(task_entry.entity_id).attributes[
                    "supported_features"
                ]
                & decisions
            )
            image_model = "grok-imagine-image-fixture"
            result = await hass.config_entries.subentries.async_init(
                (entry.entry_id, "ai_task_data"),
                context={"source": "reconfigure", "subentry_id": "test-2"},
            )
            assert result["type"] is FlowResultType.FORM
            result = await hass.config_entries.subentries.async_configure(
                result["flow_id"],
                {
                    "model": "grok-fixture",
                    "image_model": image_model,
                    "image_aspect_ratio": "1:1",
                    "image_resolution": "2k",
                    "enable_decisions": True,
                },
            )
            assert result["reason"] == "reconfigure_successful"
            await hass.async_block_till_done()
            assert first_turn.conversation_id not in hass.data[_REPLAY_HISTORY]
            assert (
                hass.states.get(task_entry.entity_id).attributes["supported_features"]
                & decisions
            )

            def respond_to_evaluation(request: Request) -> Response:
                assert request.url.path == "/v1/responses"
                body = json.loads(request.content)
                assert body["tools"] == []
                assert body["text"]["format"]["strict"] is True
                assert body["text"]["format"]["schema"]["required"] == ["maintenance"]
                return Response(
                    200,
                    json={
                        "id": "evaluation-response",
                        "object": "response",
                        "created_at": 0,
                        "status": "completed",
                        "model": "grok-fixture",
                        "output": [
                            {
                                "type": "message",
                                "role": "assistant",
                                "content": [
                                    {
                                        "type": "output_text",
                                        "text": '{"maintenance":0.92}',
                                    }
                                ],
                            }
                        ],
                    },
                )

            async with (
                ClientSession() as websession,
                AsyncClient(
                    transport=MockTransport(respond_to_evaluation)
                ) as transport,
            ):
                provider = SpaceXAISubscriptionClient(websession, transport)
                client.async_create_response = provider.async_create_response
                result = await hass.services.async_call(
                    "ai_task",
                    "evaluate",
                    {
                        "entity_id": task_entry.entity_id,
                        "task_name": "Evaluate fixture",
                        "state": "The filter is overdue for replacement.",
                        "questions": {
                            "maintenance": {
                                "type": "noul",
                                "instructions": "Is maintenance due?",
                            }
                        },
                    },
                    blocking=True,
                    return_response=True,
                )
            assert result["answers"] == {"maintenance": {"type": "noul", "noul": 0.92}}

            client.async_generate_image = AsyncMock(
                return_value=GeneratedImage(b"fixture image", "image/png", image_model)
            )
            await ai_task.async_generate_image(
                hass,
                task_name="Fixture",
                entity_id=task_entry.entity_id,
                instructions="Draw a square",
            )
            client.async_generate_image.assert_awaited_once_with(
                "synthetic-new-access",
                model=image_model,
                prompt="Draw a square",
                aspect_ratio="1:1",
                resolution="2k",
            )

            native_call = ResponseItem(
                {
                    "type": "function_call",
                    "id": "provider-item",
                    "call_id": "test-call",
                    "name": "llm__GetDateTime",
                    "arguments": "{}",
                }
            )
            client.async_create_response = AsyncMock(
                side_effect=[
                    Completion(
                        "",
                        (ToolCall("test-call", "llm__GetDateTime", {}),),
                        (native_call,),
                    ),
                    Completion('{"color":null}', ()),
                ]
            )
            result = await ai_task.async_generate_data(
                hass,
                task_name="Resolve the result",
                entity_id=task_entry.entity_id,
                instructions="Read the date and leave the color empty if unknown.",
                structure=probatio.Schema(
                    {
                        probatio.Optional("color"): selector.SelectSelector(
                            {"options": ["red", "blue"]}
                        )
                    }
                ),
                llm_api=next(
                    api
                    for api in llm.async_get_apis(hass)
                    if api.id == llm.LLM_API_ASSIST
                ),
            )
            assert result.data == {"color": None}
            first, follow_up = (
                call.kwargs for call in client.async_create_response.await_args_list
            )
            assert "llm__GetDateTime" in {tool.name for tool in first["tools"]}
            assert first["response_format"] == follow_up["response_format"]
            assert first["prompt_cache_key"] == follow_up["prompt_cache_key"]
            assert follow_up["input_data"][:-1] == [*first["input_data"], native_call]
            assert first["response_format"].schema["properties"]["color"]["anyOf"] == [
                {"type": "string", "enum": ["red", "blue"]},
                {"type": "null"},
            ]
            tool_result = follow_up["input_data"][-1]
            assert isinstance(tool_result, ToolResult)
            assert tool_result.call_id == "test-call"
            assert json.loads(tool_result.output)["data"]["date"]

            assert await hass.config_entries.async_unload(entry.entry_id)
            assert entry.state == ConfigEntryState.NOT_LOADED
    finally:
        await hass.async_stop(force=True)


@pytest.mark.parametrize("api_id", [llm.LLM_API_ASSIST, llm.LLM_API_HOME_ASSISTANT])
async def test_native_llm_tool_schemas(
    tmp_path: Path, api_id: str, unused_tcp_port: int
) -> None:
    """Check native tool definitions and Home Assistant's administrator boundary."""
    from custom_components.spacexsi.conversation import _format_tool

    hass = HomeAssistant(str(tmp_path))
    loader.async_setup(hass)
    hass.config.skip_pip = True
    try:
        config = {
            "conversation": {},
            "config": {},
            "automation": [],
            "http": {"server_host": "127.0.0.1", "server_port": unused_tcp_port},
        }
        assert await async_from_config_dict(config, hass) is hass
        llm_context = llm.LLMContext(
            platform="spacexsi",
            context=None,
            language="en",
            assistant="conversation",
            device_id=None,
            agent_id="conversation.test_agent",
        )
        if api_id == llm.LLM_API_HOME_ASSISTANT:
            with pytest.raises(Unauthorized):
                await llm.async_get_api(hass, api_id, llm_context)
            admin = await hass.auth.async_create_user(
                "Test admin", group_ids=[GROUP_ID_ADMIN]
            )
            user = await hass.auth.async_create_user(
                "Test resident", group_ids=[GROUP_ID_USER]
            )
            llm_context.context = Context(user_id=user.id)
            with pytest.raises(Unauthorized):
                await llm.async_get_api(hass, api_id, llm_context)
            llm_context.context = Context(user_id=admin.id)

        api = await llm.async_get_api(hass, api_id, llm_context)
        schemas = {
            tool.name: _format_tool(tool, api.custom_serializer).parameters
            for tool in api.tools
        }
        for name, schema in schemas.items():
            assert schema.get("type") == "object", name
            for keyword in ("anyOf", "oneOf"):
                for branch in schema.get(keyword, ()):
                    assert branch.get("type") == "object", (name, keyword, branch)

        if api_id == llm.LLM_API_ASSIST:
            schedule = schemas["intent__schedule_command"]
            assert schedule["required"] == ["command"]
            assert schedule["additionalProperties"] is False
            assert {tuple(branch["required"]) for branch in schedule["anyOf"]} == {
                ("hours",),
                ("minutes",),
                ("seconds",),
            }
            assert "config__get_config_entries" not in schemas
        else:
            assert {
                "automation__get_config",
                "config__get_config_entries",
                "config__update_area_settings",
                "config__update_device_settings",
            } <= schemas.keys()
    finally:
        await hass.async_stop(force=True)


@pytest.mark.parametrize(
    ("audio_format", "codec", "accepted"),
    [
        (stt.AudioFormats.WAV, stt.AudioCodecs.PCM, True),
        (stt.AudioFormats.OGG, stt.AudioCodecs.OPUS, True),
        (stt.AudioFormats.WAV, stt.AudioCodecs.OPUS, False),
        (stt.AudioFormats.OGG, stt.AudioCodecs.PCM, False),
    ],
)
def test_speech_format_matches_codec(
    audio_format: stt.AudioFormats, codec: stt.AudioCodecs, accepted: bool
) -> None:
    """Reject metadata that would pair an audio container with the wrong codec."""
    from custom_components.spacexsi.stt import SpaceXSISttEntity

    entity = SpaceXSISttEntity(MagicMock(), MagicMock())
    metadata = stt.SpeechMetadata(
        "en",
        audio_format,
        codec,
        stt.AudioBitRates.BITRATE_16,
        stt.AudioSampleRates.SAMPLERATE_16000,
        stt.AudioChannels.CHANNEL_MONO,
    )
    assert entity.check_metadata(metadata) is accepted


async def test_attachment_survives_a_tool_round(tmp_path: Path) -> None:
    """Keep the exact uploaded attachment across requests in the same chat."""
    from custom_components.spacexsi._client import Message, ToolResult
    from custom_components.spacexsi.conversation import (
        _async_prepare_attached_turn,
        _convert_content,
        _ReplayHistory,
    )

    path = tmp_path / "fixture.pdf"
    payload = b"%PDF-fixture"
    path.write_bytes(payload)
    attachment = Attachment("fixture", "APPLICATION/PDF; charset=binary", path)
    current = conversation.UserContent("Read this file", attachments=[attachment])
    tool_result = conversation.ToolResultContent(
        agent_id="conversation.grok",
        tool_call_id="fixture-call",
        tool_name="FixtureTool",
        result=llm.ToolResult(data={}, error=True),
    )
    hass = HomeAssistant(str(tmp_path))
    history = _ReplayHistory(("account", "conversation.grok", "grok-fixture"))
    try:
        await _async_prepare_attached_turn(hass, [current], history)
        path.unlink()
        messages = _convert_content([current, tool_result], history)
        assert len(messages) == 2
        assert isinstance(messages[0], Message)
        assert messages[0].attachments[0].media_type == "application/pdf"
        assert messages[0].attachments[0].data == payload
        assert isinstance(messages[1], ToolResult)
        assert json.loads(messages[1].output) == {"data": {}, "error": True}

        next_turn = [current, conversation.UserContent("New question")]
        await _async_prepare_attached_turn(hass, next_turn, history)
        assert _convert_content(next_turn, history) == [
            messages[0],
            Message("user", "New question"),
        ]
    finally:
        await hass.async_stop(force=True)


async def test_provider_history_is_session_private(tmp_path: Path) -> None:
    """Keep replay items out of traces and clear them with the chat session."""
    from dataclasses import asdict

    from homeassistant.helpers import chat_session

    from custom_components.spacexsi._client import Message, ResponseItem
    from custom_components.spacexsi.conversation import (
        _convert_content,
        _replay_history,
    )

    hass = HomeAssistant(str(tmp_path))
    scope = ("account", "conversation.agent", "grok-fixture")
    item = ResponseItem({"type": "reasoning", "encrypted_content": "opaque-state"})
    try:
        with chat_session.async_get_chat_session(hass, context=None) as session:
            log = conversation.ChatLog(hass, session.conversation_id)
            with _replay_history(log, scope) as history:
                reply = conversation.AssistantContent(
                    agent_id=scope[1],
                    content="Visible reply",
                    native=history.save_response((item,)),
                )
                assert _convert_content([reply], history) == [item]
                assert "opaque-state" not in repr(asdict(reply))
            for other_scope in (
                ("different-account", *scope[1:]),
                (scope[0], "conversation.other", scope[2]),
                (*scope[:2], "grok-other"),
            ):
                with _replay_history(log, other_scope) as other_history:
                    assert _convert_content([reply], other_history) == [
                        Message("assistant", "Visible reply")
                    ]
            with _replay_history(log, scope) as new_history:
                assert new_history is not history
            session.async_cleanup()
            with _replay_history(log, scope) as after_cleanup:
                assert after_cleanup is not new_history
    finally:
        await hass.async_stop(force=True)


async def test_replay_budget_evicts_the_older_chat(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Keep the current chat intact if the aggregate replay budget is reached."""
    from homeassistant.helpers import chat_session

    from custom_components.spacexsi._client import ResponseItem
    from custom_components.spacexsi.conversation import _replay_history

    hass = HomeAssistant(str(tmp_path))
    scope = ("account", "conversation.agent", "grok-fixture")
    item = ResponseItem({"type": "reasoning", "encrypted_content": "fixture"})
    try:
        with chat_session.async_get_chat_session(hass, context=None) as older:
            old_log = conversation.ChatLog(hass, older.conversation_id)
            with _replay_history(old_log, scope) as old:
                old.save_response((item,))
        with chat_session.async_get_chat_session(hass, context=None) as active:
            active_log = conversation.ChatLog(hass, active.conversation_id)
            with _replay_history(active_log, scope) as current:
                current.save_response((item,))
                monkeypatch.setattr(
                    "custom_components.spacexsi.conversation._MAX_REPLAY_BYTES",
                    current.retained_bytes,
                )

        with (
            chat_session.async_get_chat_session(
                hass, older.conversation_id, context=None
            ),
            _replay_history(old_log, scope) as restored,
        ):
            assert not restored.responses
            assert current.responses
    finally:
        await hass.async_stop(force=True)


async def test_replay_eviction_keeps_overlapping_turns(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Evict the idle chat even when another in-flight chat was used earlier."""
    from homeassistant.helpers import chat_session

    from custom_components.spacexsi._client import ResponseItem
    from custom_components.spacexsi.conversation import (
        _limit_replay_storage,
        _replay_history,
    )

    hass = HomeAssistant(str(tmp_path))
    scope = ("account", "conversation.agent", "grok-fixture")
    item = ResponseItem({"type": "reasoning", "encrypted_content": "fixture"})
    waiting_for_provider = asyncio.Event()
    provider_replied = asyncio.Event()

    async def first_turn() -> None:
        with chat_session.async_get_chat_session(hass, "first", context=None):
            log = conversation.ChatLog(hass, "first")
            with _replay_history(log, scope) as history:
                marker = history.save_response((item,))
                waiting_for_provider.set()
                await provider_replied.wait()
                assert marker in history.responses
            with _replay_history(log, scope) as followed_up:
                assert marker in followed_up.responses

    try:
        async with asyncio.TaskGroup() as tasks:
            tasks.create_task(first_turn())
            try:
                await waiting_for_provider.wait()
                idle_log = conversation.ChatLog(hass, "idle")
                with (
                    chat_session.async_get_chat_session(hass, "idle", context=None),
                    _replay_history(idle_log, scope) as idle,
                ):
                    idle.save_response((item,))
                with (
                    chat_session.async_get_chat_session(hass, "current", context=None),
                    _replay_history(
                        conversation.ChatLog(hass, "current"), scope
                    ) as current,
                ):
                    current.save_response((item,))
                    monkeypatch.setattr(
                        "custom_components.spacexsi.conversation._MAX_REPLAY_BYTES",
                        current.retained_bytes * 2,
                    )
                    _limit_replay_storage(hass)
                with (
                    chat_session.async_get_chat_session(hass, "idle", context=None),
                    _replay_history(idle_log, scope) as restored,
                ):
                    assert not restored.responses
            finally:
                provider_replied.set()
    finally:
        await hass.async_stop(force=True)


async def test_publish_media_rejects_other_local_files(tmp_path: Path) -> None:
    """Do not sign a local file outside the action's image and video contract."""
    from custom_components.spacexsi import media

    resolved = MagicMock(path=tmp_path / "fixture.txt", mime_type="text/plain")
    with (
        patch.object(media.media_source, "async_resolve_media", return_value=resolved),
        patch.object(media, "async_sign_path") as sign_path,
        pytest.raises(ServiceValidationError) as error,
    ):
        await media.async_publish_media(
            MagicMock(), "media-source://media_source/local/fixture.txt"
        )
    assert error.value.translation_key == "unsupported_media"
    sign_path.assert_not_called()
