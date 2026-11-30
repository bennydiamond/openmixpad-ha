"""Remote `fan` control: capabilities, the forwarded presets, the allowlist and the argument checks."""

from __future__ import annotations

from typing import Any
from unittest.mock import AsyncMock

import pytest
from homeassistant.components.fan import FanEntityFeature
from homeassistant.core import HomeAssistant, ServiceCall, State

from custom_components.openmixpad.widget_sync import WidgetEntitySync, serialize_entity_state


def _controllable(state: str = "on", attrs: dict[str, Any] | None = None) -> dict[str, Any]:
    return serialize_entity_state(State("fan.bedroom", state, attrs or {}), readonly_allowed=False, controllable=True)


def test_every_fan_can_be_switched() -> None:
    assert _controllable("on", {"supported_features": 0})["capabilities"] == ["turn_on", "turn_off", "toggle"]


def test_capabilities_follow_the_supported_features() -> None:
    features = (
        FanEntityFeature.SET_SPEED
        | FanEntityFeature.OSCILLATE
        | FanEntityFeature.DIRECTION
        | FanEntityFeature.PRESET_MODE
    )
    caps = _controllable("on", {"supported_features": int(features)})["capabilities"]
    assert caps == ["turn_on", "turn_off", "toggle", "set_speed", "oscillate", "direction", "preset_mode"]
    only_speed = _controllable("on", {"supported_features": int(FanEntityFeature.SET_SPEED)})["capabilities"]
    assert only_speed == ["turn_on", "turn_off", "toggle", "set_speed"]


def test_presets_need_the_feature_flag_as_in_home_assistants_own_dialog() -> None:
    # The demo fan lists `preset_modes` without the flag, and Home Assistant offers it no presets: neither do we.
    listed = {"supported_features": int(FanEntityFeature.SET_SPEED), "preset_modes": ["auto", "sleep"]}
    assert "preset_mode" not in _controllable("on", listed)["capabilities"]
    flagged = {**listed, "supported_features": int(FanEntityFeature.SET_SPEED | FanEntityFeature.PRESET_MODE)}
    assert _controllable("on", flagged)["capabilities"].count("preset_mode") == 1


def test_a_read_only_fan_has_no_capabilities_and_no_presets() -> None:
    st = State("fan.bedroom", "on", {"preset_modes": ["auto"], "supported_features": 8})
    ro = serialize_entity_state(st, readonly_allowed=True, controllable=False)
    assert "capabilities" not in ro
    assert "preset_modes" not in ro["attributes"]


def test_presets_are_forwarded_bounded() -> None:
    modes = [f"mode-{i}" for i in range(40)] + ["x" * 80]
    sent = _controllable("on", {"preset_modes": modes})["attributes"]["preset_modes"]
    assert len(sent) == 16
    assert all(len(m) <= 32 for m in sent)
    assert "preset_modes" not in _controllable("on", {})["attributes"]


def test_a_controllable_fan_carries_the_icons_of_its_buttons(monkeypatch: pytest.MonkeyPatch) -> None:
    from custom_components.openmixpad import widget_sync

    names = list(widget_sync._FAN_CONTROL_ICONS.values())
    paths = {name: f"M{i} 0h1v1z" for i, name in enumerate(names)}
    monkeypatch.setattr(widget_sync, "resolve_mdi_svg_path", lambda icon: paths.get(icon or "", ""))
    icons = _controllable("on", {})["attributes"]["control_icons"]
    assert set(icons) == {"speed_1", "speed_2", "speed_3", "off", "oscillate", "forward", "reverse"}
    assert all(path.startswith("M") for path in icons.values())
    assert icons["forward"] != icons["reverse"]
    st = State("fan.bedroom", "on", {})
    ro = serialize_entity_state(st, readonly_allowed=True, controllable=False)
    assert "control_icons" not in ro["attributes"]


