"""Conversation support for SpaceXSI."""

from collections.abc import AsyncGenerator, Callable, Iterable, Sequence
from dataclasses import dataclass
from hashlib import sha256
from pathlib import Path
from typing import Any, Literal, override

from homeassistant.components import conversation
from homeassistant.config_entries import ConfigSubentry
from homeassistant.const import CONF_LLM_HASS_API, CONF_MODEL, CONF_PROMPT, MATCH_ALL
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import llm
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.helpers.json import json_dumps
from probatio import to_openapi

from ._client import (
    Attachment,
    AuthenticationError,
    BuiltinTool,
    Completion,
    InputItem,
    InvalidResponseError,
    Message,
    PermissionDeniedError,
    ResponseFormat,
    ResponseItem,
    ResponseTool,
    SpaceXAISubscriptionError,
    Tool,
    ToolCall,
    ToolResult,
)
from .const import (
    CONF_CODE_INTERPRETER,
    CONF_WEB_SEARCH,
    CONF_X_SEARCH,
    DOMAIN,
    LOGGER,
    MAX_ATTACHMENT_SIZE,
    MAX_TOOL_ITERATIONS,
)
from .entity import async_access_token, configured_model
from .models import SpaceXSIConfigEntry

PARALLEL_UPDATES = 0


@dataclass(frozen=True, slots=True)
class _NativeResponse:
    """Provider items scoped to the agent, account entry and model that made them."""

    scope: tuple[str, str, str]
    items: tuple[ResponseItem, ...]


def _format_tool(
    tool: llm.Tool, custom_serializer: Callable[[Any], Any] | None
) -> Tool:
    """Convert a Home Assistant tool to a client tool."""
    parameters = to_openapi(tool.parameters, custom_serializer=custom_serializer)
    if parameters.get("type") == "object":
        # Grok requires an explicit object type on root union branches.
        # The parent already limits these branches to objects.
        for keyword in ("anyOf", "oneOf"):
            for branch in parameters.get(keyword, ()):
                if isinstance(branch, dict):
                    branch.setdefault("type", "object")
    return Tool(tool.name, tool.description, parameters)


def _convert_content(
    chat_content: Iterable[conversation.Content],
    attached_turn: tuple[conversation.UserContent, tuple[Attachment, ...]]
    | None = None,
    scope: tuple[str, str, str] | None = None,
) -> list[InputItem]:
    """Convert Home Assistant chat content to client input."""
    messages: list[InputItem] = []
    for content in chat_content:
        if isinstance(content, conversation.ToolResultContent):
            messages.append(
                ToolResult(
                    content.tool_call_id,
                    json_dumps(
                        {"data": content.result.data, "error": content.result.error}
                    ),
                )
            )
            continue
        if (
            isinstance(content, conversation.AssistantContent)
            and isinstance(content.native, _NativeResponse)
            and content.native.scope == scope
        ):
            messages.extend(content.native.items)
            continue
        if attached_turn is not None and content is attached_turn[0]:
            messages.append(Message("user", content.content, attached_turn[1]))
        elif content.content:
            role: Literal["user", "assistant", "system", "developer"] = content.role
            if role == "system":
                role = "developer"
            messages.append(Message(role, content.content or ""))
        if isinstance(content, conversation.AssistantContent):
            messages.extend(
                ToolCall(
                    tool_call.id,
                    tool_call.tool_name,
                    tool_call.tool_args,
                )
                for tool_call in content.tool_calls or ()
            )
    return messages


async def _async_prepare_attached_turn(
    hass: HomeAssistant, chat_content: Sequence[conversation.Content]
) -> tuple[conversation.UserContent, tuple[Attachment, ...]] | None:
    """Load attachments for the current user turn once."""
    latest_user = next(
        (
            item
            for item in reversed(chat_content)
            if isinstance(item, conversation.UserContent)
        ),
        None,
    )
    if latest_user is None or not (attachments := latest_user.attachments):
        return None

    prepared = await hass.async_add_executor_job(
        _prepare_attachments,
        [(item.path, item.mime_type) for item in attachments],
    )
    return latest_user, prepared


def _prepare_attachments(files: list[tuple[Path, str]]) -> tuple[Attachment, ...]:
    """Read and validate attachments."""
    attachments: list[Attachment] = []
    total_size = 0
    for path, media_type in files:
        if media_type == "image/jpg":
            media_type = "image/jpeg"
        if media_type not in ("image/jpeg", "image/png", "application/pdf"):
            raise HomeAssistantError(
                translation_domain=DOMAIN,
                translation_key="unsupported_attachment",
                translation_placeholders={"filename": path.name},
            )
        try:
            size = path.stat().st_size
            if size == 0:
                raise HomeAssistantError(
                    translation_domain=DOMAIN,
                    translation_key="attachment_empty",
                    translation_placeholders={"filename": path.name},
                )
            if total_size + size > MAX_ATTACHMENT_SIZE:
                raise HomeAssistantError(
                    translation_domain=DOMAIN,
                    translation_key="attachment_too_large",
                    translation_placeholders={"filename": path.name},
                )
            with path.open("rb") as file:
                data = file.read(MAX_ATTACHMENT_SIZE - total_size + 1)
        except OSError as err:
            raise HomeAssistantError(
                translation_domain=DOMAIN,
                translation_key="attachment_unavailable",
                translation_placeholders={"filename": path.name},
            ) from err
        if not data:
            raise HomeAssistantError(
                translation_domain=DOMAIN,
                translation_key="attachment_empty",
                translation_placeholders={"filename": path.name},
            )
        total_size += len(data)
        if total_size > MAX_ATTACHMENT_SIZE:
            raise HomeAssistantError(
                translation_domain=DOMAIN,
                translation_key="attachment_too_large",
                translation_placeholders={"filename": path.name},
            )
        attachments.append(Attachment(path.name, media_type, data))
    return tuple(attachments)


