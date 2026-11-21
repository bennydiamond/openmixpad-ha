"""Sync Home Assistant sensor/binary_sensor/weather catalog and live widget states to the MixPad."""

from __future__ import annotations

import json
import logging
from collections.abc import Iterable
from datetime import timedelta
from typing import Any

from homeassistant.core import Event, HomeAssistant, State, callback
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.event import async_track_state_change_event, async_track_time_interval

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
        # Location never leaves Home Assistant: person / device_tracker widgets show the zone name only.
        "latitude",
        "longitude",
        "altitude",
        "vertical_accuracy",
        "course",
        "speed",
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


_FORECAST_KEEP_KEYS = (
    "datetime",
    "condition",
    "temperature",
    "templow",
    "precipitation",
    "precipitation_probability",
    "humidity",
    "wind_speed",
    "wind_bearing",
)


def _compact_forecast_entries(forecast: Any, limit: int = 7) -> list[dict[str, Any]]:
    if not isinstance(forecast, list):
        return []
    out: list[dict[str, Any]] = []
    for item in forecast[:limit]:
        if not isinstance(item, dict):
            continue
        compact: dict[str, Any] = {}
        for k in _FORECAST_KEEP_KEYS:
            v = item.get(k)
            if isinstance(v, (str, int, float)) and not isinstance(v, bool):
                compact[k] = v
        if compact:
            out.append(compact)
    return out


def _extract_hi_lo_from_forecast(forecast: Any) -> tuple[float | None, float | None]:
    if not isinstance(forecast, list) or not forecast:
        return None, None
    hi_val: float | None = None
    lo_val: float | None = None
    for item in forecast[:2]:
        if not isinstance(item, dict):
            continue
        if hi_val is None:
            hi = item.get("temperature")
            if isinstance(hi, (int, float)) and not isinstance(hi, bool):
                hi_val = float(hi)
        if lo_val is None:
            lo = item.get("templow")
            if isinstance(lo, (int, float)) and not isinstance(lo, bool):
                lo_val = float(lo)
        if hi_val is not None and lo_val is not None:
            break
    return hi_val, lo_val


def _source_friendly_name(hass: Any, attrs: Any) -> str:
    """Friendly name of the tracker entity named in a person's `source` attribute, or ''.

    The device only knows the entities in the allowlist, so it cannot look this up itself.
    """
    source = str(attrs.get("source") or "").strip()
    if hass is None or not source:
        return ""
    src_state = hass.states.get(source)
    if src_state is None:
        return ""
    return str(src_state.attributes.get("friendly_name") or "").strip()


