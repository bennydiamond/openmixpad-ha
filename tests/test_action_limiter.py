"""How often a device may act on Home Assistant."""

from __future__ import annotations

import asyncio
import logging
from types import SimpleNamespace
from typing import Any

import pytest
from homeassistant.core import HomeAssistant, ServiceCall
from pytest_homeassistant_custom_component.common import async_mock_service

from custom_components.openmixpad import action_limiter
from custom_components.openmixpad.action_limiter import ActionLimiter
from custom_components.openmixpad.const import CONF_CONTROLLABLE_ENTITIES

from .conftest import FakeDevice, settle

LAMP = "light.lamp"


class Clock:
    """The event loop's clock and timers, moved by hand."""

    def __init__(self) -> None:
        self.now = 1000.0
        self.timers: list[tuple[float, Any, tuple]] = []

    def time(self) -> float:
        return self.now

    def call_at(self, when: float, func: Any, *args: Any) -> Any:
        timer = (when, func, args)
        self.timers.append(timer)
        clock = self

        class Handle:
            def cancel(self) -> None:
                clock.timers.remove(timer)

        return Handle()

    def advance(self, seconds: float) -> None:
        end = self.now + seconds
        while due := [t for t in self.timers if t[0] <= end]:
            timer = min(due, key=lambda t: t[0])
            self.timers.remove(timer)
            self.now = max(self.now, timer[0])
            timer[1](*timer[2])
        self.now = end


class Rig:
    def __init__(self, clock: Clock) -> None:
        self.clock = clock
        self.ran: list[tuple[float, dict]] = []
        self.replaced: list[dict] = []
        self.refused: list[dict] = []
        self.limiter = ActionLimiter(
            lambda p: self.ran.append((clock.now, p)), self.replaced.append, self.refused.append
        )

    def send(self, service: str, data: dict | None = None, entity_id: str = LAMP) -> None:
        self.limiter.submit(entity_id, service, frozenset(data or ()), {"service": service, "data": data or {}})

    @property
    def services(self) -> list[str]:
        return [p["service"] for _, p in self.ran]


@pytest.fixture
def rig(monkeypatch: pytest.MonkeyPatch) -> Rig:
    clock = Clock()
    monkeypatch.setattr(action_limiter, "asyncio", SimpleNamespace(get_running_loop=lambda: clock))
    monkeypatch.setattr(action_limiter, "MIN_INTERVAL", 0.2)
    return Rig(clock)


def test_a_single_tap_runs_at_once(rig: Rig) -> None:
    rig.send("toggle")
    assert [t for t, _ in rig.ran] == [1000.0]


def test_fast_taps_all_run_but_apart(rig: Rig) -> None:
    """Eight taps in a second, faster than a person usually taps: an even number leaves the lamp as it was."""
    for _ in range(8):
        rig.send("toggle")
        rig.clock.advance(0.125)
    rig.clock.advance(2)
    assert len(rig.ran) == 8
    times = [t for t, _ in rig.ran]
    assert all(b - a >= 0.2 - 1e-6 for a, b in zip(times, times[1:], strict=False))
    assert not rig.refused


def test_a_slider_ends_on_its_last_value(rig: Rig) -> None:
    for pct in range(1, 51):
        rig.send("turn_on", {"brightness_pct": pct})
        rig.clock.advance(0.02)
    rig.clock.advance(0.2)
    assert rig.ran[-1][1]["data"] == {"brightness_pct": 50}
    assert len(rig.ran) <= 7
    assert len(rig.ran) + len(rig.replaced) == 50


def test_different_settings_do_not_replace_each_other(rig: Rig) -> None:
    rig.send("toggle")
    rig.send("turn_on", {"brightness_pct": 10})
    rig.send("turn_on", {"color_temp_kelvin": 3000})
    rig.clock.advance(1)
    assert [p["data"] for _, p in rig.ran[1:]] == [{"brightness_pct": 10}, {"color_temp_kelvin": 3000}]


def test_a_held_volume_button_stops_with_the_finger(rig: Rig) -> None:
    for _ in range(30):
        rig.send("volume_up")
        rig.clock.advance(0.14)
    ran = len(rig.ran)
    rig.clock.advance(5)
    assert len(rig.ran) - ran <= 1
    assert not rig.refused


def test_entities_do_not_wait_for_each_other(rig: Rig) -> None:
    rig.send("toggle")
    rig.send("toggle", entity_id="light.other")
    assert len(rig.ran) == 2


def test_what_waits_is_bounded(rig: Rig) -> None:
    for _ in range(20):
        rig.send("toggle")
    rig.clock.advance(5)
    assert len(rig.ran) == 1 + action_limiter.MAX_WAITING
    assert len(rig.refused) == 20 - len(rig.ran)


