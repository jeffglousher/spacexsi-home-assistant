"""Exercise administrator tools, preferred data tasks and local media through HA."""

import base64
import io
import json
import shutil
import wave
from importlib.util import find_spec
from pathlib import Path
from time import time
from types import MappingProxyType
from unittest.mock import AsyncMock, Mock, patch

import pytest
from aiohttp import ClientSession, web
from aiohttp.test_utils import TestServer
from homeassistant import loader
from homeassistant.auth.const import GROUP_ID_ADMIN, GROUP_ID_USER
from homeassistant.bootstrap import async_from_config_dict
from homeassistant.components import conversation
from homeassistant.components.ai_task.const import DATA_PREFERENCES
from homeassistant.config_entries import ConfigEntry, ConfigEntryState
from homeassistant.const import CONF_LLM_HASS_API
from homeassistant.core import Context, HomeAssistant
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.exceptions import HomeAssistantError, Unauthorized
from homeassistant.helpers import entity_registry, llm


@pytest.fixture
async def installed(tmp_path, monkeypatch, unused_tcp_port):
    """Load synthetic local entities and replace only their provider client."""
    source = Path(__file__).resolve().parents[1] / "custom_components" / "spacexsi"
    shutil.copytree(source, tmp_path / "custom_components" / "spacexsi")
    monkeypatch.syspath_prepend(str(tmp_path))
    from custom_components import spacexsi

    media_dir = tmp_path / "media"
    media_dir.mkdir()
    port = unused_tcp_port
    hass = HomeAssistant(str(tmp_path))
    loader.async_setup(hass)
    hass.config.skip_pip = True
    config = {
        "homeassistant": {"media_dirs": {"local": str(media_dir)}},
        "http": {"server_host": "127.0.0.1", "server_port": port},
        "config": {},
        "spacexsi": {},
    }
    try:
        assert await async_from_config_dict(config, hass) is hass
        with patch.object(spacexsi, "create_client") as create:
            client = create.return_value
            client.async_list_models = AsyncMock(return_value=("test-model",))
            entry = ConfigEntry(
                domain="spacexsi",
                title="Qualification account",
                unique_id="fixture",
                data={
                    "auth_implementation": spacexsi.AUTH_IMPLEMENTATION,
                    "token": {
                        "access_token": "synthetic",
                        "refresh_token": "synthetic-refresh",
                        "expires_at": time() + 3600,
                        "token_type": "Bearer",
                    },
                },
                subentries_data=[
                    {
                        "subentry_id": kind,
                        "unique_id": None,
                        "subentry_type": kind,
                        "title": kind,
                        "data": {"model": "test-model", **options},
                    }
                    for kind, options in [
                        (
                            "conversation",
                            {CONF_LLM_HASS_API: [llm.LLM_API_HOME_ASSISTANT]},
                        ),
                        ("ai_task_data", {}),
                    ]
                ],
                options={},
                discovery_keys=MappingProxyType({}),
                source="user",
                version=1,
                minor_version=1,
                pref_disable_new_entities=False,
                pref_disable_polling=False,
            )
            await hass.config_entries.async_add(entry)
            await hass.async_block_till_done()
            assert entry.state is ConfigEntryState.LOADED
            entities = {
                row.domain: row.entity_id
                for row in entity_registry.async_entries_for_config_entry(
                    entity_registry.async_get(hass), entry.entry_id
                )
            }
            yield hass, client, entities, port, media_dir, entry.entry_id
    finally:
        await hass.async_stop(force=True)


