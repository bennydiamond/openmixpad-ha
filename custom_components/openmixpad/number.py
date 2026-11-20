"""Numbers: fade times, minimum level, button timing, night-mode level and timeout."""

from __future__ import annotations

from dataclasses import dataclass

from homeassistant.components.number import NumberEntity, NumberEntityDescription, NumberMode
from homeassistant.const import PERCENTAGE, EntityCategory, UnitOfTime
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from . import MixpadConfigEntry
from .entity import DIMMER_ONLY_KEYS, MixpadEntity, is_switch_mode, remove_dimmer_only


@dataclass(frozen=True, kw_only=True)
class MixpadNumberDescription(NumberEntityDescription):
    namespace: str
    setting: str


# Ranges are the ones the device validates (configd/daemon.go); the device refuses anything else.
NUMBERS: tuple[MixpadNumberDescription, ...] = (
    MixpadNumberDescription(
        key="fade_on",
        namespace="dimmer",
        setting="fade_on_ms",
        translation_key="fade_on",
        native_min_value=0,
        native_max_value=5000,
        native_step=50,
        native_unit_of_measurement=UnitOfTime.MILLISECONDS,
    ),
    MixpadNumberDescription(
        key="fade_out",
        namespace="dimmer",
        setting="fade_out_ms",
        translation_key="fade_out",
        native_min_value=0,
        native_max_value=5000,
        native_step=50,
        native_unit_of_measurement=UnitOfTime.MILLISECONDS,
    ),
    MixpadNumberDescription(
        key="min_on",
        namespace="dimmer",
        setting="min_on",
        translation_key="min_on",
        native_min_value=1,
        native_max_value=100,
        native_step=1,
        native_unit_of_measurement=PERCENTAGE,
    ),
    MixpadNumberDescription(
        key="double_press_brightness",
        namespace="dimmer",
        setting="double_press_brightness",
        translation_key="double_press_brightness",
        native_min_value=1,
        native_max_value=100,
        native_step=1,
        native_unit_of_measurement=PERCENTAGE,
    ),
    MixpadNumberDescription(
        key="click_timeout",
        namespace="button",
        setting="click_timeout_ms",
        translation_key="click_timeout",
        native_min_value=150,
        native_max_value=800,
        native_step=10,
        native_unit_of_measurement=UnitOfTime.MILLISECONDS,
    ),
    MixpadNumberDescription(
        key="hold_threshold",
        namespace="button",
        setting="hold_threshold_ms",
        translation_key="hold_threshold",
        native_min_value=250,
        native_max_value=1500,
        native_step=10,
        native_unit_of_measurement=UnitOfTime.MILLISECONDS,
    ),
    MixpadNumberDescription(
        key="night_brightness",
        namespace="display",
        setting="night_brightness",
        translation_key="night_brightness",
        native_min_value=1,
        native_max_value=100,
        native_step=1,
        native_unit_of_measurement=PERCENTAGE,
    ),
    MixpadNumberDescription(
        key="night_sleep_timeout",
        namespace="display",
        setting="night_sleep_timeout_sec",
        translation_key="night_sleep_timeout",
        native_min_value=1,
        native_max_value=3600,
        native_step=1,
        native_unit_of_measurement=UnitOfTime.SECONDS,
    ),
    MixpadNumberDescription(
        key="auto_home_timeout",
        namespace="display",
        setting="auto_home_timeout_sec",
        translation_key="auto_home_timeout",
        native_min_value=1,
        native_max_value=3600,
        native_step=1,
        native_unit_of_measurement=UnitOfTime.SECONDS,
    ),
)


async def async_setup_entry(
    hass: HomeAssistant, entry: MixpadConfigEntry, async_add_entities: AddConfigEntryEntitiesCallback
) -> None:
    client = entry.runtime_data
    descriptions = NUMBERS
    if is_switch_mode(client.state):  # fades and the minimum level mean nothing for a switch
        remove_dimmer_only(hass, "number", client, DIMMER_ONLY_KEYS)
        descriptions = tuple(d for d in NUMBERS if d.key not in DIMMER_ONLY_KEYS)
    async_add_entities(MixpadNumber(client, d) for d in descriptions)


class MixpadNumber(MixpadEntity, NumberEntity):
    entity_description: MixpadNumberDescription
    _attr_entity_category = EntityCategory.CONFIG
    _attr_mode = NumberMode.BOX

    def __init__(self, client, description: MixpadNumberDescription) -> None:
        super().__init__(client, description.key)
        self.entity_description = description

    @property
    def native_value(self) -> float | None:
        d = self.entity_description
        raw = self.client.config(d.namespace, d.setting)
        try:
            return float(raw) if raw not in (None, "") else None
        except ValueError:
            return None

    async def async_set_native_value(self, value: float) -> None:
        d = self.entity_description
        await self.client.async_set_config(d.namespace, **{d.setting: str(int(value))})
