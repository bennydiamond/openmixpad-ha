"""Tests for Home Assistant widget entity catalog and live state sync."""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta

from homeassistant.core import State
from homeassistant.util import dt as dt_util

from custom_components.openmixpad.mdi import default_icon_for_entity
from custom_components.openmixpad.widget_sync import (
    _calendar_time,
    _compact_calendar_events,
    _compact_todo_items,
    _source_friendly_name,
    extract_ui_entity_ids,
    serialize_entity_state,
)


def test_extract_ui_entity_ids_from_pages_and_main_page() -> None:
    cfg = {
        "ui": {
            "main_page": json.dumps(
                {
                    "id": "page_0",
                    "slots": [
                        {"entity_id": "", "widget_type": "main_switch", "size": "medium"},
                        {"entity_id": "sensor.living_temp", "widget_type": "sensor", "size": "small"},
                    ],
                }
            ),
            "pages": json.dumps(
                [
                    {
                        "id": "page_1",
                        "slots": [
                            {"entity_id": "binary_sensor.garage_door", "widget_type": "sensor", "size": "small"},
                            {"entity_id": "sensor.living_temp", "widget_type": "sensor", "size": "small"},
                        ],
                    }
                ]
            ),
        }
    }
    assert extract_ui_entity_ids(cfg) == ["binary_sensor.garage_door", "sensor.living_temp"]


def test_default_icon_for_entity_by_device_class_and_state() -> None:
    assert default_icon_for_entity("binary_sensor.garage", "garage_door", "on") == "mdi:garage-open"
    assert default_icon_for_entity("binary_sensor.garage", "garage_door", "off") == "mdi:garage"
    assert default_icon_for_entity("binary_sensor.lux", "light", "on") == "mdi:brightness-7"
    assert default_icon_for_entity("binary_sensor.lux", "light", "off") == "mdi:brightness-5"
    assert default_icon_for_entity("light.kitchen", None, "on") == "mdi:lightbulb"
    assert default_icon_for_entity("light.kitchen", None, "off") == "mdi:lightbulb-outline"
    assert default_icon_for_entity("sensor.co2", "carbon_dioxide", "420") == "mdi:molecule-co2"
    assert default_icon_for_entity("sensor.rain", "precipitation", "2.5") == "mdi:weather-rainy"


def test_serialize_weather_entity_with_forecast_and_optional_attrs() -> None:
    st = State(
        "weather.saint_hyacinthe_forecast",
        "partlycloudy",
        {
            "friendly_name": "Saint-Hyacinthe",
            "temperature": 18.4,
            "temperature_unit": "°C",
            "humidity": 62,
            "wind_speed": 14,
            "wind_speed_unit": "km/h",
        },
    )
    payload = serialize_entity_state(
        st,
        weather_forecast=[{"condition": "partlycloudy", "temperature": 22.0, "templow": 9.0}],
    )
    assert payload["state"] == "partlycloudy"
    assert payload["unit"] == "°C"
    assert payload["attributes"]["temperature"] == 18.4
    assert payload["attributes"]["humidity"] == 62
    assert payload["attributes"]["temp_high"] == 22.0
    assert payload["attributes"]["temp_low"] == 9.0
    assert len(payload["attributes"]["forecast"]) == 1
    assert "uv_index" not in payload["attributes"]


def test_serialize_weather_nighttime_forecast_uses_next_day_high() -> None:
    st = State(
        "weather.saint_hyacinthe_forecast",
        "clear-night",
        {
            "temperature": 4.3,
            "temperature_unit": "°C",
            "forecast": [
                {"templow": 2},
                {"temperature": 9, "templow": 1},
            ],
        },
    )
    payload = serialize_entity_state(st)
    assert payload["attributes"]["temp_high"] == 9.0
    assert payload["attributes"]["temp_low"] == 2.0


def test_serialize_climate_entity() -> None:
    st = State(
        "climate.living_room",
        "heat",
        {
            "friendly_name": "Living Room Thermostat",
            "current_temperature": 20.5,
            "temperature": 21.5,
            "temperature_unit": "°C",
            "hvac_action": "heating",
            "current_humidity": 44,
            "preset_mode": "home",
        },
    )
    payload = serialize_entity_state(st)
    assert payload["state"] == "heat"
    assert payload["unit"] == "°C"
    assert payload["attributes"]["current_temperature"] == 20.5
    assert payload["attributes"]["temperature"] == 21.5
    assert payload["attributes"]["hvac_action"] == "heating"
    assert payload["attributes"]["current_humidity"] == 44


