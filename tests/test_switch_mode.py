"""In switch mode the light is on or off, and the settings that shape a dimmer do not exist."""

from __future__ import annotations

import asyncio

from homeassistant.const import STATE_ON
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er

from .conftest import DEVICE_ID, FakeDevice, settle

DIMMER_ONLY = {
    "number.kitchen_fade_on_time",
    "number.kitchen_fade_off_time",
    "number.kitchen_minimum_level",
    "select.kitchen_dimming_curve",
}
# Mean the same for a switch as for a dimmer, so they stay.
KEPT = {
    "select.kitchen_after_power_loss",
    "number.kitchen_hold_time",
    "number.kitchen_multi_click_window",
    "switch.kitchen_lcd_night_mode_enable",
    "light.kitchen_screen_backlight",
}


async def _setup(hass: HomeAssistant, entry) -> None:
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await settle(hass)


async def _until(check, seconds: float = 4.0) -> None:
    async with asyncio.timeout(seconds):
        while not check():
            await asyncio.sleep(0.05)


def _exists(hass: HomeAssistant, entity_ids: set[str]) -> dict[str, bool]:
    return {e: hass.states.get(e) is not None for e in sorted(entity_ids)}


def _registered(hass: HomeAssistant, domain: str, key: str) -> bool:
    return er.async_get(hass).async_get_entity_id(domain, "openmixpad", f"{DEVICE_ID}_{key}") is not None


async def test_a_dimmer_has_everything(hass: HomeAssistant, device: FakeDevice, entry) -> None:
    await _setup(hass, entry)
    assert all(_exists(hass, DIMMER_ONLY | KEPT).values()), _exists(hass, DIMMER_ONLY | KEPT)
    assert hass.states.get("light.kitchen").attributes["supported_color_modes"] == ["brightness"]
    assert hass.states.get("light.kitchen").attributes["brightness"] == 191


async def test_a_switch_is_a_toggle_and_has_no_dimmer_settings(hass: HomeAssistant, device: FakeDevice, entry) -> None:
    device.state["dimmer"].update({"mode": "switch", "brightness": 100, "brightness_255": 255})
    await _setup(hass, entry)

    light = hass.states.get("light.kitchen")
    assert light.state == STATE_ON
    assert light.attributes["supported_color_modes"] == ["onoff"]
    assert "brightness" not in light.attributes  # nothing to put on a slider

    assert not any(_exists(hass, DIMMER_ONLY).values()), _exists(hass, DIMMER_ONLY)
    assert all(_exists(hass, KEPT).values()), _exists(hass, KEPT)


async def test_a_toggle_turns_it_on_and_off_without_a_level(hass: HomeAssistant, device: FakeDevice, entry) -> None:
    device.state["dimmer"].update({"mode": "switch", "brightness": 100, "brightness_255": 255})
    await _setup(hass, entry)
    await hass.services.async_call("light", "turn_on", {"entity_id": "light.kitchen", "brightness": 128}, blocking=True)
    await hass.services.async_call("light", "turn_off", {"entity_id": "light.kitchen"}, blocking=True)
    # Home Assistant drops the brightness it is not allowed to send to an on/off light.
    assert [(c["cmd"], c["state"], c.get("brightness_pct")) for c in device.commands] == [
        ("dimmer", "ON", None),
        ("dimmer", "OFF", None),
    ]


async def test_switching_to_switch_mode_and_back_while_running(hass: HomeAssistant, device: FakeDevice, entry) -> None:
    await _setup(hass, entry)
    assert all(_exists(hass, DIMMER_ONLY).values())
    assert _registered(hass, "number", "fade_on") and _registered(hass, "select", "curve")

    # The device is switched to switch mode (from its screen or its web console).
    device.state["dimmer"].update({"mode": "switch", "brightness": 100, "brightness_255": 255})
    await device.push("dimmer", {"mode": "switch", "Mode": "switch", "brightness": 100, "brightness_255": 255})
    await _until(lambda: not any(_exists(hass, DIMMER_ONLY).values()) and hass.states.get("light.kitchen") is not None)
    await settle(hass)
    assert hass.states.get("light.kitchen").attributes["supported_color_modes"] == ["onoff"]
    assert all(_exists(hass, KEPT).values())
    # ... and they are gone from the registry too, not left behind as unavailable ghosts.
    assert not _registered(hass, "number", "fade_on")
    assert not _registered(hass, "number", "fade_out")
    assert not _registered(hass, "number", "min_on")
    assert not _registered(hass, "select", "curve")
    assert _registered(hass, "select", "power_on")

    # ... and back to a dimmer: they return, with the same entity ids.
    device.state["dimmer"].update({"mode": "dimmer", "brightness": 75, "brightness_255": 191})
    await device.push("dimmer", {"mode": "dimmer", "Mode": "dimmer", "brightness": 75, "brightness_255": 191})
    await _until(lambda: all(_exists(hass, DIMMER_ONLY).values()))
    await settle(hass)
    assert hass.states.get("light.kitchen").attributes["supported_color_modes"] == ["brightness"]
    assert hass.states.get("light.kitchen").attributes["brightness"] == 191


async def test_a_frame_that_repeats_the_mode_does_not_reload(hass: HomeAssistant, device: FakeDevice, entry) -> None:
    await _setup(hass, entry)
    loads = len(device.sockets)
    for _ in range(3):
        await device.push("dimmer", {"mode": "dimmer", "Mode": "dimmer"})
        await device.push("sensors", device.state["sensors"])
    await settle(hass)
    assert len(device.sockets) == loads, "a frame that says the same mode must not reload the entry"