async def test_preferred_task_and_admin_tool(installed):
    """Run a default task and a provider-requested administrator tool."""
    from custom_components.spacexsi._client import Completion, ToolCall, ToolResult

    hass, client, entities, _, _, _ = installed
    hass.data[DATA_PREFERENCES].async_set_preferences(
        gen_data_entity_id=entities["ai_task"]
    )
    client.async_create_response = AsyncMock(
        return_value=Completion("Suggested name", (), total_tokens=12)
    )
    result = await hass.services.async_call(
        "ai_task",
        "generate_data",
        {"task_name": "Suggest a name", "instructions": "Name this automation"},
        blocking=True,
        return_response=True,
    )
    assert result["data"] == "Suggested name"
    entry = hass.config_entries.async_get_entry(installed[-1])
    assert entry.runtime_data.stats.reported_tokens == 12
    admin = await hass.auth.async_create_user("Admin", group_ids=[GROUP_ID_ADMIN])
    tool = "config__get_config_entries"
    client.async_create_response = AsyncMock(
        side_effect=[
            Completion("", (ToolCall("list-entries", tool, {"domain": "spacexsi"}),)),
            Completion("Found the account", ()),
        ]
    )
    await conversation.async_converse(
        hass,
        "Find the integration",
        None,
        Context(user_id=admin.id),
        language="en",
        agent_id=entities["conversation"],
    )
    first, second = client.async_create_response.await_args_list
    assert tool in {item.name for item in first.kwargs["tools"]}
    output = next(
        item for item in second.kwargs["input_data"] if isinstance(item, ToolResult)
    )
    assert output.call_id == "list-entries"
    assert entry.runtime_data.stats.tool_calls == 1
    assert entry.runtime_data.stats.completed == 2
    assert entry.runtime_data.stats.responses == 3
    assert entry.runtime_data.stats.responses_with_usage == 1
    entries = json.loads(output.output)["data"]["result"]
    assert [(item["domain"], item["title"]) for item in entries] == [
        ("spacexsi", "Qualification account")
    ]


async def test_structured_suggestions(installed):
    """Validate the preferred task through the action used by automations."""
    from custom_components.spacexsi._client import Completion

    hass, client, entities, _, _, entry_id = installed
    hass.data[DATA_PREFERENCES].async_set_preferences(
        gen_data_entity_id=entities["ai_task"]
    )
    client.async_create_response = AsyncMock()

    async def suggest(text):
        client.async_create_response.return_value = Completion(text, ())
        return await hass.services.async_call(
            "ai_task",
            "generate_data",
            {
                "task_name": "Suggest an automation name " * 5,
                "instructions": "Name and categorize the automation.",
                "structure": {
                    "name": {"selector": {"text": {}}, "required": True},
                    "category": {
                        "selector": {"select": {"options": ["Lighting", "Climate"]}}
                    },
                },
            },
            blocking=True,
            return_response=True,
        )

    result = await suggest('{"name":"Evening lights","category":null}')
    assert result["data"] == {"name": "Evening lights", "category": None}
    assert (
        len(client.async_create_response.await_args.kwargs["response_format"].name)
        == 64
    )
    for invalid in (
        "{}",
        '{"name":"Lights","category":"Unknown"}',
        '{"name":"A","name":"B"}',
        '{"name":"Lights","extra":true}',
        '{"name":NaN}',
        '{"name":1e500}',
        "[]",
    ):
        with pytest.raises(HomeAssistantError) as error:
            await suggest(invalid)
        assert error.value.translation_key == "invalid_structured_response"
    stats = hass.config_entries.async_get_entry(entry_id).runtime_data.stats
    assert stats.failed == 7
    assert stats.completed >= 1


async def test_provider_tools_follow_the_agent_opt_in(installed):
    """Only offer provider tools enabled through agent settings."""
    from custom_components.spacexsi._client import BuiltinTool, Completion

    hass, client, entities, _, _, entry_id = installed
    options = ("web_search", "x_search", "code_interpreter")
    client.async_create_response = AsyncMock(return_value=Completion("Done", ()))
    for enabled in (True, False):
        flow = await hass.config_entries.subentries.async_init(
            (entry_id, "conversation"),
            context={"source": "reconfigure", "subentry_id": "conversation"},
        )
        assert flow["type"] is FlowResultType.FORM
        result = await hass.config_entries.subentries.async_configure(
            flow["flow_id"],
            {
                "model": "test-model",
                CONF_LLM_HASS_API: [],
                **dict.fromkeys(options, enabled),
            },
        )
        assert result["reason"] == "reconfigure_successful"
        await hass.async_block_till_done()

        reply = await conversation.async_converse(
            hass,
            "Test the enabled features",
            None,
            Context(),
            language="en",
            agent_id=entities["conversation"],
        )
        assert reply.response.as_dict()["speech"]["plain"]["speech"] == "Done"
        offered = client.async_create_response.await_args.kwargs["tools"]
        assert offered == ([BuiltinTool(name) for name in options] if enabled else [])