def serialize_entity_state(
    st: State,
    hass: HomeAssistant | None = None,
    weather_forecast: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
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

    cleaned = _clean_attributes(dict(attrs))
    unit = str(attrs.get("unit_of_measurement") or "")
    if st.entity_id.startswith("weather."):
        if not unit:
            unit = str(attrs.get("temperature_unit") or "")
        forecast_list = (
            weather_forecast if weather_forecast is not None else _compact_forecast_entries(attrs.get("forecast"))
        )
        hi, lo = _extract_hi_lo_from_forecast(forecast_list)
        if hi is not None:
            cleaned["temp_high"] = hi
        if lo is not None:
            cleaned["temp_low"] = lo
        if forecast_list:
            cleaned["forecast"] = forecast_list
    elif st.entity_id.startswith(("person.", "device_tracker.", "media_player.")):
        # The picture's address only, never its bytes: the device fetches and scales the image itself. For a media
        # player this is the album art, and the address changes with the track.
        picture = attrs.get("entity_picture")
        if isinstance(picture, str) and picture.strip():
            cleaned["entity_picture"] = picture.strip()
        if st.entity_id.startswith("person."):
            source_name = _source_friendly_name(hass, attrs)
            if source_name:
                cleaned["source_name"] = source_name
    elif st.entity_id.startswith("climate.") and not unit:
        unit = str(attrs.get("temperature_unit") or "")
        if not unit and hass is not None:
            unit = str(hass.config.units.temperature_unit or "")

    return {
        "entity_id": st.entity_id,
        "name": str(attrs.get("friendly_name") or st.entity_id),
        "state": _format_state_with_precision(hass, st),
        "unit": unit,
        "device_class": device_class,
        "state_class": str(attrs.get("state_class") or ""),
        "icon": icon,
        "icon_svg": icon_svg,
        "attributes": cleaned,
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
        self._unsub_weather_timer: Any = None
        self._weather_forecasts: dict[str, list[dict[str, Any]]] = {}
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
        self._unsub_weather_timer = async_track_time_interval(self._hass, self._on_weather_timer, timedelta(minutes=30))
        self._on_client_update()

    def stop(self) -> None:
        if self._unsub_states is not None:
            self._unsub_states()
            self._unsub_states = None
        if self._unsub_client is not None:
            self._unsub_client()
            self._unsub_client = None
        if self._unsub_weather_timer is not None:
            self._unsub_weather_timer()
            self._unsub_weather_timer = None
        self._client.on_entities_request = None

    @callback
    def _on_weather_timer(self, _now: Any) -> None:
        weather_ids = tuple(eid for eid in self._tracked_ids if eid.startswith("weather."))
        if weather_ids and self._client.connected:
            self._hass.async_create_task(self._async_refresh_and_push_weather(weather_ids))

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
        eid = new_state.entity_id
        payload = [serialize_entity_state(new_state, self._hass, self._weather_forecasts.get(eid))]
        self._hass.async_create_task(self._async_safe_push_states(payload))
        if eid.startswith("weather.") and new_state.state not in ("unavailable", "unknown"):
            old_state = event.data.get("old_state")
            became_available = old_state is None or old_state.state in ("unavailable", "unknown")
            if eid not in self._weather_forecasts or became_available:
                self._hass.async_create_task(self._async_refresh_and_push_weather((eid,)))

    async def _async_refresh_weather_forecasts(self, entity_ids: Iterable[str]) -> bool:
        weather_ids = [
            eid
            for eid in entity_ids
            if eid.startswith("weather.")
            and (st := self._hass.states.get(eid)) is not None
            and st.state not in ("unavailable", "unknown")
        ]
        if not weather_ids or not self._hass.services.has_service("weather", "get_forecasts"):
            return False
        changed = False
        for eid in weather_ids:
            try:
                resp = await self._hass.services.async_call(
                    "weather",
                    "get_forecasts",
                    {"entity_id": eid, "type": "daily"},
                    blocking=True,
                    return_response=True,
                )
            except Exception as err:  # noqa: BLE001
                _LOGGER.debug("Could not fetch daily forecast for %s: %s", eid, err)
                continue
            if isinstance(resp, dict):
                entry = resp.get(eid)
                if isinstance(entry, dict):
                    compact = _compact_forecast_entries(entry.get("forecast"))
                    if compact and self._weather_forecasts.get(eid) != compact:
                        self._weather_forecasts[eid] = compact
                        changed = True
        return changed

    async def _async_refresh_and_push_weather(self, weather_ids: tuple[str, ...]) -> None:
        if await self._async_refresh_weather_forecasts(weather_ids):
            await self._async_push_tracked_states(weather_ids)

    async def async_push_catalog(self) -> None:
        if not self._client.connected:
            return
        await self._async_refresh_weather_forecasts(self._allowed_ids)
        entities = [
            serialize_entity_state(st, self._hass, self._weather_forecasts.get(eid))
            for eid in sorted(self._allowed_ids)
            if (st := self._hass.states.get(eid)) is not None
        ]
        try:
            await self._client.async_push_entities(entities)
        except MixpadError as err:
            _LOGGER.debug("Could not push HA entity catalog: %s", err)

    async def _async_push_tracked_states(self, entity_ids: tuple[str, ...]) -> None:
        await self._async_refresh_weather_forecasts(entity_ids)
        states = []
        for eid in entity_ids:
            st = self._hass.states.get(eid)
            if st is not None:
                states.append(serialize_entity_state(st, self._hass, self._weather_forecasts.get(eid)))
        if states:
            await self._async_safe_push_states(states)

    async def _async_safe_push_states(self, states: list[dict[str, Any]]) -> None:
        try:
            await self._client.async_push_entity_states(states)
        except MixpadError as err:
            _LOGGER.debug("Could not push HA entity states: %s", err)
