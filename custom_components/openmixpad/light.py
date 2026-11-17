"""Lights: the dimmer itself, and the touch screen's backlight."""

from __future__ import annotations

from typing import Any

from homeassistant.components.light import ATTR_BRIGHTNESS, ColorMode, LightEntity
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from . import MixpadConfigEntry
from .entity import MixpadEntity, is_switch_mode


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


class MixpadDisplayLight(_MixpadLight):
    _attr_translation_key = "display"
    _attr_entity_category = EntityCategory.CONFIG
    _group = "display"
    _command = "display"

    def __init__(self, client) -> None:
        super().__init__(client, "display")
