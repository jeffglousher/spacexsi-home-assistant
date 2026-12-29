"""Conversation support for SpaceXSI."""

from collections.abc import AsyncGenerator, Callable, Iterable, Iterator, Sequence
from contextlib import aclosing, contextmanager
from dataclasses import dataclass, field
from hashlib import sha256
from pathlib import Path
from typing import Any, Literal, override
from uuid import uuid4

from homeassistant.components import conversation
from homeassistant.config_entries import ConfigSubentry
from homeassistant.const import CONF_LLM_HASS_API, CONF_MODEL, CONF_PROMPT, MATCH_ALL
from homeassistant.core import HomeAssistant, callback
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import chat_session, intent, llm
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.helpers.json import json_bytes, json_dumps
from homeassistant.util.hass_dict import HassKey
from probatio import to_openapi

from . import agent_audio
from ._client import (
    Attachment,
    BuiltinTool,
    Completion,
    InputItem,
    InvalidResponseError,
    Message,
    ResponseFormat,
    ResponseItem,
    ResponseTool,
    SpaceXAISubscriptionError,
    StreamingUnavailableError,
    Tool,
    ToolCall,
    ToolResult,
)
from .const import (
    CONF_AGENT_VOICE,
    CONF_CODE_INTERPRETER,
    CONF_WEB_SEARCH,
    CONF_X_SEARCH,
    DOMAIN,
    LOGGER,
    MAX_ATTACHMENT_SIZE,
    MAX_TOOL_ITERATIONS,
)
from .entity import async_access_token, configured_model, translate_provider_error
from .models import ResponseStats, SpaceXSIConfigEntry

PARALLEL_UPDATES = 0
_MAX_RESPONSE_HISTORY_BYTES = 8 * 1024 * 1024
_MAX_REPLAY_BYTES = 64 * 1024 * 1024


@dataclass(slots=True)
class _ReplayHistory:
    """Provider replay data kept outside Home Assistant's exported traces."""

    scope: tuple[str, str, str]
    responses: dict[str, tuple[tuple[ResponseItem, ...], int]] = field(
        default_factory=dict
    )
    attachments: dict[
        int, tuple[conversation.UserContent, tuple[Attachment, ...], int]
    ] = field(default_factory=dict)
    response_bytes: int = 0
    attachment_bytes: int = 0
    in_use: int = 0

    @property
    def retained_bytes(self) -> int:
        """Return the buffered provider and attachment payload size."""
        return self.response_bytes + self.attachment_bytes

    def save_response(self, items: tuple[ResponseItem, ...]) -> str | None:
        """Store response items without putting them in the traceable chat log."""
        size = sum(len(json_bytes(item.data)) for item in items)
        if not size or size > _MAX_RESPONSE_HISTORY_BYTES:
            return None
        while self.response_bytes + size > _MAX_RESPONSE_HISTORY_BYTES:
            _, evicted_size = self.responses.pop(next(iter(self.responses)))
            self.response_bytes -= evicted_size
        key = uuid4().hex
        self.responses[key] = items, size
        self.response_bytes += size
        return key

    def save_attachments(
        self, turn: conversation.UserContent, attachments: tuple[Attachment, ...]
    ) -> None:
        """Keep recent attachments within the existing total request size limit."""
        size = sum(len(item.data) for item in attachments)
        if size > MAX_ATTACHMENT_SIZE:
            return
        while self.attachment_bytes + size > MAX_ATTACHMENT_SIZE:
            _, _, evicted_size = self.attachments.pop(next(iter(self.attachments)))
            self.attachment_bytes -= evicted_size
        self.attachments[id(turn)] = turn, attachments, size
        self.attachment_bytes += size


_REPLAY_HISTORY: HassKey[dict[str, _ReplayHistory]] = HassKey(
    f"{DOMAIN}_replay_history"
)


@contextmanager
def _replay_history(
    chat_log: conversation.ChatLog, scope: tuple[str, str, str]
) -> Iterator[_ReplayHistory]:
    """Keep replay data for the chat session and protect it while a turn runs."""
    session = chat_session.current_session.get()
    if session is None or session.conversation_id != chat_log.conversation_id:
        yield _ReplayHistory(scope)
        return
    histories = chat_log.hass.data.setdefault(_REPLAY_HISTORY, {})
    conversation_id = session.conversation_id
    if (previous := histories.pop(conversation_id, None)) is None:

        def cleanup() -> None:
            histories.pop(conversation_id, None)

        session.async_on_cleanup(cleanup)
    history = (
        previous if previous and previous.scope == scope else _ReplayHistory(scope)
    )
    histories[conversation_id] = history
    history.in_use += 1
    try:
        yield history
    finally:
        history.in_use -= 1
        _limit_replay_storage(chat_log.hass)


