"""Tests for the openmixpad.notify service."""

from __future__ import annotations

from homeassistant.core import HomeAssistant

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
            "severity": "critical",
            "show_popup": False,
        },
        target={"entity_id": "light.kitchen"},
        blocking=True,
    )

    notify_cmds = device.ha_notifies
    assert len(notify_cmds) == 1
    assert notify_cmds[0]["title"] == "Doorbell"
    assert notify_cmds[0]["message"] == "Someone is at the door"
    assert notify_cmds[0]["severity"] == "critical"
    assert notify_cmds[0]["show_popup"] is False
