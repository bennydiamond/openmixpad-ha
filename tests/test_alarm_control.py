"""Remote `alarm_control_panel` control (keypad-free): capabilities, code_format rules, and service allowlist."""

from __future__ import annotations

from typing import Any
from unittest.mock import AsyncMock

import pytest
from homeassistant.components.alarm_control_panel import AlarmControlPanelEntityFeature as A
from homeassistant.core import HomeAssistant, ServiceCall, State

from custom_components.openmixpad.widget_sync import WidgetEntitySync, serialize_entity_state

ALARM = "alarm_control_panel.home"


def _ent(state: str, attrs: dict[str, Any], controllable: bool = True) -> dict[str, Any]:
    st = State(ALARM, state, attrs)
    return serialize_entity_state(st, readonly_allowed=not controllable, controllable=controllable)


def test_code_free_alarm_emits_disarm_and_supported_arm_modes_without_trigger() -> None:
    attrs = {
        "supported_features": int(
            A.ARM_HOME | A.ARM_AWAY | A.ARM_NIGHT | A.ARM_VACATION | A.ARM_CUSTOM_BYPASS | A.TRIGGER
        ),
        "code_format": None,
    }
    caps = _ent("disarmed", attrs)["capabilities"]
    assert caps == ["disarm", "arm_home", "arm_away", "arm_night", "arm_vacation", "arm_custom_bypass", "trigger"]


def test_code_alarm_with_quick_arm_emits_only_arm_modes() -> None:
    attrs = {
        "supported_features": int(A.ARM_HOME | A.ARM_AWAY),
        "code_format": "number",
        "code_arm_required": False,
    }
    caps = _ent("disarmed", attrs)["capabilities"]
    assert caps == ["arm_home", "arm_away"]
    assert "disarm" not in caps


def test_code_alarm_requiring_code_to_arm_is_read_only() -> None:
    attrs = {
        "supported_features": int(A.ARM_HOME | A.ARM_AWAY),
        "code_format": "number",
        "code_arm_required": True,
    }
    ent = _ent("disarmed", attrs)
    assert "capabilities" not in ent


def test_readonly_alarm_omits_capabilities() -> None:
    attrs = {"supported_features": int(A.ARM_HOME | A.ARM_AWAY), "code_format": None}
    ent = _ent("disarmed", attrs, controllable=False)
    assert "capabilities" not in ent


class _Client:
    connected = True

    def __init__(self) -> None:
        self.results: list[tuple[str, bool, str]] = []

    async def async_send_action_result(self, req_id: str, ok: bool, error: str = "") -> None:
        self.results.append((req_id, ok, error))


async def _act(hass: HomeAssistant, service: str, data: dict[str, Any] | None = None, *, listed: bool = True):
    client = _Client()
    sync = WidgetEntitySync(hass, client, [], [ALARM] if listed else [])  # type: ignore[arg-type]
    await sync._async_handle_action(
        {
            "req_id": "r1",
            "entity_id": ALARM,
            "domain": "alarm_control_panel",
            "service": service,
            "data": data or {},
        }
    )
    return client.results


async def test_alarm_allowed_services_dispatch_and_strip_code(hass: HomeAssistant) -> None:
    calls: list[ServiceCall] = []
    for svc in (
        "alarm_disarm",
        "alarm_arm_home",
        "alarm_arm_away",
        "alarm_arm_night",
        "alarm_arm_vacation",
        "alarm_arm_custom_bypass",
        "alarm_trigger",
    ):
        hass.services.async_register("alarm_control_panel", svc, AsyncMock(side_effect=calls.append))

    for svc in (
        "alarm_disarm",
        "alarm_arm_home",
        "alarm_arm_away",
        "alarm_arm_night",
        "alarm_arm_vacation",
        "alarm_arm_custom_bypass",
        "alarm_trigger",
    ):
        res = await _act(hass, svc, {"code": "1234", "extra": "ignored"})
        assert res == [("r1", True, "")]

    assert [c.service for c in calls] == [
        "alarm_disarm",
        "alarm_arm_home",
        "alarm_arm_away",
        "alarm_arm_night",
        "alarm_arm_vacation",
        "alarm_arm_custom_bypass",
        "alarm_trigger",
    ]
    assert all(c.data == {"entity_id": ALARM} for c in calls)


@pytest.mark.parametrize("svc", ["turn_off", "toggle"])
async def test_alarm_disallowed_service_is_rejected(hass: HomeAssistant, svc: str) -> None:
    res = await _act(hass, svc)
    assert len(res) == 1
    assert res[0][1] is False