@pytest.mark.skipif(
    not hasattr(conversation, "ConversationAudioInput"),
    reason="Core has separate speech providers only",
)
async def test_native_agent_audio(installed, monkeypatch):
    """Exercise the real Core agent registry, segmenter, transcript and audio sink."""
    from homeassistant.components import tts

    from custom_components.spacexsi import agent_audio
    from custom_components.spacexsi._client import Completion

    hass, client, entities, _, _, entry_id = installed
    flow = await hass.config_entries.subentries.async_init(
        (entry_id, "conversation"),
        context={"source": "reconfigure", "subentry_id": "conversation"},
    )
    result = await hass.config_entries.subentries.async_configure(
        flow["flow_id"],
        {"model": "test-model", "agent_voice": "eve", CONF_LLM_HASS_API: []},
    )
    assert result["reason"] == "reconfigure_successful"
    await hass.async_block_till_done()
    agent_id = entities["conversation"]
    info = conversation.async_get_agent_info(hass, agent_id)
    assert info.supports_audio_input and info.supports_audio_output

    detector = Mock()
    detector.Process10ms.side_effect = lambda frame: float(any(frame))
    monkeypatch.setattr(agent_audio, "MicroVad", lambda: detector)

    async def microphone():
        yield b"\x01" * 32000
        yield bytes(32000)
        pytest.fail("The detector should have ended the command")

    ended = Mock()
    audio = conversation.ConversationAudioInput(
        tts.PcmFormat(16000, 2, 1), microphone(), ended
    )
    output = Mock()
    client.async_transcribe = AsyncMock(return_value="Is it raining?")
    client.async_create_response = AsyncMock(
        return_value=Completion("It is sunny.", ())
    )
    wav = io.BytesIO()
    with wave.open(wav, "wb") as writer:
        writer.setparams((1, 2, 24000, 0, "NONE", ""))
        writer.writeframes(b"\x01\x00")
    client.async_synthesize_speech = AsyncMock(return_value=wav.getvalue())
    reply = await conversation.async_converse(
        hass,
        "",
        None,
        Context(),
        language="en",
        agent_id=agent_id,
        audio=audio,
        audio_output=output,
    )
    assert ended.called
    assert reply.response.speech["plain"]["speech"] == "It is sunny."
    assert (
        client.async_create_response.await_args.kwargs["input_data"][-1].content
        == "Is it raining?"
    )
    output.async_set_response_audio_stream.assert_called_once()
    fmt, stream = output.async_set_response_audio_stream.call_args.args
    assert fmt == tts.PcmFormat(24000, 2, 1)
    assert [chunk async for chunk in stream] == [b"\x01\x00"]


async def test_rate_limit_is_actionable_in_assist_and_ai_tasks(installed):
    """Expose a rate limit without retrying or showing the provider's payload."""
    from custom_components.spacexsi._client import RateLimitError

    hass, client, entities, _, _, entry_id = installed
    admin = await hass.auth.async_create_user("Admin", group_ids=[GROUP_ID_ADMIN])
    client.async_create_response = AsyncMock(
        side_effect=RateLimitError("private provider details")
    )
    reply = await conversation.async_converse(
        hass,
        "Synthetic question",
        None,
        Context(user_id=admin.id),
        language="en",
        agent_id=entities["conversation"],
    )
    response = reply.response.as_dict()
    assert response["response_type"] == "error"
    assert "Wait before trying again" in response["speech"]["plain"]["speech"]
    assert "private provider details" not in json.dumps(response)
    client.async_create_response.assert_awaited_once()

    client.async_generate_image = AsyncMock(side_effect=RateLimitError)
    with pytest.raises(HomeAssistantError) as error:
        await hass.services.async_call(
            "ai_task",
            "generate_image",
            {
                "task_name": "Test failure",
                "instructions": "Synthetic prompt",
                "entity_id": entities["ai_task"],
            },
            blocking=True,
            return_response=True,
        )
    assert error.value.translation_key == "rate_limited"
    client.async_generate_image.assert_awaited_once()

    client.async_generate_video = AsyncMock(side_effect=RateLimitError)
    with pytest.raises(HomeAssistantError) as error:
        await hass.services.async_call(
            "spacexsi",
            "generate_video",
            {"config_entry": entry_id, "prompt": "Synthetic prompt"},
            blocking=True,
            return_response=True,
            context=Context(user_id=admin.id),
        )
    assert error.value.translation_key == "rate_limited"
    client.async_generate_video.assert_awaited_once()


