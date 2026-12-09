"""Remote `vacuum` and `lawn_mower` control: capabilities, the fan speed list, the allowlist and the checks."""

from __future__ import annotations

from typing import Any
from unittest.mock import AsyncMock

import pytest
from homeassistant.components.lawn_mower import LawnMowerEntityFeature as L
from homeassistant.components.vacuum import VacuumEntityFeature as V
from homeassistant.core import HomeAssistant, ServiceCall, State
from homeassistant.helpers import area_registry as ar
from homeassistant.helpers import entity_registry as er

from custom_components.openmixpad.widget_sync import WidgetEntitySync, serialize_entity_state

VAC = "vacuum.robot"
MOW = "lawn_mower.mower"

VAC_ATTRS = {
    "supported_features": int(
        V.START | V.PAUSE | V.STOP | V.RETURN_HOME | V.FAN_SPEED | V.LOCATE | V.CLEAN_SPOT | V.STATE
    ),
    "fan_speed_list": ["min", "medium", "high", "max"],
    "fan_speed": "medium",
}
MOW_ATTRS = {"supported_features": int(L.START_MOWING | L.PAUSE | L.DOCK)}


def _ent(entity_id: str, state: str, attrs: dict[str, Any], controllable: bool = True) -> dict[str, Any]:
    st = State(entity_id, state, attrs)
    return serialize_entity_state(st, readonly_allowed=not controllable, controllable=controllable)


def test_a_vacuum_follows_its_supported_features() -> None:
    caps = _ent(VAC, "docked", VAC_ATTRS)["capabilities"]
    assert caps == ["start", "pause", "stop", "return_home", "fan_speed", "locate", "clean_spot"]
    assert _ent(VAC, "docked", {"supported_features": int(V.START | V.STATE)})["capabilities"] == ["start"]
    assert "capabilities" not in _ent(VAC, "docked", {"supported_features": 0}), "no feature, nothing to control"


def test_a_lawn_mower_follows_its_supported_features() -> None:
    assert _ent(MOW, "docked", MOW_ATTRS)["capabilities"] == ["start_mowing", "pause", "dock"]
    with_stop = {"supported_features": int(L.START_MOWING | L.STOP)}
    assert _ent(MOW, "mowing", with_stop)["capabilities"] == ["start_mowing", "stop"]


def test_the_fan_speed_list_needs_the_flag_and_a_controllable_entity() -> None:
    assert _ent(VAC, "docked", VAC_ATTRS)["attributes"]["fan_speed_list"] == ["min", "medium", "high", "max"]
    no_flag = {"supported_features": int(V.START), "fan_speed_list": ["a", "b"]}
    assert "fan_speed_list" not in _ent(VAC, "docked", no_flag)["attributes"]
    ro = _ent(VAC, "docked", VAC_ATTRS, controllable=False)
    assert "capabilities" not in ro
    assert "fan_speed_list" not in ro["attributes"]
    many = dict(VAC_ATTRS, fan_speed_list=[f"speed-{i}" for i in range(40)] + ["x" * 80])
    sent = _ent(VAC, "docked", many)["attributes"]["fan_speed_list"]
    assert len(sent) == 30
    assert all(len(v) <= 32 for v in sent)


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
    sync = WidgetEntitySync(hass, client, [], [VAC, MOW] if listed else [])  # type: ignore[arg-type]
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
    hass.states.async_set(VAC, "docked", VAC_ATTRS)
    hass.states.async_set(MOW, "docked", MOW_ATTRS)


