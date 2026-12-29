"""Finding a device again after its address, password or association changed, and the repairs that ask for it."""

from collections.abc import AsyncGenerator
from datetime import timedelta

import pytest
from homeassistant.config_entries import (
    SOURCE_REAUTH,
    SOURCE_RECONFIGURE,
    SOURCE_USER,
    ConfigEntryDisabler,
    ConfigEntryState,
)
from homeassistant.const import CONF_HOST, CONF_PASSWORD, CONF_PORT
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.helpers import issue_registry as ir
from homeassistant.util import dt as dt_util
from pytest_homeassistant_custom_component.common import async_fire_time_changed

from custom_components.openmixpad import config_flow
from custom_components.openmixpad.const import (
    CONF_CERT_SHA256,
    CONF_CONFIRM_PASSWORD,
    CONF_CONTROLLABLE_ENTITIES,
    CONF_EXPOSED_ENTITIES,
    CONF_HA_TOKEN,
    DOMAIN,
    OFFLINE_ISSUE_DELAY,
)

from .conftest import FakeDevice, settle


@pytest.fixture
async def moved(device: FakeDevice) -> AsyncGenerator[FakeDevice]:
    """The same device at another address."""
    dev = await FakeDevice().start()
    yield dev
    await dev.stop()


async def _setup(hass: HomeAssistant, entry, **data) -> None:
    entry.add_to_hass(hass)
    hass.config_entries.async_update_entry(entry, data={**entry.data, **data})
    await hass.config_entries.async_setup(entry.entry_id)
    await settle(hass)


async def _move(hass: HomeAssistant, entry, old: FakeDevice, new: FakeDevice) -> None:
    """The device leaves its address for another one, with its password and association."""
    new.password, new.association, new.ha_token = old.password, old.association, old.ha_token
    await old.server.close()
    await hass.config_entries.async_reload(entry.entry_id)
    assert entry.state is ConfigEntryState.SETUP_RETRY


async def _reconfigure(hass: HomeAssistant, entry):
    return await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_RECONFIGURE, "entry_id": entry.entry_id}
    )


def _address(device: FakeDevice, **more) -> dict:
    return {CONF_HOST: "127.0.0.1", CONF_PORT: device.server.port, **more}


def _offline_issue(hass: HomeAssistant, entry):
    return ir.async_get(hass).async_get_issue(DOMAIN, f"device_offline_{entry.entry_id}")


def _reauth_flows(hass: HomeAssistant) -> list:
    return [f for f in hass.config_entries.flow.async_progress() if f["context"]["source"] == SOURCE_REAUTH]


async def _pass_time(hass: HomeAssistant, seconds: float) -> None:
    async_fire_time_changed(hass, dt_util.utcnow() + timedelta(seconds=seconds))
    await settle(hass)


async def test_new_address_keeps_the_token_and_goes_on_to_the_entities(
    hass: HomeAssistant, device: FakeDevice, moved: FakeDevice, entry
) -> None:
    hass.states.async_set("sensor.living_temp", "22.5")
    device.password = "secret"
    await _setup(hass, entry, **{CONF_PASSWORD: "secret"})
    token = entry.data[CONF_HA_TOKEN]
    assert token
    await _move(hass, entry, device, moved)

    result = await _reconfigure(hass, entry)
    assert result["step_id"] == "reconnect"
    result = await hass.config_entries.flow.async_configure(result["flow_id"], _address(moved))
    assert result["step_id"] == "reconfigure"
    await settle(hass)
    # Already connected, even if the user closes the dialog here.
    assert entry.state is ConfigEntryState.LOADED
    assert entry.data[CONF_PORT] == moved.server.port
    assert entry.data[CONF_HA_TOKEN] == token
    assert entry.data[CONF_PASSWORD] == "secret"

    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_EXPOSED_ENTITIES: ["sensor.living_temp"]}
    )
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {CONF_CONTROLLABLE_ENTITIES: []})
    assert result["reason"] == "reconfigure_successful"
    await settle(hass)
    assert [e["entity_id"] for e in moved.ha_entities_pushes[-1]] == ["sensor.living_temp"]


async def test_changing_the_entities_does_not_reconnect(
    hass: HomeAssistant, device: FakeDevice, entry, caplog: pytest.LogCaptureFixture
) -> None:
    await _setup(hass, entry)
    connections = len(device.hellos)
    result = await _reconfigure(hass, entry)
    assert result["step_id"] == "reconfigure"
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {})
    await hass.config_entries.flow.async_configure(result["flow_id"], {})
    await settle(hass)
    assert len(device.hellos) == connections
    assert "has an update listener" not in caplog.text