def test_an_action_repeated_too_often_is_blocked_until_the_device_calms_down(
    rig: Rig, caplog: pytest.LogCaptureFixture
) -> None:
    with caplog.at_level(logging.WARNING):
        for _ in range(100):
            rig.send("toggle")
            rig.clock.advance(0.25)
    assert len(rig.ran) == action_limiter.MAX_PRESSES
    assert len([r for r in caplog.records if "more than 40 times" in r.getMessage()]) == 1
    rig.send("turn_off")  # another action still works
    assert rig.services[-1] == "turn_off"
    # Requests go on, so the block does too, long after the first ones left the window.
    for _ in range(200):
        rig.send("toggle")
        rig.clock.advance(0.25)
    assert rig.services.count("toggle") == action_limiter.MAX_PRESSES
    rig.clock.advance(action_limiter.WINDOW)
    rig.send("toggle")
    assert rig.services.count("toggle") == action_limiter.MAX_PRESSES + 1


def test_a_long_drag_is_not_blocked_but_an_endless_one_is(rig: Rig) -> None:
    for i in range(95):  # 19 s at the pace of the device's sliders
        rig.send("turn_on", {"brightness_pct": i})
        rig.clock.advance(0.2)
    assert not rig.refused
    for i in range(95):
        rig.send("turn_on", {"brightness_pct": i})
        rig.clock.advance(0.2)
    assert rig.refused


def test_stopping_forgets_what_waits(rig: Rig) -> None:
    rig.send("toggle")
    rig.send("toggle")
    rig.limiter.stop()
    rig.clock.advance(1)
    assert len(rig.ran) == 1
    assert not rig.clock.timers


async def _setup(hass: HomeAssistant, entry) -> list[ServiceCall]:
    hass.states.async_set("switch.fan", "on")
    entry.add_to_hass(hass)
    hass.config_entries.async_update_entry(entry, options={CONF_CONTROLLABLE_ENTITIES: ["switch.fan"]})
    assert await hass.config_entries.async_setup(entry.entry_id)
    await settle(hass)
    return async_mock_service(hass, "switch", "toggle")  # after the setup, which registers the real one


async def test_a_flood_from_the_device_reaches_home_assistant_slowly(
    hass: HomeAssistant, device: FakeDevice, entry, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(action_limiter, "MIN_INTERVAL", 0.05)
    calls = await _setup(hass, entry)
    for i in range(200):
        await device.push("ha_action", {"req_id": f"r{i}", "entity_id": "switch.fan", "service": "toggle"})
    await asyncio.sleep(0.6)
    await settle(hass)
    assert 1 <= len(calls) <= action_limiter.MAX_PRESSES
    assert len(calls) < 15
    assert await hass.config_entries.async_unload(entry.entry_id)


async def test_made_up_names_share_one_record(hass: HomeAssistant, device: FakeDevice, entry) -> None:
    calls = await _setup(hass, entry)
    for i in range(30):
        await device.push("ha_action", {"entity_id": f"switch.x{i}", "service": f"s{i}"})
        await device.push("ha_action", {"entity_id": "switch.fan", "service": f"s{i}"})
    await settle(hass)
    assert not calls
    limiter = entry.runtime_data.on_action_request.__self__._limiter
    assert set(limiter._requests) == {("", ""), ("switch.fan", "")}


async def test_notification_buttons_are_limited(
    hass: HomeAssistant, device: FakeDevice, entry, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    monkeypatch.setattr(action_limiter, "MIN_INTERVAL", 0.02)
    await _setup(hass, entry)
    events: list[dict[str, Any]] = []
    hass.bus.async_listen("openmixpad_notification_action", lambda e: events.append(e.data))

    # Three taps in a row on three notifications: all arrive, in order.
    for i in range(3):
        await device.push("ha_notification_action", {"tag": f"t{i}", "action": "ack", "severity": "normal"})
    await asyncio.sleep(0.1)
    await settle(hass)
    assert [e["tag"] for e in events] == ["t0", "t1", "t2"]

    # A flood under made-up names does not get around the limit, and does not keep the device from dismissing.
    for i in range(500):
        await device.push("ha_notification_action", {"tag": f"x{i}", "action": f"a{i}", "severity": "normal"})
    await asyncio.sleep(0.2)
    await settle(hass)
    assert len(events) <= action_limiter.MAX_PRESSES
    assert "press on its notifications more than" in caplog.text
    n = len(events)
    await device.push("ha_notification_action", {"tag": "smoke", "action": "dismiss", "severity": "critical"})
    await settle(hass)
    assert len(events) == n + 1
    assert hass.states.get("event.kitchen_notification").attributes["tag"] == "smoke"
