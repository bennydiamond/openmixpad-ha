import datetime as dt

from homeassistant.config_entries import ConfigEntryState
from homeassistant.const import STATE_OFF, STATE_ON, EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er

from .conftest import FakeDevice, settle


async def _setup(hass: HomeAssistant, entry) -> None:
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await settle(hass)


async def test_states_from_first_frame(hass: HomeAssistant, device: FakeDevice, entry) -> None:
    await _setup(hass, entry)
    assert entry.state is ConfigEntryState.LOADED
    light = hass.states.get("light.kitchen")
    assert light.state == STATE_ON and light.attributes["brightness"] == 191
    assert hass.states.get("light.kitchen_screen_backlight").state == STATE_ON
    # The light's own name ("Reading lamp", shown on the LCD) is not what the ids are built from.
    assert hass.states.get("light.reading_lamp") is None
    assert hass.states.get("sensor.kitchen_voltage").state == "118"
    assert hass.states.get("sensor.kitchen_power").state == "42"
    assert hass.states.get("sensor.kitchen_illuminance").state == "37.8"
    assert hass.states.get("sensor.kitchen_free_memory").state == "256"
    assert hass.states.get("sensor.kitchen_userdata_free_space").state == "1024"
    assert hass.states.get("sensor.kitchen_cpu_usage").state == "12.5"
    assert hass.states.get("sensor.kitchen_cpu_load_1m").state == "0.42"
    assert hass.states.get("sensor.kitchen_cpu_load_5m").state == "0.35"
    assert hass.states.get("sensor.kitchen_cpu_load_15m").state == "0.28"
    assert hass.states.get("binary_sensor.kitchen_output") is None
    assert hass.states.get("sensor.kitchen_conduction") is None
    assert hass.states.get("binary_sensor.kitchen_fault").state == STATE_OFF
    assert hass.states.get("number.kitchen_hold_time").state == "400.0"
    assert hass.states.get("select.kitchen_dimming_curve").state == "logarithmic"
    assert hass.states.get("switch.kitchen_lcd_night_mode_enable").state == STATE_OFF
    assert hass.states.get("switch.kitchen_lcd_night_mode_enable").name == "Kitchen LCD Night Mode Enable"
    reg = er.async_get(hass)
    assert reg.async_get("switch.kitchen_lcd_night_mode_enable").entity_category is EntityCategory.CONFIG
    assert reg.async_get("light.kitchen_screen_backlight").entity_category is None
    assert reg.async_get("button.kitchen_wake_screen").entity_category is None
    assert hass.states.get("switch.kitchen_auto_return_to_main_page").state == STATE_OFF
    assert hass.states.get("number.kitchen_auto_return_timeout").state == "30.0"
    assert hass.states.get("number.kitchen_double_press_on_brightness").state == "100.0"
    assert reg.async_get("switch.kitchen_auto_return_to_main_page").entity_category is EntityCategory.CONFIG
    assert reg.async_get("binary_sensor.kitchen_output").entity_category is EntityCategory.DIAGNOSTIC
    assert reg.async_get("binary_sensor.kitchen_output").disabled_by is er.RegistryEntryDisabler.INTEGRATION
    # The unique id keeps the old name, so that an existing installation keeps its entity.
    assert reg.async_get("binary_sensor.kitchen_output").unique_id.endswith("_relay")
    assert reg.async_get("sensor.kitchen_conduction").entity_category is EntityCategory.DIAGNOSTIC
    assert reg.async_get("sensor.kitchen_conduction").disabled_by is er.RegistryEntryDisabler.INTEGRATION
    assert reg.async_get("sensor.kitchen_free_memory").entity_category is EntityCategory.DIAGNOSTIC
    assert reg.async_get("sensor.kitchen_free_memory").disabled_by is None
    assert reg.async_get("sensor.kitchen_userdata_free_space").entity_category is EntityCategory.DIAGNOSTIC
    assert reg.async_get("sensor.kitchen_userdata_free_space").disabled_by is None
    assert reg.async_get("sensor.kitchen_cpu_usage").entity_category is EntityCategory.DIAGNOSTIC
    assert reg.async_get("sensor.kitchen_cpu_usage").disabled_by is None
    assert reg.async_get("sensor.kitchen_cpu_load_1m").entity_category is EntityCategory.DIAGNOSTIC
    assert reg.async_get("sensor.kitchen_cpu_load_1m").disabled_by is None
    assert reg.async_get("sensor.kitchen_cpu_load_5m").entity_category is EntityCategory.DIAGNOSTIC
    assert reg.async_get("sensor.kitchen_cpu_load_5m").disabled_by is None
    assert reg.async_get("sensor.kitchen_cpu_load_15m").entity_category is EntityCategory.DIAGNOSTIC
    assert reg.async_get("sensor.kitchen_cpu_load_15m").disabled_by is None
    assert reg.async_get("number.kitchen_auto_return_timeout").entity_category is EntityCategory.CONFIG
    assert hass.states.get("time.kitchen_night_mode_start").state == "22:00:00"


