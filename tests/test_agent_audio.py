"""Exercise the optional Assist agent audio contract on stable and preview Core."""

import asyncio
import io
import wave
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest
from homeassistant.components import conversation, tts
from homeassistant.config_entries import ConfigSubentry
from homeassistant.const import CONF_LLM_HASS_API
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError

from custom_components.spacexsi import agent_audio
from custom_components.spacexsi._client import Completion, InvalidResponseError
from custom_components.spacexsi.config_flow import _conversation_schema
from custom_components.spacexsi.const import CONF_AGENT_VOICE
from custom_components.spacexsi.conversation import SpaceXSIConversationEntity
from custom_components.spacexsi.models import ResponseStats


def _agent(**options):
    entry = Mock(entry_id="entry")
    entry.runtime_data.models = ("grok",)
    entry.runtime_data.stats = ResponseStats()
    entry.runtime_data.oauth_session.async_ensure_token_valid = AsyncMock()
    entry.runtime_data.oauth_session.token = {"access_token": "test"}
    subentry = ConfigSubentry(
        data={"model": "grok", **options},
        subentry_type="conversation",
        title="Grok",
        unique_id=None,
    )
    return SpaceXSIConversationEntity(entry, subentry)


def test_voice_is_optional_and_gated(monkeypatch):
    """Upgrades keep existing pipelines and voice settings on older builds."""
    features = conversation.ConversationEntityFeature
    assert (CONF_AGENT_VOICE in _conversation_schema(("grok",), []).schema) == bool(
        agent_audio.AUDIO_FEATURES
    )
    monkeypatch.setattr(agent_audio, "AUDIO_FEATURES", features(0))
    assert not _agent(agent_voice="eve").supported_features
    assert CONF_AGENT_VOICE not in _conversation_schema(("grok",), []).schema
    monkeypatch.setattr(agent_audio, "AUDIO_FEATURES", features(6))
    assert not _agent().supported_features
    options = _conversation_schema(("grok",), [])(
        {"model": "grok", "agent_voice": "eve"}
    )
    options[CONF_LLM_HASS_API] = ["assist"]
    assert _agent(**options).supported_features == features.CONTROL | features(6)


def _input(stream):
    return SimpleNamespace(
        pcm_format=tts.PcmFormat(16000, 2, 1), stream=stream, async_end_input=Mock()
    )


@pytest.fixture
def voice(monkeypatch):
    """Provide the future flags and a deterministic end-of-command detector."""
    monkeypatch.setattr(
        agent_audio, "AUDIO_FEATURES", conversation.ConversationEntityFeature(6)
    )
    detector = Mock()
    detector.Process10ms.side_effect = lambda frame: float(any(frame))
    segmenter = Mock(timed_out=False, in_command=False)
    segmenter.process.side_effect = lambda seconds, probability: probability > 0
    monkeypatch.setattr(agent_audio, "MicroVad", lambda: detector, raising=False)
    monkeypatch.setattr(
        agent_audio, "VoiceCommandSegmenter", lambda: segmenter, raising=False
    )
    return _agent(agent_voice="eve")


@pytest.mark.parametrize("speech_failure", [False, True])
async def test_spoken_turn(voice, tmp_path, monkeypatch, speech_failure):
    """Route a transcript through the ordinary chat loop and return one PCM reply."""

    async def microphone():
        yield b"\x01"
        yield b"\x01" * 319 + bytes(320)
        pytest.fail("Read beyond the end of speech")

    hass = HomeAssistant(str(tmp_path))
    voice.hass = hass
    voice.entity_id = "conversation.grok"
    chat_log = conversation.ChatLog(hass, "fixture")
    monkeypatch.setattr(conversation.ChatLog, "async_provide_llm_data", AsyncMock())
    user_input = Mock(language="en-US", audio=_input(microphone()), audio_output=Mock())
    client = voice.entry.runtime_data.client

    async def transcribe(*args, **kwargs):
        user_input.audio.async_end_input.assert_called_once()
        assert kwargs["language"] == "en"
        with wave.open(io.BytesIO(kwargs["audio"])) as wav:
            assert wav.getframerate() == 16000
            assert wav.getnframes() == 320
        return "  Hello  "

    client.async_transcribe = AsyncMock(side_effect=transcribe)
    client.async_create_response = AsyncMock(return_value=Completion("Hi!", ()))
    audio = io.BytesIO()
    with wave.open(audio, "wb") as wav:
        wav.setparams((1, 2, 24000, 0, "NONE", ""))
        wav.writeframes(b"\x02\x00")
    client.async_synthesize_speech = AsyncMock(
        return_value=b"invalid" if speech_failure else audio.getvalue()
    )
    try:
        result = await voice._async_handle_message(user_input, chat_log)
        assert result.response.speech["plain"]["speech"] == "Hi!"
        assert client.async_create_response.await_count == 1
        assert (
            client.async_create_response.await_args.kwargs["input_data"][-1].content
            == "Hello"
        )
        client.async_synthesize_speech.assert_awaited_once_with(
            "test", text="Hi!", voice_id="eve", language="en", codec="wav"
        )
        publish = user_input.audio_output.async_set_response_audio_stream
        if speech_failure:
            publish.assert_not_called()
        else:
            publish.assert_called_once()
            fmt, stream = publish.call_args.args
            assert fmt == tts.PcmFormat(24000, 2, 1)
            assert [chunk async for chunk in stream] == [b"\x02\x00"]
    finally:
        await hass.async_stop(force=True)


