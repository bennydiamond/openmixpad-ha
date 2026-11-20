"""The rule that decides which sensor readings reach Home Assistant (reporting.py), then the sensors using it."""

from __future__ import annotations

import pytest
from homeassistant.core import HomeAssistant

from custom_components.openmixpad import reporting, sensor
from custom_components.openmixpad.reporting import Deadband, Reporter, deadband, intervals

from .conftest import FakeDevice, settle

POWER = Deadband(floor=0.02, relative=0.01)


def test_the_first_reading_is_reported() -> None:
    assert Reporter(POWER).offer(1.0, now=0, min_sec=0, max_sec=30)


def test_jitter_inside_the_deadband_waits_for_the_refresh_interval() -> None:
    r = Reporter(POWER)
    assert r.offer(1.00, 0, 0, 30)
    # It swings between 1.00 and 1.01 every 5 s: nothing is reported for 30 s ...
    for t, v in ((5, 1.01), (10, 1.00), (15, 1.01), (20, 1.00), (25, 1.01)):
        assert not r.offer(v, t, 0, 30), f"reported {v} at {t} s"
    # ... then the latest value goes out, however little it moved.
    assert r.offer(1.01, 30, 0, 30)
    assert r.reported == 1.01


def test_an_unchanged_value_is_never_reported_again() -> None:
    r = Reporter(POWER)
    assert r.offer(1.0, 0, 0, 30)
    assert not r.offer(1.0, 31, 0, 30)
    assert not r.offer(1.0, 3600, 0, 30)


def test_a_big_move_is_reported_at_once() -> None:
    r = Reporter(POWER)
    assert r.offer(1.0, 0, 0, 30)
    assert r.offer(1.5, 1, 0, 30)  # the bulb was brightened: no waiting
    assert r.reported == 1.5


def test_the_margin_grows_with_the_value() -> None:
    # 0.05 W is a real change at 1 W (margin 0.02 W) and noise at 100 W (margin 1 W).
    small = Reporter(POWER)
    small.offer(1.0, 0, 0, 30)
    assert small.offer(1.05, 1, 0, 30)
    big = Reporter(POWER)
    big.offer(100.0, 0, 0, 30)
    assert not big.offer(100.05, 1, 0, 30)
    assert not big.offer(100.9, 2, 0, 30)
    assert big.offer(101.0, 3, 0, 30)  # 1% of 100 W
    assert POWER.margin(100.0) == pytest.approx(1.0)
    assert POWER.margin(1.0) == 0.02  # the floor


def test_the_interval_counts_from_the_last_report_not_the_last_reading() -> None:
    r = Reporter(POWER)
    r.offer(1.0, 0, 0, 30)
    for t in range(5, 30, 5):
        r.offer(1.01, t, 0, 30)  # held back
    assert not r.offer(1.01, 29, 0, 30)
    assert r.offer(1.01, 30, 0, 30)


def test_going_away_and_coming_back_reports_the_first_reading() -> None:
    r = Reporter(POWER)
    r.offer(1.0, 0, 0, 30)
    r.reset()
    assert r.offer(1.0, 1, 0, 30)


def test_a_reading_that_disappears_is_reported_once() -> None:
    r = Reporter(POWER)
    r.offer(1.0, 0, 0, 30)
    assert r.offer(None, 1, 0, 30)
    assert not r.offer(None, 2, 0, 30)
    assert r.offer(1.0, 3, 0, 30)


def test_a_big_change_waits_for_the_minimum_interval_then_goes_out_with_the_latest_value() -> None:
    r = Reporter(POWER)
    assert r.offer(1.0, 0, 10, 30)
    assert not r.offer(5.0, 3, 10, 30)  # big, but only 3 s after the last report: held
    assert not r.offer(6.0, 9, 10, 30)  # still held, and the reading has moved on
    assert r.offer(6.0, 10, 10, 30)  # the minimum has passed: the latest value goes out
    assert r.reported == 6.0


