"""Verify the Home Assistant Decisions adapter and its probability checks."""

import base64
import json
from collections.abc import AsyncIterator
from contextlib import nullcontext
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest
from aiohttp import ClientSession
from homeassistant.components import ai_task, conversation, media_source
from homeassistant.components.ai_task.const import DATA_COMPONENT, DATA_PREFERENCES
from homeassistant.components.ai_task.services import async_setup_services
from homeassistant.components.media_source.const import DATA_MEDIA_SOURCE_PLATFORMS
from homeassistant.config_entries import ConfigEntryState, ConfigSubentry
from homeassistant.const import CONF_LLM_HASS_API, CONF_MODEL
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import llm
from httpx2 import AsyncClient, MockTransport, Request, Response

from custom_components.spacexsi._client import (
    AuthenticationError,
    Completion,
    GeneratedImage,
    SpaceXAISubscriptionClient,
)
from custom_components.spacexsi.ai_task import SpaceXSIAITaskEntity, _parse_evaluation
from custom_components.spacexsi.config_flow import SpaceXSIEntitySubentryFlow
from custom_components.spacexsi.const import CONF_ENABLE_DECISIONS
from custom_components.spacexsi.models import ResponseStats

QUESTIONS: dict[str, ai_task.EvaluationQuestion] = {
    "occupied": {"type": "noul", "instructions": "Is the room occupied?"},
    "activity": {
        "type": "choice",
        "instructions": "Describe the activity.",
        "criteria": {"quiet": "Quiet activity", "busy": "Busy activity"},
    },
    "noise": {
        "type": "score",
        "instructions": "Estimate the noise level.",
        "criteria": ["Quiet", "Moderate", "Loud"],
    },
}
VALID_RESPONSE = (
    '{"occupied":0.9,"activity":{"quiet":0.75,"busy":0.25},"noise":[0.2,0.5,0.3]}'
)


def _ai_task_entity(*, enable_decisions: bool | None = None) -> SpaceXSIAITaskEntity:
    """Use the configured model with a synthetic session and provider."""
    entry = MagicMock()
    entry.runtime_data.models = ("grok-test",)
    entry.runtime_data.stats = ResponseStats()
    entry.runtime_data.oauth_session.async_ensure_token_valid = AsyncMock()
    entry.runtime_data.oauth_session.token = {"access_token": "test-access"}
    entry.runtime_data.client.async_create_response = AsyncMock(
        return_value=Completion(VALID_RESPONSE, (), total_tokens=17)
    )
    data = {CONF_MODEL: "grok-test"}
    if enable_decisions is not None:
        data[CONF_ENABLE_DECISIONS] = enable_decisions
    subentry = ConfigSubentry(
        data=data,
        subentry_type="ai_task_data",
        title="Decisions test",
        unique_id=None,
    )
    task_entity = SpaceXSIAITaskEntity(entry, subentry)
    task_entity.entity_id = "ai_task.decisions_test"
    return task_entity


@pytest.fixture
def entity() -> SpaceXSIAITaskEntity:
    """Opt in to Decisions for evaluation tests."""
    return _ai_task_entity(enable_decisions=True)


@pytest.mark.parametrize("setting", [None, False, True])
def test_decisions_feature_requires_opt_in(setting: bool | None) -> None:
    """Expose Decisions only when the subentry enables it explicitly."""
    features = _ai_task_entity(enable_decisions=setting).supported_features
    assert bool(features & ai_task.AITaskEntityFeature.EVALUATE) is (setting is True)
    assert features & ai_task.AITaskEntityFeature.GENERATE_DATA
    assert features & ai_task.AITaskEntityFeature.GENERATE_IMAGE


def _subentry_flow(
    subentry_type: str, source: str, data: dict[str, object]
) -> SpaceXSIEntitySubentryFlow:
    """Create a flow with a loaded entry and one saved subentry."""
    flow = SpaceXSIEntitySubentryFlow()
    flow.hass = MagicMock()
    flow.handler = ("test-entry", subentry_type)
    flow.flow_id = "test-flow"
    flow.context = {"source": source, "subentry_id": "test-subentry"}
    flow.hass.config_entries.async_get_known_entry.return_value = SimpleNamespace(
        state=ConfigEntryState.LOADED,
        runtime_data=SimpleNamespace(
            models=("grok-test",), image_models=("grok-imagine-image-test",)
        ),
        subentries={"test-subentry": SimpleNamespace(data=data)},
    )
    return flow