@pytest.mark.parametrize(
    ("entity", "service", "data", "expected"),
    [
        (VAC, "start", {}, {}),
        (VAC, "pause", {}, {}),
        (VAC, "stop", {}, {}),
        (VAC, "return_to_base", {}, {}),
        (VAC, "locate", {}, {}),
        (VAC, "clean_spot", {}, {}),
        (VAC, "turn_on", {}, {}),
        (VAC, "turn_off", {}, {}),
        (VAC, "set_fan_speed", {"fan_speed": "high"}, {"fan_speed": "high"}),
        (MOW, "start_mowing", {}, {}),
        (MOW, "pause", {}, {}),
        (MOW, "dock", {}, {}),
        (MOW, "stop", {}, {}),
    ],
)
async def test_allowed_services_are_called(
    hass: HomeAssistant, entity: str, service: str, data: dict[str, Any], expected: dict[str, Any]
) -> None:
    calls = _record(hass, entity.split(".", 1)[0], service)
    assert await _act(hass, entity, service, data) == [("r1", True, "")]
    assert {k: v for k, v in calls[0].data.items() if k != "entity_id"} == expected


async def test_extra_keys_are_dropped(hass: HomeAssistant) -> None:
    calls = _record(hass, "vacuum", "start")
    await _act(hass, VAC, "start", {"fan_speed": "max", "params": {"x": 1}})
    assert {k for k in calls[0].data if k != "entity_id"} == set()


@pytest.mark.parametrize("speed", ["turbo", 3, None])
async def test_a_fan_speed_the_vacuum_does_not_list_is_refused(hass: HomeAssistant, speed: Any) -> None:
    calls = _record(hass, "vacuum", "set_fan_speed")
    assert await _act(hass, VAC, "set_fan_speed", {"fan_speed": speed}) == [
        ("r1", False, "fan_speed is not in fan_speed_list")
    ]
    assert not calls


@pytest.mark.parametrize(
    ("entity", "service"),
    [(VAC, "send_command"), (VAC, "clean_segments"), (VAC, "toggle"), (MOW, "reload"), (MOW, "start")],
)
async def test_other_services_are_refused(hass: HomeAssistant, entity: str, service: str) -> None:
    hass.services.async_register(entity.split(".", 1)[0], service, AsyncMock())
    results = await _act(hass, entity, service)
    assert results[0][:2] == ("r1", False)
    assert "not allowed" in results[0][2]


async def test_an_entity_that_is_not_controllable_is_refused(hass: HomeAssistant) -> None:
    results = await _act(hass, VAC, "start", listed=False)
    assert results[0][:2] == ("r1", False)
    assert "controllable" in results[0][2]


# ---- areas ---------------------------------------------------------------------------------------------------------


AREA_VAC_ATTRS = {"supported_features": int(V.START | V.STATE | V.CLEAN_AREA)}


def _map_areas(hass: HomeAssistant, names: list[str], mapped: list[str] | None = None) -> tuple[str, list[str]]:
    """A vacuum in the registry whose rooms are mapped to areas; returns its entity id and the area ids."""
    areas = ar.async_get(hass)
    ids = [areas.async_get_or_create(n).id for n in names]
    registry = er.async_get(hass)
    entry = registry.async_get_or_create("vacuum", "test", "mapped_vacuum", suggested_object_id="mapped")
    wanted = ids if mapped is None else [areas.async_get_or_create(n).id for n in mapped]
    mapping = {i: [f"room-{n}"] for n, i in zip(names, ids, strict=True) if i in wanted}
    registry.async_update_entity_options(entry.entity_id, "vacuum", {"area_mapping": mapping})
    return entry.entity_id, ids


def _serialize(hass: HomeAssistant, entity_id: str, attrs: dict[str, Any], controllable: bool = True) -> dict[str, Any]:
    st = State(entity_id, "docked", attrs)
    return serialize_entity_state(st, hass, readonly_allowed=not controllable, controllable=controllable)


def test_the_areas_a_vacuum_can_clean_are_sent_with_a_capability(hass: HomeAssistant) -> None:
    entity_id, ids = _map_areas(hass, ["Living room", "Kitchen", "Bedroom"])
    ent = _serialize(hass, entity_id, AREA_VAC_ATTRS)
    assert ent["capabilities"] == ["start", "clean_area"]
    areas = ent["attributes"]["cleaning_areas"]
    assert [a["name"] for a in areas] == ["Bedroom", "Kitchen", "Living room"], "sorted by name"
    assert {a["id"] for a in areas} == set(ids)


