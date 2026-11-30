"""Remote `climate` control: capabilities, the forwarded mode lists, the allowlist and the argument checks."""

from __future__ import annotations

from typing import Any
from unittest.mock import AsyncMock

import pytest
from homeassistant.components.climate import ClimateEntityFeature as F
from homeassistant.core import HomeAssistant, ServiceCall, State

from custom_components.openmixpad import widget_sync
from custom_components.openmixpad.widget_sync import WidgetEntitySync, serialize_entity_state

ENTITY = "climate.hvac"

FULL = {
    "supported_features": int(
        F.TARGET_TEMPERATURE
        | F.TARGET_TEMPERATURE_RANGE
        | F.TARGET_HUMIDITY
        | F.FAN_MODE
        | F.PRESET_MODE
        | F.SWING_MODE
        | F.SWING_HORIZONTAL_MODE
        | F.TURN_ON
        | F.TURN_OFF
    ),
    "hvac_modes": ["off", "heat", "cool", "heat_cool"],
    "fan_modes": ["auto", "low", "high"],
    "preset_modes": ["home", "eco", "away"],
    "swing_modes": ["off", "on"],
    "swing_horizontal_modes": ["off", "auto"],
    "min_temp": 7,
    "max_temp": 35,
    "min_humidity": 30,
    "max_humidity": 99,
}


def _controllable(state: str = "heat", attrs: dict[str, Any] | None = None) -> dict[str, Any]:
    return serialize_entity_state(State(ENTITY, state, attrs or {}), readonly_allowed=False, controllable=True)


def test_capabilities_follow_the_supported_features() -> None:
    caps = _controllable("heat", FULL)["capabilities"]
    assert caps == [
        "hvac_mode",
        "target_temperature",
        "target_temperature_range",
        "target_humidity",
        "fan_mode",
        "preset_mode",
        "swing_mode",
        "swing_horizontal_mode",
        "turn_on",
        "turn_off",
    ]
    heat_only = {"supported_features": int(F.TARGET_TEMPERATURE), "hvac_modes": ["heat", "off"]}
    assert _controllable("heat", heat_only)["capabilities"] == ["hvac_mode", "target_temperature"]


def test_a_list_of_choices_without_its_feature_is_no_capability() -> None:
    # As in Home Assistant's own dialog: `fan_modes` listed without FAN_MODE offers no fan control.
    attrs = {"supported_features": int(F.TARGET_TEMPERATURE), "hvac_modes": ["heat"], "fan_modes": ["auto"]}
    ent = _controllable("heat", attrs)
    assert "fan_mode" not in ent["capabilities"]
    assert "fan_modes" not in ent["attributes"]


def test_mode_lists_are_forwarded_bounded_for_a_controllable_entity_only() -> None:
    attrs = dict(FULL)
    attrs["fan_modes"] = [f"speed-{i}" for i in range(40)] + ["x" * 80]
    sent = _controllable("cool", attrs)["attributes"]
    assert sent["hvac_modes"] == ["off", "heat", "cool", "heat_cool"]
    assert len(sent["fan_modes"]) == 16
    assert all(len(m) <= 32 for m in sent["fan_modes"])
    assert sent["preset_modes"] == ["home", "eco", "away"]
    assert sent["swing_modes"] == ["off", "on"]
    assert sent["swing_horizontal_modes"] == ["off", "auto"]
    ro = serialize_entity_state(State(ENTITY, "cool", FULL), readonly_allowed=True, controllable=False)
    assert "capabilities" not in ro
    for key in ("hvac_modes", "fan_modes", "preset_modes", "swing_modes", "control_icons"):
        assert key not in ro["attributes"]


def test_a_controllable_climate_carries_the_icons_of_its_mode_buttons(monkeypatch: pytest.MonkeyPatch) -> None:
    names = list(widget_sync._CLIMATE_CONTROL_ICONS.values())
    paths = {name: f"M{i} 0h1v1z" for i, name in enumerate(names)}
    monkeypatch.setattr(widget_sync, "resolve_mdi_svg_path", lambda icon: paths.get(icon or "", ""))
    icons = _controllable("heat", FULL)["attributes"]["control_icons"]
    assert set(icons) == set(widget_sync._CLIMATE_CONTROL_ICONS)


class _Client:
    connected = True

    def __init__(self) -> None:
        self.results: list[tuple[str, bool, str]] = []

    async def async_send_action_result(self, req_id: str, ok: bool, error: str = "") -> None:
        self.results.append((req_id, ok, error))


