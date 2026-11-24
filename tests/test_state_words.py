"""Home Assistant's own state words, sent with each entity for the device's cards."""

from __future__ import annotations

from homeassistant.core import HomeAssistant, State
from homeassistant.helpers import entity_registry as er

from custom_components.openmixpad.state_words import StateWords, locale_payload, wants_words
from custom_components.openmixpad.widget_sync import serialize_entity_state


async def _words(hass: HomeAssistant, language: str, *entity_ids: str) -> StateWords:
    words = StateWords(hass)
    await words.async_prepare(language, entity_ids)
    return words


def test_every_language_is_asked_for_english_included() -> None:
    assert wants_words("en")
    assert wants_words("en-GB")
    assert wants_words("fr")
    assert wants_words("pt-BR")
    assert not wants_words("")


async def test_a_lock_state_is_in_the_instance_language(hass: HomeAssistant) -> None:
    words = await _words(hass, "fr", "lock.front")
    assert words.labels_for(State("lock.front", "unlocked"), "fr") == {"state": "Déverrouillé"}
    assert words.labels_for(State("lock.front", "jammed"), "fr") == {"state": "Bloqué"}


async def test_a_binary_sensor_is_worded_by_its_device_class(hass: HomeAssistant) -> None:
    words = await _words(hass, "fr", "binary_sensor.door", "binary_sensor.motion", "binary_sensor.plain")
    door = State("binary_sensor.door", "on", {"device_class": "door"})
    motion = State("binary_sensor.motion", "on", {"device_class": "motion"})
    assert words.labels_for(door, "fr") == {"state": "Ouvert"}
    assert words.labels_for(State("binary_sensor.door", "off", {"device_class": "door"}), "fr") == {"state": "Fermé"}
    assert words.labels_for(motion, "fr") == {"state": "Détecté"}
    # No device class: the domain's own words for on and off.
    assert words.labels_for(State("binary_sensor.plain", "on"), "fr")["state"]


async def test_a_climate_has_a_word_for_its_mode_and_its_action(hass: HomeAssistant) -> None:
    words = await _words(hass, "fr", "climate.ecobee")
    st = State("climate.ecobee", "heat_cool", {"hvac_action": "heating"})
    assert words.labels_for(st, "fr") == {"state": "Chauffage/Climatisation", "hvac_action": "Chauffe"}
    # No action: only the mode.
    assert words.labels_for(State("climate.ecobee", "heat"), "fr") == {"state": "Chauffage"}


async def test_a_weather_condition_is_translated(hass: HomeAssistant) -> None:
    words = await _words(hass, "fr", "weather.home")
    assert words.labels_for(State("weather.home", "cloudy"), "fr") == {"state": "Nuageux"}


async def test_a_humidifier_action_is_translated(hass: HomeAssistant) -> None:
    words = await _words(hass, "fr", "humidifier.bedroom")
    labels = words.labels_for(State("humidifier.bedroom", "on", {"action": "humidifying"}), "fr")
    assert labels.get("action")
    assert labels.get("state")


async def test_nothing_is_invented(hass: HomeAssistant) -> None:
    words = await _words(hass, "fr", "lock.front", "sensor.temp", "person.me")
    # unavailable and unknown are never given a word
    assert words.labels_for(State("lock.front", "unavailable"), "fr") == {}
    assert words.labels_for(State("lock.front", "unknown"), "fr") == {}
    # a number is not a word
    assert words.labels_for(State("sensor.temp", "21.5", {"device_class": "temperature"}), "fr") == {}
    # a state the domain has no word for is left out (a zone's own name)
    assert words.labels_for(State("person.me", "Work"), "fr") == {}
    assert words.labels_for(State("lock.front", "no_such_state"), "fr") == {}


async def test_english_is_sent_like_any_language(hass: HomeAssistant) -> None:
    words = await _words(hass, "en", "lock.front", "climate.ecobee")
    assert words.labels_for(State("lock.front", "locked"), "en") == {"state": "Locked"}
    st = State("climate.ecobee", "heat_cool", {"hvac_action": "heating"})
    assert words.labels_for(st, "en") == {"state": "Heat/Cool", "hvac_action": "Heating"}
    payload = serialize_entity_state(State("lock.front", "locked"), hass, None, None, None, words, "en")
    assert payload["labels"] == {"state": "Locked"}


async def test_an_unknown_language_falls_back_to_homeassistants_english(hass: HomeAssistant) -> None:
    words = await _words(hass, "xx", "lock.front")
    assert words.labels_for(State("lock.front", "locked"), "xx") == {"state": "Locked"}


async def test_the_payload_carries_labels_only_when_there_are_words(hass: HomeAssistant) -> None:
    words = await _words(hass, "fr", "lock.front", "sensor.temp")
    with_words = serialize_entity_state(State("lock.front", "locked"), hass, None, None, None, words, "fr")
    assert with_words["labels"] == {"state": "Verrouillé"}
    numeric = serialize_entity_state(
        State("sensor.temp", "21.5", {"device_class": "temperature", "unit_of_measurement": "°C"}),
        hass,
        None,
        None,
        None,
        words,
        "fr",
    )
    assert "labels" not in numeric
    # The raw state is untouched: the cards still work from it.
    assert with_words["state"] == "locked"


async def test_an_entity_translation_is_used_before_the_domains_words(hass: HomeAssistant) -> None:
    registry = er.async_get(hass)
    entry = registry.async_get_or_create("sensor", "demo", "uid1", suggested_object_id="mode", translation_key="x")
    words = StateWords(hass)
    await words.async_prepare("fr", [entry.entity_id])
    # Nothing is defined for this key, so it falls through to the domain; an enum sensor has no domain words either.
    assert words.labels_for(State(entry.entity_id, "charging", {"device_class": "enum"}), "fr") == {}


async def test_the_locale_is_the_instances(hass: HomeAssistant) -> None:
    await hass.config.async_update(language="fr", country="CA", time_zone="America/Toronto")
    payload = locale_payload(hass)
    assert payload["language"] == "fr"
    assert payload["country"] == "CA"
    assert payload["time_zone"] == "America/Toronto"
    assert payload["temperature_unit"]
