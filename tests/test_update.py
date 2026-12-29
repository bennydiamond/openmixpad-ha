"""The firmware update entity."""

from __future__ import annotations

import asyncio
import hashlib
from datetime import UTC, datetime

import aiohttp
import pytest
from aiohttp import web
from aiohttp.test_utils import TestServer
from homeassistant.components.update import UpdateEntityFeature
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from homeassistant.setup import async_setup_component
from multidict import CIMultiDict, CIMultiDictProxy
from yarl import URL

from custom_components.openmixpad import update
from custom_components.openmixpad.const import CONF_EXPOSED_ENTITIES, DOMAIN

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


async def test_a_github_token_saved_by_an_older_version_is_deleted(hass, device, entry):
    entry.add_to_hass(hass)
    options = {CONF_EXPOSED_ENTITIES: ["sensor.living_temp"]}
    hass.config_entries.async_update_entry(entry, options={**options, "github_token": "github_pat_x"})
    assert await hass.config_entries.async_setup(entry.entry_id)
    await settle(hass)
    assert entry.options == options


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
    """GitHub refuses, or no network: nothing is flagged and the device loads."""
    url = URL("https://api.github.com/")
    request = aiohttp.RequestInfo(url, "GET", CIMultiDictProxy(CIMultiDict()), url)
    github.error = aiohttp.ClientResponseError(request, (), status=404, message="Not Found")
    entity_id = await setup(hass, device, entry, "2026.12.0")
    await check_now(hass, entity_id)
    assert hass.states.get(entity_id).state == "unknown"
    assert hass.states.get("light.kitchen").state == "on"
    warnings = [r for r in caplog.records if r.levelname == "WARNING" and "latest release" in r.getMessage()]
    assert len(warnings) == 1


_download = update.async_download_package


@pytest.mark.parametrize("sha256", [hashlib.sha256(b"firmware").hexdigest(), "0" * 64])
async def test_download_checks_the_sha256(sha256):
    async def manifest(request):
        return web.json_response({"package_url": "package.tar.gz", "package_sha256": sha256})

    async def package(request):
        return web.Response(body=b"firmware")

    app = web.Application()
    app.router.add_get("/release/full.json", manifest)
    app.router.add_get("/release/package.tar.gz", package)
    async with TestServer(app, host="127.0.0.1") as server, aiohttp.ClientSession() as session:
        url = str(server.make_url("/release/full.json"))
        if sha256.startswith("0" * 64):
            with pytest.raises(ValueError, match="SHA-256"):
                await _download(session, url)
        else:
            assert await _download(session, url) == b"firmware"


async def test_nothing_is_uploaded_when_the_download_fails(hass, device, entry, github):
    github.version = "2026.12.1"
    entity_id = await setup(hass, device, entry, "2026.12.0")
    github.download_error = ValueError("the downloaded package does not match its SHA-256")
    with pytest.raises(HomeAssistantError, match="SHA-256"):
        await install(hass, entity_id)
    assert device.update_calls == []


async def install(hass, entity_id: str) -> None:
    await hass.services.async_call("update", "install", {"entity_id": entity_id}, blocking=True)


async def test_install(hass, device, entry, github):
    github.version = "2026.12.1"
    entity_id = await setup(hass, device, entry, "2026.12.0")
    device.update_statuses = [
        {"phase": "downloading", "progress": 0},
        {"phase": "installing", "progress": 40},
        # The new version is recorded before the device has checked that it starts: not done yet.
        {"phase": "restarting", "progress": 100, "sw_version": "2026.12.1"},
        {"phase": "idle"},
    ]
    seen = []
    hass.bus.async_listen(
        "state_changed",
        lambda event: seen.append(event.data["new_state"]) if event.data["entity_id"] == entity_id else None,
    )

    await install(hass, entity_id)
    await settle(hass)

    assert device.update_calls == [
        ("/api/update/upload", f"package of {github.manifest_url('2026.12.1')}"),
        ("/api/update/install", {"source": "upload"}),
    ]
    assert len(device.update_statuses) == 1  # followed to the end
    assert 40 in [state.attributes.get("update_percentage") for state in seen]
    state = hass.states.get(entity_id)
    assert state.state == "off"
    assert state.attributes["installed_version"] == "2026.12.1"
    assert state.attributes["in_progress"] is False


@pytest.mark.parametrize(
    ("refusal", "statuses", "message"),
    [
        ("not enough space", [{"phase": "idle"}], "not enough space"),
        ("", [{"phase": "failed", "error": "Downloaded archive SHA-256 mismatch"}], "SHA-256 mismatch"),
        ("", [{"phase": "downloading"}], "not finished"),
    ],
)
async def test_install_fails(hass, device, entry, github, monkeypatch, refusal, statuses, message):
    monkeypatch.setattr(update, "INSTALL_TIMEOUT", 0.3)
    github.version = "2026.12.1"
    entity_id = await setup(hass, device, entry, "2026.12.0")
    device.update_refusal = refusal
    device.update_statuses = statuses

    with pytest.raises(HomeAssistantError, match=message):
        await install(hass, entity_id)

    state = hass.states.get(entity_id)
    assert state.state == "on"
    assert state.attributes["in_progress"] is False


async def test_release_without_a_package_cannot_be_installed(hass, device, entry, github):
    github.version = "2026.12.1"
    github.installable = False
    entity_id = await setup(hass, device, entry, "2026.12.0")
    features = hass.states.get(entity_id).attributes["supported_features"]
    assert not features & UpdateEntityFeature.INSTALL


async def test_release_notes_warn_about_power(hass, device, entry, github, hass_ws_client):
    github.version = "2026.12.1"
    entity_id = await setup(hass, device, entry, "2026.12.0")
    client = await hass_ws_client(hass)
    await client.send_json({"id": 1, "type": "update/release_notes", "entity_id": entity_id})
    notes = (await client.receive_json())["result"]
    assert "remove power" in notes
    assert notes.endswith("What changed")


async def test_beta_releases_follow_the_device_setting(hass, device, entry, github):
    github.version = "2026.12.2"
    github.beta_version = "2026.12.3-beta.1"
    entity_id = await setup(hass, device, entry, "2026.12.2")
    assert hass.states.get(entity_id).state == "off"

    for setting, latest, state in (("true", "2026.12.3-beta.1", "on"), ("false", "2026.12.2", "off")):
        device.state.setdefault("config", {})["system"] = {"update_beta": setting}
        await device.drop()
        for _ in range(100):
            if hass.states.get(entity_id).attributes.get("latest_version") == latest:
                break
            await asyncio.sleep(0.05)
        assert hass.states.get(entity_id).attributes["latest_version"] == latest
        assert hass.states.get(entity_id).state == state


async def test_a_beta_is_older_than_its_release(hass, device, entry, github):
    github.version = "2026.12.3"
    entity = hass.states.get(await setup(hass, device, entry, "2026.12.3-rc.1"))
    assert entity.state == "on"
