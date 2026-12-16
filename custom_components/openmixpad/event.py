"""The front button as an event: click, double click, triple click and hold."""

from __future__ import annotations

from homeassistant.components.event import EventDeviceClass, EventEntity
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from . import MixpadConfigEntry
from .entity import MixpadEntity

# The device reports every step of a gesture: press, release, the gesture itself, and a hold_tick every ~120 ms
# during a hold. Only the gestures are events; press, release and hold_tick would be noise (a 2 s hold alone
# is 16 ticks), and "hold_release" already carries the whole duration.
GESTURES = ["single_click", "double_click", "triple_click", "hold_start", "hold_release"]
NOTIFICATION_EVENT_TYPES = ["action", "dismiss"]


async def async_setup_entry(
    hass: HomeAssistant, entry: MixpadConfigEntry, async_add_entities: AddConfigEntryEntitiesCallback
) -> None:
    async_add_entities([MixpadButtonEvent(entry.runtime_data), MixpadNotificationEvent(entry.runtime_data)])


class MixpadButtonEvent(MixpadEntity, EventEntity):
    _attr_device_class = EventDeviceClass.BUTTON
    _attr_translation_key = "button"
    _attr_event_types = GESTURES

    def __init__(self, client) -> None:
        super().__init__(client, "button")

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        self.async_on_remove(self.client.add_button_listener(self._on_gesture))

    @callback
    def _on_gesture(self, gesture: str, duration_ms: int) -> None:
        if gesture in GESTURES:
            self._trigger_event(gesture, {"duration_ms": duration_ms})
            self.async_write_ha_state()


class MixpadNotificationEvent(MixpadEntity, EventEntity):
    """Notification action/dismissal event entity complementing openmixpad_notification_action."""

    _attr_translation_key = "notification"
    _attr_event_types = NOTIFICATION_EVENT_TYPES

    def __init__(self, client) -> None:
        super().__init__(client, "notification")

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        self.async_on_remove(self.client.add_notification_listener(self._on_notification))

    @callback
    def _on_notification(self, payload: dict) -> None:
        action = str(payload.get("action") or "")
        if not action:
            return
        ev_type = "dismiss" if action == "dismiss" else "action"
        self._trigger_event(
            ev_type,
            {
                "tag": str(payload.get("tag") or ""),
                "action": action,
                "severity": str(payload.get("severity") or ""),
            },
        )
        self.async_write_ha_state()
