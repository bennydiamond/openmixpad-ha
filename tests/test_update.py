"""The firmware update entity."""

from __future__ import annotations

from datetime import UTC, datetime

import aiohttp
import pytest
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from homeassistant.setup import async_setup_component
from multidict import CIMultiDict, CIMultiDictProxy
from yarl import URL

from custom_components.openmixpad.const import CONF_GITHUB_TOKEN, DOMAIN

from .conftest import DEVICE_ID, settle


async def setup(hass, device, entry, installed: str) -> str:
    device.state["sw_version"] = installed
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await settle(hass)
    entity_id = er.async_get(hass).async_get_entity_id("update", DOMAIN, f"{DEVICE_ID}_firmware")
    assert entity_id
    return entity_id


async def check_now(hass, entity_id: str) -> None:
    await async_setup_component(hass, "homeassistant", {})
    await hass.services.async_call("homeassistant", "update_entity", {"entity_id": entity_id}, blocking=True)


@pytest.mark.parametrize(
    ("installed", "latest", "state"),
    [
        ("2026.12.0", "2026.12.0", "off"),
        ("2026.12.0", "2026.12.1", "on"),
        ("2026.12.1", "2026.12.0", "off"),
        ("2026.9.1", "2026.10.0", "on"),
        # A build stamp: the release below was published on 2026-12-26.
        ("2026.12.25-101500", "2026.12.0", "on"),
        ("2026.12.26-180000", "2026.12.0", "off"),
    ],
)
async def test_state(hass, device, entry, github, installed, latest, state):
    github.version = latest
    github.published = datetime(2026, 12, 26, 12, tzinfo=UTC)
    entity = hass.states.get(await setup(hass, device, entry, installed))
    assert entity.state == state
    assert entity.attributes["installed_version"] == installed
    assert entity.attributes["latest_version"] == latest
    assert entity.attributes["release_url"].endswith(f"/releases/tag/{latest}")


async def test_new_release_is_flagged(hass, device, entry, github):
    github.version = "2026.12.0"
    entity_id = await setup(hass, device, entry, "2026.12.0")
    assert hass.states.get(entity_id).state == "off"

    github.version = "2026.12.1"
    await check_now(hass, entity_id)
    assert hass.states.get(entity_id).state == "on"

    # A failed check keeps the last release seen.
    github.error = aiohttp.ClientError("offline")
    await check_now(hass, entity_id)
    assert hass.states.get(entity_id).attributes["latest_version"] == "2026.12.1"


async def test_token_from_the_options(hass, device, entry, github):
    await setup(hass, device, entry, "2026.12.0")
    assert github.tokens == [""]

    hass.config_entries.async_update_entry(entry, options={**entry.options, CONF_GITHUB_TOKEN: "github_pat_x"})
    await settle(hass)
    assert github.tokens[-1] == "github_pat_x"


async def test_device_page_follows_the_version(hass, device, entry, github):
    entity_id = await setup(hass, device, entry, "2026.12.0")
    device.state["sw_version"] = "2026.12.1"
    await device.drop()
    registry = dr.async_get(hass)
    device_id = er.async_get(hass).async_get(entity_id).device_id
    for _ in range(40):
        await settle(hass)
        if registry.async_get(device_id).sw_version == "2026.12.1":
            break
    assert registry.async_get(device_id).sw_version == "2026.12.1"


async def test_releases_not_readable(hass, device, entry, github, caplog):
    """A private repository without a token, or no network: nothing is flagged and the device loads."""
    url = URL("https://api.github.com/")
    request = aiohttp.RequestInfo(url, "GET", CIMultiDictProxy(CIMultiDict()), url)
    github.error = aiohttp.ClientResponseError(request, (), status=404, message="Not Found")
    entity_id = await setup(hass, device, entry, "2026.12.0")
    await check_now(hass, entity_id)
    assert hass.states.get(entity_id).state == "unknown"
    assert hass.states.get("light.kitchen").state == "on"
    warnings = [r for r in caplog.records if r.levelname == "WARNING" and "latest release" in r.getMessage()]
    assert len(warnings) == 1
