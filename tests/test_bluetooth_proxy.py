"""The Bluetooth proxy switch: the device's proxy_enabled setting, present only on firmware that has it."""

import asyncio

from homeassistant.const import STATE_OFF, STATE_ON, EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er

from .conftest import FakeDevice, settle

SWITCH = "switch.kitchen_bluetooth_proxy"


async def _setup(hass: HomeAssistant, entry) -> None:
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await settle(hass)


async def _until(check, seconds: float = 4.0) -> None:
    async with asyncio.timeout(seconds):
        while not check():
            await asyncio.sleep(0.05)


async def test_the_switch_is_the_setting(hass: HomeAssistant, device: FakeDevice, entry) -> None:
    device.state["config"]["bluetooth"] = {"proxy_enabled": "false", "connection_slots": "2"}
    await _setup(hass, entry)
    state = hass.states.get(SWITCH)
    assert state.state == STATE_OFF and state.name == "Kitchen Bluetooth proxy"
    assert er.async_get(hass).async_get(SWITCH).entity_category is EntityCategory.CONFIG

    await hass.services.async_call("switch", "turn_on", {"entity_id": SWITCH}, blocking=True)
    assert device.commands[-1] == {
        "id": device.commands[-1]["id"],
        "cmd": "config.set",
        "namespace": "bluetooth",
        "settings": {"proxy_enabled": "true"},
    }
    # The device answers with the namespace's new settings.
    await device.push("config", {"namespace": "bluetooth", "settings": {"proxy_enabled": "true"}})
    await settle(hass)
    assert hass.states.get(SWITCH).state == STATE_ON


async def test_firmware_without_the_proxy_has_no_switch(hass: HomeAssistant, device: FakeDevice, entry) -> None:
    await _setup(hass, entry)
    assert hass.states.get(SWITCH) is None
    assert hass.states.get("switch.kitchen_lcd_night_mode_enable") is not None


async def test_the_switch_appears_when_the_firmware_brings_the_setting(
    hass: HomeAssistant, device: FakeDevice, entry
) -> None:
    await _setup(hass, entry)
    assert hass.states.get(SWITCH) is None
    device.state["config"]["bluetooth"] = {"proxy_enabled": "false"}
    await device.push("config", {"namespace": "bluetooth", "settings": {"proxy_enabled": "false"}})
    await _until(lambda: hass.states.get(SWITCH) is not None)
    await settle(hass)
    assert hass.states.get(SWITCH).state == STATE_OFF
