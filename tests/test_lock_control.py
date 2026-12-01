"""Remote `lock` control (keypad-free): capabilities, code_format rules, and service allowlist."""

from __future__ import annotations

from typing import Any
from unittest.mock import AsyncMock

import pytest
from homeassistant.components.lock import LockEntityFeature as L
from homeassistant.core import HomeAssistant, ServiceCall, State

from custom_components.openmixpad.widget_sync import WidgetEntitySync, serialize_entity_state

LOCK = "lock.front_door"


def _ent(state: str, attrs: dict[str, Any], controllable: bool = True) -> dict[str, Any]:
    st = State(LOCK, state, attrs)
    return serialize_entity_state(st, readonly_allowed=not controllable, controllable=controllable)


def test_code_free_lock_emits_lock_unlock_and_optional_open() -> None:
    assert _ent("locked", {"supported_features": 0, "code_format": None})["capabilities"] == ["lock", "unlock"]
    assert _ent("locked", {"supported_features": int(L.OPEN), "code_format": None})["capabilities"] == [
        "lock",
        "unlock",
        "open",
    ]


def test_code_protected_lock_is_read_only() -> None:
    ent = _ent("locked", {"supported_features": int(L.OPEN), "code_format": r"^\d{4}$"})
    assert "capabilities" not in ent


def test_readonly_lock_omits_capabilities() -> None:
    ent = _ent("locked", {"supported_features": int(L.OPEN)}, controllable=False)
    assert "capabilities" not in ent


class _Client:
    connected = True

    def __init__(self) -> None:
        self.results: list[tuple[str, bool, str]] = []

    async def async_send_action_result(self, req_id: str, ok: bool, error: str = "") -> None:
        self.results.append((req_id, ok, error))


async def _act(hass: HomeAssistant, service: str, data: dict[str, Any] | None = None, *, listed: bool = True):
    client = _Client()
    sync = WidgetEntitySync(hass, client, [], [LOCK] if listed else [])  # type: ignore[arg-type]
    await sync._async_handle_action(
        {
            "req_id": "r1",
            "entity_id": LOCK,
            "domain": "lock",
            "service": service,
            "data": data or {},
        }
    )
    return client.results


async def test_lock_allowed_services_dispatch_and_strip_code(hass: HomeAssistant) -> None:
    calls: list[ServiceCall] = []
    for svc in ("lock", "unlock", "open"):
        hass.services.async_register("lock", svc, AsyncMock(side_effect=calls.append))

    for svc in ("lock", "unlock", "open"):
        res = await _act(hass, svc, {"code": "1234", "extra": "ignored"})
        assert res == [("r1", True, "")]

    assert [c.service for c in calls] == ["lock", "unlock", "open"]
    assert all(c.data == {"entity_id": LOCK} for c in calls)


@pytest.mark.parametrize("svc", ["turn_off", "toggle"])
async def test_lock_disallowed_service_is_rejected(hass: HomeAssistant, svc: str) -> None:
    res = await _act(hass, svc)
    assert len(res) == 1
    assert res[0][1] is False
