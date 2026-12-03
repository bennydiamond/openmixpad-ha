"""Remote `siren`, `remote`, and `update` control: capabilities, attribute forwarding, validation, and allowlist."""

from __future__ import annotations

from typing import Any
from unittest.mock import AsyncMock

from homeassistant.components.remote import RemoteEntityFeature as R
from homeassistant.components.siren import SirenEntityFeature as S
from homeassistant.components.update import UpdateEntityFeature as U
from homeassistant.core import HomeAssistant, ServiceCall, State

from custom_components.openmixpad.widget_sync import WidgetEntitySync, serialize_entity_state

SIREN = "siren.hallway"
REMOTE = "remote.living_tv"
UPDATE = "update.firmware"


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


def test_siren_capabilities_and_dict_tones() -> None:
    ent = _ent(
        SIREN,
        "off",
        {
            "supported_features": int(S.TURN_ON | S.TURN_OFF | S.TONES | S.VOLUME_SET | S.DURATION),
            "available_tones": {"chime": "Chime", "alarm": "Alarm"},
        },
    )
    assert ent["capabilities"] == ["turn_on", "turn_off", "tones", "volume_set", "duration"]
    assert ent["attributes"]["available_tones"] == ["alarm", "chime"]
    assert "capabilities" not in _ent(SIREN, "off", {"supported_features": int(S.TURN_ON)}, controllable=False)


def test_remote_capabilities_and_activity_list() -> None:
    ent = _ent(
        REMOTE,
        "on",
        {
            "supported_features": int(R.ACTIVITY),
            "activity_list": ["Watch TV", "Play PS5"],
            "current_activity": "Watch TV",
        },
    )
    assert ent["capabilities"] == ["on_off", "activity"]
    assert ent["attributes"]["activity_list"] == ["Watch TV", "Play PS5"]
    empty_act = _ent(REMOTE, "on", {"supported_features": int(R.ACTIVITY), "activity_list": []})
    assert empty_act["capabilities"] == ["on_off"]


def test_update_capabilities() -> None:
    ent = _ent(
        UPDATE,
        "on",
        {
            "supported_features": int(U.INSTALL | U.BACKUP),
            "installed_version": "1.0.0",
            "latest_version": "1.1.0",
        },
    )
    assert ent["capabilities"] == ["install", "backup", "skip"]
    assert _ent(UPDATE, "on", {"supported_features": 0})["capabilities"] == ["skip"]


async def test_siren_validation_and_dispatch(hass: HomeAssistant) -> None:
    hass.states.async_set(
        SIREN,
        "off",
        {
            "supported_features": int(S.TURN_ON | S.TURN_OFF | S.TONES | S.VOLUME_SET | S.DURATION),
            "available_tones": ["alarm", "chime"],
        },
    )
    calls: list[ServiceCall] = []
    for svc in ("turn_on", "turn_off", "toggle"):
        hass.services.async_register("siren", svc, AsyncMock(side_effect=calls.append))

    assert await _act(
        hass, SIREN, "siren", "turn_on", {"tone": "alarm", "volume_level": 2.0, "duration": 500, "extra": 1}
    ) == [("r1", True, "")]
    assert calls[-1].data == {"entity_id": SIREN, "tone": "alarm", "volume_level": 1.0, "duration": 300}

    assert await _act(hass, SIREN, "siren", "turn_off") == [("r1", True, "")]

    res = await _act(hass, SIREN, "siren", "turn_on", {"tone": "bogus"})
    assert res[0][1] is False and "available_tones" in res[0][2]


async def test_remote_allowlist_rejects_send_command(hass: HomeAssistant) -> None:
    hass.states.async_set(
        REMOTE,
        "on",
        {"supported_features": int(R.ACTIVITY), "activity_list": ["Watch TV", "Play PS5"]},
    )
    calls: list[ServiceCall] = []
    for svc in ("turn_on", "turn_off", "toggle", "send_command"):
        hass.services.async_register("remote", svc, AsyncMock(side_effect=calls.append))

    assert await _act(hass, REMOTE, "remote", "turn_on", {"activity": "Play PS5"}) == [("r1", True, "")]
    assert calls[-1].data == {"entity_id": REMOTE, "activity": "Play PS5"}

    res = await _act(hass, REMOTE, "remote", "turn_on", {"activity": "Unknown"})
    assert res[0][1] is False and "activity_list" in res[0][2]

    for forbidden in ("send_command", "learn_command", "delete_command"):
        res = await _act(hass, REMOTE, "remote", forbidden, {"command": "power"})
        assert res[0][1] is False and "not allowed" in res[0][2]


async def test_update_validation_and_dispatch(hass: HomeAssistant) -> None:
    hass.states.async_set(UPDATE, "on", {"supported_features": int(U.INSTALL | U.BACKUP)})
    calls: list[ServiceCall] = []
    for svc in ("install", "skip", "clear_skipped"):
        hass.services.async_register("update", svc, AsyncMock(side_effect=calls.append))

    assert await _act(hass, UPDATE, "update", "install", {"backup": True, "version": "9.9.9"}) == [("r1", True, "")]
    assert calls[-1].data == {"entity_id": UPDATE, "backup": True}

    assert await _act(hass, UPDATE, "update", "skip") == [("r1", True, "")]
    assert await _act(hass, UPDATE, "update", "clear_skipped") == [("r1", True, "")]

    hass.states.async_set(UPDATE, "on", {"supported_features": int(U.INSTALL)})
    res = await _act(hass, UPDATE, "update", "install", {"backup": True})
    assert res[0][1] is False and "backup is not supported" in res[0][2]
