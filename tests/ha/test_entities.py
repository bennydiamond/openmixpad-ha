import datetime as dt

from homeassistant.config_entries import ConfigEntryState
from homeassistant.const import STATE_OFF, STATE_ON
from homeassistant.core import HomeAssistant

from .conftest import FakeDevice, settle


async def _setup(hass: HomeAssistant, entry) -> None:
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await settle(hass)


async def test_states_from_first_frame(hass: HomeAssistant, device: FakeDevice, entry) -> None:
    await _setup(hass, entry)
    assert entry.state is ConfigEntryState.LOADED
    light = hass.states.get("light.mixpad_d1")
    assert light.state == STATE_ON and light.attributes["brightness"] == 191
    assert hass.states.get("light.mixpad_d1_screen_backlight").state == STATE_ON
    assert hass.states.get("sensor.mixpad_d1_voltage").state == "118"
    assert hass.states.get("sensor.mixpad_d1_power").state == "42"
    assert hass.states.get("sensor.mixpad_d1_illuminance").state == "37.8"
    assert hass.states.get("binary_sensor.mixpad_d1_relay").state == STATE_ON
    assert hass.states.get("binary_sensor.mixpad_d1_fault").state == STATE_OFF
    assert hass.states.get("number.mixpad_d1_hold_time").state == "400.0"
    assert hass.states.get("select.mixpad_d1_dimming_curve").state == "logarithmic"
    assert hass.states.get("switch.mixpad_d1_night_mode").state == STATE_OFF
    assert hass.states.get("time.mixpad_d1_night_mode_start").state == "22:00:00"


async def test_dimmer_switch_mode_is_not_exposed(hass: HomeAssistant, device: FakeDevice, entry) -> None:
    """The dimmer/switch mode is changed on the device only; HA gets the curve and power-on choice."""
    await _setup(hass, entry)
    selects = {s.entity_id for s in hass.states.async_all("select")}
    assert selects == {"select.mixpad_d1_dimming_curve", "select.mixpad_d1_after_power_loss"}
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
    assert hass.states.get("light.mixpad_d1").state == STATE_OFF
    assert hass.states.get("sensor.mixpad_d1_power").state == "7"
    assert hass.states.get("switch.mixpad_d1_night_mode").state == STATE_ON


async def test_light_commands(hass: HomeAssistant, device: FakeDevice, entry) -> None:
    await _setup(hass, entry)
    await hass.services.async_call(
        "light", "turn_on", {"entity_id": "light.mixpad_d1", "brightness": 128}, blocking=True
    )
    await hass.services.async_call("light", "turn_off", {"entity_id": "light.mixpad_d1"}, blocking=True)
    await hass.services.async_call(
        "light", "turn_on", {"entity_id": "light.mixpad_d1_screen_backlight", "brightness": 255}, blocking=True
    )
    assert [(c["cmd"], c["state"], c.get("brightness_pct")) for c in device.commands] == [
        ("dimmer", "ON", 50),
        ("dimmer", "OFF", None),
        ("display", "ON", 100),
    ]


async def test_config_commands(hass: HomeAssistant, device: FakeDevice, entry) -> None:
    await _setup(hass, entry)
    await hass.services.async_call(
        "number", "set_value", {"entity_id": "number.mixpad_d1_hold_time", "value": 600}, blocking=True
    )
    await hass.services.async_call("switch", "turn_on", {"entity_id": "switch.mixpad_d1_night_mode"}, blocking=True)
    await hass.services.async_call(
        "select", "select_option", {"entity_id": "select.mixpad_d1_dimming_curve", "option": "linear"}, blocking=True
    )
    await hass.services.async_call(
        "select", "select_option", {"entity_id": "select.mixpad_d1_after_power_loss", "option": "off"}, blocking=True
    )
    await hass.services.async_call(
        "time", "set_value", {"entity_id": "time.mixpad_d1_night_mode_end", "time": dt.time(6, 30)}, blocking=True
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

    async_track_state_change_event(hass, ["event.mixpad_d1_button"], _record)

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