async def test_a_reset_device_is_offered_a_password_and_gets_a_new_token(
    hass: HomeAssistant, device: FakeDevice, moved: FakeDevice, entry
) -> None:
    device.password = "old"
    await _setup(hass, entry, **{CONF_PASSWORD: "old"})
    old_token = entry.data[CONF_HA_TOKEN]
    await device.server.close()  # `moved` knows neither the password nor the association
    await hass.config_entries.async_reload(entry.entry_id)

    result = await _reconfigure(hass, entry)
    result = await hass.config_entries.flow.async_configure(result["flow_id"], _address(moved))
    assert result["step_id"] == "set_password"
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_PASSWORD: "new", CONF_CONFIRM_PASSWORD: "new"}
    )
    assert result["step_id"] == "reconfigure"
    await settle(hass)
    assert entry.state is ConfigEntryState.LOADED
    assert moved.password == entry.data[CONF_PASSWORD] == "new"
    assert entry.data[CONF_HA_TOKEN] == moved.ha_token != old_token


async def test_a_device_left_open_forgets_the_saved_password(
    hass: HomeAssistant, device: FakeDevice, moved: FakeDevice, entry
) -> None:
    device.password = "old"
    await _setup(hass, entry, **{CONF_PASSWORD: "old"})
    await device.server.close()
    await hass.config_entries.async_reload(entry.entry_id)
    result = await _reconfigure(hass, entry)
    result = await hass.config_entries.flow.async_configure(result["flow_id"], _address(moved))
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {})
    assert result["step_id"] == "reconfigure"
    assert CONF_PASSWORD not in entry.data


async def test_errors_of_the_reconnect_step(hass: HomeAssistant, device: FakeDevice, moved: FakeDevice, entry) -> None:
    device.password = "secret"
    await _setup(hass, entry, **{CONF_PASSWORD: "secret"})
    old_port = entry.data[CONF_PORT]
    await _move(hass, entry, device, moved)
    result = await _reconfigure(hass, entry)
    flow_id = result["flow_id"]

    async def submit(address: dict):
        return await hass.config_entries.flow.async_configure(flow_id, address)

    assert (await submit({CONF_HOST: "127.0.0.1", CONF_PORT: 1}))["errors"] == {"base": "cannot_connect"}
    assert (await submit(_address(moved, password="typo")))["errors"] == {"base": "invalid_auth"}
    moved.state["device_id"] = "mixpad_d1_other"
    assert (await submit(_address(moved)))["errors"] == {"base": "wrong_device"}
    assert entry.data[CONF_PORT] == old_port  # nothing was saved
    moved.association = {"instance_id": "other", "instance_name": "Chalet"}
    moved.state["device_id"] = entry.unique_id
    result = await submit(_address(moved))
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "associated_elsewhere"


async def test_nothing_is_sent_before_a_new_certificate_is_accepted(
    hass: HomeAssistant, device: FakeDevice, moved: FakeDevice, entry, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def new_certificate(host: str, port: int) -> str:
        return "cd" * 32

    contacted: list[str] = []

    async def spy(*args, cert_sha256: str) -> bool:
        contacted.append(cert_sha256)
        raise config_flow.MixpadError

    monkeypatch.setattr(config_flow, "async_fetch_cert_sha256", new_certificate)
    monkeypatch.setattr(config_flow, "async_get_password_set", spy)
    await _setup(hass, entry, **{CONF_CERT_SHA256: "ab" * 32, CONF_PASSWORD: "secret"})
    result = await _reconfigure(hass, entry)
    result = await hass.config_entries.flow.async_configure(result["flow_id"], _address(moved))
    assert result["step_id"] == "certificate_changed"
    assert contacted == []
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {})
    assert contacted == ["cd" * 32]
    assert result["step_id"] == "reconnect"
    assert result["errors"] == {"base": "cannot_connect"}


async def test_adding_the_device_again_updates_its_address(
    hass: HomeAssistant, device: FakeDevice, moved: FakeDevice, entry
) -> None:
    await _setup(hass, entry)
    await _move(hass, entry, device, moved)
    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": SOURCE_USER})
    result = await hass.config_entries.flow.async_configure(result["flow_id"], _address(moved))
    assert result["reason"] == "already_configured"
    await settle(hass)
    assert entry.state is ConfigEntryState.LOADED


