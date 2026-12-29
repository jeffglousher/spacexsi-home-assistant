"""Data models for the SpaceXSI integration."""

from asyncio import CancelledError, Lock
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from time import monotonic
from weakref import WeakKeyDictionary

from homeassistant.config_entries import ConfigEntry
from homeassistant.helpers.config_entry_oauth2_flow import OAuth2Session

from ._client import Completion, SpaceXAISubscriptionClient


@dataclass(slots=True)
class LatencyStats:
    """Time to an observed milestone. Never store text, identifiers or audio."""

    samples: int = 0
    last_ms: int = 0
    total_ms: int = 0

    def observe(self, start: float) -> None:
        self.samples += 1
        self.last_ms = round((monotonic() - start) * 1000)
        self.total_ms += self.last_ms


@dataclass(slots=True)
class ResponseStats:
    """Keep only aggregate measurements for the lifetime of one loaded entry."""

    completed: int = 0
    failed: int = 0
    cancelled: int = 0
    responses: int = 0
    tool_calls: int = 0
    reported_tokens: int = 0
    responses_with_usage: int = 0
    stream_fallbacks: int = 0
    last_turn_ms: int = 0
    total_turn_ms: int = 0
    first_text: LatencyStats = field(default_factory=LatencyStats)
    transcription: LatencyStats = field(default_factory=LatencyStats)
    first_audio: LatencyStats = field(default_factory=LatencyStats)
    speech_fallbacks: int = 0

    @contextmanager
    def turn(self) -> Iterator[Callable[[], None]]:
        """Measure a turn including all tool calls and retries."""
        start = monotonic()
        seen_text = False

        def mark_text() -> None:
            nonlocal seen_text
            if not seen_text:
                seen_text = True
                self.first_text.observe(start)

        try:
            yield mark_text
        except CancelledError:
            self.cancelled += 1
            raise
        except Exception:
            self.failed += 1
            raise
        else:
            self.completed += 1
        finally:
            self.last_turn_ms = round((monotonic() - start) * 1000)
            self.total_turn_ms += self.last_turn_ms

    def record(self, response: Completion) -> None:
        """Count usage only when the provider supplied it."""
        self.responses += 1
        self.tool_calls += len(response.tool_calls)
        if response.total_tokens is not None:
            self.responses_with_usage += 1
            self.reported_tokens += response.total_tokens


@dataclass(slots=True)
class SpaceXSIData:
    """Runtime data for a SpaceXSI account."""

    oauth_session: OAuth2Session
    client: SpaceXAISubscriptionClient
    models: tuple[str, ...]
    image_models: tuple[str, ...] = ()
    stats: ResponseStats = field(default_factory=ResponseStats)


type SpaceXSIConfigEntry = ConfigEntry[SpaceXSIData]

_TOKEN_LOCKS: WeakKeyDictionary[SpaceXSIConfigEntry, Lock] = WeakKeyDictionary()


def token_update_lock(entry: SpaceXSIConfigEntry) -> Lock:
    """Serialize token persistence across reauthentication and entry reloads."""
    if (lock := _TOKEN_LOCKS.get(entry)) is None:
        lock = _TOKEN_LOCKS[entry] = Lock()
    return lock


def response_models(models: tuple[str, ...]) -> tuple[str, ...]:
    """Exclude known media-only families from the Responses API model list."""
    return tuple(
        model
        for model in models
        if not model.startswith(("grok-imagine-", "grok-voice-"))
    )
