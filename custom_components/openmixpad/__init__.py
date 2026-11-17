"""The OpenMixPad integration: the dimmer's light, sensors and a subset of its settings."""

from __future__ import annotations

import aiohttp
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import CONF_HOST, CONF_PASSWORD, CONF_PORT, CONF_USERNAME, Platform
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ConfigEntryNotReady
from homeassistant.helpers.aiohttp_client import async_get_clientsession

from .api import MixpadClient, MixpadError
from .const import FIRST_STATE_TIMEOUT
from .entity import dimmer_mode

PLATFORMS = [
    Platform.BINARY_SENSOR,
    Platform.EVENT,
    Platform.LIGHT,
    Platform.NUMBER,
    Platform.SELECT,
    Platform.SENSOR,
    Platform.SWITCH,
    Platform.TIME,
]

type MixpadConfigEntry = ConfigEntry[MixpadClient]


def auth_from(data: dict) -> dict[str, str] | None:
    """The Basic auth header for the device's web console, if the user gave credentials."""
    if data.get(CONF_USERNAME):
        return {"Authorization": aiohttp.encode_basic_auth(data[CONF_USERNAME], data.get(CONF_PASSWORD, ""))}
    return None


async def async_setup_entry(hass: HomeAssistant, entry: MixpadConfigEntry) -> bool:
    client = MixpadClient(
        async_get_clientsession(hass),
        entry.data[CONF_HOST],
        entry.data[CONF_PORT],
        auth_from(entry.data),
    )
    try:
        await client.async_start(FIRST_STATE_TIMEOUT)
    except MixpadError as err:
        raise ConfigEntryNotReady(f"MixPad at {entry.data[CONF_HOST]} not reachable: {err}") from err
    entry.runtime_data = client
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