async def test_decisions_setting_on_creation_and_reconfigure() -> None:
    """Require explicit opt-in both when adding and editing a task."""
    data = {CONF_MODEL: "grok-test"}
    addition = _subentry_flow("ai_task_data", "user", data)
    result = await addition.async_step_user()
    schema = result["data_schema"]
    assert schema(data)[CONF_ENABLE_DECISIONS] is False
    assert (
        schema(data | {"image_model": "custom-model"})["image_model"] == "custom-model"
    )
    enabled = schema(data | {CONF_ENABLE_DECISIONS: True})
    created = await addition.async_step_init(enabled)
    assert created["data"][CONF_ENABLE_DECISIONS] is True

    reconfigure = _subentry_flow("ai_task_data", "reconfigure", data)
    result = await reconfigure.async_step_reconfigure()
    schema = result["data_schema"]
    assert schema(data)[CONF_ENABLE_DECISIONS] is False
    assert schema(data | {CONF_ENABLE_DECISIONS: True})[CONF_ENABLE_DECISIONS] is True


@pytest.mark.parametrize(
    ("saved_ids", "available_ids"),
    [(["missing", "assist"], ["assist"]), (["missing"], []), ("assist", ["assist"])],
)
async def test_reconfigure_filters_unregistered_llm_tools(
    saved_ids: list[str] | str,
    available_ids: list[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Suggest only tool IDs accepted by Home Assistant's current selector."""
    data = {CONF_MODEL: "grok-test", CONF_LLM_HASS_API: saved_ids}
    flow = _subentry_flow("conversation", "reconfigure", data)
    monkeypatch.setattr(
        llm,
        "async_get_apis",
        lambda _hass: [SimpleNamespace(id="assist", name="Assist")],
    )
    result = await flow.async_step_reconfigure()
    schema = result["data_schema"]
    tools = next(key for key in schema.schema if key == CONF_LLM_HASS_API)
    assert tools.description["suggested_value"] == available_ids
    assert (
        schema(data | {CONF_LLM_HASS_API: available_ids})[CONF_LLM_HASS_API]
        == available_ids
    )
    assert data[CONF_LLM_HASS_API] == saved_ids


@pytest.fixture
async def hass(
    entity: SpaceXSIAITaskEntity, tmp_path: Path
) -> AsyncIterator[HomeAssistant]:
    """Register the native AI Task actions for one isolated entity."""
    hass = HomeAssistant(str(tmp_path))
    entity.hass = hass
    hass.data[DATA_COMPONENT] = MagicMock()
    hass.data[DATA_COMPONENT].get_entity.return_value = entity
    hass.data[DATA_PREFERENCES] = MagicMock(evaluate_entity_id=None)
    entity.async_write_ha_state = MagicMock()
    async_setup_services(hass)
    try:
        yield hass
    finally:
        await hass.async_stop(force=True)


@pytest.mark.parametrize("use_default", [False, True])
async def test_evaluate_through_home_assistant(
    entity: SpaceXSIAITaskEntity,
    hass: HomeAssistant,
    use_default: bool,
) -> None:
    """Dispatch through Home Assistant and return the three native answer types."""
    if use_default:
        hass.data[DATA_PREFERENCES].evaluate_entity_id = entity.entity_id
    result = await ai_task.async_evaluate(
        hass,
        task_name="Assess room activity",
        entity_id=None if use_default else entity.entity_id,
        state={"motion": "on"},
        questions=QUESTIONS,
    )
    assert result.as_dict() == {
        "answers": {
            "occupied": {"noul": 0.9, "type": "noul"},
            "activity": {
                "choice": "quiet",
                "probabilities": {"quiet": 0.75, "busy": 0.25},
                "type": "choice",
            },
            "noise": {
                "score": pytest.approx(1.1),
                "probabilities": [0.2, 0.5, 0.3],
                "type": "score",
            },
        }
    }
    stats = entity.entry.runtime_data.stats
    assert (stats.completed, stats.responses, stats.reported_tokens) == (1, 1, 17)
    request = entity.entry.runtime_data.client.async_create_response.await_args
    assert request.args == ("test-access",)
    assert request.kwargs["model"] == "grok-test"
    assert request.kwargs["tools"] == []
    instructions, evidence = request.kwargs["input_data"]
    assert instructions.role == "developer"
    assert json.loads(instructions.content.rpartition("\n\n")[2]) == QUESTIONS
    assert evidence.role == "user"
    assert json.loads(evidence.content) == {"state": {"motion": "on"}}

    schema = request.kwargs["response_format"].schema
    assert schema["required"] == list(QUESTIONS)
    assert schema["additionalProperties"] is False
    properties = schema["properties"]
    probability = {"type": "number", "minimum": 0, "maximum": 1}
    assert properties["occupied"]["anyOf"] == [probability, {"type": "null"}]
    choice = properties["activity"]["anyOf"][0]
    assert choice["required"] == ["quiet", "busy"]
    assert choice["properties"] == {"quiet": probability, "busy": probability}
    assert choice["additionalProperties"] is False
    score = properties["noise"]["anyOf"][0]
    assert score["items"] == probability
    assert score["minItems"] == score["maxItems"] == 3


@pytest.mark.parametrize(
    ("mime_type", "reply", "error_key"),
    [
        pytest.param("image/png", '{"occupied":0.9}', None, id="snapshot"),
        pytest.param(
            "image/png", '{"occupied":null}', "evaluation_inconclusive", id="uncertain"
        ),
        pytest.param("video/mp4", None, "unsupported_attachment", id="unsupported"),
    ],
)
async def test_evaluate_camera_attachment_action(
    entity: SpaceXSIAITaskEntity,
    hass: HomeAssistant,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    mime_type: str,
    reply: str | None,
    error_key: str | None,
) -> None:
    """Resolve an image source through the action and send it as Grok evidence."""
    snapshot = (
        "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8"
        "/x8AAwMCAO+aSLEAAAAASUVORK5CYII="
    )
    source = MagicMock(spec=media_source.MediaSource)
    source.async_get_media_image.return_value = media_source.MediaImage(
        base64.b64decode(snapshot), mime_type
    )
    hass.config.components.add(media_source.DOMAIN)
    hass.data[DATA_MEDIA_SOURCE_PLATFORMS] = SimpleNamespace(
        async_get_platform=AsyncMock(return_value=source)
    )
    monkeypatch.setattr("tempfile.tempdir", str(tmp_path))
    questions = {"occupied": QUESTIONS["occupied"]}

    def respond(request: Request) -> Response:
        assert reply is not None, "Unsupported media reached the provider"
        assert request.url.path == "/v1/responses"
        body = json.loads(request.content)
        assert body["tools"] == []
        instructions, evidence = body["input"]
        assert instructions["role"] == "developer"
        assert json.loads(instructions["content"].rpartition("\n\n")[2]) == questions
        assert evidence["role"] == "user"
        assert evidence["content"][1]["type"] == "input_image"
        assert (
            evidence["content"][1]["image_url"] == f"data:image/png;base64,{snapshot}"
        )
        return Response(
            200,
            json={
                "id": "camera-evaluation",
                "object": "response",
                "created_at": 0,
                "status": "completed",
                "model": "grok-test",
                "output": [
                    {
                        "type": "message",
                        "role": "assistant",
                        "content": [{"type": "output_text", "text": reply}],
                    }
                ],
            },
        )

    outcome = pytest.raises(HomeAssistantError) if error_key else nullcontext()
    content_id = "media-source://camera/camera.synthetic"
    async with (
        ClientSession() as websession,
        AsyncClient(transport=MockTransport(respond)) as transport,
    ):
        entity.entry.runtime_data.client = SpaceXAISubscriptionClient(
            websession, transport
        )
        with outcome as error:
            result = await hass.services.async_call(
                "ai_task",
                "evaluate",
                {
                    "entity_id": entity.entity_id,
                    "task_name": "Test camera evaluation",
                    "questions": questions,
                    "attachments": [
                        {
                            "media_content_id": content_id,
                            "media_content_type": "image/jpeg",
                        }
                    ],
                },
                blocking=True,
                return_response=True,
            )

    source.async_get_media_image.assert_awaited_once()
    assert (
        source.async_get_media_image.await_args.args[0].identifier == "camera.synthetic"
    )
    if error_key:
        assert error.value.translation_key == error_key
    else:
        assert result == {"answers": {"occupied": {"type": "noul", "noul": 0.9}}}


@pytest.mark.parametrize(
    ("mime_type", "normalized"),
    [
        ("image/webp; charset=binary", "image/webp"),
        ("image/vnd.microsoft.icon", "image/x-icon"),
    ],
)
async def test_evaluation_image_types(entity, hass, tmp_path, mime_type, normalized):
    """Forward supported image types with the normalized media type."""
    path = tmp_path / "image"
    path.write_bytes(b"fixture")
    await entity._async_evaluate(
        ai_task.EvaluationTask(
            name="Check",
            questions=QUESTIONS,
            attachments=[conversation.Attachment("fixture", mime_type, path)],
        )
    )
    call = entity.entry.runtime_data.client.async_create_response.await_args
    assert call.kwargs["input_data"][-1].attachments[0].media_type == normalized


async def test_image_edit_options(entity, hass, tmp_path):
    """Keep the reference ratio by default and omit generation-only resolution."""
    entity.hass = hass
    client = entity.entry.runtime_data.client
    client.async_edit_image = AsyncMock(
        return_value=GeneratedImage(b"output", "image/png", "fixture")
    )
    path = tmp_path / "image.webp"
    path.write_bytes(b"RIFF0000WEBPdata")
    task = ai_task.GenImageTask(
        name="Edit",
        instructions="Add a tree",
        attachments=[conversation.Attachment("fixture", "image/webp", path)],
    )
    await entity._async_generate_image(task, conversation.ChatLog(hass, "test"))
    options = client.async_edit_image.await_args.kwargs
    assert options["images"][0].media_type == "image/webp"
    assert options["aspect_ratio"] is None
    assert "resolution" not in options


async def test_evaluate_starts_reauthentication(entity: SpaceXSIAITaskEntity) -> None:
    """Route provider authentication failure through the integration reauth flow."""
    entity.hass = MagicMock()
    entity.entry.runtime_data.client.async_create_response.side_effect = (
        AuthenticationError
    )
    with pytest.raises(HomeAssistantError) as error:
        await entity._async_evaluate(
            ai_task.EvaluationTask(name="Check", questions=QUESTIONS, state="Evidence")
        )
    assert error.value.translation_key == "invalid_auth"
    entity.entry.async_start_reauth.assert_called_once_with(entity.hass)


@pytest.mark.parametrize(
    "text",
    [
        "Here is the result",
        "[]",
        "{}",
        VALID_RESPONSE.replace('"occupied"', '"surprise"'),
        VALID_RESPONSE.replace("0.9", "1.1"),
        VALID_RESPONSE.replace("0.9", "NaN"),
        VALID_RESPONSE.replace("0.9", "true"),
        VALID_RESPONSE.replace("0.9", '"0.9"'),
        VALID_RESPONSE.replace("0.9", '0.9,"occupied":0.8'),
        VALID_RESPONSE.replace('"busy"', '"wrong"'),
        VALID_RESPONSE.replace("0.75", "0.5"),
        VALID_RESPONSE.replace("[0.2,0.5,0.3]", "[0.2,0.8]"),
        VALID_RESPONSE.replace("[0.2,0.5,0.3]", "[0.2,0.5,0.5]"),
    ],
)
def test_reject_invalid_probabilities(text: str) -> None:
    """Reject malformed replies and incomplete probability distributions."""
    with pytest.raises(HomeAssistantError) as error:
        _parse_evaluation(QUESTIONS, text)
    assert error.value.translation_key == "invalid_structured_response"


@pytest.mark.parametrize(
    "text",
    [
        VALID_RESPONSE.replace("0.9", "null"),
        VALID_RESPONSE.replace('"quiet":0.75,"busy":0.25', '"quiet":0.5,"busy":0.5'),
    ],
)
def test_inconclusive_evaluation_returns_no_partial_result(text: str) -> None:
    """Report insufficient evidence and exact ties as inconclusive."""
    with pytest.raises(HomeAssistantError) as error:
        _parse_evaluation(QUESTIONS, text)
    assert error.value.translation_key == "evaluation_inconclusive"


def test_inconclusive_evaluation_checks_remaining_answers() -> None:
    """Reject malformed probabilities even if another answer is inconclusive."""
    with pytest.raises(HomeAssistantError) as error:
        _parse_evaluation(
            QUESTIONS, VALID_RESPONSE.replace("0.9", "null").replace("0.75", "1.1")
        )
    assert error.value.translation_key == "invalid_structured_response"


def test_normalizes_small_rounding_drift() -> None:
    """Keep map and list distributions on the same probability scale."""
    result = _parse_evaluation(
        QUESTIONS,
        '{"occupied":0.9,"activity":{"quiet":0.53,"busy":0.46},"noise":[0.34,0.34,0.33]}',
    )
    choice = result.answers["activity"]
    assert isinstance(choice, ai_task.ChoiceAnswer)
    assert choice.choice == "quiet"
    assert choice.probabilities == pytest.approx(
        {"quiet": 0.53 / 0.99, "busy": 0.46 / 0.99}
    )
    noise = result.answers["noise"]
    assert isinstance(noise, ai_task.ScoreAnswer)
    assert noise.probabilities == pytest.approx([0.34 / 1.01, 0.34 / 1.01, 0.33 / 1.01])
    assert noise.score == pytest.approx((0.34 + 2 * 0.33) / 1.01)
