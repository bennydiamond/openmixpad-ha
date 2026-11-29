import json
import sys
from types import SimpleNamespace

import pytest
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er

from custom_components.openmixpad import mdi
from custom_components.openmixpad.mdi import resolve_mdi_svg_path

from .conftest import FakeDevice, settle

SAIL_BOAT_SVG = "M3 13.5L11 2.03V13.5H3Z"


@pytest.fixture
def fake_hass_frontend(tmp_path, monkeypatch):
    mdi_dir = tmp_path / "static" / "mdi"
    mdi_dir.mkdir(parents=True)
    # Real hass_frontend has iconList.json (a list) plus chunk *.json dicts.
    (mdi_dir / "iconList.json").write_text(json.dumps([{"name": "sail-boat", "keywords": []}]), encoding="utf-8")
    (mdi_dir / "chunk0.json").write_text(json.dumps({"sail-boat": SAIL_BOAT_SVG}), encoding="utf-8")

    mdi._load_mdi_paths.cache_clear()
    monkeypatch.setitem(sys.modules, "hass_frontend", SimpleNamespace(where=lambda: str(tmp_path)))
    yield
    mdi._load_mdi_paths.cache_clear()


async def test_resolve_mdi_svg_path(fake_hass_frontend) -> None:
    assert resolve_mdi_svg_path("mdi:sail-boat") == SAIL_BOAT_SVG
    assert resolve_mdi_svg_path("mdi:does-not-exist-anywhere") == ""
    assert resolve_mdi_svg_path(None) == ""
    assert resolve_mdi_svg_path("hass:lightbulb") == ""


async def test_light_icon_synced_to_device_and_cleared(
    hass: HomeAssistant, device: FakeDevice, entry, fake_hass_frontend
) -> None:
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await settle(hass)

    # No custom icon set initially -> no config.set pushed for icon
    assert not [c for c in device.commands if c.get("cmd") == "config.set" and c.get("namespace") == "dimmer"]

    # User sets mdi:sail-boat on light.kitchen in the entity registry
    registry = er.async_get(hass)
    registry.async_update_entity("light.kitchen", icon="mdi:sail-boat")
    await settle(hass)

    icon_cmds = [c for c in device.commands if c.get("cmd") == "config.set" and c.get("namespace") == "dimmer"]
    assert len(icon_cmds) == 1
    assert icon_cmds[0]["settings"]["icon"] == "mdi:sail-boat"
    assert icon_cmds[0]["settings"]["icon_svg"] == SAIL_BOAT_SVG

    # User clears the custom icon in HA -> device receives empty icon & icon_svg
    registry.async_update_entity("light.kitchen", icon=None)
    await settle(hass)

    icon_cmds = [c for c in device.commands if c.get("cmd") == "config.set" and c.get("namespace") == "dimmer"]
    assert len(icon_cmds) == 2
    assert icon_cmds[1]["settings"] == {"icon": "", "icon_svg": ""}


async def test_light_icon_repushed_on_reconnect(
    hass: HomeAssistant, device: FakeDevice, entry, fake_hass_frontend
) -> None:
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await settle(hass)

    registry = er.async_get(hass)
    registry.async_update_entity("light.kitchen", icon="mdi:sail-boat")
    await settle(hass)

    before = len(device.commands)
    await device.drop()
    await settle(hass)
    for _ in range(20):
        await settle(hass)
        if any(c.get("cmd") == "config.set" and c.get("namespace") == "dimmer" for c in device.commands[before:]):
            break

    re_pushed = [c for c in device.commands[before:] if c.get("cmd") == "config.set" and c.get("namespace") == "dimmer"]
    assert len(re_pushed) >= 1
    assert re_pushed[-1]["settings"]["icon"] == "mdi:sail-boat"


async def test_light_icon_pushed_on_ha_request_icon(
    hass: HomeAssistant, device: FakeDevice, entry, fake_hass_frontend
) -> None:
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await settle(hass)

    registry = er.async_get(hass)
    registry.async_update_entity("light.kitchen", icon="mdi:sail-boat")
    await settle(hass)

    before = len(device.commands)
    await device.push("ha_request_icon", {})
    await settle(hass)

    pushed = [c for c in device.commands[before:] if c.get("cmd") == "config.set" and c.get("namespace") == "dimmer"]
    assert len(pushed) == 1
    assert pushed[0]["settings"]["icon"] == "mdi:sail-boat"
    assert pushed[0]["settings"]["icon_svg"] == SAIL_BOAT_SVG


async def test_icon_files_are_read_off_the_event_loop(hass: HomeAssistant, fake_hass_frontend, monkeypatch) -> None:
    import threading

    reader: list[threading.Thread] = []
    real = mdi._load_mdi_paths

    def spy():
        reader.append(threading.current_thread())
        return real()

    spy.cache_clear = real.cache_clear  # type: ignore[attr-defined]
    monkeypatch.setattr(mdi, "_load_mdi_paths", spy)
    await mdi.async_load_mdi_paths(hass)
    assert reader
    assert reader[0] is not threading.main_thread()
    assert resolve_mdi_svg_path("mdi:sail-boat") == SAIL_BOAT_SVG
