"""The repair issue of a device that stays unreachable."""

from __future__ import annotations

from collections.abc import Callable

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import CONF_HOST
from homeassistant.core import HassJob, HomeAssistant, callback
from homeassistant.helpers import issue_registry as ir
from homeassistant.helpers.event import async_call_later
from homeassistant.util.hass_dict import HassKey

from .const import DOMAIN, OFFLINE_ISSUE_DELAY

# What to undo for each offline entry. Kept here, not with the entry's client: a device that is down when Home
# Assistant starts has no client, and each retry of the setup must not start the delay again.
_WATCHES: HassKey[dict[str, Callable[[], None]]] = HassKey(f"{DOMAIN}_offline")


def _issue_id(entry: ConfigEntry) -> str:
    return f"device_offline_{entry.entry_id}"


@callback
def async_mark_offline(hass: HomeAssistant, entry: ConfigEntry) -> None:
    """Raise the issue if the device is still offline after the delay."""
    watches = hass.data.setdefault(_WATCHES, {})
    if entry.entry_id in watches:
        return

    @callback
    def _create_issue(_now: object) -> None:
        ir.async_create_issue(
            hass,
            DOMAIN,
            _issue_id(entry),
            is_fixable=False,
            severity=ir.IssueSeverity.WARNING,
            learn_more_url=f"homeassistant://config/integrations/integration/{DOMAIN}",
            translation_key="device_offline",
            translation_placeholders={"name": entry.title, "host": entry.data[CONF_HOST]},
        )

    @callback
    def _state_changed() -> None:
        if entry.disabled_by:
            async_clear_offline(hass, entry)

    cancel_timer = async_call_later(hass, OFFLINE_ISSUE_DELAY, HassJob(_create_issue, cancel_on_shutdown=True))
    stop_listening = entry.async_on_state_change(_state_changed)

    def _undo() -> None:
        cancel_timer()
        stop_listening()

    watches[entry.entry_id] = _undo


@callback
def async_clear_offline(hass: HomeAssistant, entry: ConfigEntry) -> None:
    if undo := hass.data.get(_WATCHES, {}).pop(entry.entry_id, None):
        undo()
    ir.async_delete_issue(hass, DOMAIN, _issue_id(entry))
