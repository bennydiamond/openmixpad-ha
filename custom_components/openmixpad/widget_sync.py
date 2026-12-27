"""Sync Home Assistant sensor/binary_sensor/weather catalog and live widget states to the MixPad."""

from __future__ import annotations

import json
import logging
from collections.abc import Iterable
from datetime import date, datetime, timedelta
from typing import Any

from homeassistant.const import EVENT_CORE_CONFIG_UPDATE
from homeassistant.core import Event, HomeAssistant, State, callback
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import area_registry as ar
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.event import async_track_state_change_event, async_track_time_interval
from homeassistant.util import dt as dt_util

from .action_limiter import ActionLimiter
from .api import MixpadClient, MixpadError
from .const import SUPPORTED_CONTROLLABLE_DOMAINS
from .icons import EntityIcons
from .mdi import default_icon_for_entity, resolve_mdi_svg_path
from .state_words import StateWords, locale_payload

_SENSITIVE_ACTION_KEYS = frozenset({"code", "pin", "password", "token"})
_MAX_PICKER_ITEMS = 30
_MAX_PICKER_ITEM_LEN = 60

_COVER_ALLOWED_SERVICES: dict[str, frozenset[str]] = {
    "open_cover": frozenset(),
    "close_cover": frozenset(),
    "stop_cover": frozenset(),
    "toggle": frozenset(),
    "set_cover_position": frozenset({"position"}),
    "open_cover_tilt": frozenset(),
    "close_cover_tilt": frozenset(),
    "stop_cover_tilt": frozenset(),
    "set_cover_tilt_position": frozenset({"tilt_position"}),
}

_VALVE_ALLOWED_SERVICES: dict[str, frozenset[str]] = {
    "open_valve": frozenset(),
    "close_valve": frozenset(),
    "stop_valve": frozenset(),
    "toggle": frozenset(),
    "set_valve_position": frozenset({"position"}),
}

_FAN_ALLOWED_SERVICES: dict[str, frozenset[str]] = {
    "turn_on": frozenset(),
    "turn_off": frozenset(),
    "toggle": frozenset(),
    "set_percentage": frozenset({"percentage"}),
    "oscillate": frozenset({"oscillating"}),
    "set_direction": frozenset({"direction"}),
    "set_preset_mode": frozenset({"preset_mode"}),
}

# The icons Home Assistant's own fan dialog draws on its buttons, sent with a controllable fan so the device's popup
# matches it: one per speed of a three-speed fan, off, the oscillation arrow, and the direction arrows.
_FAN_CONTROL_ICONS: dict[str, str] = {
    "speed_1": "mdi:fan-speed-1",
    "speed_2": "mdi:fan-speed-2",
    "speed_3": "mdi:fan-speed-3",
    "off": "mdi:fan-off",
    "oscillate": "mdi:arrow-oscillating",
    "forward": "mdi:rotate-right",
    "reverse": "mdi:rotate-left",
}

_CLIMATE_ALLOWED_SERVICES: dict[str, frozenset[str]] = {
    "set_temperature": frozenset({"temperature", "target_temp_low", "target_temp_high"}),
    "set_hvac_mode": frozenset({"hvac_mode"}),
    "set_humidity": frozenset({"humidity"}),
    "set_fan_mode": frozenset({"fan_mode"}),
    "set_preset_mode": frozenset({"preset_mode"}),
    "set_swing_mode": frozenset({"swing_mode"}),
    "set_swing_horizontal_mode": frozenset({"swing_horizontal_mode"}),
    "turn_on": frozenset(),
    "turn_off": frozenset(),
}

# The attribute that lists the choices of each mode service, and the argument that carries the choice.
_CLIMATE_MODE_ARGS: dict[str, tuple[str, str]] = {
    "hvac_mode": ("hvac_modes", "hvac_mode"),
    "fan_mode": ("fan_modes", "fan_mode"),
    "preset_mode": ("preset_modes", "preset_mode"),
    "swing_mode": ("swing_modes", "swing_mode"),
    "swing_horizontal_mode": ("swing_horizontal_modes", "swing_horizontal_mode"),
}

# The icons Home Assistant's own thermostat dialog draws on its mode buttons, sent with a controllable climate entity.
_CLIMATE_CONTROL_ICONS: dict[str, str] = {
    "hvac_off": "mdi:power",
    "hvac_heat": "mdi:fire",
    "hvac_cool": "mdi:snowflake",
    "hvac_heat_cool": "mdi:sun-snowflake-variant",
    "hvac_auto": "mdi:thermostat-auto",
    "hvac_dry": "mdi:water-percent",
    "hvac_fan_only": "mdi:fan",
}

_HUMIDIFIER_ALLOWED_SERVICES: dict[str, frozenset[str]] = {
    "turn_on": frozenset(),
    "turn_off": frozenset(),
    "toggle": frozenset(),
    "set_humidity": frozenset({"humidity"}),
    "set_mode": frozenset({"mode"}),
}

_WATER_HEATER_ALLOWED_SERVICES: dict[str, frozenset[str]] = {
    "turn_on": frozenset(),
    "turn_off": frozenset(),
    "set_temperature": frozenset({"temperature"}),
    "set_operation_mode": frozenset({"operation_mode"}),
    "set_away_mode": frozenset({"away_mode"}),
}

_VACUUM_ALLOWED_SERVICES: dict[str, frozenset[str]] = {
    "start": frozenset(),
    "pause": frozenset(),
    "stop": frozenset(),
    "return_to_base": frozenset(),
    "locate": frozenset(),
    "clean_spot": frozenset(),
    "clean_area": frozenset({"cleaning_area_id"}),
    "turn_on": frozenset(),
    "turn_off": frozenset(),
    "set_fan_speed": frozenset({"fan_speed"}),
}

_LAWN_MOWER_ALLOWED_SERVICES: dict[str, frozenset[str]] = {
    "start_mowing": frozenset(),
    "pause": frozenset(),
    "dock": frozenset(),
    "stop": frozenset(),
}

_ALARM_ALLOWED_SERVICES: dict[str, frozenset[str]] = {
    "alarm_disarm": frozenset(),
    "alarm_arm_home": frozenset(),
    "alarm_arm_away": frozenset(),
    "alarm_arm_night": frozenset(),
    "alarm_arm_vacation": frozenset(),
    "alarm_arm_custom_bypass": frozenset(),
    "alarm_trigger": frozenset(),
}

_LOCK_ALLOWED_SERVICES: dict[str, frozenset[str]] = {
    "lock": frozenset(),
    "unlock": frozenset(),
    "open": frozenset(),
}

_TODO_ALLOWED_SERVICES: dict[str, frozenset[str]] = {
    "update_item": frozenset({"item", "status"}),
}

_TOGGLE_ALLOWED_SERVICES: dict[str, frozenset[str]] = {
    "turn_on": frozenset(),
    "turn_off": frozenset(),
    "toggle": frozenset(),
}

# One-shot domains take no data at all. A script is started with `script.turn_on`, which returns at once (the
# per-script service waits for the script to finish) and is never given `variables`: a wall panel has no way to ask.
_BUTTON_ALLOWED_SERVICES: dict[str, frozenset[str]] = {"press": frozenset()}
_SCENE_ALLOWED_SERVICES: dict[str, frozenset[str]] = {"turn_on": frozenset()}
_SCRIPT_ALLOWED_SERVICES: dict[str, frozenset[str]] = {"turn_on": frozenset(), "turn_off": frozenset()}

_AUTOMATION_ALLOWED_SERVICES: dict[str, frozenset[str]] = {
    "turn_on": frozenset(),
    "turn_off": frozenset(),
    "toggle": frozenset(),
    "trigger": frozenset({"skip_condition"}),
}

_LIGHT_ALLOWED_SERVICES: dict[str, frozenset[str]] = {
    "turn_on": frozenset({"brightness_pct", "brightness", "color_temp_kelvin", "rgb_color", "effect", "transition"}),
    "turn_off": frozenset({"transition"}),
    "toggle": frozenset(),
}

_MEDIA_PLAYER_ALLOWED_SERVICES: dict[str, frozenset[str]] = {
    "media_play": frozenset(),
    "media_pause": frozenset(),
    "media_play_pause": frozenset(),
    "media_stop": frozenset(),
    "media_next_track": frozenset(),
    "media_previous_track": frozenset(),
    "media_seek": frozenset({"seek_position"}),
    "volume_set": frozenset({"volume_level"}),
    "volume_up": frozenset(),
    "volume_down": frozenset(),
    "volume_mute": frozenset({"is_volume_muted"}),
    "turn_on": frozenset(),
    "turn_off": frozenset(),
    "select_source": frozenset({"source"}),
    "select_sound_mode": frozenset({"sound_mode"}),
    "shuffle_set": frozenset({"shuffle"}),
    "repeat_set": frozenset({"repeat"}),
}

_TIMER_ALLOWED_SERVICES: dict[str, frozenset[str]] = {
    "start": frozenset({"duration"}),
    "pause": frozenset(),
    "cancel": frozenset(),
    "finish": frozenset(),
    "change": frozenset({"duration"}),
}

_COUNTER_ALLOWED_SERVICES: dict[str, frozenset[str]] = {
    "increment": frozenset(),
    "decrement": frozenset(),
    "reset": frozenset(),
    "set_value": frozenset({"value"}),
}

_SIREN_ALLOWED_SERVICES: dict[str, frozenset[str]] = {
    "turn_on": frozenset({"tone", "volume_level", "duration"}),
    "turn_off": frozenset(),
    "toggle": frozenset(),
}

_REMOTE_ALLOWED_SERVICES: dict[str, frozenset[str]] = {
    "turn_on": frozenset({"activity"}),
    "turn_off": frozenset(),
    "toggle": frozenset(),
}

_UPDATE_ALLOWED_SERVICES: dict[str, frozenset[str]] = {
    "install": frozenset({"backup"}),
    "skip": frozenset(),
    "clear_skipped": frozenset(),
}

