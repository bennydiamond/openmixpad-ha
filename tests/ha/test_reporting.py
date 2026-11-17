"""The rule that decides which sensor readings reach Home Assistant (reporting.py), then the sensors using it."""

from __future__ import annotations

import pytest
from homeassistant.core import HomeAssistant

from custom_components.mixpad_d1 import reporting, sensor
from custom_components.mixpad_d1.reporting import Deadband, Reporter, refresh_seconds

from .conftest import FakeDevice, settle

POWER = Deadband(floor=0.02, relative=0.01)


def test_the_first_reading_is_reported() -> None:
    assert Reporter(POWER).offer(1.0, now=0, refresh_sec=30)


def test_jitter_inside_the_deadband_waits_for_the_refresh_interval() -> None:
    r = Reporter(POWER)
    assert r.offer(1.00, 0, 30)
    # It swings between 1.00 and 1.01 every 5 s: nothing is reported for 30 s ...
    for t, v in ((5, 1.01), (10, 1.00), (15, 1.01), (20, 1.00), (25, 1.01)):
        assert not r.offer(v, t, 30), f"reported {v} at {t} s"
    # ... then the latest value goes out, however little it moved.
    assert r.offer(1.01, 30, 30)
    assert r.reported == 1.01


def test_an_unchanged_value_is_never_reported_again() -> None:
    r = Reporter(POWER)
    assert r.offer(1.0, 0, 30)
    assert not r.offer(1.0, 31, 30)
    assert not r.offer(1.0, 3600, 30)


def test_a_big_move_is_reported_at_once() -> None:
    r = Reporter(POWER)
    assert r.offer(1.0, 0, 30)
    assert r.offer(1.5, 1, 30)  # the bulb was brightened: no waiting
    assert r.reported == 1.5


def test_the_margin_grows_with_the_value() -> None:
    # 0.05 W is a real change at 1 W (margin 0.02 W) and noise at 100 W (margin 1 W).
    small = Reporter(POWER)
    small.offer(1.0, 0, 30)
    assert small.offer(1.05, 1, 30)
    big = Reporter(POWER)
    big.offer(100.0, 0, 30)
    assert not big.offer(100.05, 1, 30)
    assert not big.offer(100.9, 2, 30)
    assert big.offer(101.0, 3, 30)  # 1% of 100 W
    assert POWER.margin(100.0) == pytest.approx(1.0)
    assert POWER.margin(1.0) == 0.02  # the floor


def test_the_interval_counts_from_the_last_report_not_the_last_reading() -> None:
    r = Reporter(POWER)
    r.offer(1.0, 0, 30)
    for t in range(5, 30, 5):
        r.offer(1.01, t, 30)  # held back
    assert not r.offer(1.01, 29, 30)
    assert r.offer(1.01, 30, 30)


def test_going_away_and_coming_back_reports_the_first_reading() -> None:
    r = Reporter(POWER)
    r.offer(1.0, 0, 30)
    r.reset()
    assert r.offer(1.0, 1, 30)


def test_a_reading_that_disappears_is_reported_once() -> None:
    r = Reporter(POWER)
    r.offer(1.0, 0, 30)
    assert r.offer(None, 1, 30)
    assert not r.offer(None, 2, 30)
    assert r.offer(1.0, 3, 30)


def test_the_interval_comes_from_the_devices_config() -> None:
    assert refresh_seconds({}) == 30
    assert refresh_seconds({"config": {"homeassistant": {"sensor_refresh_sec": "10"}}}) == 10
    assert refresh_seconds({"config": {"homeassistant": {"sensor_refresh_sec": "soon"}}}) == 30


# -- the sensors ---------------------------------------------------------------------------------------------------


@pytest.fixture
def clock(monkeypatch):
    now = [1000.0]
    monkeypatch.setattr(reporting, "monotonic", lambda: now[0])
    return now


async def _setup(hass: HomeAssistant, entry) -> None:
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await settle(hass)


def _frame(device: FakeDevice, **power_meter) -> dict:
    sensors = device.state["sensors"]
    return {**sensors, "power_meter": {**sensors["power_meter"], **power_meter}}