@pytest.mark.parametrize("failure", [None, asyncio.CancelledError, TimeoutError])
async def test_end_listening_without_a_command(voice, failure):
    """Do not transcribe a partial, cancelled or stalled input."""

    async def microphone():
        yield b"\x01"
        if failure:
            raise failure

    audio = _input(microphone())
    request = agent_audio.async_transcribe_turn(Mock(), voice.entry, audio, "en")
    if failure is asyncio.CancelledError:
        with pytest.raises(asyncio.CancelledError):
            await request
    else:
        assert await request == ""
    audio.async_end_input.assert_called_once()
    voice.entry.runtime_data.client.async_transcribe.assert_not_called()


async def test_invalid_audio(voice):
    """Avoid sending unsupported or damaged media to either end."""
    audio = _input(None)
    audio.pcm_format = tts.PcmFormat(48000, 2, 2)
    with pytest.raises(HomeAssistantError, match="invalid_audio"):
        await agent_audio.async_transcribe_turn(Mock(), voice.entry, audio, "en")
    audio.async_end_input.assert_called_once()
    with pytest.raises(InvalidResponseError):
        agent_audio._decode_speech(b"RIFF")


async def test_reject_microphone_before_turn(voice, monkeypatch):
    """A setup error must also release the microphone."""
    voice.hass = Mock()
    audio = _input(None)
    request = Mock(audio=audio)
    log = Mock()
    error = conversation.ConverseError("unavailable", "fixture", Mock())
    log.async_provide_llm_data = AsyncMock(side_effect=error)
    monkeypatch.setattr(
        conversation.ConverseError, "as_conversation_result", Mock(return_value=None)
    )
    await voice._async_handle_message(request, log)
    audio.async_end_input.assert_called_once()


async def test_recording_limit_and_transcription_failure(voice):
    async def microphone(too_long):
        yield b"x" * (16 * 32000 + 1 if too_long else 320)
        yield bytes(320)

    assert not await agent_audio._read_command(_input(microphone(True)))
    hass = Mock(async_add_executor_job=AsyncMock(return_value=b"wav"))
    voice.entry.runtime_data.client.async_transcribe = AsyncMock(
        side_effect=InvalidResponseError
    )
    audio = _input(microphone(False))
    with pytest.raises(HomeAssistantError) as caught:
        await agent_audio.async_transcribe_turn(hass, voice.entry, audio, "en")
    assert caught.value.translation_key == "invalid_response"
    audio.async_end_input.assert_called_once()
    await agent_audio.async_speak_turn(hass, voice.entry, Mock(), "eve", "  ")
    voice.entry.runtime_data.client.async_synthesize_speech.assert_not_called()
    wav = io.BytesIO()
    with wave.open(wav, "wb") as target:
        target.setparams((1, 2, 24000, 0, "NONE", ""))
        target.writeframes(b"")
    with pytest.raises(InvalidResponseError):
        agent_audio._decode_speech(wav.getvalue())


@pytest.mark.parametrize("detector", [True, False])
def test_direct_voice_requires_core_and_detector(monkeypatch, detector):
    """Load the optional feature with and without a voice detector dependency."""
    import sys
    from enum import IntFlag
    from importlib.util import module_from_spec, spec_from_file_location
    from types import ModuleType

    class AgentFeatures(IntFlag):
        AUDIO_INPUT = 2
        AUDIO_OUTPUT = 4

    for name in ("ConversationAudioInput", "ConversationAudioOutput"):
        monkeypatch.setattr(conversation, name, object, raising=False)
    monkeypatch.setattr(conversation, "ConversationEntityFeature", AgentFeatures)
    vad = ModuleType("homeassistant.components.assist_pipeline.vad")
    vad.VoiceCommandSegmenter = Mock()
    monkeypatch.setitem(sys.modules, vad.__name__, vad)
    micro = ModuleType("pymicro_vad")
    micro.MicroVad = Mock()
    monkeypatch.setitem(sys.modules, micro.__name__, micro if detector else None)
    spec = spec_from_file_location(agent_audio.__name__, agent_audio.__file__)
    preview = module_from_spec(spec)
    spec.loader.exec_module(preview)
    assert preview.AUDIO_FEATURES == (6 if detector else 0)
