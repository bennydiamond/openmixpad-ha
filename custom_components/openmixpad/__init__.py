"""The OpenMixPad integration: the dimmer's light, sensors and a subset of its settings."""

from __future__ import annotations

import logging

import aiohttp
import voluptuous as vol
from homeassistant.config_entries import SOURCE_REAUTH, ConfigEntry, ConfigEntryState
from homeassistant.const import CONF_HOST, CONF_PASSWORD, CONF_PORT, CONF_USERNAME, Platform
from homeassistant.core import HomeAssistant, ServiceCall
from homeassistant.exceptions import ConfigEntryAuthFailed, ConfigEntryError, ConfigEntryNotReady, HomeAssistantError
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import instance_id, service
from homeassistant.helpers.aiohttp_client import async_get_clientsession

from .api import MixpadAssociationError, MixpadAuthError, MixpadClient, MixpadError, ssl_for_fingerprint
from .const import (
    CONF_CERT_SHA256,
    CONF_CONTROLLABLE_ENTITIES,
    CONF_EXPOSED_ENTITIES,
    CONF_HA_TOKEN,
    DOMAIN,
    FIRST_STATE_TIMEOUT,
)
from .entity import dimmer_mode
from .mdi import async_load_mdi_paths
from .offline import async_clear_offline, async_mark_offline
from .widget_sync import WidgetEntitySync

PLATFORMS = [
    Platform.BINARY_SENSOR,
    Platform.BUTTON,
    Platform.EVENT,
    Platform.LIGHT,
    Platform.MEDIA_PLAYER,
    Platform.NUMBER,
    Platform.SELECT,
    Platform.SENSOR,
    Platform.SWITCH,
    Platform.TIME,
    Platform.UPDATE,
]

_LOGGER = logging.getLogger(__name__)

type MixpadConfigEntry = ConfigEntry[MixpadClient]


def _normalize_notify_color(value: object) -> str | None:
    """Normalize an RGB list/tuple or #RRGGBB string to '#RRGGBB'."""
    if value is None:
        return None
    if isinstance(value, (list, tuple)) and len(value) == 3:
        r, g, b = (max(0, min(255, int(c))) for c in value)
        return f"#{r:02x}{g:02x}{b:02x}"
    if isinstance(value, str):
        s = value.strip().lower()
        if len(s) == 7 and s.startswith("#") and all(c in "0123456789abcdef" for c in s[1:]):
            return s
    raise vol.Invalid("color must be an [R, G, B] list or #RRGGBB hex string")


def _normalize_notify_actions(value: object) -> list[dict[str, str]]:
    """Validate and normalize a list of notification action dicts ({id, title, entity_id?})."""
    if value is None:
        return []
    if not isinstance(value, list):
        raise vol.Invalid("actions must be a list of {id, title} objects")
    out: list[dict[str, str]] = []
    for item in value:
        if not isinstance(item, dict):
            raise vol.Invalid("each action must be a {id, title} object")
        aid = str(item.get("id", "")).strip()
        title = str(item.get("title", "")).strip()
        if not aid or not title:
            raise vol.Invalid("each action requires non-empty id and title")
        entry: dict[str, str] = {"id": aid, "title": title}
        raw_eid = item.get("entity_id")
        if raw_eid is not None and str(raw_eid).strip():
            entry["entity_id"] = cv.entity_id(str(raw_eid).strip())
        out.append(entry)
    return out


