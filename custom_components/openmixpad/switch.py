"""Switches: night mode and the screen's behaviour around it, and the Bluetooth proxy."""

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
    namespace: str = "display"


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
    MixpadSwitchDescription(
        key="lcd_deghoster",
        setting="lcd_deghoster",
        translation_key="lcd_deghoster",
        icon="mdi:television-shimmer",
        entity_category=EntityCategory.CONFIG,
    ),
    # The setting, not the proxy's state: it stays available while the proxy cannot run (Wi-Fi setup). The proxy
    # itself is a separate ESPHome device (docs/architecture/ha_bluetooth_proxy_design.md section 8.2 in the firmware).
    MixpadSwitchDescription(
        key="bluetooth_proxy",
        namespace="bluetooth",
        setting="proxy_enabled",
        translation_key="bluetooth_proxy",
        icon="mdi:bluetooth",
        entity_category=EntityCategory.CONFIG,
    ),
    MixpadSwitchDescription(
        key="voice_satellite",
        namespace="voice",
        setting="enabled",
        translation_key="voice_satellite",
        icon="mdi:microphone",
        entity_category=EntityCategory.CONFIG,
    ),
)


async def async_setup_entry(
    hass: HomeAssistant, entry: MixpadConfigEntry, async_add_entities: AddConfigEntryEntitiesCallback
) -> None:
    client = entry.runtime_data
    # Firmware from before a namespace existed does not report it: its switches are not created.
    config = client.state.get("config", {})
    async_add_entities(MixpadSwitch(client, d) for d in SWITCHES if d.namespace == "display" or d.namespace in config)


class MixpadSwitch(MixpadEntity, SwitchEntity):
    entity_description: MixpadSwitchDescription

    def __init__(self, client, description: MixpadSwitchDescription) -> None:
        super().__init__(client, description.key)
        self.entity_description = description

    @property
    def is_on(self) -> bool | None:
        d = self.entity_description
        raw = self.client.config(d.namespace, d.setting)
        return None if raw not in ("true", "false") else raw == "true"

    async def async_turn_on(self, **kwargs: Any) -> None:
        d = self.entity_description
        await self.client.async_set_config(d.namespace, **{d.setting: "true"})

    async def async_turn_off(self, **kwargs: Any) -> None:
        d = self.entity_description
        await self.client.async_set_config(d.namespace, **{d.setting: "false"})