async def test_diagnostics_include_only_supported_settings(installed):
    """Keep credentials, instructions and titles out of exported diagnostics."""
    from custom_components.spacexsi.diagnostics import (
        async_get_config_entry_diagnostics,
    )

    hass, _, _, _, _, entry_id = installed
    entry = hass.config_entries.async_get_entry(entry_id)
    diagnostics_entry = Mock(
        version=entry.version,
        minor_version=entry.minor_version,
        state=entry.state,
        runtime_data=entry.runtime_data,
        data=entry.data,
        title="Private account title",
        subentries={
            "legacy": Mock(
                subentry_type="conversation",
                title="Private agent title",
                data={
                    "model": "test-model",
                    "prompt": "Private instructions",
                    CONF_LLM_HASS_API: "assist",
                    "web_search": True,
                },
            ),
            "decisions": Mock(
                subentry_type="ai_task_data",
                data={"model": "test-model", "enable_decisions": True},
            ),
        },
    )
    result = await async_get_config_entry_diagnostics(hass, diagnostics_entry)
    assert result["models"] == ("test-model",)
    assert result["subentries"] == [
        {
            "subentry_type": "conversation",
            "data": {"model": "test-model", "web_search": True},
            "llm_api_count": 1,
        },
        {
            "subentry_type": "ai_task_data",
            "data": {"model": "test-model", "enable_decisions": True},
            "llm_api_count": 0,
        },
    ]
    serialized = json.dumps(result)
    assert "synthetic" not in serialized and "Private" not in serialized


async def test_signed_media_action(installed):
    """Publish a real local image as an admin and retrieve it with the signed path."""
    hass, client, _, port, media_dir, entry_id = installed
    payload = base64.b64decode(
        "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+jRZkAAAAASUVORK5CYII="
    )
    (media_dir / "fixture.png").write_bytes(payload)
    data = {
        "media": {
            "media_content_id": "media-source://media_source/local/fixture.png",
            "media_content_type": "image/png",
        }
    }
    admin = await hass.auth.async_create_user("Admin", group_ids=[GROUP_ID_ADMIN])
    resident = await hass.auth.async_create_user("Resident", group_ids=[GROUP_ID_USER])
    with pytest.raises(Unauthorized):
        await hass.services.async_call(
            "spacexsi",
            "publish_media",
            data,
            blocking=True,
            return_response=True,
            context=Context(user_id=resident.id),
        )
    result = await hass.services.async_call(
        "spacexsi",
        "publish_media",
        data,
        blocking=True,
        return_response=True,
        context=Context(user_id=admin.id),
    )
    assert result["content_type"] == "image/png"
    await hass.async_start()
    async with ClientSession(base_url=f"http://127.0.0.1:{port}") as session:
        async with session.get(result["path"].split("?", 1)[0]) as response:
            assert response.status == 401
        async with session.get(result["path"]) as response:
            assert response.status == 200
            assert await response.read() == payload

    from custom_components.spacexsi import media
    from custom_components.spacexsi._client import GeneratedVideo

    video_bytes = b"\x00\x00\x00\x18ftypisomfixture"

    async def serve_video(request):
        return web.Response(body=video_bytes, content_type="video/mp4")

    cdn = web.Application()
    cdn.router.add_get("/fixture.mp4", serve_video)
    provider_url = "https://vidgen.x.ai/fixture.mp4"
    client.async_generate_video = AsyncMock(
        return_value=GeneratedVideo(provider_url, "video-model", 5, True)
    )
    async with TestServer(cdn) as server, ClientSession() as session:

        def fetch_from_fixture(url, **kwargs):
            assert url == provider_url
            assert kwargs["allow_redirects"] is False
            return session.get(server.make_url("/fixture.mp4"), **kwargs)

        with patch.object(media, "async_get_clientsession") as get_session:
            get_session.return_value.get.side_effect = fetch_from_fixture
            published = await hass.services.async_call(
                "spacexsi",
                "generate_video",
                {
                    "config_entry": entry_id,
                    "prompt": "Animate the fixture",
                    "image": data["media"],
                    "model": "video-model",
                },
                blocking=True,
                return_response=True,
                context=Context(user_id=admin.id),
            )
        assert published["model"] == "video-model"
        assert published["content_type"] == "video/mp4"
        assert published["duration"] == 5
        client.async_generate_video.assert_awaited_once()
        assert client.async_generate_video.await_args.kwargs["image_url"] == (
            "data:image/png;base64," + base64.b64encode(payload).decode()
        )
        async with session.get(
            f"http://127.0.0.1:{port}" + published["path"]
        ) as response:
            assert response.status == 200
            assert await response.read() == video_bytes


