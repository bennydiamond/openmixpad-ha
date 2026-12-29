import pytest
from homeassistant.config_entries import SOURCE_RECONFIGURE, SOURCE_USER
from homeassistant.const import CONF_HOST, CONF_PASSWORD, CONF_PORT
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType, InvalidData

from custom_components.openmixpad import api, config_flow
from custom_components.openmixpad.const import (
    CONF_CONFIRM_PASSWORD,
    CONF_CONTROLLABLE_ENTITIES,
    CONF_EXPOSED_ENTITIES,
    DOMAIN,
)

from .conftest import DEVICE_ID, FakeDevice, settle


async def _start(hass: HomeAssistant, **data):
    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": SOURCE_USER})
    assert result["type"] is FlowResultType.FORM
    return await hass.config_entries.flow.async_configure(result["flow_id"], data)


async def _skip_entities(hass: HomeAssistant, result):
    """Go through the two entity steps without choosing anything."""
    assert result["step_id"] == "exposed"
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {})
    assert result["step_id"] == "controllable"
    return await hass.config_entries.flow.async_configure(result["flow_id"], {})


async def test_creates_entry(hass: HomeAssistant, device: FakeDevice) -> None:
    result = await _start(hass, **{CONF_HOST: "127.0.0.1", CONF_PORT: device.server.port})
    assert result["step_id"] == "set_password"
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {})  # the user wants no password
    result = await _skip_entities(hass, result)
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert CONF_PASSWORD not in result["data"]
    assert device.password is None
    assert result["options"] == {CONF_EXPOSED_ENTITIES: [], CONF_CONTROLLABLE_ENTITIES: []}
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
    result = await _skip_entities(hass, result)
    assert result["type"] is FlowResultType.CREATE_ENTRY


@pytest.mark.parametrize("password", ["new secret", "mot:de passe é"])
async def test_sets_a_password_on_an_open_device(hass: HomeAssistant, device: FakeDevice, password: str) -> None:
    result = await _start(hass, **{CONF_HOST: "127.0.0.1", CONF_PORT: device.server.port})
    assert result["step_id"] == "set_password"
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_PASSWORD: password, CONF_CONFIRM_PASSWORD: "typo"}
    )
    assert result["errors"] == {"base": "password_mismatch"}
    assert device.password is None
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_PASSWORD: password, CONF_CONFIRM_PASSWORD: password}
    )
    result = await _skip_entities(hass, result)
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["data"][CONF_PASSWORD] == device.password == password
    assert CONF_CONFIRM_PASSWORD not in result["data"]
    await settle(hass)
    assert device.sockets  # connected with the new password


async def test_retry_after_a_lost_password_answer(hass: HomeAssistant, device: FakeDevice) -> None:
    device.lose_password_answer = True
    both = {CONF_PASSWORD: "new secret", CONF_CONFIRM_PASSWORD: "new secret"}
    result = await _start(hass, **{CONF_HOST: "127.0.0.1", CONF_PORT: device.server.port})
    result = await hass.config_entries.flow.async_configure(result["flow_id"], both)
    assert result["errors"] == {"base": "cannot_connect"}
    result = await hass.config_entries.flow.async_configure(result["flow_id"], both)
    result = await _skip_entities(hass, result)
    assert result["type"] is FlowResultType.CREATE_ENTRY


async def test_does_not_replace_a_password_set_meanwhile(hass: HomeAssistant, device: FakeDevice) -> None:
    result = await _start(hass, **{CONF_HOST: "127.0.0.1", CONF_PORT: device.server.port})
    device.password = "someone else's"
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_PASSWORD: "mine", CONF_CONFIRM_PASSWORD: "mine"}
    )
    assert result["errors"] == {"base": "password_already_set"}
    assert device.password == "someone else's"


async def test_no_password_step_when_the_device_has_one(hass: HomeAssistant, device: FakeDevice) -> None:
    """In Wi-Fi setup or password recovery the device answers without its password, but it has one."""
    device.password = "secret"
    device.setup_mode = True
    result = await _start(hass, **{CONF_HOST: "127.0.0.1", CONF_PORT: device.server.port})
    result = await _skip_entities(hass, result)
    assert result["type"] is FlowResultType.CREATE_ENTRY


async def test_entities_chosen_while_adding_the_device(hass: HomeAssistant, device: FakeDevice) -> None:
    hass.states.async_set("sensor.living_temp", "22.5")
    hass.states.async_set("media_player.tv", "playing")
    result = await _start(hass, **{CONF_HOST: "127.0.0.1", CONF_PORT: device.server.port})
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {})
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_EXPOSED_ENTITIES: ["sensor.living_temp"]}
    )
    with pytest.raises(InvalidData):
        await hass.config_entries.flow.async_configure(
            result["flow_id"], {CONF_CONTROLLABLE_ENTITIES: ["sensor.living_temp"]}
        )
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_CONTROLLABLE_ENTITIES: ["media_player.tv"]}
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["options"] == {
        CONF_EXPOSED_ENTITIES: ["sensor.living_temp"],
        CONF_CONTROLLABLE_ENTITIES: ["media_player.tv"],
    }
    await settle(hass)
    assert [e["entity_id"] for e in device.ha_entities_pushes[-1]] == ["media_player.tv", "sensor.living_temp"]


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