async def test_a_changed_password_does_not_stop_requests(hass: HomeAssistant, device: FakeDevice, entry) -> None:
    device.password = "secret"
    await _setup(hass, entry, **{CONF_PASSWORD: "secret"})
    device.password = "changed on the device"
    assert await entry.runtime_data.async_request("GET", "/api/update/status") == {"phase": "idle"}
    assert await entry.runtime_data.async_upload_package(b"package") == {"available": True}


async def test_the_password_replaces_a_refused_token(hass: HomeAssistant, device: FakeDevice, entry) -> None:
    device.password = "secret"
    await _setup(hass, entry, **{CONF_PASSWORD: "secret"})
    old_token = entry.data[CONF_HA_TOKEN]
    device.association = device.ha_token = None  # removed on the device while Home Assistant was away
    await hass.config_entries.async_reload(entry.entry_id)
    await settle(hass)
    assert entry.state is ConfigEntryState.LOADED
    assert entry.data[CONF_HA_TOKEN] == device.ha_token != old_token
    assert not _reauth_flows(hass)


async def test_refused_credentials_ask_for_the_password(hass: HomeAssistant, device: FakeDevice, entry) -> None:
    device.password = "secret"
    await _setup(hass, entry, **{CONF_PASSWORD: "wrong"})
    assert entry.state is ConfigEntryState.SETUP_ERROR
    assert device.logins == ["wrong"]
    [flow] = _reauth_flows(hass)
    assert flow["step_id"] == "reconnect"
    issue = f"config_entry_reauth_{DOMAIN}_{entry.entry_id}"
    assert ir.async_get(hass).async_get_issue("homeassistant", issue)

    result = await hass.config_entries.flow.async_configure(flow["flow_id"], _address(device, password="secret"))
    assert result["reason"] == "reauth_successful"
    await settle(hass)
    assert entry.state is ConfigEntryState.LOADED
    assert not ir.async_get(hass).async_get_issue("homeassistant", issue)


async def test_refused_while_running_tries_the_password_once_and_recovers(
    hass: HomeAssistant, device: FakeDevice, entry
) -> None:
    device.password = "secret"
    await _setup(hass, entry, **{CONF_PASSWORD: "secret"})
    token, device.ha_token, device.password = device.ha_token, "another", "changed"
    device.logins.clear()
    await device.drop()
    for _ in range(10):  # several reconnections
        await settle(hass)
    assert device.logins == ["secret"]
    assert len(_reauth_flows(hass)) == 1
    await _pass_time(hass, OFFLINE_ISSUE_DELAY + 1)
    assert not _offline_issue(hass, entry)  # one repair, not two

    device.ha_token = token
    for _ in range(6):
        await settle(hass)
    assert entry.runtime_data.connected
    assert not _reauth_flows(hass)


async def test_offline_issue_after_the_delay_and_gone_on_reconnect(
    hass: HomeAssistant, device: FakeDevice, entry
) -> None:
    await _setup(hass, entry)
    device_port = device.server.port
    entry.runtime_data.port = 1
    await device.drop()
    await settle(hass)
    assert not entry.runtime_data.connected
    await _pass_time(hass, OFFLINE_ISSUE_DELAY - 5)
    assert not _offline_issue(hass, entry)
    await _pass_time(hass, OFFLINE_ISSUE_DELAY + 1)
    issue = _offline_issue(hass, entry)
    assert issue.translation_placeholders == {"name": entry.title, "host": "127.0.0.1"}
    entry.runtime_data.port = device_port
    for _ in range(6):
        await settle(hass)
    assert entry.runtime_data.connected
    assert not _offline_issue(hass, entry)


async def test_offline_issue_of_a_device_down_at_startup(hass: HomeAssistant, device: FakeDevice, entry) -> None:
    await device.server.close()
    await _setup(hass, entry)
    assert entry.state is ConfigEntryState.SETUP_RETRY
    await _pass_time(hass, OFFLINE_ISSUE_DELAY + 1)
    assert _offline_issue(hass, entry)
    await hass.config_entries.async_set_disabled_by(entry.entry_id, ConfigEntryDisabler.USER)
    await settle(hass)
    assert not _offline_issue(hass, entry)


async def test_unloading_is_not_being_offline(hass: HomeAssistant, device: FakeDevice, entry) -> None:
    await _setup(hass, entry)
    await hass.config_entries.async_unload(entry.entry_id)
    await _pass_time(hass, OFFLINE_ISSUE_DELAY + 1)
    assert not _offline_issue(hass, entry)
