"""Home Assistant's own icon for an entity, which changes with the entity's state."""

from __future__ import annotations

from homeassistant.core import HomeAssistant, State
from homeassistant.helpers import entity_registry as er

from custom_components.openmixpad.icons import EntityIcons
from custom_components.openmixpad.widget_sync import serialize_entity_state


async def _icons(hass: HomeAssistant, *entity_ids: str) -> EntityIcons:
    icons = EntityIcons(hass)
    await icons.async_prepare(entity_ids)
    return icons


async def test_a_switch_icon_follows_its_state(hass: HomeAssistant) -> None:
    icons = await _icons(hass, "switch.lamp")
    assert icons.icon_for(State("switch.lamp", "on")) == "mdi:toggle-switch-variant"
    assert icons.icon_for(State("switch.lamp", "off")) == "mdi:toggle-switch-variant-off"


async def test_an_outlet_has_its_own_plug_icons(hass: HomeAssistant) -> None:
    icons = await _icons(hass, "switch.ac")
    on = State("switch.ac", "on", {"device_class": "outlet"})
    off = State("switch.ac", "off", {"device_class": "outlet"})
    assert icons.icon_for(on) == "mdi:power-plug"
    assert icons.icon_for(off) == "mdi:power-plug-off"


async def test_a_domain_without_icon_file_entries_gives_nothing(hass: HomeAssistant) -> None:
    icons = await _icons(hass, "nonexistent_domain.x")
    assert icons.icon_for(State("nonexistent_domain.x", "on")) == ""


async def test_the_icon_sent_to_the_device_changes_with_the_state(hass: HomeAssistant) -> None:
    icons = await _icons(hass, "switch.lamp")
    on = serialize_entity_state(State("switch.lamp", "on"), hass, icons=icons)
    off = serialize_entity_state(State("switch.lamp", "off"), hass, icons=icons)
    assert on["icon"] == "mdi:toggle-switch-variant"
    assert off["icon"] == "mdi:toggle-switch-variant-off"


async def test_an_icon_attribute_stays_fixed(hass: HomeAssistant) -> None:
    icons = await _icons(hass, "switch.lamp")
    st = State("switch.lamp", "off", {"icon": "mdi:lamp"})
    assert serialize_entity_state(st, hass, icons=icons)["icon"] == "mdi:lamp"


async def test_an_integration_icon_by_translation_key_beats_the_device_class(hass: HomeAssistant) -> None:
    # The demo integration's `switch.ac` is an outlet, but its icons.json gives the translation key its own icon.
    er.async_get(hass).async_get_or_create(
        "switch",
        "demo",
        "switch2",
        suggested_object_id="ac",
        original_device_class="outlet",
        translation_key="air_conditioner",
    )
    icons = await _icons(hass, "switch.ac")
    st = State("switch.ac", "off", {"device_class": "outlet"})
    assert icons.icon_for(st) == "mdi:air-conditioner"
    assert serialize_entity_state(st, hass, icons=icons)["icon"] == "mdi:air-conditioner"


async def test_domains_get_the_icon_home_assistant_gives_them_in_each_state(hass: HomeAssistant) -> None:
    cases = [
        ("light.a", "on", {}, "mdi:lightbulb"),
        ("light.a", "off", {}, "mdi:lightbulb-off"),
        ("fan.a", "on", {}, "mdi:fan"),
        ("fan.a", "off", {}, "mdi:fan-off"),
        ("lock.a", "unlocked", {}, "mdi:lock-open-variant"),
        ("binary_sensor.d", "on", {"device_class": "garage_door"}, "mdi:garage-open"),
        ("binary_sensor.d", "off", {"device_class": "garage_door"}, "mdi:garage"),
        ("input_boolean.a", "off", {}, "mdi:close-circle-outline"),
        ("camera.a", "off", {}, "mdi:video-off"),
        ("update.a", "on", {}, "mdi:package-up"),
        ("script.a", "off", {}, "mdi:script-text"),
        ("script.a", "on", {}, "mdi:script-text-play"),
        ("scene.a", "unknown", {}, "mdi:palette"),
        ("button.a", "unknown", {"device_class": "restart"}, "mdi:restart"),
    ]
    icons = await _icons(hass, *{eid for eid, *_ in cases})
    for entity_id, state, attrs, icon in cases:
        assert icons.icon_for(State(entity_id, state, attrs)) == icon, (entity_id, state)


async def test_a_domain_home_assistant_has_no_icon_for_gets_the_fallback(hass: HomeAssistant) -> None:
    icons = await _icons(hass, "input_select.mode", "zone.home")
    select = serialize_entity_state(State("input_select.mode", "a"), hass, icons=icons)
    assert select["icon"] == "mdi:format-list-bulleted"
    assert serialize_entity_state(State("zone.home", "1"), hass, icons=icons)["icon"] == "mdi:home"