_NOTIFY_SCHEMA = vol.Schema(
    {
        vol.Optional("device_id"): vol.All(cv.ensure_list, [cv.string]),
        vol.Optional("area_id"): vol.All(cv.ensure_list, [cv.string]),
        vol.Optional("entity_id"): vol.All(cv.ensure_list, [cv.entity_id]),
        vol.Optional("floor_id"): vol.All(cv.ensure_list, [cv.string]),
        vol.Optional("label_id"): vol.All(cv.ensure_list, [cv.string]),
        vol.Optional("title", default=""): cv.string,
        vol.Required("message"): cv.string,
        vol.Optional("severity", default="normal"): vol.In(["critical", "normal", "background", "silent"]),
        vol.Optional("color"): _normalize_notify_color,
        vol.Optional("tag", default=""): cv.string,
        vol.Optional("ttl"): vol.All(vol.Coerce(int), vol.Range(min=1)),
        vol.Optional("actions"): _normalize_notify_actions,
        vol.Optional("sound", default=""): cv.string,
        vol.Optional("volume"): vol.All(vol.Coerce(int), vol.Range(min=0, max=100)),
        vol.Optional("wake_screen", default=False): cv.boolean,
        vol.Optional("keep_awake", default=False): cv.boolean,
        vol.Optional("sticky", default=False): cv.boolean,
        vol.Optional("hold_to_confirm", default=False): cv.boolean,
        vol.Optional("image", default=""): cv.string,
    }
)

_CLEAR_NOTIFY_SCHEMA = vol.Schema(
    {
        vol.Optional("device_id"): vol.All(cv.ensure_list, [cv.string]),
        vol.Optional("area_id"): vol.All(cv.ensure_list, [cv.string]),
        vol.Optional("entity_id"): vol.All(cv.ensure_list, [cv.entity_id]),
        vol.Optional("floor_id"): vol.All(cv.ensure_list, [cv.string]),
        vol.Optional("label_id"): vol.All(cv.ensure_list, [cv.string]),
        vol.Optional("tag", default=""): cv.string,
    }
)


def _target_entries(hass: HomeAssistant, call: ServiceCall) -> list[MixpadConfigEntry]:
    return [entry for entry in hass.config_entries.async_entries(DOMAIN) if entry.state is ConfigEntryState.LOADED]


def _register_services(hass: HomeAssistant) -> None:
    if not hass.services.has_service(DOMAIN, "notify"):

        async def _handle_notify(call: ServiceCall) -> None:
            has_target = any(k in call.data for k in ("device_id", "area_id", "entity_id", "floor_id", "label_id"))
            target_ids = await service.async_extract_config_entry_ids(call) if has_target else None
            entries = [
                entry for entry in _target_entries(hass, call) if target_ids is None or entry.entry_id in target_ids
            ]
            raw_image = call.data.get("image", "").strip()
            if raw_image.startswith("camera.") and "/" not in raw_image:
                st = hass.states.get(raw_image)
                raw_image = (
                    str(st.attributes.get("entity_picture", "")).strip()
                    if st is not None
                    else f"/api/camera_proxy/{raw_image}"
                ) or f"/api/camera_proxy/{raw_image}"
            for entry in entries:
                try:
                    await entry.runtime_data.async_notify(
                        title=call.data.get("title", ""),
                        message=call.data["message"],
                        severity=call.data.get("severity", "normal"),
                        color=call.data.get("color"),
                        tag=call.data.get("tag", "").strip(),
                        ttl=call.data.get("ttl"),
                        actions=call.data.get("actions"),
                        sound=call.data.get("sound", "").strip(),
                        volume=call.data.get("volume"),
                        wake_screen=bool(call.data.get("wake_screen", False)),
                        keep_awake=bool(call.data.get("keep_awake", False)),
                        sticky=bool(call.data.get("sticky", False)),
                        hold_to_confirm=bool(call.data.get("hold_to_confirm", False)),
                        image=raw_image,
                    )
                except MixpadError as err:
                    msg = str(err)
                    if "unknown command" in msg:
                        msg = f"{msg} (device firmware may need an update)"
                    raise HomeAssistantError(f"{entry.title}: {msg}") from err

        hass.services.async_register(DOMAIN, "notify", _handle_notify, schema=_NOTIFY_SCHEMA)

    if not hass.services.has_service(DOMAIN, "clear_notification"):

        async def _handle_clear_notification(call: ServiceCall) -> None:
            has_target = any(k in call.data for k in ("device_id", "area_id", "entity_id", "floor_id", "label_id"))
            target_ids = await service.async_extract_config_entry_ids(call) if has_target else None
            entries = [
                entry for entry in _target_entries(hass, call) if target_ids is None or entry.entry_id in target_ids
            ]
            tag = call.data.get("tag", "").strip()
            for entry in entries:
                try:
                    await entry.runtime_data.async_clear_notification(tag=tag)
                except MixpadError as err:
                    msg = str(err)
                    if "unknown command" in msg:
                        msg = f"{msg} (device firmware may need an update)"
                    raise HomeAssistantError(f"{entry.title}: {msg}") from err

        hass.services.async_register(
            DOMAIN, "clear_notification", _handle_clear_notification, schema=_CLEAR_NOTIFY_SCHEMA
        )