async def test_dimmer_switch_mode_is_not_exposed(hass: HomeAssistant, device: FakeDevice, entry) -> None:
    """The dimmer/switch mode is changed on the device only; HA gets the curve, power-on, and LCD page."""
    await _setup(hass, entry)
    selects = {s.entity_id for s in hass.states.async_all("select")}
    assert selects == {
        "select.kitchen_dimming_curve",
        "select.kitchen_after_power_loss",
        "select.kitchen_lcd_page",
    }
    assert not [
        s.entity_id for s in hass.states.async_all() if "dimmer_mode" in s.entity_id or "switch_mode" in s.entity_id
    ]


async def test_push_updates(hass: HomeAssistant, device: FakeDevice, entry) -> None:
    await _setup(hass, entry)
    await device.push("dimmer", {"state": "OFF", "brightness_255": 0})
    await device.push(
        "sensors",
        {**device.state["sensors"], "power_meter": {**device.state["sensors"]["power_meter"], "active_power_w": 7}},
    )
    await device.push("config", {"namespace": "display", "settings": {"night_mode_enabled": "true"}})
    await settle(hass)
    assert hass.states.get("light.kitchen").state == STATE_OFF
    assert hass.states.get("sensor.kitchen_power").state == "7"
    assert hass.states.get("switch.kitchen_lcd_night_mode_enable").state == STATE_ON


async def test_light_commands(hass: HomeAssistant, device: FakeDevice, entry) -> None:
    await _setup(hass, entry)
    await hass.services.async_call("light", "turn_on", {"entity_id": "light.kitchen", "brightness": 128}, blocking=True)
    await hass.services.async_call("light", "turn_off", {"entity_id": "light.kitchen"}, blocking=True)
    await hass.services.async_call(
        "light", "turn_on", {"entity_id": "light.kitchen_screen_backlight", "brightness": 255}, blocking=True
    )
    await hass.services.async_call("button", "press", {"entity_id": "button.kitchen_wake_screen"}, blocking=True)
    assert [(c["cmd"], c.get("state"), c.get("brightness_pct"), c.get("command")) for c in device.commands] == [
        ("dimmer", "ON", 50, None),
        ("dimmer", "OFF", None, None),
        ("display", "ON", 100, None),
        ("screen", None, None, "wake"),
    ]


async def test_config_commands(hass: HomeAssistant, device: FakeDevice, entry) -> None:
    await _setup(hass, entry)
    await hass.services.async_call(
        "number", "set_value", {"entity_id": "number.kitchen_hold_time", "value": 600}, blocking=True
    )
    await hass.services.async_call(
        "switch", "turn_on", {"entity_id": "switch.kitchen_lcd_night_mode_enable"}, blocking=True
    )
    await hass.services.async_call(
        "select", "select_option", {"entity_id": "select.kitchen_dimming_curve", "option": "linear"}, blocking=True
    )
    await hass.services.async_call(
        "select", "select_option", {"entity_id": "select.kitchen_after_power_loss", "option": "off"}, blocking=True
    )
    await hass.services.async_call(
        "time", "set_value", {"entity_id": "time.kitchen_night_mode_end", "time": dt.time(6, 30)}, blocking=True
    )
    assert device.commands == [
        {
            "id": device.commands[0]["id"],
            "cmd": "config.set",
            "namespace": "button",
            "settings": {"hold_threshold_ms": "600"},
        },
        {
            "id": device.commands[1]["id"],
            "cmd": "config.set",
            "namespace": "display",
            "settings": {"night_mode_enabled": "true"},
        },
        {"id": device.commands[2]["id"], "cmd": "dimmer", "curve": "linear"},
        {"id": device.commands[3]["id"], "cmd": "config.set", "namespace": "dimmer", "settings": {"power_on": "off"}},
        {
            "id": device.commands[4]["id"],
            "cmd": "config.set",
            "namespace": "display",
            "settings": {"night_end": "06:30"},
        },
    ]


async def test_button_events_fire_only_for_gestures(hass: HomeAssistant, device: FakeDevice, entry) -> None:
    """The frames of a real double click then a 2 s hold, as the device sent them (press, release and the
    hold ticks are steps, not gestures)."""
    from homeassistant.helpers.event import async_track_state_change_event

    await _setup(hass, entry)
    seen: list[tuple[str, int]] = []

    def _record(event) -> None:
        new = event.data["new_state"]
        if new and new.attributes.get("event_type"):
            seen.append((new.attributes["event_type"], new.attributes["duration_ms"]))

    async_track_state_change_event(hass, ["event.kitchen_button"], _record)

    frames = [
        ("press", 0),
        ("release", 82),
        ("press", 0),
        ("release", 110),
        ("double_click", 311),
        ("press", 0),
        ("hold_start", 400),
        ("hold_tick", 520),
        ("hold_tick", 640),
        ("release", 2249),
        ("hold_release", 2249),
    ]
    for gesture, ms in frames:
        await device.push("button", {"last_gesture": gesture, "last_duration_ms": ms, "pressed": False})
    await settle(hass)
    assert seen == [("double_click", 311), ("hold_start", 400), ("hold_release", 2249)]

    # The same gesture repeated by the 5 s `sensors` frame, or by a reconnect's `state` frame, is not a new event.
    await device.push(
        "sensors", {**device.state["sensors"], "button": {"last_gesture": "hold_release", "last_duration_ms": 2249}}
    )
    await settle(hass)
    assert len(seen) == 3


