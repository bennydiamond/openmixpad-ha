"""Sensors: electrical measurements, light level, temperatures and Wi-Fi."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
    SensorEntityDescription,
    SensorStateClass,
)
from homeassistant.const import (
    PERCENTAGE,
    SIGNAL_STRENGTH_DECIBELS_MILLIWATT,
    EntityCategory,
    UnitOfElectricCurrent,
    UnitOfElectricPotential,
    UnitOfEnergy,
    UnitOfPower,
    UnitOfTemperature,
)
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from . import MixpadConfigEntry
from .entity import MixpadEntity


@dataclass(frozen=True, kw_only=True)
class MixpadSensorDescription(SensorEntityDescription):
    group: str
    field: str


MEASUREMENT = SensorStateClass.MEASUREMENT

SENSORS: tuple[MixpadSensorDescription, ...] = (
    MixpadSensorDescription(
        key="voltage",
        group="power_meter",
        field="voltage_v",
        device_class=SensorDeviceClass.VOLTAGE,
        state_class=MEASUREMENT,
        native_unit_of_measurement=UnitOfElectricPotential.VOLT,
        suggested_display_precision=1,
    ),
    MixpadSensorDescription(
        key="power",
        group="power_meter",
        field="active_power_w",
        device_class=SensorDeviceClass.POWER,
        state_class=MEASUREMENT,
        native_unit_of_measurement=UnitOfPower.WATT,
        suggested_display_precision=2,
    ),
    MixpadSensorDescription(
        key="current",
        group="power_meter",
        field="estimated_current_a",
        device_class=SensorDeviceClass.CURRENT,
        state_class=MEASUREMENT,
        native_unit_of_measurement=UnitOfElectricCurrent.AMPERE,
        suggested_display_precision=2,
    ),
    MixpadSensorDescription(
        key="energy_today",
        translation_key="energy_today",
        group="power_meter",
        field="energy_today_kwh",
        device_class=SensorDeviceClass.ENERGY,
        state_class=SensorStateClass.TOTAL_INCREASING,
        native_unit_of_measurement=UnitOfEnergy.KILO_WATT_HOUR,
        suggested_display_precision=3,
    ),
    MixpadSensorDescription(
        key="energy_total",
        translation_key="energy_total",
        group="power_meter",
        field="energy_total_kwh",
        device_class=SensorDeviceClass.ENERGY,
        state_class=SensorStateClass.TOTAL_INCREASING,
        native_unit_of_measurement=UnitOfEnergy.KILO_WATT_HOUR,
        suggested_display_precision=2,
    ),
    MixpadSensorDescription(
        key="conduction",
        translation_key="conduction",
        group="power_meter",
        field="conduction_pct",
        state_class=MEASUREMENT,
        native_unit_of_measurement=PERCENTAGE,
        entity_category=EntityCategory.DIAGNOSTIC,
        suggested_display_precision=0,
    ),
    MixpadSensorDescription(
        key="illuminance",
        group="ambient_light",
        field="illuminance_lux",
        device_class=SensorDeviceClass.ILLUMINANCE,
        state_class=MEASUREMENT,
        native_unit_of_measurement="lx",
        suggested_display_precision=1,
    ),
    MixpadSensorDescription(
        key="soc_temperature",
        translation_key="soc_temperature",
        group="thermal",
        field="soc_temp_c",
        device_class=SensorDeviceClass.TEMPERATURE,
        state_class=MEASUREMENT,
        native_unit_of_measurement=UnitOfTemperature.CELSIUS,
        entity_category=EntityCategory.DIAGNOSTIC,
        suggested_display_precision=1,
    ),
    MixpadSensorDescription(
        key="wifi_signal",
        group="system",
        field="wifi_rssi_dbm",
        device_class=SensorDeviceClass.SIGNAL_STRENGTH,
        state_class=MEASUREMENT,
        native_unit_of_measurement=SIGNAL_STRENGTH_DECIBELS_MILLIWATT,
        entity_category=EntityCategory.DIAGNOSTIC,
        entity_registry_enabled_default=False,
    ),
)


async def async_setup_entry(
    hass: HomeAssistant, entry: MixpadConfigEntry, async_add_entities: AddConfigEntryEntitiesCallback
) -> None:
    async_add_entities(MixpadSensor(entry.runtime_data, d) for d in SENSORS)


class MixpadSensor(MixpadEntity, SensorEntity):
    entity_description: MixpadSensorDescription

    def __init__(self, client, description: MixpadSensorDescription) -> None:
        super().__init__(client, description.key)
        self.entity_description = description

    @property
    def native_value(self) -> Any:
        d = self.entity_description
        return self.client.state.get("sensors", {}).get(d.group, {}).get(d.field)