def test_serialize_person_never_forwards_location() -> None:
    st = State(
        "person.alice",
        "home",
        {
            "friendly_name": "Alice",
            "latitude": 45.5,
            "longitude": -73.5,
            "altitude": 30,
            "vertical_accuracy": 5,
            "course": 90,
            "speed": 1.2,
            "gps_accuracy": 12,
            "source": "device_tracker.alice_phone",
            "entity_picture": "/api/image/serve/abc/512x512",
        },
    )
    attrs = serialize_entity_state(st)["attributes"]
    # The picture's address is forwarded (the device fetches it), the location is not.
    assert attrs == {
        "gps_accuracy": 12,
        "source": "device_tracker.alice_phone",
        "entity_picture": "/api/image/serve/abc/512x512",
    }


def test_entity_picture_is_forwarded_for_media_players_with_their_text() -> None:
    art = "/api/media_player_proxy/media_player.kitchen?token=abc&cache=123"
    st = State(
        "media_player.kitchen",
        "playing",
        {
            "friendly_name": "Kitchen",
            "media_title": "Song",
            "media_artist": "Band",
            "media_album_name": "Album",
            "volume_level": 0.4,
            "source": "Radio",
            "entity_picture": art,
            "source_list": ["Radio", "TV"],  # a list: not forwarded
        },
    )
    attrs = serialize_entity_state(st)["attributes"]
    assert attrs["entity_picture"] == art
    assert attrs["media_title"] == "Song"
    assert attrs["volume_level"] == 0.4
    assert "source_list" not in attrs


def test_entity_picture_is_forwarded_for_people_and_trackers_only() -> None:
    pic = {"entity_picture": "/local/x.png"}
    assert serialize_entity_state(State("device_tracker.phone", "home", pic))["attributes"] == pic
    assert "entity_picture" not in serialize_entity_state(State("sensor.camera_thing", "1", pic))["attributes"]


class _FakeStates:
    def __init__(self, states: dict[str, State]) -> None:
        self._states = states

    def get(self, entity_id: str) -> State | None:
        return self._states.get(entity_id)


class _FakeHass:
    def __init__(self, states: dict[str, State]) -> None:
        self.states = _FakeStates(states)


def test_person_source_friendly_name() -> None:
    tracker = State(
        "device_tracker.iphone_17_bianka_private_ble_tracker", "home", {"friendly_name": "iPhone 17 Bianka"}
    )
    hass = _FakeHass({tracker.entity_id: tracker})
    attrs = {"source": tracker.entity_id}
    assert _source_friendly_name(hass, attrs) == "iPhone 17 Bianka"
    assert _source_friendly_name(hass, {"source": "device_tracker.missing"}) == ""
    assert _source_friendly_name(hass, {}) == ""
    assert _source_friendly_name(None, attrs) == ""


def test_calendar_time_is_local_text_and_all_day_is_a_date() -> None:
    assert _calendar_time("2026-11-21") == ("2026-11-21", True)
    assert _calendar_time("2026-11-21T19:30:00") == ("2026-11-21 19:30", False)  # no offset: already local
    assert _calendar_time(datetime(2026, 11, 21, 19, 30)) == ("2026-11-21 19:30", False)
    assert _calendar_time(None) is None
    assert _calendar_time("not a date") is None
    # With an offset the time is converted to Home Assistant's own timezone, whatever that is.
    aware = datetime(2026, 11, 21, 19, 30, tzinfo=UTC)
    expected = (dt_util.as_local(aware).strftime("%Y-%m-%d %H:%M"), False)
    assert _calendar_time("2026-11-21T19:30:00+00:00") == expected
    assert _calendar_time(aware) == expected