_NUMBER_ALLOWED_SERVICES: dict[str, frozenset[str]] = {
    "set_value": frozenset({"value"}),
}

_SELECT_ALLOWED_SERVICES: dict[str, frozenset[str]] = {
    "select_option": frozenset({"option"}),
}

_DATE_ALLOWED_SERVICES: dict[str, frozenset[str]] = {
    "set_value": frozenset({"date"}),
}

_TIME_ALLOWED_SERVICES: dict[str, frozenset[str]] = {
    "set_value": frozenset({"time"}),
}

_DATETIME_ALLOWED_SERVICES: dict[str, frozenset[str]] = {
    "set_value": frozenset({"datetime"}),
}

_INPUT_DATETIME_ALLOWED_SERVICES: dict[str, frozenset[str]] = {
    "set_datetime": frozenset({"date", "time", "datetime"}),
}


def redact_action_data(data: Any) -> dict[str, Any]:
    """Return a copy of action service_data with secret keys replaced by '***'."""
    if not isinstance(data, dict):
        return {}
    out: dict[str, Any] = {}
    for k, v in data.items():
        ks = str(k)
        if ks.lower() in _SENSITIVE_ACTION_KEYS:
            out[ks] = "***"
        elif isinstance(v, dict):
            out[ks] = redact_action_data(v)
        else:
            out[ks] = v
    return out


def _redact_error_text(text: str, data: Any) -> str:
    if not isinstance(data, dict) or not text:
        return text
    for k, v in data.items():
        if str(k).lower() in _SENSITIVE_ACTION_KEYS and isinstance(v, str) and v:
            text = text.replace(v, "***")
    return text


def _bounded_string_list(
    raw: Any,
    *,
    max_items: int = _MAX_PICKER_ITEMS,
    max_len: int = _MAX_PICKER_ITEM_LEN,
) -> list[str]:
    if not isinstance(raw, (list, tuple)):
        return []
    out: list[str] = []
    for item in raw:
        if isinstance(item, str):
            s = item.strip()[:max_len]
            if s:
                out.append(s)
                if len(out) >= max_items:
                    break
    return out


def _mired_to_kelvin(raw: Any) -> int | None:
    if isinstance(raw, (int, float)) and not isinstance(raw, bool) and raw > 0:
        return round(1_000_000 / raw)
    return None


def _validate_light_service_data(hass: HomeAssistant, entity_id: str, service_data: dict[str, Any]) -> str | None:
    """Validate and clamp light service arguments in-place; returns error message on invalid input."""
    st = hass.states.get(entity_id)
    attrs = st.attributes if st is not None else {}

    if "brightness_pct" in service_data:
        val = service_data["brightness_pct"]
        if not isinstance(val, (int, float)) or isinstance(val, bool):
            return "invalid brightness_pct"
        service_data["brightness_pct"] = max(0, min(100, round(val)))

    if "brightness" in service_data:
        val = service_data["brightness"]
        if not isinstance(val, (int, float)) or isinstance(val, bool):
            return "invalid brightness"
        service_data["brightness"] = max(0, min(255, round(val)))

    if "color_temp_kelvin" in service_data:
        val = service_data["color_temp_kelvin"]
        if not isinstance(val, (int, float)) or isinstance(val, bool) or val <= 0:
            return "invalid color_temp_kelvin"
        kelvin = round(val)
        lo = attrs.get("min_color_temp_kelvin") or _mired_to_kelvin(attrs.get("max_mireds"))
        hi = attrs.get("max_color_temp_kelvin") or _mired_to_kelvin(attrs.get("min_mireds"))
        if isinstance(lo, (int, float)) and lo > 0:
            kelvin = max(round(lo), kelvin)
        if isinstance(hi, (int, float)) and hi > 0:
            kelvin = min(round(hi), kelvin)
        service_data["color_temp_kelvin"] = kelvin

    if "rgb_color" in service_data:
        rgb = service_data["rgb_color"]
        if (
            not isinstance(rgb, (list, tuple))
            or len(rgb) != 3
            or any(not isinstance(c, (int, float)) or isinstance(c, bool) for c in rgb)
        ):
            return "invalid rgb_color"
        service_data["rgb_color"] = [max(0, min(255, round(c))) for c in rgb]

    if "effect" in service_data:
        eff = service_data["effect"]
        if not isinstance(eff, str) or not eff.strip():
            return "invalid effect"
        eff = eff.strip()
        allowed_effects = attrs.get("effect_list")
        if isinstance(allowed_effects, (list, tuple)) and eff not in allowed_effects:
            return "effect is not in effect_list"
        service_data["effect"] = eff

    if "transition" in service_data:
        tr = service_data["transition"]
        if not isinstance(tr, (int, float)) or isinstance(tr, bool) or tr < 0:
            return "invalid transition"
        service_data["transition"] = max(0.0, min(10.0, float(tr)))

    return None


def _validate_valve_service_data(service_data: dict[str, Any]) -> str | None:
    """Validate and clamp valve service arguments in-place; returns error message on invalid input."""
    if "position" in service_data:
        val = service_data["position"]
        if not isinstance(val, (int, float)) or isinstance(val, bool):
            return "invalid position"
        service_data["position"] = max(0, min(100, round(val)))
    return None


def _is_valid_timer_duration(raw: Any, *, allow_signed: bool) -> bool:
    if isinstance(raw, int) and not isinstance(raw, bool):
        return (-86400 <= raw <= 86400) if allow_signed else (0 <= raw <= 86400)
    if not isinstance(raw, str):
        return False
    s = raw.strip()
    if not s:
        return False
    if s[0] in ("+", "-"):
        if not allow_signed:
            return False
        s = s[1:]
    parts = s.split(":")
    if len(parts) != 3 or any(not p.isdigit() for p in parts):
        return False
    hh, mm, ss = (int(p) for p in parts)
    return 0 <= hh <= 999 and 0 <= mm <= 59 and 0 <= ss <= 59


def _validate_timer_service_data(service: str, service_data: dict[str, Any]) -> str | None:
    """Validate timer service arguments in-place; returns error message on invalid input."""
    if service == "change":
        if "duration" not in service_data:
            return "missing duration"
        if not _is_valid_timer_duration(service_data["duration"], allow_signed=True):
            return "invalid duration"
    elif service == "start" and "duration" in service_data:
        if not _is_valid_timer_duration(service_data["duration"], allow_signed=False):
            return "invalid duration"
    return None


def _validate_counter_service_data(
    hass: HomeAssistant, entity_id: str, service: str, service_data: dict[str, Any]
) -> str | None:
    """Validate and clamp counter service arguments in-place; returns error message on invalid input."""
    if service != "set_value":
        return None
    if "value" not in service_data:
        return "missing value"
    val = service_data["value"]
    if not isinstance(val, (int, float)) or isinstance(val, bool):
        return "invalid value"
    ival = round(val)
    st = hass.states.get(entity_id)
    attrs = st.attributes if st is not None else {}
    lo = attrs.get("minimum")
    hi = attrs.get("maximum")
    if isinstance(lo, (int, float)) and not isinstance(lo, bool):
        ival = max(round(lo), ival)
    if isinstance(hi, (int, float)) and not isinstance(hi, bool):
        ival = min(round(hi), ival)
    service_data["value"] = ival
    return None


def _siren_tones(raw: Any) -> list[str]:
    if isinstance(raw, dict):
        return sorted(str(k).strip()[:_MAX_PICKER_ITEM_LEN] for k in raw if str(k).strip())[:_MAX_PICKER_ITEMS]
    return _bounded_string_list(raw)


def _validate_siren_service_data(hass: HomeAssistant, entity_id: str, service_data: dict[str, Any]) -> str | None:
    """Validate and clamp siren service arguments in-place; returns error message on invalid input."""
    st = hass.states.get(entity_id)
    attrs = st.attributes if st is not None else {}

    if "tone" in service_data:
        tone = service_data["tone"]
        if not isinstance(tone, str) or not tone.strip():
            return "invalid tone"
        tone = tone.strip()
        tones = _siren_tones(attrs.get("available_tones"))
        if not tones or tone not in tones:
            return "tone is not in available_tones"
        service_data["tone"] = tone

    if "volume_level" in service_data:
        vol = service_data["volume_level"]
        if not isinstance(vol, (int, float)) or isinstance(vol, bool):
            return "invalid volume_level"
        service_data["volume_level"] = max(0.0, min(1.0, float(vol)))

    if "duration" in service_data:
        dur = service_data["duration"]
        if not isinstance(dur, (int, float)) or isinstance(dur, bool):
            return "invalid duration"
        service_data["duration"] = max(1, min(300, round(dur)))

    return None


def _validate_remote_service_data(hass: HomeAssistant, entity_id: str, service_data: dict[str, Any]) -> str | None:
    """Validate remote service arguments in-place; returns error message on invalid input."""
    if "activity" in service_data:
        act = service_data["activity"]
        if not isinstance(act, str) or not act.strip():
            return "invalid activity"
        act = act.strip()
        st = hass.states.get(entity_id)
        allowed = _bounded_string_list(st.attributes.get("activity_list")) if st is not None else []
        if act not in allowed:
            return "activity is not in activity_list"
        service_data["activity"] = act
    return None


def _validate_update_service_data(
    hass: HomeAssistant, entity_id: str, service: str, service_data: dict[str, Any]
) -> str | None:
    """Validate update service arguments in-place; returns error message on invalid input."""
    if service == "install" and "backup" in service_data:
        if not isinstance(service_data["backup"], bool):
            return "backup must be a boolean"
        from homeassistant.components.update import UpdateEntityFeature  # noqa: PLC0415

        st = hass.states.get(entity_id)
        features = int(st.attributes.get("supported_features") or 0) if st is not None else 0
        if not (features & UpdateEntityFeature.BACKUP):
            return "backup is not supported"
    return None


