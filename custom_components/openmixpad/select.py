"""Selects: dimming curve and what the dimmer does when power returns."""

from __future__ import annotations

from homeassistant.components.select import SelectEntity
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from . import MixpadConfigEntry
from .entity import DIMMER_ONLY_KEYS, MixpadEntity, is_switch_mode, remove_dimmer_only

# pl7211.CurveNames in the firmware; the device refuses any other name.
CURVES = ["led_cutin", "logarithmic", "linear", "incandescent", "high_thresh", "scurve"]
POWER_ON = ["restore", "on", "off"]


async def async_setup_entry(
    hass: HomeAssistant, entry: MixpadConfigEntry, async_add_entities: AddConfigEntryEntitiesCallback
) -> None:
    client = entry.runtime_data
    if is_switch_mode(client.state):  # there is no curve to choose for a switch
        remove_dimmer_only(hass, "select", client, DIMMER_ONLY_KEYS)
        async_add_entities([MixpadPowerOnSelect(client)])
    else:
        async_add_entities([MixpadCurveSelect(client), MixpadPowerOnSelect(client)])


class MixpadCurveSelect(MixpadEntity, SelectEntity):
    _attr_entity_category = EntityCategory.CONFIG
    _attr_translation_key = "curve"
    _attr_options = CURVES

    def __init__(self, client) -> None:
        super().__init__(client, "curve")

    @property
    def current_option(self) -> str | None:
        value = self.client.state.get("dimmer", {}).get("curve")
        return value if value in CURVES else None

    async def async_select_option(self, option: str) -> None:
        # The `dimmer` command applies the curve to the hardware as well as saving it.
        await self.client.async_command(cmd="dimmer", curve=option)


class MixpadPowerOnSelect(MixpadEntity, SelectEntity):
    _attr_entity_category = EntityCategory.CONFIG
    _attr_translation_key = "power_on"
    _attr_options = POWER_ON

    def __init__(self, client) -> None:
        super().__init__(client, "power_on")

    @property
    def current_option(self) -> str | None:
        value = self.client.config("dimmer", "power_on")
        return value if value in POWER_ON else None

    async def async_select_option(self, option: str) -> None:
        await self.client.async_set_config("dimmer", power_on=option)