def test_compact_calendar_events_keeps_recent_past_and_next_upcoming() -> None:
    now = datetime(2026, 11, 21, 12, 0, tzinfo=UTC)

    def ev(day: int, hour: int, summary: str, **extra: object) -> dict[str, object]:
        # `day` counts from 1 November, so 40 is 10 December.
        start = datetime(2026, 11, 1, hour, tzinfo=UTC) + timedelta(days=day - 1)
        return {
            "start": start.isoformat(),
            "end": (start + timedelta(hours=1)).isoformat(),
            "summary": summary,
            **extra,
        }

    events = [ev(d, 9, f"past {d}") for d in range(10, 16)]  # six events, all ended
    events.append({"start": "2026-11-21", "end": "2026-11-22", "summary": "All day today"})  # still on
    events.append(ev(21, 11, "Ended this morning"))
    events.append(ev(21, 11, "Running now", description="d" * 400, location="  Room 1  "))
    events[-1]["end"] = "2026-11-21T13:00:00+00:00"
    events += [ev(d, 15, f"later {d}") for d in range(22, 40)]  # many upcoming
    events.append({"summary": "no start"})  # skipped
    out = _compact_calendar_events(events, now)

    summaries = [e["summary"] for e in out]
    # Kept: the last three that ended and the first eight that have not. Shown in time order, so the all-day event
    # of today (not over) comes before the timed event that ended this morning.
    assert summaries[:6] == ["past 14", "past 15", "All day today", "Ended this morning", "Running now", "later 22"]
    assert len(out) == 3 + 8
    assert "no start" not in summaries
    running = next(e for e in out if e["summary"] == "Running now")
    assert running["location"] == "Room 1"
    assert len(running["description"]) == 160
    assert running["all_day"] is False
    assert next(e for e in out if e["summary"] == "All day today")["all_day"] is True
    assert _compact_calendar_events(None, now) == []


def test_calendar_entity_gets_the_event_list_and_keeps_its_own_event() -> None:
    st = State(
        "calendar.work",
        "on",
        {
            "message": "Stand-up",
            "start_time": "2026-11-21 09:00:00",
            "end_time": "2026-11-21 09:15:00",
            "all_day": False,
            "location": "Zoom",
        },
    )
    events = [{"summary": "Stand-up", "start": "2026-11-21 09:00", "all_day": False}]
    attrs = serialize_entity_state(st, None, None, events)["attributes"]
    assert attrs["events"] == events
    assert attrs["message"] == "Stand-up"
    assert attrs["all_day"] is False
    assert "events" not in serialize_entity_state(st)["attributes"]  # nothing fetched yet: just the entity's own
    assert "events" not in serialize_entity_state(State("sensor.x", "1", {}), None, None, events)["attributes"]


def test_compact_todo_items_keeps_open_then_a_few_done_in_order() -> None:
    items: list[object] = [{"summary": f"open {i}", "status": "needs_action", "uid": str(i)} for i in range(25)]
    items[3] = {"summary": "due soon", "status": "needs_action", "due": "2026-11-21"}
    items[4] = {"summary": "due at", "status": "needs_action", "due": "2026-11-21T18:30:00+00:00"}
    items[5] = {"summary": "  ", "status": "needs_action"}  # no title: skipped
    items += [{"summary": f"done {i}", "status": "completed"} for i in range(8)]
    items.append("not an item")
    out = _compact_todo_items(items)

    open_out = [i for i in out if not i["done"]]
    done_out = [i for i in out if i["done"]]
    assert len(open_out) == 20 and len(done_out) == 5
    assert out[: len(open_out)] == open_out, "open items come first, in the list's own order"
    assert [i["summary"] for i in open_out[:6]] == ["open 0", "open 1", "open 2", "due soon", "due at", "open 6"]
    assert open_out[3]["due"] == "2026-11-21"  # a date stays a date
    expected_due = dt_util.as_local(datetime(2026, 11, 21, 18, 30, tzinfo=UTC)).strftime("%Y-%m-%d %H:%M")
    assert open_out[4]["due"] == expected_due
    assert "due" not in open_out[0]
    assert [i["summary"] for i in done_out] == [f"done {i}" for i in range(5)]
    assert _compact_todo_items(None) == []