def _validate_number_service_data(hass: HomeAssistant, entity_id: str, service_data: dict[str, Any]) -> str | None:
    """Validate number/input_number `set_value` arguments against [min, max]."""
    if "value" not in service_data:
        return "missing value"
    val = service_data["value"]
    if not isinstance(val, (int, float)) or isinstance(val, bool):
        return "invalid value"
    fval = float(val)
    st = hass.states.get(entity_id)
    attrs = st.attributes if st is not None else {}
    lo = attrs.get("min")
    hi = attrs.get("max")
    if isinstance(lo, (int, float)) and not isinstance(lo, bool) and fval < float(lo):
        return "value below min"
    if isinstance(hi, (int, float)) and not isinstance(hi, bool) and fval > float(hi):
        return "value above max"
    service_data["value"] = fval
    return None


def _validate_select_service_data(hass: HomeAssistant, entity_id: str, service_data: dict[str, Any]) -> str | None:
    """Validate select/input_select `select_option` against entity `options`."""
    opt = service_data.get("option")
    if not isinstance(opt, str) or not opt.strip():
        return "invalid option"
    st = hass.states.get(entity_id)
    allowed = _bounded_string_list(st.attributes.get("options"), max_items=32, max_len=48) if st is not None else []
    if not allowed or opt not in allowed:
        return "option is not in options"
    service_data["option"] = opt
    return None


def _is_valid_iso_date(raw: Any) -> bool:
    from datetime import date  # noqa: PLC0415

    if not isinstance(raw, str) or len(raw.strip()) != 10:
        return False
    try:
        date.fromisoformat(raw.strip())
    except ValueError:
        return False
    return True


def _is_valid_iso_time(raw: Any) -> bool:
    from datetime import time  # noqa: PLC0415

    if not isinstance(raw, str) or not raw.strip():
        return False
    try:
        time.fromisoformat(raw.strip())
    except ValueError:
        return False
    return True


def _is_valid_iso_datetime(raw: Any) -> bool:
    from datetime import datetime  # noqa: PLC0415

    if not isinstance(raw, str) or "T" not in raw.strip() and " " not in raw.strip():
        return False
    try:
        datetime.fromisoformat(raw.strip())
    except ValueError:
        return False
    return True


def _validate_datetime_domain_service_data(
    hass: HomeAssistant, entity_id: str, domain: str, service_data: dict[str, Any]
) -> str | None:
    """Validate date, time, datetime, and input_datetime service arguments."""
    if domain == "date":
        if not _is_valid_iso_date(service_data.get("date")):
            return "invalid date"
        service_data["date"] = str(service_data["date"]).strip()
        return None
    if domain == "time":
        if not _is_valid_iso_time(service_data.get("time")):
            return "invalid time"
        service_data["time"] = str(service_data["time"]).strip()
        return None
    if domain == "datetime":
        if not _is_valid_iso_datetime(service_data.get("datetime")):
            return "invalid datetime"
        service_data["datetime"] = str(service_data["datetime"]).strip()
        return None

    # input_datetime
    st = hass.states.get(entity_id)
    attrs = st.attributes if st is not None else {}
    has_date = bool(attrs.get("has_date", True))
    has_time = bool(attrs.get("has_time", True))
    if not any(k in service_data for k in ("date", "time", "datetime")):
        return "missing date or time"
    if "date" in service_data:
        if not has_date:
            return "date is not enabled"
        if not _is_valid_iso_date(service_data["date"]):
            return "invalid date"
        service_data["date"] = str(service_data["date"]).strip()
    if "time" in service_data:
        if not has_time:
            return "time is not enabled"
        if not _is_valid_iso_time(service_data["time"]):
            return "invalid time"
        service_data["time"] = str(service_data["time"]).strip()
    if "datetime" in service_data:
        if not (has_date and has_time):
            return "datetime requires both date and time"
        if not _is_valid_iso_datetime(service_data["datetime"]):
            return "invalid datetime"
        service_data["datetime"] = str(service_data["datetime"]).strip()
    return None


def _validate_fan_service_data(hass: HomeAssistant, entity_id: str, service_data: dict[str, Any]) -> str | None:
    """Validate fan service arguments in-place; returns error message on invalid input."""
    if "percentage" in service_data:
        val = service_data["percentage"]
        if not isinstance(val, (int, float)) or isinstance(val, bool):
            return "invalid percentage"
        service_data["percentage"] = max(0, min(100, round(val)))
    if "oscillating" in service_data and not isinstance(service_data["oscillating"], bool):
        return "oscillating must be a boolean"
    if "direction" in service_data and service_data["direction"] not in ("forward", "reverse"):
        return "invalid direction"
    if "preset_mode" in service_data:
        mode = service_data["preset_mode"]
        if not isinstance(mode, str) or not mode.strip():
            return "invalid preset_mode"
        st = hass.states.get(entity_id)
        allowed = st.attributes.get("preset_modes") if st is not None else None
        if not isinstance(allowed, (list, tuple)) or mode not in allowed:
            return "preset_mode is not in preset_modes"
    return None


def _validate_climate_service_data(hass: HomeAssistant, entity_id: str, service_data: dict[str, Any]) -> str | None:
    """Validate climate service arguments in-place against the entity's own limits and lists."""
    st = hass.states.get(entity_id)
    attrs = st.attributes if st is not None else {}

    def number(key: str) -> float | None:
        raw = service_data.get(key)
        if raw is None:
            return None
        if not isinstance(raw, (int, float)) or isinstance(raw, bool):
            raise ValueError(f"invalid {key}")
        return float(raw)

    try:
        lo_limit = attrs.get("min_temp")
        hi_limit = attrs.get("max_temp")
        for key in ("temperature", "target_temp_low", "target_temp_high"):
            value = number(key)
            if value is None:
                continue
            if isinstance(lo_limit, (int, float)):
                value = max(float(lo_limit), value)
            if isinstance(hi_limit, (int, float)):
                value = min(float(hi_limit), value)
            service_data[key] = round(value, 2)
        if "target_temp_low" in service_data and "target_temp_high" in service_data:
            if service_data["target_temp_low"] > service_data["target_temp_high"]:
                return "target_temp_low is above target_temp_high"
        if "humidity" in service_data:
            value = number("humidity")
            lo = attrs.get("min_humidity")
            hi = attrs.get("max_humidity")
            if value is not None:
                if isinstance(lo, (int, float)):
                    value = max(float(lo), value)
                if isinstance(hi, (int, float)):
                    value = min(float(hi), value)
            service_data["humidity"] = round(value or 0)
    except ValueError as err:
        return str(err)

    for key, (list_attr, _arg) in _CLIMATE_MODE_ARGS.items():
        if key not in service_data:
            continue
        choice = service_data[key]
        allowed = attrs.get(list_attr)
        if not isinstance(choice, str) or not isinstance(allowed, (list, tuple)) or choice not in allowed:
            return f"{key} is not in {list_attr}"
    return None


def _validate_humidifier_service_data(hass: HomeAssistant, entity_id: str, service_data: dict[str, Any]) -> str | None:
    """Validate humidifier service arguments in-place against the entity's own limits and modes."""
    st = hass.states.get(entity_id)
    attrs = st.attributes if st is not None else {}
    if "humidity" in service_data:
        value = service_data["humidity"]
        if not isinstance(value, (int, float)) or isinstance(value, bool):
            return "invalid humidity"
        lo = attrs.get("min_humidity")
        hi = attrs.get("max_humidity")
        value = float(value)
        value = max(float(lo) if isinstance(lo, (int, float)) else 0.0, value)
        value = min(float(hi) if isinstance(hi, (int, float)) else 100.0, value)
        service_data["humidity"] = round(value)
    if "mode" in service_data:
        mode = service_data["mode"]
        allowed = attrs.get("available_modes")
        if not isinstance(mode, str) or not isinstance(allowed, (list, tuple)) or mode not in allowed:
            return "mode is not in available_modes"
    return None


def _validate_water_heater_service_data(
    hass: HomeAssistant, entity_id: str, service_data: dict[str, Any]
) -> str | None:
    """Validate water heater service arguments in-place against the entity's own limits and modes."""
    st = hass.states.get(entity_id)
    attrs = st.attributes if st is not None else {}
    if "temperature" in service_data:
        value = service_data["temperature"]
        if not isinstance(value, (int, float)) or isinstance(value, bool):
            return "invalid temperature"
        value = float(value)
        lo = attrs.get("min_temp")
        hi = attrs.get("max_temp")
        if isinstance(lo, (int, float)):
            value = max(float(lo), value)
        if isinstance(hi, (int, float)):
            value = min(float(hi), value)
        service_data["temperature"] = round(value, 2)
    if "operation_mode" in service_data:
        mode = service_data["operation_mode"]
        allowed = attrs.get("operation_list")
        if not isinstance(mode, str) or not isinstance(allowed, (list, tuple)) or mode not in allowed:
            return "operation_mode is not in operation_list"
    if "away_mode" in service_data and not isinstance(service_data["away_mode"], bool):
        return "away_mode must be a boolean"
    return None


def _validate_todo_service_data(todo_items: list[dict[str, Any]] | None, service_data: dict[str, Any]) -> str | None:
    """Validate todo.update_item arguments (item uid/summary and completed|needs_action status)."""
    item = service_data.get("item")
    if not isinstance(item, str) or not item.strip():
        return "item must be a non-empty string"
    if len(item) > 80:
        return "item is too long"
    if todo_items is not None:
        known = {it.get("uid") for it in todo_items if it.get("uid")} | {
            it.get("summary") for it in todo_items if it.get("summary")
        }
        if item not in known:
            return "item is not in todo list"
    status = service_data.get("status")
    if status not in ("completed", "needs_action"):
        return "status must be completed or needs_action"
    return None


