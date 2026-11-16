from homeassistant.config_entries import SOURCE_USER
from homeassistant.const import CONF_HOST, CONF_PASSWORD, CONF_PORT, CONF_USERNAME
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType

from custom_components.mixpad_d1.const import DOMAIN

from .conftest import DEVICE_ID, FakeDevice


async def _start(hass: HomeAssistant, **data):
    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": SOURCE_USER})
    assert result["type"] is FlowResultType.FORM
    return await hass.config_entries.flow.async_configure(result["flow_id"], data)


async def test_creates_entry(hass: HomeAssistant, device: FakeDevice) -> None:
    result = await _start(hass, **{CONF_HOST: "127.0.0.1", CONF_PORT: device.server.port})
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["title"] == "Kitchen"  # what the light is called on the device
    assert result["context"]["unique_id"] == DEVICE_ID


async def test_cannot_connect(hass: HomeAssistant) -> None:
    result = await _start(hass, **{CONF_HOST: "127.0.0.1", CONF_PORT: 1})
    assert result["type"] is FlowResultType.FORM
    assert result["errors"] == {"base": "cannot_connect"}


async def test_invalid_auth_then_success(hass: HomeAssistant, device: FakeDevice) -> None:
    device.password = "secret"
    base = {CONF_HOST: "127.0.0.1", CONF_PORT: device.server.port}
    result = await _start(hass, **base)
    assert result["errors"] == {"base": "invalid_auth"}
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {**base, CONF_USERNAME: "admin", CONF_PASSWORD: "secret"}
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY


async def test_same_device_twice_aborts(hass: HomeAssistant, device: FakeDevice, entry) -> None:
    entry.add_to_hass(hass)
    result = await _start(hass, **{CONF_HOST: "127.0.0.1", CONF_PORT: device.server.port})
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "already_configured"
