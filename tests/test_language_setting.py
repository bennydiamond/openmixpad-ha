"""The LCD's language is a device setting; Home Assistant gives its words in it, whatever the instance's own."""

from __future__ import annotations

from typing import Any
from unittest.mock import AsyncMock

from homeassistant.core import HomeAssistant

from custom_components.openmixpad.widget_sync import WidgetEntitySync


class FakeClient:
    """Just what WidgetEntitySync asks of the device's client."""

    def __init__(self) -> None:
        self.connected = True
        self.cfg: dict[tuple[str, str], str] = {}
        self.state: dict[str, Any] = {"config": {}}
        self.entities: list[list[dict[str, Any]]] = []
        self.locales: list[dict[str, Any]] = []

    def config(self, namespace: str, key: str) -> str | None:
        return self.cfg.get((namespace, key))

    def add_listener(self, _callback: Any) -> Any:
        return lambda: None

    async def async_push_entities(self, entities: list[dict[str, Any]]) -> None:
        self.entities.append(entities)

    async def async_push_locale(self, locale: dict[str, Any]) -> None:
        self.locales.append(locale)


def _sync(hass: HomeAssistant, client: FakeClient) -> WidgetEntitySync:
    return WidgetEntitySync(hass, client, ["lock.front"])  # type: ignore[arg-type]


async def test_the_words_are_asked_in_the_lcds_language_else_the_instances(hass: HomeAssistant) -> None:
    client = FakeClient()
    sync = _sync(hass, client)
    assert hass.config.language == "en"
    assert sync._language() == "en"  # nothing set
    client.cfg[("locale", "language_lcd")] = "auto"
    assert sync._language() == "en"  # auto follows the instance
    client.cfg[("locale", "language_lcd")] = "fr"
    assert sync._language() == "fr"  # the device asks for French although the instance is English
    await hass.config.async_update(language="de")
    client.cfg[("locale", "language_lcd")] = " "
    assert sync._language() == "de"


async def test_an_english_instance_feeds_a_french_lcd(hass: HomeAssistant) -> None:
    hass.states.async_set("lock.front", "unlocked")
    client = FakeClient()
    sync = _sync(hass, client)
    assert hass.config.language == "en"

    await sync.async_push_catalog()
    assert client.entities[-1][0]["labels"] == {"state": "Unlocked"}
    # the instance's own language was reported as it is (the device follows it only under auto)
    assert client.locales[-1]["language"] == "en"

    client.cfg[("locale", "language_lcd")] = "fr"
    await sync._async_language_changed()
    assert client.entities[-1][0]["labels"] == {"state": "Déverrouillé"}
    assert client.entities[-1][0]["state"] == "unlocked"  # the raw state is untouched
    assert hass.config.language == "en", "Home Assistant's own language is not changed"

    client.cfg[("locale", "language_lcd")] = "auto"
    await sync._async_language_changed()
    assert client.entities[-1][0]["labels"] == {"state": "Unlocked"}


async def test_changing_the_setting_on_the_device_sends_the_words_again(hass: HomeAssistant) -> None:
    hass.states.async_set("lock.front", "locked")
    client = FakeClient()
    sync = _sync(hass, client)
    await sync.async_push_catalog()  # the first push: language en
    sync._was_connected = True
    changed = AsyncMock()
    sync._async_language_changed = changed  # type: ignore[method-assign]

    sync._on_client_update()  # nothing changed
    await hass.async_block_till_done()
    changed.assert_not_awaited()

    client.cfg[("locale", "language_lcd")] = "fr"
    sync._on_client_update()
    sync._on_client_update()  # a second update before the first is handled does not ask twice
    await hass.async_block_till_done()
    assert changed.await_count == 1

    # a setting that names the language already in use changes nothing
    client.cfg[("locale", "language_lcd")] = "en"
    sync._language_pushed = "en"
    sync._on_client_update()
    await hass.async_block_till_done()
    assert changed.await_count == 1


async def test_the_instance_changing_language_does_not_move_a_manual_lcd(hass: HomeAssistant) -> None:
    hass.states.async_set("lock.front", "locked")
    client = FakeClient()
    client.cfg[("locale", "language_lcd")] = "fr"
    sync = _sync(hass, client)
    await sync.async_push_catalog()
    assert client.entities[-1][0]["labels"] == {"state": "Verrouillé"}
    # the instance moves to German: the LCD stays French (only the locale message is sent again)
    await hass.config.async_update(language="de")
    assert sync._language() == "fr"
    n = len(client.entities)
    sync._language_pushed = "fr"
    await sync.async_push_locale()
    assert client.locales[-1]["language"] == "de"
    assert len(client.entities) == n
