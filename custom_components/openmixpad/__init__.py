"""The OpenMixPad integration: the dimmer's light, sensors and a subset of its settings."""

from __future__ import annotations

import logging

import aiohttp
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import CONF_HOST, CONF_PASSWORD, CONF_PORT, CONF_USERNAME, Platform
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ConfigEntryError, ConfigEntryNotReady
from homeassistant.helpers import instance_id
from homeassistant.helpers.aiohttp_client import async_get_clientsession

from .api import MixpadAssociationError, MixpadClient, MixpadError
from .const import FIRST_STATE_TIMEOUT
from .entity import dimmer_mode
from .widget_sync import WidgetEntitySync

PLATFORMS = [
    Platform.BINARY_SENSOR,
    Platform.BUTTON,
    Platform.EVENT,
    Platform.LIGHT,
    Platform.MEDIA_PLAYER,
    Platform.NUMBER,
    Platform.SELECT,
    Platform.SENSOR,
    Platform.SWITCH,
    Platform.TIME,
]

_LOGGER = logging.getLogger(__name__)

type MixpadConfigEntry = ConfigEntry[MixpadClient]


def auth_from(data: dict) -> dict[str, str] | None:
    """The Basic auth header for the device's web console, if the user gave credentials."""
    if data.get(CONF_USERNAME):
        return {"Authorization": aiohttp.encode_basic_auth(data[CONF_USERNAME], data.get(CONF_PASSWORD, ""))}
    return None


async def async_setup_entry(hass: HomeAssistant, entry: MixpadConfigEntry) -> bool:
    # The device is associated with this Home Assistant by its installation id, which does not change when the
    # instance is renamed or moved.
    client = MixpadClient(
        async_get_clientsession(hass),
        entry.data[CONF_HOST],
        entry.data[CONF_PORT],
        auth_from(entry.data),
        instance_id=await instance_id.async_get(hass),
        instance_name=hass.config.location_name,
    )
    try:
        await client.async_start(FIRST_STATE_TIMEOUT)
    except MixpadAssociationError as err:
        raise ConfigEntryError(
            f"The device at {entry.data[CONF_HOST]} is associated with another Home Assistant ({err}). "
            "Remove the association in the device's web console (Home Assistant), then reload this entry."
        ) from err
    except MixpadError as err:
        raise ConfigEntryNotReady(f"MixPad at {entry.data[CONF_HOST]} not reachable: {err}") from err
    entry.runtime_data = client

    # "Remove association" in the device's web console: Home Assistant deletes the device, which tells it back.
    client.on_dissociate_request = lambda: hass.async_create_task(hass.config_entries.async_remove(entry.entry_id))
    widget_sync = WidgetEntitySync(hass, client)
    widget_sync.start()
    entry.async_on_unload(widget_sync.stop)
    entry.async_on_unload(client.async_stop)
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)

    # Which entities exist depends on the mode (see entity.DIMMER_ONLY_KEYS): when the device goes from dimmer to
    # switch mode or back, the entry reloads and the platforms set up again for the new mode.
    mode_at_setup = dimmer_mode(client.state)
    reloading = False

    def _mode_changed() -> None:
        nonlocal reloading
        if not reloading and dimmer_mode(client.state) != mode_at_setup:
            reloading = True
            hass.config_entries.async_schedule_reload(entry.entry_id)

    entry.async_on_unload(client.add_listener(_mode_changed))
    return True


async def async_unload_entry(hass: HomeAssistant, entry: MixpadConfigEntry) -> bool:
    return await hass.config_entries.async_unload_platforms(entry, PLATFORMS)


async def async_remove_entry(hass: HomeAssistant, entry: MixpadConfigEntry) -> None:
    """The device was removed from Home Assistant: tell it, so it no longer shows itself as associated.

    Best effort: a device that is off cannot be told, and keeps the association until the user removes it in its web
    console (which warns that Home Assistant is not connected, and lets the user insist).
    """
    host, port = entry.data[CONF_HOST], entry.data[CONF_PORT]
    try:
        async with async_get_clientsession(hass).post(
            f"http://{host}:{port}/api/ha/dissociate",
            json={"instance_id": await instance_id.async_get(hass)},
            headers=auth_from(entry.data),
            timeout=aiohttp.ClientTimeout(total=8),
        ) as resp:
            if resp.status not in (200, 409):  # 409: it is associated with a different Home Assistant now
                _LOGGER.warning(
                    "The device at %s did not accept the removal of its association (HTTP %s)", host, resp.status
                )
    except (aiohttp.ClientError, TimeoutError) as err:
        _LOGGER.warning(
            "Could not tell the device at %s that it was removed (%s): it still shows itself as associated; "
            "remove the association in its web console",
            host,
            err,
        )


async def async_remove_config_entry_device(hass: HomeAssistant, entry: MixpadConfigEntry, device_entry) -> bool:
    """Deleting the device in Home Assistant deletes the integration's entry (one entry is one device), which tells the
    device that it is no longer associated."""
    hass.async_create_task(hass.config_entries.async_remove(entry.entry_id))
    return True
