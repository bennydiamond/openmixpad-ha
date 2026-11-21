"""Tests for Home Assistant widget entity catalog and live state sync."""

from __future__ import annotations

import json

from homeassistant.core import State

from custom_components.openmixpad.mdi import default_icon_for_entity
from custom_components.openmixpad.widget_sync import extract_ui_entity_ids, serialize_entity_state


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
