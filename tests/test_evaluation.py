"""Verify the Home Assistant Decisions adapter and its probability checks."""

import json
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock

import pytest
from homeassistant.components import ai_task
from homeassistant.components.ai_task.const import DATA_COMPONENT, DATA_PREFERENCES
from homeassistant.components.conversation import Attachment
from homeassistant.config_entries import ConfigSubentry
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError

from custom_components.spacexsi._client import AuthenticationError, Completion, Message
from custom_components.spacexsi.ai_task import SpaceXSIAITaskEntity, _parse_evaluation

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


@pytest.fixture
def entity() -> SpaceXSIAITaskEntity:
    """Use the configured model with a synthetic session and provider."""
    entry = MagicMock()
    entry.runtime_data.models = ("grok-test",)
    entry.runtime_data.oauth_session.async_ensure_token_valid = AsyncMock()
    entry.runtime_data.oauth_session.token = {"access_token": "test-access"}
    entry.runtime_data.client.async_create_response = AsyncMock(
        return_value=Completion(VALID_RESPONSE, ())
    )
    subentry = ConfigSubentry(
        data={"model": "grok-test"},
        subentry_type="ai_task_data",
        title="Decisions test",
        unique_id=None,
    )
    task_entity = SpaceXSIAITaskEntity(entry, subentry)
    task_entity.entity_id = "ai_task.decisions_test"
    return task_entity


async def test_evaluate_through_home_assistant(
    entity: SpaceXSIAITaskEntity, tmp_path: Path
) -> None:
    """Dispatch through Home Assistant and return the three native answer types."""
    hass = HomeAssistant(str(tmp_path))
    entity.hass = hass
    hass.data[DATA_COMPONENT] = MagicMock()
    hass.data[DATA_COMPONENT].get_entity.return_value = entity
    hass.data[DATA_PREFERENCES] = MagicMock(evaluate_entity_id=None)
    entity.async_write_ha_state = MagicMock()
    try:
        result = await ai_task.async_evaluate(
            hass,
            task_name="Assess room activity",
            entity_id=entity.entity_id,
            state={"motion": "on"},
            questions=QUESTIONS,
        )
    finally:
        await hass.async_stop(force=True)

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
    request = entity.entry.runtime_data.client.async_create_response.await_args
    assert request.args == ("test-access",)
    assert request.kwargs["model"] == "grok-test"
    assert request.kwargs["tools"] == []
    instructions, evidence = request.kwargs["input_data"]
    assert instructions.role == "developer"
    assert evidence.role == "user"
    assert json.loads(evidence.content) == {
        "state": {"motion": "on"},
        "questions": QUESTIONS,
    }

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


async def test_evaluate_passes_attachment_evidence(
    entity: SpaceXSIAITaskEntity, tmp_path: Path
) -> None:
    """Read the attachment through the shared bounded loader."""
    hass = HomeAssistant(str(tmp_path))
    entity.hass = hass
    image = tmp_path / "snapshot.png"
    image.write_bytes(b"test snapshot")
    try:
        await entity._async_evaluate(
            ai_task.EvaluationTask(
                name="Assess an attachment",
                questions=QUESTIONS,
                attachments=[Attachment("media-source://fixture", "image/png", image)],
            )
        )
    finally:
        await hass.async_stop(force=True)
    evidence: Message = (
        entity.entry.runtime_data.client.async_create_response.await_args.kwargs[
            "input_data"
        ][1]
    )
    (attachment,) = evidence.attachments
    assert attachment.data == b"test snapshot"
    assert attachment.media_type == "image/png"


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


def test_insufficient_evidence_returns_no_partial_result() -> None:
    """Report an inconclusive answer as a failure instead of assigning a score."""
    with pytest.raises(HomeAssistantError) as error:
        _parse_evaluation(QUESTIONS, VALID_RESPONSE.replace("0.9", "null"))
    assert error.value.translation_key == "evaluation_inconclusive"
