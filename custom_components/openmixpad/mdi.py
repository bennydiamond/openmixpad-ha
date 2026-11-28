"""Resolve Home Assistant `mdi:*` icon names to 24x24 SVG path data from `hass_frontend`."""

from __future__ import annotations

import json
import logging
from functools import lru_cache
from pathlib import Path

_LOGGER = logging.getLogger(__name__)


@lru_cache(maxsize=1)
def _load_mdi_paths() -> dict[str, str]:
    """Load MDI icon SVG paths directly from the installed `hass_frontend` package."""
    try:
        import hass_frontend  # noqa: PLC0415
    except ImportError:
        _LOGGER.debug("hass_frontend is not installed; cannot resolve mdi:* icons")
        return {}

    mdi_dir = Path(hass_frontend.where()) / "static" / "mdi"
    if not mdi_dir.is_dir():
        _LOGGER.debug("hass_frontend MDI directory not found at %s", mdi_dir)
        return {}

    paths: dict[str, str] = {}
    for json_file in mdi_dir.glob("*.json"):
        try:
            with json_file.open("r", encoding="utf-8") as f:
                data = json.load(f)
        except OSError, json.JSONDecodeError:
            continue
        if isinstance(data, dict):
            for k, v in data.items():
                if isinstance(k, str) and isinstance(v, str):
                    paths[k] = v
    return paths


def resolve_mdi_svg_path(icon: str | None) -> str:
    """Return the 24x24 SVG `d` path for an `mdi:<name>` icon, or `""` if unknown."""
    if not icon:
        return ""
    name = icon.strip().lower()
    if not name.startswith("mdi:"):
        return ""
    slug = name[4:]
    if not slug:
        return ""
    return _load_mdi_paths().get(slug, "")


_BINARY_DEVICE_CLASS_ICONS: dict[str, tuple[str, str]] = {
    "garage_door": ("mdi:garage-open", "mdi:garage"),
    "door": ("mdi:door-open", "mdi:door-closed"),
    "window": ("mdi:window-open", "mdi:window-closed"),
    "opening": ("mdi:square-outline", "mdi:square"),
    "lock": ("mdi:lock-open-variant", "mdi:lock"),
    "motion": ("mdi:motion-sensor", "mdi:motion-sensor-off"),
    "occupancy": ("mdi:home-account", "mdi:home-outline"),
    "presence": ("mdi:account-check", "mdi:account-off-outline"),
    "moisture": ("mdi:water-alert", "mdi:water-off"),
    "smoke": ("mdi:smoke-detector-alert", "mdi:smoke-detector"),
    "gas": ("mdi:alert-circle", "mdi:check-circle-outline"),
    "carbon_monoxide": ("mdi:molecule-co", "mdi:check-circle-outline"),
    "battery": ("mdi:battery-alert", "mdi:battery"),
    "plug": ("mdi:power-plug", "mdi:power-plug-off"),
    "connectivity": ("mdi:wifi", "mdi:wifi-off"),
    "problem": ("mdi:alert-circle", "mdi:check-circle-outline"),
    "safety": ("mdi:shield-alert", "mdi:shield-check"),
    "tamper": ("mdi:alert-octagon", "mdi:shield-check"),
    "vibration": ("mdi:vibrate", "mdi:cellphone"),
    "light": ("mdi:brightness-7", "mdi:brightness-5"),
}

_SENSOR_DEVICE_CLASS_ICONS: dict[str, str] = {
    "temperature": "mdi:thermometer",
    "humidity": "mdi:water-percent",
    "carbon_dioxide": "mdi:molecule-co2",
    "carbon_monoxide": "mdi:molecule-co",
    "precipitation": "mdi:weather-rainy",
    "precipitation_intensity": "mdi:weather-pouring",
    "moisture": "mdi:water-percent",
    "pressure": "mdi:gauge",
    "atmospheric_pressure": "mdi:gauge",
    "power": "mdi:flash",
    "apparent_power": "mdi:flash",
    "reactive_power": "mdi:flash",
    "energy": "mdi:lightning-bolt",
    "voltage": "mdi:sine-wave",
    "current": "mdi:current-ac",
    "battery": "mdi:battery",
    "illuminance": "mdi:brightness-6",
    "wind_speed": "mdi:weather-windy",
    "pm25": "mdi:air-filter",
    "pm10": "mdi:air-filter",
    "aqi": "mdi:air-filter",
    "volatile_organic_compounds": "mdi:air-filter",
    "signal_strength": "mdi:wifi",
    "duration": "mdi:timer-outline",
    "distance": "mdi:ruler",
    "speed": "mdi:speedometer",
    "volume": "mdi:cup-water",
    "water": "mdi:water",
    "gas": "mdi:meter-gas",
    "monetary": "mdi:currency-usd",
}