def test_todo_entity_gets_its_items_and_the_count_stays_the_state() -> None:
    st = State("todo.shopping_list", "2", {"friendly_name": "Shopping list"})
    items = [{"summary": "Milk", "done": False}, {"summary": "Eggs", "done": False}]
    payload = serialize_entity_state(st, None, None, None, items)
    assert payload["state"] == "2"
    assert payload["attributes"]["items"] == items
    assert "items" not in serialize_entity_state(st)["attributes"]  # not fetched yet: just the count
    # An empty list is still sent: the list really is empty (or everything is done).
    assert serialize_entity_state(st, None, None, None, [])["attributes"]["items"] == []
    assert "items" not in serialize_entity_state(State("sensor.x", "1", {}), None, None, None, items)["attributes"]


def test_fan_attributes_are_forwarded_without_the_lists() -> None:
    st = State(
        "fan.living_room",
        "on",
        {
            "friendly_name": "Living room fan",
            "percentage": 66,
            "percentage_step": 33.333333333333336,
            "preset_mode": "auto",
            "preset_modes": ["auto", "smart", "sleep"],  # a list: not forwarded
            "oscillating": True,
            "direction": "reverse",
        },
    )
    attrs = serialize_entity_state(st)["attributes"]
    assert attrs == {
        "percentage": 66,
        "percentage_step": 33.333333333333336,
        "preset_mode": "auto",
        "oscillating": True,
        "direction": "reverse",
    }


def test_fan_gets_the_fan_icon_unless_it_has_its_own() -> None:
    assert serialize_entity_state(State("fan.a", "on", {}))["icon"] == "mdi:fan"
    assert serialize_entity_state(State("fan.a", "off", {}))["icon"] == "mdi:fan-off"
    assert serialize_entity_state(State("fan.a", "unavailable", {}))["icon"] == "mdi:fan-off"
    assert serialize_entity_state(State("fan.a", "on", {"icon": "mdi:ceiling-fan"}))["icon"] == "mdi:ceiling-fan"
    assert default_icon_for_entity("fan.a", None, "on") == "mdi:fan"


def test_humidifier_attributes_and_icon() -> None:
    st = State(
        "humidifier.bedroom",
        "on",
        {
            "friendly_name": "Bedroom humidifier",
            "action": "humidifying",
            "current_humidity": 45,
            "humidity": 65,
            "mode": "eco",
            "available_modes": ["eco", "sleep"],  # a list: not forwarded
            "min_humidity": 0,
            "max_humidity": 100,
        },
    )
    payload = serialize_entity_state(st)
    assert payload["icon"] == "mdi:air-humidifier"
    attrs = payload["attributes"]
    assert attrs["action"] == "humidifying"
    assert (attrs["current_humidity"], attrs["humidity"], attrs["mode"]) == (45, 65, "eco")
    assert "available_modes" not in attrs
    assert serialize_entity_state(State("humidifier.b", "off", {}))["icon"] == "mdi:air-humidifier-off"
    assert serialize_entity_state(State("humidifier.b", "on", {"icon": "mdi:water"}))["icon"] == "mdi:water"


def test_water_heater_attributes_unit_and_icon() -> None:
    st = State(
        "water_heater.tank",
        "eco",
        {
            "friendly_name": "Tank",
            "operation_mode": "eco",
            "operation_list": ["eco", "electric", "off"],  # a list: not forwarded
            "temperature": 55,
            "current_temperature": 48.5,
            "away_mode": "on",
            "min_temp": 40,
            "max_temp": 60,
            "temperature_unit": "°C",
        },
    )
    payload = serialize_entity_state(st)
    assert payload["icon"] == "mdi:water-boiler"
    assert payload["unit"] == "°C"
    attrs = payload["attributes"]
    assert (attrs["operation_mode"], attrs["temperature"], attrs["current_temperature"]) == ("eco", 55, 48.5)
    assert attrs["away_mode"] == "on"
    assert "operation_list" not in attrs
    assert serialize_entity_state(State("water_heater.t", "off", {}))["icon"] == "mdi:water-boiler-off"
    assert serialize_entity_state(State("water_heater.t", "unavailable", {}))["icon"] == "mdi:water-boiler-off"
    assert serialize_entity_state(State("water_heater.t", "gas", {}))["icon"] == "mdi:water-boiler"