async def test_power_jitter_is_held_back_then_delivered(hass: HomeAssistant, device: FakeDevice, entry, clock) -> None:
    await _setup(hass, entry)
    power = "sensor.kitchen_power"
    assert hass.states.get(power).state == "42"

    # The reading wanders by a hundredth, every 5 s (the device's sensors frame): no new state for 30 s.
    states = []
    for _ in range(5):
        clock[0] += 5
        await device.push("sensors", _frame(device, active_power_w=42.01))
        await device.push("sensors", _frame(device, active_power_w=42.00))
        await settle(hass)
        states.append(hass.states.get(power).state)
    assert states == ["42"] * 5

    clock[0] += 10  # 35 s since it was reported
    await device.push("sensors", _frame(device, active_power_w=42.01))
    await settle(hass)
    assert hass.states.get(power).state == "42.01"  # delivered, though it moved by 0.01 W

    # A real change goes through at once.
    await device.push("sensors", _frame(device, active_power_w=60.0))
    await settle(hass)
    assert hass.states.get(power).state == "60.0"


async def test_the_interval_is_the_devices_setting_and_changes_live(
    hass: HomeAssistant, device: FakeDevice, entry, clock
) -> None:
    await _setup(hass, entry)
    power = "sensor.kitchen_power"

    await device.push("config", {"namespace": "homeassistant", "settings": {"sensor_refresh_sec": "10"}})
    clock[0] += 11
    await device.push("sensors", _frame(device, active_power_w=42.01))
    await settle(hass)
    assert hass.states.get(power).state == "42.01"  # 11 s is past a 10 s interval


async def test_sensors_without_a_deadband_follow_every_change(
    hass: HomeAssistant, device: FakeDevice, entry, clock
) -> None:
    await _setup(hass, entry)
    assert sensor.DEADBANDS.get("conduction") is None
    await device.push("sensors", _frame(device, conduction_pct=76.0))
    await settle(hass)
    assert hass.states.get("sensor.kitchen_conduction").state == "76.0"


async def test_every_sensor_named_by_the_user_has_a_deadband() -> None:
    assert set(sensor.DEADBANDS) == {
        "power",
        "voltage",
        "current",
        "energy_today",
        "energy_total",
        "illuminance",
        "wifi_signal",
        "soc_temperature",
    }


async def test_reconnecting_reports_the_current_value_at_once(
    hass: HomeAssistant, device: FakeDevice, entry, clock
) -> None:
    from homeassistant.const import STATE_UNAVAILABLE

    await _setup(hass, entry)
    device.state["sensors"]["power_meter"]["active_power_w"] = 42.01  # inside the deadband, and only 0 s later
    await device.drop()
    await hass.async_block_till_done()
    import asyncio

    async with asyncio.timeout(3):
        while hass.states.get("sensor.kitchen_power").state != "42.01":
            await asyncio.sleep(0.05)
    assert hass.states.get("sensor.kitchen_power").state != STATE_UNAVAILABLE


def test_the_interval_is_a_moving_window_that_restarts_at_every_report() -> None:
    """A change big enough to report at T and at T+10, then only tiny ones: with a 30 s interval the forced update
    comes at T+40 (30 s after the last report), not at T+30 (30 s after the first)."""
    r = Reporter(POWER)
    assert r.offer(10.0, 0, 30)  # T
    assert r.offer(12.0, 10, 30)  # T+10: big enough, reported at once; the window restarts here
    for t in (15, 20, 25, 30, 35, 39):  # T+30 is no longer the deadline, nor is anything before T+40
        assert not r.offer(12.01, t, 30), f"reported at {t} s"
    assert r.offer(12.01, 40, 30)  # T+40: the forced update
    assert r.reported == 12.01
    # and the window restarts again: the next tiny change waits until 40 + 30
    assert not r.offer(12.02, 41, 30)
    assert not r.offer(12.02, 69, 30)
    assert r.offer(12.02, 70, 30)


def test_nothing_is_forced_when_the_value_has_not_changed() -> None:
    r = Reporter(POWER)
    r.offer(12.0, 0, 30)
    assert not r.offer(12.0, 30, 30)  # the interval is up, but there is nothing new to say
