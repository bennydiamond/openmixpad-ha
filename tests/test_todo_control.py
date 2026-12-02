"""Remote `todo` control: capabilities, uid preservation, allowlist, and post-action refresh."""

from __future__ import annotations

from typing import Any
from unittest.mock import AsyncMock

import pytest
from homeassistant.components.todo import TodoListEntityFeature as T
from homeassistant.core import HomeAssistant, ServiceCall, State, SupportsResponse

from custom_components.openmixpad.widget_sync import (
    WidgetEntitySync,
    _compact_todo_items,
    serialize_entity_state,
)

TODO = "todo.shopping"


def _ent(attrs: dict[str, Any], controllable: bool = True) -> dict[str, Any]:
    st = State(TODO, "2", attrs)
    return serialize_entity_state(st, readonly_allowed=not controllable, controllable=controllable)


def test_todo_capabilities_follow_update_feature() -> None:
    assert _ent({"supported_features": int(T.UPDATE_TODO_ITEM)})["capabilities"] == ["toggle_item"]
    assert "capabilities" not in _ent({"supported_features": int(T.CREATE_TODO_ITEM)})
    assert "capabilities" not in _ent({"supported_features": int(T.UPDATE_TODO_ITEM)}, controllable=False)


def test_compact_todo_items_preserves_uid() -> None:
    items = _compact_todo_items(
        [
            {"uid": "u1", "summary": "Milk", "status": "needs_action"},
            {"uid": "u2", "summary": "Bread", "status": "completed"},
        ]
    )
    assert items == [
        {"summary": "Milk", "done": False, "uid": "u1"},
        {"summary": "Bread", "done": True, "uid": "u2"},
    ]


class _Client:
    connected = True

    def __init__(self) -> None:
        self.results: list[tuple[str, bool, str]] = []
        self.pushed_states: list[list[dict[str, Any]]] = []

    def config(self, ns: str, key: str) -> str:
        return ""

    async def async_send_action_result(self, req_id: str, ok: bool, error: str = "") -> None:
        self.results.append((req_id, ok, error))

    async def async_push_entity_states(self, states: list[dict[str, Any]]) -> None:
        self.pushed_states.append(states)


async def test_todo_update_item_dispatches_strips_disallowed_and_refreshes(hass: HomeAssistant) -> None:
    calls: list[ServiceCall] = []
    hass.services.async_register("todo", "update_item", AsyncMock(side_effect=calls.append))
    hass.services.async_register(
        "todo",
        "get_items",
        AsyncMock(return_value={TODO: {"items": [{"uid": "u1", "summary": "Milk", "status": "completed"}]}}),
        supports_response=SupportsResponse.ONLY,
    )
    hass.states.async_set(TODO, "0", {"supported_features": int(T.UPDATE_TODO_ITEM)})

    client = _Client()
    sync = WidgetEntitySync(hass, client, [], [TODO])  # type: ignore[arg-type]
    sync._todo_items[TODO] = [{"uid": "u1", "summary": "Milk", "done": False}]

    await sync._async_handle_action(
        {
            "req_id": "r1",
            "entity_id": TODO,
            "domain": "todo",
            "service": "update_item",
            "data": {"item": "u1", "status": "completed", "rename": "Hacked", "description": "Nope"},
        }
    )

    assert client.results == [("r1", True, "")]
    assert len(calls) == 1
    assert calls[0].data == {"entity_id": TODO, "item": "u1", "status": "completed"}
    assert len(client.pushed_states) == 1


@pytest.mark.parametrize(
    ("service", "data"),
    [
        ("add_item", {"item": "Eggs"}),
        ("remove_item", {"item": "u1"}),
        ("update_item", {"item": "u1", "status": "invalid"}),
        ("update_item", {"item": "unknown_id", "status": "completed"}),
    ],
)
async def test_todo_disallowed_service_or_data_is_rejected(
    hass: HomeAssistant, service: str, data: dict[str, Any]
) -> None:
    client = _Client()
    sync = WidgetEntitySync(hass, client, [], [TODO])  # type: ignore[arg-type]
    sync._todo_items[TODO] = [{"uid": "u1", "summary": "Milk", "done": False}]
    await sync._async_handle_action(
        {"req_id": "r1", "entity_id": TODO, "domain": "todo", "service": service, "data": data}
    )
    assert len(client.results) == 1
    assert client.results[0][1] is False