def test_valve_attributes_and_icon() -> None:
    st = State(
        "valve.garden",
        "open",
        {
            "friendly_name": "Garden",
            "device_class": "water",
            "current_position": 70,
            "is_closed": False,
            "supported_features": 15,
        },
    )
    payload = serialize_entity_state(st)
    assert payload["icon"] == "mdi:valve-open"
    attrs = payload["attributes"]
    assert (attrs["current_position"], attrs["is_closed"]) == (70, False)
    assert serialize_entity_state(State("valve.v", "closed", {}))["icon"] == "mdi:valve-closed"
    assert serialize_entity_state(State("valve.v", "opening", {}))["icon"] == "mdi:valve"
    assert serialize_entity_state(State("valve.v", "closing", {}))["icon"] == "mdi:valve"
    gas = State("valve.gas", "closed", {"device_class": "gas"})
    assert serialize_entity_state(gas)["icon"] == "mdi:meter-gas"
    assert serialize_entity_state(State("valve.v", "open", {"icon": "mdi:water"}))["icon"] == "mdi:water"


def test_air_quality_attributes_unit_and_icon() -> None:
    st = State(
        "air_quality.home",
        "14",
        {
            "friendly_name": "Home",
            "particulate_matter_2_5": 14,
            "particulate_matter_10": 23,
            "nitrogen_oxide": 100,
            "unit_of_measurement": "µg/m³",
            "attribution": "Powered by Home Assistant",
        },
    )
    payload = serialize_entity_state(st)
    assert payload["icon"] == "mdi:air-filter"
    assert payload["unit"] == "µg/m³"
    attrs = payload["attributes"]
    assert (attrs["particulate_matter_2_5"], attrs["particulate_matter_10"], attrs["nitrogen_oxide"]) == (14, 23, 100)
    assert serialize_entity_state(State("air_quality.x", "5", {"icon": "mdi:blur"}))["icon"] == "mdi:blur"


def test_update_attributes_and_icon() -> None:
    st = State(
        "update.bulb",
        "on",
        {
            "friendly_name": "Bulb",
            "installed_version": "1.93.3",
            "latest_version": "1.94.2",
            "title": "Philips Lamps Firmware",
            "in_progress": False,
            "update_percentage": None,
            "release_summary": "Added support for effects",
            "auto_update": False,
        },
    )
    payload = serialize_entity_state(st)
    assert payload["icon"] == "mdi:package-up"
    attrs = payload["attributes"]
    assert (attrs["installed_version"], attrs["latest_version"]) == ("1.93.3", "1.94.2")
    assert (attrs["title"], attrs["in_progress"]) == ("Philips Lamps Firmware", False)
    assert serialize_entity_state(State("update.b", "off", {}))["icon"] == "mdi:package"
    assert serialize_entity_state(State("update.b", "on", {"icon": "mdi:chip"}))["icon"] == "mdi:chip"


def test_siren_icon_and_state() -> None:
    tones = {"friendly_name": "Siren", "available_tones": ["fire", "alarm"]}
    on = serialize_entity_state(State("siren.s", "on", tones))
    assert on["icon"] == "mdi:bullhorn"
    assert on["state"] == "on"
    assert "available_tones" not in on["attributes"]  # a list: not forwarded
    assert serialize_entity_state(State("siren.s", "off", {}))["icon"] == "mdi:bullhorn"


def test_remote_icon_and_activity() -> None:
    hub = State("remote.hub", "on", {"current_activity": "Watch TV", "activity_list": ["Watch TV", "PowerOff"]})
    payload = serialize_entity_state(hub)
    assert payload["icon"] == "mdi:remote"
    assert payload["attributes"]["current_activity"] == "Watch TV"
    assert "activity_list" not in payload["attributes"]  # a list: not forwarded
    assert serialize_entity_state(State("remote.hub", "off", {}))["icon"] == "mdi:remote-off"