def _limit_replay_storage(hass: HomeAssistant) -> None:
    """Evict idle chats in least recently used order to meet the budget."""
    histories = hass.data.get(_REPLAY_HISTORY, {})
    total = sum(history.retained_bytes for history in histories.values())
    for conversation_id, history in histories.items():
        if total <= _MAX_REPLAY_BYTES:
            break
        if not history.in_use and history.retained_bytes:
            total -= history.retained_bytes
            histories[conversation_id] = _ReplayHistory(history.scope)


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
    history: _ReplayHistory,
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
            and isinstance(content.native, str)
            and (response := history.responses.get(content.native)) is not None
        ):
            messages.extend(response[0])
            continue
        if (attached_turn := history.attachments.get(id(content))) is not None:
            messages.append(Message("user", content.content or "", attached_turn[1]))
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
    hass: HomeAssistant,
    chat_content: Sequence[conversation.Content],
    history: _ReplayHistory,
) -> None:
    """Load attachments for the current user turn once."""
    latest_user = next(
        (
            item
            for item in reversed(chat_content)
            if isinstance(item, conversation.UserContent)
        ),
        None,
    )
    if (
        latest_user is None
        or id(latest_user) in history.attachments
        or not (attachments := latest_user.attachments)
    ):
        return

    prepared = await hass.async_add_executor_job(
        _prepare_attachments,
        [(item.path, item.mime_type) for item in attachments],
    )
    history.save_attachments(latest_user, prepared)


def _prepare_attachments(files: list[tuple[Path, str]]) -> tuple[Attachment, ...]:
    """Read and validate attachments."""
    attachments: list[Attachment] = []
    total_size = 0
    for path, media_type in files:
        media_type = media_type.partition(";")[0].strip().lower()
        if media_type == "image/jpg":
            media_type = "image/jpeg"
        if media_type in ("image/vnd.microsoft.icon", "image/ico"):
            media_type = "image/x-icon"
        if media_type not in (
            "image/jpeg",
            "image/png",
            "image/webp",
            "image/x-icon",
            "application/pdf",
        ):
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
    history: _ReplayHistory,
) -> AsyncGenerator[conversation.AssistantContentDeltaDict]:
    """Transform a client response to Home Assistant content."""
    tool_calls = [_tool_input(item) for item in response.tool_calls]
    yield {
        "role": "assistant",
        "content": response.text or None,
        "tool_calls": tool_calls or None,
        "native": history.save_response(response.output),
    }


async def _add_streamed_response(
    chat_log: conversation.ChatLog,
    agent_id: str,
    history: _ReplayHistory,
    stream: AsyncGenerator[str | Completion],
    stats: ResponseStats,
    mark_text: Callable[[], None] | None = None,
) -> Completion:
    """Relay text deltas and publish tools only after a complete response."""
    completion: Completion | None = None

    async def deltas() -> AsyncGenerator[conversation.AssistantContentDeltaDict]:
        nonlocal completion
        text_chunks: list[str] = []
        async for part in stream:
            if isinstance(part, str):
                if part and mark_text:
                    mark_text()
                if not text_chunks:
                    yield {"role": "assistant"}
                text_chunks.append(part)
                yield {"content": part}
                continue

            completion = part
            # Usage is incurred even if Home Assistant later rejects a tool call.
            stats.record(part)
            if part.text and mark_text:
                mark_text()
            if not text_chunks:
                async for delta in _transform_response(part, history):
                    yield delta
                return
            prefix = "".join(text_chunks)
            if not part.text.startswith(prefix):
                raise InvalidResponseError
            if remainder := part.text[len(prefix) :]:
                yield {"content": remainder}
            yield {
                "tool_calls": [_tool_input(call) for call in part.tool_calls] or None,
                "native": history.save_response(part.output),
            }
            return

        raise InvalidResponseError

    async with (
        aclosing(stream),
        aclosing(
            chat_log.async_add_delta_content_stream(agent_id, deltas())
        ) as updates,
    ):
        async for _content in updates:
            pass
    if completion is None:
        raise InvalidResponseError
    return completion


