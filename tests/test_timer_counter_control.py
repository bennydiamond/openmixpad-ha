"""Remote `timer` and `counter` control: exposure, icons, capabilities, validation, and service allowlist."""

from __future__ import annotations

from typing import Any
from unittest.mock import AsyncMock

from homeassistant.core import HomeAssistant, ServiceCall, State

from custom_components.openmixpad.const import SUPPORTED_CONTROLLABLE_DOMAINS, SUPPORTED_EXPOSED_DOMAINS
from custom_components.openmixpad.mdi import default_icon_for_entity
from custom_components.openmixpad.widget_sync import WidgetEntitySync, serialize_entity_state

TIMER = "timer.kitchen"
COUNTER = "counter.cycles"


class _Client:
    connected = True

    def __init__(self) -> None:
        self.results: list[tuple[str, bool, str]] = []

    async def async_send_action_result(self, req_id: str, ok: bool, error: str = "") -> None:
        self.results.append((req_id, ok, error))


def _ent(entity_id: str, state: str, attrs: dict[str, Any], *, controllable: bool = True) -> dict[str, Any]:
    st = State(entity_id, state, attrs)
    return serialize_entity_state(st, readonly_allowed=not controllable, controllable=controllable)


async def _act(
    hass: HomeAssistant,
    entity_id: str,
    domain: str,
    service: str,
    data: dict[str, Any] | None = None,
    *,
    listed: bool = True,
) -> list[tuple[str, bool, str]]:
    client = _Client()
    sync = WidgetEntitySync(hass, client, [], [entity_id] if listed else [])  # type: ignore[arg-type]
    await sync._async_handle_action(
        {
            "req_id": "r1",
            "entity_id": entity_id,
            "domain": domain,
            "service": service,
            "data": data or {},
        }
    )
    return client.results


def test_domains_exposed_and_controllable() -> None:
    assert "timer" in SUPPORTED_EXPOSED_DOMAINS
    assert "counter" in SUPPORTED_EXPOSED_DOMAINS
    assert "timer" in SUPPORTED_CONTROLLABLE_DOMAINS
    assert "counter" in SUPPORTED_CONTROLLABLE_DOMAINS


def test_default_icons() -> None:
    assert default_icon_for_entity(TIMER, None, "idle") == "mdi:timer-outline"
    assert default_icon_for_entity(TIMER, None, "active") == "mdi:timer-sand"
    assert default_icon_for_entity(TIMER, None, "paused") == "mdi:timer-pause-outline"
    assert default_icon_for_entity(COUNTER, None, "3") == "mdi:counter"


def test_timer_and_counter_capabilities() -> None:
    assert _ent(TIMER, "idle", {"duration": "0:05:00"})["capabilities"] == [
        "start",
        "pause",
        "cancel",
        "finish",
        "change",
    ]
    assert "capabilities" not in _ent(TIMER, "idle", {"duration": "0:05:00"}, controllable=False)

    assert _ent(COUNTER, "3", {"minimum": 0, "maximum": 10, "step": 1})["capabilities"] == [
        "increment",
        "decrement",
        "reset",
        "set_value",
    ]
    assert "capabilities" not in _ent(COUNTER, "3", {}, controllable=False)


async def test_timer_allowed_services_and_duration_validation(hass: HomeAssistant) -> None:
    calls: list[ServiceCall] = []
    for svc in ("start", "pause", "cancel", "finish", "change"):
        hass.services.async_register("timer", svc, AsyncMock(side_effect=calls.append))

    assert await _act(hass, TIMER, "timer", "start") == [("r1", True, "")]
    assert await _act(hass, TIMER, "timer", "start", {"duration": "00:05:00", "bogus": 1}) == [("r1", True, "")]
    assert calls[-1].data == {"entity_id": TIMER, "duration": "00:05:00"}

    assert await _act(hass, TIMER, "timer", "change", {"duration": "+00:01:00"}) == [("r1", True, "")]
    assert await _act(hass, TIMER, "timer", "change", {"duration": -60}) == [("r1", True, "")]
    assert await _act(hass, TIMER, "timer", "pause") == [("r1", True, "")]
    assert await _act(hass, TIMER, "timer", "cancel") == [("r1", True, "")]
    assert await _act(hass, TIMER, "timer", "finish") == [("r1", True, "")]

    res = await _act(hass, TIMER, "timer", "change", {})
    assert res[0][1] is False and "missing duration" in res[0][2]

    res = await _act(hass, TIMER, "timer", "start", {"duration": "-00:01:00"})
    assert res[0][1] is False and "invalid duration" in res[0][2]

    res = await _act(hass, TIMER, "timer", "reload")
    assert res[0][1] is False and "not allowed" in res[0][2]


async def test_counter_allowed_services_and_clamping(hass: HomeAssistant) -> None:
    hass.states.async_set(COUNTER, "4", {"minimum": 0, "maximum": 10, "step": 2})
    calls: list[ServiceCall] = []
    for svc in ("increment", "decrement", "reset", "set_value"):
        hass.services.async_register("counter", svc, AsyncMock(side_effect=calls.append))

    assert await _act(hass, COUNTER, "counter", "increment") == [("r1", True, "")]
    assert await _act(hass, COUNTER, "counter", "decrement") == [("r1", True, "")]
    assert await _act(hass, COUNTER, "counter", "reset") == [("r1", True, "")]
    assert await _act(hass, COUNTER, "counter", "set_value", {"value": 99, "extra": "x"}) == [("r1", True, "")]
    assert calls[-1].data == {"entity_id": COUNTER, "value": 10}

    assert await _act(hass, COUNTER, "counter", "set_value", {"value": -5}) == [("r1", True, "")]
    assert calls[-1].data == {"entity_id": COUNTER, "value": 0}

    res = await _act(hass, COUNTER, "counter", "set_value", {"value": True})
    assert res[0][1] is False and "invalid value" in res[0][2]

    res = await _act(hass, COUNTER, "counter", "set_value", {})
    assert res[0][1] is False and "missing value" in res[0][2]

    res = await _act(hass, COUNTER, "counter", "increment", listed=False)
    assert res[0][1] is False and "not in controllable_entities" in res[0][2]