class _Client:
    connected = True

    def __init__(self) -> None:
        self.results: list[tuple[str, bool, str]] = []

    async def async_send_action_result(self, req_id: str, ok: bool, error: str = "") -> None:
        self.results.append((req_id, ok, error))


async def _act(hass: HomeAssistant, service: str, data: dict[str, Any] | None = None, entity: str = "fan.bedroom"):
    client = _Client()
    sync = WidgetEntitySync(hass, client, [], ["fan.bedroom"])  # type: ignore[arg-type]
    await sync._async_handle_action(
        {"req_id": "r1", "entity_id": entity, "domain": "fan", "service": service, "data": data or {}}
    )
    return client.results


def _record(hass: HomeAssistant, service: str) -> list[ServiceCall]:
    calls: list[ServiceCall] = []

    async def handler(call: ServiceCall) -> None:
        calls.append(call)

    hass.services.async_register("fan", service, handler)
    return calls


@pytest.mark.parametrize(
    ("service", "data", "expected"),
    [
        ("turn_on", {}, {}),
        ("turn_off", {}, {}),
        ("toggle", {}, {}),
        ("set_percentage", {"percentage": 66}, {"percentage": 66}),
        ("set_percentage", {"percentage": 250}, {"percentage": 100}),
        ("set_percentage", {"percentage": -5}, {"percentage": 0}),
        ("oscillate", {"oscillating": True}, {"oscillating": True}),
        ("set_direction", {"direction": "reverse"}, {"direction": "reverse"}),
    ],
)
async def test_allowed_services_are_called(
    hass: HomeAssistant, service: str, data: dict[str, Any], expected: dict[str, Any]
) -> None:
    calls = _record(hass, service)
    assert await _act(hass, service, data) == [("r1", True, "")]
    assert calls[0].data == {"entity_id": "fan.bedroom", **expected}


async def test_extra_keys_are_dropped(hass: HomeAssistant) -> None:
    calls = _record(hass, "toggle")
    await _act(hass, "toggle", {"percentage": 50, "preset_mode": "auto"})
    assert calls[0].data == {"entity_id": "fan.bedroom"}


@pytest.mark.parametrize(
    ("service", "data", "error"),
    [
        ("set_percentage", {"percentage": True}, "invalid percentage"),
        ("set_percentage", {"percentage": "high"}, "invalid percentage"),
        ("oscillate", {"oscillating": "yes"}, "oscillating must be a boolean"),
        ("set_direction", {"direction": "sideways"}, "invalid direction"),
    ],
)
async def test_bad_arguments_are_refused(hass: HomeAssistant, service: str, data: dict[str, Any], error: str) -> None:
    calls = _record(hass, service)
    assert await _act(hass, service, data) == [("r1", False, error)]
    assert not calls


async def test_a_preset_must_be_one_the_fan_offers(hass: HomeAssistant) -> None:
    hass.states.async_set("fan.bedroom", "on", {"preset_modes": ["auto", "sleep"]})
    calls = _record(hass, "set_preset_mode")
    assert await _act(hass, "set_preset_mode", {"preset_mode": "sleep"}) == [("r1", True, "")]
    assert calls[0].data == {"entity_id": "fan.bedroom", "preset_mode": "sleep"}
    refused = await _act(hass, "set_preset_mode", {"preset_mode": "turbo"})
    assert refused == [("r1", False, "preset_mode is not in preset_modes")]
    assert len(calls) == 1


@pytest.mark.parametrize("service", ["increase_speed", "decrease_speed", "reload"])
async def test_other_services_are_refused(hass: HomeAssistant, service: str) -> None:
    hass.services.async_register("fan", service, AsyncMock())
    results = await _act(hass, service)
    assert results[0][:2] == ("r1", False)
    assert "not allowed" in results[0][2]


async def test_a_fan_that_is_not_controllable_is_refused(hass: HomeAssistant) -> None:
    results = await _act(hass, "toggle", entity="fan.other")
    assert results[0][:2] == ("r1", False)
    assert "controllable" in results[0][2]
