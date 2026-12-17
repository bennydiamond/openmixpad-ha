"""Tests for the openmixpad.notify service."""

from __future__ import annotations

import asyncio

import pytest
import voluptuous as vol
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


async def test_notify_phase2_tag_ack_ttl_clear_and_events(hass: HomeAssistant, device: FakeDevice, entry) -> None:
    """Phase 2: tag/acknowledgeable/ttl, clear_notification, state sensors, and action events."""
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()

    await hass.services.async_call(
        DOMAIN,
        "notify",
        {
            "title": "Smoke",
            "message": "Kitchen",
            "severity": "critical",
            "tag": "smoke_1",
            "ttl": 120,
        },
        blocking=True,
    )
    assert len(device.ha_notifies) == 1
    assert device.ha_notifies[0]["tag"] == "smoke_1"
    assert device.ha_notifies[0]["ttl"] == 120

    await hass.services.async_call(
        DOMAIN,
        "clear_notification",
        {"tag": "smoke_1"},
        blocking=True,
    )
    assert len(device.ha_notify_clears) == 1
    assert device.ha_notify_clears[0]["tag"] == "smoke_1"

    events = []
    hass.bus.async_listen("openmixpad_notification_action", lambda e: events.append(e.data))
    await device.push("ha_notification_action", {"tag": "smoke_1", "action": "ack", "severity": "critical"})
    for _ in range(20):
        await asyncio.sleep(0.01)
        await hass.async_block_till_done()
        if events:
            break
    assert len(events) == 1
    assert events[0]["device_id"] != ""
    assert events[0]["tag"] == "smoke_1"
    assert events[0]["action"] == "ack"
    assert events[0]["severity"] == "critical"

    await device.push("notifications", {"active": 2, "critical": 1})
    for _ in range(20):
        await asyncio.sleep(0.01)
        await hass.async_block_till_done()
        if "notifications" in entry.runtime_data.state:
            break
    assert entry.runtime_data.state["notifications"] == {"active": 2, "critical": 1}
    assert hass.states.get("sensor.kitchen_active_notifications").state == "2"
    assert hass.states.get("sensor.kitchen_critical_notifications").state == "1"


async def test_notify_phase3a_actions_forwarded(hass: HomeAssistant, device: FakeDevice, entry) -> None:
    """Phase 3a: openmixpad.notify forwards custom actions [{id, title}]."""
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()

    await hass.services.async_call(
        DOMAIN,
        "notify",
        {
            "title": "Door",
            "message": "Unlocked",
            "actions": [{"id": "lock", "title": "Lock"}, {"id": "ignore", "title": "Ignore"}],
        },
        blocking=True,
    )
    assert len(device.ha_notifies) == 1
    assert device.ha_notifies[0]["actions"] == [
        {"id": "lock", "title": "Lock"},
        {"id": "ignore", "title": "Ignore"},
    ]

    await device.push("ha_notification_action", {"tag": "door_1", "action": "lock", "severity": "normal"})
    for _ in range(20):
        await asyncio.sleep(0.01)
        await hass.async_block_till_done()
        ev_state = hass.states.get("event.kitchen_notification")
        if ev_state is not None and ev_state.attributes.get("event_type") == "action":
            break
    ev_state = hass.states.get("event.kitchen_notification")
    assert ev_state is not None
    assert ev_state.attributes["event_type"] == "action"
    assert ev_state.attributes["action"] == "lock"
    assert ev_state.attributes["tag"] == "door_1"


async def test_notify_phase3c_action_entity_id(hass: HomeAssistant, device: FakeDevice, entry) -> None:
    """Phase 3c: openmixpad.notify validates and forwards optional entity_id on actions."""
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()

    await hass.services.async_call(
        DOMAIN,
        "notify",
        {
            "title": "Front Door",
            "message": "Motion detected",
            "actions": [
                {"id": "view", "title": "View", "entity_id": "camera.front_door"},
                {"id": "ignore", "title": "Ignore"},
            ],
        },
        blocking=True,
    )
    assert len(device.ha_notifies) == 1
    assert device.ha_notifies[0]["actions"] == [
        {"id": "view", "title": "View", "entity_id": "camera.front_door"},
        {"id": "ignore", "title": "Ignore"},
    ]

    with pytest.raises(vol.Invalid):
        await hass.services.async_call(
            DOMAIN,
            "notify",
            {
                "message": "Bad entity",
                "actions": [{"id": "bad", "title": "Bad", "entity_id": "not_an_entity"}],
            },
            blocking=True,
        )


async def test_notify_phase4_sound_and_wake(hass: HomeAssistant, device: FakeDevice, entry) -> None:
    """Phase 4: openmixpad.notify validates and forwards sound, volume, wake_screen, keep_awake, and sticky."""
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()

    await hass.services.async_call(
        DOMAIN,
        "notify",
        {
            "title": "Water Leak",
            "message": "Under sink",
            "severity": "critical",
            "sound": "alarm",
            "volume": 85,
            "wake_screen": True,
            "keep_awake": True,
            "sticky": True,
            "hold_to_confirm": True,
        },
        blocking=True,
    )
    assert len(device.ha_notifies) == 1
    assert device.ha_notifies[0]["sound"] == "alarm"
    assert device.ha_notifies[0]["volume"] == 85
    assert device.ha_notifies[0]["wake_screen"] is True
    assert device.ha_notifies[0]["keep_awake"] is True
    assert device.ha_notifies[0]["sticky"] is True
    assert device.ha_notifies[0]["hold_to_confirm"] is True

    with pytest.raises(vol.Invalid):
        await hass.services.async_call(
            DOMAIN,
            "notify",
            {"message": "Bad volume", "volume": 120},
            blocking=True,
        )


async def test_notify_phase5_image(hass: HomeAssistant, device: FakeDevice, entry) -> None:
    """Phase 5: openmixpad.notify forwards image paths and resolves camera.* entity_id."""
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()

    hass.states.async_set(
        "camera.front_door",
        "idle",
        {"entity_picture": "/api/camera_proxy/camera.front_door?token=abc"},
    )
    await hass.services.async_call(
        DOMAIN,
        "notify",
        {"title": "Door", "message": "Motion", "image": "camera.front_door"},
        blocking=True,
    )
    assert len(device.ha_notifies) == 1
    assert device.ha_notifies[0]["image"] == "/api/camera_proxy/camera.front_door?token=abc"

    await hass.services.async_call(
        DOMAIN,
        "notify",
        {"message": "Snapshot", "image": "/local/snap.jpg"},
        blocking=True,
    )
    assert device.ha_notifies[1]["image"] == "/local/snap.jpg"