# What Home Assistant's own frontend shows for these entities when they have no icon of their own.
_DOMAIN_DEFAULT_ICONS: dict[str, str] = {
    "number": "mdi:ray-vertex",
    "input_number": "mdi:ray-vertex",
    "select": "mdi:format-list-bulleted",
    "input_select": "mdi:format-list-bulleted",
    "text": "mdi:form-textbox",
    "input_text": "mdi:form-textbox",
    "date": "mdi:calendar",
    "time": "mdi:clock-outline",
    "datetime": "mdi:calendar-clock",
    "input_datetime": "mdi:calendar-clock",
    "button": "mdi:gesture-tap-button",
    "input_button": "mdi:gesture-tap-button",
    "scene": "mdi:palette",
    "event": "mdi:gesture-double-tap",
    "siren": "mdi:bullhorn",  # siren/icons.json: the same for on and off
}


def default_icon_for_entity(entity_id: str, device_class: str | None, state: str | None) -> str:
    """Return a fallback `mdi:*` icon name based on domain, device_class, and state."""
    dc = (device_class or "").strip().lower()
    if entity_id.startswith("binary_sensor."):
        pair = _BINARY_DEVICE_CLASS_ICONS.get(dc)
        if pair:
            return pair[0] if (state or "").strip().lower() == "on" else pair[1]
        return "mdi:radiobox-marked" if (state or "").strip().lower() == "on" else "mdi:radiobox-blank"
    domain = entity_id.split(".", 1)[0]
    if domain == "light":
        return "mdi:lightbulb" if (state or "").strip().lower() == "on" else "mdi:lightbulb-outline"
    if domain in ("input_boolean", "switch"):
        return "mdi:toggle-switch" if (state or "").strip().lower() == "on" else "mdi:toggle-switch-off"
    if domain in _DOMAIN_DEFAULT_ICONS:
        return _DOMAIN_DEFAULT_ICONS[domain]
    if entity_id.startswith("water_heater."):
        # A water heater's state is its operation mode: "off" is the only state that means it is off.
        return "mdi:water-boiler-off" if (state or "").strip().lower() in ("off", "unavailable") else "mdi:water-boiler"
    if entity_id.startswith("camera."):
        return "mdi:video-off" if (state or "").strip().lower() == "off" else "mdi:video"  # camera/icons.json
    if entity_id.startswith("image."):
        return "mdi:image"
    if entity_id.startswith("geo_location."):
        return "mdi:map-marker"  # geo_location/icons.json; feeds usually send their own, by event type
    if entity_id.startswith("remote."):
        return "mdi:remote-off" if (state or "").strip().lower() == "off" else "mdi:remote"  # remote/icons.json
    if entity_id.startswith("update."):
        # update/icons.json: a package with an arrow when an update is waiting, a plain one when it is not.
        return "mdi:package" if (state or "").strip().lower() == "off" else "mdi:package-up"
    if entity_id.startswith("air_quality."):
        return "mdi:air-filter"  # air_quality/icons.json
    if entity_id.startswith("valve."):
        # What Home Assistant's own icon set (valve/icons.json) shows: a gas valve is a meter, otherwise open/closed.
        if dc == "gas":
            return "mdi:meter-gas"
        st = (state or "").strip().lower()
        if st == "closed":
            return "mdi:valve-closed"
        return "mdi:valve" if st in ("opening", "closing") else "mdi:valve-open"
    if entity_id.startswith("humidifier."):
        return "mdi:air-humidifier" if (state or "").strip().lower() == "on" else "mdi:air-humidifier-off"
    if entity_id.startswith("fan."):
        # What Home Assistant's own frontend shows for a fan that has no icon of its own.
        return "mdi:fan" if (state or "").strip().lower() == "on" else "mdi:fan-off"
    return _SENSOR_DEVICE_CLASS_ICONS.get(dc, "mdi:eye")