def test_camera_and_image_forward_the_picture_address_only() -> None:
    cam = State(
        "camera.door",
        "streaming",
        {
            "friendly_name": "Door",
            "entity_picture": "/api/camera_proxy/camera.door?token=abc",
            "access_token": "abc",
            "frontend_stream_type": "hls",
        },
    )
    payload = serialize_entity_state(cam)
    assert payload["icon"] == "mdi:video"
    assert payload["attributes"]["entity_picture"] == "/api/camera_proxy/camera.door?token=abc"
    assert "access_token" not in payload["attributes"]  # the address already carries it
    assert serialize_entity_state(State("camera.door", "off", {}))["icon"] == "mdi:video-off"
    img = State("image.map", "2026-11-22T10:00:00+00:00", {"entity_picture": "/api/image_proxy/image.map?token=x"})
    payload = serialize_entity_state(img)
    assert payload["icon"] == "mdi:image"
    assert payload["attributes"]["entity_picture"] == "/api/image_proxy/image.map?token=x"
    assert payload["state"] == "2026-11-22T10:00:00+00:00"


def test_geo_location_keeps_its_distance_and_never_its_coordinates() -> None:
    from custom_components.openmixpad.const import SUPPORTED_EXPOSED_DOMAINS

    assert "geo_location" in SUPPORTED_EXPOSED_DOMAINS  # the allowlist picker offers only these domains
    quake = State(
        "geo_location.quake",
        "14.3",
        {"source": "demo", "latitude": 0.02, "longitude": -0.12, "unit_of_measurement": "km", "magnitude": 4.5},
    )
    payload = serialize_entity_state(quake)
    assert payload["state"] == "14.3"
    assert payload["unit"] == "km"
    assert payload["icon"] == "mdi:map-marker"
    assert payload["attributes"]["source"] == "demo"
    assert payload["attributes"]["magnitude"] == 4.5
    assert "latitude" not in payload["attributes"]
    assert "longitude" not in payload["attributes"]
    own = State("geo_location.storm", "33.3", {"icon": "mdi:weather-lightning-rainy", "unit_of_measurement": "km"})
    assert serialize_entity_state(own)["icon"] == "mdi:weather-lightning-rainy"


def test_value_like_domains_get_their_default_icons_and_keep_their_scalar_attributes() -> None:
    expected = {
        "number.volume": "mdi:ray-vertex",
        "input_number.x": "mdi:ray-vertex",
        "select.speed": "mdi:format-list-bulleted",
        "input_select.x": "mdi:format-list-bulleted",
        "text.note": "mdi:form-textbox",
        "input_text.x": "mdi:form-textbox",
        "date.d": "mdi:calendar",
        "time.t": "mdi:clock-outline",
        "datetime.dt": "mdi:calendar-clock",
        "input_datetime.x": "mdi:calendar-clock",
        "button.push": "mdi:gesture-tap-button",
        "input_button.x": "mdi:gesture-tap-button",
        "scene.evening": "mdi:palette",
        "event.doorbell": "mdi:gesture-double-tap",
    }
    for entity_id, icon in expected.items():
        assert serialize_entity_state(State(entity_id, "x", {}))["icon"] == icon, entity_id
    assert serialize_entity_state(State("input_boolean.x", "on", {}))["icon"] == "mdi:toggle-switch"
    assert serialize_entity_state(State("input_boolean.x", "off", {}))["icon"] == "mdi:toggle-switch-off"
    assert serialize_entity_state(State("switch.x", "on", {}))["icon"] == "mdi:toggle-switch"
    assert serialize_entity_state(State("switch.x", "off", {}))["icon"] == "mdi:toggle-switch-off"
    # An icon the entity sets itself wins.
    assert serialize_entity_state(State("number.v", "1", {"icon": "mdi:volume-high"}))["icon"] == "mdi:volume-high"

    attrs = serialize_entity_state(
        State("number.volume", "42", {"min": 0, "max": 100, "step": 1, "mode": "slider", "unit_of_measurement": "%"})
    )
    assert attrs["unit"] == "%"
    assert (attrs["attributes"]["min"], attrs["attributes"]["max"]) == (0, 100)
    event_attrs = {"event_type": "single_click", "event_types": ["single_click"]}
    event = serialize_entity_state(State("event.button", "2026-11-21T19:26:42+00:00", event_attrs))["attributes"]
    assert event == {"event_type": "single_click"}  # the list of types is not sent
    # A password-mode text keeps its mode, so the device can hide the value.
    assert serialize_entity_state(State("text.pw", "secret", {"mode": "password"}))["attributes"]["mode"] == "password"


