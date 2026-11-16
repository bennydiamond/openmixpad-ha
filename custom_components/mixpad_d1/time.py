"""Times: when night mode starts and ends."""

from __future__ import annotations

import datetime as dt

from homeassistant.components.time import TimeEntity
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from . import MixpadConfigEntry
from .entity import MixpadEntity


async def async_setup_entry(
    hass: HomeAssistant, entry: MixpadConfigEntry, async_add_entities: AddConfigEntryEntitiesCallback
) -> None:
    client = entry.runtime_data
    async_add_entities([MixpadTime(client, "night_start", "night_start"), MixpadTime(client, "night_end", "night_end")])


class MixpadTime(MixpadEntity, TimeEntity):
    _attr_entity_category = EntityCategory.CONFIG

    def __init__(self, client, key: str, setting: str) -> None:
        super().__init__(client, key)
        self._setting = setting
        self._attr_translation_key = key

    @property
    def native_value(self) -> dt.time | None:
        raw = self.client.config("display", self._setting)
        try:
            return dt.time.fromisoformat(raw) if raw else None
        except ValueError:
            return None

    async def async_set_value(self, value: dt.time) -> None:
        await self.client.async_set_config("display", **{self._setting: value.strftime("%H:%M")})
