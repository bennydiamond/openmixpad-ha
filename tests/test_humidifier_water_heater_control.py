"""Remote `humidifier` and `water_heater` control: capabilities, mode lists, the allowlist and the argument checks."""

from __future__ import annotations

from typing import Any
from unittest.mock import AsyncMock

import pytest
from homeassistant.components.humidifier import HumidifierEntityFeature as H
from homeassistant.components.water_heater import WaterHeaterEntityFeature as W
from homeassistant.core import HomeAssistant, ServiceCall, State

from custom_components.openmixpad.widget_sync import WidgetEntitySync, serialize_entity_state

HUM = "humidifier.bedroom"
WH = "water_heater.tank"

HUM_ATTRS = {
    "supported_features": int(H.MODES),
    "available_modes": ["home", "eco", "sleep"],
    "min_humidity": 30,
    "max_humidity": 80,
}
WH_ATTRS = {
    "supported_features": int(W.TARGET_TEMPERATURE | W.OPERATION_MODE | W.AWAY_MODE | W.ON_OFF),
    "operation_list": ["eco", "heat_pump", "off"],
    "min_temp": 40.0,
    "max_temp": 60.0,
}


def _ent(entity_id: str, state: str, attrs: dict[str, Any], controllable: bool = True) -> dict[str, Any]:
    st = State(entity_id, state, attrs)
    return serialize_entity_state(st, readonly_allowed=not controllable, controllable=controllable)


def test_a_humidifier_can_always_be_switched_and_given_a_target() -> None:
    assert _ent(HUM, "on", {"supported_features": 0})["capabilities"] == [
        "turn_on",
        "turn_off",
        "toggle",
        "set_humidity",
    ]
    assert _ent(HUM, "on", HUM_ATTRS)["capabilities"][-1] == "mode"


def test_a_humidifier_that_lists_modes_without_the_flag_has_no_mode_control() -> None:
    attrs = {"supported_features": 0, "available_modes": ["home"]}
    ent = _ent(HUM, "on", attrs)
    assert "mode" not in ent["capabilities"]
    assert "available_modes" not in ent["attributes"]


def test_a_water_heater_follows_its_supported_features() -> None:
    caps = _ent(WH, "eco", WH_ATTRS)["capabilities"]
    assert caps == ["target_temperature", "operation_mode", "away_mode", "turn_on", "turn_off"]
    only_target = {"supported_features": int(W.TARGET_TEMPERATURE)}
    assert _ent(WH, "eco", only_target)["capabilities"] == ["target_temperature"]


def test_mode_lists_are_forwarded_bounded_for_a_controllable_entity_only() -> None:
    hum = dict(HUM_ATTRS, available_modes=[f"mode-{i}" for i in range(40)] + ["x" * 80])
    sent = _ent(HUM, "on", hum)["attributes"]["available_modes"]
    assert len(sent) == 16
    assert all(len(m) <= 32 for m in sent)
    wh = dict(WH_ATTRS, operation_list=[f"op-{i}" for i in range(30)])
    assert len(_ent(WH, "eco", wh)["attributes"]["operation_list"]) == 12
    for entity_id, attrs, key in ((HUM, HUM_ATTRS, "available_modes"), (WH, WH_ATTRS, "operation_list")):
        ro = _ent(entity_id, "on", attrs, controllable=False)
        assert "capabilities" not in ro
        assert key not in ro["attributes"]


class _Client:
    connected = True

    def __init__(self) -> None:
        self.results: list[tuple[str, bool, str]] = []

    async def async_send_action_result(self, req_id: str, ok: bool, error: str = "") -> None:
        self.results.append((req_id, ok, error))


async def _act(
    hass: HomeAssistant, entity: str, service: str, data: dict[str, Any] | None = None, *, listed: bool = True
):
    client = _Client()
    sync = WidgetEntitySync(hass, client, [], [HUM, WH] if listed else [])  # type: ignore[arg-type]
    await sync._async_handle_action(
        {
            "req_id": "r1",
            "entity_id": entity,
            "domain": entity.split(".", 1)[0],
            "service": service,
            "data": data or {},
        }
    )
    return client.results


