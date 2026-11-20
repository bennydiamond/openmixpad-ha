"""Config flow: the device's address (and password, if its web console has one)."""

from __future__ import annotations

from typing import Any

import voluptuous as vol
from homeassistant.config_entries import ConfigEntry, ConfigFlow, ConfigFlowResult, OptionsFlow
from homeassistant.const import CONF_HOST, CONF_PASSWORD, CONF_PORT
from homeassistant.core import callback
from homeassistant.helpers import instance_id, selector
from homeassistant.helpers.aiohttp_client import async_get_clientsession

from . import auth_from
from .api import MixpadAuthError, MixpadError, async_fetch_cert_sha256, async_get_info
from .const import CONF_CERT_SHA256, CONF_EXPOSED_ENTITIES, CONF_PORT_DEFAULT, DOMAIN, SUPPORTED_EXPOSED_DOMAINS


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


class MixpadConfigFlow(ConfigFlow, domain=DOMAIN):
    VERSION = 1

    async def async_step_user(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        errors: dict[str, str] = {}
        if user_input is not None:
            cert_sha256 = ""
            try:
                cert_sha256 = await async_fetch_cert_sha256(user_input[CONF_HOST], user_input[CONF_PORT])
                info = await async_get_info(
                    async_get_clientsession(self.hass),
                    user_input[CONF_HOST],
                    user_input[CONF_PORT],
                    auth_from(user_input),
                    cert_sha256=cert_sha256,
                )
            except MixpadAuthError:
                errors["base"] = "invalid_auth"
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
                return self.async_create_entry(title=info.get("device_name") or "OpenMixPad", data=entry_data)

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

    async def async_step_reconfigure(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        entry = self._get_reconfigure_entry()
        if user_input is not None:
            return self.async_update_reload_and_abort(
                entry,
                options={
                    **entry.options,
                    CONF_EXPOSED_ENTITIES: list(user_input.get(CONF_EXPOSED_ENTITIES, ())),
                },
            )
        return self.async_show_form(
            step_id="reconfigure",
            data_schema=_exposed_entities_schema(entry.options.get(CONF_EXPOSED_ENTITIES)),
        )

    @staticmethod
    @callback
    def async_get_options_flow(config_entry: ConfigEntry) -> OptionsFlow:
        return MixpadOptionsFlow()


class MixpadOptionsFlow(OptionsFlow):
    async def async_step_init(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        if user_input is not None:
            return self.async_create_entry(
                title="",
                data={
                    **self.config_entry.options,
                    CONF_EXPOSED_ENTITIES: list(user_input.get(CONF_EXPOSED_ENTITIES, ())),
                },
            )
        return self.async_show_form(
            step_id="init",
            data_schema=_exposed_entities_schema(self.config_entry.options.get(CONF_EXPOSED_ENTITIES)),
        )