def auth_from(data: dict) -> dict[str, str] | None:
    """The Basic auth header for the device's web console, if the user gave a password."""
    if data.get(CONF_PASSWORD):
        return {"Authorization": aiohttp.encode_basic_auth(data.get(CONF_USERNAME, ""), data[CONF_PASSWORD])}
    return None


async def async_setup_entry(hass: HomeAssistant, entry: MixpadConfigEntry) -> bool:
    if "github_token" in entry.options:
        # Asked for while the firmware repository was private: do not keep a credential that nothing uses.
        options = {key: value for key, value in entry.options.items() if key != "github_token"}
        hass.config_entries.async_update_entry(entry, options=options)
    await async_load_mdi_paths(hass)  # the icon files, read off the event loop, before any icon is resolved
    # The device is associated with this Home Assistant by its installation id, which does not change when the
    # instance is renamed or moved.
    client = MixpadClient(
        async_get_clientsession(hass),
        entry.data[CONF_HOST],
        entry.data[CONF_PORT],
        auth_from(entry.data),
        instance_id=await instance_id.async_get(hass),
        instance_name=hass.config.location_name,
        cert_sha256=entry.data.get(CONF_CERT_SHA256, ""),
        ha_token=entry.data.get(CONF_HA_TOKEN, ""),
        ha_port=getattr(hass.config.api, "port", 0) or 0,
        ha_ssl=bool(getattr(hass.config.api, "use_ssl", False)),
    )
    client.on_token_received = lambda tok: hass.config_entries.async_update_entry(
        entry, data={**entry.data, CONF_HA_TOKEN: tok}
    )
    try:
        await client.async_start(FIRST_STATE_TIMEOUT)
    except MixpadAssociationError as err:
        async_clear_offline(hass, entry)
        raise ConfigEntryError(
            f"The device at {entry.data[CONF_HOST]} is associated with another Home Assistant ({err}). "
            "Remove the association in the device's web console (Home Assistant), then reload this entry."
        ) from err
    except MixpadAuthError as err:
        async_clear_offline(hass, entry)
        raise ConfigEntryAuthFailed(f"MixPad at {entry.data[CONF_HOST]}: {err}") from err
    except MixpadError as err:
        async_mark_offline(hass, entry)
        raise ConfigEntryNotReady(f"MixPad at {entry.data[CONF_HOST]} not reachable: {err}") from err
    entry.runtime_data = client

    # "Remove association" in the device's web console: Home Assistant deletes the device, which tells it back.
    client.on_dissociate_request = lambda: hass.async_create_task(hass.config_entries.async_remove(entry.entry_id))

    def _on_notification_action(payload: dict) -> None:
        devs = dr.async_entries_for_config_entry(dr.async_get(hass), entry.entry_id)
        hass.bus.async_fire(
            "openmixpad_notification_action",
            {
                "device_id": devs[0].id if devs else "",
                "tag": payload.get("tag", ""),
                "action": payload.get("action", ""),
                "severity": payload.get("severity", ""),
            },
        )

    client.on_notification_action = _on_notification_action
    widget_sync = WidgetEntitySync(
        hass,
        client,
        entry.options.get(CONF_EXPOSED_ENTITIES, ()),
        entry.options.get(CONF_CONTROLLABLE_ENTITIES, ()),
    )
    widget_sync.start()
    entry.async_on_unload(widget_sync.stop)

    async def _on_entry_updated(_hass: HomeAssistant, updated: MixpadConfigEntry) -> None:
        widget_sync.update_entities(
            updated.options.get(CONF_EXPOSED_ENTITIES, ()),
            updated.options.get(CONF_CONTROLLABLE_ENTITIES, ()),
        )

    entry.async_on_unload(entry.add_update_listener(_on_entry_updated))
    entry.async_on_unload(client.async_stop)

    def _auth_failed() -> None:
        async_clear_offline(hass, entry)  # it answers, so it is not offline
        entry.async_start_reauth(hass)

    client.on_auth_failed = _auth_failed

    def _connected() -> None:
        async_clear_offline(hass, entry)
        for flow in list(entry.async_get_active_flows(hass, {SOURCE_REAUTH})):
            hass.config_entries.flow.async_abort(flow["flow_id"])

    was_connected = True
    _connected()

    def _connection_changed() -> None:
        nonlocal was_connected
        if client.connected == was_connected:
            return
        was_connected = client.connected
        if was_connected:
            _connected()
        else:
            async_mark_offline(hass, entry)

    # Added after client.async_stop, so removed before it: an unload is not a lost connection.
    entry.async_on_unload(client.add_listener(_connection_changed))
    _register_services(hass)
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)

    # Which entities exist depends on the mode (see entity.DIMMER_ONLY_KEYS) and on the settings the firmware has
    # (the Bluetooth proxy switch, switch.py): when the device goes from dimmer to switch mode or back, or an update
    # brings the bluetooth settings, the entry reloads and the platforms set up again.
    def _shape() -> tuple[str, bool]:
        return dimmer_mode(client.state), "bluetooth" in client.state.get("config", {})

    shape_at_setup = _shape()
    reloading = False

    def _mode_changed() -> None:
        nonlocal reloading
        if not reloading and _shape() != shape_at_setup:
            reloading = True
            hass.config_entries.async_schedule_reload(entry.entry_id)

    entry.async_on_unload(client.add_listener(_mode_changed))
    return True