def _record(hass: HomeAssistant, domain: str, service: str) -> list[ServiceCall]:
    calls: list[ServiceCall] = []

    async def handler(call: ServiceCall) -> None:
        calls.append(call)

    hass.services.async_register(domain, service, handler)
    return calls


@pytest.fixture(autouse=True)
def _state(hass: HomeAssistant) -> None:
    hass.states.async_set(HUM, "on", HUM_ATTRS)
    hass.states.async_set(WH, "eco", WH_ATTRS)


def _data(call: ServiceCall) -> dict[str, Any]:
    return {k: v for k, v in call.data.items() if k != "entity_id"}


@pytest.mark.parametrize(
    ("entity", "service", "data", "expected"),
    [
        (HUM, "turn_on", {}, {}),
        (HUM, "turn_off", {}, {}),
        (HUM, "toggle", {}, {}),
        (HUM, "set_humidity", {"humidity": 55}, {"humidity": 55}),
        (HUM, "set_humidity", {"humidity": 5}, {"humidity": 30}),
        (HUM, "set_humidity", {"humidity": 120}, {"humidity": 80}),
        (HUM, "set_mode", {"mode": "eco"}, {"mode": "eco"}),
        (WH, "turn_on", {}, {}),
        (WH, "turn_off", {}, {}),
        (WH, "set_temperature", {"temperature": 52.5}, {"temperature": 52.5}),
        (WH, "set_temperature", {"temperature": 99}, {"temperature": 60.0}),
        (WH, "set_temperature", {"temperature": 10}, {"temperature": 40.0}),
        (WH, "set_operation_mode", {"operation_mode": "heat_pump"}, {"operation_mode": "heat_pump"}),
        (WH, "set_away_mode", {"away_mode": True}, {"away_mode": True}),
    ],
)
async def test_allowed_services_are_called(
    hass: HomeAssistant, entity: str, service: str, data: dict[str, Any], expected: dict[str, Any]
) -> None:
    domain = entity.split(".", 1)[0]
    calls = _record(hass, domain, service)
    assert await _act(hass, entity, service, data) == [("r1", True, "")]
    assert _data(calls[0]) == expected


async def test_extra_keys_are_dropped(hass: HomeAssistant) -> None:
    calls = _record(hass, "humidifier", "set_mode")
    await _act(hass, HUM, "set_mode", {"mode": "home", "humidity": 40})
    assert _data(calls[0]) == {"mode": "home"}


@pytest.mark.parametrize(
    ("entity", "service", "data", "error"),
    [
        (HUM, "set_humidity", {"humidity": True}, "invalid humidity"),
        (HUM, "set_humidity", {"humidity": "damp"}, "invalid humidity"),
        (HUM, "set_mode", {"mode": "turbo"}, "mode is not in available_modes"),
        (WH, "set_temperature", {"temperature": "hot"}, "invalid temperature"),
        (WH, "set_operation_mode", {"operation_mode": "lava"}, "operation_mode is not in operation_list"),
        (WH, "set_away_mode", {"away_mode": "yes"}, "away_mode must be a boolean"),
    ],
)
async def test_bad_arguments_are_refused(
    hass: HomeAssistant, entity: str, service: str, data: dict[str, Any], error: str
) -> None:
    calls = _record(hass, entity.split(".", 1)[0], service)
    assert await _act(hass, entity, service, data) == [("r1", False, error)]
    assert not calls


@pytest.mark.parametrize(("entity", "service"), [(HUM, "reload"), (HUM, "set_aux"), (WH, "toggle"), (WH, "reload")])
async def test_other_services_are_refused(hass: HomeAssistant, entity: str, service: str) -> None:
    hass.services.async_register(entity.split(".", 1)[0], service, AsyncMock())
    results = await _act(hass, entity, service)
    assert results[0][:2] == ("r1", False)
    assert "not allowed" in results[0][2]


async def test_an_entity_that_is_not_controllable_is_refused(hass: HomeAssistant) -> None:
    results = await _act(hass, HUM, "turn_off", listed=False)
    assert results[0][:2] == ("r1", False)
    assert "controllable" in results[0][2]