def test_media_player_capabilities_and_bounded_lists() -> None:
    from homeassistant.components.media_player import MediaPlayerEntityFeature

    from custom_components.openmixpad.widget_sync import redact_action_data

    features = (
        MediaPlayerEntityFeature.PLAY
        | MediaPlayerEntityFeature.PAUSE
        | MediaPlayerEntityFeature.VOLUME_STEP
        | MediaPlayerEntityFeature.SELECT_SOURCE
    )
    st = State(
        "media_player.tv",
        "playing",
        {
            "supported_features": int(features),
            "source_list": ["HDMI 1", "Spotify"],
            "sound_mode_list": ["Movie", "Music"],
        },
    )
    ro = serialize_entity_state(st, readonly_allowed=True, controllable=False)
    assert ro["readonly_allowed"] is True
    assert ro["controllable"] is False
    assert "capabilities" not in ro
    assert "source_list" not in ro["attributes"]

    ctrl = serialize_entity_state(st, readonly_allowed=False, controllable=True)
    assert ctrl["readonly_allowed"] is False
    assert ctrl["controllable"] is True
    assert ctrl["capabilities"] == ["play", "pause", "volume_step", "select_source"]
    assert ctrl["attributes"]["source_list"] == ["HDMI 1", "Spotify"]
    assert ctrl["attributes"]["sound_mode_list"] == ["Movie", "Music"]

    redacted = redact_action_data({"code": "1234", "pin": "9999", "volume_level": 0.5})
    assert redacted == {"code": "***", "pin": "***", "volume_level": 0.5}


def test_light_capabilities_mireds_and_effect_capping() -> None:
    from homeassistant.components.light import LightEntityFeature

    features = LightEntityFeature.EFFECT | LightEntityFeature.TRANSITION
    st = State(
        "light.living_room",
        "on",
        {
            "supported_features": int(features),
            "supported_color_modes": ["color_temp", "rgb"],
            "brightness": 128,
            "color_temp": 250,
            "min_mireds": 153,
            "max_mireds": 500,
            "rgb_color": [255, 149, 0],
            "effect_list": [f"Effect {i} " + ("x" * 50) for i in range(40)],
        },
    )
    ro = serialize_entity_state(st, readonly_allowed=True, controllable=False)
    assert ro["controllable"] is False
    assert "capabilities" not in ro
    assert "effect_list" not in ro["attributes"]
    assert ro["attributes"]["color_temp_kelvin"] == 4000
    assert ro["attributes"]["min_color_temp_kelvin"] == 2000
    assert ro["attributes"]["max_color_temp_kelvin"] == 6536
    assert ro["attributes"]["rgb_color"] == [255, 149, 0]

    ctrl = serialize_entity_state(st, readonly_allowed=False, controllable=True)
    assert ctrl["controllable"] is True
    assert ctrl["capabilities"] == ["brightness", "color", "color_temp", "effect", "on_off", "transition"]
    effects = ctrl["attributes"]["effect_list"]
    assert len(effects) == 32
    assert all(len(item) <= 40 for item in effects)


def test_light_service_data_validation(hass) -> None:
    from custom_components.openmixpad.widget_sync import _validate_light_service_data

    hass.states.async_set(
        "light.desk",
        "on",
        {
            "min_color_temp_kelvin": 2700,
            "max_color_temp_kelvin": 6500,
            "effect_list": ["Rainbow", "Pulse"],
        },
    )
    data = {
        "brightness_pct": 150,
        "color_temp_kelvin": 1800,
        "rgb_color": [300, -5, 128],
        "effect": "Rainbow",
        "transition": 15,
    }
    assert _validate_light_service_data(hass, "light.desk", data) is None
    assert data == {
        "brightness_pct": 100,
        "color_temp_kelvin": 2700,
        "rgb_color": [255, 0, 128],
        "effect": "Rainbow",
        "transition": 10.0,
    }
    assert _validate_light_service_data(hass, "light.desk", {"effect": "Unknown"}) == "effect is not in effect_list"
    assert _validate_light_service_data(hass, "light.desk", {"rgb_color": [1, 2]}) == "invalid rgb_color"


