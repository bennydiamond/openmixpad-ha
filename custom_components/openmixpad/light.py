"""Lights: the dimmer itself, and the touch screen's backlight."""

from __future__ import annotations

import logging
from typing import Any

from homeassistant.components.light import ATTR_BRIGHTNESS, ColorMode, LightEntity
from homeassistant.const import EntityCategory
from homeassistant.core import Event, HomeAssistant, callback
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.helpers.event import EventEntityRegistryUpdatedData, async_track_entity_registry_updated_event

from . import MixpadConfigEntry
from .api import MixpadError
from .entity import MixpadEntity, is_switch_mode
from .mdi import resolve_mdi_svg_path

_LOGGER = logging.getLogger(__name__)


async def async_setup_entry(
    hass: HomeAssistant, entry: MixpadConfigEntry, async_add_entities: AddConfigEntryEntitiesCallback
) -> None:
    client = entry.runtime_data
    async_add_entities([MixpadDimmerLight(client), MixpadDisplayLight(client)])


def _pct(brightness_255: int) -> int:
    """HA brightness (0..255) to the device's percentage, never 0 for a request to turn on."""
    return max(1, round(brightness_255 * 100 / 255))


class _MixpadLight(MixpadEntity, LightEntity):
    _attr_color_mode = ColorMode.BRIGHTNESS
    _attr_supported_color_modes = {ColorMode.BRIGHTNESS}
    _group: str
    _command: str

    @property
    def _data(self) -> dict[str, Any]:
        return self.client.state.get(self._group, {})

    @property
    def is_on(self) -> bool | None:
        state = self._data.get("state")
        return None if state is None else state == "ON"

    @property
    def brightness(self) -> int | None:
        value = self._data.get("brightness_255")
        if value is None and (pct := self._data.get("brightness_pct")) is not None:
            value = round(pct * 255 / 100)
        return value

    async def async_turn_on(self, **kwargs: Any) -> None:
        cmd: dict[str, Any] = {"state": "ON"}
        if ATTR_BRIGHTNESS in kwargs:
            cmd["brightness_pct"] = _pct(kwargs[ATTR_BRIGHTNESS])
        await self.client.async_command(cmd=self._command, **cmd)

    async def async_turn_off(self, **kwargs: Any) -> None:
        await self.client.async_command(cmd=self._command, state="OFF")


class MixpadDimmerLight(_MixpadLight):
    _attr_name = None  # the device's main entity takes the device's name
    _group = "dimmer"
    _command = "dimmer"

    # In switch mode the light is on or off at full brightness: declaring it on/off only makes Home Assistant show a
    # plain toggle instead of a slider that could do nothing (any level above 0 would just give 100%).
    @property
    def supported_color_modes(self) -> set[ColorMode]:
        return {ColorMode.ONOFF} if is_switch_mode(self.client.state) else {ColorMode.BRIGHTNESS}

    @property
    def color_mode(self) -> ColorMode:
        return ColorMode.ONOFF if is_switch_mode(self.client.state) else ColorMode.BRIGHTNESS

    def __init__(self, client) -> None:
        super().__init__(client, "dimmer")
        self._was_connected = client.connected
        self._last_pushed_icon: str | None = None

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        self.client.on_icon_request = self._on_icon_request
        self.async_on_remove(
            async_track_entity_registry_updated_event(self.hass, self.entity_id, self._on_registry_updated)
        )
        await self._async_sync_icon(force=True)

    async def async_will_remove_from_hass(self) -> None:
        if self.client.on_icon_request == self._on_icon_request:
            self.client.on_icon_request = None
        await super().async_will_remove_from_hass()

    @callback
    def _on_icon_request(self) -> None:
        self.hass.async_create_task(self._async_sync_icon(force=True, clear_if_empty=True))

    def _on_client_update(self) -> None:
        super()._on_client_update()
        connected = self.available
        if connected and not self._was_connected:
            self.hass.async_create_task(self._async_sync_icon(force=True))
        self._was_connected = connected

    @callback
    def _on_registry_updated(self, _event: Event[EventEntityRegistryUpdatedData]) -> None:
        self.hass.async_create_task(self._async_sync_icon(force=False))

    def _configured_icon(self) -> str:
        entry = er.async_get(self.hass).async_get(self.entity_id)
        if entry and entry.icon:
            return entry.icon.strip()
        state = self.hass.states.get(self.entity_id)
        if state:
            icon = state.attributes.get("icon")
            if isinstance(icon, str) and icon.strip():
                return icon.strip()
        return ""

    async def _async_sync_icon(self, *, force: bool, clear_if_empty: bool = False) -> None:
        if not self.available:
            return
        icon = self._configured_icon()
        if not force and icon == self._last_pushed_icon:
            return
        svg = resolve_mdi_svg_path(icon)
        target_icon = icon if svg else ""
        if not target_icon and not self._last_pushed_icon and force and not clear_if_empty:
            self._last_pushed_icon = ""
            return
        try:
            await self.client.async_command(
                cmd="config.set",
                namespace="dimmer",
                settings={"icon": target_icon, "icon_svg": svg},
            )
            self._last_pushed_icon = target_icon
        except MixpadError as err:
            _LOGGER.debug("MixPad %s: could not push light icon: %s", self.client.host, err)


class MixpadDisplayLight(_MixpadLight):
    _attr_translation_key = "display"
    _attr_entity_category = EntityCategory.CONFIG
    _group = "display"
    _command = "display"

    def __init__(self, client) -> None:
        super().__init__(client, "display")