def _vacuum_cleaning_areas(hass: HomeAssistant | None, entity_id: str) -> list[dict[str, str]]:
    """The Home Assistant areas a vacuum can clean: the ones its rooms are mapped to, in the entity's settings.

    The mapping is kept in the entity registry (`options.vacuum.area_mapping`, area id to room ids), not in the state,
    so the device cannot see it unless it is sent. An area that is not mapped to a room, or no longer exists, is
    left out.
    """
    if hass is None:
        return []
    entry = er.async_get(hass).async_get(entity_id)
    if entry is None:
        return []
    mapping = (entry.options.get("vacuum") or {}).get("area_mapping")
    if not isinstance(mapping, dict):
        return []
    areas = ar.async_get(hass)
    out: list[dict[str, str]] = []
    for area_id, rooms in mapping.items():
        area = areas.async_get_area(area_id) if isinstance(area_id, str) else None
        if area is not None and rooms:
            out.append({"id": area_id, "name": str(area.name)[:40]})
    out.sort(key=lambda a: a["name"].lower())
    return out[:_MAX_PICKER_ITEMS]


def _validate_vacuum_service_data(hass: HomeAssistant, entity_id: str, service_data: dict[str, Any]) -> str | None:
    """Validate vacuum service arguments in-place: a fan speed the vacuum lists, areas it can clean."""
    if "cleaning_area_id" in service_data:
        ids = service_data["cleaning_area_id"]
        allowed = {a["id"] for a in _vacuum_cleaning_areas(hass, entity_id)}
        if (
            not isinstance(ids, list)
            or not ids
            or len(ids) > _MAX_PICKER_ITEMS
            or any(not isinstance(i, str) or i not in allowed for i in ids)
        ):
            return "cleaning_area_id is not a list of the vacuum's areas"
        service_data["cleaning_area_id"] = list(dict.fromkeys(ids))
    if "fan_speed" in service_data:
        st = hass.states.get(entity_id)
        allowed = st.attributes.get("fan_speed_list") if st is not None else None
        speed = service_data["fan_speed"]
        if not isinstance(speed, str) or not isinstance(allowed, (list, tuple)) or speed not in allowed:
            return "fan_speed is not in fan_speed_list"
    return None


def _validate_automation_service_data(service_data: dict[str, Any]) -> str | None:
    """Validate automation service arguments in-place; returns error message on invalid input."""
    if "skip_condition" in service_data and not isinstance(service_data["skip_condition"], bool):
        return "skip_condition must be a boolean"
    return None


def _validate_cover_service_data(service_data: dict[str, Any]) -> str | None:
    """Validate and clamp cover service arguments in-place; returns error message on invalid input."""
    for key in ("position", "tilt_position"):
        if key in service_data:
            val = service_data[key]
            if not isinstance(val, (int, float)) or isinstance(val, bool):
                return f"invalid {key}"
            service_data[key] = max(0, min(100, round(val)))
    return None


def _caps_from_flags(enum: Any, features: int, mapping: tuple[tuple[str, str], ...]) -> list[str]:
    """Name the capabilities whose flag is set; a flag this Home Assistant release no longer has is skipped."""
    out: list[str] = []
    for flag, cap in mapping:
        member = getattr(enum, flag, None)
        if member is not None and features & member:
            out.append(cap)
    return out


def _extract_capabilities(st: State) -> list[str]:
    """Translate Home Assistant's supported_features bitmask into named capabilities."""
    domain = st.entity_id.split(".", 1)[0] if "." in st.entity_id else ""
    raw_features = st.attributes.get("supported_features", 0)
    try:
        features = int(raw_features or 0)
    except TypeError, ValueError:
        features = 0
    if domain == "media_player":
        from homeassistant.components.media_player import MediaPlayerEntityFeature  # noqa: PLC0415

        mapping = (
            (MediaPlayerEntityFeature.PLAY, "play"),
            (MediaPlayerEntityFeature.PAUSE, "pause"),
            (MediaPlayerEntityFeature.STOP, "stop"),
            (MediaPlayerEntityFeature.NEXT_TRACK, "next_track"),
            (MediaPlayerEntityFeature.PREVIOUS_TRACK, "previous_track"),
            (MediaPlayerEntityFeature.SEEK, "seek"),
            (MediaPlayerEntityFeature.VOLUME_SET, "volume_set"),
            (MediaPlayerEntityFeature.VOLUME_STEP, "volume_step"),
            (MediaPlayerEntityFeature.VOLUME_MUTE, "volume_mute"),
            (MediaPlayerEntityFeature.TURN_ON, "turn_on"),
            (MediaPlayerEntityFeature.TURN_OFF, "turn_off"),
            (MediaPlayerEntityFeature.SELECT_SOURCE, "select_source"),
            (MediaPlayerEntityFeature.SELECT_SOUND_MODE, "select_sound_mode"),
            (MediaPlayerEntityFeature.SHUFFLE_SET, "shuffle_set"),
            (MediaPlayerEntityFeature.REPEAT_SET, "repeat_set"),
            (MediaPlayerEntityFeature.BROWSE_MEDIA, "browse_media"),
            (MediaPlayerEntityFeature.PLAY_MEDIA, "play_media"),
        )
        return [name for flag, name in mapping if features & flag]
    if domain == "light":
        from homeassistant.components.light import LightEntityFeature  # noqa: PLC0415

        raw_modes = st.attributes.get("supported_color_modes") or ()
        modes = {str(m).strip().lower() for m in raw_modes if m is not None and str(m).strip()}
        caps: set[str] = {"on_off"}
        if modes & {"brightness", "color_temp", "hs", "xy", "rgb", "rgbw", "rgbww"}:
            caps.add("brightness")
        rgb_modes = modes & {"hs", "xy", "rgb", "rgbw", "rgbww"}
        if rgb_modes:
            caps.add("color")
        if "color_temp" in modes or ("white" in modes and not rgb_modes):
            caps.add("color_temp")
        if features & LightEntityFeature.EFFECT:
            caps.add("effect")
        if features & LightEntityFeature.TRANSITION:
            caps.add("transition")
        return sorted(caps)
    if domain == "valve":
        from homeassistant.components.valve import ValveEntityFeature  # noqa: PLC0415

        mapping = (
            (ValveEntityFeature.OPEN, "open"),
            (ValveEntityFeature.CLOSE, "close"),
            (ValveEntityFeature.STOP, "stop"),
            (ValveEntityFeature.SET_POSITION, "set_position"),
        )
        return [name for flag, name in mapping if features & flag]
    if domain == "cover":
        from homeassistant.components.cover import CoverEntityFeature  # noqa: PLC0415

        mapping = (
            (CoverEntityFeature.OPEN, "open"),
            (CoverEntityFeature.CLOSE, "close"),
            (CoverEntityFeature.STOP, "stop"),
            (CoverEntityFeature.SET_POSITION, "set_position"),
            (CoverEntityFeature.OPEN_TILT, "open_tilt"),
            (CoverEntityFeature.CLOSE_TILT, "close_tilt"),
            (CoverEntityFeature.STOP_TILT, "stop_tilt"),
            (CoverEntityFeature.SET_TILT_POSITION, "set_tilt_position"),
        )
        return [name for flag, name in mapping if features & flag]
    if domain == "vacuum":
        from homeassistant.components.vacuum import VacuumEntityFeature  # noqa: PLC0415

        # Flags a Home Assistant release no longer has are skipped.
        mapping = (
            ("START", "start"),
            ("PAUSE", "pause"),
            ("STOP", "stop"),
            ("RETURN_HOME", "return_home"),
            ("FAN_SPEED", "fan_speed"),
            ("LOCATE", "locate"),
            ("CLEAN_SPOT", "clean_spot"),
            ("TURN_ON", "turn_on"),
            ("TURN_OFF", "turn_off"),
        )
        return _caps_from_flags(VacuumEntityFeature, features, mapping)
    if domain == "lawn_mower":
        from homeassistant.components.lawn_mower import LawnMowerEntityFeature  # noqa: PLC0415

        mapping = (
            ("START_MOWING", "start_mowing"),
            ("PAUSE", "pause"),
            ("DOCK", "dock"),
            ("STOP", "stop"),
        )
        return _caps_from_flags(LawnMowerEntityFeature, features, mapping)
    if domain == "alarm_control_panel":
        from homeassistant.components.alarm_control_panel import AlarmControlPanelEntityFeature  # noqa: PLC0415

        code_format = st.attributes.get("code_format")
        has_code = code_format is not None and str(code_format).strip() != ""
        code_arm_required = bool(st.attributes.get("code_arm_required", True))
        caps: list[str] = []
        if not has_code:
            caps.append("disarm")
        if not has_code or not code_arm_required:
            mapping = (
                (AlarmControlPanelEntityFeature.ARM_HOME, "arm_home"),
                (AlarmControlPanelEntityFeature.ARM_AWAY, "arm_away"),
                (AlarmControlPanelEntityFeature.ARM_NIGHT, "arm_night"),
                (AlarmControlPanelEntityFeature.ARM_VACATION, "arm_vacation"),
                (AlarmControlPanelEntityFeature.ARM_CUSTOM_BYPASS, "arm_custom_bypass"),
            )
            caps.extend(name for flag, name in mapping if features & flag)
        if features & AlarmControlPanelEntityFeature.TRIGGER:
            caps.append("trigger")
        return caps
    if domain == "lock":
        from homeassistant.components.lock import LockEntityFeature  # noqa: PLC0415

        code_format = st.attributes.get("code_format")
        if code_format is not None and str(code_format).strip() != "":
            return []
        caps = ["lock", "unlock"]
        if features & LockEntityFeature.OPEN:
            caps.append("open")
        return caps
    if domain == "todo":
        from homeassistant.components.todo import TodoListEntityFeature  # noqa: PLC0415

        return ["toggle_item"] if (features & TodoListEntityFeature.UPDATE_TODO_ITEM) else []
    if domain == "timer":
        return ["start", "pause", "cancel", "finish", "change"]
    if domain == "counter":
        return ["increment", "decrement", "reset", "set_value"]
    if domain == "siren":
        from homeassistant.components.siren import SirenEntityFeature  # noqa: PLC0415

        mapping = (
            ("TURN_ON", "turn_on"),
            ("TURN_OFF", "turn_off"),
            ("TONES", "tones"),
            ("VOLUME_SET", "volume_set"),
            ("DURATION", "duration"),
        )
        return _caps_from_flags(SirenEntityFeature, features, mapping)
    if domain == "remote":
        from homeassistant.components.remote import RemoteEntityFeature  # noqa: PLC0415

        caps = ["on_off"]
        if (features & RemoteEntityFeature.ACTIVITY) and _bounded_string_list(st.attributes.get("activity_list")):
            caps.append("activity")
        return caps
    if domain == "update":
        from homeassistant.components.update import UpdateEntityFeature  # noqa: PLC0415

        caps = []
        if features & UpdateEntityFeature.INSTALL:
            caps.append("install")
        if features & UpdateEntityFeature.BACKUP:
            caps.append("backup")
        caps.append("skip")
        return caps
    if domain in ("number", "input_number"):
        return ["set_value"]
    if domain in ("select", "input_select"):
        return ["select_option"] if _bounded_string_list(st.attributes.get("options"), max_items=32, max_len=48) else []
    if domain == "date":
        return ["set_date"]
    if domain == "time":
        return ["set_time"]
    if domain == "datetime":
        return ["set_date", "set_time"]
    if domain == "input_datetime":
        caps = []
        if st.attributes.get("has_date"):
            caps.append("set_date")
        if st.attributes.get("has_time"):
            caps.append("set_time")
        return caps
    if domain == "humidifier":
        from homeassistant.components.humidifier import HumidifierEntityFeature  # noqa: PLC0415

        # Switching and the target humidity belong to the domain (no flag says so); the modes follow their flag.
        caps = ["turn_on", "turn_off", "toggle", "set_humidity"]
        if features & HumidifierEntityFeature.MODES:
            caps.append("mode")
        return caps
    if domain == "water_heater":
        from homeassistant.components.water_heater import WaterHeaterEntityFeature  # noqa: PLC0415

        mapping = (
            (WaterHeaterEntityFeature.TARGET_TEMPERATURE, "target_temperature"),
            (WaterHeaterEntityFeature.OPERATION_MODE, "operation_mode"),
            (WaterHeaterEntityFeature.AWAY_MODE, "away_mode"),
        )
        caps = [name for flag, name in mapping if features & flag]
        if features & WaterHeaterEntityFeature.ON_OFF:
            caps += ["turn_on", "turn_off"]
        return caps
    if domain == "climate":
        from homeassistant.components.climate import ClimateEntityFeature  # noqa: PLC0415

        mapping = (
            (ClimateEntityFeature.TARGET_TEMPERATURE, "target_temperature"),
            (ClimateEntityFeature.TARGET_TEMPERATURE_RANGE, "target_temperature_range"),
            (ClimateEntityFeature.TARGET_HUMIDITY, "target_humidity"),
            (ClimateEntityFeature.FAN_MODE, "fan_mode"),
            (ClimateEntityFeature.PRESET_MODE, "preset_mode"),
            (ClimateEntityFeature.SWING_MODE, "swing_mode"),
            (ClimateEntityFeature.SWING_HORIZONTAL_MODE, "swing_horizontal_mode"),
            (ClimateEntityFeature.TURN_ON, "turn_on"),
            (ClimateEntityFeature.TURN_OFF, "turn_off"),
        )
        caps = [name for flag, name in mapping if features & flag]
        # Every thermostat has modes (`hvac_modes` is required of it), though no feature flag says so.
        if _bounded_string_list(st.attributes.get("hvac_modes")):
            caps.insert(0, "hvac_mode")
        return caps
    if domain == "fan":
        from homeassistant.components.fan import FanEntityFeature  # noqa: PLC0415

        # Every fan can be switched; the rest follows what the fan says it supports.
        caps = ["turn_on", "turn_off", "toggle"]
        mapping = (
            (FanEntityFeature.SET_SPEED, "set_speed"),
            (FanEntityFeature.OSCILLATE, "oscillate"),
            (FanEntityFeature.DIRECTION, "direction"),
            (FanEntityFeature.PRESET_MODE, "preset_mode"),
        )
        return caps + [name for flag, name in mapping if features & flag]
    if domain in ("switch", "input_boolean"):
        return ["turn_on", "turn_off", "toggle"]
    if domain == "automation":
        return ["turn_on", "turn_off", "toggle", "trigger"]
    if domain in ("button", "input_button"):
        return ["press"]
    if domain == "scene":
        return ["activate"]
    if domain == "script":
        return ["activate", "stop"]
    return []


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
        # A camera's own token: the device only needs the picture address that already carries it.
        "access_token",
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
        elif k == "last_triggered" and isinstance(v, datetime):
            # An automation or a script keeps the moment as a datetime in its state; the device reads it as text.
            out[k] = v.isoformat()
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


