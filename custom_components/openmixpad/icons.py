"""Home Assistant's own icon for an entity in its current state, for the device's cards.

An entity's icon in Home Assistant can change with its state (a light bulb with a slash when off, a plug with a slash
for an outlet that is off). The frontend looks it up in this order, and so do we:

1. the entity's `icon` attribute (the person's choice in the entity registry, or the integration's own), fixed;
2. the integration's own entity icons (`entity.<domain>.<translation_key>` in its `icons.json`), for an entity whose
   registry entry has a `translation_key`;
3. the domain's icons for the entity's device class (`entity_component.<device_class>` in the domain's `icons.json`);
4. the domain's icons (`entity_component._`).

Each of 2 to 4 gives a `default` icon and, optionally, one icon per state (`state.<state>`): the state's own icon when
it has one, else the `default`. When nothing is found, the caller falls back to `mdi.default_icon_for_entity`.
"""

from __future__ import annotations

from collections.abc import Iterable
from typing import Any

from homeassistant.core import HomeAssistant, State
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.icon import async_get_icons

from .mdi import async_load_mdi_paths


def _pick(spec: Any, state: str) -> str:
    """The icon an `icons.json` entry gives for a state: its own, else the entry's default."""
    if not isinstance(spec, dict):
        return ""
    states = spec.get("state")
    if isinstance(states, dict):
        icon = states.get(state)
        if isinstance(icon, str) and icon:
            return icon
    icon = spec.get("default")
    return icon if isinstance(icon, str) else ""


class EntityIcons:
    """Reads Home Assistant's icon files once per domain and platform, and answers from memory."""

    def __init__(self, hass: HomeAssistant) -> None:
        self._hass = hass
        self._components: dict[str, dict[str, Any]] = {}
        self._platforms: dict[str, dict[str, Any]] = {}

    async def async_prepare(self, entity_ids: Iterable[str]) -> None:
        """Load the icon files the given entities need, so that `icon_for` can answer without waiting."""
        await async_load_mdi_paths(self._hass)
        registry = er.async_get(self._hass)
        domains: set[str] = set()
        platforms: set[str] = set()
        for entity_id in entity_ids:
            domains.add(entity_id.split(".", 1)[0])
            entry = registry.async_get(entity_id)
            if entry is not None and entry.platform and entry.translation_key:
                platforms.add(entry.platform)
        for category, wanted, cache in (
            ("entity_component", domains, self._components),
            ("entity", platforms, self._platforms),
        ):
            for name in wanted - cache.keys():
                cache[name] = await self._async_load(category, name)

    async def _async_load(self, category: str, name: str) -> dict[str, Any]:
        """One integration's icons; empty for a name Home Assistant has no icon file for."""
        try:
            loaded = await async_get_icons(self._hass, category, {name})
        except Exception:  # noqa: BLE001 - an unknown or broken integration must not stop the sync
            return {}
        return loaded.get(name) or {}

    def clear(self) -> None:
        """Forget what was read."""
        self._components.clear()
        self._platforms.clear()

    def icon_for(self, st: State) -> str:
        """The `mdi:*` icon Home Assistant's icon files give this entity in its state, or `""` when they give none."""
        domain = st.entity_id.split(".", 1)[0]
        state = st.state
        entry = er.async_get(self._hass).async_get(st.entity_id)
        if entry is not None and entry.platform and entry.translation_key:
            spec = (self._platforms.get(entry.platform) or {}).get(domain, {}).get(entry.translation_key)
            if icon := _pick(spec, state):
                return icon
        component = self._components.get(domain) or {}
        device_class = str(st.attributes.get("device_class") or "")
        if device_class and (icon := _pick(component.get(device_class), state)):
            return icon
        return _pick(component.get("_"), state)
