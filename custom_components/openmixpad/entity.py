"""Base entity: one device, push updates, available while the WebSocket is up."""

from __future__ import annotations

from homeassistant.helpers.device_registry import CONNECTION_NETWORK_MAC, DeviceInfo, format_mac
from homeassistant.helpers.entity import Entity

from .api import MixpadClient
from .const import DOMAIN


def device_name(state: dict) -> str:
    """The name of the device, and so the start of every entity id (light.<name>, sensor.<name>_voltage).

    It is the device name set in the System & Time tab of the device's web console; when none is set the device
    names itself OpenMixPad-<last three bytes of its MAC>, so two units never share one by default. It is not the
    light's name, which is what the touch screen shows. Home Assistant fixes an entity id when the entity is first
    registered, so renaming the device later renames it in Home Assistant but leaves the existing ids alone.
    Firmware from before the setting existed sends no name: the hostname stands in.
    """
    return state.get("device_name") or state.get("hostname") or "OpenMixPad"


class MixpadEntity(Entity):
    _attr_has_entity_name = True
    _attr_should_poll = False

    def __init__(self, client: MixpadClient, key: str) -> None:
        self.client = client
        state = client.state
        self._device_id: str = state.get("device_id") or client.host
        self._attr_unique_id = f"{self._device_id}_{key}"
        mac = state.get("system", {}).get("mac_addr")
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, self._device_id)},
            connections={(CONNECTION_NETWORK_MAC, format_mac(mac))} if mac else set(),
            manufacturer=state.get("manufacturer", "Orvibo"),
            model=state.get("model", "MixPad D1"),
            name=device_name(state),
            sw_version=state.get("sw_version"),
            configuration_url=f"http://{client.host}:{client.port}",
        )

    @property
    def available(self) -> bool:
        return self.client.connected

    def _on_client_update(self) -> None:
        """The device sent something (or the link went up or down): write the state. Sensors override this."""
        self.async_write_ha_state()

    async def async_added_to_hass(self) -> None:
        self.async_on_remove(self.client.add_listener(self._on_client_update))