def test_the_minimum_applies_to_small_changes_too_and_the_maximum_still_counts_from_the_last_report() -> None:
    r = Reporter(POWER)
    assert r.offer(1.0, 0, 10, 30)
    assert not r.offer(1.01, 20, 10, 30)  # past the minimum, but small and not yet 30 s
    assert r.offer(1.01, 30, 10, 30)  # the maximum, from the report at 0
    assert not r.offer(1.02, 31, 10, 30)  # 1 s after: inside the minimum
    assert r.offer(1.5, 40, 10, 30)  # big, and 10 s have passed
    assert not r.offer(1.51, 69, 10, 30)  # the window restarted at 40, so 70 is the deadline
    assert r.offer(1.51, 70, 10, 30)


def test_a_minimum_equal_to_the_maximum_reports_at_that_rate() -> None:
    r = Reporter(POWER)
    assert r.offer(1.0, 0, 20, 20)
    assert not r.offer(9.0, 19, 20, 20)  # even a big change waits
    assert r.offer(9.0, 20, 20, 20)
    assert not r.offer(9.01, 39, 20, 20)
    assert r.offer(9.01, 40, 20, 20)


def test_no_minimum_means_no_limit() -> None:
    r = Reporter(POWER)
    assert r.offer(1.0, 0, 0, 30)
    assert r.offer(2.0, 0.1, 0, 30)


def test_the_intervals_come_from_the_devices_config() -> None:
    cfg = {"config": {"homeassistant": {"power_min_sec": "10", "power_max_sec": "45", "energy_max_sec": "300"}}}
    assert intervals({}, "power") == (0, 30)  # firmware from before the settings: no minimum, 30 s
    assert intervals(cfg, "power") == (10, 45)
    assert intervals(cfg, "energy") == (0, 300)  # only the maximum is set
    assert intervals(cfg, "voltage") == (0, 30)
    bad = {"config": {"homeassistant": {"power_min_sec": "soon", "power_max_sec": "x"}}}
    assert intervals(bad, "power") == (0, 30)
    # A minimum above the maximum cannot be set on the device; should it arrive anyway the maximum wins.
    assert intervals({"config": {"homeassistant": {"power_min_sec": "50", "power_max_sec": "20"}}}, "power") == (20, 20)


def test_the_floor_comes_from_the_devices_config_and_the_percentage_stays_built_in() -> None:
    cfg = {"config": {"homeassistant": {"power_delta": "0.5", "voltage_delta": "1"}}}
    assert deadband({}, "power", POWER) == POWER  # firmware from before the setting
    # The device sets the floor; the percentage is the built-in one, not a setting.
    assert deadband(cfg, "power", POWER) == Deadband(floor=0.5, relative=0.01)
    assert deadband(cfg, "voltage", Deadband(floor=0.2, relative=0.005)) == Deadband(floor=1.0, relative=0.005)
    junk = {"config": {"homeassistant": {"power_delta": "lots"}}}
    assert deadband(junk, "power", POWER) == POWER
    # A percentage sent by older firmware is ignored.
    assert deadband({"config": {"homeassistant": {"power_delta_pct": "50"}}}, "power", POWER) == POWER
    # 0: every change counts (for a sensor with no built-in share)
    zero = {"config": {"homeassistant": {"wifi_signal_delta": "0"}}}
    assert deadband(zero, "wifi_signal", Deadband(floor=3.0)) == Deadband(floor=0.0, relative=0.0)


def test_the_minimum_delta_decides_what_is_reported_at_once() -> None:
    r = Reporter(POWER)
    r.offer(10.0, 0, 0, 30)
    # With the device's setting of a 2 W delta (and no percentage) a 1.5 W move waits, a 2 W move does not.
    two_watts = Deadband(floor=2.0)
    assert not r.offer(11.5, 1, 0, 30, two_watts)
    assert r.offer(12.0, 2, 0, 30, two_watts)
    # With 0 and 0 every change is reported at once.
    assert r.offer(12.001, 3, 0, 30, Deadband(floor=0.0))


