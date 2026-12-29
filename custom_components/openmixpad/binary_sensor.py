"""Binary sensors: output, fault, button and microphone privacy latch."""

from __future__ import annotations

from dataclasses import dataclass

from homeassistant.components.binary_sensor import (
    BinarySensorDeviceClass,
    BinarySensorEntity,
    BinarySensorEntityDescription,
)
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from . import MixpadConfigEntry
from .entity import MixpadEntity


@dataclass(frozen=True, kw_only=True)
class MixpadBinaryDescription(BinarySensorEntityDescription):
    # Path inside the `sensors` frame: ("power_meter", "relay_closed"), or ("mic_hardware_muted",).
    path: tuple[str, ...]


BINARY_SENSORS: tuple[MixpadBinaryDescription, ...] = (
    MixpadBinaryDescription(
        key="relay",
        path=("power_meter", "relay_closed"),
        translation_key="relay",
        device_class=BinarySensorDeviceClass.POWER,
        entity_category=EntityCategory.DIAGNOSTIC,
        entity_registry_enabled_default=False,
    ),
    MixpadBinaryDescription(
        key="fault",
        path=("power_meter", "fault_active"),
        translation_key="fault",
        device_class=BinarySensorDeviceClass.PROBLEM,
        entity_category=EntityCategory.DIAGNOSTIC,
    ),
    MixpadBinaryDescription(
        key="button_pressed",
        path=("button", "pressed"),
        entity_registry_enabled_default=False,
        translation_key="button_pressed",
    ),
    MixpadBinaryDescription(
        key="mic_muted",
        path=("mic_hardware_muted",),
        entity_category=EntityCategory.DIAGNOSTIC,
        translation_key="mic_muted",
    ),
)


async def async_setup_entry(
    hass: HomeAssistant, entry: MixpadConfigEntry, async_add_entities: AddConfigEntryEntitiesCallback
) -> None:
    async_add_entities(MixpadBinarySensor(entry.runtime_data, d) for d in BINARY_SENSORS)


class MixpadBinarySensor(MixpadEntity, BinarySensorEntity):
    entity_description: MixpadBinaryDescription

    def __init__(self, client, description: MixpadBinaryDescription) -> None:
        super().__init__(client, description.key)
        self.entity_description = description

    @property
    def is_on(self) -> bool | None:
        value = self.client.state.get("sensors", {})
        for part in self.entity_description.path:
            value = value.get(part) if isinstance(value, dict) else None
        return value if isinstance(value, bool) else None