async def _act(hass: HomeAssistant, service: str, data: dict[str, Any] | None = None, entity: str = ENTITY):
    client = _Client()
    sync = WidgetEntitySync(hass, client, [], [ENTITY])  # type: ignore[arg-type]
    await sync._async_handle_action(
        {"req_id": "r1", "entity_id": entity, "domain": "climate", "service": service, "data": data or {}}
    )
    return client.results


def _record(hass: HomeAssistant, service: str) -> list[ServiceCall]:
    calls: list[ServiceCall] = []

    async def handler(call: ServiceCall) -> None:
        calls.append(call)

    hass.services.async_register("climate", service, handler)
    return calls


@pytest.fixture(autouse=True)
def _state(hass: HomeAssistant) -> None:
    hass.states.async_set(ENTITY, "heat", FULL)


@pytest.mark.parametrize(
    ("service", "data", "expected"),
    [
        ("turn_on", {}, {}),
        ("turn_off", {}, {}),
        ("set_temperature", {"temperature": 21.5}, {"temperature": 21.5}),
        ("set_temperature", {"temperature": 99}, {"temperature": 35.0}),
        ("set_temperature", {"temperature": -4}, {"temperature": 7.0}),
        (
            "set_temperature",
            {"target_temp_low": 19, "target_temp_high": 24},
            {"target_temp_low": 19.0, "target_temp_high": 24.0},
        ),
        ("set_hvac_mode", {"hvac_mode": "cool"}, {"hvac_mode": "cool"}),
        ("set_humidity", {"humidity": 55}, {"humidity": 55}),
        ("set_humidity", {"humidity": 5}, {"humidity": 30}),
        ("set_humidity", {"humidity": 200}, {"humidity": 99}),
        ("set_fan_mode", {"fan_mode": "high"}, {"fan_mode": "high"}),
        ("set_preset_mode", {"preset_mode": "eco"}, {"preset_mode": "eco"}),
        ("set_swing_mode", {"swing_mode": "on"}, {"swing_mode": "on"}),
        ("set_swing_horizontal_mode", {"swing_horizontal_mode": "auto"}, {"swing_horizontal_mode": "auto"}),
    ],
)
async def test_allowed_services_are_called(
    hass: HomeAssistant, service: str, data: dict[str, Any], expected: dict[str, Any]
) -> None:
    calls = _record(hass, service)
    assert await _act(hass, service, data) == [("r1", True, "")]
    assert {k: v for k, v in calls[0].data.items() if k != "entity_id"} == expected
    assert calls[0].data["entity_id"] in (ENTITY, [ENTITY])


async def test_extra_keys_are_dropped(hass: HomeAssistant) -> None:
    calls = _record(hass, "set_hvac_mode")
    await _act(hass, "set_hvac_mode", {"hvac_mode": "cool", "temperature": 20, "aux_heat": True})
    assert set(calls[0].data) - {"entity_id"} == {"hvac_mode"}


@pytest.mark.parametrize(
    ("service", "data", "error"),
    [
        ("set_temperature", {"temperature": True}, "invalid temperature"),
        ("set_temperature", {"temperature": "warm"}, "invalid temperature"),
        (
            "set_temperature",
            {"target_temp_low": 25, "target_temp_high": 20},
            "target_temp_low is above target_temp_high",
        ),
        ("set_hvac_mode", {"hvac_mode": "turbo"}, "hvac_mode is not in hvac_modes"),
        ("set_fan_mode", {"fan_mode": "ludicrous"}, "fan_mode is not in fan_modes"),
        ("set_preset_mode", {"preset_mode": 3}, "preset_mode is not in preset_modes"),
        ("set_swing_mode", {"swing_mode": "sideways"}, "swing_mode is not in swing_modes"),
        (
            "set_swing_horizontal_mode",
            {"swing_horizontal_mode": "x"},
            "swing_horizontal_mode is not in swing_horizontal_modes",
        ),
        ("set_humidity", {"humidity": "damp"}, "invalid humidity"),
    ],
)
async def test_bad_arguments_are_refused(hass: HomeAssistant, service: str, data: dict[str, Any], error: str) -> None:
    calls = _record(hass, service)
    assert await _act(hass, service, data) == [("r1", False, error)]
    assert not calls


@pytest.mark.parametrize("service", ["set_aux_heat", "toggle", "reload"])
async def test_other_services_are_refused(hass: HomeAssistant, service: str) -> None:
    hass.services.async_register("climate", service, AsyncMock())
    results = await _act(hass, service)
    assert results[0][:2] == ("r1", False)
    assert "not allowed" in results[0][2]


async def test_a_climate_that_is_not_controllable_is_refused(hass: HomeAssistant) -> None:
    results = await _act(hass, "turn_off", entity="climate.other")
    assert results[0][:2] == ("r1", False)
    assert "controllable" in results[0][2]
