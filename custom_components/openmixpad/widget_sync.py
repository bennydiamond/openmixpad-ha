"""Sync Home Assistant sensor/binary_sensor catalog and live widget states to the MixPad."""

from __future__ import annotations

import json
import logging
from collections.abc import Iterable
from typing import Any

from homeassistant.core import Event, HomeAssistant, State, callback
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.event import async_track_state_change_event

from .api import MixpadClient, MixpadError
from .mdi import default_icon_for_entity, resolve_mdi_svg_path

_LOGGER = logging.getLogger(__name__)

_SKIP_ATTR_KEYS = frozenset(
    {
        "friendly_name",
        "icon",
        "unit_of_measurement",
        "device_class",
        "state_class",
        "entity_picture",
        "supported_features",
    }
)


def _clean_attributes(attrs: dict[str, Any]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for k, v in attrs.items():
        if k in _SKIP_ATTR_KEYS:
            continue
        if isinstance(v, (str, int, float, bool)):
            out[k] = v
    return out


def _format_state_with_precision(hass: HomeAssistant | None, st: State) -> str:
    if hass is None:
        return st.state
    reg_entry = er.async_get(hass).async_get(st.entity_id)
    if reg_entry is None:
        return st.state
    sensor_opts = reg_entry.options.get("sensor", {})
    precision = sensor_opts.get("display_precision")
    if precision is None:
        precision = sensor_opts.get("suggested_display_precision")
    if isinstance(precision, int) and precision >= 0:
        try:
            return f"{float(st.state):.{precision}f}"
        except ValueError:
            pass
    return st.state


def serialize_entity_state(st: State, hass: HomeAssistant | None = None) -> dict[str, Any]:
    """Serialize a Home Assistant State object for MixPad widget consumption."""
    attrs = st.attributes
    device_class = str(attrs.get("device_class") or "")
    icon = str(attrs.get("icon") or "").strip()
    if not icon:
        icon = default_icon_for_entity(st.entity_id, device_class, st.state)
    icon_svg = resolve_mdi_svg_path(icon)
    if not icon_svg:
        fallback = default_icon_for_entity(st.entity_id, device_class, st.state)
        if fallback != icon:
            icon_svg = resolve_mdi_svg_path(fallback)

    return {
        "entity_id": st.entity_id,
        "name": str(attrs.get("friendly_name") or st.entity_id),
        "state": _format_state_with_precision(hass, st),
        "unit": str(attrs.get("unit_of_measurement") or ""),
        "device_class": device_class,
        "state_class": str(attrs.get("state_class") or ""),
        "icon": icon,
        "icon_svg": icon_svg,
        "attributes": _clean_attributes(dict(attrs)),
        "last_changed": st.last_changed.isoformat() if st.last_changed else "",
    }


def extract_ui_entity_ids(config: dict[str, Any]) -> list[str]:
    """Return sorted unique entity_ids referenced in config.ui (pages and main_page)."""
    ui_cfg = config.get("ui")
    if not isinstance(ui_cfg, dict):
        return []
    found: set[str] = set()

    def _collect_slots(slots: Any) -> None:
        if not isinstance(slots, list):
            return
        for slot in slots:
            if isinstance(slot, dict):
                eid = str(slot.get("entity_id") or "").strip()
                if eid:
                    found.add(eid)

    mp_raw = ui_cfg.get("main_page")
    if isinstance(mp_raw, str) and mp_raw.strip():
        try:
            mp = json.loads(mp_raw)
            if isinstance(mp, dict):
                _collect_slots(mp.get("slots"))
        except json.JSONDecodeError:
            pass

    pages_raw = ui_cfg.get("pages")
    if isinstance(pages_raw, str) and pages_raw.strip():
        try:
            pages = json.loads(pages_raw)
            if isinstance(pages, list):
                for page in pages:
                    if isinstance(page, dict):
                        _collect_slots(page.get("slots"))
        except json.JSONDecodeError:
            pass

    return sorted(found)


class WidgetEntitySync:
    """Maintains entity catalog sync and live state subscriptions for MixPad widgets."""

    def __init__(
        self,
        hass: HomeAssistant,
        client: MixpadClient,
        exposed_entities: Iterable[str] = (),
    ) -> None:
        self._hass = hass
        self._client = client
        self._allowed_ids: frozenset[str] = frozenset(
            eid.strip() for eid in exposed_entities if isinstance(eid, str) and eid.strip()
        )
        self._tracked_ids: tuple[str, ...] = ()
        self._unsub_states: Any = None
        self._unsub_client: Any = None
        self._was_connected = False

    def update_exposed_entities(self, exposed_entities: Iterable[str]) -> None:
        """Update the allowlist of exposed HA entities and push the new catalog."""
        self._allowed_ids = frozenset(eid.strip() for eid in exposed_entities if isinstance(eid, str) and eid.strip())
        self._on_client_update()
        if self._client.connected:
            self._hass.async_create_task(self.async_push_catalog())

    def start(self) -> None:
        self._client.on_entities_request = lambda: self._hass.async_create_task(self.async_push_catalog())
        self._unsub_client = self._client.add_listener(self._on_client_update)
        self._on_client_update()

    def stop(self) -> None:
        if self._unsub_states is not None:
            self._unsub_states()
            self._unsub_states = None
        if self._unsub_client is not None:
            self._unsub_client()
            self._unsub_client = None
        self._client.on_entities_request = None

    @callback
    def _on_client_update(self) -> None:
        connected = self._client.connected
        if connected and not self._was_connected:
            self._hass.async_create_task(self.async_push_catalog())
        self._was_connected = connected

        wanted = tuple(
            eid for eid in extract_ui_entity_ids(self._client.state.get("config", {})) if eid in self._allowed_ids
        )
        if wanted != self._tracked_ids:
            self._tracked_ids = wanted
            if self._unsub_states is not None:
                self._unsub_states()
                self._unsub_states = None
            if wanted:
                self._unsub_states = async_track_state_change_event(
                    self._hass, list(wanted), self._on_entity_state_changed
                )
                if connected:
                    self._hass.async_create_task(self._async_push_tracked_states(wanted))

    @callback
    def _on_entity_state_changed(self, event: Event) -> None:
        new_state = event.data.get("new_state")
        if not isinstance(new_state, State) or not self._client.connected:
            return
        payload = [serialize_entity_state(new_state, self._hass)]
        self._hass.async_create_task(self._async_safe_push_states(payload))

    async def async_push_catalog(self) -> None:
        if not self._client.connected:
            return
        entities = [
            serialize_entity_state(st, self._hass)
            for eid in sorted(self._allowed_ids)
            if (st := self._hass.states.get(eid)) is not None
        ]
        try:
            await self._client.async_push_entities(entities)
        except MixpadError as err:
            _LOGGER.debug("Could not push HA entity catalog: %s", err)

    async def _async_push_tracked_states(self, entity_ids: tuple[str, ...]) -> None:
        states = []
        for eid in entity_ids:
            st = self._hass.states.get(eid)
            if st is not None:
                states.append(serialize_entity_state(st, self._hass))
        if states:
            await self._async_safe_push_states(states)

    async def _async_safe_push_states(self, states: list[dict[str, Any]]) -> None:
        try:
            await self._client.async_push_entity_states(states)
        except MixpadError as err:
            _LOGGER.debug("Could not push HA entity states: %s", err)
