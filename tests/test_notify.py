"""Tests for the openmixpad.notify service."""

from __future__ import annotations

import pytest
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError

from custom_components.openmixpad.const import DOMAIN

from .conftest import FakeDevice


async def test_notify_service_sends_ha_notify_command(hass: HomeAssistant, device: FakeDevice, entry) -> None:
    """Calling openmixpad.notify forwards ha.notify over the device WebSocket."""
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()

    await hass.services.async_call(
        DOMAIN,
        "notify",
        {
            "title": "Doorbell",
            "message": "Someone is at the door",
            "severity": "background",
        },
        target={"entity_id": "light.kitchen"},
        blocking=True,
    )

    notify_cmds = device.ha_notifies
    assert len(notify_cmds) == 1
    assert notify_cmds[0]["title"] == "Doorbell"
    assert notify_cmds[0]["message"] == "Someone is at the door"
    assert notify_cmds[0]["severity"] == "background"


async def test_notify_service_without_target_notifies_all(hass: HomeAssistant, device: FakeDevice, entry) -> None:
    """Calling openmixpad.notify with no target broadcasts to all loaded MixPad devices."""
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()

    await hass.services.async_call(
        DOMAIN,
        "notify",
        {"message": "Broadcast"},
        blocking=True,
    )

    assert len(device.ha_notifies) == 1
    assert device.ha_notifies[0]["message"] == "Broadcast"


async def test_notify_service_forwards_rgb_color(hass: HomeAssistant, device: FakeDevice, entry) -> None:
    """Calling openmixpad.notify with color [r, g, b] forwards normalized #rrggbb."""
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()

    await hass.services.async_call(
        DOMAIN,
        "notify",
        {"message": "Colored", "color": [255, 128, 0]},
        blocking=True,
    )

    assert len(device.ha_notifies) == 1
    assert device.ha_notifies[0]["color"] == "#ff8000"


async def test_notify_service_surfaces_device_error(
    hass: HomeAssistant, device: FakeDevice, entry, monkeypatch
) -> None:
    """Device command failures raise HomeAssistantError with the device title and reason."""
    from custom_components.openmixpad.api import MixpadError

    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()

    async def _fail_notify(**kwargs):
        raise MixpadError('unknown command "ha.notify"')

    monkeypatch.setattr(entry.runtime_data, "async_notify", _fail_notify)

    with pytest.raises(HomeAssistantError, match="device firmware may need an update"):
        await hass.services.async_call(
            DOMAIN,
            "notify",
            {"message": "Hello"},
            blocking=True,
        )