async def test_two_devices_get_distinct_entity_ids(hass: HomeAssistant, device: FakeDevice, entry) -> None:
    """Entity ids start with the device name, so two rooms are told apart; a second unit that
    was given the same name still gets its own ids (Home Assistant adds _2) because unique ids come from the
    device id, not the name."""
    from homeassistant.helpers import entity_registry as er
    from pytest_homeassistant_custom_component.common import MockConfigEntry

    from .conftest import DEVICE_ID

    await _setup(hass, entry)
    bedroom = await FakeDevice(device_id="mixpad_d1_aaaaaaaaaaaa", name="Bedroom").start()
    twin = await FakeDevice(device_id="mixpad_d1_bbbbbbbbbbbb", name="Kitchen").start()
    try:
        for dev in (bedroom, twin):
            e = MockConfigEntry(
                domain="openmixpad",
                unique_id=dev.state["device_id"],
                data={"host": "127.0.0.1", "port": dev.server.port},
            )
            e.add_to_hass(hass)
            assert await hass.config_entries.async_setup(e.entry_id)
        await settle(hass)

        assert hass.states.get("light.kitchen").state == STATE_ON
        assert hass.states.get("light.bedroom").state == STATE_ON
        assert hass.states.get("light.kitchen_2").state == STATE_ON  # the unit that is also called Kitchen
        assert hass.states.get("sensor.bedroom_voltage") is not None

        registry = er.async_get(hass)
        unique = [e.unique_id for e in registry.entities.values() if e.platform == "openmixpad"]
        assert len(unique) == len(set(unique))
        assert registry.async_get_entity_id("light", "openmixpad", f"{DEVICE_ID}_dimmer") == "light.kitchen"
    finally:
        await bedroom.stop()
        await twin.stop()


async def test_lcd_page_select_and_deletion_fallback(hass: HomeAssistant, device: FakeDevice, entry) -> None:
    """LCD page select tracks ui.pages, sends ui.set_page, and resets to Page 0 if the selected page is deleted."""
    import json

    await _setup(hass, entry)

    state = hass.states.get("select.kitchen_lcd_page")
    assert state is not None
    assert state.state == "Page 0"
    assert state.attributes["options"] == ["Page 0"]

    # Push a page registry update with two custom pages.
    pages = [
        {"id": "page_1", "title": "Sensors", "layout": "widgets", "slots": []},
        {"id": "page_2", "title": "Media", "layout": "widgets", "slots": []},
    ]
    await device.push("config", {"namespace": "ui", "settings": {"pages": json.dumps(pages)}})
    await settle(hass)

    state = hass.states.get("select.kitchen_lcd_page")
    assert state.attributes["options"] == ["Page 0", "Page 1: Sensors", "Page 2: Media"]
    assert state.state == "Page 0"

    # Select Page 1 ("Sensors").
    await hass.services.async_call(
        "select",
        "select_option",
        {"entity_id": "select.kitchen_lcd_page", "option": "Page 1: Sensors"},
        blocking=True,
    )
    assert {k: v for k, v in device.commands[-1].items() if k != "id"} == {"cmd": "ui.set_page", "page": 1}
    assert hass.states.get("select.kitchen_lcd_page").state == "Page 1: Sensors"

    # Delete page_1 in the LCD UI Editor while it is selected -> must return to Page 0.
    device.commands.clear()
    await device.push(
        "config",
        {"namespace": "ui", "settings": {"pages": json.dumps([pages[1]])}},
    )
    await settle(hass)

    state = hass.states.get("select.kitchen_lcd_page")
    assert state.attributes["options"] == ["Page 0", "Page 1: Media"]
    assert state.state == "Page 0"
    assert any(c.get("cmd") == "ui.set_page" and c.get("page") == 0 for c in device.commands)

    # Select Page 1 ("Media"), then verify device-initiated page swipe back to Page 0 updates HA.
    await hass.services.async_call(
        "select",
        "select_option",
        {"entity_id": "select.kitchen_lcd_page", "option": "Page 1: Media"},
        blocking=True,
    )
    assert hass.states.get("select.kitchen_lcd_page").state == "Page 1: Media"

    await device.push("display", {"current_page": 0})
    await settle(hass)
    assert hass.states.get("select.kitchen_lcd_page").state == "Page 0"