# A calendar entity carries only one event (the current one, or else the next). To let the widget browse, the
# integration asks the calendar for the events around now and sends a short list.
# The window is what the calendar is asked for (a shorter one is a cheaper request for Home Assistant); the caps are
# what is sent to the device, whatever the window.
CALENDAR_LOOKBACK = timedelta(days=3)
CALENDAR_LOOKAHEAD = timedelta(days=14)
_CALENDAR_PAST_KEEP = 3
_CALENDAR_UPCOMING_KEEP = 8


def _calendar_time(value: Any) -> tuple[str, bool] | None:
    """A calendar time as text in Home Assistant's local time, and whether it is an all-day date.

    `YYYY-MM-DD HH:MM` for a time of day, `YYYY-MM-DD` for an all-day date. The text has no timezone: the device
    reads it as its own local time.
    """
    if isinstance(value, str):
        value = value.strip()
        if len(value) == 10:  # "YYYY-MM-DD": a date, which parse_datetime would turn into midnight
            day = dt_util.parse_date(value)
            return (day.isoformat(), True) if day is not None else None
        parsed = dt_util.parse_datetime(value)
        if parsed is None:
            return None
        value = parsed
    if isinstance(value, datetime):
        if value.tzinfo is not None:
            value = dt_util.as_local(value)
        return value.strftime("%Y-%m-%d %H:%M"), False
    if isinstance(value, date):
        return value.isoformat(), True
    return None


def _compact_calendar_events(events: Any, now: datetime) -> list[dict[str, Any]]:
    """The last few events that have ended and the next few that have not, in time order, in a compact form."""
    if not isinstance(events, list):
        return []
    items: list[dict[str, Any]] = []
    for ev in events:
        if not isinstance(ev, dict):
            continue
        start = _calendar_time(ev.get("start"))
        if start is None:
            continue
        item: dict[str, Any] = {
            "summary": str(ev.get("summary") or "").strip()[:80],
            "start": start[0],
            "all_day": start[1],
        }
        end = _calendar_time(ev.get("end"))
        if end is not None:
            item["end"] = end[0]
        for key, limit in (("location", 80), ("description", 160)):
            text = str(ev.get(key) or "").strip()[:limit]
            if text:
                item[key] = text
        items.append(item)
    # "YYYY-MM-DD" sorts before "YYYY-MM-DD HH:MM" of the same day, so all-day events come first.
    items.sort(key=lambda e: (e["start"], e["summary"]))
    local_now = dt_util.as_local(now) if now.tzinfo is not None else now
    now_text = local_now.strftime("%Y-%m-%d %H:%M")
    past = [e for e in items if e.get("end", e["start"]) <= now_text]
    upcoming = [e for e in items if e.get("end", e["start"]) > now_text]
    kept = past[-_CALENDAR_PAST_KEEP:] + upcoming[:_CALENDAR_UPCOMING_KEEP]
    # Back into time order: an event that ended this afternoon comes after the all-day event of the same day, which
    # is not over, so the ended ones are not simply put first.
    kept.sort(key=lambda e: (e["start"], e["summary"]))
    return kept


# A to-do entity's state is only the number of open items. To show the items, the integration asks the list for them
# (todo.get_items) and sends a short list: the open ones, then a few that are done, in the list's own order.
_TODO_OPEN_KEEP = 20
_TODO_DONE_KEEP = 5


