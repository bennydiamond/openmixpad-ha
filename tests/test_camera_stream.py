"""The device asks (a camera card was tapped) and the integration answers with the camera's stream address."""

from __future__ import annotations

import sys
import types
from collections.abc import Iterator
from contextlib import contextmanager
from unittest.mock import AsyncMock, patch

from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.openmixpad import const

from .conftest import DEVICE_ID, FakeDevice, settle


@contextmanager
def camera_component(**kwargs) -> Iterator[AsyncMock]:
    """A stand-in for Home Assistant's camera component, whose own requirements (turbojpeg) the test image lacks."""
    request = AsyncMock(**kwargs)
    module = types.ModuleType("homeassistant.components.camera")
    module.async_request_stream = request
    with patch.dict(sys.modules, {"homeassistant.components.camera": module}):
        yield request


def exposing_entry(device: FakeDevice, *entity_ids: str) -> MockConfigEntry:
    return MockConfigEntry(
        domain=const.DOMAIN,
        title="MixPad D1",
        unique_id=DEVICE_ID,
        data={"host": "127.0.0.1", "port": device.server.port},
        options={const.CONF_EXPOSED_ENTITIES: list(entity_ids)},
    )


async def test_the_stream_address_is_sent_when_the_device_asks(hass: HomeAssistant, device: FakeDevice) -> None:
    entry = exposing_entry(device, "camera.door")
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await settle(hass)

    with camera_component(return_value="/api/hls/tok123/master_playlist.m3u8") as request:
        await device.push("ha_request_stream", {"entity_id": "camera.door"})
        await settle(hass)

    request.assert_awaited_once_with(hass, "camera.door", "hls")
    sent = device.ha_streams
    assert len(sent) == 1
    assert sent[0]["entity_id"] == "camera.door"
    assert sent[0]["url"] == "/api/hls/tok123/master_playlist.m3u8"
    assert "error" not in sent[0]


async def test_a_camera_without_a_stream_says_why(hass: HomeAssistant, device: FakeDevice) -> None:
    entry = exposing_entry(device, "camera.door")
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await settle(hass)

    with camera_component(side_effect=HomeAssistantError("camera.door does not support play stream service")):
        await device.push("ha_request_stream", {"entity_id": "camera.door"})
        await settle(hass)

    sent = device.ha_streams
    assert len(sent) == 1
    assert "does not support" in sent[0]["error"]
    assert "url" not in sent[0]


async def test_only_exposed_cameras_are_asked_for(hass: HomeAssistant, device: FakeDevice) -> None:
    entry = exposing_entry(device, "camera.door", "sensor.temp")
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await settle(hass)

    with camera_component(return_value="/api/hls/t/m.m3u8") as request:
        for entity_id in ("camera.other", "sensor.temp", "light.kitchen", ""):
            await device.push("ha_request_stream", {"entity_id": entity_id})
        await device.push("ha_request_stream", {})
        await device.push("ha_request_stream", {"entity_id": 7})
        await settle(hass)

    request.assert_not_awaited()
    assert device.ha_streams == []
