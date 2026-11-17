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