def test_valve_capabilities_and_position_validation() -> None:
    from homeassistant.components.valve import ValveEntityFeature

    from custom_components.openmixpad.widget_sync import _validate_valve_service_data

    on_off_st = State(
        "valve.shutoff",
        "closed",
        {"supported_features": int(ValveEntityFeature.OPEN | ValveEntityFeature.CLOSE)},
    )
    ctrl_on_off = serialize_entity_state(on_off_st, readonly_allowed=False, controllable=True)
    assert ctrl_on_off["capabilities"] == ["open", "close"]

    pos_st = State(
        "valve.irrigation",
        "open",
        {
            "supported_features": int(
                ValveEntityFeature.OPEN
                | ValveEntityFeature.CLOSE
                | ValveEntityFeature.STOP
                | ValveEntityFeature.SET_POSITION
            ),
            "current_position": 65,
        },
    )
    ro = serialize_entity_state(pos_st, readonly_allowed=True, controllable=False)
    assert "capabilities" not in ro
    ctrl_pos = serialize_entity_state(pos_st, readonly_allowed=False, controllable=True)
    assert ctrl_pos["capabilities"] == ["open", "close", "stop", "set_position"]
    assert ctrl_pos["attributes"]["current_position"] == 65

    data = {"position": 135}
    assert _validate_valve_service_data(data) is None
    assert data == {"position": 100}
    data_low = {"position": -10}
    assert _validate_valve_service_data(data_low) is None
    assert data_low == {"position": 0}
    assert _validate_valve_service_data({"position": True}) == "invalid position"


def test_cover_capabilities_and_position_validation() -> None:
    from homeassistant.components.cover import CoverEntityFeature

    from custom_components.openmixpad.widget_sync import _validate_cover_service_data

    st = State(
        "cover.blinds",
        "open",
        {
            "supported_features": int(
                CoverEntityFeature.OPEN
                | CoverEntityFeature.CLOSE
                | CoverEntityFeature.STOP
                | CoverEntityFeature.SET_POSITION
                | CoverEntityFeature.SET_TILT_POSITION
            ),
            "current_position": 80,
            "current_tilt_position": 45,
        },
    )
    ctrl = serialize_entity_state(st, readonly_allowed=False, controllable=True)
    assert ctrl["capabilities"] == ["open", "close", "stop", "set_position", "set_tilt_position"]
    data = {"position": 120, "tilt_position": -5}
    assert _validate_cover_service_data(data) is None
    assert data == {"position": 100, "tilt_position": 0}
    assert _validate_cover_service_data({"tilt_position": False}) == "invalid tilt_position"


def test_switch_input_boolean_and_automation_capabilities_and_validation() -> None:
    from custom_components.openmixpad.widget_sync import (
        _AUTOMATION_ALLOWED_SERVICES,
        _TOGGLE_ALLOWED_SERVICES,
        _validate_automation_service_data,
    )

    sw = serialize_entity_state(State("switch.ac", "on", {}), readonly_allowed=False, controllable=True)
    ib = serialize_entity_state(State("input_boolean.guest_mode", "off", {}), readonly_allowed=False, controllable=True)
    auto = serialize_entity_state(
        State("automation.night_lights", "on", {"last_triggered": "2026-11-29T10:00:00+00:00"}),
        readonly_allowed=False,
        controllable=True,
    )
    assert sw["capabilities"] == ["turn_on", "turn_off", "toggle"]
    assert ib["capabilities"] == ["turn_on", "turn_off", "toggle"]
    assert auto["capabilities"] == ["turn_on", "turn_off", "toggle", "trigger"]
    assert "last_triggered" in auto["attributes"]
    assert set(_TOGGLE_ALLOWED_SERVICES) == {"turn_on", "turn_off", "toggle"}
    assert set(_AUTOMATION_ALLOWED_SERVICES) == {"turn_on", "turn_off", "toggle", "trigger"}
    assert _AUTOMATION_ALLOWED_SERVICES["trigger"] == frozenset({"skip_condition"})
    assert _validate_automation_service_data({"skip_condition": False}) is None
    assert _validate_automation_service_data({"skip_condition": "yes"}) == "skip_condition must be a boolean"