def _compact_todo_items(items: Any) -> list[dict[str, Any]]:
    """The open items (up to 20), then the done ones (up to 5), each with its title and, if it has one, its due time."""
    if not isinstance(items, list):
        return []
    open_items: list[dict[str, Any]] = []
    done_items: list[dict[str, Any]] = []
    for it in items:
        if not isinstance(it, dict):
            continue
        summary = str(it.get("summary") or "").strip()[:80]
        if not summary:
            continue
        done = str(it.get("status") or "") == "completed"
        item: dict[str, Any] = {"summary": summary, "done": done}
        uid = str(it.get("uid") or "").strip()[:64]
        if uid:
            item["uid"] = uid
        due = _calendar_time(it.get("due"))
        if due is not None:
            item["due"] = due[0]
        (done_items if done else open_items).append(item)
    return open_items[:_TODO_OPEN_KEEP] + done_items[:_TODO_DONE_KEEP]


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
    calendar_events: list[dict[str, Any]] | None = None,
    todo_items: list[dict[str, Any]] | None = None,
    words: StateWords | None = None,
    language: str = "",
    readonly_allowed: bool = True,
    controllable: bool = False,
    icons: EntityIcons | None = None,
) -> dict[str, Any]:
    """Serialize a Home Assistant State object for MixPad widget consumption."""
    attrs = st.attributes
    device_class = str(attrs.get("device_class") or "")
    icon = str(attrs.get("icon") or "").strip()
    if not icon and icons is not None:
        icon = icons.icon_for(st)  # Home Assistant's own icon for this state (it changes with the state)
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
            if words is not None:
                conds = [
                    item["condition"]
                    for item in forecast_list
                    if isinstance(item.get("condition"), str) and item["condition"]
                ]
                cond_labels = words.state_words_for(st, language, conds)
                if cond_labels:
                    cleaned["condition_labels"] = cond_labels
    elif controllable and st.entity_id.startswith("siren."):
        tones = _siren_tones(attrs.get("available_tones"))
        if tones:
            cleaned["available_tones"] = tones
    elif controllable and st.entity_id.startswith("remote."):
        activities = _bounded_string_list(attrs.get("activity_list"))
        if activities:
            cleaned["activity_list"] = activities
    elif controllable and st.entity_id.startswith(("select.", "input_select.")):
        options = _bounded_string_list(attrs.get("options"), max_items=32, max_len=48)
        if options:
            cleaned["options"] = options
    elif st.entity_id.startswith(("person.", "device_tracker.", "media_player.", "camera.", "image.")):
        # The picture's address only, never its bytes: the device fetches and scales the image itself. For a media
        # player this is the album art, and the address changes with the track; for a camera it is the snapshot
        # address, which carries a token Home Assistant changes every 5 minutes.
        picture = attrs.get("entity_picture")
        if isinstance(picture, str) and picture.strip():
            cleaned["entity_picture"] = picture.strip()
        if st.entity_id.startswith("person."):
            source_name = _source_friendly_name(hass, attrs)
            if source_name:
                cleaned["source_name"] = source_name
        if controllable and st.entity_id.startswith("media_player."):
            sources = _bounded_string_list(attrs.get("source_list"))
            if sources:
                cleaned["source_list"] = sources
            sound_modes = _bounded_string_list(attrs.get("sound_mode_list"))
            if sound_modes:
                cleaned["sound_mode_list"] = sound_modes
    elif st.entity_id.startswith("light."):
        if "color_temp_kelvin" not in cleaned:
            kelvin = _mired_to_kelvin(attrs.get("color_temp"))
            if kelvin is not None:
                cleaned["color_temp_kelvin"] = kelvin
        if "min_color_temp_kelvin" not in cleaned:
            min_k = _mired_to_kelvin(attrs.get("max_mireds"))
            if min_k is not None:
                cleaned["min_color_temp_kelvin"] = min_k
        if "max_color_temp_kelvin" not in cleaned:
            max_k = _mired_to_kelvin(attrs.get("min_mireds"))
            if max_k is not None:
                cleaned["max_color_temp_kelvin"] = max_k
        rgb = attrs.get("rgb_color")
        if (
            isinstance(rgb, (list, tuple))
            and len(rgb) == 3
            and all(isinstance(c, (int, float)) and not isinstance(c, bool) for c in rgb)
        ):
            cleaned["rgb_color"] = [max(0, min(255, round(c))) for c in rgb]
        if controllable:
            effects = _bounded_string_list(attrs.get("effect_list"), max_items=32, max_len=40)
            if effects:
                cleaned["effect_list"] = effects
    elif st.entity_id.startswith("fan."):
        if controllable:
            presets = _bounded_string_list(attrs.get("preset_modes"), max_items=16, max_len=32)
            if presets:
                cleaned["preset_modes"] = presets
            icons = {key: resolve_mdi_svg_path(name) for key, name in _FAN_CONTROL_ICONS.items()}
            cleaned["control_icons"] = {key: path for key, path in icons.items() if path}
    elif st.entity_id.startswith("calendar."):
        if calendar_events:
            cleaned["events"] = calendar_events
    elif st.entity_id.startswith("todo."):
        if todo_items is not None:
            cleaned["items"] = todo_items
    elif st.entity_id.startswith(("climate.", "water_heater.")) and not unit:
        unit = str(attrs.get("temperature_unit") or "")
        if not unit and hass is not None:
            unit = str(hass.config.units.temperature_unit or "")

    if controllable and st.entity_id.startswith("vacuum.") and "fan_speed" in _extract_capabilities(st):
        speeds = _bounded_string_list(attrs.get("fan_speed_list"), max_items=_MAX_PICKER_ITEMS, max_len=32)
        if speeds:
            cleaned["fan_speed_list"] = speeds
    if st.entity_id.startswith("vacuum.") and words is not None:
        speed_keys = list(cleaned.get("fan_speed_list") or [])
        cur_speed = cleaned.get("fan_speed")
        if isinstance(cur_speed, str) and cur_speed and cur_speed not in speed_keys:
            speed_keys.append(cur_speed)
        if speed_keys:
            speed_labels = words.attribute_words_for(st, language, "fan_speed", speed_keys)
            if speed_labels:
                cleaned["fan_speed_labels"] = speed_labels
    if controllable and st.entity_id.startswith("vacuum."):
        from homeassistant.components.vacuum import VacuumEntityFeature  # noqa: PLC0415

        clean_area = getattr(VacuumEntityFeature, "CLEAN_AREA", None)
        raw = attrs.get("supported_features", 0)
        has_flag = clean_area is not None and isinstance(raw, int) and bool(raw & clean_area)
        areas = _vacuum_cleaning_areas(hass, st.entity_id) if has_flag else []
        if areas:
            cleaned["cleaning_areas"] = areas
    if controllable and st.entity_id.startswith("humidifier.") and "mode" in _extract_capabilities(st):
        modes = _bounded_string_list(attrs.get("available_modes"), max_items=16, max_len=32)
        if modes:
            cleaned["available_modes"] = modes
    if controllable and st.entity_id.startswith("water_heater.") and "operation_mode" in _extract_capabilities(st):
        modes = _bounded_string_list(attrs.get("operation_list"), max_items=12, max_len=32)
        if modes:
            cleaned["operation_list"] = modes
    if controllable and st.entity_id.startswith("climate."):
        caps = _extract_capabilities(st)
        for key, cap, limit in (
            ("hvac_modes", "hvac_mode", 12),
            ("fan_modes", "fan_mode", 16),
            ("preset_modes", "preset_mode", 16),
            ("swing_modes", "swing_mode", 12),
            ("swing_horizontal_modes", "swing_horizontal_mode", 12),
        ):
            if cap in caps:
                modes = _bounded_string_list(attrs.get(key), max_items=limit, max_len=32)
                if modes:
                    cleaned[key] = modes
        icons = {key: resolve_mdi_svg_path(name) for key, name in _CLIMATE_CONTROL_ICONS.items()}
        cleaned["control_icons"] = {key: path for key, path in icons.items() if path}

    labels = words.labels_for(st, language) if words is not None else {}
    payload: dict[str, Any] = {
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
        "readonly_allowed": readonly_allowed,
        "controllable": controllable,
    }
    if controllable:
        caps = _extract_capabilities(st)
        if st.entity_id.startswith("vacuum.") and cleaned.get("cleaning_areas"):
            caps.append("clean_area")
        if caps:
            payload["capabilities"] = caps
    if labels:
        payload["labels"] = labels
    return payload


def extract_ui_entity_ids(config: dict[str, Any]) -> list[str]:
    """Return sorted unique entity_ids referenced in config.ui (pages, main_page, and camera_bundles)."""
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

    bundles_raw = ui_cfg.get("camera_bundles")
    if isinstance(bundles_raw, str) and bundles_raw.strip():
        try:
            bundles = json.loads(bundles_raw)
            if isinstance(bundles, dict):
                for feed_id, bundle in bundles.items():
                    fid = str(feed_id or "").strip()
                    if fid:
                        found.add(fid)
                    if isinstance(bundle, dict):
                        _collect_slots(bundle.get("slots"))
        except json.JSONDecodeError:
            pass

    return sorted(found)


# The services a device may call, by domain, each with the parameters it may pass.
_ALLOWED_SERVICES: dict[str, dict[str, frozenset[str]]] = {
    "media_player": _MEDIA_PLAYER_ALLOWED_SERVICES,
    "light": _LIGHT_ALLOWED_SERVICES,
    "valve": _VALVE_ALLOWED_SERVICES,
    "cover": _COVER_ALLOWED_SERVICES,
    "fan": _FAN_ALLOWED_SERVICES,
    "climate": _CLIMATE_ALLOWED_SERVICES,
    "vacuum": _VACUUM_ALLOWED_SERVICES,
    "lawn_mower": _LAWN_MOWER_ALLOWED_SERVICES,
    "alarm_control_panel": _ALARM_ALLOWED_SERVICES,
    "lock": _LOCK_ALLOWED_SERVICES,
    "todo": _TODO_ALLOWED_SERVICES,
    "timer": _TIMER_ALLOWED_SERVICES,
    "counter": _COUNTER_ALLOWED_SERVICES,
    "siren": _SIREN_ALLOWED_SERVICES,
    "remote": _REMOTE_ALLOWED_SERVICES,
    "update": _UPDATE_ALLOWED_SERVICES,
    "number": _NUMBER_ALLOWED_SERVICES,
    "input_number": _NUMBER_ALLOWED_SERVICES,
    "select": _SELECT_ALLOWED_SERVICES,
    "input_select": _SELECT_ALLOWED_SERVICES,
    "date": _DATE_ALLOWED_SERVICES,
    "time": _TIME_ALLOWED_SERVICES,
    "datetime": _DATETIME_ALLOWED_SERVICES,
    "input_datetime": _INPUT_DATETIME_ALLOWED_SERVICES,
    "humidifier": _HUMIDIFIER_ALLOWED_SERVICES,
    "water_heater": _WATER_HEATER_ALLOWED_SERVICES,
    "switch": _TOGGLE_ALLOWED_SERVICES,
    "input_boolean": _TOGGLE_ALLOWED_SERVICES,
    "automation": _AUTOMATION_ALLOWED_SERVICES,
    "button": _BUTTON_ALLOWED_SERVICES,
    "input_button": _BUTTON_ALLOWED_SERVICES,
    "scene": _SCENE_ALLOWED_SERVICES,
    "script": _SCRIPT_ALLOWED_SERVICES,
}


