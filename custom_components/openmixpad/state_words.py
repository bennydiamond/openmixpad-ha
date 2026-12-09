"""Home Assistant's own words for a state, in a language, for the device's cards.

A state in Home Assistant's state machine is a raw key (`unlocked`, `heat_cool`); its frontend translates it. The device
draws the states itself, so the integration sends the same words with each entity (`labels`) and the device shows them.
The words are looked up where the frontend looks them up, most specific first:

1. the integration's own entity translation (`component.<platform>.entity.<domain>.<translation_key>.state.<state>`),
   for an entity whose registry entry has a `translation_key` (an enum sensor, for example);
2. the domain's words for the entity's device class (`component.<domain>.entity_component.<device_class>.state.<state>`:
   a door sensor is "Open" and "Closed", a motion sensor "Detected" and "Clear");
3. the domain's words (`component.<domain>.entity_component._.state.<state>`);
4. for the attributes whose value is a word (a climate's `hvac_action`, a humidifier's `action`), the domain's
   `state_attributes` words.

A key that is not found is left out (never an empty word): the device then draws the word from its own permanent copy of
Home Assistant's English. English is sent like every other language, because an entity's own words (an enum sensor's,
from the integration that owns it) exist only in Home Assistant. See docs/architecture/localisation_design.md.
"""

from __future__ import annotations

from collections.abc import Iterable
from typing import Any

from homeassistant.core import HomeAssistant, State
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.translation import async_get_translations

# The attributes whose value is a word the cards show (the state itself is always looked up).
WORD_ATTRIBUTES = ("hvac_action", "action")


def wants_words(language: str) -> bool:
    """Whether there is a language to ask Home Assistant for (an instance always has one)."""
    return bool((language or "").strip())


class StateWords:
    """Reads Home Assistant's translations once per language and domain, and answers from memory."""

    def __init__(self, hass: HomeAssistant) -> None:
        self._hass = hass
        self._tables: dict[str, dict[str, str]] = {}
        self._loaded: dict[str, set[tuple[str, str]]] = {}

    async def async_prepare(self, language: str, entity_ids: Iterable[str]) -> None:
        """Load the translations the given entities need, so that `labels_for` can answer without waiting."""
        if not wants_words(language):
            return
        loaded = self._loaded.setdefault(language, set())
        registry = er.async_get(self._hass)
        domains: set[str] = set()
        platforms: set[str] = set()
        for entity_id in entity_ids:
            domains.add(entity_id.split(".", 1)[0])
            entry = registry.async_get(entity_id)
            if entry is not None and entry.platform and entry.translation_key:
                platforms.add(entry.platform)
        for category, wanted in (("entity_component", domains), ("entity", platforms)):
            missing = {name for name in wanted if (category, name) not in loaded}
            if not missing:
                continue
            table = await async_get_translations(self._hass, language, category, missing)
            self._tables.setdefault(language, {}).update(table)
            loaded.update((category, name) for name in missing)

    def clear(self) -> None:
        """Forget what was read (the language of the instance changed, or translations were reloaded)."""
        self._tables.clear()
        self._loaded.clear()

    def labels_for(self, st: State, language: str) -> dict[str, str]:
        """The words Home Assistant has for this entity's state and word attributes, in `language`."""
        if not wants_words(language):
            return {}
        table = self._tables.get(language)
        if not table:
            return {}
        domain = st.entity_id.split(".", 1)[0]
        device_class = str(st.attributes.get("device_class") or "")
        labels: dict[str, str] = {}
        state = st.state
        if state and state not in ("unavailable", "unknown"):
            word = self._state_word(table, st.entity_id, domain, device_class, state)
            if word:
                labels["state"] = word
        for attribute in WORD_ATTRIBUTES:
            value = st.attributes.get(attribute)
            if isinstance(value, str) and value:
                word = table.get(f"component.{domain}.entity_component._.state_attributes.{attribute}.state.{value}")
                if word:
                    labels[attribute] = word
        return labels

    def _state_word(self, table: dict[str, str], entity_id: str, domain: str, device_class: str, state: str) -> str:
        entry = er.async_get(self._hass).async_get(entity_id)
        if entry is not None and entry.platform and entry.translation_key:
            word = table.get(f"component.{entry.platform}.entity.{domain}.{entry.translation_key}.state.{state}")
            if word:
                return word
        if device_class:
            word = table.get(f"component.{domain}.entity_component.{device_class}.state.{state}")
            if word:
                return word
        return table.get(f"component.{domain}.entity_component._.state.{state}") or ""

    def state_words_for(self, st: State, language: str, states: Iterable[str]) -> dict[str, str]:
        """The words Home Assistant has for a set of states on `st`, in `language`."""
        if not wants_words(language):
            return {}
        table = self._tables.get(language)
        if not table:
            return {}
        domain = st.entity_id.split(".", 1)[0]
        device_class = str(st.attributes.get("device_class") or "")
        out: dict[str, str] = {}
        for state in states:
            if not isinstance(state, str) or not state or state in ("unavailable", "unknown") or state in out:
                continue
            word = self._state_word(table, st.entity_id, domain, device_class, state)
            if word:
                out[state] = word
        return out

    def attribute_words_for(self, st: State, language: str, attribute: str, values: Iterable[str]) -> dict[str, str]:
        """The words Home Assistant has for an attribute's values, in `language` (entity translation then domain)."""
        if not wants_words(language):
            return {}
        table = self._tables.get(language)
        if not table:
            return {}
        domain = st.entity_id.split(".", 1)[0]
        entry = er.async_get(self._hass).async_get(st.entity_id)
        out: dict[str, str] = {}
        for value in values:
            if not isinstance(value, str) or not value:
                continue
            word = ""
            if entry is not None and entry.platform and entry.translation_key:
                word = (
                    table.get(
                        f"component.{entry.platform}.entity.{domain}.{entry.translation_key}"
                        f".state_attributes.{attribute}.state.{value}"
                    )
                    or ""
                )
            if not word:
                dom_key = f"component.{domain}.entity_component._.state_attributes.{attribute}.state.{value}"
                word = table.get(dom_key) or ""
            if word:
                out[value] = word
        return out


def locale_payload(hass: HomeAssistant) -> dict[str, Any]:
    """What the device is told about the instance: its language, country and time zone, and the unit names."""
    units = hass.config.units
    return {
        "language": str(hass.config.language or ""),
        "country": str(hass.config.country or ""),
        "time_zone": str(hass.config.time_zone or ""),
        "temperature_unit": str(units.temperature_unit or ""),
        "length_unit": str(units.length_unit or ""),
    }
