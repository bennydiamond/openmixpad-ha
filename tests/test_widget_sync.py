"""Tests for Home Assistant widget entity catalog and live state sync."""

from __future__ import annotations

import json

from custom_components.openmixpad.mdi import default_icon_for_entity
from custom_components.openmixpad.widget_sync import extract_ui_entity_ids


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
