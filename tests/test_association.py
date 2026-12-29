"""A device is associated with the Home Assistant that enrolled it, and the association follows its removal."""

from __future__ import annotations

import asyncio
from unittest.mock import patch

import aiohttp
from homeassistant.config_entries import SOURCE_USER, ConfigEntryState
from homeassistant.const import CONF_HOST, CONF_PORT
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.helpers import instance_id

from custom_components.openmixpad import async_remove_config_entry_device
from custom_components.openmixpad.const import DOMAIN

from .conftest import FakeDevice, settle


async def _setup(hass: HomeAssistant, entry) -> None:
    entry.add_to_hass(hass)
    await hass.config_entries.async_setup(entry.entry_id)
    await settle(hass)


async def _until(check, seconds: float = 4.0) -> None:
    async with asyncio.timeout(seconds):
        while not check():
            await asyncio.sleep(0.05)


async def test_enrolling_associates_the_device_with_this_home_assistant(
    hass: HomeAssistant, device: FakeDevice, entry
) -> None:
    await _setup(hass, entry)
    iid = await instance_id.async_get(hass)
    # The device was told who is connected (its pill goes green) and who owns it.
    assert device.hellos and set(device.hellos) == {iid}
    assert device.association == {"instance_id": iid, "instance_name": hass.config.location_name}
    # Home Assistant's installation id is what identifies it: not its name, which the user can change.
    assert iid and iid != hass.config.location_name


async def test_the_flow_refuses_a_device_that_another_home_assistant_has(
    hass: HomeAssistant, device: FakeDevice
) -> None:
    device.association = {"instance_id": "some-other-instance", "instance_name": "Chalet"}
    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": SOURCE_USER})
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_HOST: "127.0.0.1", CONF_PORT: device.server.port}
    )
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "associated_elsewhere"
    assert result["description_placeholders"] == {"instance": "Chalet"}


async def test_the_flow_accepts_a_device_this_home_assistant_already_has(
    hass: HomeAssistant, device: FakeDevice
) -> None:
    device.association = {"instance_id": await instance_id.async_get(hass), "instance_name": "x"}
    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": SOURCE_USER})
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_HOST: "127.0.0.1", CONF_PORT: device.server.port}
    )
    for step in ("set_password", "exposed", "controllable"):
        assert result["step_id"] == step
        result = await hass.config_entries.flow.async_configure(result["flow_id"], {})
    assert result["type"] is FlowResultType.CREATE_ENTRY


async def test_a_device_that_got_another_owner_meanwhile_is_not_taken_over(
    hass: HomeAssistant, device: FakeDevice, entry
) -> None:
    device.association = {"instance_id": "some-other-instance", "instance_name": "Chalet"}
    entry.add_to_hass(hass)
    await hass.config_entries.async_setup(entry.entry_id)
    assert entry.state is ConfigEntryState.SETUP_ERROR
    assert "Chalet" in entry.reason
    assert device.association["instance_id"] == "some-other-instance"  # untouched


async def test_removing_the_device_from_home_assistant_tells_the_device(
    hass: HomeAssistant, device: FakeDevice, entry
) -> None:
    await _setup(hass, entry)
    iid = await instance_id.async_get(hass)
    assert device.association is not None

    await hass.config_entries.async_remove(entry.entry_id)
    await settle(hass)
    assert device.dissociate_calls == [{"instance_id": iid}]
    assert device.association is None


async def test_deleting_the_device_in_home_assistant_removes_the_entry_and_tells_the_device(
    hass: HomeAssistant, device: FakeDevice, entry
) -> None:
    await _setup(hass, entry)
    assert await async_remove_config_entry_device(hass, entry, object()) is True  # Home Assistant may delete it
    await _until(lambda: not hass.config_entries.async_entries(DOMAIN))
    await settle(hass)
    assert device.association is None


async def test_a_device_that_is_off_when_it_is_removed_does_not_break_the_removal(
    hass: HomeAssistant, device: FakeDevice, entry
) -> None:
    await _setup(hass, entry)
    # The device cannot be reached when the entry is removed: the removal still goes through, and the device keeps
    # the association until the user removes it in its web console.
    with patch("aiohttp.ClientSession.post", side_effect=aiohttp.ClientConnectionError("down")):
        await hass.config_entries.async_remove(entry.entry_id)  # must not raise
    await settle(hass)
    assert not hass.config_entries.async_entries(DOMAIN)
    assert device.association is not None


async def test_the_removal_button_on_the_device_removes_the_device_from_home_assistant(
    hass: HomeAssistant, device: FakeDevice, entry
) -> None:
    await _setup(hass, entry)
    assert hass.config_entries.async_entries(DOMAIN)
    # "Remove association" in the device's web console: the device asks Home Assistant to delete it.
    await device.push("ha_dissociate", {})
    await _until(lambda: not hass.config_entries.async_entries(DOMAIN))
    await settle(hass)
    # ... which in turn tells the device, so the association ends on both sides.
    assert device.association is None
    assert device.dissociate_calls


async def test_an_association_removed_on_the_device_while_it_was_away_is_restored_by_home_assistant(
    hass: HomeAssistant, device: FakeDevice, entry
) -> None:
    """Home Assistant still has the device, so it still considers it associated: the removal is disregarded."""
    await _setup(hass, entry)
    iid = await instance_id.async_get(hass)
    device.association = None  # the user pressed "Remove association" there while Home Assistant was disconnected
    device._sync_link()
    await device.drop()  # and Home Assistant reconnects
    await _until(lambda: device.association is not None)
    assert device.association["instance_id"] == iid


async def test_firmware_without_associations_still_works(hass: HomeAssistant, device: FakeDevice, entry) -> None:
    device.ha_support = False
    await _setup(hass, entry)
    assert entry.state is ConfigEntryState.LOADED
    assert hass.states.get("light.kitchen") is not None


async def test_a_reconnect_does_not_enrol_again_when_nothing_changed(
    hass: HomeAssistant, device: FakeDevice, entry
) -> None:
    await _setup(hass, entry)
    before = list(device.hellos)
    await device.drop()
    await _until(lambda: len(device.hellos) > len(before))
    assert device.association is not None and entry.state is ConfigEntryState.LOADED
