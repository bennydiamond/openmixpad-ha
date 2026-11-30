"""Remote `button`, `input_button`, `scene` and `script` control: capabilities, the allowlist and the dispatch."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any
from unittest.mock import AsyncMock

import pytest
from homeassistant.core import HomeAssistant, ServiceCall, State

from custom_components.openmixpad.const import SUPPORTED_CONTROLLABLE_DOMAINS, SUPPORTED_EXPOSED_DOMAINS
from custom_components.openmixpad.widget_sync import WidgetEntitySync, serialize_entity_state


def _controllable(entity_id: str, state: str = "off", attrs: dict[str, Any] | None = None) -> dict[str, Any]:
    return serialize_entity_state(State(entity_id, state, attrs or {}), readonly_allowed=False, controllable=True)


def test_the_four_domains_are_exposed_and_controllable() -> None:
    for domain in ("button", "input_button", "scene", "script"):
        assert domain in SUPPORTED_EXPOSED_DOMAINS
        assert domain in SUPPORTED_CONTROLLABLE_DOMAINS


def test_capabilities_per_domain() -> None:
    assert _controllable("button.restart", "2026-11-29T10:00:00+00:00")["capabilities"] == ["press"]
    assert _controllable("input_button.doorbell", "unknown")["capabilities"] == ["press"]
    assert _controllable("scene.movie", "unknown")["capabilities"] == ["activate"]
    assert _controllable("script.goodnight", "off")["capabilities"] == ["activate", "stop"]


def test_a_read_only_trigger_has_no_capabilities() -> None:
    ro = serialize_entity_state(State("scene.movie", "unknown", {}), readonly_allowed=True, controllable=False)
    assert "capabilities" not in ro


def test_last_triggered_reaches_the_device_as_text() -> None:
    # Home Assistant keeps the moment as a datetime in the state of a script or an automation.
    at = datetime(2026, 11, 29, 10, 0, tzinfo=UTC)
    for entity_id in ("script.goodnight", "automation.night_lights"):
        attrs = serialize_entity_state(State(entity_id, "off", {"last_triggered": at}), controllable=True)["attributes"]
        assert attrs["last_triggered"] == "2026-11-29T10:00:00+00:00"
    # A script that never ran has none.
    never = serialize_entity_state(State("script.goodnight", "off", {"last_triggered": None}), controllable=True)
    assert "last_triggered" not in never["attributes"]


class _Client:
    connected = True

    def __init__(self) -> None:
        self.results: list[tuple[str, bool, str]] = []

    async def async_send_action_result(self, req_id: str, ok: bool, error: str = "") -> None:
        self.results.append((req_id, ok, error))


def _sync(hass: HomeAssistant, client: _Client, *entities: str) -> WidgetEntitySync:
    return WidgetEntitySync(hass, client, [], list(entities))  # type: ignore[arg-type]


async def _act(sync: WidgetEntitySync, entity_id: str, service: str, data: dict[str, Any] | None = None) -> None:
    domain = entity_id.split(".", 1)[0]
    await sync._async_handle_action(
        {"req_id": "r1", "entity_id": entity_id, "domain": domain, "service": service, "data": data or {}}
    )


@pytest.mark.parametrize(
    ("entity_id", "service"),
    [
        ("button.restart", "press"),
        ("input_button.doorbell", "press"),
        ("scene.movie", "turn_on"),
        ("script.goodnight", "turn_on"),
        ("script.goodnight", "turn_off"),
    ],
)
async def test_the_allowed_services_are_called_on_the_entity(hass: HomeAssistant, entity_id: str, service: str) -> None:
    domain = entity_id.split(".", 1)[0]
    calls: list[ServiceCall] = []

    async def handler(call: ServiceCall) -> None:
        calls.append(call)

    hass.services.async_register(domain, service, handler)
    client = _Client()
    await _act(_sync(hass, client, entity_id), entity_id, service)
    assert client.results == [("r1", True, "")]
    assert [(c.domain, c.service, c.data) for c in calls] == [(domain, service, {"entity_id": entity_id})]


async def test_a_script_is_never_given_variables(hass: HomeAssistant) -> None:
    calls: list[ServiceCall] = []

    async def handler(call: ServiceCall) -> None:
        calls.append(call)

    hass.services.async_register("script", "turn_on", handler)
    client = _Client()
    await _act(_sync(hass, client, "script.goodnight"), "script.goodnight", "turn_on", {"variables": {"x": 1}})
    assert client.results == [("r1", True, "")]
    assert "variables" not in calls[0].data
    assert set(calls[0].data) == {"entity_id"}


@pytest.mark.parametrize(
    ("entity_id", "service"),
    [
        ("button.restart", "turn_on"),
        ("scene.movie", "turn_off"),
        ("scene.movie", "create"),
        ("script.goodnight", "reload"),
        ("script.goodnight", "goodnight"),  # the per-script service waits for the script and takes arguments
    ],
)
async def test_other_services_are_refused(hass: HomeAssistant, entity_id: str, service: str) -> None:
    client = _Client()
    hass.services.async_register(entity_id.split(".")[0], service, AsyncMock())
    await _act(_sync(hass, client, entity_id), entity_id, service)
    assert client.results[0][:2] == ("r1", False)
    assert "not allowed" in client.results[0][2]


async def test_an_entity_that_is_not_controllable_is_refused(hass: HomeAssistant) -> None:
    client = _Client()
    await _act(_sync(hass, client, "scene.other"), "scene.movie", "turn_on")
    assert client.results[0][:2] == ("r1", False)