def _tool_input(tool_call: ToolCall) -> llm.ToolInput:
    """Convert a client tool call to Home Assistant input."""
    return llm.ToolInput(
        id=tool_call.id,
        tool_name=tool_call.name,
        tool_args=dict(tool_call.arguments),
    )


async def _transform_response(
    response: Completion,
    scope: tuple[str, str, str],
) -> AsyncGenerator[conversation.AssistantContentDeltaDict]:
    """Transform a client response to Home Assistant content."""
    tool_calls = [_tool_input(item) for item in response.tool_calls]
    yield {
        "role": "assistant",
        "content": response.text or None,
        "tool_calls": tool_calls or None,
        "native": _NativeResponse(scope, response.output) if response.output else None,
    }


async def _async_handle_chat_log(
    entry: SpaceXSIConfigEntry,
    subentry: ConfigSubentry,
    chat_log: conversation.ChatLog,
    agent_id: str,
    *,
    response_format: ResponseFormat | None = None,
    builtin_tools: Sequence[BuiltinTool] = (),
) -> Completion:
    """Run a Responses turn and execute tools through Home Assistant."""
    hass = chat_log.hass
    model = configured_model(entry, subentry)
    scope = (entry.entry_id, agent_id, model)
    cache_key = sha256(
        json_dumps((*scope, chat_log.conversation_id)).encode()
    ).hexdigest()
    attached_turn = await _async_prepare_attached_turn(hass, chat_log.content)
    tools: list[ResponseTool] = []
    if chat_log.llm_api:
        tools = [
            _format_tool(tool, chat_log.llm_api.custom_serializer)
            for tool in chat_log.llm_api.tools
        ]
    tools.extend(builtin_tools)

    for _iteration in range(MAX_TOOL_ITERATIONS):
        try:
            response = await entry.runtime_data.client.async_create_response(
                await async_access_token(hass, entry),
                model=model,
                input_data=_convert_content(chat_log.content, attached_turn, scope),
                tools=tools,
                response_format=response_format,
                prompt_cache_key=cache_key,
            )
        except AuthenticationError as err:
            entry.async_start_reauth(hass)
            raise HomeAssistantError(
                translation_domain=DOMAIN,
                translation_key="invalid_auth",
            ) from err
        except InvalidResponseError as err:
            raise HomeAssistantError(
                translation_domain=DOMAIN,
                translation_key="invalid_response",
            ) from err
        except PermissionDeniedError as err:
            raise HomeAssistantError(
                translation_domain=DOMAIN,
                translation_key="not_entitled",
            ) from err
        except SpaceXAISubscriptionError as err:
            LOGGER.error("Error communicating with SpaceXSI: %s", type(err).__name__)
            raise HomeAssistantError(
                translation_domain=DOMAIN,
                translation_key="api_error",
            ) from err

        async for _content in chat_log.async_add_delta_content_stream(
            agent_id, _transform_response(response, scope)
        ):
            pass
        if not chat_log.unresponded_tool_results:
            return response

    raise HomeAssistantError(
        translation_domain=DOMAIN,
        translation_key="tool_iteration_limit",
    )


async def async_setup_entry(
    hass: HomeAssistant,
    config_entry: SpaceXSIConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Set up SpaceXSI conversation entities."""
    for subentry in config_entry.subentries.values():
        if subentry.subentry_type != "conversation":
            continue
        async_add_entities(
            [SpaceXSIConversationEntity(config_entry, subentry)],
            config_subentry_id=subentry.subentry_id,
        )


class SpaceXSIConversationEntity(
    conversation.ConversationEntity,
    conversation.AbstractConversationAgent,
):
    """SpaceXSI conversation agent."""

    _attr_has_entity_name = True
    _attr_name = None

    def __init__(self, entry: SpaceXSIConfigEntry, subentry: ConfigSubentry) -> None:
        """Initialize the conversation agent."""
        self.entry = entry
        self.subentry = subentry
        self._attr_unique_id = subentry.subentry_id
        self._attr_device_info = dr.DeviceInfo(
            identifiers={(DOMAIN, subentry.subentry_id)},
            name=subentry.title,
            manufacturer="SpaceXSI",
            model=subentry.data[CONF_MODEL],
            entry_type=dr.DeviceEntryType.SERVICE,
        )
        if subentry.data.get(CONF_LLM_HASS_API):
            self._attr_supported_features = (
                conversation.ConversationEntityFeature.CONTROL
            )

    @property
    @override
    def supported_languages(self) -> list[str] | Literal["*"]:
        """Return supported languages."""
        return MATCH_ALL

    @override
    async def _async_handle_message(
        self,
        user_input: conversation.ConversationInput,
        chat_log: conversation.ChatLog,
    ) -> conversation.ConversationResult:
        """Process a conversation message."""
        try:
            await chat_log.async_provide_llm_data(
                user_input.as_llm_context(DOMAIN),
                self.subentry.data.get(CONF_LLM_HASS_API),
                self.subentry.data.get(CONF_PROMPT),
                user_input.extra_system_prompt,
            )
        except conversation.ConverseError as err:
            return err.as_conversation_result()

        builtin_tools = [
            BuiltinTool(tool)
            for option, tool in (
                (CONF_WEB_SEARCH, "web_search"),
                (CONF_X_SEARCH, "x_search"),
                (CONF_CODE_INTERPRETER, "code_interpreter"),
            )
            if self.subentry.data.get(option)
        ]
        await _async_handle_chat_log(
            self.entry,
            self.subentry,
            chat_log,
            self.entity_id,
            builtin_tools=builtin_tools,
        )
        return conversation.async_get_result_from_chat_log(user_input, chat_log)