async def _async_handle_chat_log(
    entry: SpaceXSIConfigEntry,
    subentry: ConfigSubentry,
    chat_log: conversation.ChatLog,
    agent_id: str,
    *,
    mark_text: Callable[[], None],
    response_format: ResponseFormat | None = None,
    builtin_tools: Sequence[BuiltinTool] = (),
    stream_reply: bool = False,
) -> Completion:
    """Run a Responses turn and execute tools through Home Assistant."""
    hass = chat_log.hass
    model = configured_model(entry, subentry)
    scope = (entry.entry_id, agent_id, model)
    cache_key = sha256(
        json_dumps((*scope, chat_log.conversation_id)).encode()
    ).hexdigest()
    stats = entry.runtime_data.stats
    with _replay_history(chat_log, scope) as history:
        await _async_prepare_attached_turn(hass, chat_log.content, history)
        _limit_replay_storage(hass)
        tools: list[ResponseTool] = []
        if chat_log.llm_api:
            tools = [
                _format_tool(tool, chat_log.llm_api.custom_serializer)
                for tool in chat_log.llm_api.tools
            ]
        tools.extend(builtin_tools)

        client = entry.runtime_data.client
        for _iteration in range(MAX_TOOL_ITERATIONS):
            try:
                access_token = await async_access_token(hass, entry)
                input_data = _convert_content(chat_log.content, history)
                response = None
                if stream_reply:
                    try:
                        response = await _add_streamed_response(
                            chat_log,
                            agent_id,
                            history,
                            client.async_stream_response(
                                access_token,
                                model=model,
                                input_data=input_data,
                                tools=tools,
                                prompt_cache_key=cache_key,
                            ),
                            stats,
                            mark_text,
                        )
                    except StreamingUnavailableError:
                        stats.stream_fallbacks += 1
                        stream_reply = False
                if response is None:
                    response = await client.async_create_response(
                        access_token,
                        model=model,
                        input_data=input_data,
                        tools=tools,
                        response_format=response_format,
                        prompt_cache_key=cache_key,
                    )
                    stats.record(response)
                    if response.text:
                        mark_text()
                    async for _content in chat_log.async_add_delta_content_stream(
                        agent_id, _transform_response(response, history)
                    ):
                        pass
            except SpaceXAISubscriptionError as err:
                raise translate_provider_error(hass, entry, err) from err

            _limit_replay_storage(hass)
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

    @callback
    def clear_replay_history() -> None:
        histories = hass.data.get(_REPLAY_HISTORY, {})
        for conversation_id, history in list(histories.items()):
            if history.scope[0] == config_entry.entry_id:
                del histories[conversation_id]

    config_entry.async_on_unload(clear_replay_history)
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
    _attr_supports_streaming = True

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
        self._voice = (
            subentry.data.get(CONF_AGENT_VOICE) if agent_audio.AUDIO_FEATURES else None
        )
        if self._voice:
            self._attr_supported_features |= agent_audio.AUDIO_FEATURES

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
            if (
                self._voice
                and (audio := getattr(user_input, "audio", None)) is not None
            ):
                audio.async_end_input()
            return err.as_conversation_result()

        if self._voice and (audio := getattr(user_input, "audio", None)) is not None:
            transcript = await agent_audio.async_transcribe_turn(
                self.hass, self.entry, audio, user_input.language
            )
            if not transcript:
                return conversation.ConversationResult(
                    response=intent.IntentResponse(language=user_input.language),
                    conversation_id=chat_log.conversation_id,
                )
            chat_log.async_add_user_content(
                conversation.UserContent(content=transcript)
            )

        builtin_tools = [
            tool
            for option, tool in (
                (CONF_WEB_SEARCH, BuiltinTool("web_search")),
                (CONF_X_SEARCH, BuiltinTool("x_search")),
                (CONF_CODE_INTERPRETER, BuiltinTool("code_interpreter")),
            )
            if self.subentry.data.get(option)
        ]
        with self.entry.runtime_data.stats.turn() as mark_text:
            reply = await _async_handle_chat_log(
                self.entry,
                self.subentry,
                chat_log,
                self.entity_id,
                mark_text=mark_text,
                builtin_tools=builtin_tools,
                stream_reply=chat_log.delta_listener is not None,
            )
        if (
            self._voice
            and (output := getattr(user_input, "audio_output", None)) is not None
        ):
            try:
                await agent_audio.async_speak_turn(
                    self.hass,
                    self.entry,
                    output,
                    self._voice,
                    reply.text,
                    user_input.language,
                )
            except HomeAssistantError as err:
                # Tool actions can already have completed. Return the transcript
                # so Assist can speak it with its fallback engine if available.
                LOGGER.warning("Direct speech unavailable (%s)", err.translation_key)
        return conversation.async_get_result_from_chat_log(user_input, chat_log)