@pytest.mark.skipif(
    find_spec("mcp") is None, reason="Optional Home Assistant MCP client"
)
async def test_native_mcp_read_tool(installed):
    """Discover a loopback MCP tool and execute it through a native HA data task."""
    from homeassistant.components import ai_task

    from custom_components.spacexsi._client import Completion, ToolCall, ToolResult

    hass, client, entities, _, _, _ = installed
    requests = []

    async def handle_rpc(request):
        message = await request.json()
        method = message["method"]
        requests.append(message)
        if method == "notifications/initialized":
            return web.Response(status=202)
        if method == "initialize":
            result = {
                "protocolVersion": message["params"]["protocolVersion"],
                "serverInfo": {"name": "Fixture Station", "version": "1"},
                "capabilities": {"tools": {}},
            }
        elif method == "tools/list":
            result = {
                "tools": [
                    {
                        "name": "read_status",
                        "description": "Read a fixture station status",
                        "annotations": {"readOnlyHint": True},
                        "inputSchema": {
                            "type": "object",
                            "properties": {"station": {"type": "string"}},
                            "required": ["station"],
                        },
                    }
                ]
            }
        elif method == "tools/call":
            result = {"content": [{"type": "text", "text": "fixture station online"}]}
        else:
            return web.json_response(
                {
                    "jsonrpc": "2.0",
                    "id": message["id"],
                    "error": {"code": -32601, "message": "Unsupported method"},
                }
            )
        return web.json_response(
            {"jsonrpc": "2.0", "id": message["id"], "result": result}
        )

    app = web.Application()
    app.router.add_post("/mcp", handle_rpc)
    async with TestServer(app) as server:
        entry = ConfigEntry(
            domain="mcp",
            title="Fixture station",
            unique_id="mcp-fixture",
            data={"url": str(server.make_url("/mcp")), "slug": "fixture"},
            options={},
            discovery_keys=MappingProxyType({}),
            subentries_data=[],
            source="user",
            version=1,
            minor_version=1,
            pref_disable_new_entities=False,
            pref_disable_polling=False,
        )
        await hass.config_entries.async_add(entry)
        try:
            await hass.async_block_till_done()
            assert entry.state is ConfigEntryState.LOADED
            api = next(
                api for api in llm.async_get_apis(hass) if api.id == "mcp-fixture"
            )
            name = "fixture-station__read_status"
            client.async_create_response = AsyncMock(
                side_effect=[
                    Completion(
                        "", (ToolCall("read-fixture", name, {"station": "one"}),)
                    ),
                    Completion("The station is online.", ()),
                ]
            )
            result = await ai_task.async_generate_data(
                hass,
                entity_id=entities["ai_task"],
                task_name="Read fixture",
                instructions="Read station one.",
                llm_api=api,
            )
            assert result.data == "The station is online."
            first, second = client.async_create_response.await_args_list
            (tool,) = first.kwargs["tools"]
            assert (tool.name, tool.parameters["required"]) == (name, ["station"])
            output = next(
                item
                for item in second.kwargs["input_data"]
                if isinstance(item, ToolResult)
            )
            assert output.call_id == "read-fixture"
            assert json.loads(output.output)["data"]["content"] == [
                {"type": "text", "text": "fixture station online"}
            ]
            calls = [msg["params"] for msg in requests if msg["method"] == "tools/call"]
            assert len(calls) == 1
            assert calls[0]["name"] == "read_status"
            assert calls[0]["arguments"] == {"station": "one"}
        finally:
            await hass.config_entries.async_unload(entry.entry_id)
