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
    UnitOfInformation,
    UnitOfPower,
    UnitOfTemperature,
)
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from . import MixpadConfigEntry, reporting
from .entity import MixpadEntity
from .reporting import Deadband, Reporter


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
        entity_registry_enabled_default=False,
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
    MixpadSensorDescription(
        key="free_memory",
        translation_key="free_memory",
        group="system",
        field="mem_avail_mb",
        device_class=SensorDeviceClass.DATA_SIZE,
        state_class=MEASUREMENT,
        native_unit_of_measurement=UnitOfInformation.MEBIBYTES,
        icon="mdi:memory",
        entity_category=EntityCategory.DIAGNOSTIC,
        suggested_display_precision=0,
    ),
    MixpadSensorDescription(
        key="userdata_free_space",
        translation_key="userdata_free_space",
        group="system",
        field="disk_avail_mb",
        device_class=SensorDeviceClass.DATA_SIZE,
        state_class=MEASUREMENT,
        native_unit_of_measurement=UnitOfInformation.MEBIBYTES,
        icon="mdi:harddisk",
        entity_category=EntityCategory.DIAGNOSTIC,
        suggested_display_precision=0,
    ),
    MixpadSensorDescription(
        key="cpu_usage",
        translation_key="cpu_usage",
        group="system",
        field="cpu_usage_pct",
        state_class=MEASUREMENT,
        native_unit_of_measurement=PERCENTAGE,
        icon="mdi:cpu-64-bit",
        entity_category=EntityCategory.DIAGNOSTIC,
        suggested_display_precision=1,
    ),
    MixpadSensorDescription(
        key="load_avg_1m",
        translation_key="load_avg_1m",
        group="system",
        field="load_avg_1m",
        state_class=MEASUREMENT,
        icon="mdi:gauge",
        entity_category=EntityCategory.DIAGNOSTIC,
        suggested_display_precision=2,
    ),
    MixpadSensorDescription(
        key="load_avg_5m",
        translation_key="load_avg_5m",
        group="system",
        field="load_avg_5m",
        state_class=MEASUREMENT,
        icon="mdi:gauge",
        entity_category=EntityCategory.DIAGNOSTIC,
        suggested_display_precision=2,
    ),
    MixpadSensorDescription(
        key="load_avg_15m",
        translation_key="load_avg_15m",
        group="system",
        field="load_avg_15m",
        state_class=MEASUREMENT,
        icon="mdi:gauge",
        entity_category=EntityCategory.DIAGNOSTIC,
        suggested_display_precision=2,
    ),
    MixpadSensorDescription(
        key="active_notifications",
        translation_key="active_notifications",
        group="notifications",
        field="active",
        icon="mdi:bell-badge",
        entity_category=EntityCategory.DIAGNOSTIC,
    ),
    MixpadSensorDescription(
        key="critical_notifications",
        translation_key="critical_notifications",
        group="notifications",
        field="critical",
        icon="mdi:bell-alert",
        entity_category=EntityCategory.DIAGNOSTIC,
    ),
)


async def async_setup_entry(
    hass: HomeAssistant, entry: MixpadConfigEntry, async_add_entities: AddConfigEntryEntitiesCallback
) -> None:
    async_add_entities(MixpadSensor(entry.runtime_data, d) for d in SENSORS)


# How far a reading must move from the one last reported to be reported at once; a smaller change waits for the
# maximum interval (see reporting.py). The margin is the larger of the floor and a share of the value, so it follows
# the load. The share is built in; the floor is the device's `<sensor>_delta` setting, and the value here is only used
# when the device does not send one (it is the device's default, configd's haSensors). Sensors not listed (the
# conduction percentage follows the brightness) are reported on every change.
DEADBANDS: dict[str, Deadband] = {
    "power": Deadband(floor=0.02, relative=0.01),  # W: 0.02 W at a dimmed bulb, 1 W at 100 W
    "voltage": Deadband(floor=0.2, relative=0.005),  # V: the mains moves a few tenths from one sample to the next
    "current": Deadband(floor=0.005, relative=0.02),  # A: derived from power and voltage, so it jitters with them
    "energy_today": Deadband(floor=0.001),  # kWh: a watt-hour
    "energy_total": Deadband(floor=0.001),  # kWh
    "illuminance": Deadband(floor=1.0, relative=0.10),  # lx: the room's light changes by large factors
    "wifi_signal": Deadband(floor=3.0),  # dBm: it wanders by a few dB on its own
    "soc_temperature": Deadband(floor=1.0),  # degrees C
}


# The name each sensor goes by in the device's `homeassistant` settings (both energy sensors share one).
SETTINGS_NAME = {
    "power": "power",
    "voltage": "voltage",
    "current": "current",
    "energy_today": "energy",
    "energy_total": "energy",
    "illuminance": "illuminance",
    "wifi_signal": "wifi_signal",
    "soc_temperature": "soc_temperature",
}


class MixpadSensor(MixpadEntity, SensorEntity):
    entity_description: MixpadSensorDescription

    def __init__(self, client, description: MixpadSensorDescription) -> None:
        super().__init__(client, description.key)
        self.entity_description = description
        deadband = DEADBANDS.get(description.key)
        self._reporter = Reporter(deadband) if deadband else None
        self._reported: Any = None
        self._was_available: bool | None = None

    def _raw_value(self) -> Any:
        d = self.entity_description
        sensors = self.client.state.get("sensors", {})
        if d.group in sensors:
            return sensors[d.group].get(d.field)
        return self.client.state.get(d.group, {}).get(d.field)

    @property
    def native_value(self) -> Any:
        # What was last reported, not what the device last said: see reporting.py.
        return self._raw_value() if self._reporter is None else self._reported

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        if self._reporter is not None and self.available:
            self._offer()  # the first value is reported at once

    def _offer(self) -> bool:
        """Offer the device's latest reading to the reporting rule; True when it is to be reported."""
        raw = self._raw_value()
        value = float(raw) if isinstance(raw, int | float) else None
        name = SETTINGS_NAME[self.entity_description.key]
        lo, hi = reporting.intervals(self.client.state, name)
        band = reporting.deadband(self.client.state, name, DEADBANDS[self.entity_description.key])
        if self._reporter.offer(value, reporting.monotonic(), lo, hi, band):
            self._reported = raw if value is not None else None  # the device's own number, not a float copy
            return True
        return False

    def _on_client_update(self) -> None:
        if self._reporter is None:
            super()._on_client_update()
            return
        available = self.available
        if not available:
            # Gone: forget what was reported, so the first reading after the device is back is reported.
            self._reporter.reset()
            self._reported = None
            changed = False
        else:
            changed = self._offer()
        if changed or available != self._was_available:
            self._was_available = available
            self.async_write_ha_state()
