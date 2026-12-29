"""Config flow: the device's address and password, then the entities it may read and control."""

from __future__ import annotations

from typing import Any

import voluptuous as vol
from homeassistant.config_entries import ConfigEntry, ConfigFlow, ConfigFlowResult, OptionsFlow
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


class MixpadConfigFlow(ConfigFlow, domain=DOMAIN):
    VERSION = 1

    def __init__(self) -> None:
        # The device found by the first step, kept for the steps that follow.
        self._title = ""
        self._entry_data: dict[str, Any] = {}
        self._exposed: list[str] = []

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
                await self.async_set_unique_id(info["device_id"])
                self._abort_if_unique_id_configured(updates=entry_data)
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
                return await self.async_step_exposed()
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
                    return await self.async_step_exposed()
        field = selector.TextSelector(
            selector.TextSelectorConfig(type=selector.TextSelectorType.PASSWORD, autocomplete="new-password")
        )
        return self.async_show_form(
            step_id="set_password",
            data_schema=vol.Schema({vol.Optional(CONF_PASSWORD): field, vol.Optional(CONF_CONFIRM_PASSWORD): field}),
            errors=errors,
        )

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
        entry = self._get_reconfigure_entry()
        if user_input is not None:
            self._reconfigure_exposed = list(user_input.get(CONF_EXPOSED_ENTITIES, ()))
            return await self.async_step_reconfigure_controllable()
        return self.async_show_form(
            step_id="reconfigure",
            data_schema=_exposed_entities_schema(entry.options.get(CONF_EXPOSED_ENTITIES)),
        )

    async def async_step_reconfigure_controllable(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        entry = self._get_reconfigure_entry()
        if user_input is not None:
            return self.async_update_reload_and_abort(
                entry,
                options={
                    **entry.options,
                    CONF_EXPOSED_ENTITIES: getattr(
                        self, "_reconfigure_exposed", list(entry.options.get(CONF_EXPOSED_ENTITIES, ()))
                    ),
                    CONF_CONTROLLABLE_ENTITIES: _filter_controllable(user_input.get(CONF_CONTROLLABLE_ENTITIES, ())),
                },
            )
        return self.async_show_form(
            step_id="reconfigure_controllable",
            data_schema=_controllable_entities_schema(entry.options.get(CONF_CONTROLLABLE_ENTITIES)),
        )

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