def test_no_areas_without_the_flag_a_mapping_or_remote_control(hass: HomeAssistant) -> None:
    entity_id, _ids = _map_areas(hass, ["Kitchen"])
    no_flag = _serialize(hass, entity_id, {"supported_features": int(V.START | V.STATE)})
    assert "clean_area" not in no_flag["capabilities"]
    assert "cleaning_areas" not in no_flag["attributes"]
    read_only = _serialize(hass, entity_id, AREA_VAC_ATTRS, controllable=False)
    assert "capabilities" not in read_only
    assert "cleaning_areas" not in read_only["attributes"]
    # A vacuum that is not in the registry, or has no mapping, has none to offer.
    unmapped = _serialize(hass, "vacuum.nowhere", AREA_VAC_ATTRS)
    assert "clean_area" not in unmapped["capabilities"]
    registry = er.async_get(hass)
    plain = registry.async_get_or_create("vacuum", "test", "plain", suggested_object_id="plain")
    assert "clean_area" not in _serialize(hass, plain.entity_id, AREA_VAC_ATTRS)["capabilities"]


def test_an_area_that_is_not_mapped_to_a_room_is_left_out(hass: HomeAssistant) -> None:
    entity_id, _ids = _map_areas(hass, ["Kitchen", "Bedroom"], mapped=["Kitchen"])
    areas = _serialize(hass, entity_id, AREA_VAC_ATTRS)["attributes"]["cleaning_areas"]
    assert [a["name"] for a in areas] == ["Kitchen"]


async def test_clean_area_is_called_with_areas_the_vacuum_can_clean(hass: HomeAssistant) -> None:
    entity_id, ids = _map_areas(hass, ["Kitchen", "Bedroom", "Office"], mapped=["Kitchen", "Bedroom"])
    hass.states.async_set(entity_id, "docked", AREA_VAC_ATTRS)
    calls = _record(hass, "vacuum", "clean_area")
    client = _Client()
    sync = WidgetEntitySync(hass, client, [], [entity_id])  # type: ignore[arg-type]

    async def act(data: dict[str, Any]) -> None:
        await sync._async_handle_action(
            {"req_id": "r1", "entity_id": entity_id, "domain": "vacuum", "service": "clean_area", "data": data}
        )

    await act({"cleaning_area_id": [ids[0], ids[1], ids[0]]})
    assert client.results[-1] == ("r1", True, "")
    assert calls[0].data["cleaning_area_id"] == [ids[0], ids[1]], "once each, in order"

    for bad in ([], [ids[2]], ["nonsense"], [ids[0], 5], "all", None):
        client.results.clear()
        await act({"cleaning_area_id": bad})
        assert client.results == [("r1", False, "cleaning_area_id is not a list of the vacuum's areas")], bad
    assert len(calls) == 1


def test_fan_speed_labels_are_localized_from_state_words(hass: HomeAssistant) -> None:
    from custom_components.openmixpad.state_words import StateWords

    registry = er.async_get(hass)
    entry = registry.async_get_or_create(
        "vacuum", "roborock", "vac1", suggested_object_id="roborock", translation_key="roborock_vacuum"
    )
    hass.states.async_set(
        entry.entity_id,
        "docked",
        {
            "supported_features": V.FAN_SPEED,
            "fan_speed": "auto_clean",
            "fan_speed_list": ["auto_clean", "silent", "custom_x"],
        },
    )
    st = hass.states.get(entry.entity_id)
    assert st is not None
    words = StateWords(hass)
    auto_key = "component.roborock.entity.vacuum.roborock_vacuum.state_attributes.fan_speed.state.auto_clean"
    words._tables["fr"] = {
        auto_key: "Nettoyage auto",
        "component.vacuum.entity_component._.state_attributes.fan_speed.state.silent": "Silencieux",
    }
    payload = serialize_entity_state(st, controllable=True, hass=hass, words=words, language="fr")
    assert payload is not None
    assert payload["attributes"]["fan_speed_labels"] == {
        "auto_clean": "Nettoyage auto",
        "silent": "Silencieux",
    }