class WidgetEntitySync:
    """Maintains entity catalog sync and live state subscriptions for MixPad widgets."""

    def __init__(
        self,
        hass: HomeAssistant,
        client: MixpadClient,
        exposed_entities: Iterable[str] = (),
        controllable_entities: Iterable[str] = (),
    ) -> None:
        self._hass = hass
        self._client = client
        self._allowed_ids: frozenset[str] = self._normalize_ids(exposed_entities)
        self._controllable_ids: frozenset[str] = self._normalize_controllable(controllable_entities)
        self._catalog_ids: frozenset[str] = self._allowed_ids | self._controllable_ids
        self._tracked_ids: tuple[str, ...] = ()
        self._unsub_states: Any = None
        self._unsub_client: Any = None
        self._unsub_weather_timer: Any = None
        self._unsub_calendar_timer: Any = None
        self._weather_forecasts: dict[str, list[dict[str, Any]]] = {}
        self._calendar_events: dict[str, list[dict[str, Any]]] = {}
        self._todo_items: dict[str, list[dict[str, Any]]] = {}
        self._was_connected = False
        self._words = StateWords(hass)
        self._icons = EntityIcons(hass)
        self._unsub_config: Any = None
        self._language_pushed = ""
        self._limiter = ActionLimiter(self._run_action, self._on_action_replaced, self._on_action_refused)
        self._refusing = False

    @staticmethod
    def _normalize_ids(entities: Iterable[str]) -> frozenset[str]:
        return frozenset(eid.strip() for eid in entities if isinstance(eid, str) and eid.strip())

    @staticmethod
    def _normalize_controllable(entities: Iterable[str]) -> frozenset[str]:
        allowed_domains = set(SUPPORTED_CONTROLLABLE_DOMAINS)
        out: set[str] = set()
        for raw in entities:
            if isinstance(raw, str):
                eid = raw.strip()
                if "." in eid and eid.split(".", 1)[0] in allowed_domains:
                    out.add(eid)
        return frozenset(out)

    def update_entities(
        self,
        exposed_entities: Iterable[str],
        controllable_entities: Iterable[str] = (),
    ) -> None:
        """Update the read-only and controllable allowlists and push the new catalog."""
        self._allowed_ids = self._normalize_ids(exposed_entities)
        self._controllable_ids = self._normalize_controllable(controllable_entities)
        self._catalog_ids = self._allowed_ids | self._controllable_ids
        self._on_client_update()
        if self._client.connected:
            self._hass.async_create_task(self.async_push_catalog())

    def update_exposed_entities(self, exposed_entities: Iterable[str]) -> None:
        """Update the allowlist of exposed HA entities and push the new catalog."""
        self.update_entities(exposed_entities, self._controllable_ids)

    def start(self) -> None:
        self._client.on_entities_request = lambda: self._hass.async_create_task(self.async_push_catalog())
        self._client.on_stream_request = self._on_stream_request
        self._client.on_action_request = self._on_action_request
        self._unsub_client = self._client.add_listener(self._on_client_update)
        self._unsub_weather_timer = async_track_time_interval(self._hass, self._on_weather_timer, timedelta(minutes=30))
        self._unsub_calendar_timer = async_track_time_interval(
            self._hass, self._on_calendar_timer, timedelta(minutes=15)
        )
        self._unsub_config = self._hass.bus.async_listen(EVENT_CORE_CONFIG_UPDATE, self._on_core_config_update)
        self._on_client_update()

    def stop(self) -> None:
        if self._unsub_config is not None:
            self._unsub_config()
            self._unsub_config = None
        if self._unsub_states is not None:
            self._unsub_states()
            self._unsub_states = None
        if self._unsub_client is not None:
            self._unsub_client()
            self._unsub_client = None
        if self._unsub_weather_timer is not None:
            self._unsub_weather_timer()
            self._unsub_weather_timer = None
        if self._unsub_calendar_timer is not None:
            self._unsub_calendar_timer()
            self._unsub_calendar_timer = None
        self._client.on_entities_request = None
        self._client.on_stream_request = None
        self._client.on_action_request = None
        self._limiter.stop()

    @callback
    def _on_action_request(self, payload: dict[str, Any]) -> None:
        entity_id = str(payload.get("entity_id") or "").strip()
        service = str(payload.get("service") or "").strip()
        # What is going to be rejected shares one record, so that made-up names cannot fill the memory.
        parameters: frozenset[str] = frozenset()
        if entity_id not in self._controllable_ids:
            entity_id = service = ""
        elif (allowed := _ALLOWED_SERVICES[entity_id.split(".", 1)[0]].get(service)) is None:
            service = ""
        else:
            parameters = allowed
        data = payload.get("data")
        sets = parameters.intersection(data) if isinstance(data, dict) else frozenset()
        self._limiter.submit(entity_id, service, sets, payload)

    @callback
    def _run_action(self, payload: dict[str, Any]) -> None:
        self._hass.async_create_task(self._async_handle_action(payload))

    @callback
    def _on_action_replaced(self, payload: dict[str, Any]) -> None:
        """A newer action took its place: that is not a failure to show on the device."""
        self._hass.async_create_task(self._send_action_result(str(payload.get("req_id") or "").strip(), True))

    @callback
    def _on_action_refused(self, payload: dict[str, Any]) -> None:
        # One answer at a time, or a flood of requests would become a flood of answers. The device takes no answer as a
        # refusal.
        if not self._refusing:
            self._refusing = True
            self._hass.async_create_task(self._async_send_refusal(str(payload.get("req_id") or "").strip()))

    async def _async_send_refusal(self, req_id: str) -> None:
        try:
            await self._send_action_result(req_id, False, "too many actions, try again shortly")
        finally:
            self._refusing = False

    async def _async_handle_action(self, payload: dict[str, Any]) -> None:
        """Validate and dispatch an interactive widget service call against Home Assistant."""
        req_id = str(payload.get("req_id") or "").strip()
        entity_id = str(payload.get("entity_id") or "").strip()
        service = str(payload.get("service") or "").strip()
        raw_data = payload.get("data")
        if raw_data is None:
            raw_data = {}
        if not isinstance(raw_data, dict):
            await self._send_action_result(req_id, False, "invalid action data")
            return

        if "." not in entity_id:
            await self._send_action_result(req_id, False, "invalid entity_id")
            return
        domain = entity_id.split(".", 1)[0]
        if domain not in SUPPORTED_CONTROLLABLE_DOMAINS or entity_id not in self._controllable_ids:
            _LOGGER.warning(
                "Rejected ha_action for non-controllable entity %s (service=%s, data=%s)",
                entity_id,
                service,
                redact_action_data(raw_data),
            )
            await self._send_action_result(req_id, False, f"entity {entity_id} is not in controllable_entities")
            return

        allowed_services = _ALLOWED_SERVICES.get(domain)
        if allowed_services is None or service not in allowed_services:
            _LOGGER.warning(
                "Rejected ha_action service %s.%s for %s (data=%s)",
                domain,
                service,
                entity_id,
                redact_action_data(raw_data),
            )
            await self._send_action_result(req_id, False, f"service {domain}.{service} is not allowed")
            return

        allowed_params = allowed_services[service]
        service_data = {k: v for k, v in raw_data.items() if k in allowed_params}
        if domain == "light":
            err = _validate_light_service_data(self._hass, entity_id, service_data)
            if err is not None:
                await self._send_action_result(req_id, False, err)
                return
        elif domain == "valve":
            err = _validate_valve_service_data(service_data)
            if err is not None:
                await self._send_action_result(req_id, False, err)
                return
        elif domain == "cover":
            err = _validate_cover_service_data(service_data)
            if err is not None:
                await self._send_action_result(req_id, False, err)
                return
        elif domain == "fan":
            err = _validate_fan_service_data(self._hass, entity_id, service_data)
            if err is not None:
                await self._send_action_result(req_id, False, err)
                return
        elif domain == "climate":
            err = _validate_climate_service_data(self._hass, entity_id, service_data)
            if err is not None:
                await self._send_action_result(req_id, False, err)
                return
        elif domain == "vacuum":
            err = _validate_vacuum_service_data(self._hass, entity_id, service_data)
            if err is not None:
                await self._send_action_result(req_id, False, err)
                return
        elif domain == "humidifier":
            err = _validate_humidifier_service_data(self._hass, entity_id, service_data)
            if err is not None:
                await self._send_action_result(req_id, False, err)
                return
        elif domain == "water_heater":
            err = _validate_water_heater_service_data(self._hass, entity_id, service_data)
            if err is not None:
                await self._send_action_result(req_id, False, err)
                return
        elif domain == "timer":
            err = _validate_timer_service_data(service, service_data)
            if err is not None:
                await self._send_action_result(req_id, False, err)
                return
        elif domain == "counter":
            err = _validate_counter_service_data(self._hass, entity_id, service, service_data)
            if err is not None:
                await self._send_action_result(req_id, False, err)
                return
        elif domain == "siren":
            err = _validate_siren_service_data(self._hass, entity_id, service_data)
            if err is not None:
                await self._send_action_result(req_id, False, err)
                return
        elif domain == "remote":
            err = _validate_remote_service_data(self._hass, entity_id, service_data)
            if err is not None:
                await self._send_action_result(req_id, False, err)
                return
        elif domain == "update":
            err = _validate_update_service_data(self._hass, entity_id, service, service_data)
            if err is not None:
                await self._send_action_result(req_id, False, err)
                return
        elif domain in ("number", "input_number"):
            err = _validate_number_service_data(self._hass, entity_id, service_data)
            if err is not None:
                await self._send_action_result(req_id, False, err)
                return
        elif domain in ("select", "input_select"):
            err = _validate_select_service_data(self._hass, entity_id, service_data)
            if err is not None:
                await self._send_action_result(req_id, False, err)
                return
        elif domain in ("date", "time", "datetime", "input_datetime"):
            err = _validate_datetime_domain_service_data(self._hass, entity_id, domain, service_data)
            if err is not None:
                await self._send_action_result(req_id, False, err)
                return
        elif domain == "automation":
            err = _validate_automation_service_data(service_data)
            if err is not None:
                await self._send_action_result(req_id, False, err)
                return
        elif domain == "todo":
            err = _validate_todo_service_data(self._todo_items.get(entity_id), service_data)
            if err is not None:
                await self._send_action_result(req_id, False, err)
                return
        _LOGGER.debug(
            "Dispatching ha_action %s.%s on %s (data=%s)",
            domain,
            service,
            entity_id,
            redact_action_data(service_data),
        )
        try:
            await self._hass.services.async_call(
                domain,
                service,
                service_data,
                target={"entity_id": entity_id},
                blocking=True,
            )
        except Exception as err:  # noqa: BLE001
            err_msg = _redact_error_text(str(err) or "service call failed", raw_data)
            _LOGGER.warning("ha_action %s.%s on %s failed: %s", domain, service, entity_id, err_msg)
            await self._send_action_result(req_id, False, err_msg)
            return
        await self._send_action_result(req_id, True)
        if domain == "todo":
            await self._async_refresh_and_push_lists((entity_id,))

    async def _send_action_result(self, req_id: str, ok: bool, error: str = "") -> None:
        if not req_id or not self._client.connected:
            return
        try:
            await self._client.async_send_action_result(req_id, ok, error)
        except MixpadError:
            pass

    @callback
    def _on_stream_request(self, entity_id: str) -> None:
        self._hass.async_create_task(self._async_send_stream(entity_id))

    async def _async_send_stream(self, entity_id: str) -> None:
        """Ask Home Assistant for a camera's HLS stream, only now that the device wants it, and tell the device."""
        entity_id = entity_id.strip()
        if not entity_id.startswith("camera.") or entity_id not in self._allowed_ids:
            return
        try:
            # Imported here: the camera component is only needed when a stream is asked for.
            from homeassistant.components.camera import async_request_stream  # noqa: PLC0415

            url = await async_request_stream(self._hass, entity_id, "hls")
            result: dict[str, str] = {"url": url}
        except (HomeAssistantError, ImportError) as err:
            result = {"error": str(err) or "no stream"}
        try:
            await self._client.async_send_stream(entity_id, **result)
        except MixpadError:
            pass  # the device went away; it will ask again if it still wants the stream

    @callback
    def _on_weather_timer(self, _now: Any) -> None:
        weather_ids = tuple(eid for eid in self._tracked_ids if eid.startswith("weather."))
        if weather_ids and self._client.connected:
            self._hass.async_create_task(self._async_refresh_and_push_weather(weather_ids))

    @callback
    def _on_calendar_timer(self, _now: Any) -> None:
        # A calendar's state changes only when an event starts or ends, and a to-do list's only when the number of open
        # items changes (renaming an item does not), so their lists are also refreshed on a timer: it moves events into
        # the past, and picks up changes made in the meantime.
        ids = tuple(eid for eid in self._tracked_ids if eid.startswith(("calendar.", "todo.")))
        if ids and self._client.connected:
            self._hass.async_create_task(self._async_refresh_and_push_lists(ids))

    def _language(self) -> str:
        """The language the device's words are asked for: the LCD's setting on the device (`locale.language_lcd`) when
        it names one, else the instance's own language (`auto`, or nothing set). Home Assistant gives its words in any
        language, so an English instance can feed a French LCD."""
        setting = (self._client.config("locale", "language_lcd") or "").strip()
        if setting and setting != "auto":
            return setting
        return str(self._hass.config.language or "")

    def _serialize(self, st: State) -> dict[str, Any]:
        eid = st.entity_id
        return serialize_entity_state(
            st,
            self._hass,
            self._weather_forecasts.get(eid),
            self._calendar_events.get(eid),
            self._todo_items.get(eid),
            self._words,
            self._language(),
            readonly_allowed=eid in self._allowed_ids,
            controllable=eid in self._controllable_ids,
            icons=self._icons,
        )

    @callback
    def _on_core_config_update(self, event: Event) -> None:
        """The instance's language, country, time zone or units changed: tell the device, with the new words."""
        if not self._client.connected:
            return
        if self._language() == self._language_pushed:
            self._hass.async_create_task(self.async_push_locale())  # the country, time zone or units changed
        else:
            self._hass.async_create_task(self._async_language_changed())

    async def _async_language_changed(self) -> None:
        self._words.clear()
        await self.async_push_locale()
        await self.async_push_catalog()

    async def async_push_locale(self) -> None:
        if not self._client.connected:
            return
        try:
            await self._client.async_push_locale(locale_payload(self._hass))
            self._language_pushed = self._language()
        except MixpadError as err:
            _LOGGER.debug("Could not push the HA locale: %s", err)

    @callback
    def _on_client_update(self) -> None:
        connected = self._client.connected
        if connected and not self._was_connected:
            self._hass.async_create_task(self.async_push_catalog())
        elif connected and self._language_pushed and self._language() != self._language_pushed:
            # the LCD's language was changed on the device: ask Home Assistant for its words in the new one
            self._language_pushed = self._language()
            self._hass.async_create_task(self._async_language_changed())
        self._was_connected = connected

        wanted = tuple(
            eid for eid in extract_ui_entity_ids(self._client.state.get("config", {})) if eid in self._catalog_ids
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
        payload = [self._serialize(new_state)]
        self._hass.async_create_task(self._async_safe_push_states(payload))
        if eid.startswith("weather.") and new_state.state not in ("unavailable", "unknown"):
            old_state = event.data.get("old_state")
            became_available = old_state is None or old_state.state in ("unavailable", "unknown")
            if eid not in self._weather_forecasts or became_available:
                self._hass.async_create_task(self._async_refresh_and_push_weather((eid,)))
        if eid.startswith(("calendar.", "todo.")) and new_state.state not in ("unavailable", "unknown"):
            # The event the entity shows has changed (one started or ended): the list is stale too.
            self._hass.async_create_task(self._async_refresh_and_push_lists((eid,)))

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

    async def _async_refresh_calendar_events(self, entity_ids: Iterable[str]) -> bool:
        calendar_ids = [
            eid
            for eid in entity_ids
            if eid.startswith("calendar.")
            and (st := self._hass.states.get(eid)) is not None
            and st.state not in ("unavailable", "unknown")
        ]
        if not calendar_ids or not self._hass.services.has_service("calendar", "get_events"):
            return False
        now = dt_util.now()
        changed = False
        for eid in calendar_ids:
            try:
                resp = await self._hass.services.async_call(
                    "calendar",
                    "get_events",
                    {
                        "entity_id": eid,
                        "start_date_time": now - CALENDAR_LOOKBACK,
                        "end_date_time": now + CALENDAR_LOOKAHEAD,
                    },
                    blocking=True,
                    return_response=True,
                )
            except Exception as err:  # noqa: BLE001
                _LOGGER.debug("Could not fetch calendar events for %s: %s", eid, err)
                continue
            entry = resp.get(eid) if isinstance(resp, dict) else None
            if isinstance(entry, dict):
                compact = _compact_calendar_events(entry.get("events"), now)
                if self._calendar_events.get(eid) != compact:
                    self._calendar_events[eid] = compact
                    changed = True
        return changed

    async def _async_refresh_todo_items(self, entity_ids: Iterable[str]) -> bool:
        todo_ids = [
            eid
            for eid in entity_ids
            if eid.startswith("todo.")
            and (st := self._hass.states.get(eid)) is not None
            and st.state not in ("unavailable", "unknown")
        ]
        if not todo_ids or not self._hass.services.has_service("todo", "get_items"):
            return False
        changed = False
        for eid in todo_ids:
            try:
                resp = await self._hass.services.async_call(
                    "todo",
                    "get_items",
                    {"entity_id": eid, "status": ["needs_action", "completed"]},
                    blocking=True,
                    return_response=True,
                )
            except Exception as err:  # noqa: BLE001
                _LOGGER.debug("Could not fetch to-do items for %s: %s", eid, err)
                continue
            entry = resp.get(eid) if isinstance(resp, dict) else None
            if isinstance(entry, dict):
                compact = _compact_todo_items(entry.get("items"))
                if self._todo_items.get(eid) != compact:
                    self._todo_items[eid] = compact
                    changed = True
        return changed

    async def _async_refresh_and_push_lists(self, list_ids: tuple[str, ...]) -> None:
        """Refresh the calendars' events and the to-do lists' items among list_ids, and push what changed."""
        changed_calendars = await self._async_refresh_calendar_events(list_ids)
        changed_todos = await self._async_refresh_todo_items(list_ids)
        if changed_calendars or changed_todos:
            states = [self._serialize(st) for eid in list_ids if (st := self._hass.states.get(eid)) is not None]
            if states:
                await self._async_safe_push_states(states)

    async def async_push_catalog(self) -> None:
        if not self._client.connected:
            return
        await self.async_push_locale()
        await self._words.async_prepare(self._language(), self._catalog_ids)
        await self._icons.async_prepare(self._catalog_ids)
        await self._async_refresh_weather_forecasts(self._catalog_ids)
        await self._async_refresh_calendar_events(self._catalog_ids)
        await self._async_refresh_todo_items(self._catalog_ids)
        entities = [
            self._serialize(st) for eid in sorted(self._catalog_ids) if (st := self._hass.states.get(eid)) is not None
        ]
        try:
            await self._client.async_push_entities(entities)
        except MixpadError as err:
            _LOGGER.debug("Could not push HA entity catalog: %s", err)

    async def _async_push_tracked_states(self, entity_ids: tuple[str, ...]) -> None:
        await self._words.async_prepare(self._language(), entity_ids)
        await self._icons.async_prepare(entity_ids)
        await self._async_refresh_weather_forecasts(entity_ids)
        await self._async_refresh_calendar_events(entity_ids)
        await self._async_refresh_todo_items(entity_ids)
        states = []
        for eid in entity_ids:
            st = self._hass.states.get(eid)
            if st is not None:
                states.append(self._serialize(st))
        if states:
            await self._async_safe_push_states(states)

    async def _async_safe_push_states(self, states: list[dict[str, Any]]) -> None:
        try:
            await self._client.async_push_entity_states(states)
        except MixpadError as err:
            _LOGGER.debug("Could not push HA entity states: %s", err)