async def async_unload_entry(hass: HomeAssistant, entry: MixpadConfigEntry) -> bool:
    return await hass.config_entries.async_unload_platforms(entry, PLATFORMS)


async def async_remove_entry(hass: HomeAssistant, entry: MixpadConfigEntry) -> None:
    """The device was removed from Home Assistant: tell it, so it no longer shows itself as associated.

    Best effort: a device that is off cannot be told, and keeps the association until the user removes it in its web
    console (which warns that Home Assistant is not connected, and lets the user insist).
    """
    async_clear_offline(hass, entry)
    host, port = entry.data[CONF_HOST], entry.data[CONF_PORT]
    cert_sha256 = entry.data.get(CONF_CERT_SHA256, "")
    ha_token = entry.data.get(CONF_HA_TOKEN, "")
    scheme = "https" if cert_sha256 else "http"
    headers = dict(auth_from(entry.data) or {})
    if ha_token:
        headers["Authorization"] = f"Bearer {ha_token}"
    try:
        async with async_get_clientsession(hass).post(
            f"{scheme}://{host}:{port}/api/ha/dissociate",
            json={"instance_id": await instance_id.async_get(hass)},
            headers=headers or None,
            ssl=ssl_for_fingerprint(cert_sha256),
            timeout=aiohttp.ClientTimeout(total=8),
        ) as resp:
            if resp.status not in (200, 409):  # 409: it is associated with a different Home Assistant now
                _LOGGER.warning(
                    "The device at %s did not accept the removal of its association (HTTP %s)", host, resp.status
                )
    except (aiohttp.ClientError, TimeoutError) as err:
        _LOGGER.warning(
            "Could not tell the device at %s that it was removed (%s): it still shows itself as associated; "
            "remove the association in its web console",
            host,
            err,
        )


async def async_remove_config_entry_device(hass: HomeAssistant, entry: MixpadConfigEntry, device_entry) -> bool:
    """Deleting the device in Home Assistant deletes the integration's entry (one entry is one device), which tells the
    device that it is no longer associated."""
    hass.async_create_task(hass.config_entries.async_remove(entry.entry_id))
    return True
