"""Switches: night mode and the screen's behaviour around it."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from homeassistant.components.switch import SwitchEntity, SwitchEntityDescription
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from . import MixpadConfigEntry
from .entity import MixpadEntity


@dataclass(frozen=True, kw_only=True)
class MixpadSwitchDescription(SwitchEntityDescription):
    setting: str


SWITCHES: tuple[MixpadSwitchDescription, ...] = (
    MixpadSwitchDescription(
        key="night_mode",
        setting="night_mode_enabled",
        translation_key="night_mode",
        entity_category=EntityCategory.CONFIG,
    ),
    MixpadSwitchDescription(
        key="auto_brightness",
        setting="auto_brightness",
        translation_key="auto_brightness",
        entity_category=EntityCategory.CONFIG,
    ),
    MixpadSwitchDescription(
        key="night_screen_off",
        setting="night_screen_off",
        translation_key="night_screen_off",
        entity_category=EntityCategory.CONFIG,
    ),
    MixpadSwitchDescription(
        key="night_wake_on_button",
        setting="night_wake_on_button",
        translation_key="night_wake_on_button",
        entity_category=EntityCategory.CONFIG,
    ),
    MixpadSwitchDescription(
        key="auto_home",
        setting="auto_home_enabled",
        translation_key="auto_home",
        entity_category=EntityCategory.CONFIG,
    ),
)


async def async_setup_entry(
    hass: HomeAssistant, entry: MixpadConfigEntry, async_add_entities: AddConfigEntryEntitiesCallback
) -> None:
    async_add_entities(MixpadSwitch(entry.runtime_data, d) for d in SWITCHES)


class MixpadSwitch(MixpadEntity, SwitchEntity):
    entity_description: MixpadSwitchDescription

    def __init__(self, client, description: MixpadSwitchDescription) -> None:
        super().__init__(client, description.key)
        self.entity_description = description

    @property
    def is_on(self) -> bool | None:
        raw = self.client.config("display", self.entity_description.setting)
        return None if raw not in ("true", "false") else raw == "true"

    async def async_turn_on(self, **kwargs: Any) -> None:
        await self.client.async_set_config("display", **{self.entity_description.setting: "true"})

    async def async_turn_off(self, **kwargs: Any) -> None:
        await self.client.async_set_config("display", **{self.entity_description.setting: "false"})
