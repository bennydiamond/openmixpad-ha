"""Resolve Home Assistant `mdi:*` icon names to 24x24 SVG path data from `hass_frontend`."""

from __future__ import annotations

import json
import logging
from functools import lru_cache
from pathlib import Path

from homeassistant.core import HomeAssistant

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


async def async_load_mdi_paths(hass: HomeAssistant) -> None:
    """Read the icon files in an executor thread, so that `resolve_mdi_svg_path` answers from memory afterwards.

    The files are about 7,000 icons in many chunks: reading them inside Home Assistant's event loop blocks it (and
    Home Assistant logs a warning). Call this before anything resolves an icon.
    """
    await hass.async_add_executor_job(_load_mdi_paths)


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


# Home Assistant's own icon files (`icons.py`) give an entity's icon in its state. A few domains have no entry there:
# the frontend keeps their defaults in its own code, which cannot be read from the package. These are those defaults.
_FRONTEND_DOMAIN_ICONS: dict[str, str] = {
    "input_number": "mdi:ray-vertex",
    "input_select": "mdi:format-list-bulleted",
    "input_text": "mdi:form-textbox",
}


def default_icon_for_entity(entity_id: str, device_class: str | None, state: str | None) -> str:
    """Last-resort `mdi:*` icon for an entity whose domain has no icon in Home Assistant's icon files."""
    domain, _, object_id = entity_id.partition(".")
    if domain in _FRONTEND_DOMAIN_ICONS:
        return _FRONTEND_DOMAIN_ICONS[domain]
    if domain == "zone":
        return "mdi:home" if object_id == "home" else "mdi:map-marker-radius"
    if domain == "sun":
        return "mdi:weather-night" if (state or "").strip().lower() == "below_horizon" else "mdi:white-balance-sunny"
    if domain == "timer":
        st = (state or "").strip().lower()
        if st == "active":
            return "mdi:timer-sand"
        if st == "paused":
            return "mdi:timer-pause-outline"
        return "mdi:timer-outline"
    if domain == "counter":
        return "mdi:counter"
    return "mdi:bookmark"  # what the frontend shows for a domain it does not know
