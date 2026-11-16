import asyncio

from homeassistant.config_entries import ConfigEntryState
from homeassistant.const import STATE_ON, STATE_UNAVAILABLE
from homeassistant.core import HomeAssistant

from .conftest import FakeDevice, settle


async def _setup(hass: HomeAssistant, entry) -> None:
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await settle(hass)


async def _until(hass: HomeAssistant, entity_id: str, state: str, seconds: float = 3.0) -> None:
    async with asyncio.timeout(seconds):
        while hass.states.get(entity_id).state != state:
            await asyncio.sleep(0.02)


async def test_unavailable_on_drop_and_back_on_reconnect(hass: HomeAssistant, device: FakeDevice, entry) -> None:
    await _setup(hass, entry)
    assert hass.states.get("light.mixpad_d1").state == STATE_ON
    await device.drop()
    # The close is seen at once and the client reconnects; the new connection sends a full state.
    await _until(hass, "light.mixpad_d1", STATE_UNAVAILABLE)
    await _until(hass, "light.mixpad_d1", STATE_ON)


async def test_silent_link_is_detected_by_heartbeat(hass: HomeAssistant, device: FakeDevice, entry) -> None:
    await _setup(hass, entry)
    # The server stops sending anything (no state, no ping results): only the heartbeat timeout can notice.
    device.silent = True
    await _until(hass, "light.mixpad_d1", STATE_UNAVAILABLE)


async def test_setup_retries_when_device_is_down(hass: HomeAssistant, device: FakeDevice, entry) -> None:
    await device.server.close()
    entry.add_to_hass(hass)
    await hass.config_entries.async_setup(entry.entry_id)
    assert entry.state is ConfigEntryState.SETUP_RETRY


async def test_unload_stops_the_client(hass: HomeAssistant, device: FakeDevice, entry) -> None:
    await _setup(hass, entry)
    assert await hass.config_entries.async_unload(entry.entry_id)
    assert entry.state is ConfigEntryState.NOT_LOADED
    assert not device.sockets or all(ws.closed for ws in device.sockets)
