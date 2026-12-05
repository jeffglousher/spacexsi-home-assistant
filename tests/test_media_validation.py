"""Check local image preparation for Grok video generation."""

import base64
from pathlib import Path
from unittest.mock import AsyncMock, Mock, patch

import pytest
from homeassistant.components.media_source.models import PlayMedia
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ServiceValidationError

from custom_components.spacexsi import media, services

_JPEG_HEADER = b"\xff\xd8\xff\xe0\x00\x10JFIF\x00"
_PNG_HEADER = b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR"
_WEBP_HEADER = b"RIFF\x1a\x00\x00\x00WEBPVP8L"


@pytest.mark.parametrize(
    ("resolved_mime", "header", "expected_mime"),
    [
        (" Image/JPG ", _JPEG_HEADER, "image/jpeg"),
        ("image/png", _PNG_HEADER, "image/png"),
        ("image/webp", _WEBP_HEADER, "image/webp"),
    ],
)
async def test_provider_image_uses_resolved_type(
    tmp_path: Path, resolved_mime: str, header: bytes, expected_mime: str
) -> None:
    """Use matching image bytes and the normalized type of the resolved file."""
    hass = HomeAssistant(str(tmp_path))
    source = tmp_path / "source"
    source.write_bytes(header)
    resolved = PlayMedia("/local/source", resolved_mime, path=source)
    try:
        with patch.object(
            media.media_source, "async_resolve_media", return_value=resolved
        ):
            url = await media.async_provider_image_url(
                hass,
                {
                    "media_content_id": "media-source://media_source/local/source",
                    "media_content_type": "application/octet-stream",
                },
            )
        prefix, encoded = url.split(",", 1)
        assert prefix == f"data:{expected_mime};base64"
        assert base64.b64decode(encoded) == header
    finally:
        await hass.async_stop(force=True)


@pytest.mark.parametrize(
    ("resolved_mime", "content"),
    [
        ("text/plain", b"Example plain-text file."),
        ("image/png", b"Example plain-text file."),
        ("image/png", _JPEG_HEADER),
    ],
)
async def test_invalid_video_source_stops_before_provider_request(
    tmp_path: Path, resolved_mime: str, content: bytes
) -> None:
    """Reject local files whose resolved type or bytes fail validation."""
    hass = HomeAssistant(str(tmp_path))
    services.async_setup_services(hass)
    source = tmp_path / "source"
    source.write_bytes(content)
    resolved = PlayMedia("/local/source", resolved_mime, path=source)
    entry = Mock()
    generate_video = AsyncMock()
    entry.runtime_data.client.async_generate_video = generate_video
    try:
        with (
            patch.object(
                media.media_source, "async_resolve_media", return_value=resolved
            ),
            patch.object(
                services.service, "async_get_config_entry", return_value=entry
            ),
            pytest.raises(ServiceValidationError) as error,
        ):
            await hass.services.async_call(
                "spacexsi",
                "generate_video",
                {
                    "config_entry": "video-entry",
                    "prompt": "A test frame.",
                    "image": {
                        "media_content_id": "media-source://media_source/local/source",
                        "media_content_type": "image/png",
                    },
                },
                blocking=True,
                return_response=True,
            )
        assert error.value.translation_key == "unsupported_media"
        generate_video.assert_not_awaited()
    finally:
        await hass.async_stop(force=True)


def test_image_size_limit_still_applies(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Reject an otherwise matching image whose bytes exceed the configured cap."""
    source = tmp_path / "source"
    source.write_bytes(_PNG_HEADER + b"x")
    monkeypatch.setattr(media, "MAX_ATTACHMENT_SIZE", len(_PNG_HEADER))
    with pytest.raises(ServiceValidationError) as error:
        media._image_data_url(source, "image/png")
    assert error.value.translation_key == "media_too_large"
