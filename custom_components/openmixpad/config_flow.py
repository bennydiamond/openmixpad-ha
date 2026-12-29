"""Config flow: the device's address and password, then the entities it may read and control."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

import voluptuous as vol
from homeassistant.config_entries import (
    SOURCE_REAUTH,
    SOURCE_USER,
    ConfigEntry,
    ConfigEntryState,
    ConfigFlow,
    ConfigFlowResult,
    OptionsFlow,
)
from homeassistant.const import CONF_HOST, CONF_PASSWORD, CONF_PORT
from homeassistant.core import callback
from homeassistant.helpers import instance_id, selector
from homeassistant.helpers.aiohttp_client import async_get_clientsession

from . import auth_from
from .api import (
    MixpadAuthError,
    MixpadError,
    MixpadInsecureError,
    async_fetch_cert_sha256,
    async_get_info,
    async_get_password_set,
    async_set_password,
)
from .const import (
    CONF_CERT_SHA256,
    CONF_CONFIRM_PASSWORD,
    CONF_CONTROLLABLE_ENTITIES,
    CONF_EXPOSED_ENTITIES,
    CONF_GITHUB_TOKEN,
    CONF_HA_TOKEN,
    CONF_PORT_DEFAULT,
    DOMAIN,
    SUPPORTED_CONTROLLABLE_DOMAINS,
    SUPPORTED_EXPOSED_DOMAINS,
)


def _exposed_entities_schema(current: list[str] | tuple[str, ...] | None) -> vol.Schema:
    return vol.Schema(
        {
            vol.Optional(
                CONF_EXPOSED_ENTITIES,
                default=list(current or ()),
            ): selector.EntitySelector(
                selector.EntitySelectorConfig(
                    domain=list(SUPPORTED_EXPOSED_DOMAINS),
                    multiple=True,
                )
            )
        }
    )


def _controllable_entities_schema(current: list[str] | tuple[str, ...] | None) -> vol.Schema:
    return vol.Schema(
        {
            vol.Optional(
                CONF_CONTROLLABLE_ENTITIES,
                default=list(current or ()),
            ): selector.EntitySelector(
                selector.EntitySelectorConfig(
                    domain=list(SUPPORTED_CONTROLLABLE_DOMAINS),
                    multiple=True,
                )
            )
        }
    )


def _filter_controllable(entities: Any) -> list[str]:
    if not isinstance(entities, (list, tuple)):
        return []
    allowed = set(SUPPORTED_CONTROLLABLE_DOMAINS)
    out: list[str] = []
    for raw in entities:
        if isinstance(raw, str):
            eid = raw.strip()
            if "." in eid and eid.split(".", 1)[0] in allowed:
                out.append(eid)
    return out


def _is_connected(entry: ConfigEntry) -> bool:
    return entry.state is ConfigEntryState.LOADED and entry.runtime_data.connected


class MixpadConfigFlow(ConfigFlow, domain=DOMAIN):
    VERSION = 1

    def __init__(self) -> None:
        # The device found by the first step, kept for the steps that follow.
        self._title = ""
        self._entry_data: dict[str, Any] = {}
        self._exposed: list[str] = []
        # Reconnecting: what the user typed, and the saved token when the device no longer knows it.
        self._typed: dict[str, Any] = {}
        self._stale_token = ""

    async def async_step_user(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        errors: dict[str, str] = {}
        if user_input is not None:
            cert_sha256 = ""
            password_set = True
            try:
                cert_sha256 = await async_fetch_cert_sha256(user_input[CONF_HOST], user_input[CONF_PORT])
                info = await async_get_info(
                    async_get_clientsession(self.hass),
                    user_input[CONF_HOST],
                    user_input[CONF_PORT],
                    auth_from(user_input),
                    cert_sha256=cert_sha256,
                )
                if not user_input.get(CONF_PASSWORD):
                    password_set = await async_get_password_set(
                        async_get_clientsession(self.hass),
                        user_input[CONF_HOST],
                        user_input[CONF_PORT],
                        cert_sha256=cert_sha256,
                    )
            except MixpadAuthError:
                errors["base"] = "invalid_auth"
            except MixpadInsecureError:
                errors["base"] = "insecure_connection"
            except MixpadError:
                errors["base"] = "cannot_connect"
            else:
                entry_data = dict(user_input)
                if cert_sha256:
                    entry_data[CONF_CERT_SHA256] = cert_sha256
                if existing := await self.async_set_unique_id(info["device_id"]):
                    updates = dict(entry_data)
                    if not info.get("ha_instance_id"):
                        updates[CONF_HA_TOKEN] = ""
                    if self.hass.config_entries.async_update_entry(existing, data={**existing.data, **updates}):
                        self.hass.config_entries.async_schedule_reload(existing.entry_id)
                self._abort_if_unique_id_configured()
                # A device belongs to one Home Assistant: leave one that another has enrolled alone.
                linked = info.get("ha_instance_id") or ""
                if linked and linked != await instance_id.async_get(self.hass):
                    return self.async_abort(
                        reason="associated_elsewhere",
                        description_placeholders={"instance": info.get("ha_instance_name") or linked},
                    )
                self._title = info.get("device_name") or "OpenMixPad"
                self._entry_data = entry_data
                if not password_set:
                    return await self.async_step_set_password()
                return await self.async_step_exposed()

        return self.async_show_form(
            step_id="user",
            data_schema=vol.Schema(
                {
                    vol.Required(CONF_HOST, default=(user_input or {}).get(CONF_HOST, "")): str,
                    vol.Required(CONF_PORT, default=CONF_PORT_DEFAULT): int,
                    vol.Optional(CONF_PASSWORD): str,
                }
            ),
            errors=errors,
        )

    async def async_step_set_password(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Offer to protect a device that has no password. Left empty, the device stays open."""
        errors: dict[str, str] = {}
        if user_input is not None:
            password = user_input.get(CONF_PASSWORD, "")
            if password != user_input.get(CONF_CONFIRM_PASSWORD, ""):
                errors["base"] = "password_mismatch"
            elif not password:
                return await self._async_connection_done()
            else:
                try:
                    await async_set_password(
                        async_get_clientsession(self.hass),
                        self._entry_data[CONF_HOST],
                        self._entry_data[CONF_PORT],
                        password,
                        cert_sha256=self._entry_data.get(CONF_CERT_SHA256, ""),
                    )
                except MixpadAuthError:
                    errors["base"] = "password_already_set"
                except MixpadError:
                    errors["base"] = "cannot_connect"
                else:
                    self._entry_data[CONF_PASSWORD] = password
                    return await self._async_connection_done()
        field = selector.TextSelector(
            selector.TextSelectorConfig(type=selector.TextSelectorType.PASSWORD, autocomplete="new-password")
        )
        return self.async_show_form(
            step_id="set_password",
            data_schema=vol.Schema({vol.Optional(CONF_PASSWORD): field, vol.Optional(CONF_CONFIRM_PASSWORD): field}),
            errors=errors,
        )

    async def _async_connection_done(self) -> ConfigFlowResult:
        """The address and the password are settled: go on to the entities."""
        if self.source == SOURCE_USER:
            return await self.async_step_exposed()
        # Saved now, so that closing the dialog on the entity steps does not lose the connection.
        entry = self._entry()
        data = {k: v for k, v in entry.data.items() if k != CONF_PASSWORD} | self._entry_data
        # The running client may have got a new token since the device was looked at: keep that one.
        if self._stale_token and data.get(CONF_HA_TOKEN) == self._stale_token:
            del data[CONF_HA_TOKEN]
        self.hass.config_entries.async_update_entry(entry, data=data)
        self.hass.config_entries.async_schedule_reload(entry.entry_id)
        if self.source == SOURCE_REAUTH:
            return self.async_abort(reason="reauth_successful")
        return self._show_reconfigure_exposed()

    async def async_step_exposed(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        if user_input is not None:
            self._exposed = list(user_input.get(CONF_EXPOSED_ENTITIES, ()))
            return await self.async_step_controllable()
        return self.async_show_form(step_id="exposed", data_schema=_exposed_entities_schema(None))

    async def async_step_controllable(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        if user_input is not None:
            return self.async_create_entry(
                title=self._title,
                data=self._entry_data,
                options={
                    CONF_EXPOSED_ENTITIES: self._exposed,
                    CONF_CONTROLLABLE_ENTITIES: _filter_controllable(user_input.get(CONF_CONTROLLABLE_ENTITIES, ())),
                },
            )
        return self.async_show_form(step_id="controllable", data_schema=_controllable_entities_schema(None))

    async def async_step_reconfigure(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        if user_input is not None:
            self._exposed = list(user_input.get(CONF_EXPOSED_ENTITIES, ()))
            return await self.async_step_reconfigure_controllable()
        if not _is_connected(self._get_reconfigure_entry()):
            return await self.async_step_reconnect()
        return self._show_reconfigure_exposed()

    def _show_reconfigure_exposed(self) -> ConfigFlowResult:
        options = self._get_reconfigure_entry().options
        return self.async_show_form(
            step_id="reconfigure",
            data_schema=_exposed_entities_schema(options.get(CONF_EXPOSED_ENTITIES)),
        )

    async def async_step_reconfigure_controllable(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        entry = self._get_reconfigure_entry()
        if user_input is not None:
            # No reload: the entry's update listener sends the new lists to the device.
            return self.async_update_and_abort(
                entry,
                options={
                    **entry.options,
                    CONF_EXPOSED_ENTITIES: self._exposed,
                    CONF_CONTROLLABLE_ENTITIES: _filter_controllable(user_input.get(CONF_CONTROLLABLE_ENTITIES, ())),
                },
            )
        return self.async_show_form(
            step_id="reconfigure_controllable",
            data_schema=_controllable_entities_schema(entry.options.get(CONF_CONTROLLABLE_ENTITIES)),
        )

    def _entry(self) -> ConfigEntry:
        """The entry that is being reconnected."""
        return self._get_reauth_entry() if self.source == SOURCE_REAUTH else self._get_reconfigure_entry()

    async def async_step_reauth(self, entry_data: Mapping[str, Any]) -> ConfigFlowResult:
        return await self.async_step_reconnect()

    async def async_step_reconnect(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Ask for the address and the password of a device that cannot be reached, or that refuses to let us in."""
        if user_input is None:
            return self._show_reconnect()
        self._typed = dict(user_input)
        try:
            cert_sha256 = await async_fetch_cert_sha256(user_input[CONF_HOST], user_input[CONF_PORT])
        except MixpadInsecureError:
            return self._show_reconnect("insecure_connection")
        except MixpadError:
            return self._show_reconnect("cannot_connect")
        self._typed[CONF_CERT_SHA256] = cert_sha256
        saved = self._entry().data.get(CONF_CERT_SHA256, "")
        if saved and saved != cert_sha256:
            return await self.async_step_certificate_changed()
        return await self._async_reconnect()

    async def async_step_certificate_changed(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Ask before any credential goes to something that does not have the certificate we know."""
        if user_input is not None:
            return await self._async_reconnect()
        return self.async_show_form(
            step_id="certificate_changed",
            data_schema=vol.Schema({}),
            description_placeholders={"host": self._typed[CONF_HOST]},
        )

    def _show_reconnect(self, error: str = "") -> ConfigFlowResult:
        entry = self._entry()
        current = {**entry.data, **self._typed}
        password = selector.TextSelector(selector.TextSelectorConfig(type=selector.TextSelectorType.PASSWORD))
        return self.async_show_form(
            step_id="reconnect",
            data_schema=vol.Schema(
                {
                    vol.Required(CONF_HOST, default=current[CONF_HOST]): str,
                    vol.Required(CONF_PORT, default=current[CONF_PORT]): int,
                    vol.Optional(CONF_PASSWORD): password,
                }
            ),
            errors={"base": error} if error else {},
            description_placeholders={"name": entry.title},
        )

    async def _async_reconnect(self) -> ConfigFlowResult:
        """Check that the device at the typed address is the one of this entry, and that it lets us in."""
        entry = self._entry()
        session = async_get_clientsession(self.hass)
        host, port, cert_sha256 = (self._typed[key] for key in (CONF_HOST, CONF_PORT, CONF_CERT_SHA256))
        password = self._typed.get(CONF_PASSWORD) or ""
        token = entry.data.get(CONF_HA_TOKEN, "")
        try:
            password_set = await async_get_password_set(session, host, port, cert_sha256=cert_sha256)
            # Without a typed password, what is saved is tried: the token first, as the client does.
            headers = [auth_from({**entry.data, CONF_PASSWORD: password or entry.data.get(CONF_PASSWORD, "")})]
            if token and not password:
                headers.insert(0, {"Authorization": f"Bearer {token}"})
            if not password_set:
                headers = [None]
            while True:
                try:
                    info = await async_get_info(session, host, port, headers.pop(0), cert_sha256=cert_sha256)
                    break
                except MixpadAuthError:
                    if not headers:
                        raise
        except MixpadAuthError:
            return self._show_reconnect("invalid_auth")
        except MixpadError:
            return self._show_reconnect("cannot_connect")
        if info["device_id"] != entry.unique_id:
            return self._show_reconnect("wrong_device")
        linked = info.get("ha_instance_id") or ""
        if linked and linked != await instance_id.async_get(self.hass):
            return self.async_abort(
                reason="associated_elsewhere",
                description_placeholders={"instance": info.get("ha_instance_name") or linked},
            )
        # A device that lost its association lost the token too. Otherwise it must be kept: the device gives it once.
        self._stale_token = "" if linked else token
        self._entry_data = {CONF_HOST: host, CONF_PORT: port}
        if cert_sha256:
            self._entry_data[CONF_CERT_SHA256] = cert_sha256
        if not password_set:
            return await self.async_step_set_password()
        if password := password or entry.data.get(CONF_PASSWORD, ""):
            self._entry_data[CONF_PASSWORD] = password
        return await self._async_connection_done()

    @staticmethod
    @callback
    def async_get_options_flow(config_entry: ConfigEntry) -> OptionsFlow:
        return MixpadOptionsFlow()


class MixpadOptionsFlow(OptionsFlow):
    def __init__(self) -> None:
        self._exposed: list[str] = []
        self._controllable: list[str] = []

    async def async_step_init(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        if user_input is not None:
            self._exposed = list(user_input.get(CONF_EXPOSED_ENTITIES, ()))
            return await self.async_step_controllable()
        return self.async_show_form(
            step_id="init",
            data_schema=_exposed_entities_schema(self.config_entry.options.get(CONF_EXPOSED_ENTITIES)),
        )

    async def async_step_controllable(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        if user_input is not None:
            self._controllable = _filter_controllable(user_input.get(CONF_CONTROLLABLE_ENTITIES, ()))
            return await self.async_step_updates()
        return self.async_show_form(
            step_id="controllable",
            data_schema=_controllable_entities_schema(self.config_entry.options.get(CONF_CONTROLLABLE_ENTITIES)),
        )

    async def async_step_updates(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        if user_input is not None:
            options = {
                **self.config_entry.options,
                CONF_EXPOSED_ENTITIES: self._exposed,
                CONF_CONTROLLABLE_ENTITIES: self._controllable,
                CONF_GITHUB_TOKEN: user_input.get(CONF_GITHUB_TOKEN, "").strip(),
            }
            return self.async_create_entry(title="", data=options)
        password = selector.TextSelector(selector.TextSelectorConfig(type=selector.TextSelectorType.PASSWORD))
        schema = vol.Schema({vol.Optional(CONF_GITHUB_TOKEN): password})
        return self.async_show_form(
            step_id="updates",
            data_schema=self.add_suggested_values_to_schema(schema, self.config_entry.options),
        )