def test_the_built_in_share_makes_the_threshold_follow_the_load() -> None:
    band = Deadband(floor=0.5, relative=0.10)
    assert band.margin(1.0) == 0.5  # the floor wins at a small value
    assert band.margin(100.0) == pytest.approx(10.0)  # the share wins at a large one
    r = Reporter(band)
    r.offer(100.0, 0, 0, 30)
    assert not r.offer(105.0, 1, 0, 30)
    assert r.offer(110.0, 2, 0, 30)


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

    await device.push("config", {"namespace": "homeassistant", "settings": {"power_max_sec": "10"}})
    clock[0] += 11
    await device.push("sensors", _frame(device, active_power_w=42.01))
    await settle(hass)
    assert hass.states.get(power).state == "42.01"  # 11 s is past a 10 s interval


async def test_sensors_without_a_deadband_follow_every_change(
    hass: HomeAssistant, device: FakeDevice, entry, clock
) -> None:
    await _setup(hass, entry)
    from homeassistant.helpers import entity_registry as er

    er.async_get(hass).async_update_entity("sensor.kitchen_conduction", disabled_by=None)
    await hass.config_entries.async_reload(entry.entry_id)
    await settle(hass)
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
    assert r.offer(10.0, 0, 0, 30)  # T
    assert r.offer(12.0, 10, 0, 30)  # T+10: big enough, reported at once; the window restarts here
    for t in (15, 20, 25, 30, 35, 39):  # T+30 is no longer the deadline, nor is anything before T+40
        assert not r.offer(12.01, t, 0, 30), f"reported at {t} s"
    assert r.offer(12.01, 40, 0, 30)  # T+40: the forced update
    assert r.reported == 12.01
    # and the window restarts again: the next tiny change waits until 40 + 30
    assert not r.offer(12.02, 41, 0, 30)
    assert not r.offer(12.02, 69, 0, 30)
    assert r.offer(12.02, 70, 0, 30)


def test_nothing_is_forced_when_the_value_has_not_changed() -> None:
    r = Reporter(POWER)
    r.offer(12.0, 0, 0, 30)
    assert not r.offer(12.0, 30, 0, 30)  # the interval is up, but there is nothing new to say


async def test_a_big_change_inside_the_minimum_interval_is_held_by_the_sensor(
    hass: HomeAssistant, device: FakeDevice, entry, clock
) -> None:
    await _setup(hass, entry)
    power = "sensor.kitchen_power"
    await device.push(
        "config", {"namespace": "homeassistant", "settings": {"power_min_sec": "10", "power_max_sec": "30"}}
    )

    clock[0] += 3
    await device.push("sensors", _frame(device, active_power_w=80.0))  # big, but 3 s after the first report
    await settle(hass)
    assert hass.states.get(power).state == "42"

    clock[0] += 8  # 11 s: the minimum has passed, and the next frame carries the same reading
    await device.push("sensors", _frame(device, active_power_w=80.0))
    await settle(hass)
    assert hass.states.get(power).state == "80.0"


async def test_the_minimum_delta_is_the_devices_setting_and_changes_live(
    hass: HomeAssistant, device: FakeDevice, entry, clock
) -> None:
    await _setup(hass, entry)
    power = "sensor.kitchen_power"

    await device.push("config", {"namespace": "homeassistant", "settings": {"power_delta": "5"}})
    await device.push("sensors", _frame(device, active_power_w=46.0))  # a 4 W move: under the 5 W delta, so held
    await settle(hass)
    assert hass.states.get(power).state == "42"

    await device.push("sensors", _frame(device, active_power_w=47.0))  # 5 W: reported at once
    await settle(hass)
    assert hass.states.get(power).state == "47.0"
