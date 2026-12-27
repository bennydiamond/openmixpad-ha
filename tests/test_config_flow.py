import pytest
from homeassistant.config_entries import SOURCE_RECONFIGURE, SOURCE_USER
from homeassistant.const import CONF_HOST, CONF_PASSWORD, CONF_PORT
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType, InvalidData

from custom_components.openmixpad import api, config_flow
from custom_components.openmixpad.const import CONF_CONTROLLABLE_ENTITIES, CONF_EXPOSED_ENTITIES, DOMAIN

from .conftest import DEVICE_ID, FakeDevice, settle


async def _start(hass: HomeAssistant, **data):
    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": SOURCE_USER})
    assert result["type"] is FlowResultType.FORM
    return await hass.config_entries.flow.async_configure(result["flow_id"], data)


async def test_creates_entry(hass: HomeAssistant, device: FakeDevice) -> None:
    result = await _start(hass, **{CONF_HOST: "127.0.0.1", CONF_PORT: device.server.port})
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["title"] == "Kitchen"  # the device name from System & Time
    assert result["context"]["unique_id"] == DEVICE_ID


async def test_cannot_connect(hass: HomeAssistant) -> None:
    result = await _start(hass, **{CONF_HOST: "127.0.0.1", CONF_PORT: 1})
    assert result["type"] is FlowResultType.FORM
    assert result["errors"] == {"base": "cannot_connect"}


async def test_a_device_without_tls_never_gets_the_password(
    hass: HomeAssistant, device: FakeDevice, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Someone in the way who breaks TLS must not make the flow fall back to HTTP."""
    requests: list[str] = []

    async def spy(*args, **kwargs):
        requests.append("info")

    monkeypatch.setattr(config_flow, "async_fetch_cert_sha256", api.async_fetch_cert_sha256)
    monkeypatch.setattr(config_flow, "async_get_info", spy)
    result = await _start(hass, **{CONF_HOST: "127.0.0.1", CONF_PORT: device.server.port, CONF_PASSWORD: "secret"})
    assert result["type"] is FlowResultType.FORM
    assert result["errors"] == {"base": "insecure_connection"}
    assert requests == []


async def test_invalid_auth_then_success(hass: HomeAssistant, device: FakeDevice) -> None:
    device.password = "secret"
    base = {CONF_HOST: "127.0.0.1", CONF_PORT: device.server.port}
    result = await _start(hass, **base)
    assert result["errors"] == {"base": "invalid_auth"}
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {**base, CONF_PASSWORD: "secret"})
    assert result["type"] is FlowResultType.CREATE_ENTRY


async def test_same_device_twice_aborts(hass: HomeAssistant, device: FakeDevice, entry) -> None:
    entry.add_to_hass(hass)
    result = await _start(hass, **{CONF_HOST: "127.0.0.1", CONF_PORT: device.server.port})
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "already_configured"


async def test_reconfigure_updates_exposed_entities(hass: HomeAssistant, device: FakeDevice, entry) -> None:
    entry.add_to_hass(hass)
    hass.states.async_set("sensor.living_temp", "22.5")
    hass.states.async_set("sensor.secret_alarm", "armed")
    assert await hass.config_entries.async_setup(entry.entry_id)
    await settle(hass)

    # Nothing exposed by default.
    assert device.ha_entities_pushes and device.ha_entities_pushes[-1] == []

    # Reconfigure via two-step reconfigure flow: Step 1 read-only, Step 2 controllable (non-actionable filtered out).
    hass.states.async_set("media_player.tv", "playing")
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_RECONFIGURE, "entry_id": entry.entry_id}
    )
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "reconfigure"
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_EXPOSED_ENTITIES: ["sensor.living_temp"]}
    )
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "reconfigure_controllable"
    with pytest.raises(InvalidData):
        await hass.config_entries.flow.async_configure(
            result["flow_id"], {CONF_CONTROLLABLE_ENTITIES: ["sensor.living_temp"]}
        )
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_CONTROLLABLE_ENTITIES: ["media_player.tv"]}
    )
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "reconfigure_successful"
    await settle(hass)

    assert entry.options[CONF_EXPOSED_ENTITIES] == ["sensor.living_temp"]
    assert entry.options[CONF_CONTROLLABLE_ENTITIES] == ["media_player.tv"]
    assert [e["entity_id"] for e in device.ha_entities_pushes[-1]] == ["media_player.tv", "sensor.living_temp"]

    # The options flow updates both allowlists live as well, then asks for the GitHub token.
    opt_result = await hass.config_entries.options.async_init(entry.entry_id)
    assert opt_result["type"] is FlowResultType.FORM
    assert opt_result["step_id"] == "init"
    opt_result = await hass.config_entries.options.async_configure(opt_result["flow_id"], {CONF_EXPOSED_ENTITIES: []})
    assert opt_result["type"] is FlowResultType.FORM
    assert opt_result["step_id"] == "controllable"
    opt_result = await hass.config_entries.options.async_configure(
        opt_result["flow_id"], {CONF_CONTROLLABLE_ENTITIES: []}
    )
    assert opt_result["step_id"] == "updates"
    opt_result = await hass.config_entries.options.async_configure(opt_result["flow_id"], {})
    assert opt_result["type"] is FlowResultType.CREATE_ENTRY
    await settle(hass)

    assert device.ha_entities_pushes[-1] == []
