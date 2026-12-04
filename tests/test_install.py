"""Validate the packaged integration with a standalone Home Assistant instance."""

import json
import shutil
from pathlib import Path
from time import time
from types import MappingProxyType
from unittest.mock import AsyncMock, patch

import pytest
from homeassistant import loader
from homeassistant.bootstrap import async_from_config_dict
from homeassistant.config_entries import ConfigEntry, ConfigEntryState
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import entity_registry


async def test_install_and_upgrade(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Load all platforms while retaining a legacy account and its agent IDs."""
    source = Path(__file__).resolve().parents[1] / "custom_components" / "spacexsi"
    shutil.copytree(source, tmp_path / "custom_components" / "spacexsi")
    monkeypatch.syspath_prepend(str(tmp_path))

    from custom_components import spacexsi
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
                return_value=("grok-fixture",)
            )
            await hass.config_entries.async_add(entry)
            await hass.async_block_till_done()
            assert entry.state == ConfigEntryState.LOADED
            assert entry.data["auth_implementation"] == spacexsi.AUTH_IMPLEMENTATION
            assert dict(entry.data["token"]) == token
            assert set(entry.subentries) == {row["subentry_id"] for row in subentries}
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
            assert await hass.config_entries.async_unload(entry.entry_id)
            assert entry.state == ConfigEntryState.NOT_LOADED
    finally:
        await hass.async_stop(force=True)
