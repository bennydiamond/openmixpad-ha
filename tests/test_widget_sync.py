"""Tests for Home Assistant widget entity catalog and live state sync."""

from __future__ import annotations

import json

from homeassistant.core import State

from custom_components.openmixpad.mdi import default_icon_for_entity
from custom_components.openmixpad.widget_sync import (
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
