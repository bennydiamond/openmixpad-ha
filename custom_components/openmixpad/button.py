"""Button entities: wake the touch screen out of Night Mode sleep."""

from __future__ import annotations

from homeassistant.components.button import ButtonEntity
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from . import MixpadConfigEntry
from .entity import MixpadEntity


async def async_setup_entry(
    hass: HomeAssistant, entry: MixpadConfigEntry, async_add_entities: AddConfigEntryEntitiesCallback
) -> None:
    async_add_entities([MixpadWakeScreenButton(entry.runtime_data)])


class MixpadWakeScreenButton(MixpadEntity, ButtonEntity):
    """Wakes the MixPad LCD out of Night Mode sleep for its configured timeout."""

    _attr_translation_key = "wake_screen"

    def __init__(self, client) -> None:
        super().__init__(client, "wake_screen")

    async def async_press(self) -> None:
        await self.client.async_command(cmd="screen", command="wake")
