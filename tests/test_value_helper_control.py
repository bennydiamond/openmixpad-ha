"""Remote value & helper control: number, select, date, time, datetime, input_*, and read-only text."""

from __future__ import annotations

from typing import Any
from unittest.mock import AsyncMock

from homeassistant.core import HomeAssistant, ServiceCall, State

from custom_components.openmixpad.widget_sync import WidgetEntitySync, serialize_entity_state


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
) -> list[tuple[str, bool, str]]:
    client = _Client()
    sync = WidgetEntitySync(hass, client, [], [entity_id])  # type: ignore[arg-type]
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


def test_capabilities_and_select_options_forwarding() -> None:
    assert _ent("number.level", "50", {"min": 0, "max": 100})["capabilities"] == ["set_value"]
    assert _ent("input_number.temp", "21", {"min": 10, "max": 30})["capabilities"] == ["set_value"]

    sel = _ent("input_select.mode", "Auto", {"options": ["Auto", "Eco", "Boost"]})
    assert sel["capabilities"] == ["select_option"]
    assert sel["attributes"]["options"] == ["Auto", "Eco", "Boost"]
    assert "options" not in _ent("input_select.mode", "Auto", {"options": ["Auto"]}, controllable=False)["attributes"]

    assert _ent("date.holiday", "2026-12-25", {})["capabilities"] == ["set_date"]
    assert _ent("time.wake", "07:30:00", {})["capabilities"] == ["set_time"]
    assert _ent("datetime.event", "2026-12-25T18:00:00", {})["capabilities"] == ["set_date", "set_time"]
    assert _ent("input_datetime.only_date", "2026-12-25", {"has_date": True, "has_time": False})["capabilities"] == [
        "set_date"
    ]
    assert _ent("input_datetime.only_time", "07:30:00", {"has_date": False, "has_time": True})["capabilities"] == [
        "set_time"
    ]
    assert _ent("input_datetime.both", "2026-12-25 07:30:00", {"has_date": True, "has_time": True})["capabilities"] == [
        "set_date",
        "set_time",
    ]

    # text / input_text stay read-only
    assert "capabilities" not in _ent("text.note", "hi", {})
    assert "capabilities" not in _ent("input_text.note", "hi", {})


async def test_number_and_select_validation(hass: HomeAssistant) -> None:
    hass.states.async_set("input_number.temp", "20", {"min": 10, "max": 30, "step": 0.5})
    hass.states.async_set("input_select.mode", "Auto", {"options": ["Auto", "Eco"]})

    calls: list[ServiceCall] = []
    hass.services.async_register("input_number", "set_value", AsyncMock(side_effect=calls.append))
    hass.services.async_register("input_select", "select_option", AsyncMock(side_effect=calls.append))

    assert await _act(hass, "input_number.temp", "input_number", "set_value", {"value": 22.5}) == [("r1", True, "")]
    assert calls[-1].data == {"entity_id": "input_number.temp", "value": 22.5}

    res = await _act(hass, "input_number.temp", "input_number", "set_value", {"value": 50})
    assert res[0][1] is False and "above max" in res[0][2]

    res = await _act(hass, "input_number.temp", "input_number", "set_value", {"value": 5})
    assert res[0][1] is False and "below min" in res[0][2]

    assert await _act(hass, "input_select.mode", "input_select", "select_option", {"option": "Eco"}) == [
        ("r1", True, "")
    ]
    res = await _act(hass, "input_select.mode", "input_select", "select_option", {"option": "Invalid"})
    assert res[0][1] is False and "options" in res[0][2]

    # text / input_text rejected
    res = await _act(hass, "input_text.note", "input_text", "set_value", {"value": "abc"})
    assert res[0][1] is False and "not in controllable_entities" in res[0][2]


async def test_date_time_datetime_validation(hass: HomeAssistant) -> None:
    hass.states.async_set("input_datetime.only_date", "2026-12-03", {"has_date": True, "has_time": False})
    hass.states.async_set("input_datetime.both", "2026-12-03 18:00:00", {"has_date": True, "has_time": True})

    calls: list[ServiceCall] = []
    hass.services.async_register("date", "set_value", AsyncMock(side_effect=calls.append))
    hass.services.async_register("time", "set_value", AsyncMock(side_effect=calls.append))
    hass.services.async_register("datetime", "set_value", AsyncMock(side_effect=calls.append))
    hass.services.async_register("input_datetime", "set_datetime", AsyncMock(side_effect=calls.append))

    assert await _act(hass, "date.holiday", "date", "set_value", {"date": "2026-12-25"}) == [("r1", True, "")]
    res = await _act(hass, "date.holiday", "date", "set_value", {"date": "2026-02-30"})
    assert res[0][1] is False and "invalid date" in res[0][2]

    assert await _act(hass, "time.wake", "time", "set_value", {"time": "07:30:00"}) == [("r1", True, "")]
    res = await _act(hass, "time.wake", "time", "set_value", {"time": "25:00"})
    assert res[0][1] is False and "invalid time" in res[0][2]

    assert await _act(hass, "datetime.ev", "datetime", "set_value", {"datetime": "2026-12-25T18:00:00"}) == [
        ("r1", True, "")
    ]

    assert await _act(hass, "input_datetime.only_date", "input_datetime", "set_datetime", {"date": "2026-12-25"}) == [
        ("r1", True, "")
    ]
    res = await _act(hass, "input_datetime.only_date", "input_datetime", "set_datetime", {"time": "07:30:00"})
    assert res[0][1] is False and "time is not enabled" in res[0][2]
    assert await _act(
        hass,
        "input_datetime.both",
        "input_datetime",
        "set_datetime",
        {"date": "2026-12-25", "time": "07:30:00"},
    ) == [("r1", True, "")]
